from __future__ import annotations

import csv
import re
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


def _norm_header(header: str) -> str:
    return header.replace("İ", "i").replace("I", "ı").lower().strip()


def _match_column(header: str) -> str | None:
    h = _norm_header(header)
    if re.search(r"\bara\b|\bara\s*mesafe", h) and "kp" not in h and "km" not in h:
        return None
    if any(k in h for k in ["kp", "km", "zincir", "mesafe", "chainage", "station", "slope", "boru boyu"]) or re.search(r"\b(?:em|ym)\b", h):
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
    if any(k in h for k in ["su kayna", "su_kayna", "water", "kaynak", "dere"]):
        return "water"
    return None


def _kp_header_priority(header: str) -> int:
    """Rank KP columns: inclined length (EĞİK MESAFE / EM) > generic KP/KM > horizontal (YATAY / YM)."""
    h = _norm_header(header)
    if (
        any(k in h for k in ("eğik", "egik", "slope", "boru boyu"))
        or re.search(r"\bem\b", h)
    ) and "ara" not in h:
        return 3
    if any(k in h for k in ("yatay", "horizontal")) or re.search(r"\bym\b", h):
        return 1
    return 2


def _read_text_with_fallbacks(path: Path) -> str:
    raw_bytes = path.read_bytes()
    for enc in ("utf-8-sig", "cp1254", "latin-1"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _detect_delimiter(sample: str) -> str:
    if len(sample) > 10:
        try:
            dialect = csv.Sniffer().sniff(sample[:4096], delimiters=",;\t|")
            return dialect.delimiter
        except csv.Error:
            pass
    lines = [ln for ln in sample.splitlines()[:10] if ln.strip()]
    best_delim = ","
    best_score = 0
    for delim in (";", "\t", ",", "|"):
        counts = [ln.count(delim) for ln in lines]
        if counts and min(counts) >= 1 and sum(counts) > best_score:
            best_score = sum(counts)
            best_delim = delim
    return best_delim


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
    kp_header_text = ""
    for idx, row in enumerate(rows[:15]):
        candidate: dict[str, int] = {}
        kp_txt = ""
        kp_score = -1
        for c_i, cell in enumerate(row):
            if cell is None:
                continue
            raw_cell = str(cell)
            key = _match_column(raw_cell)
            if key == "kp":
                score = _kp_header_priority(raw_cell)
                if score > kp_score:
                    candidate["kp"] = c_i
                    kp_txt = raw_cell
                    kp_score = score
            elif key and key not in candidate:
                candidate[key] = c_i
        if "kp" in candidate and ("ground_elev" in candidate or "pipe_elev" in candidate):
            header_idx = idx
            col_map = candidate
            kp_header_text = kp_txt
            break

    if not col_map:
        # Positional fallback: col 0 = KP, col 1 = ground elev, optional col 2 = pipe elev
        col_map = {"kp": 0, "ground_elev": 1}
        header_idx = -1

    points: list[ElevationPoint] = []
    wt_rows: list[tuple[float, float]] = []
    class_rows: list[tuple[float, int]] = []
    features: list[SpecialFeature] = []
    water_sources: list[WaterSourcePoint] = []
    saw_plus_kp = False

    for row in rows[header_idx + 1 :]:
        if not row or len(row) <= col_map["kp"]:
            continue
        raw_kp = str(row[col_map["kp"]] or "").strip()
        if not raw_kp:
            continue
        if "+" in raw_kp:
            saw_plus_kp = True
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

    warnings: list[str] = []
    norm_kp_hdr = _norm_header(kp_header_text)
    is_km_header = (
        "km" in norm_kp_hdr
        and "kp" not in norm_kp_hdr
        and "(m)" not in norm_kp_hdr
    )
    if (
        is_km_header
        and points
        and not saw_plus_kp
        and max(p.kp_m for p in points) < 500.0
        and any(abs(p.kp_m - round(p.kp_m)) > 1e-4 or max(p.kp_m for p in points) <= 100.0 for p in points)
    ):
        points = [p.model_copy(update={"kp_m": round(p.kp_m * 1000.0, 3)}) for p in points]
        wt_rows = [(kp * 1000.0, wt) for kp, wt in wt_rows]
        class_rows = [(kp * 1000.0, cls) for kp, cls in class_rows]
        features = [
            f.model_copy(
                update={
                    "kp_start_m": round(f.kp_start_m * 1000.0, 2),
                    "kp_end_m": round(f.kp_end_m * 1000.0, 2),
                }
            )
            for f in features
        ]
        water_sources = [
            w.model_copy(update={"kp_m": round(w.kp_m * 1000.0, 2)})
            for w in water_sources
        ]
        warnings.append(
            f"{filename}: '{kp_header_text.strip()}' sütunu kilometre (km) birimi olarak algılanıp metreye (×1000) çevrildi."
        )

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
        warnings=warnings,
        confidence=1.0 if points else 0.1,
    )


