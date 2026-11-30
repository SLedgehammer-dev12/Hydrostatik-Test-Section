from __future__ import annotations

import math
from typing import Final

from .models import (
    ElevationPoint,
    PipelineProfile,
    ProbeLocation,
    SectioningPolicy,
    TestSectionResult,
    WallThicknessSegment,
    WtBreakdownItem,
    format_kp,
)

GRAVITY_M_PER_S2: Final[float] = 9.80665
PRESSURE_CONVERSION_PASCAL_TO_BAR: Final[float] = 100000.0
CLASS_1_2_MIN_FACTOR: Final[float] = 1.25
CLASS_3_4_MIN_FACTOR: Final[float] = 1.50
MAX_TEST_SECTION_LENGTH_M: Final[float] = 20000.0
MAX_TEST_SECTION_VOLUME_M3: Final[float] = 12500.0
MAX_PROBE_SPACING_M: Final[float] = 2500.0
PROBE_END_OFFSET_M: Final[float] = 1.0
DEFAULT_WATER_DENSITY_15C: Final[float] = 999.1026


def water_density_kg_per_m3(temp_c: float = 15.0) -> float:
    """Return water density at atmospheric pressure for the given temperature (NGTL 5007 / 5.6)."""
    try:
        from CoolProp.CoolProp import PropsSI

        return float(PropsSI("D", "T", 273.15 + float(temp_c), "P", 101325.0, "Water"))
    except Exception:
        # Pure water density fallback near 15 °C (Kell / IAPWS approximation)
        t = float(temp_c)
        return (
            999.83952
            + 16.945176 * t
            - 7.9870401e-3 * t * t
            - 46.170461e-6 * (t**3)
            + 105.56302e-9 * (t**4)
            - 280.54253e-12 * (t**5)
        ) / (1.0 + 16.879850e-3 * t)


def hydraulic_head_bar(delta_h_m: float, temp_c: float = 15.0) -> float:
    """Compute ΔP = ρ * Δh * g / 100000 (bar) per NGTL 5007 Section 5.6."""
    rho = water_density_kg_per_m3(temp_c)
    return rho * float(delta_h_m) * GRAVITY_M_PER_S2 / PRESSURE_CONVERSION_PASCAL_TO_BAR


def smys_pressure_bar(od_mm: float, wt_mm: float, smys_mpa: float) -> float:
    """Barlow 100% SMYS internal pressure in bar: (2 * SMYS[MPa] * t / D) * 10."""
    return (2.0 * float(smys_mpa) * float(wt_mm) / float(od_mm)) * 10.0


def pipe_internal_volume_m3(od_mm: float, wt_mm: float, length_m: float) -> float:
    """Compute geometric internal volume in m³."""
    id_m = max((float(od_mm) - 2.0 * float(wt_mm)) / 1000.0, 0.0)
    return (math.pi / 4.0) * (id_m**2) * max(float(length_m), 0.0)


def interpolate_elevation(points: list[ElevationPoint], kp_m: float) -> float:
    """Linearly interpolate effective pipe/ground elevation at kp_m."""
    if not points:
        return 0.0
    if kp_m <= points[0].kp_m:
        return points[0].effective_elevation_m()
    if kp_m >= points[-1].kp_m:
        return points[-1].effective_elevation_m()

    lo, hi = 0, len(points) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if points[mid].kp_m <= kp_m:
            lo = mid
        else:
            hi = mid

    p0, p1 = points[lo], points[hi]
    span = p1.kp_m - p0.kp_m
    if span <= 1e-9:
        return p0.effective_elevation_m()
    frac = (kp_m - p0.kp_m) / span
    e0 = p0.effective_elevation_m()
    e1 = p1.effective_elevation_m()
    return e0 + frac * (e1 - e0)


