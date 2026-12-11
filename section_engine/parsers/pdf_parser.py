from __future__ import annotations

import io
import math
import re
from pathlib import Path

import fitz  # PyMuPDF
from PIL import Image, ImageOps

from section_engine.domain.models import (
    ElevationPoint,
    HorizontalCurve,
    LocationClassZone,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
)

from .. import progress as _progress
from .common import (
    CLASS_PATTERN,
    DESIGN_P_PATTERN,
    GRADE_PATTERN,
    KP_PATTERN,
    LABELED_WT_PATTERN,
    OD_PATTERN,
    SMYS_PATTERN,
    OcrToken,
    ParsedSheet,
    classify_feature_text,
    deduplicate_features,
    extract_od_mm_from_text,
    extract_profile_from_tokens,
    extract_protection_code,
    infer_smys_from_grade,
    is_interdistance_or_depth_band,
    normalize_turkish_mojibake,
    parse_kp_to_m,
    parse_number,
    sanitize_profile_points,
)
from .image_parser import (
    _DEFAULT_OCR_TEXT_FN,
    ocr_profile_band_image,
    run_offline_ocr_on_image_bytes,
    run_offline_ocr_tokens,
    tokens_to_lines,
)
from .scanned_profile_ocr import (
    auto_orient_scanned_page,
    is_hydrotest_section_profile,
    parse_hydrotest_section_profile_image,
)

_DEFAULT_OCR_TOKENS_FN = run_offline_ocr_tokens


def _ocr_pdf_profile_band(
    page: fitz.Page, filename: str
) -> tuple[list[ElevationPoint], str, list[str], str]:
    """Render the profile table band (x=3%..92%, y=60%..94%) at high DPI (160..220 DPI) and run 2D tiled OCR."""
    rect = page.rect
    clip = fitz.Rect(
        rect.x0 + rect.width * 0.03,
        rect.y0 + rect.height * 0.60,
        rect.x0 + rect.width * 0.92,
        rect.y0 + rect.height * 0.94,
    )
    est_px = max(1.0, (clip.width * 220.0 / 72.0) * (clip.height * 220.0 / 72.0))
    band_dpi = 220 if est_px <= 45_000_000 else max(160, int(220.0 * math.sqrt(45_000_000.0 / est_px)))
    pix = page.get_pixmap(dpi=band_dpi, clip=clip)
    with Image.open(io.BytesIO(pix.tobytes("png"))) as raw_im:
        band_img = ImageOps.autocontrast(raw_im.convert("RGB"), cutoff=1)
    band_tokens, engine_used, _warn = ocr_profile_band_image(band_img)
    if not band_tokens:
        return ([], "", [], engine_used)
    band_text = tokens_to_lines(band_tokens)
    sp_pts, _, _, _, _ = extract_profile_from_tokens(band_tokens, filename)
    clean_pts, san_warns = sanitize_profile_points(sp_pts, filename)
    return (clean_pts, band_text, san_warns, engine_used)


def _normalized_page_words(page: fitz.Page) -> list[tuple]:
    """Return page words transformed into visual (rotated) page.rect coordinates with Turkish encoding repaired."""
    raw = page.get_text("words") or []
    if not raw:
        return []
    rot = page.rotation % 360
    mat = page.rotation_matrix if rot != 0 else None
    out: list[tuple] = []
    for w in raw:
        txt = normalize_turkish_mojibake(str(w[4]))
        if mat is not None:
            r = fitz.Rect(w[:4]) * mat
            out.append((float(r.x0), float(r.y0), float(r.x1), float(r.y1), txt, w[5], w[6], w[7]))
        else:
            out.append((float(w[0]), float(w[1]), float(w[2]), float(w[3]), txt, w[5], w[6], w[7]))
    return out


def _words_to_visual_lines(
    words: list[tuple], tol_y: float = 4.5, max_x_gap: float | None = None
) -> str:
    """Group PDF words by visual Y baseline into readable horizontal text lines (optionally splitting large X gaps)."""
    if not words:
        return ""
    rows: list[tuple[float, list[tuple[float, float, float, str]]]] = []
    for w in sorted(words, key=lambda it: (0.5 * (it[1] + it[3]), 0.5 * (it[0] + it[2]))):
        x0, x1 = float(w[0]), float(w[2])
        xc = 0.5 * (x0 + x1)
        yc = 0.5 * (float(w[1]) + float(w[3]))
        txt = str(w[4]).strip()
        if not txt:
            continue
        if not rows or abs(yc - rows[-1][0]) > tol_y:
            rows.append((yc, [(xc, x0, x1, txt)]))
        else:
            rows[-1][1].append((xc, x0, x1, txt))
            n = len(rows[-1][1])
            rows[-1] = (((rows[-1][0] * (n - 1)) + yc) / n, rows[-1][1])

    out_lines: list[str] = []
    for _, bucket in rows:
        ordered = sorted(bucket, key=lambda pair: pair[1])
        if max_x_gap is None:
            out_lines.append(" ".join(item[3] for item in ordered))
            continue
        cur_tokens: list[str] = [ordered[0][3]]
        prev_x1 = ordered[0][2]
        for _, x0, x1, txt in ordered[1:]:
            if (x0 - prev_x1) > max_x_gap:
                out_lines.append(" ".join(cur_tokens))
                cur_tokens = [txt]
            else:
                cur_tokens.append(txt)
            prev_x1 = max(prev_x1, x1)
        if cur_tokens:
            out_lines.append(" ".join(cur_tokens))
    return "\n".join(out_lines)


def _filename_kp_range(filename: str) -> tuple[float, float] | None:
    """Extract an optional expected (min_kp, max_kp) range from sheet filenames like '68000-72000.pdf'."""
    stem = Path(filename).stem
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*[-_]\s*(\d+(?:[.,]\d+)?)", stem)
    if not m:
        return None
    v0 = parse_number(m.group(1))
    v1 = parse_number(m.group(2))
    if v0 is not None and v1 is not None and v1 - v0 >= 200.0:
        return (v0, v1)
    return None


def _find_best_kp_band(words: list[tuple], filename: str) -> list[tuple[float, float, float]]:
    """Select the primary horizontal KP row (preferring EĞİK MESAFE over YATAY MESAFE)."""
    if len(words) < 12:
        return []

    kp_words: list[tuple[float, float, float]] = []
    for w in words:
        txt = str(w[4]).strip()
        if len(KP_PATTERN.findall(txt)) != 1:
            continue
        kp = parse_kp_to_m(txt)
        if kp is not None:
            kp_words.append((0.5 * (float(w[0]) + float(w[2])), 0.5 * (float(w[1]) + float(w[3])), kp))

    if len(kp_words) < 5:
        return []

    kp_rows: list[list[tuple[float, float, float]]] = []
    for item in sorted(kp_words, key=lambda t: t[1]):
        placed = False
        for row in kp_rows:
            if abs(item[1] - row[0][1]) <= 9.0:
                row.append(item)
                placed = True
                break
        if not placed:
            kp_rows.append([item])

    fn_range = _filename_kp_range(filename)
    best_clean: list[tuple[float, float, float]] = []
    best_rank: tuple[int, int] | None = None

    for row in kp_rows:
        if len(row) < 5:
            continue
        row_sorted = sorted(row, key=lambda t: t[0])
        kp_clean: list[tuple[float, float, float]] = [row_sorted[0]]
        for x, y, kp in row_sorted[1:]:
            if x > kp_clean[-1][0] + 1.0 and kp >= kp_clean[-1][2] - 5.0:
                kp_clean.append((x, y, kp))
        if len(kp_clean) < 5:
            continue

        row_y = sum(t[1] for t in kp_clean) / len(kp_clean)
        row_min_x = kp_clean[0][0]
        left_labels = [
            str(w[4]).strip().upper()
            for w in words
            if (0.5 * (float(w[0]) + float(w[2]))) < row_min_x + 25.0
            and abs((0.5 * (float(w[1]) + float(w[3]))) - row_y) <= 22.0
        ]
        lbl_txt = " ".join(left_labels)

        score = 0
        has_egik = (
            any(k in lbl_txt for k in ("EĞİK", "EGIK", "EÐIK", "SLOPE", "BORU BOYU"))
            and "ARA" not in lbl_txt
        )
        has_yatay = "YATAY" in lbl_txt and not has_egik
        if has_egik:
            score += 1000
        elif has_yatay:
            score -= 200
        if fn_range is not None:
            if abs(kp_clean[0][2] - fn_range[0]) <= 200.0 and abs(kp_clean[-1][2] - fn_range[1]) <= 250.0:
                score += 200

        rank = (score, len(kp_clean))
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best_clean = kp_clean

    return best_clean


