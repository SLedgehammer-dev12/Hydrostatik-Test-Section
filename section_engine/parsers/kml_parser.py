from __future__ import annotations

import math
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from section_engine.domain.models import ElevationPoint
from section_engine.parsers.common import ParsedSheet


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def parse_kml_or_kmz_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """
    Parse .kml or .kmz route LineString coordinates (lon, lat, alt) into cumulative
    geodesic KP points + ground elevations and local planar offsets for 3D visualization.
    """
    path = Path(file_path)
    filename = original_name or path.name
    ext = path.suffix.lower()

    if ext == ".kmz":
        with zipfile.ZipFile(path, "r") as zf:
            kml_names = [n for n in zf.namelist() if n.lower().endswith(".kml")]
            if not kml_names:
                raise ValueError(f"KMZ arşivi içinde KML dosyası bulunamadı: {filename}")
            target = next((n for n in kml_names if Path(n).name.lower() == "doc.kml"), kml_names[0])
            kml_bytes = zf.read(target)
    else:
        kml_bytes = path.read_bytes()

    try:
        root = ET.fromstring(kml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"Geçersiz KML XML yapısı ({filename}): {exc}") from exc

    coord_chunks: list[list[tuple[float, float, float]]] = []
    for elem in root.iter():
        if elem.tag.split("}")[-1] == "LineString":
            for child in elem.iter():
                if child.tag.split("}")[-1] == "coordinates" and child.text:
                    pts: list[tuple[float, float, float]] = []
                    for token in child.text.strip().split():
                        parts = token.split(",")
                        if len(parts) < 2:
                            continue
                        try:
                            lon = float(parts[0])
                            lat = float(parts[1])
                            alt = float(parts[2]) if len(parts) >= 3 else 0.0
                            pts.append((lon, lat, alt))
                        except ValueError:
                            continue
                    if len(pts) >= 2:
                        coord_chunks.append(pts)

    if not coord_chunks:
        raise ValueError(f"KML/KMZ içinde en az 2 koordinatlı bir güzergâh (LineString) bulunamadı: {filename}")

    # Pick the longest LineString (or concatenate continuous route paths)
    raw_coords = max(coord_chunks, key=len)
    lat0, lon0 = raw_coords[0][1], raw_coords[0][0]
    m_per_deg_lat = 111132.95
    m_per_deg_lon = 111412.84 * math.cos(math.radians(lat0))

    points: list[ElevationPoint] = []
    cum_kp = 0.0
    for idx, (lon, lat, alt) in enumerate(raw_coords):
        if idx > 0:
            prev_lon, prev_lat, _ = raw_coords[idx - 1]
            cum_kp += _haversine_m(prev_lat, prev_lon, lat, lon)
        plan_x = (lon - lon0) * m_per_deg_lon
        plan_z = (lat - lat0) * m_per_deg_lat
        points.append(
            ElevationPoint(
                kp_m=round(cum_kp, 3),
                ground_elev_m=round(alt, 3),
                plan_x_m=round(plan_x, 3),
                plan_z_m=round(plan_z, 3),
                source_sheet=filename,
            )
        )

    warnings: list[str] = []
    if all(abs(p.ground_elev_m) < 1e-6 for p in points):
        warnings.append(
            f"{filename}: KML koordinatlarında yükseklik (Z) verisi 0 m görünüyor; tablo veya DWG/PDF'den arazi kotu eklemeniz önerilir."
        )
    else:
        warnings.append(
            f"{filename}: Google Earth güzergâhından {len(points)} nokta ve {cum_kp:,.1f} m mesafe içe aktarıldı."
        )

    return ParsedSheet(
        filename=filename,
        file_type="kml",
        parser_mode="kml_route",
        confidence=0.92,
        points=points,
        warnings=warnings,
    )