def slice_elevation_points(
    points: list[ElevationPoint], start_kp_m: float, end_kp_m: float
) -> list[tuple[float, float]]:
    """Return sorted (kp_m, elevation_m) pairs within [start_kp_m, end_kp_m] including boundaries."""
    if not points:
        return [(start_kp_m, 0.0), (end_kp_m, 0.0)]

    start_elev = interpolate_elevation(points, start_kp_m)
    end_elev = interpolate_elevation(points, end_kp_m)
    sliced: list[tuple[float, float]] = [(start_kp_m, start_elev)]
    for pt in points:
        if start_kp_m + 1e-6 < pt.kp_m < end_kp_m - 1e-6:
            sliced.append((pt.kp_m, pt.effective_elevation_m()))
    sliced.append((end_kp_m, end_elev))
    return sliced


def compute_probes(start_kp_m: float, end_kp_m: float) -> list[ProbeLocation]:
    """Place temperature probes per NGTL 5007 Section 10.4.3.

    Probes are placed 1 m inside the buried start and end points, with
    intermediate probes spaced at most 2,500 m apart.
    """
    length_m = end_kp_m - start_kp_m
    if length_m <= 0:
        return []
    if length_m <= 2.0 * PROBE_END_OFFSET_M + 1.0:
        mid = 0.5 * (start_kp_m + end_kp_m)
        return [
            ProbeLocation(
                index=1,
                kp_m=round(mid, 2),
                kp_formatted=format_kp(mid),
                distance_from_start_m=round(mid - start_kp_m, 2),
                role="intermediate",
            )
        ]

    first_kp = start_kp_m + PROBE_END_OFFSET_M
    last_kp = end_kp_m - PROBE_END_OFFSET_M
    inner_span = last_kp - first_kp
    intervals = max(1, math.ceil(inner_span / MAX_PROBE_SPACING_M))
    step = inner_span / intervals

    probes: list[ProbeLocation] = []
    for i in range(intervals + 1):
        kp = first_kp + i * step
        if i == 0:
            role = "start_offset"
        elif i == intervals:
            role = "end_offset"
            kp = last_kp
        else:
            role = "intermediate"
        probes.append(
            ProbeLocation(
                index=i + 1,
                kp_m=round(kp, 2),
                kp_formatted=format_kp(kp),
                distance_from_start_m=round(kp - start_kp_m, 2),
                role=role,
            )
        )
    return probes


def _resolve_wt_breakdown(
    profile: PipelineProfile, start_kp_m: float, end_kp_m: float
) -> list[WtBreakdownItem]:
    segments = sorted(profile.wt_segments, key=lambda s: (s.start_kp_m, s.end_kp_m))
    if not segments:
        segments = [
            WallThicknessSegment(
                start_kp_m=start_kp_m,
                end_kp_m=end_kp_m,
                wall_thickness_mm=profile.default_wall_thickness_mm,
                od_mm=profile.od_mm,
                smys_mpa=profile.smys_mpa,
                material_grade=profile.material_grade,
            )
        ]

    items: list[WtBreakdownItem] = []
    cursor = start_kp_m

    for seg in segments:
        if seg.end_kp_m <= start_kp_m + 1e-6 or seg.start_kp_m >= end_kp_m - 1e-6:
            continue
        ov_start = max(start_kp_m, seg.start_kp_m)
        ov_end = min(end_kp_m, seg.end_kp_m)
        if ov_start > cursor + 1e-3:
            gap_len = ov_start - cursor
            items.append(
                _build_wt_item(
                    cursor,
                    ov_start,
                    gap_len,
                    profile.default_wall_thickness_mm,
                    profile.od_mm,
                    profile.smys_mpa,
                    profile.material_grade,
                )
            )
        seg_len = ov_end - max(cursor, ov_start)
        if seg_len > 1e-3:
            s_cur = max(cursor, ov_start)
            items.append(
                _build_wt_item(
                    s_cur,
                    ov_end,
                    seg_len,
                    seg.wall_thickness_mm,
                    seg.od_mm or profile.od_mm,
                    seg.smys_mpa or profile.smys_mpa,
                    seg.material_grade or profile.material_grade,
                )
            )
            cursor = ov_end

    if cursor < end_kp_m - 1e-3:
        items.append(
            _build_wt_item(
                cursor,
                end_kp_m,
                end_kp_m - cursor,
                profile.default_wall_thickness_mm,
                profile.od_mm,
                profile.smys_mpa,
                profile.material_grade,
            )
        )

    return items


