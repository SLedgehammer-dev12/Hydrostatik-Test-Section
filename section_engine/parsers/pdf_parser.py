from __future__ import annotations

import math
import re
from pathlib import Path

import fitz  # PyMuPDF

from section_engine.domain.models import (
    ElevationPoint,
    HorizontalCurve,
    LocationClassZone,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
)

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
    extract_od_mm_from_text,
    extract_profile_from_tokens,
    infer_smys_from_grade,
    is_interdistance_or_depth_band,
    parse_kp_to_m,
    parse_number,
)
from .image_parser import (
    _DEFAULT_OCR_TEXT_FN,
    run_offline_ocr_on_image_bytes,
    run_offline_ocr_tokens,
    tokens_to_lines,
)


def _normalized_page_words(page: fitz.Page) -> list[tuple]:
    """Return page words transformed into visual (rotated) page.rect coordinates."""
    raw = page.get_text("words") or []
    if not raw or (page.rotation % 360) == 0:
        return raw
    mat = page.rotation_matrix
    out: list[tuple] = []
    for w in raw:
        r = fitz.Rect(w[:4]) * mat
        out.append((float(r.x0), float(r.y0), float(r.x1), float(r.y1), w[4], w[5], w[6], w[7]))
    return out


def _words_to_visual_lines(words: list[tuple], tol_y: float = 4.5) -> str:
    """Group PDF words by visual Y baseline into readable horizontal text lines."""
    if not words:
        return ""
    rows: list[tuple[float, list[tuple[float, str]]]] = []
    for w in sorted(words, key=lambda it: (0.5 * (it[1] + it[3]), 0.5 * (it[0] + it[2]))):
        xc = 0.5 * (float(w[0]) + float(w[2]))
        yc = 0.5 * (float(w[1]) + float(w[3]))
        txt = str(w[4]).strip()
        if not txt:
            continue
        if not rows or abs(yc - rows[-1][0]) > tol_y:
            rows.append((yc, [(xc, txt)]))
        else:
            rows[-1][1].append((xc, txt))
            n = len(rows[-1][1])
            rows[-1] = (((rows[-1][0] * (n - 1)) + yc) / n, rows[-1][1])
    return "\n".join(
        " ".join(tok for _, tok in sorted(bucket, key=lambda pair: pair[0]))
        for _, bucket in rows
    )


def _extract_vector_text_bands_from_words(
    words: list[tuple], filename: str
) -> list[ElevationPoint]:
    """Extract exact numerical KP -> ground/pipe elevations from horizontal PDF profile bands."""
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
            if abs(item[1] - row[0][1]) <= 4.5:
                row.append(item)
                placed = True
                break
        if not placed:
            kp_rows.append([item])

    best_kp_row = max(kp_rows, key=len)
    if len(best_kp_row) < 5:
        return []
    best_kp_row.sort(key=lambda t: t[0])
    # Filter to strictly monotonic forward progression (drops duplicate stray headers)
    kp_clean: list[tuple[float, float, float]] = [best_kp_row[0]]
    for x, y, kp in best_kp_row[1:]:
        if x > kp_clean[-1][0] + 1.0 and kp >= kp_clean[-1][2] - 5.0:
            kp_clean.append((x, y, kp))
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
        if abs(yc - kp_row_y) <= 4.5 or abs(yc - kp_row_y) > 400.0:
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
        # Remove the KP token and parse elevation candidate
        cleaned = re.sub(r"-?\d{1,3}\s*\+\s*\d{1,3}(?:[.,]\d+)?", " ", line, count=1)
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
        features.append(
            SpecialFeature(
                kp_start_m=kp,
                kp_end_m=kp,
                feature_type=ftype,
                name=line.strip()[:60],
                force_split=force_split,
                forbid_header=forbid_header,
                confidence=0.72,
            )
        )
        if ftype == "wet_stream":
            water_sources.append(WaterSourcePoint(kp_m=kp, name=line.strip()[:45], has_road_access=True))

    return od_mm, smys_mpa, grade, design_p, wt_segments, class_zones, features, water_sources, meta_warnings


