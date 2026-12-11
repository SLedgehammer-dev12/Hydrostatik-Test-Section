from __future__ import annotations

from pathlib import Path
import re

from section_engine import progress as _progress
from section_engine.domain.alignment import populate_3d_alignment
from section_engine.domain.models import (
    ElevationPoint,
    ExistingSectionInput,
    HorizontalCurve,
    LocationClassZone,
    PipelineProfile,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
    format_kp,
)

from .common import ParsedSheet, SheetSummary
from .dwg_dxf_parser import parse_cad_file
from .gis_parser import parse_geojson_file, parse_gpx_file, parse_landxml_file
from .image_parser import parse_image_file
from .kml_parser import parse_kml_or_kmz_file
from .pdf_parser import parse_pdf_file, parse_pdf_to_section_sheets
from .table_parser import parse_table_file

CAD_EXTS = {".dwg", ".dxf"}
PDF_EXTS = {".pdf"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
TABLE_EXTS = {".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".txt", ".ncn"}
KML_EXTS = {".kml", ".kmz"}
GIS_EXTS = {".geojson", ".gpx", ".xml"}
IGNORED_SIDECAR_EXTS = {".dwl", ".dwl2", ".bak", ".ctb", ".stb", ".log", ".tmp", ".err", ".sv$"}
IGNORED_SIDECAR_NAMES = {".ds_store", "thumbs.db"}


def is_ignored_sidecar_file(filename: str | Path) -> bool:
    """Return True for CAD lock/backup/plot sidecar files that carry no profile geometry."""
    p = Path(str(filename))
    return p.name.lower() in IGNORED_SIDECAR_NAMES or p.suffix.lower() in IGNORED_SIDECAR_EXTS


def parse_single_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    path = Path(file_path)
    ext = path.suffix.lower()
    if ext in CAD_EXTS:
        return parse_cad_file(path, original_name=original_name)
    if ext == ".dgn":
        display_name = original_name or path.name
        raise ValueError(
            f"MicroStation (.DGN) formatı ({display_name}) doğrudan okunamamaktadır; "
            "lütfen dosyayı MicroStation veya AutoCAD ile .DWG ya da .DXF olarak dışa aktarıp yükleyin."
        )
    if ext in PDF_EXTS:
        return parse_pdf_file(path, original_name=original_name)
    if ext in IMAGE_EXTS:
        return parse_image_file(path, original_name=original_name)
    if ext in TABLE_EXTS:
        return parse_table_file(path, original_name=original_name)
    if ext in KML_EXTS:
        return parse_kml_or_kmz_file(path, original_name=original_name)
    if ext == ".geojson":
        return parse_geojson_file(path, original_name=original_name)
    if ext == ".gpx":
        return parse_gpx_file(path, original_name=original_name)
    if ext == ".xml":
        return parse_landxml_file(path, original_name=original_name)
    raise ValueError(f"Desteklenmeyen dosya formatı: {ext}")


def _merge_wt_segments(segments: list[WallThicknessSegment]) -> list[WallThicknessSegment]:
    if not segments:
        return []
    breaks = sorted({s.start_kp_m for s in segments} | {s.end_kp_m for s in segments})
    elementary: list[WallThicknessSegment] = []
    for a, b in zip(breaks, breaks[1:]):
        if b - a <= 1e-3:
            continue
        mid = 0.5 * (a + b)
        covering = [s for s in segments if s.start_kp_m - 1e-6 <= mid <= s.end_kp_m + 1e-6]
        if not covering:
            continue
        # Prefer higher confidence; on equal confidence pick thinner wall thickness (conservative)
        best = max(covering, key=lambda s: (round(s.confidence, 3), -s.wall_thickness_mm))
        elementary.append(
            best.model_copy(update={"start_kp_m": round(a, 2), "end_kp_m": round(b, 2)})
        )

    if not elementary:
        return []

    merged: list[WallThicknessSegment] = [elementary[0]]
    for seg in elementary[1:]:
        prev = merged[-1]
        if (
            abs(prev.wall_thickness_mm - seg.wall_thickness_mm) < 0.05
            and (prev.od_mm or 0.0) == (seg.od_mm or 0.0)
            and (prev.smys_mpa or 0.0) == (seg.smys_mpa or 0.0)
            and seg.start_kp_m <= prev.end_kp_m + 25.0
        ):
            merged[-1] = prev.model_copy(
                update={
                    "end_kp_m": max(prev.end_kp_m, seg.end_kp_m),
                    "confidence": max(prev.confidence, seg.confidence),
                }
            )
        else:
            merged.append(seg)

    # Preserve zero-length point WT transitions (e.g., last table row changing WT at endpoint)
    for seg in segments:
        if abs(seg.end_kp_m - seg.start_kp_m) <= 1e-3:
            already = any(
                abs(m.wall_thickness_mm - seg.wall_thickness_mm) < 0.05
                and m.start_kp_m - 1e-3 <= seg.start_kp_m <= m.end_kp_m + 1e-3
                for m in merged
            )
            if not already:
                merged.append(seg)
    merged.sort(key=lambda s: (s.start_kp_m, s.end_kp_m))
    return merged


def merge_parsed_sheets(
    sheets: list[ParsedSheet],
    project_name: str = "Boru Hattı Projesi",
) -> tuple[PipelineProfile, list[SheetSummary]]:
    """Sort sheets by KP range, deduplicate overlapping boundaries, and build one PipelineProfile."""
    summaries = [s.to_summary() for s in sheets]
    ordered = sorted(
        sheets,
        key=lambda s: (min((p.kp_m for p in s.points), default=float("inf")), s.filename),
    )

    warnings: list[str] = []
    all_points: list[ElevationPoint] = []
    all_wt: list[WallThicknessSegment] = []
    all_cls: list[LocationClassZone] = []
    all_feats: list[SpecialFeature] = []
    all_waters: list[WaterSourcePoint] = []
    all_curves: list[HorizontalCurve] = []

    od_mm: float | None = None
    smys_mpa: float | None = None
    material_grade: str | None = None
    design_p: float | None = None
    default_cls: int | None = None

    prev_max_kp: float | None = None
    prev_name: str | None = None

    for sheet in ordered:
        warnings.extend(sheet.warnings)
        if sheet.points:
            s_min = min(p.kp_m for p in sheet.points)
            s_max = max(p.kp_m for p in sheet.points)
            if prev_max_kp is not None:
                gap = s_min - prev_max_kp
                if gap > 50.0:
                    warnings.append(
                        f"Pafta boşluğu: {prev_name} ({format_kp(prev_max_kp)}) ile "
                        f"{sheet.filename} ({format_kp(s_min)}) arasında {gap:.0f} m boşluk var."
                    )
                elif gap < -50.0:
                    warnings.append(
                        f"Pafta çakışması: {prev_name} ve {sheet.filename} "
                        f"{abs(gap):.0f} m boyunca çakışıyor; ortak KP noktaları tekilleştirildi."
                    )
            prev_max_kp = s_max if prev_max_kp is None else max(prev_max_kp, s_max)
            prev_name = sheet.filename
            all_points.extend(sheet.points)

        all_wt.extend(sheet.wt_segments)
        all_cls.extend(sheet.class_zones)
        all_feats.extend(sheet.features)
        all_waters.extend(sheet.water_sources)
        all_curves.extend(sheet.horizontal_curves)

        if od_mm and sheet.od_mm and abs(od_mm - sheet.od_mm) > 1.0:
            warnings.append(
                f"Pafta çelişkisi ({sheet.filename}): Dış çap ({sheet.od_mm} mm) ilk pafta ({od_mm} mm) ile farklı."
            )
        if smys_mpa and sheet.smys_mpa and abs(smys_mpa - sheet.smys_mpa) > 1.0:
            warnings.append(
                f"Pafta çelişkisi ({sheet.filename}): SMYS ({sheet.smys_mpa} MPa) ilk pafta ({smys_mpa} MPa) ile farklı."
            )
        if design_p and sheet.design_pressure_bar and abs(design_p - sheet.design_pressure_bar) > 0.5:
            warnings.append(
                f"Pafta çelişkisi ({sheet.filename}): Dizayn basıncı ({sheet.design_pressure_bar} bar) ilk pafta ({design_p} bar) ile farklı."
            )

        od_mm = od_mm or sheet.od_mm
        smys_mpa = smys_mpa or sheet.smys_mpa
        material_grade = material_grade or sheet.material_grade
        design_p = design_p or sheet.design_pressure_bar
        default_cls = default_cls or sheet.default_location_class

    # Sort & deduplicate points by kp_m within 0.5 m
    all_points.sort(key=lambda p: (p.kp_m, -p.confidence))
    dedup_points: list[ElevationPoint] = []
    datum_warned = False
    for pt in all_points:
        if not dedup_points or abs(pt.kp_m - dedup_points[-1].kp_m) > 0.5:
            dedup_points.append(pt)
        elif (
            not datum_warned
            and abs(pt.effective_elevation_m() - dedup_points[-1].effective_elevation_m()) > 5.0
        ):
            warnings.append(
                f"Kot / datum uyuşmazlığı: KP {format_kp(pt.kp_m)} civarında paftalar arasında "
                f"{abs(pt.effective_elevation_m() - dedup_points[-1].effective_elevation_m()):.1f} m kot farkı tespit edildi."
            )
            datum_warned = True

    merged_wt = _merge_wt_segments(all_wt)
    # Deduplicate features within 25 m
    all_feats.sort(key=lambda f: (f.kp_start_m, f.feature_type))
    dedup_feats: list[SpecialFeature] = []
    for f in all_feats:
        if not dedup_feats or abs(f.kp_start_m - dedup_feats[-1].kp_start_m) > 25.0 or f.feature_type != dedup_feats[-1].feature_type:
            dedup_feats.append(f)

    all_waters.sort(key=lambda w: w.kp_m)
    dedup_waters: list[WaterSourcePoint] = []
    for w in all_waters:
        if not dedup_waters or abs(w.kp_m - dedup_waters[-1].kp_m) > 25.0:
            dedup_waters.append(w)

    # Sort & deduplicate horizontal curves (SOME nodes) by Easting/Northing or (some_no, kp_m)
    all_curves.sort(key=lambda c: (c.to_kp_m if c.to_kp_m is not None else c.kp_m))
    dedup_curves: list[HorizontalCurve] = []
    seen_curve_keys: set[tuple] = set()
    for c in all_curves:
        key = (
            ("xy", round(c.easting_m, 1), round(c.northing_m, 1))
            if c.easting_m is not None and c.northing_m is not None
            else ("kp", c.some_no, round(c.kp_m, 1))
        )
        if key not in seen_curve_keys:
            seen_curve_keys.add(key)
            dedup_curves.append(c)

    dedup_points = populate_3d_alignment(dedup_points, dedup_curves)

    avg_conf = (
        sum(s.confidence for s in ordered) / len(ordered) if ordered else 0.0
    )
    default_wt = merged_wt[0].wall_thickness_mm if merged_wt else 10.0

    def _merge_class_zones(zones: list[LocationClassZone]) -> list[LocationClassZone]:
        if not zones:
            return []
        ordered_zones = sorted(zones, key=lambda z: (z.start_kp_m, z.end_kp_m))
        merged: list[LocationClassZone] = [ordered_zones[0]]
        for z in ordered_zones[1:]:
            prev = merged[-1]
            if prev.location_class == z.location_class and z.start_kp_m <= prev.end_kp_m + 25.0:
                merged[-1] = prev.model_copy(update={"end_kp_m": max(prev.end_kp_m, z.end_kp_m)})
            else:
                merged.append(z)
        return merged

    profile = PipelineProfile(
        project_name=project_name,
        od_mm=od_mm or 406.4,
        default_wall_thickness_mm=default_wt,
        smys_mpa=smys_mpa or 415.0,
        material_grade=material_grade or "API 5L PSL2 X60",
        design_pressure_bar=design_p or 75.0,
        default_location_class=default_cls or 1,
        points=dedup_points,
        wt_segments=merged_wt,
        class_zones=_merge_class_zones(all_cls),
        features=dedup_feats,
        water_sources=dedup_waters,
        horizontal_curves=dedup_curves,
        source_files=[s.filename for s in ordered],
        warnings=list(dict.fromkeys(warnings)),
        confidence=round(avg_conf, 3),
    )
    return profile, summaries


def parse_and_merge_files(
    files: list[tuple[str | Path, str]],
    project_name: str = "Boru Hattı Projesi",
) -> tuple[PipelineProfile, list[SheetSummary]]:
    """Parse multiple uploaded files and merge them into a unified KP-sorted PipelineProfile."""
    sheets: list[ParsedSheet] = []
    partial_errors: list[str] = []
    first_exc: Exception | None = None
    for file_idx, (fpath, orig_name) in enumerate(files):
        if is_ignored_sidecar_file(orig_name or fpath):
            continue
        _progress.report_file(file_idx, orig_name or Path(fpath).name)
        try:
            sheets.append(parse_single_file(fpath, original_name=orig_name))
        except Exception as exc:
            if first_exc is None:
                first_exc = exc
            partial_errors.append(f"{orig_name}: Dosya okunamadı ({exc})")

    if not sheets:
        if first_exc is not None:
            raise first_exc
        raise ValueError("Okunabilen pafta veya profil dosyası bulunamadı.")

    profile, summaries = merge_parsed_sheets(sheets, project_name=project_name)
    if partial_errors:
        merged_warns = list(dict.fromkeys([*profile.warnings, *partial_errors]))
        profile = profile.model_copy(update={"warnings": merged_warns})
    return profile, summaries


def parse_existing_section_files(
    files: list[tuple[str | Path, str]],
) -> tuple[list[ExistingSectionInput], dict[str, object], list[str]]:
    """
    Parse uploaded section sheets (multi-page PDF section scans, single PDFs, DWG/DXF, Excel/CSV, images, GIS)
    into individual editable ExistingSectionInput entries plus detected pipeline metadata.
    """
    raw_sheets: list[ParsedSheet] = []
    warnings: list[str] = []
    first_exc: Exception | None = None

    for file_idx, (fpath, orig_name) in enumerate(files):
        if is_ignored_sidecar_file(orig_name or fpath):
            continue
        _progress.report_file(file_idx, orig_name or Path(fpath).name)
        p = Path(fpath)
        try:
            if p.suffix.lower() in PDF_EXTS:
                raw_sheets.extend(parse_pdf_to_section_sheets(p, original_name=orig_name))
            else:
                raw_sheets.append(parse_single_file(p, original_name=orig_name))
        except Exception as exc:
            if first_exc is None:
                first_exc = exc
            warnings.append(f"{orig_name}: Dosya okunamadı ({exc})")

    if not raw_sheets:
        if first_exc is not None:
            raise first_exc
        raise ValueError("Okunabilen bölüm paftası bulunamadı.")

    sections: list[ExistingSectionInput] = []
    od_mm: float | None = None
    smys_mpa: float | None = None
    material_grade: str | None = None
    design_p: float | None = None
    default_wt: float | None = None
    default_cls: int | None = None

    for sh in raw_sheets:
        warnings.extend(sh.warnings)
        od_mm = od_mm or sh.od_mm
        smys_mpa = smys_mpa or sh.smys_mpa
        material_grade = material_grade or sh.material_grade
        design_p = design_p or sh.design_pressure_bar
        default_cls = default_cls or sh.default_location_class
        default_wt = default_wt or sh.default_wall_thickness_mm
        if default_wt is None and sh.wt_segments:
            default_wt = sh.wt_segments[0].wall_thickness_mm

        if not sh.points or len(sh.points) < 2:
            warnings.append(
                f"{sh.filename}{f' ({sh.section_name})' if sh.section_name else ''}: "
                "Yeterli KP-kot noktası çıkarılamadı; manuel olarak girebilirsiniz."
            )
            continue

        pts = sorted(sh.points, key=lambda pt: pt.kp_m)
        s_kp = pts[0].kp_m
        e_kp = pts[-1].kp_m
        if e_kp <= s_kp:
            warnings.append(
                f"{sh.filename}{f' ({sh.section_name})' if sh.section_name else ''}: "
                "Bitiş KP, Başlangıç KP’den büyük olmadığı için atlandı."
            )
            continue
        hs = pts[0].effective_elevation_m()
        he = pts[-1].effective_elevation_m()
        max_pt = max(pts, key=lambda pt: pt.effective_elevation_m())
        min_pt = min(pts, key=lambda pt: pt.effective_elevation_m())

        # Populate points with effective elevation if ground wasn't already chosen
        sec_wt = list(sh.wt_segments)
        sec_cls = sh.class_zones[0].location_class if sh.class_zones else None
        sec_name = sh.section_name.strip() if sh.section_name else Path(sh.filename).stem
        m_sec_no = re.search(r"(?i)(?:\b(\d+)\s*\.\s*B[ÖO]L[ÜU]M\b|\b(?:SECTION|B[ÖO]L[ÜU]M)\s*[-:#]?\s*(\d+)\b)", sec_name)
        explicit_no = int(m_sec_no.group(1) or m_sec_no.group(2)) if m_sec_no else None
        sections.append(
            ExistingSectionInput(
                section_no=explicit_no if (explicit_no and explicit_no > 0) else (len(sections) + 1),
                name=sec_name,
                source_file=sh.filename,
                start_kp_m=round(s_kp, 3),
                end_kp_m=round(e_kp, 3),
                hs_m=round(hs, 3),
                he_m=round(he, 3),
                hmax_m=round(max_pt.effective_elevation_m(), 3),
                hmin_m=round(min_pt.effective_elevation_m(), 3),
                hmax_kp_m=round(max_pt.kp_m, 3),
                hmin_kp_m=round(min_pt.kp_m, 3),
                location_class=sec_cls,
                wt_segments=sec_wt,
                points=pts,
                features=list(sh.features),
                water_sources=list(sh.water_sources),
                confidence=round(sh.confidence, 3),
                warnings=list(sh.warnings),
                manual_override=False,
            )
        )

    sections.sort(key=lambda s: (s.start_kp_m, s.section_no))
    explicit_nos = [s.section_no for s in sections]
    preserve_explicit = len(explicit_nos) == len(set(explicit_nos)) and all(n > 0 for n in explicit_nos)
    renumbered = [
        sec if preserve_explicit else sec.model_copy(update={"section_no": i + 1})
        for i, sec in enumerate(sections)
    ]

    # Cross-section continuity & missing-section gap warnings
    for idx in range(1, len(renumbered)):
        prev = renumbered[idx - 1]
        cur = renumbered[idx]
        kp_gap = cur.start_kp_m - prev.end_kp_m
        if abs(kp_gap) <= 50.0:
            if abs(cur.hs_m - prev.he_m) > 0.15:
                warnings.append(
                    f"Süreklilik uyarısı ({prev.name} → {cur.name}): Ortak sınır KP'sinde kot farkı var "
                    f"({prev.he_m:.2f} m → {cur.hs_m:.2f} m, fark {abs(cur.hs_m - prev.he_m):.2f} m)."
                )
        elif kp_gap > 50.0:
            warnings.append(
                f"Eksik bölüm uyarısı ({prev.name} → {cur.name}): "
                f"{format_kp(prev.end_kp_m)} ile {format_kp(cur.start_kp_m)} arasında "
                f"{kp_gap:,.0f} m boşluk tespit edildi (aradaki test bölümü paftaları eksik olabilir)."
            )

    detected_meta: dict[str, object] = {
        "od_mm": od_mm,
        "smys_mpa": smys_mpa,
        "material_grade": material_grade,
        "design_pressure_bar": design_p,
        "default_wall_thickness_mm": default_wt,
        "default_location_class": default_cls,
    }
    return renumbered, detected_meta, list(dict.fromkeys(warnings))