def _build_wt_item(
    start_kp_m: float,
    end_kp_m: float,
    length_m: float,
    wt_mm: float,
    od_mm: float,
    smys_mpa: float,
    material_grade: str,
) -> WtBreakdownItem:
    vol = pipe_internal_volume_m3(od_mm, wt_mm, length_m)
    p100 = smys_pressure_bar(od_mm, wt_mm, smys_mpa)
    return WtBreakdownItem(
        start_kp_m=round(start_kp_m, 2),
        end_kp_m=round(end_kp_m, 2),
        length_m=round(length_m, 2),
        wall_thickness_mm=round(wt_mm, 3),
        od_mm=round(od_mm, 2),
        smys_mpa=round(smys_mpa, 2),
        material_grade=material_grade,
        volume_m3=round(vol, 3),
        p_100_smys_bar=round(p100, 3),
    )


def _governing_location_class(
    profile: PipelineProfile, start_kp_m: float, end_kp_m: float
) -> int:
    governing = profile.default_location_class
    for zone in profile.class_zones:
        if zone.end_kp_m > start_kp_m + 1e-6 and zone.start_kp_m < end_kp_m - 1e-6:
            if zone.location_class > governing:
                governing = zone.location_class
    return governing


def _nearest_water_source_name(profile: PipelineProfile, kp_m: float) -> str | None:
    if not profile.water_sources:
        return None
    best = min(profile.water_sources, key=lambda ws: abs(ws.kp_m - kp_m))
    dist = abs(best.kp_m - kp_m)
    return f"{best.name} ({dist:.0f} m)"


