from __future__ import annotations

from bisect import bisect_left, bisect_right
import math
from typing import Iterable

from .models import (
    PipelineProfile,
    SectioningPlanResult,
    SectioningPolicy,
    TestSectionResult,
    format_kp,
)
from .physics import (
    CLASS_1_2_MIN_FACTOR,
    CLASS_3_4_MIN_FACTOR,
    GRAVITY_M_PER_S2,
    PRESSURE_CONVERSION_PASCAL_TO_BAR,
    evaluate_section,
    pipe_internal_volume_m3,
    smys_pressure_bar,
    water_density_kg_per_m3,
)

STATION_TYPES = {"pig_station", "valve_station"}
CROSSING_TYPES = {"wet_stream", "dry_stream", "highway", "road", "railway", "hdd", "special_crossing"}


def _dedupe_sorted(values: Iterable[float], tol_m: float = 1.0) -> list[float]:
    sorted_vals = sorted(float(v) for v in values)
    result: list[float] = []
    for v in sorted_vals:
        if not result or abs(v - result[-1]) > tol_m:
            result.append(round(v, 3))
    return result


def _collect_forbidden_intervals(
    profile: PipelineProfile, policy: SectioningPolicy
) -> list[tuple[float, float]]:
    if not policy.forbid_header_in_crossings:
        return []
    intervals: list[tuple[float, float]] = []
    buf = policy.crossing_buffer_m
    for feat in profile.features:
        if feat.forbid_header and feat.feature_type in CROSSING_TYPES:
            intervals.append((feat.kp_start_m - buf, feat.kp_end_m + buf))
    if not intervals:
        return []
    intervals.sort()
    merged: list[tuple[float, float]] = [intervals[0]]
    for lo, hi in intervals[1:]:
        prev_lo, prev_hi = merged[-1]
        if lo <= prev_hi:
            merged[-1] = (prev_lo, max(prev_hi, hi))
        else:
            merged.append((lo, hi))
    return merged


def _is_forbidden(kp_m: float, forbidden: list[tuple[float, float]]) -> bool:
    return any(lo + 1e-6 < kp_m < hi - 1e-6 for lo, hi in forbidden)


def _collect_mandatory_splits(
    profile: PipelineProfile, policy: SectioningPolicy
) -> tuple[list[float], list[float]]:
    start_kp = profile.min_kp_m
    end_kp = profile.max_kp_m
    mandatory: list[float] = [start_kp, end_kp]

    locked: list[float] = []
    for kp in policy.locked_split_kps:
        if start_kp + 1.0 < kp < end_kp - 1.0:
            mandatory.append(kp)
            locked.append(kp)

    for feat in profile.features:
        if feat.feature_type in STATION_TYPES and (policy.split_at_stations or feat.force_split):
            mid = 0.5 * (feat.kp_start_m + feat.kp_end_m)
            if start_kp + 1.0 < mid < end_kp - 1.0:
                mandatory.append(mid)
        elif feat.force_split and feat.feature_type not in CROSSING_TYPES:
            mid = 0.5 * (feat.kp_start_m + feat.kp_end_m)
            if start_kp + 1.0 < mid < end_kp - 1.0:
                mandatory.append(mid)
        elif (policy.isolate_crossings_as_pretest or feat.isolate_pretest) and feat.feature_type in CROSSING_TYPES:
            if start_kp + 1.0 < feat.kp_start_m < end_kp - 1.0:
                mandatory.append(feat.kp_start_m)
            if start_kp + 1.0 < feat.kp_end_m < end_kp - 1.0:
                mandatory.append(feat.kp_end_m)

    if policy.split_on_wt_change and len(profile.wt_segments) > 1:
        for seg in profile.wt_segments:
            if start_kp + 1.0 < seg.start_kp_m < end_kp - 1.0:
                mandatory.append(seg.start_kp_m)
            if start_kp + 1.0 < seg.end_kp_m < end_kp - 1.0:
                mandatory.append(seg.end_kp_m)

    if policy.split_on_class_change and len(profile.class_zones) > 1:
        for zone in profile.class_zones:
            if start_kp + 1.0 < zone.start_kp_m < end_kp - 1.0:
                mandatory.append(zone.start_kp_m)
            if start_kp + 1.0 < zone.end_kp_m < end_kp - 1.0:
                mandatory.append(zone.end_kp_m)

    return _dedupe_sorted(mandatory), _dedupe_sorted(locked)


