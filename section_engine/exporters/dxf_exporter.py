from __future__ import annotations

from io import StringIO

import ezdxf
from ezdxf.enums import TextEntityAlignment

from section_engine.domain.models import PipelineProfile, SectioningPlanResult, format_kp


def export_dxf_bytes(
    profile: PipelineProfile,
    plan: SectioningPlanResult,
    vertical_exag: float = 10.0,
) -> bytes:
    """Export layered CAD drawing (.dxf) with vertically scaled profile, deduplicated boundaries, features, and probes."""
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
        vx = max(1.0, float(vertical_exag))
        span_m = max(pts[-1].kp_m - pts[0].kp_m, 500.0)
        txt_h = max(6.0, min(40.0, span_m / 450.0))
        probe_r = max(2.0, min(14.0, span_m / 900.0))

        ground_coords = [(p.kp_m, p.ground_elev_m * vx) for p in pts]
        msp.add_lwpolyline(ground_coords, dxfattribs={"layer": "PROFILE_GROUND"})

        pipe_coords = [(p.kp_m, p.effective_elevation_m() * vx) for p in pts]
        msp.add_lwpolyline(pipe_coords, dxfattribs={"layer": "PROFILE_PIPE"})

        min_el = min(p.effective_elevation_m() for p in pts) * vx - txt_h * 3.0
        max_el = max(p.effective_elevation_m() for p in pts) * vx + txt_h * 4.0

        drawn_bounds: set[float] = set()
        for sec in plan.sections:
            for x_bound in (sec.start_kp_m, sec.end_kp_m):
                rk = round(x_bound, 2)
                if rk not in drawn_bounds:
                    drawn_bounds.add(rk)
                    msp.add_line(
                        (x_bound, min_el),
                        (x_bound, max_el),
                        dxfattribs={"layer": "TEST_SECTIONS"},
                    )
            mid_x = 0.5 * (sec.start_kp_m + sec.end_kp_m)
            t_ent = msp.add_text(
                f"{sec.label} | L={sec.length_m:.0f}m | Pmin={sec.p_min_bar:.1f} / Pmax={sec.p_max_bar:.1f} bar",
                height=txt_h,
                dxfattribs={"layer": "TEST_SECTIONS"},
            )
            t_ent.set_placement((mid_x, max_el + txt_h * 0.8), align=TextEntityAlignment.MIDDLE_CENTER)

            for probe in sec.probes:
                msp.add_circle(
                    (probe.kp_m, min_el + txt_h * 0.9),
                    radius=probe_r,
                    dxfattribs={"layer": "TEMP_PROBES"},
                )

        for idx, feat in enumerate(profile.features):
            y_off = min_el - txt_h * (1.8 + (idx % 3) * 1.4)
            msp.add_text(
                f"{feat.name} ({format_kp(feat.kp_start_m)})",
                height=txt_h * 0.78,
                dxfattribs={"layer": "FEATURES", "insert": (feat.kp_start_m, y_off)},
            )

        msp.add_text(
            f"{plan.project_name} | Bölüm: {plan.section_count} | Toplam: {plan.total_length_m:.0f} m | Düşey Abartı: {vx:.0f}x",
            height=txt_h * 1.35,
            dxfattribs={"layer": "TITLE_BLOCK", "insert": (pts[0].kp_m, max_el + txt_h * 3.2)},
        )

    sio = StringIO()
    doc.write(sio)
    return sio.getvalue().encode("utf-8")
