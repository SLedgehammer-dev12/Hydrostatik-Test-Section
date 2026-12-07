from __future__ import annotations

import functools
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


@functools.lru_cache(maxsize=32)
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


@functools.lru_cache(maxsize=256)
def water_ab_coefficients(temp_c: float = 15.0, pressure_bar: float = 100.0) -> tuple[float, float]:
    """Return NGTL 5007 Section 5.5 / 13 / 15.2 water compressibility A (1e-6/bar) and net thermal diff B (1e-6/°C)."""
    t = float(temp_c)
    p = max(1.0, float(pressure_bar))
    try:
        from CoolProp.CoolProp import PropsSI

        t_k = 273.15 + t
        p_pa = p * PRESSURE_CONVERSION_PASCAL_TO_BAR
        kappa_t_pa = float(PropsSI("ISOTHERMAL_COMPRESSIBILITY", "T", t_k, "P", p_pa, "Water"))
        beta_k = float(PropsSI("ISOBARIC_EXPANSION_COEFFICIENT", "T", t_k, "P", p_pa, "Water"))
        a_coeff = max(20.0, kappa_t_pa * 1e11)
        b_coeff = (beta_k - 3.0 * 1.11e-5) * 1e6
        return (round(a_coeff, 4), round(b_coeff, 4))
    except Exception:
        # Smooth analytical fallback calibrated to IAPWS-95 near 0-40 °C, 1-150 bar
        a_coeff = max(35.0, 47.2 - 0.015 * p - 0.11 * (t - 15.0))
        alpha_w = 1.50e-4 + 1.05e-5 * (t - 15.0) + 1.4e-7 * p
        b_coeff = (alpha_w - 3.33e-5) * 1e6
        return (round(a_coeff, 4), round(b_coeff, 4))


def generate_ab_table(
    temp_min_c: int = 5,
    temp_max_c: int = 30,
    pressures_bar: tuple[int, ...] = (50, 75, 100, 125, 150),
) -> list[dict[str, float]]:
    """Generate NGTL 5007 Section 5.5 reference A & B coefficient grid across temperature and pressure."""
    rows: list[dict[str, float]] = []
    for t in range(int(temp_min_c), int(temp_max_c) + 1):
        for p in pressures_bar:
            a_val, b_val = water_ab_coefficients(float(t), float(p))
            rows.append(
                {
                    "temp_c": float(t),
                    "pressure_bar": float(p),
                    "a_1e6_per_bar": a_val,
                    "b_1e6_per_c": b_val,
                }
            )
    return rows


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
    if end_kp_m - start_kp_m <= 1e-6:
        return []

    overlapping = [
        seg
        for seg in profile.wt_segments
        if seg.end_kp_m > start_kp_m + 1e-6 and seg.start_kp_m < end_kp_m - 1e-6
    ]
    if not overlapping:
        return [
            _build_wt_item(
                start_kp_m,
                end_kp_m,
                end_kp_m - start_kp_m,
                profile.default_wall_thickness_mm,
                profile.od_mm,
                profile.smys_mpa,
                profile.material_grade,
            )
        ]

    # Partition into elementary intervals so overlapping WT segments pick the weakest SMYS cleanly
    breaks: set[float] = {start_kp_m, end_kp_m}
    for seg in overlapping:
        breaks.add(max(start_kp_m, seg.start_kp_m))
        breaks.add(min(end_kp_m, seg.end_kp_m))
    pts = sorted(breaks)

    raw_spans: list[tuple[float, float, float, float, float, str]] = []
    for a, b in zip(pts, pts[1:]):
        if b - a <= 1e-3:
            continue
        mid = 0.5 * (a + b)
        covering = [s for s in overlapping if s.start_kp_m <= mid <= s.end_kp_m]
        if covering:
            chosen = min(
                covering,
                key=lambda s: smys_pressure_bar(
                    s.od_mm or profile.od_mm,
                    s.wall_thickness_mm,
                    s.smys_mpa or profile.smys_mpa,
                ),
            )
            spec = (
                chosen.wall_thickness_mm,
                chosen.od_mm or profile.od_mm,
                chosen.smys_mpa or profile.smys_mpa,
                chosen.material_grade or profile.material_grade,
            )
        else:
            spec = (
                profile.default_wall_thickness_mm,
                profile.od_mm,
                profile.smys_mpa,
                profile.material_grade,
            )

        if raw_spans and raw_spans[-1][2:] == spec and abs(raw_spans[-1][1] - a) <= 1e-3:
            pa, _, wt, od, smys, grade = raw_spans[-1]
            raw_spans[-1] = (pa, b, wt, od, smys, grade)
        else:
            raw_spans.append((a, b, *spec))

    return [
        _build_wt_item(a, b, b - a, wt, od, smys, grade)
        for a, b, wt, od, smys, grade in raw_spans
    ]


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
        start_kp_m=round(start_kp_m, 3),
        end_kp_m=round(end_kp_m, 3),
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
    overlapping: list[tuple[float, float, int]] = []
    for zone in profile.class_zones:
        if zone.end_kp_m > start_kp_m + 1e-6 and zone.start_kp_m < end_kp_m - 1e-6:
            overlapping.append(
                (max(start_kp_m, zone.start_kp_m), min(end_kp_m, zone.end_kp_m), zone.location_class)
            )
    if not overlapping:
        return profile.default_location_class

    max_explicit = max(z[2] for z in overlapping)
    intervals = sorted((a, b) for a, b, _ in overlapping)
    merged_cov = 0.0
    cur_a, cur_b = intervals[0]
    for a, b in intervals[1:]:
        if a <= cur_b + 1e-3:
            cur_b = max(cur_b, b)
        else:
            merged_cov += cur_b - cur_a
            cur_a, cur_b = a, b
    merged_cov += cur_b - cur_a

    # Only fall back to default_location_class if there are uncovered gaps
    if merged_cov < (end_kp_m - start_kp_m) - 1e-2:
        return max(max_explicit, profile.default_location_class)
    return max_explicit


