from __future__ import annotations

import csv
from pathlib import Path

import openpyxl

from section_engine.domain.models import (
    ElevationPoint,
    LocationClassZone,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
)

from .common import ParsedSheet, classify_feature_text, parse_kp_to_m, parse_number


def _match_column(header: str) -> str | None:
    h = header.lower().strip()
    if any(k in h for k in ["kp", "km", "zincir", "mesafe", "chainage", "station"]):
        return "kp"
    if any(k in h for k in ["boru kot", "pipe elev", "boru_kot", "boru üst", "pipe_elev"]):
        return "pipe_elev"
    if any(k in h for k in ["kot", "elev", "zemin", "ground", "arazi", "rakım"]):
        return "ground_elev"
    if any(k in h for k in ["et kal", "wt", "wall", "kalınlık"]):
        return "wt"
    if any(k in h for k in ["class", "sınıf", "sinif"]):
        return "class"
    if any(k in h for k in ["özel", "ozel", "geçiş", "gecis", "feature", "yapı", "yapi", "istasyon"]):
        return "feature"
    if any(k in h for k in ["su", "water", "kaynak"]):
        return "water"
    return None


def _parse_rows(rows: list[list[object]], filename: str) -> ParsedSheet:
    if not rows:
        return ParsedSheet(
            filename=filename,
            file_type="table",
            parser_mode="table_empty",
            confidence=0.0,
            warnings=[f"{filename}: Dosya boş."],
        )

    header_idx = 0
    col_map: dict[str, int] = {}
    for idx, row in enumerate(rows[:15]):
        candidate: dict[str, int] = {}
        for c_i, cell in enumerate(row):
            if cell is None:
                continue
            key = _match_column(str(cell))
            if key and key not in candidate:
                candidate[key] = c_i
        if "kp" in candidate and ("ground_elev" in candidate or "pipe_elev" in candidate):
            header_idx = idx
            col_map = candidate
            break

    if not col_map:
        # Positional fallback: col 0 = KP, col 1 = ground elev, optional col 2 = pipe elev, col 3 = wt
        col_map = {"kp": 0, "ground_elev": 1}
        header_idx = -1

    points: list[ElevationPoint] = []
    wt_rows: list[tuple[float, float]] = []
    class_rows: list[tuple[float, int]] = []
    features: list[SpecialFeature] = []
    water_sources: list[WaterSourcePoint] = []

    for row in rows[header_idx + 1 :]:
        if not row or len(row) <= col_map["kp"]:
            continue
        raw_kp = str(row[col_map["kp"]] or "").strip()
        if not raw_kp:
            continue
        kp_m = parse_kp_to_m(raw_kp)
        if kp_m is None:
            num_kp = parse_number(raw_kp)
            if num_kp is None:
                continue
            kp_m = num_kp

        g_elev = None
        if "ground_elev" in col_map and col_map["ground_elev"] < len(row):
            g_elev = parse_number(str(row[col_map["ground_elev"]] or ""))
        p_elev = None
        if "pipe_elev" in col_map and col_map["pipe_elev"] < len(row):
            p_elev = parse_number(str(row[col_map["pipe_elev"]] or ""))

        if g_elev is None and p_elev is None:
            continue

        points.append(
            ElevationPoint(
                kp_m=round(kp_m, 3),
                ground_elev_m=round(g_elev if g_elev is not None else p_elev, 3),
                pipe_elev_m=round(p_elev, 3) if p_elev is not None else None,
                source_file=filename,
                confidence=1.0,
            )
        )

        if "wt" in col_map and col_map["wt"] < len(row):
            wt_val = parse_number(str(row[col_map["wt"]] or ""))
            if wt_val and 2.0 <= wt_val <= 60.0:
                wt_rows.append((kp_m, wt_val))

        if "class" in col_map and col_map["class"] < len(row):
            c_val = parse_number(str(row[col_map["class"]] or ""))
            if c_val and 1 <= int(round(c_val)) <= 4:
                class_rows.append((kp_m, int(round(c_val))))

        if "feature" in col_map and col_map["feature"] < len(row):
            ftext = str(row[col_map["feature"]] or "").strip()
            if ftext:
                cls_info = classify_feature_text(ftext)
                ftype, force_split, forbid_header = cls_info or ("special_crossing", False, True)
                features.append(
                    SpecialFeature(
                        kp_start_m=round(kp_m, 2),
                        kp_end_m=round(kp_m, 2),
                        feature_type=ftype,
                        name=ftext[:60],
                        force_split=force_split,
                        forbid_header=forbid_header,
                        confidence=0.95,
                    )
                )

        if "water" in col_map and col_map["water"] < len(row):
            wtext = str(row[col_map["water"]] or "").strip()
            if wtext and wtext.lower() not in {"0", "hayır", "no", "yok", "-"}:
                water_sources.append(WaterSourcePoint(kp_m=round(kp_m, 2), name=wtext[:50], has_road_access=True))

    points.sort(key=lambda p: p.kp_m)
    wt_segments: list[WallThicknessSegment] = []
    if points and wt_rows:
        wt_rows.sort()
        cur_start = points[0].kp_m
        cur_wt = wt_rows[0][1]
        for idx in range(1, len(wt_rows)):
            kp_i, wt_i = wt_rows[idx]
            if abs(wt_i - cur_wt) > 0.05:
                wt_segments.append(
                    WallThicknessSegment(
                        start_kp_m=round(cur_start, 2),
                        end_kp_m=round(kp_i, 2),
                        wall_thickness_mm=cur_wt,
                        confidence=1.0,
                    )
                )
                cur_start = kp_i
                cur_wt = wt_i
        wt_segments.append(
            WallThicknessSegment(
                start_kp_m=round(cur_start, 2),
                end_kp_m=round(points[-1].kp_m, 2),
                wall_thickness_mm=cur_wt,
                confidence=1.0,
            )
        )

    class_zones: list[LocationClassZone] = []
    if points and class_rows:
        class_rows.sort()
        cur_start = points[0].kp_m
        cur_cls = class_rows[0][1]
        for kp_i, cls_i in class_rows[1:]:
            if cls_i != cur_cls:
                class_zones.append(
                    LocationClassZone(start_kp_m=round(cur_start, 2), end_kp_m=round(kp_i, 2), location_class=cur_cls)
                )
                cur_start = kp_i
                cur_cls = cls_i
        class_zones.append(
            LocationClassZone(start_kp_m=round(cur_start, 2), end_kp_m=round(points[-1].kp_m, 2), location_class=cur_cls)
        )

    return ParsedSheet(
        filename=filename,
        file_type="table",
        parser_mode="table_direct",
        points=points,
        wt_segments=wt_segments,
        class_zones=class_zones,
        features=features,
        water_sources=water_sources,
        confidence=1.0 if points else 0.1,
    )


def parse_table_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse .xlsx, .xls, or .csv profile tables."""
    path = Path(file_path)
    filename = original_name or path.name
    ext = path.suffix.lower()

    if ext == ".csv":
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t|") if len(raw) > 10 else csv.excel
        rows = list(csv.reader(raw.splitlines(), dialect))
        return _parse_rows(rows, filename)

    if ext == ".xlsx":
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        ws = wb.active
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return _parse_rows(rows, filename)

    if ext == ".xls":
        import xlrd

        book = xlrd.open_workbook(str(path))
        sheet = book.sheet_by_index(0)
        rows = [sheet.row_values(r) for r in range(sheet.nrows)]
        return _parse_rows(rows, filename)

    raise ValueError(f"Desteklenmeyen tablo uzantısı: {ext}")