def parse_pdf_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse vector, scanned, or mixed PDF plan-profile sheets (tiled offline OCR fallback)."""
    path = Path(file_path)
    filename = original_name or path.name

    all_text_parts: list[str] = []
    feature_text_parts: list[str] = []
    all_vector_words: list[tuple] = []
    points: list[ElevationPoint] = []
    warnings: list[str] = []
    has_vector_pts = False
    has_ocr_pts = False
    max_pages = 500

    with fitz.open(str(path)) as doc:
        if doc.is_encrypted:
            raise ValueError(f"Şifreli PDF okunamadı: {filename}")

        total_pages = len(doc)
        if total_pages > max_pages:
            warnings.append(
                f"{filename}: PDF {total_pages} sayfa içeriyor; ilk {max_pages} sayfa işlendi."
            )

        for page_idx in range(min(total_pages, max_pages)):
            page = doc[page_idx]
            txt = page.get_text("text") or ""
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
                feature_text_parts.append(_words_to_visual_lines(filtered_words) if filtered_words else page_txt)

                band_pts = _extract_vector_text_bands_from_words(words, filename)
                if len(band_pts) >= 5:
                    points.extend(band_pts)
                    has_vector_pts = True
                else:
                    pts, warn = _extract_vector_profile_from_page(page, filename, words=words)
                    if len(pts) >= 2:
                        points.extend(pts)
                        warnings.extend(warn)
                        has_vector_pts = True
                    else:
                        col_pts = _extract_columnar_km_kot_table(words, filename)
                        if len(col_pts) >= 2:
                            points.extend(col_pts)
                            has_vector_pts = True
                        else:
                            sp_pts, _, _, _, _ = extract_profile_from_tokens(word_tokens, filename)
                            if len(sp_pts) >= 2:
                                points.extend(sp_pts)
                                has_vector_pts = True
                            else:
                                tab_pts = _extract_tabular_lines(page_txt, filename)
                                if tab_pts:
                                    points.extend(tab_pts)
                                    has_vector_pts = True
            else:
                # Scanned PDF -> dynamic DPI scaling to cap A0/A1 page RAM, then offline OCR
                rect = page.rect
                est_px = max(1.0, (rect.width * 220.0 / 72.0) * (rect.height * 220.0 / 72.0))
                render_dpi = 220 if est_px <= 36_000_000 else max(110, int(220.0 * math.sqrt(36_000_000.0 / est_px)))
                pix = page.get_pixmap(dpi=render_dpi)
                png_bytes = pix.tobytes("png")
                if run_offline_ocr_on_image_bytes is not _DEFAULT_OCR_TEXT_FN:
                    ocr_text = run_offline_ocr_on_image_bytes(png_bytes)
                    if ocr_text:
                        all_text_parts.append(ocr_text)
                        feature_text_parts.append(ocr_text)
                        tab_pts = _extract_tabular_lines(ocr_text, filename)
                        if tab_pts:
                            points.extend(tab_pts)
                            has_ocr_pts = True
                else:
                    ocr_tokens, _eng, ocr_warn = run_offline_ocr_tokens(png_bytes)
                    if ocr_tokens:
                        grouped_lines = tokens_to_lines(ocr_tokens)
                        all_text_parts.append(grouped_lines)
                        feature_text_parts.append(grouped_lines)
                        sp_pts, _, _, _, _ = extract_profile_from_tokens(ocr_tokens, filename)
                        if len(sp_pts) >= 2:
                            points.extend(sp_pts)
                            has_ocr_pts = True
                        else:
                            tab_pts = _extract_tabular_lines(grouped_lines, filename)
                            if tab_pts:
                                points.extend(tab_pts)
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
    combined_feature_text = "\n".join(feature_text_parts) if feature_text_parts else combined_text
    if not points:
        warnings.append(
            f"{filename}: PDF içinden doğrudan KP-kot dizisi çıkarılamadı; doğrulama ekranında kontrol edin veya Excel/DXF yükleyin."
        )

    min_kp = min((p.kp_m for p in points), default=0.0)
    max_kp = max((p.kp_m for p in points), default=0.0)
    od_mm, smys_mpa, grade, design_p, wt_segs, cls_zones, feats, waters, meta_warns = _extract_metadata_from_text(
        combined_text, min_kp, max_kp, feature_text=combined_feature_text
    )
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
        points=sorted(points, key=lambda p: p.kp_m),
        wt_segments=wt_segs,
        class_zones=cls_zones,
        features=feats,
        water_sources=waters,
        horizontal_curves=curves,
        od_mm=od_mm,
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
        confidence=confidence,
        warnings=warnings,
    )