def _generate_candidates_for_span(
    profile: PipelineProfile,
    span_start: float,
    span_end: float,
    forbidden: list[tuple[float, float]],
    max_candidates: int = 160,
) -> list[float]:
    raw: list[float] = [span_start, span_end]

    for ws in profile.water_sources:
        if span_start + 5.0 < ws.kp_m < span_end - 5.0 and not _is_forbidden(ws.kp_m, forbidden):
            raw.append(ws.kp_m)

    # Pick key profile vertices (extrema and sampled points)
    inside_pts = [p for p in profile.points if span_start + 5.0 < p.kp_m < span_end - 5.0]
    if len(inside_pts) <= max_candidates - 20:
        for pt in inside_pts:
            if not _is_forbidden(pt.kp_m, forbidden):
                raw.append(pt.kp_m)
    else:
        step = max(1, len(inside_pts) // (max_candidates - 30))
        for idx, pt in enumerate(inside_pts):
            is_extrema = (
                0 < idx < len(inside_pts) - 1
                and (
                    (pt.effective_elevation_m() >= inside_pts[idx - 1].effective_elevation_m()
                     and pt.effective_elevation_m() >= inside_pts[idx + 1].effective_elevation_m())
                    or (pt.effective_elevation_m() <= inside_pts[idx - 1].effective_elevation_m()
                        and pt.effective_elevation_m() <= inside_pts[idx + 1].effective_elevation_m())
                )
            )
            if (idx % step == 0 or is_extrema) and not _is_forbidden(pt.kp_m, forbidden):
                raw.append(pt.kp_m)

    # Add uniform grid points if profile is sparse so long flat spans can split near max_length_m
    span_len = span_end - span_start
    if span_len > 500.0:
        n_grid = min(60, max(10, int(span_len // 500.0)))
        for k in range(1, n_grid):
            kp = span_start + (span_len * k) / n_grid
            if not _is_forbidden(kp, forbidden):
                raw.append(kp)

    return _dedupe_sorted(raw, tol_m=5.0)


def _header_penalty(kp_m: float, profile: PipelineProfile, policy: SectioningPolicy) -> float:
    """Lower penalty means closer to a preferred water source / road access point."""
    if not profile.water_sources or policy.water_source_preference_weight <= 0:
        return 0.0
    best_score = float("inf")
    for ws in profile.water_sources:
        dist_km = abs(ws.kp_m - kp_m) / 1000.0
        access_bonus = 0.0 if ws.has_road_access else 0.5
        best_score = min(best_score, dist_km + access_bonus)
    return best_score * policy.water_source_preference_weight


def _interp_elev_fast(kps: list[float], elevs: list[float], kp_m: float) -> float:
    if kp_m <= kps[0]:
        return elevs[0]
    if kp_m >= kps[-1]:
        return elevs[-1]
    idx = bisect_right(kps, kp_m) - 1
    if idx >= len(kps) - 1:
        return elevs[-1]
    k0, k1 = kps[idx], kps[idx + 1]
    span = k1 - k0
    if span <= 1e-9:
        return elevs[idx]
    return elevs[idx] + ((kp_m - k0) / span) * (elevs[idx + 1] - elevs[idx])


def _prepare_fast_context(profile: PipelineProfile, policy: SectioningPolicy):
    sorted_pts = sorted(profile.points, key=lambda p: p.kp_m)
    kps = [p.kp_m for p in sorted_pts]
    elevs = [p.effective_elevation_m() for p in sorted_pts]
    head_factor = (
        water_density_kg_per_m3(policy.water_temp_c)
        * GRAVITY_M_PER_S2
        / PRESSURE_CONVERSION_PASCAL_TO_BAR
    )

    wt_segs = sorted(profile.wt_segments, key=lambda s: (s.start_kp_m, s.end_kp_m))
    wt_tuples = [
        (
            s.start_kp_m,
            s.end_kp_m,
            s.wall_thickness_mm,
            s.od_mm or profile.od_mm,
            s.smys_mpa or profile.smys_mpa,
            pipe_internal_volume_m3(s.od_mm or profile.od_mm, s.wall_thickness_mm, 1.0),
            smys_pressure_bar(s.od_mm or profile.od_mm, s.wall_thickness_mm, s.smys_mpa or profile.smys_mpa),
        )
        for s in wt_segs
    ]
    def_vol_per_m = pipe_internal_volume_m3(profile.od_mm, profile.default_wall_thickness_mm, 1.0)
    def_p100 = smys_pressure_bar(profile.od_mm, profile.default_wall_thickness_mm, profile.smys_mpa)
    cls_tuples = [(z.start_kp_m, z.end_kp_m, z.location_class) for z in profile.class_zones]
    return {
        "kps": kps,
        "elevs": elevs,
        "head_factor": head_factor,
        "wt_tuples": wt_tuples,
        "def_vol_per_m": def_vol_per_m,
        "def_p100": def_p100,
        "cls_tuples": cls_tuples,
        "design_p": profile.design_pressure_bar,
        "default_cls": profile.default_location_class,
        "max_len": policy.max_length_m,
        "max_vol": policy.max_volume_m3,
        "smys_pct": policy.smys_limit_pct / 100.0,
        "margin_bar": policy.pressure_margin_bar,
    }


def _fast_eval_pair(ctx: dict, start_kp: float, end_kp: float) -> tuple[bool, bool, bool, float, float, float, float]:
    """Fast scalar evaluation matching evaluate_section physics for DP inner loop."""
    kps = ctx["kps"]
    elevs = ctx["elevs"]
    e_start = _interp_elev_fast(kps, elevs, start_kp)
    e_end = _interp_elev_fast(kps, elevs, end_kp)
    min_el = min(e_start, e_end)
    max_el = max(e_start, e_end)

    lo_idx = bisect_right(kps, start_kp + 1e-6)
    hi_idx = bisect_left(kps, end_kp - 1e-6)
    if hi_idx > lo_idx:
        slice_e = elevs[lo_idx:hi_idx]
        s_min = min(slice_e)
        s_max = max(slice_e)
        if s_min < min_el:
            min_el = s_min
        if s_max > max_el:
            max_el = s_max

    length_m = max(end_kp - start_kp, 0.0)

    # Volume & limiting 100% SMYS pressure across WT segments
    wt_tuples = ctx["wt_tuples"]
    if not wt_tuples:
        vol_m3 = ctx["def_vol_per_m"] * length_m
        limiting_p100 = ctx["def_p100"]
    else:
        vol_m3 = 0.0
        limiting_p100 = float("inf")
        cursor = start_kp
        for s_k, e_k, _, _, _, v_per_m, p100 in wt_tuples:
            if e_k <= start_kp + 1e-6 or s_k >= end_kp - 1e-6:
                continue
            ov_start = start_kp if s_k < start_kp else s_k
            ov_end = end_kp if e_k > end_kp else e_k
            if ov_start > cursor + 1e-3:
                vol_m3 += ctx["def_vol_per_m"] * (ov_start - cursor)
                if ctx["def_p100"] < limiting_p100:
                    limiting_p100 = ctx["def_p100"]
            s_cur = cursor if cursor > ov_start else ov_start
            seg_len = ov_end - s_cur
            if seg_len > 1e-3:
                vol_m3 += v_per_m * seg_len
                if p100 < limiting_p100:
                    limiting_p100 = p100
                cursor = ov_end
        if cursor < end_kp - 1e-3:
            vol_m3 += ctx["def_vol_per_m"] * (end_kp - cursor)
            if ctx["def_p100"] < limiting_p100:
                limiting_p100 = ctx["def_p100"]
        if limiting_p100 == float("inf"):
            limiting_p100 = ctx["def_p100"]
            vol_m3 = ctx["def_vol_per_m"] * length_m

    gov_cls = ctx["default_cls"]
    for z_s, z_e, z_cls in ctx["cls_tuples"]:
        if z_e > start_kp + 1e-6 and z_s < end_kp - 1e-6 and z_cls > gov_cls:
            gov_cls = z_cls

    min_factor = CLASS_3_4_MIN_FACTOR if gov_cls >= 3 else CLASS_1_2_MIN_FACTOR
    p_min = ctx["design_p"] * min_factor
    p_max = p_min + (max_el - min_el) * ctx["head_factor"]
    allowable_p_max = max(limiting_p100 * ctx["smys_pct"] - ctx["margin_bar"], 0.0)
    smys_util = (p_max / limiting_p100 * 100.0) if limiting_p100 > 0 else 999.0

    within_len = length_m <= ctx["max_len"] + 1e-6
    within_vol = vol_m3 <= ctx["max_vol"] + 1e-6
    within_p = p_max <= allowable_p_max + 1e-6
    feasible = within_len and within_vol and within_p
    return feasible, within_p, within_vol, p_max, allowable_p_max, vol_m3, smys_util


def _solve_span_dp(
    profile: PipelineProfile,
    span_start: float,
    span_end: float,
    policy: SectioningPolicy,
    forbidden: list[tuple[float, float]],
    fast_ctx: dict | None = None,
) -> list[float]:
    """Return optimal split KPs inside [span_start, span_end] (excluding endpoints)."""
    ctx = fast_ctx or _prepare_fast_context(profile, policy)
    quick_ok, *_ = _fast_eval_pair(ctx, span_start, span_end)
    if quick_ok:
        return []

    candidates = _generate_candidates_for_span(profile, span_start, span_end, forbidden)
    n = len(candidates)
    if n <= 2:
        return []

    header_pens = [_header_penalty(kp, profile, policy) for kp in candidates]

    inf = (10**9, float("inf"))
    dp: list[tuple[int, float]] = [inf] * n
    parent: list[int] = [-1] * n
    dp[0] = (0, 0.0)

    # Also track minimum-violation fallback if strict feasibility cannot bridge a steep cliff
    fb_dp: list[tuple[int, int, float]] = [(10**9, 10**9, float("inf"))] * n
    fb_parent: list[int] = [-1] * n
    fb_dp[0] = (0, 0, 0.0)

    for i in range(n - 1):
        if dp[i][0] >= 10**9 and fb_dp[i][0] >= 10**9:
            continue
        c_i = candidates[i]
        h_i = header_pens[i]
        for j in range(i + 1, n):
            seg_len = candidates[j] - c_i
            if seg_len > policy.max_length_m + 1e-6:
                break  # candidates are sorted ascending; further j will also exceed max_length_m

            feasible, within_p, within_vol, p_max, allow_p, vol_m3, smys_util = _fast_eval_pair(
                ctx, c_i, candidates[j]
            )
            sliver_penalty = 2.0 if seg_len < 200.0 and n > 2 else 0.0
            boundary_pen = h_i + header_pens[j] + sliver_penalty + (smys_util / 1000.0)

            if feasible and dp[i][0] < 10**9:
                cand_cost = (dp[i][0] + 1, dp[i][1] + boundary_pen)
                if cand_cost < dp[j]:
                    dp[j] = cand_cost
                    parent[j] = i

            infeasible_count = 0 if feasible else 1
            excess = 0.0
            if not within_p:
                excess += max(p_max - allow_p, 0.0) * 10.0
            if not within_vol:
                excess += max(vol_m3 - policy.max_volume_m3, 0.0) / 100.0
            fb_cand = (
                fb_dp[i][0] + infeasible_count,
                fb_dp[i][1] + 1,
                fb_dp[i][2] + excess + boundary_pen,
            )
            if fb_cand < fb_dp[j]:
                fb_dp[j] = fb_cand
                fb_parent[j] = i

    chosen_parent = parent if dp[-1][0] < 10**9 else fb_parent
    splits: list[float] = []
    cur = n - 1
    while cur > 0:
        prev = chosen_parent[cur]
        if prev < 0:
            break
        if prev > 0:
            splits.append(candidates[prev])
        cur = prev
    splits.reverse()
    return splits


def optimize_sections(
    profile: PipelineProfile, policy: SectioningPolicy | None = None
) -> SectioningPlanResult:
    """Compute optimal NGTL 5007 hydrostatic test sections across the merged profile."""
    if policy is None:
        policy = SectioningPolicy()

    if len(profile.points) < 2:
        return SectioningPlanResult(
            project_name=profile.project_name,
            total_length_m=0.0,
            total_volume_m3=0.0,
            section_count=0,
            feasible_all=False,
            split_kps=[],
            locked_split_kps=[],
            sections=[],
            warnings=["Optimizasyon için en az 2 KP-kot noktası gereklidir."],
            policy=policy,
        )

    sorted_profile = profile.model_copy(
        update={"points": sorted(profile.points, key=lambda p: p.kp_m)}
    )
    forbidden = _collect_forbidden_intervals(sorted_profile, policy)
    mandatory_kps, locked_kps = _collect_mandatory_splits(sorted_profile, policy)
    fast_ctx = _prepare_fast_context(sorted_profile, policy)

    all_splits: list[float] = list(mandatory_kps)
    for idx in range(len(mandatory_kps) - 1):
        span_start = mandatory_kps[idx]
        span_end = mandatory_kps[idx + 1]
        if span_end - span_start <= 1.0:
            continue
        inner_splits = _solve_span_dp(
            sorted_profile, span_start, span_end, policy, forbidden, fast_ctx=fast_ctx
        )
        all_splits.extend(inner_splits)

    final_splits = _dedupe_sorted(all_splits, tol_m=1.0)
    return evaluate_custom_splits(
        sorted_profile,
        final_splits,
        policy,
        locked_kps=locked_kps,
        forbidden=forbidden,
    )


def evaluate_custom_splits(
    profile: PipelineProfile,
    split_kps: list[float],
    policy: SectioningPolicy | None = None,
    *,
    locked_kps: list[float] | None = None,
    forbidden: list[tuple[float, float]] | None = None,
) -> SectioningPlanResult:
    """Evaluate a user-provided list of section boundary KPs."""
    if policy is None:
        policy = SectioningPolicy()

    sorted_profile = profile.model_copy(
        update={"points": sorted(profile.points, key=lambda p: p.kp_m)}
    )
    start_kp = sorted_profile.min_kp_m
    end_kp = sorted_profile.max_kp_m
    interior_splits = _dedupe_sorted(
        [kp for kp in split_kps if start_kp + 1.0 < kp < end_kp - 1.0],
        tol_m=1.0,
    )
    clean_splits = [round(start_kp, 3), *interior_splits, round(end_kp, 3)]
    if len(clean_splits) < 2 or end_kp - start_kp <= 1e-3:
        clean_splits = [round(start_kp, 3), round(end_kp, 3)]

    if forbidden is None:
        forbidden = _collect_forbidden_intervals(sorted_profile, policy)
    if locked_kps is None:
        locked_kps = _dedupe_sorted(
            [kp for kp in policy.locked_split_kps if start_kp + 1.0 < kp < end_kp - 1.0]
        )

    sections: list[TestSectionResult] = []
    warnings: list[str] = list(sorted_profile.warnings)

    for idx in range(len(clean_splits) - 1):
        s_kp = clean_splits[idx]
        e_kp = clean_splits[idx + 1]
        if e_kp - s_kp <= 1e-3:
            continue
        sec = evaluate_section(sorted_profile, s_kp, e_kp, policy, section_no=len(sections) + 1)
        sections.append(sec)

        if idx > 0 and _is_forbidden(s_kp, forbidden):
            warnings.append(
                f"Bölüm {sec.section_no} başlangıç başlığı ({format_kp(s_kp)}) yasak geçiş bölgesi içinde."
            )

    total_len = sum(s.length_m for s in sections)
    total_vol = sum(s.volume_m3 for s in sections)
    feasible_all = all(s.feasible for s in sections) and len(sections) > 0

    return SectioningPlanResult(
        project_name=sorted_profile.project_name,
        total_length_m=round(total_len, 2),
        total_volume_m3=round(total_vol, 3),
        section_count=len(sections),
        feasible_all=feasible_all,
        split_kps=clean_splits,
        locked_split_kps=locked_kps,
        forbidden_intervals=forbidden,
        sections=sections,
        warnings=warnings,
        policy=policy,
    )
