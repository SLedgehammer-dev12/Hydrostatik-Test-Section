from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

from section_engine.domain.models import ElevationPoint, SpecialFeature, WaterSourcePoint
from section_engine.parsers.common import ParsedSheet, classify_feature_text
from section_engine.parsers.kml_parser import _haversine_m, _merge_route_chunks

MAX_GIS_XML_BYTES = 50 * 1024 * 1024


def _build_geo_route_sheet(
    raw_coords: list[tuple[float, float, float]],
    waypoints: list[tuple[str, float, float]],
    filename: str,
    file_type: str,
    parser_mode: str,
) -> ParsedSheet:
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
        if not wp_name:
            continue
        best_idx = min(
            range(len(raw_coords)),
            key=lambda i: _haversine_m(wp_lat, wp_lon, raw_coords[i][1], raw_coords[i][0]),
        )
        if _haversine_m(wp_lat, wp_lon, raw_coords[best_idx][1], raw_coords[best_idx][0]) > 500.0:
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
                    confidence=0.88,
                )
            )
        if is_wet or any(k in wp_name.lower() for k in ("su kayna", "water", "kaynak", "gölet", "baraj")):
            water_sources.append(WaterSourcePoint(kp_m=round(kp_m, 2), name=wp_name[:50], has_road_access=True))

    warnings: list[str] = []
    if all(abs(p.ground_elev_m) < 1e-6 for p in points):
        warnings.append(
            f"{filename}: Koordinatlarda yükseklik (Z) değeri 0 m görünüyor; arazi kotunu ekleyin veya doğrulayın."
        )
    else:
        warnings.append(
            f"{filename}: Güzergâh dosyasından {len(points)} nokta ({cum_kp:,.1f} m) içe aktarıldı."
        )

    return ParsedSheet(
        filename=filename,
        file_type=file_type,
        parser_mode=parser_mode,
        confidence=0.94,
        points=points,
        features=features,
        water_sources=water_sources,
        warnings=warnings,
    )


def parse_geojson_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse .geojson LineString / MultiLineString / Point features into a ParsedSheet."""
    path = Path(file_path)
    filename = original_name or path.name
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise ValueError(f"Geçersiz GeoJSON dosyası ({filename}): {exc}") from exc

    features_list = []
    if isinstance(data, dict):
        if data.get("type") == "FeatureCollection":
            features_list = data.get("features") or []
        elif data.get("type") == "Feature":
            features_list = [data]
        elif "type" in data and "coordinates" in data:
            features_list = [{"type": "Feature", "geometry": data, "properties": {}}]

    line_chunks: list[list[tuple[float, float, float]]] = []
    waypoints: list[tuple[str, float, float]] = []

    def _to_coord_tuples(coords) -> list[tuple[float, float, float]]:
        out: list[tuple[float, float, float]] = []
        for c in coords or []:
            if isinstance(c, (list, tuple)) and len(c) >= 2:
                try:
                    out.append((float(c[0]), float(c[1]), float(c[2]) if len(c) >= 3 else 0.0))
                except (TypeError, ValueError):
                    continue
        return out

    for feat in features_list:
        if not isinstance(feat, dict):
            continue
        geom = feat.get("geometry") or {}
        props = feat.get("properties") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates")
        if gtype == "LineString":
            pts = _to_coord_tuples(coords)
            if len(pts) >= 2:
                line_chunks.append(pts)
        elif gtype == "MultiLineString" and isinstance(coords, list):
            for part in coords:
                pts = _to_coord_tuples(part)
                if len(pts) >= 2:
                    line_chunks.append(pts)
        elif gtype == "Point" and isinstance(coords, (list, tuple)) and len(coords) >= 2:
            label = str(props.get("name") or props.get("label") or props.get("title") or "").strip()
            if label:
                try:
                    waypoints.append((label, float(coords[0]), float(coords[1])))
                except (TypeError, ValueError):
                    continue

    if not line_chunks:
        raise ValueError(f"GeoJSON içinde en az 2 noktalı LineString güzergâhı bulunamadı: {filename}")

    raw_coords = _merge_route_chunks(line_chunks)
    return _build_geo_route_sheet(raw_coords, waypoints, filename, "geojson", "geojson_route")


def parse_gpx_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse .gpx tracks/routes and waypoints into a ParsedSheet."""
    path = Path(file_path)
    filename = original_name or path.name
    raw_bytes = path.read_bytes()
    if len(raw_bytes) > MAX_GIS_XML_BYTES:
        raise ValueError(f"GPX dosyası 50 MB sınırını aşıyor: {filename}")
    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"Geçersiz GPX XML yapısı ({filename}): {exc}") from exc

    chunks: list[list[tuple[float, float, float]]] = []
    waypoints: list[tuple[str, float, float]] = []

    def _read_pt(elem) -> tuple[float, float, float] | None:
        try:
            lat = float(elem.attrib["lat"])
            lon = float(elem.attrib["lon"])
        except (KeyError, TypeError, ValueError):
            return None
        ele = 0.0
        for child in elem:
            if child.tag.split("}")[-1] == "ele" and child.text:
                try:
                    ele = float(child.text.strip())
                except ValueError:
                    pass
                break
        return (lon, lat, ele)

    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag in ("trkseg", "rte"):
            pts: list[tuple[float, float, float]] = []
            for child in elem:
                ctag = child.tag.split("}")[-1]
                if ctag in ("trkpt", "rtept"):
                    pt = _read_pt(child)
                    if pt is not None:
                        pts.append(pt)
            if len(pts) >= 2:
                chunks.append(pts)
        elif tag == "wpt":
            pt = _read_pt(elem)
            if pt is not None:
                name = ""
                for child in elem:
                    if child.tag.split("}")[-1] == "name" and child.text:
                        name = child.text.strip()
                        break
                if name:
                    waypoints.append((name, pt[0], pt[1]))

    if not chunks:
        raise ValueError(f"GPX içinde en az 2 noktalı rota/iz (trkseg/rte) bulunamadı: {filename}")

    raw_coords = _merge_route_chunks(chunks)
    return _build_geo_route_sheet(raw_coords, waypoints, filename, "gpx", "gpx_route")


def parse_landxml_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse LandXML (.xml) ProfAlign PVI station-elevation profile data."""
    path = Path(file_path)
    filename = original_name or path.name
    raw_bytes = path.read_bytes()
    if len(raw_bytes) > MAX_GIS_XML_BYTES:
        raise ValueError(f"LandXML dosyası 50 MB sınırını aşıyor: {filename}")
    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"Geçersiz LandXML XML yapısı ({filename}): {exc}") from exc

    points: list[ElevationPoint] = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag in ("PVI", "ParaCurve", "CircCurve") and elem.text:
            parts = elem.text.strip().split()
            if len(parts) >= 2:
                try:
                    kp_m = float(parts[0])
                    elev_m = float(parts[1])
                    points.append(
                        ElevationPoint(
                            kp_m=round(kp_m, 3),
                            ground_elev_m=round(elev_m, 3),
                            source_file=filename,
                            confidence=0.98,
                        )
                    )
                except ValueError:
                    continue

    if len(points) < 2:
        raise ValueError(f"LandXML dosyasında en az 2 adet <PVI> profil noktası bulunamadı: {filename}")

    points.sort(key=lambda p: p.kp_m)
    return ParsedSheet(
        filename=filename,
        file_type="landxml",
        parser_mode="landxml_profile",
        confidence=0.98,
        points=points,
        warnings=[f"{filename}: LandXML profilinden {len(points)} PVI noktası okundu."],
    )
