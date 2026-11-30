from __future__ import annotations

import math
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from section_engine.domain.models import ElevationPoint, SpecialFeature, WaterSourcePoint
from section_engine.parsers.common import ParsedSheet, classify_feature_text

MAX_KMZ_UNCOMPRESSED_BYTES = 250 * 1024 * 1024


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _parse_coord_tokens(raw_text: str) -> list[tuple[float, float, float]]:
    pts: list[tuple[float, float, float]] = []
    for token in raw_text.strip().split():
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
    return pts


def _merge_route_chunks(
    chunks: list[list[tuple[float, float, float]]],
) -> list[tuple[float, float, float]]:
    if len(chunks) == 1:
        return chunks[0]
    # Concatenate chunks whose endpoints are within 200 m; otherwise pick longest contiguous chain
    best_chain = max(chunks, key=len)
    chain = list(chunks[0])
    used = {0}
    while len(used) < len(chunks):
        end_lon, end_lat, _ = chain[-1]
        best_idx = None
        best_dist = 200.0
        for idx, chunk in enumerate(chunks):
            if idx in used:
                continue
            d = _haversine_m(end_lat, end_lon, chunk[0][1], chunk[0][0])
            if d <= best_dist:
                best_dist = d
                best_idx = idx
        if best_idx is None:
            break
        used.add(best_idx)
        chain.extend(chunks[best_idx][1:] if best_dist < 1.0 else chunks[best_idx])
    return chain if len(chain) >= len(best_chain) else best_chain


def parse_kml_or_kmz_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """
    Parse .kml or .kmz route LineString / gx:Track coordinates (lon, lat, alt) into cumulative
    geodesic KP points + ground elevations, local planar offsets, and Point waypoints.
    """
    path = Path(file_path)
    filename = original_name or path.name
    ext = path.suffix.lower()

    if ext == ".kmz":
        try:
            with zipfile.ZipFile(path, "r") as zf:
                kml_names = [n for n in zf.namelist() if n.lower().endswith(".kml")]
                if not kml_names:
                    raise ValueError(f"KMZ arşivi içinde KML dosyası bulunamadı: {filename}")
                target = next((n for n in kml_names if Path(n).name.lower() == "doc.kml"), kml_names[0])
                info = zf.getinfo(target)
                if info.file_size > MAX_KMZ_UNCOMPRESSED_BYTES:
                    raise ValueError(
                        f"KMZ içindeki KML boyutu izin verilen 50 MB sınırını aşıyor: {filename}"
                    )
                kml_bytes = zf.read(target)
        except zipfile.BadZipFile as exc:
            raise ValueError(f"Geçersiz veya bozuk KMZ arşivi ({filename}): {exc}") from exc
    else:
        kml_bytes = path.read_bytes()

    if len(kml_bytes) > MAX_KMZ_UNCOMPRESSED_BYTES:
        raise ValueError(f"KML boyutu izin verilen 50 MB sınırını aşıyor: {filename}")

    try:
        root = ET.fromstring(kml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"Geçersiz KML XML yapısı ({filename}): {exc}") from exc

    coord_chunks: list[list[tuple[float, float, float]]] = []
    waypoints: list[tuple[str, float, float]] = []
    altitude_modes: set[str] = set()

    for placemark in root.iter():
        tag = placemark.tag.split("}")[-1]
        if tag == "altitudeMode" and placemark.text:
            altitude_modes.add(placemark.text.strip())
        elif tag == "LineString":
            for child in placemark.iter():
                if child.tag.split("}")[-1] == "coordinates" and child.text:
                    pts = _parse_coord_tokens(child.text)
                    if len(pts) >= 2:
                        coord_chunks.append(pts)
        elif tag == "Track":
            track_pts: list[tuple[float, float, float]] = []
            for child in placemark:
                if child.tag.split("}")[-1] == "coord" and child.text:
                    parts = child.text.strip().split()
                    if len(parts) >= 2:
                        try:
                            lon = float(parts[0])
                            lat = float(parts[1])
                            alt = float(parts[2]) if len(parts) >= 3 else 0.0
                            track_pts.append((lon, lat, alt))
                        except ValueError:
                            continue
            if len(track_pts) >= 2:
                coord_chunks.append(track_pts)
        elif tag == "Placemark":
            pm_name = ""
            has_point = False
            pt_coords: list[tuple[float, float, float]] = []
            for child in placemark.iter():
                ctag = child.tag.split("}")[-1]
                if ctag == "name" and child.text and not pm_name:
                    pm_name = child.text.strip()
                elif ctag == "Point":
                    has_point = True
                elif has_point and ctag == "coordinates" and child.text and not pt_coords:
                    pt_coords = _parse_coord_tokens(child.text)
            if has_point and pt_coords and pm_name:
                waypoints.append((pm_name, pt_coords[0][0], pt_coords[0][1]))

    if not coord_chunks:
        raise ValueError(
            f"KML/KMZ içinde en az 2 koordinatlı bir güzergâh (LineString/Track) bulunamadı: {filename}"
        )

    raw_coords = _merge_route_chunks(coord_chunks)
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
                source_file=filename,
            )
        )

    features: list[SpecialFeature] = []
    water_sources: list[WaterSourcePoint] = []
    for wp_name, wp_lon, wp_lat in waypoints:
        best_idx = min(
            range(len(raw_coords)),
            key=lambda i: _haversine_m(wp_lat, wp_lon, raw_coords[i][1], raw_coords[i][0]),
        )
        dist_m = _haversine_m(wp_lat, wp_lon, raw_coords[best_idx][1], raw_coords[best_idx][0])
        if dist_m > 500.0:
            continue
        kp_m = points[best_idx].kp_m
        cls_info = classify_feature_text(wp_name)
        is_wet = False
        if cls_info:
            ftype, force_split, forbid_header = cls_info
            is_wet = ftype == "wet_stream"
            features.append(
                SpecialFeature(
                    kp_start_m=round(kp_m, 2),
                    kp_end_m=round(kp_m, 2),
                    feature_type=ftype,
                    name=wp_name[:60],
                    force_split=force_split,
                    forbid_header=forbid_header,
                    confidence=0.85,
                )
            )
        if is_wet or any(k in wp_name.lower() for k in ("su kayna", "water", "kaynak", "gölet", "baraj")):
            water_sources.append(WaterSourcePoint(kp_m=round(kp_m, 2), name=wp_name[:50], has_road_access=True))

    warnings: list[str] = []
    if all(abs(p.ground_elev_m) < 1e-6 for p in points):
        warnings.append(
            f"{filename}: KML koordinatlarında yükseklik (Z) verisi 0 m görünüyor; tablo veya DWG/PDF'den arazi kotu eklemeniz önerilir."
        )
    else:
        warnings.append(
            f"{filename}: Google Earth güzergâhından {len(points)} nokta ve {cum_kp:,.1f} m mesafe içe aktarıldı."
        )
    if any(m in {"clampToGround", "relativeToGround"} for m in altitude_modes):
        warnings.append(
            f"{filename}: KML altitudeMode ({', '.join(sorted(altitude_modes))}) mutlak deniz seviyesi kotu içermeyebilir; arazi kotlarını doğrulayın."
        )

    return ParsedSheet(
        filename=filename,
        file_type="kml",
        parser_mode="kml_route",
        confidence=0.92,
        points=points,
        features=features,
        water_sources=water_sources,
        warnings=warnings,
    )
