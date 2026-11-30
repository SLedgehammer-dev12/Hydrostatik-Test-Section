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
    LABELED_WT_PATTERN,
    OD_PATTERN,
    SMYS_PATTERN,
    OcrToken,
    ParsedSheet,
    classify_feature_text,
    extract_profile_from_tokens,
    parse_kp_to_m,
    parse_number,
)
from .image_parser import (
    _DEFAULT_OCR_TEXT_FN,
    run_offline_ocr_on_image_bytes,
    run_offline_ocr_tokens,
    tokens_to_lines,
)


def _extract_vector_profile_from_page(
    page: fitz.Page, filename: str
) -> tuple[list[ElevationPoint], list[str]]:
    """Calibrate KP (x) and Elevation (y) axes from vector PDF words & drawings."""
    words = page.get_text("words")  # (x0, y0, x1, y1, word, block, line, word_no)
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

    best_pts: list[tuple[float, float]] = []
    for d in page.get_drawings():
        rect = d.get("rect")
        if not rect:
            continue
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
                x1, y1 = float(it[1].x), float(it[1].y)
                x2, y2 = float(it[2].x), float(it[2].y)
                if diag_only and (abs(x2 - x1) <= 0.4 or abs(y2 - y1) <= 0.4):
                    continue
                pts.append((x1, y1))
                pts.append((x2, y2))
            elif kind == "c":
                pts.append((float(it[1].x), float(it[1].y)))
                pts.append((float(it[4].x), float(it[4].y)))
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

    m_od = OD_PATTERN.search(text)
    if m_od:
        od_mm = parse_number(m_od.group(1))
    m_smys = SMYS_PATTERN.search(text)
    if m_smys:
        smys_mpa = parse_number(m_smys.group(1))
    m_grade = GRADE_PATTERN.search(text)
    if m_grade:
        grade = m_grade.group(1).upper()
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
                # Filter out bottom-right title-block/antet text for crossing feature matching while keeping full metadata text
                words = page.get_text("words") or []
                rect = page.rect
                filtered_words = [
                    w for w in words
                    if not (w[0] > rect.width * 0.72 and w[1] > rect.height * 0.72 and len(txt) > 300)
                ]
                all_text_parts.append(txt)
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
                feature_text_parts.append(tokens_to_lines(word_tokens) if word_tokens else txt)

                pts, warn = _extract_vector_profile_from_page(page, filename)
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
                            tab_pts = _extract_tabular_lines(txt, filename)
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