def _find_internal_extrema(
    sliced: list[tuple[float, float]], prominence_m: float = 2.0
) -> tuple[list[float], list[float]]:
    """Detect intermediate local peaks (air vent candidates) and valleys (drain candidates)."""
    if len(sliced) < 3:
        return ([], [])
    peaks: list[float] = []
    valleys: list[float] = []
    for idx in range(1, len(sliced) - 1):
        kp, el = sliced[idx]
        left_min = min(e for _, e in sliced[max(0, idx - 5) : idx])
        right_min = min(e for _, e in sliced[idx + 1 : min(len(sliced), idx + 6)])
        left_max = max(e for _, e in sliced[max(0, idx - 5) : idx])
        right_max = max(e for _, e in sliced[idx + 1 : min(len(sliced), idx + 6)])
        if el > sliced[idx - 1][1] and el >= sliced[idx + 1][1]:
            if el - max(left_min, right_min) >= prominence_m:
                peaks.append(round(kp, 2))
        elif el < sliced[idx - 1][1] and el <= sliced[idx + 1][1]:
            if min(left_max, right_max) - el >= prominence_m:
                valleys.append(round(kp, 2))
    return (peaks, valleys)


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
    if not wt_breakdown:
        wt_breakdown = [
            _build_wt_item(
                start_kp_m,
                end_kp_m,
                0.0,
                profile.default_wall_thickness_mm,
                profile.od_mm,
                profile.smys_mpa,
                profile.material_grade,
            )
        ]
    total_volume_m3 = sum(item.volume_m3 for item in wt_breakdown)

    governing_class = _governing_location_class(profile, start_kp_m, end_kp_m)
    min_factor = CLASS_3_4_MIN_FACTOR if governing_class >= 3 else CLASS_1_2_MIN_FACTOR

    p_min_bar = profile.design_pressure_bar * min_factor
    hydraulic_span_bar = hydraulic_head_bar(max_elev - min_elev, policy.water_temp_c)
    p_max_bar = p_min_bar + hydraulic_span_bar
    p_start_bar = p_min_bar + hydraulic_head_bar(max_elev - start_elev, policy.water_temp_c)
    p_end_bar = p_min_bar + hydraulic_head_bar(max_elev - end_elev, policy.water_temp_c)

    # Conservative rule (default): weakest pipe segment x lowest elevation (P_max)
    # Local SMYS mode (policy.local_smys_check=True): check P_local(kp) against local WT(kp)
    limiting_seg = min(wt_breakdown, key=lambda item: item.p_100_smys_bar)
    limiting_p_100 = limiting_seg.p_100_smys_bar
    smys_factor = policy.smys_limit_pct / 100.0
    allowable_p_max_bar = max(
        limiting_p_100 * smys_factor - policy.pressure_margin_bar,
        0.0,
    )
    smys_utilization_pct = (p_max_bar / limiting_p_100 * 100.0) if limiting_p_100 > 0 else 999.0

    local_exceeded = False
    worst_local_p = p_max_bar
    worst_local_elev = min_elev
    if policy.local_smys_check and wt_breakdown:
        max_local_util = 0.0
        worst_local_seg = limiting_seg
        worst_local_allow = allowable_p_max_bar
        check_samples: list[tuple[float, float]] = list(sliced)
        for seg in wt_breakdown:
            for k_b in (seg.start_kp_m, seg.end_kp_m):
                check_samples.append((k_b, interpolate_elevation(sorted_pts, k_b)))
        for s_kp, s_el in check_samples:
            p_loc = p_min_bar + hydraulic_head_bar(max_elev - s_el, policy.water_temp_c)
            covering_segs = [
                seg for seg in wt_breakdown if seg.start_kp_m - 1e-2 <= s_kp <= seg.end_kp_m + 1e-2
            ]
            seg_here = (
                min(covering_segs, key=lambda seg: seg.p_100_smys_bar)
                if covering_segs
                else limiting_seg
            )
            seg_allow = max(seg_here.p_100_smys_bar * smys_factor - policy.pressure_margin_bar, 0.0)
            util = (p_loc / seg_here.p_100_smys_bar * 100.0) if seg_here.p_100_smys_bar > 0 else 999.0
            if util > max_local_util:
                max_local_util = util
                worst_local_seg = seg_here
                worst_local_allow = seg_allow
                worst_local_p = p_loc
                worst_local_elev = s_el
            if p_loc > seg_allow + 1e-6:
                local_exceeded = True
        limiting_seg = worst_local_seg
        limiting_p_100 = worst_local_seg.p_100_smys_bar
        allowable_p_max_bar = worst_local_allow
        smys_utilization_pct = max_local_util

    within_length = length_m <= policy.max_length_m + 1e-6
    within_volume = total_volume_m3 <= policy.max_volume_m3 + 1e-6
    within_pressure = (not local_exceeded) if policy.local_smys_check else (p_max_bar <= allowable_p_max_bar + 1e-6)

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
        report_p = worst_local_p if policy.local_smys_check else p_max_bar
        report_elev = worst_local_elev if policy.local_smys_check else min_elev
        reasons.append(
            f"Pmax ({report_p:.2f} bar), izin verilen %{policy.smys_limit_pct:.1f} SMYS - "
            f"{policy.pressure_margin_bar:.1f} bar marj limitini ({allowable_p_max_bar:.2f} bar) aşıyor "
            f"(en ince/kritik et kalınlığı {limiting_seg.wall_thickness_mm:.2f} mm, kot {report_elev:.2f} m)."
        )

    # NGTL 5007 Sections 6, 13 & 15.2 extended field engineering calculations
    header_rating_bar = round(1.33 * p_max_bar, 2)
    p_avg = 0.5 * (p_min_bar + p_max_bar)
    a_coeff, b_coeff = water_ab_coefficients(policy.water_temp_c, p_avg)
    welded_k = 1.02
    total_vp = 0.0
    weighted_pipe_term = 0.0
    for item in wt_breakdown:
        r_i = max((item.od_mm - 2.0 * item.wall_thickness_mm) * 0.5, 1.0)
        pipe_term = 0.884 * r_i / max(item.wall_thickness_mm, 0.1)
        total_vp += ((pipe_term + a_coeff) * 1e-6) * item.volume_m3 * welded_k
        weighted_pipe_term += pipe_term * item.volume_m3
    avg_pipe_term = (weighted_pipe_term / total_volume_m3) if total_volume_m3 > 1e-9 else 0.0
    dp_dt_bar_per_c = b_coeff / max(avg_pipe_term + a_coeff, 1e-6)
    yield_vol_02 = round(0.002 * total_volume_m3, 3)
    if end_elev >= start_elev + 1.0:
        fill_direction = "Başlangıç → Bitiş (Yokuş Yukarı)"
    elif start_elev >= end_elev + 1.0:
        fill_direction = "Bitiş → Başlangıç (Yokuş Yukarı)"
    else:
        fill_direction = "Başlangıç → Bitiş (Yatay)"
    air_vents, drains = _find_internal_extrema(sliced, prominence_m=2.0)

    causes = list(reasons)
    if not within_pressure and not policy.split_on_wt_change and len({round(i.wall_thickness_mm, 2) for i in wt_breakdown}) > 1:
        causes.append(
            "Çoklu et kalınlığı nedeniyle vadi basıncı ince et kalınlığına göre sınırlandı; 'Et Kalınlığı Değişiminde Böl' veya 'Yerel SMYS' denenebilir."
        )

    features_inside: list[str] = []
    is_pretest = False
    feat_tol = max(5.0, policy.crossing_buffer_m + 5.0)
    pretest_spans: list[tuple[float, float]] = []
    for feat in profile.features:
        if feat.kp_end_m > start_kp_m + 1e-3 and feat.kp_start_m < end_kp_m - 1e-3:
            features_inside.append(f"{feat.name} ({format_kp(feat.kp_start_m)})")
            if (
                (policy.isolate_crossings_as_pretest or feat.isolate_pretest)
                and feat.feature_type not in {"pig_station", "valve_station"}
            ):
                pretest_spans.append((feat.kp_start_m - feat_tol, feat.kp_end_m + feat_tol))
    if pretest_spans:
        pretest_spans.sort()
        merged_pretest: list[tuple[float, float]] = [pretest_spans[0]]
        for p_lo, p_hi in pretest_spans[1:]:
            prev_lo, prev_hi = merged_pretest[-1]
            if p_lo <= prev_hi + 1e-3:
                merged_pretest[-1] = (prev_lo, max(prev_hi, p_hi))
            else:
                merged_pretest.append((p_lo, p_hi))
        is_pretest = any(
            lo <= start_kp_m + 1e-3 and end_kp_m <= hi + 1e-3 for lo, hi in merged_pretest
        )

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
        header_rating_bar=header_rating_bar,
        vp_m3_per_bar=round(total_vp, 4),
        dp_dt_bar_per_c=round(dp_dt_bar_per_c, 3),
        yield_volume_02pct_m3=yield_vol_02,
        fill_direction=fill_direction,
        air_vent_kps=air_vents,
        drain_kps=drains,
        infeasibility_causes=causes,
    )