def _combine_excel_sheets(sheets: list[ParsedSheet], filename: str) -> ParsedSheet:
    valid = [s for s in sheets if s.points]
    if not valid:
        base = sheets[0] if sheets else ParsedSheet(
            filename=filename, file_type="table", parser_mode="table_empty", confidence=0.0
        )
        msg = f"{filename}: Excel çalışma kitabında KP/Kot profil sütunları bulunamadı; dosyanın profil koordinat tablosu içerdiğinden emin olun."
        if not any("KP/Kot" in w or "sütun" in w for w in base.warnings):
            base = base.model_copy(update={"warnings": [*base.warnings, msg]})
        return base
    if len(valid) == 1:
        return valid[0]
    merged_pts: list[ElevationPoint] = []
    merged_wt: list[WallThicknessSegment] = []
    merged_cls: list[LocationClassZone] = []
    merged_feats: list[SpecialFeature] = []
    merged_waters: list[WaterSourcePoint] = []
    merged_warns: list[str] = [
        f"{filename}: Çalışma kitabındaki {len(valid)} sekmeden KP-kot verileri birleştirildi."
    ]
    for s in valid:
        merged_pts.extend(s.points)
        merged_wt.extend(s.wt_segments)
        merged_cls.extend(s.class_zones)
        merged_feats.extend(s.features)
        merged_waters.extend(s.water_sources)
        merged_warns.extend(s.warnings)
    merged_pts.sort(key=lambda p: p.kp_m)
    return ParsedSheet(
        filename=filename,
        file_type="table",
        parser_mode="table_multisheet",
        points=merged_pts,
        wt_segments=merged_wt,
        class_zones=merged_cls,
        features=merged_feats,
        water_sources=merged_waters,
        warnings=list(dict.fromkeys(merged_warns)),
        confidence=1.0,
    )


def _parse_delimited_text(raw: str, filename: str, ext: str) -> ParsedSheet:
    if ext == ".tsv":
        rows = list(csv.reader(raw.splitlines(), delimiter="\t"))
        return _parse_rows(rows, filename)
    if ext == ".csv":
        delim = _detect_delimiter(raw)
        rows = list(csv.reader(raw.splitlines(), delimiter=delim))
        return _parse_rows(rows, filename)

    # .txt / .ncn (NetCAD or whitespace/delimiter survey profile)
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return _parse_rows([], filename)
    sample = "\n".join(lines[:10])
    if any(d in sample for d in (";", "\t", ",", "|")):
        delim = _detect_delimiter(sample)
        rows = list(csv.reader(lines, delimiter=delim))
    else:
        rows = [re.split(r"\s+", ln) for ln in lines]
    return _parse_rows(rows, filename)


def parse_table_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse .xlsx, .xlsm, .xls, .csv, .tsv, .txt, or .ncn profile tables."""
    path = Path(file_path)
    filename = original_name or path.name
    ext = path.suffix.lower()

    if ext in {".csv", ".tsv", ".txt", ".ncn"}:
        raw = _read_text_with_fallbacks(path)
        return _parse_delimited_text(raw, filename, ext)

    if ext in {".xlsx", ".xlsm"}:
        try:
            wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        except Exception as exc:
            raise ValueError(f"Excel dosyası açılamadı ({filename}): {exc}") from exc
        try:
            parsed_sheets = [
                _parse_rows([list(r) for r in ws.iter_rows(values_only=True)], filename)
                for ws in wb.worksheets
            ]
        finally:
            wb.close()
        return _combine_excel_sheets(parsed_sheets, filename)

    if ext == ".xls":
        import xlrd

        try:
            book = xlrd.open_workbook(str(path))
        except Exception as exc:
            raise ValueError(f"XLS dosyası açılamadı ({filename}): {exc}") from exc
        parsed_sheets = [
            _parse_rows([sheet.row_values(r) for r in range(sheet.nrows)], filename)
            for sheet in book.sheets()
        ]
        return _combine_excel_sheets(parsed_sheets, filename)

    raise ValueError(f"Desteklenmeyen tablo uzantısı: {ext}")