def _extract_vector_text_bands_from_words(
    words: list[tuple], filename: str
) -> list[ElevationPoint]:
    """Extract exact numerical KP -> ground/pipe elevations from horizontal PDF profile bands."""
    kp_clean = _find_best_kp_band(words, filename)
    if len(kp_clean) < 5:
        return []

    kp_row_y = sum(t[1] for t in kp_clean) / len(kp_clean)
    x_min_kp, x_max_kp = kp_clean[0][0], kp_clean[-1][0]
    dxs = sorted(kp_clean[i + 1][0] - kp_clean[i][0] for i in range(len(kp_clean) - 1))
    median_dx = dxs[len(dxs) // 2] if dxs else 30.0
    tol_x = max(12.0, min(40.0, median_dx * 0.45))

    # Collect horizontal numeric elevation rows in the KP profile X range
    num_items: list[tuple[float, float, float]] = []
    for w in words:
        txt = str(w[4]).strip()
        if not txt or "+" in txt or "L=" in txt.upper():
            continue
        xc = 0.5 * (float(w[0]) + float(w[2]))
        yc = 0.5 * (float(w[1]) + float(w[3]))
        if xc < x_min_kp - tol_x or xc > x_max_kp + tol_x:
            continue
        if abs(yc - kp_row_y) <= 9.0 or abs(yc - kp_row_y) > 400.0:
            continue
        val = parse_number(txt)
        if val is not None and -150.0 <= val <= 4200.0:
            num_items.append((xc, yc, val))

    if len(num_items) < 5:
        return []

    num_rows: list[list[tuple[float, float, float]]] = []
    for item in sorted(num_items, key=lambda t: t[1]):
        placed = False
        for row in num_rows:
            if abs(item[1] - row[0][1]) <= 4.5:
                row.append(item)
                placed = True
                break
        if not placed:
            num_rows.append([item])

    min_matches = max(5, int(len(kp_clean) * 0.55))
    elev_bands: list[tuple[float, float, int, list[tuple[float, float]]]] = []
    for row in num_rows:
        if len(row) < min_matches:
            continue
        vals = [t[2] for t in row]
        if is_interdistance_or_depth_band(vals):
            continue
        pts_xy = [(t[0], t[2]) for t in row]
        matched = sum(1 for xk, _, _ in kp_clean if any(abs(xe - xk) <= tol_x for xe, _ in pts_xy))
        if matched >= min_matches:
            row_y = sum(t[1] for t in row) / len(row)
            elev_bands.append((row_y, sorted(vals)[len(vals) // 2], matched, pts_xy))

    if not elev_bands:
        return []

    has_elevated = any(med > 40.0 for _, med, _, _ in elev_bands)
    if has_elevated:
        elev_bands = [
            b for b in elev_bands if not (min(v for _, v in b[3]) >= 0.0 and max(v for _, v in b[3]) <= 35.0)
        ]
    if not elev_bands:
        return []

    ground_pts: list[tuple[float, float]] = []
    pipe_pts: list[tuple[float, float]] = []
    if len(elev_bands) >= 2:
        elev_bands.sort(key=lambda b: b[1])
        best_pair = None
        for i in range(len(elev_bands)):
            for j in range(i + 1, len(elev_bands)):
                low_b, high_b = elev_bands[i], elev_bands[j]
                if abs(high_b[1] - low_b[1]) <= 25.0:
                    score = (high_b[2] + low_b[2], -abs(high_b[1] - low_b[1]))
                    if best_pair is None or score > best_pair[0]:
                        best_pair = (score, high_b[3], low_b[3])
        if best_pair is not None:
            ground_pts, pipe_pts = best_pair[1], best_pair[2]
        else:
            ground_pts = max(elev_bands, key=lambda b: (b[2], b[1]))[3]
    else:
        ground_pts = elev_bands[0][3]

    def match_val(pts_list: list[tuple[float, float]], target_x: float) -> float | None:
        if not pts_list:
            return None
        best = min(pts_list, key=lambda kv: abs(kv[0] - target_x))
        return best[1] if abs(best[0] - target_x) <= tol_x else None

    points: list[ElevationPoint] = []
    for xk, _, kp_m in kp_clean:
        g_val = match_val(ground_pts, xk)
        p_val = match_val(pipe_pts, xk)
        if g_val is None and p_val is None:
            continue
        points.append(
            ElevationPoint(
                kp_m=round(kp_m, 3),
                ground_elev_m=round(g_val if g_val is not None else p_val, 3),
                pipe_elev_m=round(p_val, 3) if p_val is not None else None,
                source_file=filename,
                confidence=0.95,
            )
        )
    return points if len(points) >= 5 else []


def _extract_some_table_from_words(
    words: list[tuple], filename: str, min_kp: float, max_kp: float
) -> list[HorizontalCurve]:
    """Parse horizontal multi-row SOME curve tables from positioned PDF words."""
    if not words:
        return []
    rows: list[tuple[float, list[tuple[float, str]]]] = []
    for w in sorted(words, key=lambda it: (0.5 * (it[1] + it[3]), 0.5 * (it[0] + it[2]))):
        xc = 0.5 * (float(w[0]) + float(w[2]))
        yc = 0.5 * (float(w[1]) + float(w[3]))
        txt = str(w[4]).strip()
        if not txt:
            continue
        if not rows or abs(yc - rows[-1][0]) > 4.5:
            rows.append((yc, [(xc, txt)]))
        else:
            rows[-1][1].append((xc, txt))
    for _, items in rows:
        items.sort(key=lambda pair: pair[0])

    row_keys = {"A", "R", "T", "L", "D", "B", "TO", "TF", "Y", "X"}
    curves: list[HorizontalCurve] = []
    idx = 0
    while idx < len(rows):
        hdr_y, hdr_items = rows[idx]
        if len(hdr_items) < 2 or hdr_items[0][1].strip().upper() not in {"SOME", "IP"}:
            idx += 1
            continue
        cols = [(hx, htxt.strip()) for hx, htxt in hdr_items[1:]]
        cols.sort(key=lambda pair: pair[0])
        dx = (cols[1][0] - cols[0][0]) if len(cols) >= 2 else 80.0
        col_data: list[dict[str, str]] = [{} for _ in cols]
        sub_idx = idx + 1
        while sub_idx < len(rows) and sub_idx <= idx + 14:
            sub_y, r_items = rows[sub_idx]
            if abs(sub_y - hdr_y) > 260.0:
                break
            if not r_items:
                sub_idx += 1
                continue
            label = r_items[0][1].strip().upper()
            if label in {"SOME", "IP"}:
                break
            if label not in row_keys:
                sub_idx += 1
                continue
            for vx, vtxt in r_items[1:]:
                best_k = min(range(len(cols)), key=lambda k: abs(vx - cols[k][0]))
                if abs(vx - cols[best_k][0]) <= max(35.0, 0.7 * dx):
                    col_data[best_k][label] = vtxt.strip()
            sub_idx += 1

        for k, (_, some_no) in enumerate(cols):
            d = col_data[k]
            to_kp = parse_kp_to_m(d.get("TO", ""))
            tf_kp = parse_kp_to_m(d.get("TF", ""))
            easting = parse_number(d.get("Y", ""))
            northing = parse_number(d.get("X", ""))
            if (
                easting is not None
                and northing is not None
                and easting > 1_500_000.0
                and northing < 1_000_000.0
            ):
                easting, northing = northing, easting
            if easting is None and northing is None and to_kp is None and tf_kp is None:
                continue
            kp_m = (
                0.5 * (to_kp + tf_kp)
                if to_kp is not None and tf_kp is not None
                else (to_kp if to_kp is not None else (tf_kp if tf_kp is not None else (min_kp if not curves else max_kp)))
            )
            curves.append(
                HorizontalCurve(
                    some_no=some_no,
                    kp_m=round(kp_m, 3),
                    to_kp_m=round(to_kp, 3) if to_kp is not None else None,
                    tf_kp_m=round(tf_kp, 3) if tf_kp is not None else None,
                    radius_m=parse_number(d.get("R", "")) or 0.0,
                    angle_grad=parse_number(d.get("A", "")) or 0.0,
                    tangent_m=parse_number(d.get("T", "")) or 0.0,
                    arc_length_m=parse_number(d.get("L") or d.get("D") or "") or 0.0,
                    bisectrix_m=parse_number(d.get("B", "")) or 0.0,
                    easting_m=easting,
                    northing_m=northing,
                    source_file=filename,
                )
            )
        idx = sub_idx
    return curves


def _extract_vector_profile_from_page(
    page: fitz.Page, filename: str, words: list[tuple] | None = None
) -> tuple[list[ElevationPoint], list[str]]:
    """Calibrate KP (x) and Elevation (y) axes from vector PDF words & drawings."""
    if words is None:
        words = _normalized_page_words(page)
    if not words:
        return ([], [])

    # 1. Locate horizontal KP axis ticks (e.g., 0+000, 0+200, 0+400 ...)
    kp_words: list[tuple[float, float, float]] = []  # (x_center, y_center, kp_m)
    for w in words:
        kp = parse_kp_to_m(w[4])
        if kp is not None:
            kp_words.append(((w[0] + w[2]) * 0.5, (w[1] + w[3]) * 0.5, kp))

    if len(kp_words) < 3:
        return ([], [])

    # Cluster KP ticks that share a horizontal baseline (y within 6 pt)
    kp_rows: list[list[tuple[float, float, float]]] = []
    for item in sorted(kp_words, key=lambda t: t[1]):
        placed = False
        for row in kp_rows:
            if abs(item[1] - row[0][1]) <= 6.0:
                row.append(item)
                placed = True
                break
        if not placed:
            kp_rows.append([item])

    best_kp_row = max(kp_rows, key=len)
    if len(best_kp_row) < 3:
        return ([], [])
    best_kp_row.sort(key=lambda t: t[0])

    # Linear fit X -> KP_m using first and last monotonic ticks
    x_min_tick, kp_row_y, kp_min_tick = best_kp_row[0]
    x_max_tick, _, kp_max_tick = best_kp_row[-1]
    if abs(x_max_tick - x_min_tick) < 20.0 or kp_max_tick <= kp_min_tick:
        return ([], [])

    tick_dx = (x_max_tick - x_min_tick) / max(1, len(best_kp_row) - 1)
    chart_x0 = x_min_tick - max(30.0, 1.5 * tick_dx)
    chart_x1 = x_max_tick + max(30.0, 0.5 * tick_dx)

    # 2. Locate vertical elevation axis ticks (left axis or repeated profile grid columns)
    elev_candidates: list[tuple[float, float, float]] = []
    for w in words:
        x_c = (w[0] + w[2]) * 0.5
        y_c = (w[1] + w[3]) * 0.5
        if chart_x0 - 80.0 <= x_c <= chart_x1 + 40.0 and y_c <= kp_row_y - 4.0:
            val = parse_number(w[4])
            if val is not None and -200.0 <= val <= 4000.0 and "+" not in w[4]:
                elev_candidates.append((x_c, y_c, val))

    col_groups: list[list[tuple[float, float, float]]] = []
    for item in sorted(elev_candidates, key=lambda t: t[0]):
        placed = False
        for grp in col_groups:
            if abs(item[0] - grp[0][0]) <= 12.0:
                grp.append(item)
                placed = True
                break
        if not placed:
            col_groups.append([item])

    valid_elev_cols: list[list[tuple[float, float, float]]] = []
    for grp in col_groups:
        if len(grp) < 2:
            continue
        sgrp = sorted(grp, key=lambda t: t[1])
        # PDF Y increases downward -> top label elevation must exceed bottom label elevation
        if abs(sgrp[-1][1] - sgrp[0][1]) >= 20.0 and sgrp[0][2] > sgrp[-1][2]:
            valid_elev_cols.append(sgrp)

    if not valid_elev_cols:
        return ([], [])

    # Prefer columns with most ticks, breaking ties toward leftmost grid axis
    best_elev_col = max(valid_elev_cols, key=lambda g: (len(g), -g[0][0]))
    y_top, elev_top = best_elev_col[0][1], best_elev_col[0][2]
    y_bot, elev_bot = best_elev_col[-1][1], best_elev_col[-1][2]

    # 3. Extract the longest diagonal/curve profile path inside the chart bounding box
    chart_y0 = y_top - 15.0
    chart_y1 = kp_row_y + 15.0

    rot_needed = (page.rotation % 360) != 0
    rot_mat = page.rotation_matrix if rot_needed else None
    best_pts: list[tuple[float, float]] = []
    for d in page.get_drawings():
        rect = d.get("rect")
        if not rect:
            continue
        if rot_mat is not None:
            rect = rect * rot_mat
        if rect.x0 < chart_x0 - 30 or rect.x1 > chart_x1 + 30:
            continue
        if rect.y0 < chart_y0 - 30 or rect.y1 > chart_y1 + 30:
            continue
        items = d.get("items", [])
        pts: list[tuple[float, float]] = []
        diag_only = len(items) > 500  # Strip dense horizontal/vertical grid lines in AutoCAD compound paths
        for it in items:
            kind = it[0]
            if kind == "l":
                p1 = (it[1] * rot_mat) if rot_mat is not None else it[1]
                p2 = (it[2] * rot_mat) if rot_mat is not None else it[2]
                x1, y1 = float(p1.x), float(p1.y)
                x2, y2 = float(p2.x), float(p2.y)
                if diag_only and (abs(x2 - x1) <= 0.4 or abs(y2 - y1) <= 0.4):
                    continue
                pts.append((x1, y1))
                pts.append((x2, y2))
            elif kind == "c":
                p1 = (it[1] * rot_mat) if rot_mat is not None else it[1]
                p4 = (it[4] * rot_mat) if rot_mat is not None else it[4]
                pts.append((float(p1.x), float(p1.y)))
                pts.append((float(p4.x), float(p4.y)))
        if len(pts) > len(best_pts) and (rect.x1 - rect.x0) > (chart_x1 - chart_x0) * 0.25:
            best_pts = pts

    if len(best_pts) < 4:
        return ([], [])

    # Deduplicate sequential vertices & map to (kp_m, elev_m)
    kp_slope = (kp_max_tick - kp_min_tick) / (x_max_tick - x_min_tick)
    elev_slope = (elev_bot - elev_top) / (y_bot - y_top)

    points: list[ElevationPoint] = []
    last_kp = None
    for x, y in sorted(best_pts, key=lambda p: p[0]):
        kp_m = kp_min_tick + (x - x_min_tick) * kp_slope
        if kp_min_tick >= 0.0 and kp_m < 0.0:
            if kp_m >= -25.0:
                kp_m = 0.0
            else:
                continue
        elev_m = elev_top + (y - y_top) * elev_slope
        if last_kp is not None and abs(kp_m - last_kp) < 1.0:
            continue
        points.append(
            ElevationPoint(
                kp_m=round(kp_m, 2),
                ground_elev_m=round(elev_m, 2),
                source_file=filename,
                confidence=0.86,
            )
        )
        last_kp = kp_m

    return (points, [f"{filename}: Vektörel PDF grafiğinden {len(points)} profil noktası kalibre edildi."])


def _extract_columnar_km_kot_table(
    words: list[tuple], filename: str
) -> list[ElevationPoint]:
    """Extract ElevationPoints from columnar KM + KOT/İNDİRGENMİŞ KOT tables (headers top or bottom)."""
    if not words:
        return []

    km_cols: list[tuple[float, float]] = []
    kot_cols: list[tuple[float, float, int]] = []  # (x_c, y_c, priority)
    for w in words:
        txt = str(w[4]).strip().replace("İ", "i").replace("I", "ı").lower().replace("\u0307", "")
        x_c = (w[0] + w[2]) * 0.5
        y_c = (w[1] + w[3]) * 0.5
        if txt in {"km", "kp"} or re.fullmatch(r"km\s*\(m\)", txt):
            km_cols.append((x_c, y_c))
        elif "indirgenmiş" in txt or "indirgenmis" in txt:
            kot_cols.append((x_c, y_c, 2))
        elif txt in {"kot", "elev", "elevasyon", "zemin"}:
            kot_cols.append((x_c, y_c, 1))

    if not km_cols or not kot_cols:
        return []

    best_km = km_cols[0]
    best_kot = max(kot_cols, key=lambda c: (c[2], -abs(c[1] - best_km[1])))
    if abs(best_kot[0] - best_km[0]) < 10.0:
        return []

    # Filter to table KM/KOT columns first so unrelated page labels cannot shift row baselines
    table_words = [
        ((w[0] + w[2]) * 0.5, (w[1] + w[3]) * 0.5, str(w[4]).strip())
        for w in words
        if abs((w[0] + w[2]) * 0.5 - best_km[0]) <= 28.0
        or abs((w[0] + w[2]) * 0.5 - best_kot[0]) <= 28.0
    ]
    rows: list[list[tuple[float, float, str]]] = []
    for xc, yc, txt in sorted(table_words, key=lambda it: it[1]):
        if not rows or abs(yc - rows[-1][0][1]) > 4.0:
            rows.append([(xc, yc, txt)])
        else:
            rows[-1].append((xc, yc, txt))

    points: list[ElevationPoint] = []
    for row in rows:
        km_val: float | None = None
        kot_val: float | None = None
        for xc, _yc, txt in row:
            if abs(xc - best_km[0]) <= 28.0:
                val = parse_kp_to_m(txt) if "+" in txt else parse_number(txt)
                if val is not None and 0.0 <= val <= 2_000_000.0:
                    km_val = val
            elif abs(xc - best_kot[0]) <= 28.0 and "+" not in txt:
                val = parse_number(txt)
                if val is not None and -200.0 <= val <= 4000.0:
                    kot_val = val
        if km_val is not None and kot_val is not None:
            points.append(
                ElevationPoint(
                    kp_m=round(km_val, 3),
                    ground_elev_m=round(kot_val, 3),
                    source_file=filename,
                    confidence=0.82,
                )
            )
    points.sort(key=lambda p: p.kp_m)
    return points


def _extract_tabular_lines(text: str, filename: str) -> list[ElevationPoint]:
    """Extract KP + elevation pairs from text lines (e.g., OCR or tabular PDFs)."""
    points: list[ElevationPoint] = []
    for line in text.splitlines():
        kp = parse_kp_to_m(line)
        if kp is None:
            continue
        up_line = line.upper()
        if any(k in up_line for k in ("UZUNLUK", "BÖLÜM", "BOLUM", "NOT:", "ET KALIN")):
            continue
        # Remove ALL KP tokens so KP-range lines like '35+426 - 49+582' never emit bogus elevations
        cleaned = re.sub(r"-?\d{1,3}\s*\+\s*\d{1,3}(?:[.,]\d+)?", " ", line)
        nums = [parse_number(tok) for tok in re.findall(r"-?\d{1,4}(?:[.,]\d{1,3})?", cleaned)]
        nums = [n for n in nums if n is not None and -100.0 <= n <= 3500.0]
        if nums:
            points.append(
                ElevationPoint(
                    kp_m=round(kp, 2),
                    ground_elev_m=round(nums[0], 3),
                    pipe_elev_m=round(nums[1], 3) if len(nums) > 1 else None,
                    source_file=filename,
                    confidence=0.72,
                )
            )
    return points


def _extract_some_curves_from_text(text: str) -> list[HorizontalCurve]:
    """Extract horizontal curve (SOME / S.N) entries when a curve table is present in PDF/OCR text."""
    curves: list[HorizontalCurve] = []
    some_re = re.compile(r"\b(?:SOME|S\.?\s*)(\d{1,4})\b", re.I)
    for line in text.splitlines():
        m_some = some_re.search(line)
        kp = parse_kp_to_m(line)
        if not m_some or kp is None:
            continue
        nums = [parse_number(tok) for tok in re.findall(r"\d{3,8}(?:[.,]\d+)?", line)]
        east = next((n for n in nums if n and 200_000.0 <= n <= 850_000.0), None)
        north = next((n for n in nums if n and 3_800_000.0 <= n <= 4_800_000.0), None)
        if east is not None and north is not None:
            curves.append(
                HorizontalCurve(
                    some_no=f"S.{m_some.group(1)}",
                    kp_m=round(kp, 2),
                    easting_m=east,
                    northing_m=north,
                )
            )
    return curves


def _extract_wt_band_from_words(
    words: list[tuple],
    filename: str,
    min_kp: float,
    max_kp: float,
    od_mm: float | None,
    smys_mpa: float | None,
    grade: str | None,
) -> list[WallThicknessSegment]:
    """Extract horizontal profile-band 'ET KALINLIĞI (mm)' values and map them along KP."""
    if not words or max_kp <= min_kp:
        return []
    kp_clean = _find_best_kp_band(words, filename)
    if len(kp_clean) < 2:
        return []
    x0_kp, _, kp0 = kp_clean[0]
    x1_kp, _, kp1 = kp_clean[-1]
    if abs(x1_kp - x0_kp) < 20.0:
        return []
    slope = (kp1 - kp0) / (x1_kp - x0_kp)

    def _x_to_kp(x: float) -> float:
        kp = kp0 + (x - x0_kp) * slope
        return max(min_kp, min(max_kp, kp))

    anchors: list[tuple[float, float]] = []
    for w in words:
        t_up = str(w[4]).strip().upper()
        xc = 0.5 * (float(w[0]) + float(w[2]))
        yc = 0.5 * (float(w[1]) + float(w[3]))
        if xc <= x0_kp + 60.0 and ("KALINLIĞI" in t_up or "KALINLIGI" in t_up or "THICKNESS" in t_up):
            anchors.append((xc, yc))

    if not anchors:
        return []

    raw_wt_pts: list[tuple[float, float]] = []
    for _ax, ay in anchors:
        row_items: list[tuple[float, float]] = []
        for w in words:
            txt = str(w[4]).strip()
            if not txt or "+" in txt:
                continue
            xc = 0.5 * (float(w[0]) + float(w[2]))
            yc = 0.5 * (float(w[1]) + float(w[3]))
            if abs(yc - ay) > 18.0:
                continue
            if xc < x0_kp - 40.0 or xc > x1_kp + 40.0:
                continue
            val = parse_number(txt)
            if val is not None and 3.0 <= val <= 45.0:
                row_items.append((_x_to_kp(xc), val))
        if len(row_items) > len(raw_wt_pts):
            raw_wt_pts = row_items

    if not raw_wt_pts:
        return []

    raw_wt_pts.sort(key=lambda item: item[0])
    collapsed: list[tuple[float, float]] = []
    for kp_w, wt in raw_wt_pts:
        if not collapsed or abs(collapsed[-1][1] - wt) > 0.05:
            collapsed.append((kp_w, wt))

    segments: list[WallThicknessSegment] = []
    if len(collapsed) == 1:
        segments.append(
            WallThicknessSegment(
                start_kp_m=round(min_kp, 2),
                end_kp_m=round(max_kp, 2),
                wall_thickness_mm=collapsed[0][1],
                od_mm=od_mm,
                smys_mpa=smys_mpa,
                material_grade=grade or "",
                confidence=0.88,
            )
        )
    else:
        boundaries = [min_kp]
        for i in range(len(collapsed) - 1):
            boundaries.append(0.5 * (collapsed[i][0] + collapsed[i + 1][0]))
        boundaries.append(max_kp)
        for i, (_, wt) in enumerate(collapsed):
            s_k = round(boundaries[i], 2)
            e_k = round(boundaries[i + 1], 2)
            if e_k > s_k:
                segments.append(
                    WallThicknessSegment(
                        start_kp_m=s_k,
                        end_kp_m=e_k,
                        wall_thickness_mm=wt,
                        od_mm=od_mm,
                        smys_mpa=smys_mpa,
                        material_grade=grade or "",
                        confidence=0.85,
                    )
                )
    return segments


def _extract_metadata_from_text(
    text: str, min_kp: float, max_kp: float, feature_text: str | None = None
) -> tuple[
    float | None,
    float | None,
    str | None,
    float | None,
    list[WallThicknessSegment],
    list[LocationClassZone],
    list[SpecialFeature],
    list[WaterSourcePoint],
    list[str],
]:
    text = normalize_turkish_mojibake(text)
    if feature_text is not None:
        feature_text = normalize_turkish_mojibake(feature_text)
    od_mm = None
    smys_mpa = None
    grade = None
    design_p = None
    meta_warnings: list[str] = []

    od_mm = extract_od_mm_from_text(text)
    m_smys = SMYS_PATTERN.search(text)
    if m_smys:
        smys_mpa = parse_number(m_smys.group(1))
    m_grade = GRADE_PATTERN.search(text)
    if m_grade:
        grade = m_grade.group(1).upper()
    if smys_mpa is None and grade is not None:
        smys_mpa = infer_smys_from_grade(grade)
    m_dp = DESIGN_P_PATTERN.search(text)
    if m_dp:
        design_p = parse_number(m_dp.group(1))

    wt_vals: list[float] = []
    for m in LABELED_WT_PATTERN.finditer(text):
        val = parse_number(m.group(1))
        if val and 2.0 <= val <= 60.0 and all(abs(val - existing) > 0.05 for existing in wt_vals):
            wt_vals.append(val)

    wt_segments: list[WallThicknessSegment] = []
    if len(wt_vals) == 1 and max_kp > min_kp:
        wt_segments.append(
            WallThicknessSegment(
                start_kp_m=min_kp,
                end_kp_m=max_kp,
                wall_thickness_mm=wt_vals[0],
                od_mm=od_mm,
                smys_mpa=smys_mpa,
                material_grade=grade or "",
                confidence=0.85,
            )
        )
    elif len(wt_vals) > 1 and max_kp > min_kp:
        step = (max_kp - min_kp) / len(wt_vals)
        meta_warnings.append(
            f"PDF içinde {len(wt_vals)} farklı et kalınlığı ({', '.join(f'{w:.1f}' for w in wt_vals)} mm) bulundu "
            "ancak geçiş KP'leri ayrıştırılamadı; doğrulama ekranından geçiş KP'lerini kontrol edin."
        )
        for idx, wt in enumerate(wt_vals):
            wt_segments.append(
                WallThicknessSegment(
                    start_kp_m=round(min_kp + idx * step, 2),
                    end_kp_m=round(min_kp + (idx + 1) * step, 2),
                    wall_thickness_mm=wt,
                    od_mm=od_mm,
                    smys_mpa=smys_mpa,
                    material_grade=grade or "",
                    confidence=0.55,
                )
            )

    class_zones: list[LocationClassZone] = []
    m_cls = CLASS_PATTERN.search(text)
    if m_cls and max_kp > min_kp:
        c_val = int(m_cls.group(2) or m_cls.group(1))
        class_zones.append(
            LocationClassZone(start_kp_m=min_kp, end_kp_m=max_kp, location_class=c_val, confidence=0.8)
        )

    features: list[SpecialFeature] = []
    water_sources: list[WaterSourcePoint] = []
    for line in (feature_text if feature_text is not None else text).splitlines():
        cls_info = classify_feature_text(line)
        if not cls_info:
            continue
        ftype, force_split, forbid_header = cls_info
        kp = parse_kp_to_m(line)
        if kp is None:
            # Skip un-KPed legend/title-block lines instead of placing phantom crossings
            continue
        prot_code = extract_protection_code(line)
        features.append(
            SpecialFeature(
                kp_start_m=kp,
                kp_end_m=kp,
                feature_type=ftype,
                name=line.strip()[:60],
                typical_ref=prot_code,
                protection_type=prot_code,
                force_split=force_split,
                forbid_header=forbid_header,
                confidence=0.72,
            )
        )
        if ftype == "wet_stream":
            water_sources.append(WaterSourcePoint(kp_m=kp, name=line.strip()[:45], has_road_access=True))

    features = deduplicate_features(features, kp_tol_m=45.0)
    return od_mm, smys_mpa, grade, design_p, wt_segments, class_zones, features, water_sources, meta_warnings


def parse_pdf_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse vector, scanned, or mixed PDF plan-profile sheets (tiled offline OCR fallback)."""
    path = Path(file_path)
    filename = original_name or path.name

    all_text_parts: list[str] = []
    feature_text_parts: list[str] = []
    all_vector_words: list[tuple] = []
    points: list[ElevationPoint] = []
    direct_wt_segs: list[WallThicknessSegment] = []
    direct_features: list[SpecialFeature] = []
    direct_waters: list[WaterSourcePoint] = []
    warnings: list[str] = []
    has_vector_pts = False
    has_ocr_pts = False
    has_hydrotest_scanned_pages = False
    detected_section_names: list[str] = []
    fallback_od_mm: float | None = None
    fallback_default_wt: float | None = None
    fallback_smys_mpa: float | None = None
    fallback_grade: str | None = None
    fallback_design_p: float | None = None
    max_pages = 500

    with fitz.open(str(path)) as doc:
        if doc.is_encrypted:
            raise ValueError(f"Şifreli PDF okunamadı: {filename}")

        total_pages = len(doc)
        if total_pages > max_pages:
            warnings.append(
                f"{filename}: PDF {total_pages} sayfa içeriyor; ilk {max_pages} sayfa işlendi."
            )

        n_pages_work = min(total_pages, max_pages)
        _progress.report_pages(0, n_pages_work)
        for page_idx in range(n_pages_work):
            _progress.report_pages(page_idx, n_pages_work)
            page = doc[page_idx]
            txt = normalize_turkish_mojibake(page.get_text("text") or "")
            if len(txt.strip()) >= 40:
                # Transform words into visual rotated page.rect coordinates (fixes AutoCAD rotation=90/180/270 PDFs)
                words = _normalized_page_words(page)
                all_vector_words.extend(words)
                rect = page.rect
                page_txt = _words_to_visual_lines(words) if (page.rotation % 360) != 0 and words else txt
                filtered_words = [
                    w for w in words
                    if not (w[0] > rect.width * 0.72 and w[1] > rect.height * 0.72 and len(page_txt) > 300)
                ]
                all_text_parts.append(page_txt)
                word_tokens = [
                    OcrToken(
                        text=str(w[4]),
                        confidence=0.88,
                        x0=float(w[0]),
                        y0=float(w[1]),
                        x1=float(w[2]),
                        y1=float(w[3]),
                    )
                    for w in filtered_words
                ]
                feature_text_parts.append(
                    _words_to_visual_lines(filtered_words, max_x_gap=60.0) if filtered_words else page_txt
                )

                draw_count = len(page.get_drawings())
                warn_start_idx = len(warnings)
                page_got_vec_pts = False

                def _accept_shx_candidate(cands: list[ElevationPoint], extra_warns: list[str] | None = None) -> bool:
                    if not cands:
                        return False
                    cands_clean, san_warns = sanitize_profile_points(cands, filename)
                    kp_span = (
                        max(p.kp_m for p in cands_clean) - min(p.kp_m for p in cands_clean)
                        if cands_clean
                        else 0.0
                    )
                    elev_spread = (
                        max(p.ground_elev_m for p in cands_clean) - min(p.ground_elev_m for p in cands_clean)
                        if cands_clean
                        else 0.0
                    )
                    if draw_count > 5000 and (
                        len(cands_clean) < 15 or elev_spread > 1500.0 or kp_span > 30_000.0
                    ):
                        warnings.append(
                            f"{filename} (Sayfa {page_idx + 1}): Çizimdeki profil metinleri vektör çizgi (SHX) "
                            f"olarak gömülü olduğu için güvenilir KP-kot şeridi çıkarılamadı ({draw_count} vektör çizim)."
                        )
                        return False
                    if cands_clean:
                        points.extend(cands_clean)
                        if extra_warns:
                            warnings.extend(extra_warns)
                        warnings.extend(san_warns)
                        return True
                    return False

                band_pts = _extract_vector_text_bands_from_words(words, filename)
                if len(band_pts) >= 5 and _accept_shx_candidate(band_pts):
                    has_vector_pts = True
                    page_got_vec_pts = True
                elif not (draw_count > 5000 and len(band_pts) >= 5):
                    pts, warn = _extract_vector_profile_from_page(page, filename, words=words)
                    if len(pts) >= 2 and _accept_shx_candidate(pts, warn):
                        has_vector_pts = True
                        page_got_vec_pts = True
                    else:
                        col_pts = _extract_columnar_km_kot_table(words, filename)
                        if len(col_pts) >= 2 and _accept_shx_candidate(col_pts):
                            has_vector_pts = True
                            page_got_vec_pts = True
                        elif draw_count <= 5000:
                            cand_pts, _, _, _, _ = extract_profile_from_tokens(word_tokens, filename)
                            if len(cand_pts) < 2:
                                cand_pts = _extract_tabular_lines(page_txt, filename)
                            if cand_pts and _accept_shx_candidate(cand_pts):
                                has_vector_pts = True
                                page_got_vec_pts = True

                if not page_got_vec_pts and draw_count > 5000:
                    ocr_band_pts, ocr_band_txt, ocr_san_warns, _eng = _ocr_pdf_profile_band(page, filename)
                    if len(ocr_band_pts) >= 5:
                        del warnings[warn_start_idx:]
                        points.extend(ocr_band_pts)
                        has_ocr_pts = True
                        if ocr_band_txt:
                            all_text_parts.append(ocr_band_txt)
                            feature_text_parts.append(ocr_band_txt)
                        warnings.extend(ocr_san_warns)
                        warnings.append(
                            f"{filename} (Sayfa {page_idx + 1}): SHX vektör çizimli profil bandı "
                            f"yüksek çözünürlüklü parçalı OCR ile okundu ({len(ocr_band_pts)} nokta)."
                        )
            else:
                # Scanned PDF -> dynamic DPI scaling to cap A0/A1 page RAM, then offline OCR
                rect = page.rect
                if run_offline_ocr_on_image_bytes is not _DEFAULT_OCR_TEXT_FN:
                    est_px = max(1.0, (rect.width * 220.0 / 72.0) * (rect.height * 220.0 / 72.0))
                    render_dpi = 220 if est_px <= 36_000_000 else max(110, int(220.0 * math.sqrt(36_000_000.0 / est_px)))
                    pix = page.get_pixmap(dpi=render_dpi)
                    png_bytes = pix.tobytes("png")
                    ocr_text = run_offline_ocr_on_image_bytes(png_bytes)
                    if ocr_text:
                        all_text_parts.append(ocr_text)
                        feature_text_parts.append(ocr_text)
                        tab_pts = _extract_tabular_lines(ocr_text, filename)
                        if tab_pts:
                            tab_pts, san_warns = sanitize_profile_points(tab_pts, filename)
                            if tab_pts:
                                points.extend(tab_pts)
                                warnings.extend(san_warns)
                                has_ocr_pts = True
                else:
                    rect = page.rect
                    handled_scanned_special = False
                    rot_deg = 0
                    oriented_img: Image.Image | None = None
                    if run_offline_ocr_tokens is _DEFAULT_OCR_TOKENS_FN:
                        # Orientation-aware preflight when portrait scan or fast meta render detects rotated/graphical sheet
                        preflight_dpi = 200 if rect.height > rect.width else 140
                        est_pf_px = max(1.0, (rect.width * preflight_dpi / 72.0) * (rect.height * preflight_dpi / 72.0))
                        pf_dpi = preflight_dpi if est_pf_px <= 24_000_000 else max(90, int(preflight_dpi * math.sqrt(24_000_000.0 / est_pf_px)))
                        pf_pix = page.get_pixmap(dpi=pf_dpi, alpha=False)
                        with Image.open(io.BytesIO(pf_pix.tobytes("png"))) as raw_pf:
                            raw_rgb = raw_pf.convert("RGB")
                            pf_img = ImageOps.autocontrast(raw_rgb, cutoff=1)
                        oriented_img, rot_deg, pf_tokens, _pf_eng, pf_warn = auto_orient_scanned_page(pf_img)
                        raw_oriented_img = raw_rgb if rot_deg == 0 else raw_rgb.rotate(rot_deg, expand=True)
                        _progress.report_engine(_pf_eng)
                        if rot_deg:
                            _progress.report_orientation(rot_deg)
                        if is_hydrotest_section_profile(pf_tokens):
                            sub_sheet = parse_hydrotest_section_profile_image(
                                oriented_img,
                                filename,
                                page_idx=page_idx,
                                initial_tokens=pf_tokens,
                                raw_rgb_img=raw_oriented_img,
                            )
                            points.extend(sub_sheet.points)
                            direct_wt_segs.extend(sub_sheet.wt_segments)
                            direct_features.extend(sub_sheet.features)
                            direct_waters.extend(sub_sheet.water_sources)
                            warnings.extend(sub_sheet.warnings)
                            if sub_sheet.section_name:
                                detected_section_names.append(sub_sheet.section_name)
                            fallback_od_mm = fallback_od_mm or sub_sheet.od_mm
                            fallback_default_wt = fallback_default_wt or sub_sheet.default_wall_thickness_mm
                            fallback_smys_mpa = fallback_smys_mpa or sub_sheet.smys_mpa
                            fallback_grade = fallback_grade or sub_sheet.material_grade
                            fallback_design_p = fallback_design_p or sub_sheet.design_pressure_bar
                            if pf_tokens:
                                pf_txt = tokens_to_lines(pf_tokens)
                                all_text_parts.append(pf_txt)
                            has_ocr_pts = has_ocr_pts or bool(sub_sheet.points)
                            has_hydrotest_scanned_pages = True
                            handled_scanned_special = True
                        elif rot_deg != 0:
                            ow, oh = oriented_img.size
                            rot_band = oriented_img.crop((int(ow * 0.03), int(oh * 0.60), int(ow * 0.92), int(oh * 0.94)))
                            band_tokens, _eng_b, _wb = ocr_profile_band_image(rot_band)
                            if band_tokens:
                                sp_pts, _, _, _, _ = extract_profile_from_tokens(band_tokens, filename)
                                clean_pts, san_warns = sanitize_profile_points(sp_pts, filename)
                                if len(clean_pts) >= 5:
                                    points.extend(clean_pts)
                                    has_ocr_pts = True
                                    band_txt = tokens_to_lines(band_tokens)
                                    all_text_parts.append(band_txt)
                                    feature_text_parts.append(band_txt)
                                    if pf_tokens:
                                        all_text_parts.append(tokens_to_lines(pf_tokens))
                                    warnings.extend(san_warns)
                                    handled_scanned_special = True

                    if not handled_scanned_special:
                        # Classic landscape plan-profile: high-DPI orientation-aware tiled profile-band OCR
                        band_pts, band_txt, band_warns, _eng = _ocr_pdf_profile_band(page, filename)
                        if len(band_pts) >= 5:
                            points.extend(band_pts)
                            has_ocr_pts = True
                            if band_txt:
                                all_text_parts.append(band_txt)
                                feature_text_parts.append(band_txt)
                            warnings.extend(band_warns)
                            # Fast full-page render (<= 16M px) to extract title-block metadata (OD/SMYS/Grade/DP)
                            est_meta_px = max(1.0, (rect.width * 120.0 / 72.0) * (rect.height * 120.0 / 72.0))
                            meta_dpi = 120 if est_meta_px <= 16_000_000 else max(72, int(120.0 * math.sqrt(16_000_000.0 / est_meta_px)))
                            meta_pix = page.get_pixmap(dpi=meta_dpi)
                            meta_tokens, _, _ = run_offline_ocr_tokens(meta_pix.tobytes("png"))
                            if meta_tokens:
                                meta_lines = tokens_to_lines(meta_tokens)
                                all_text_parts.append(meta_lines)
                                feature_text_parts.append(meta_lines)
                        else:
                            est_px = max(1.0, (rect.width * 220.0 / 72.0) * (rect.height * 220.0 / 72.0))
                            render_dpi = 220 if est_px <= 36_000_000 else max(110, int(220.0 * math.sqrt(36_000_000.0 / est_px)))
                            pix = page.get_pixmap(dpi=render_dpi)
                            raw_bytes = pix.tobytes("png")
                            if rot_deg != 0:
                                with Image.open(io.BytesIO(raw_bytes)) as _raw_img:
                                    _rot_hi = _raw_img.convert("RGB").rotate(rot_deg, expand=True)
                                buf = io.BytesIO()
                                _rot_hi.save(buf, format="PNG")
                                raw_bytes = buf.getvalue()
                            ocr_tokens, _eng, ocr_warn = run_offline_ocr_tokens(raw_bytes)
                            if ocr_tokens:
                                grouped_lines = tokens_to_lines(ocr_tokens)
                                all_text_parts.append(grouped_lines)
                                feature_text_parts.append(grouped_lines)
                                sp_pts, _, _, _, _ = extract_profile_from_tokens(ocr_tokens, filename)
                                cand_pts = sp_pts if len(sp_pts) >= 2 else _extract_tabular_lines(grouped_lines, filename)
                                if cand_pts:
                                    cand_pts, san_warns = sanitize_profile_points(cand_pts, filename)
                                    if cand_pts:
                                        points.extend(cand_pts)
                                        warnings.extend(san_warns)
                                        has_ocr_pts = True
                            elif ocr_warn:
                                warnings.append(f"{filename} (Sayfa {page_idx + 1}): {ocr_warn}")

    if has_vector_pts and has_ocr_pts:
        parser_mode = "pdf_mixed"
    elif has_ocr_pts:
        parser_mode = "pdf_ocr"
    elif has_vector_pts:
        parser_mode = "pdf_vector"
    else:
        parser_mode = "pdf_vector"

    combined_text = "\n".join(all_text_parts)
    if feature_text_parts:
        combined_feature_text = "\n".join(feature_text_parts)
    elif has_hydrotest_scanned_pages:
        combined_feature_text = ""
    else:
        combined_feature_text = combined_text
    if not points:
        warnings.append(
            f"{filename}: PDF içinden doğrudan KP-kot dizisi çıkarılamadı; doğrulama ekranında kontrol edin veya Excel/DXF yükleyin."
        )

    # Deduplicate shared boundary KPs across multi-page sheets (keep higher-confidence reading)
    if points:
        deduped_pts: list[ElevationPoint] = []
        for p in sorted(points, key=lambda x: (x.kp_m, -x.confidence)):
            if deduped_pts and abs(p.kp_m - deduped_pts[-1].kp_m) <= 0.1:
                continue
            deduped_pts.append(p)
        points = deduped_pts

    min_kp = min((p.kp_m for p in points), default=0.0)
    max_kp = max((p.kp_m for p in points), default=0.0)
    od_mm, smys_mpa, grade, design_p, wt_segs, cls_zones, feats, waters, meta_warns = _extract_metadata_from_text(
        combined_text, min_kp, max_kp, feature_text=combined_feature_text
    )
    od_mm = od_mm or fallback_od_mm
    smys_mpa = smys_mpa or fallback_smys_mpa
    grade = grade or fallback_grade
    design_p = design_p or fallback_design_p
    text_wt_vals = [
        parse_number(m.group(1))
        for m in LABELED_WT_PATTERN.finditer(combined_text)
    ]
    text_wt_vals = [w for w in text_wt_vals if w is not None and 2.0 <= w <= 60.0]
    default_wt_mm = fallback_default_wt or (text_wt_vals[0] if len(set(round(w, 2) for w in text_wt_vals)) == 1 else None)
    if direct_wt_segs:
        # Sort and merge touching identical WT segments across sequential pages
        merged_wt: list[WallThicknessSegment] = []
        for seg in sorted(direct_wt_segs, key=lambda s: (s.start_kp_m, s.end_kp_m)):
            s_kp = seg.start_kp_m
            if merged_wt and s_kp < merged_wt[-1].end_kp_m:
                s_kp = merged_wt[-1].end_kp_m
            if seg.end_kp_m <= s_kp + 0.05:
                continue
            if (
                merged_wt
                and abs(merged_wt[-1].wall_thickness_mm - seg.wall_thickness_mm) < 1e-6
                and abs(merged_wt[-1].end_kp_m - s_kp) <= 0.5
            ):
                merged_wt[-1] = WallThicknessSegment(
                    start_kp_m=merged_wt[-1].start_kp_m,
                    end_kp_m=seg.end_kp_m,
                    wall_thickness_mm=seg.wall_thickness_mm,
                    od_mm=od_mm,
                    smys_mpa=smys_mpa,
                    material_grade=grade or "",
                    confidence=min(merged_wt[-1].confidence, seg.confidence),
                )
            else:
                merged_wt.append(
                    WallThicknessSegment(
                        start_kp_m=round(s_kp, 2),
                        end_kp_m=seg.end_kp_m,
                        wall_thickness_mm=seg.wall_thickness_mm,
                        od_mm=od_mm,
                        smys_mpa=smys_mpa,
                        material_grade=grade or "",
                        confidence=seg.confidence,
                    )
                )
        wt_segs = merged_wt
    elif not wt_segs and all_vector_words and max_kp > min_kp:
        wt_segs = _extract_wt_band_from_words(
            all_vector_words, filename, min_kp, max_kp, od_mm, smys_mpa, grade
        )
    if direct_features:
        feats = deduplicate_features(direct_features + feats, kp_tol_m=15.0)
    if direct_waters:
        seen_waters: list[WaterSourcePoint] = []
        for w_pt in sorted(direct_waters + waters, key=lambda x: x.kp_m):
            if seen_waters and abs(w_pt.kp_m - seen_waters[-1].kp_m) <= 15.0:
                continue
            seen_waters.append(w_pt)
        waters = seen_waters
    warnings.extend(meta_warns)
    curves = _extract_some_curves_from_text(combined_text)
    if len(curves) < 2 and all_vector_words:
        table_curves = _extract_some_table_from_words(all_vector_words, filename, min_kp, max_kp)
        if len(table_curves) > len(curves):
            curves = table_curves

    if points:
        confidence = round(sum(p.confidence for p in points) / len(points), 3)
        if has_ocr_pts and confidence < 0.75:
            warnings.append(
                f"{filename}: Taranmış PDF OCR ortalama güveni düşük (%{confidence * 100:.0f}); KP-kot değerlerini kontrol edin."
            )
    else:
        confidence = 0.3

    return ParsedSheet(
        filename=filename,
        file_type="pdf",
        parser_mode=parser_mode,
        section_name=detected_section_names[0] if len(detected_section_names) == 1 else "",
        points=sorted(points, key=lambda p: p.kp_m),
        wt_segments=wt_segs,
        class_zones=cls_zones,
        features=feats,
        water_sources=waters,
        horizontal_curves=curves,
        od_mm=od_mm,
        default_wall_thickness_mm=default_wt_mm or (wt_segs[0].wall_thickness_mm if wt_segs else None),
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
        confidence=confidence,
        warnings=warnings,
    )


def parse_pdf_to_section_sheets(
    file_path: str | Path, original_name: str | None = None
) -> list[ParsedSheet]:
    """
    Parse a PDF into per-section ParsedSheets when the PDF contains multiple
    scanned Hydrostatic Test Section Profile pages; otherwise return [parse_pdf_file(...)].
    """
    path = Path(file_path)
    filename = original_name or path.name
    if run_offline_ocr_tokens is not _DEFAULT_OCR_TOKENS_FN or run_offline_ocr_on_image_bytes is not _DEFAULT_OCR_TEXT_FN:
        return [parse_pdf_file(path, original_name=original_name)]

    section_sheets: list[ParsedSheet] = []
    with fitz.open(str(path)) as doc:
        if doc.is_encrypted:
            raise ValueError(f"Şifreli PDF okunamadı: {filename}")
        total_pages = min(len(doc), 500)
        if total_pages <= 1:
            return [parse_pdf_file(path, original_name=original_name)]

        # Quick check on first page: if vector text exists, use standard single-sheet parser
        _progress.report_pages(0, total_pages)
        for page_idx in range(total_pages):
            _progress.report_pages(page_idx, total_pages)
            page = doc[page_idx]
            txt = normalize_turkish_mojibake(page.get_text("text") or "")
            if len(txt.strip()) >= 40:
                return [parse_pdf_file(path, original_name=original_name)]

            rect = page.rect
            preflight_dpi = 200 if rect.height > rect.width else 140
            est_pf_px = max(1.0, (rect.width * preflight_dpi / 72.0) * (rect.height * preflight_dpi / 72.0))
            pf_dpi = preflight_dpi if est_pf_px <= 24_000_000 else max(90, int(preflight_dpi * math.sqrt(24_000_000.0 / est_pf_px)))
            pf_pix = page.get_pixmap(dpi=pf_dpi, alpha=False)
            with Image.open(io.BytesIO(pf_pix.tobytes("png"))) as raw_pf:
                raw_rgb = raw_pf.convert("RGB")
                pf_img = ImageOps.autocontrast(raw_rgb, cutoff=1)
            oriented_img, _rot_deg, pf_tokens, _pf_eng, _pf_warn = auto_orient_scanned_page(pf_img)
            raw_oriented_img = raw_rgb if _rot_deg == 0 else raw_rgb.rotate(_rot_deg, expand=True)
            _progress.report_engine(_pf_eng)
            if _rot_deg:
                _progress.report_orientation(_rot_deg)
            if not is_hydrotest_section_profile(pf_tokens):
                return [parse_pdf_file(path, original_name=original_name)]

            sub = parse_hydrotest_section_profile_image(
                oriented_img,
                filename,
                page_idx=page_idx,
                initial_tokens=pf_tokens,
                raw_rgb_img=raw_oriented_img,
            )
            sub = sub.model_copy(
                update={
                    "file_type": "pdf",
                    "parser_mode": "pdf_ocr",
                    "section_name": sub.section_name or f"{Path(filename).stem} (Sayfa {page_idx + 1})",
                }
            )
            section_sheets.append(sub)

    return section_sheets or [parse_pdf_file(path, original_name=original_name)]
