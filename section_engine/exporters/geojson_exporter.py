from __future__ import annotations

import json

from section_engine.domain.alignment import build_utm_evaluator
from section_engine.domain.geodesy import KmzCrsConfig, tm_to_wgs84
from section_engine.domain.models import PipelineProfile, SectioningPlanResult, format_kp
from section_engine.domain.physics import slice_elevation_points
from section_engine.exporters.kmz_exporter import _interpolate_elev_pts


def export_geojson_bytes(
    profile: PipelineProfile,
    plan: SectioningPlanResult,
    crs: KmzCrsConfig | None = None,
) -> bytes:
    """Export RFC 7946 GeoJSON FeatureCollection for QGIS/ArcGIS/web GIS tools."""
    cfg = crs or KmzCrsConfig()
    eval_utm = build_utm_evaluator(profile.horizontal_curves, profile.min_kp_m, profile.max_kp_m)
    if eval_utm is None:
        raise ValueError(
            "GeoJSON dışa aktarımı için en az 2 adet UTM (Y/X) koordinatlı SOME/kurp noktası gereklidir."
        )

    sorted_pts = sorted(profile.points, key=lambda p: p.kp_m)

    def to_coord(
        kp_m: float, easting_override: float | None = None, northing_override: float | None = None
    ) -> list[float]:
        if easting_override is not None and northing_override is not None:
            ex, ny = easting_override, northing_override
        else:
            ex, ny = eval_utm(kp_m)
        lat, lon = tm_to_wgs84(
            ex, ny, cfg.crs_type, cfg.central_meridian, cfg.utm_zone, swap_xy=cfg.swap_xy
        )
        el = _interpolate_elev_pts(sorted_pts, kp_m)
        return [round(lon, 7), round(lat, 7), round(el, 2)]

    features: list[dict] = []
    for sec in plan.sections:
        kps = [kp for kp, _ in slice_elevation_points(sorted_pts, sec.start_kp_m, sec.end_kp_m)]
        extra_kps: set[float] = set(kps)
        for c in profile.horizontal_curves:
            for ck in (c.to_kp_m, c.kp_m, c.tf_kp_m):
                if ck is not None and sec.start_kp_m < ck < sec.end_kp_m:
                    extra_kps.add(ck)
            if c.to_kp_m is not None and c.tf_kp_m is not None and c.tf_kp_m > c.to_kp_m + 5.0:
                a = max(sec.start_kp_m, c.to_kp_m)
                b = min(sec.end_kp_m, c.tf_kp_m)
                if b > a + 2.0:
                    for step_i in range(1, 13):
                        extra_kps.add(a + (b - a) * (step_i / 13.0))
        coords = [to_coord(k) for k in sorted(extra_kps)]
        if len(coords) >= 2:
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": coords},
                    "properties": {
                        "layer": "section",
                        "section_no": sec.section_no,
                        "label": sec.label,
                        "feasible": sec.feasible,
                        "start_kp": sec.start_kp_formatted,
                        "end_kp": sec.end_kp_formatted,
                        "length_m": sec.length_m,
                        "volume_m3": sec.volume_m3,
                        "p_min_bar": sec.p_min_bar,
                        "p_max_bar": sec.p_max_bar,
                        "smys_utilization_pct": sec.smys_utilization_pct,
                        "governing_class": sec.governing_class,
                        "header_rating_bar": sec.header_rating_bar,
                        "vp_m3_per_bar": sec.vp_m3_per_bar,
                        "dp_dt_bar_per_c": sec.dp_dt_bar_per_c,
                    },
                }
            )

    split_kps = plan.split_kps or (
        [plan.sections[0].start_kp_m, *(s.end_kp_m for s in plan.sections)] if plan.sections else []
    )
    for idx, kp in enumerate(split_kps):
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": to_coord(kp)},
                "properties": {
                    "layer": "test_header",
                    "index": idx,
                    "kp_m": kp,
                    "kp_formatted": format_kp(kp),
                },
            }
        )

    for sec in plan.sections:
        for pr in sec.probes:
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": to_coord(pr.kp_m)},
                    "properties": {
                        "layer": "temperature_probe",
                        "section_no": sec.section_no,
                        "probe_index": pr.index,
                        "kp_m": pr.kp_m,
                        "kp_formatted": pr.kp_formatted,
                        "has_soil_probe": pr.has_soil_probe,
                    },
                }
            )

    for feat in profile.features:
        mid_kp = 0.5 * (feat.kp_start_m + feat.kp_end_m)
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": to_coord(mid_kp)},
                "properties": {
                    "layer": "crossing",
                    "name": feat.name,
                    "feature_type": feat.feature_type,
                    "kp_start_m": feat.kp_start_m,
                    "kp_end_m": feat.kp_end_m,
                },
            }
        )

    for ws in profile.water_sources:
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": to_coord(ws.kp_m)},
                "properties": {
                    "layer": "water_source",
                    "name": ws.name,
                    "kp_m": ws.kp_m,
                    "kp_formatted": format_kp(ws.kp_m),
                    "has_road_access": ws.has_road_access,
                    "purpose": ws.purpose,
                },
            }
        )

    for c in profile.horizontal_curves:
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": to_coord(c.kp_m, c.easting_m, c.northing_m)},
                "properties": {
                    "layer": "horizontal_curve",
                    "some_no": c.some_no,
                    "kp_m": c.kp_m,
                    "kp_formatted": format_kp(c.kp_m),
                    "radius_m": c.radius_m,
                    "tangent_m": c.tangent_m,
                    "arc_length_m": c.arc_length_m,
                },
            }
        )

    payload = {
        "type": "FeatureCollection",
        "name": f"{plan.project_name} HydroSection Plan",
        "features": features,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
