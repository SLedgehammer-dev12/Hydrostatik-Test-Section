from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from section_engine.domain.models import PipelineProfile, SectioningPlanResult


def export_hydro_sessions_json_bytes(
    profile: PipelineProfile, plan: SectioningPlanResult
) -> bytes:
    """Export test sections in HYDRO TestSession-compatible JSON format.

    Each section maps directly to HYDRO's `TestSession` dataclass fields:
    id, name, created_at, updated_at, inputs, geometry_segments, results, notes, is_active.
    """
    now = datetime.now(timezone.utc).isoformat()
    sessions: list[dict[str, object]] = []

    for sec in plan.sections:
        geom_segments = [
            {
                "length_m": item.length_m,
                "outside_diameter_mm": item.od_mm,
                "wall_thickness_mm": item.wall_thickness_mm,
                "smys_mpa": item.smys_mpa,
                "material_grade": item.material_grade or profile.material_grade,
            }
            for item in sec.wt_breakdown
        ]

        session_obj = {
            "id": uuid.uuid4().hex[:12],
            "name": f"{plan.project_name} - {sec.label} ({sec.start_kp_formatted}..{sec.end_kp_formatted})",
            "created_at": now,
            "updated_at": now,
            "inputs": {
                "outside_diameter_mm": sec.limiting_od_mm,
                "wall_thickness_mm": sec.limiting_wt_mm,
                "length_m": sec.length_m,
                "design_pressure_bar": sec.design_pressure_bar,
                "smys_mpa": sec.limiting_smys_mpa,
                "material_grade": profile.material_grade,
                "location_class": sec.governing_class,
                "highest_elevation_m": sec.max_elevation_m,
                "lowest_elevation_m": sec.min_elevation_m,
                "start_elevation_m": sec.start_elevation_m,
                "end_elevation_m": sec.end_elevation_m,
                "test_pressure_bar": sec.p_max_bar,
                "p_min_bar": sec.p_min_bar,
                "p_start_bar": sec.p_start_bar,
                "p_end_bar": sec.p_end_bar,
                "water_temp_c": plan.policy.water_temp_c,
                "start_kp": sec.start_kp_formatted,
                "end_kp": sec.end_kp_formatted,
            },
            "geometry_segments": geom_segments,
            "results": [
                {
                    "section_no": sec.section_no,
                    "volume_m3": sec.volume_m3,
                    "hydraulic_span_bar": sec.hydraulic_span_bar,
                    "p_min_bar": sec.p_min_bar,
                    "p_max_bar": sec.p_max_bar,
                    "p_start_bar": sec.p_start_bar,
                    "p_end_bar": sec.p_end_bar,
                    "limiting_p_100_smys_bar": sec.limiting_p_100_smys_bar,
                    "smys_utilization_pct": sec.smys_utilization_pct,
                    "feasible": sec.feasible,
                    "probe_count": len(sec.probes),
                }
            ],
            "notes": (
                f"NGTL 5007 otomatik bölümleme çıktısı. "
                f"Başlangıç KP: {sec.start_kp_formatted}, Bitiş KP: {sec.end_kp_formatted}. "
                f"Sıcaklık prob sayısı: {len(sec.probes)}."
            ),
            "is_active": sec.section_no == 1,
        }
        sessions.append(session_obj)

    payload = {
        "schema": "hydro_test_sessions_v1",
        "exported_at": now,
        "project_name": plan.project_name,
        "section_count": len(sessions),
        "sessions": sessions,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
