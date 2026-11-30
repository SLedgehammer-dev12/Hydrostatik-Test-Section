from __future__ import annotations

from io import StringIO

import ezdxf

from section_engine.domain.models import PipelineProfile, SectioningPlanResult, format_kp


def export_dxf_bytes(profile: PipelineProfile, plan: SectioningPlanResult) -> bytes:
    """Export layered CAD drawing (.dxf) with profile, section boundaries, features, and probes."""
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()

    layers = [
        ("PROFILE_GROUND", 3),
        ("PROFILE_PIPE", 5),
        ("TEST_SECTIONS", 1),
        ("FEATURES", 6),
        ("TEMP_PROBES", 4),
        ("TITLE_BLOCK", 7),
    ]
    for name, color in layers:
        if name not in doc.layers:
            doc.layers.add(name, color=color)

    pts = sorted(profile.points, key=lambda p: p.kp_m)
    if pts:
        ground_coords = [(p.kp_m, p.ground_elev_m) for p in pts]
        msp.add_lwpolyline(ground_coords, dxfattribs={"layer": "PROFILE_GROUND"})

        pipe_coords = [(p.kp_m, p.effective_elevation_m()) for p in pts]
        msp.add_lwpolyline(pipe_coords, dxfattribs={"layer": "PROFILE_PIPE"})

        min_el = min(p.effective_elevation_m() for p in pts) - 15.0
        max_el = max(p.effective_elevation_m() for p in pts) + 25.0

        for sec in plan.sections:
            for x_bound in (sec.start_kp_m, sec.end_kp_m):
                msp.add_line(
                    (x_bound, min_el),
                    (x_bound, max_el),
                    dxfattribs={"layer": "TEST_SECTIONS"},
                )
            mid_x = 0.5 * (sec.start_kp_m + sec.end_kp_m)
            msp.add_text(
                f"{sec.label} | L={sec.length_m:.0f}m | Pmin={sec.p_min_bar:.1f} / Pmax={sec.p_max_bar:.1f} bar",
                height=12.0,
                dxfattribs={"layer": "TEST_SECTIONS", "insert": (mid_x, max_el + 5.0)},
            )
            for probe in sec.probes:
                msp.add_circle(
                    (probe.kp_m, min_el + 5.0),
                    radius=4.0,
                    dxfattribs={"layer": "TEMP_PROBES"},
                )

        for feat in profile.features:
            msp.add_text(
                f"{feat.name} ({format_kp(feat.kp_start_m)})",
                height=9.0,
                dxfattribs={"layer": "FEATURES", "insert": (feat.kp_start_m, min_el - 12.0)},
            )

        msp.add_text(
            f"{plan.project_name} | Bölüm Sayısı: {plan.section_count} | Toplam: {plan.total_length_m:.0f} m",
            height=16.0,
            dxfattribs={"layer": "TITLE_BLOCK", "insert": (pts[0].kp_m, max_el + 30.0)},
        )

    sio = StringIO()
    doc.write(sio)
    return sio.getvalue().encode("utf-8")