def evaluate_section(
    profile: PipelineProfile,
    start_kp_m: float,
    end_kp_m: float,
    policy: SectioningPolicy,
    section_no: int = 1,
) -> TestSectionResult:
    """Evaluate a candidate test section against NGTL 5007 & user policy."""
    sorted_pts = sorted(profile.points, key=lambda p: p.kp_m)
    sliced = slice_elevation_points(sorted_pts, start_kp_m, end_kp_m)
    length_m = max(end_kp_m - start_kp_m, 0.0)

    start_elev = sliced[0][1]
    end_elev = sliced[-1][1]
    min_kp, min_elev = min(sliced, key=lambda pair: pair[1])
    max_kp, max_elev = max(sliced, key=lambda pair: pair[1])

    wt_breakdown = _resolve_wt_breakdown(profile, start_kp_m, end_kp_m)
    total_volume_m3 = sum(item.volume_m3 for item in wt_breakdown)

    governing_class = _governing_location_class(profile, start_kp_m, end_kp_m)
    min_factor = CLASS_3_4_MIN_FACTOR if governing_class >= 3 else CLASS_1_2_MIN_FACTOR

    p_min_bar = profile.design_pressure_bar * min_factor
    hydraulic_span_bar = hydraulic_head_bar(max_elev - min_elev, policy.water_temp_c)
    p_max_bar = p_min_bar + hydraulic_span_bar
    p_start_bar = p_min_bar + hydraulic_head_bar(max_elev - start_elev, policy.water_temp_c)
    p_end_bar = p_min_bar + hydraulic_head_bar(max_elev - end_elev, policy.water_temp_c)

    # Conservative rule: weakest pipe segment (lowest 100% SMYS pressure) x lowest elevation (P_max)
    limiting_seg = min(wt_breakdown, key=lambda item: item.p_100_smys_bar)
    limiting_p_100 = limiting_seg.p_100_smys_bar
    allowable_p_max_bar = max(
        limiting_p_100 * (policy.smys_limit_pct / 100.0) - policy.pressure_margin_bar,
        0.0,
    )
    smys_utilization_pct = (p_max_bar / limiting_p_100 * 100.0) if limiting_p_100 > 0 else 999.0

    within_length = length_m <= policy.max_length_m + 1e-6
    within_volume = total_volume_m3 <= policy.max_volume_m3 + 1e-6
    within_pressure = p_max_bar <= allowable_p_max_bar + 1e-6

    reasons: list[str] = []
    if not within_length:
        reasons.append(
            f"Uzunluk ({length_m:.0f} m) maksimum limiti ({policy.max_length_m:.0f} m) aşıyor."
        )
    if not within_volume:
        reasons.append(
            f"Hacim ({total_volume_m3:.1f} m³) maksimum limiti ({policy.max_volume_m3:.1f} m³) aşıyor."
        )
    if not within_pressure:
        reasons.append(
            f"Pmax ({p_max_bar:.2f} bar), izin verilen %{policy.smys_limit_pct:.1f} SMYS - "
            f"{policy.pressure_margin_bar:.1f} bar marj limitini ({allowable_p_max_bar:.2f} bar) aşıyor "
            f"(en ince et kalınlığı {limiting_seg.wall_thickness_mm:.2f} mm, kot {min_elev:.2f} m)."
        )

    features_inside: list[str] = []
    is_pretest = False
    for feat in profile.features:
        if feat.kp_end_m > start_kp_m + 1e-3 and feat.kp_start_m < end_kp_m - 1e-3:
            features_inside.append(f"{feat.name} ({format_kp(feat.kp_start_m)})")
            if (
                (policy.isolate_crossings_as_pretest or feat.isolate_pretest)
                and feat.feature_type not in {"pig_station", "valve_station"}
                and start_kp_m >= feat.kp_start_m - 5.0
                and end_kp_m <= feat.kp_end_m + 5.0
            ):
                is_pretest = True

    label = f"Bölüm {section_no}" + (" (Ön Test)" if is_pretest else "")
    probes = compute_probes(start_kp_m, end_kp_m)

    return TestSectionResult(
        section_no=section_no,
        label=label,
        start_kp_m=round(start_kp_m, 2),
        end_kp_m=round(end_kp_m, 2),
        start_kp_formatted=format_kp(start_kp_m),
        end_kp_formatted=format_kp(end_kp_m),
        length_m=round(length_m, 2),
        volume_m3=round(total_volume_m3, 3),
        start_elevation_m=round(start_elev, 3),
        end_elevation_m=round(end_elev, 3),
        min_elevation_m=round(min_elev, 3),
        min_elevation_kp_m=round(min_kp, 2),
        max_elevation_m=round(max_elev, 3),
        max_elevation_kp_m=round(max_kp, 2),
        governing_class=governing_class,
        min_test_factor=min_factor,
        design_pressure_bar=round(profile.design_pressure_bar, 2),
        p_min_bar=round(p_min_bar, 3),
        hydraulic_span_bar=round(hydraulic_span_bar, 3),
        p_max_bar=round(p_max_bar, 3),
        p_start_bar=round(p_start_bar, 3),
        p_end_bar=round(p_end_bar, 3),
        limiting_wt_mm=limiting_seg.wall_thickness_mm,
        limiting_od_mm=limiting_seg.od_mm,
        limiting_smys_mpa=limiting_seg.smys_mpa,
        limiting_p_100_smys_bar=round(limiting_p_100, 3),
        allowable_p_max_bar=round(allowable_p_max_bar, 3),
        smys_utilization_pct=round(smys_utilization_pct, 2),
        within_length_limit=within_length,
        within_volume_limit=within_volume,
        within_pressure_limit=within_pressure,
        feasible=within_length and within_volume and within_pressure,
        infeasible_reasons=reasons,
        wt_breakdown=wt_breakdown,
        probes=probes,
        nearest_start_water_source=_nearest_water_source_name(profile, start_kp_m),
        nearest_end_water_source=_nearest_water_source_name(profile, end_kp_m),
        is_pretest_crossing=is_pretest,
        features_inside=features_inside,
    )
