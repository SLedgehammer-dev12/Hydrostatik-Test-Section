from __future__ import annotations

import re
from pathlib import Path

import fitz  # PyMuPDF

from section_engine.domain.models import (
    ElevationPoint,
    LocationClassZone,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
)

from .common import (
    CLASS_PATTERN,
    DESIGN_P_PATTERN,
    GRADE_PATTERN,
    OD_PATTERN,
    SMYS_PATTERN,
    WT_PATTERN,
    ParsedSheet,
    classify_feature_text,
    parse_kp_to_m,
    parse_number,
)
from .image_parser import run_offline_ocr_on_image_bytes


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
    x_min_tick, _, kp_min_tick = best_kp_row[0]
    x_max_tick, _, kp_max_tick = best_kp_row[-1]
    if abs(x_max_tick - x_min_tick) < 20.0 or kp_max_tick <= kp_min_tick:
        return ([], [])

    # 2. Locate vertical elevation axis ticks to the left of x_min_tick (or near left edge)
    elev_ticks: list[tuple[float, float]] = []  # (y_center, elev_m)
    for w in words:
        x_c = (w[0] + w[2]) * 0.5
        y_c = (w[1] + w[3]) * 0.5
        if x_c <= x_min_tick + 15.0 and y_c <= best_kp_row[0][1] + 25.0:
            val = parse_number(w[4])
            if val is not None and -200.0 <= val <= 4000.0 and "+" not in w[4]:
                elev_ticks.append((y_c, val))

    # Pick collinear vertical column of elevation ticks
    elev_cols: list[list[tuple[float, float]]] = []
    for y_c, val in elev_ticks:
        # match against x_c of corresponding word? We kept only (y_c, val); check monotonicity in Y
        pass

    # Re-filter with x coordinate so we cluster by x column
    elev_candidates: list[tuple[float, float, float]] = []
    for w in words:
        x_c = (w[0] + w[2]) * 0.5
        y_c = (w[1] + w[3]) * 0.5
        if x_c <= x_min_tick + 15.0 and y_c <= best_kp_row[0][1] + 30.0:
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

    best_elev_col = max(col_groups, key=len, default=[])
    # Verify elevation decreases as Y increases (PDF Y increases downward)
    best_elev_col.sort(key=lambda t: t[1])  # top (lowest Y, highest elev) to bottom (highest Y, lowest elev)
    if len(best_elev_col) < 2:
        return ([], [])
    y_top, elev_top = best_elev_col[0][1], best_elev_col[0][2]
    y_bot, elev_bot = best_elev_col[-1][1], best_elev_col[-1][2]
    if abs(y_bot - y_top) < 20.0 or elev_top <= elev_bot:
        return ([], [])

    # 3. Extract the longest vector path inside the chart bounding box
    chart_x0 = x_min_tick - 10.0
    chart_x1 = x_max_tick + 30.0
    chart_y0 = y_top - 15.0
    chart_y1 = best_kp_row[0][1] + 15.0

    best_pts: list[tuple[float, float]] = []
    for d in page.get_drawings():
        rect = d.get("rect")
        if not rect:
            continue
        if rect.x0 < chart_x0 - 30 or rect.x1 > chart_x1 + 30:
            continue
        if rect.y0 < chart_y0 - 30 or rect.y1 > chart_y1 + 30:
            continue
        pts: list[tuple[float, float]] = []
        for it in d.get("items", []):
            kind = it[0]
            if kind == "l":
                pts.append((float(it[1].x), float(it[1].y)))
                pts.append((float(it[2].x), float(it[2].y)))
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


def _extract_metadata_from_text(
    text: str, min_kp: float, max_kp: float
) -> tuple[
    float | None,
    float | None,
    str | None,
    float | None,
    list[WallThicknessSegment],
    list[LocationClassZone],
    list[SpecialFeature],
    list[WaterSourcePoint],
]:
    od_mm = None
    smys_mpa = None
    grade = None
    design_p = None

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
    for m in WT_PATTERN.finditer(text):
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
        # Evenly warn/segment if explicit transition KP wasn't paired in text
        step = (max_kp - min_kp) / len(wt_vals)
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
    for line in text.splitlines():
        cls_info = classify_feature_text(line)
        if not cls_info:
            continue
        ftype, force_split, forbid_header = cls_info
        kp = parse_kp_to_m(line)
        if kp is None:
            kp = 0.5 * (min_kp + max_kp)
        features.append(
            SpecialFeature(
                kp_start_m=kp,
                kp_end_m=kp,
                feature_type=ftype,
                name=line.strip()[:60],
                force_split=force_split,
                forbid_header=forbid_header,
                confidence=0.7,
            )
        )
        if ftype == "wet_stream":
            water_sources.append(WaterSourcePoint(kp_m=kp, name=line.strip()[:45], has_road_access=True))

    return od_mm, smys_mpa, grade, design_p, wt_segments, class_zones, features, water_sources


def parse_pdf_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse vector or scanned PDF plan-profile sheets (offline OCR fallback)."""
    path = Path(file_path)
    filename = original_name or path.name

    all_text_parts: list[str] = []
    vector_points: list[ElevationPoint] = []
    warnings: list[str] = []
    parser_mode = "pdf_vector"

    with fitz.open(str(path)) as doc:
        if doc.is_encrypted:
            raise ValueError(f"Şifreli PDF okunamadı: {filename}")

        for page_idx in range(min(len(doc), 15)):
            page = doc[page_idx]
            txt = page.get_text("text") or ""
            if len(txt.strip()) >= 40:
                all_text_parts.append(txt)
                pts, warn = _extract_vector_profile_from_page(page, filename)
                vector_points.extend(pts)
                warnings.extend(warn)
            else:
                # Scanned PDF -> render & offline OCR
                parser_mode = "pdf_ocr"
                pix = page.get_pixmap(dpi=220)
                ocr_text = run_offline_ocr_on_image_bytes(pix.tobytes("png"))
                if ocr_text:
                    all_text_parts.append(ocr_text)

    combined_text = "\n".join(all_text_parts)
    points = vector_points
    if len(points) < 2 and combined_text:
        points = _extract_tabular_lines(combined_text, filename)
        if points:
            parser_mode = f"{parser_mode}_tabular"

    if not points:
        warnings.append(
            f"{filename}: PDF içinden doğrudan KP-kot dizisi çıkarılamadı; doğrulama ekranında kontrol edin veya Excel/DXF yükleyin."
        )

    min_kp = min((p.kp_m for p in points), default=0.0)
    max_kp = max((p.kp_m for p in points), default=0.0)
    od_mm, smys_mpa, grade, design_p, wt_segs, cls_zones, feats, waters = _extract_metadata_from_text(
        combined_text, min_kp, max_kp
    )

    confidence = 0.85 if vector_points else (0.68 if points else 0.3)
    return ParsedSheet(
        filename=filename,
        file_type="pdf",
        parser_mode=parser_mode,
        points=sorted(points, key=lambda p: p.kp_m),
        wt_segments=wt_segs,
        class_zones=cls_zones,
        features=feats,
        water_sources=waters,
        od_mm=od_mm,
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
        confidence=confidence,
        warnings=warnings,
    )
