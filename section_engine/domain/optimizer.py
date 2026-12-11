from __future__ import annotations

from bisect import bisect_left, bisect_right
import math
from typing import Iterable

from .models import (
    ElevationPoint,
    ExistingSectionInput,
    LocationClassZone,
    PipelineProfile,
    SectioningPlanResult,
    SectioningPolicy,
    TestSectionResult,
    WallThicknessSegment,
    format_kp,
)
from .physics import (
    CLASS_1_2_MIN_FACTOR,
    CLASS_3_4_MIN_FACTOR,
    GRAVITY_M_PER_S2,
    PRESSURE_CONVERSION_PASCAL_TO_BAR,
    evaluate_section,
    pipe_internal_volume_m3,
    slice_elevation_points,
    smys_pressure_bar,
    water_density_kg_per_m3,
)

STATION_TYPES = {"pig_station", "valve_station"}
CROSSING_TYPES = {
    "wet_stream",
    "dry_stream",
    "highway",
    "road",
    "railway",
    "hdd",
    "power_line",
    "telecom",
    "foreign_pipe",
    "special_crossing",
}


def _dedupe_sorted(
    values: Iterable[float],
    tol_m: float = 1.0,
    priority_values: Iterable[float] = (),
) -> list[float]:
    kept: list[float] = []
    for raw_p in sorted(float(v) for v in priority_values):
        val = round(raw_p, 3)
        if not kept or abs(val - kept[-1]) > tol_m:
            kept.append(val)

    for raw_v in sorted(float(v) for v in values):
        val = round(raw_v, 3)
        if all(abs(val - existing) > tol_m for existing in kept):
            kept.append(val)

    kept.sort()
    return kept


def _snap_outside_forbidden(
    kp_m: float,
    forbidden: list[tuple[float, float]],
    lo_limit: float,
    hi_limit: float,
) -> float | None:
    for f_lo, f_hi in forbidden:
        if f_lo + 1e-6 < kp_m < f_hi - 1e-6:
            choices = [
                cand
                for cand in (f_lo, f_hi)
                if lo_limit < cand < hi_limit and not _is_forbidden(cand, forbidden)
            ]
            if not choices:
                return None
            return min(choices, key=lambda c: abs(c - kp_m))
    return kp_m if lo_limit < kp_m < hi_limit else None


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
    profile: PipelineProfile,
    policy: SectioningPolicy,
    forbidden: list[tuple[float, float]] | None = None,
) -> tuple[list[float], list[float]]:
    start_kp = profile.min_kp_m
    end_kp = profile.max_kp_m
    lo_limit = start_kp + 1.0
    hi_limit = end_kp - 1.0
    mandatory: list[float] = [start_kp, end_kp]
    active_forbidden = forbidden if forbidden is not None else _collect_forbidden_intervals(profile, policy)

    locked: list[float] = []
    for kp in policy.locked_split_kps:
        if lo_limit < kp < hi_limit:
            locked.append(kp)

    pretest_intervals: list[tuple[float, float]] = []
    for feat in profile.features:
        if feat.feature_type in STATION_TYPES and (policy.split_at_stations or feat.force_split):
            mid = 0.5 * (feat.kp_start_m + feat.kp_end_m)
            if lo_limit < mid < hi_limit:
                mandatory.append(mid)
        elif (policy.isolate_crossings_as_pretest or feat.isolate_pretest) and feat.feature_type in CROSSING_TYPES:
            pad = policy.crossing_buffer_m if (policy.forbid_header_in_crossings and feat.forbid_header) else 0.0
            pretest_intervals.append((feat.kp_start_m - pad, feat.kp_end_m + pad))

    if pretest_intervals:
        pretest_intervals.sort()
        merged_pretest: list[tuple[float, float]] = [pretest_intervals[0]]
        for p_lo, p_hi in pretest_intervals[1:]:
            prev_lo, prev_hi = merged_pretest[-1]
            if p_lo <= prev_hi + 1.0:
                merged_pretest[-1] = (prev_lo, max(prev_hi, p_hi))
            else:
                merged_pretest.append((p_lo, p_hi))
        for left_kp, right_kp in merged_pretest:
            if lo_limit < left_kp < hi_limit:
                mandatory.append(left_kp)
            if lo_limit < right_kp < hi_limit:
                mandatory.append(right_kp)

    if policy.split_on_wt_change and profile.wt_segments:
        for seg in profile.wt_segments:
            for boundary in (seg.start_kp_m, seg.end_kp_m):
                snapped = _snap_outside_forbidden(boundary, active_forbidden, lo_limit, hi_limit)
                if snapped is not None:
                    mandatory.append(snapped)

    if policy.split_on_class_change and profile.class_zones:
        for zone in profile.class_zones:
            for boundary in (zone.start_kp_m, zone.end_kp_m):
                snapped = _snap_outside_forbidden(boundary, active_forbidden, lo_limit, hi_limit)
                if snapped is not None:
                    mandatory.append(snapped)

    locked_clean = _dedupe_sorted(locked)
    mandatory_clean = _dedupe_sorted(mandatory, priority_values=[start_kp, end_kp, *locked_clean])
    return mandatory_clean, locked_clean


def _uniform_sample(items: list[float], count: int) -> list[float]:
    if count <= 0 or not items:
        return []
    if len(items) <= count:
        return list(items)
    if count == 1:
        return [items[len(items) // 2]]
    n_items = len(items)
    indices = [int(round(i * (n_items - 1) / (count - 1))) for i in range(count)]
    return [items[idx] for idx in indices]


def _generate_candidates_for_span(
    profile: PipelineProfile,
    span_start: float,
    span_end: float,
    forbidden: list[tuple[float, float]],
    max_candidates: int = 180,
    elev_step_m: float = 15.0,
) -> list[float]:
    raw: list[float] = [span_start, span_end]
    water_kps: list[float] = []

    for ws in profile.water_sources:
        if span_start + 5.0 < ws.kp_m < span_end - 5.0 and not _is_forbidden(ws.kp_m, forbidden):
            raw.append(ws.kp_m)
            water_kps.append(round(ws.kp_m, 3))

    # Pick key profile vertices: strict prominence-filtered extrema + elevation-contour steps + subsampling
    inside_pts = [p for p in profile.points if span_start + 5.0 < p.kp_m < span_end - 5.0]
    if len(inside_pts) <= max_candidates - 30:
        for pt in inside_pts:
            if not _is_forbidden(pt.kp_m, forbidden):
                raw.append(pt.kp_m)
    else:
        step = max(1, len(inside_pts) // (max_candidates // 2))
        extrema_kps: list[float] = []
        contour_kps: list[float] = []
        contour_step = max(2.0, elev_step_m)
        last_contour_el = inside_pts[0].effective_elevation_m()
        for idx, pt in enumerate(inside_pts):
            el = pt.effective_elevation_m()
            if abs(el - last_contour_el) >= contour_step and not _is_forbidden(pt.kp_m, forbidden):
                contour_kps.append(pt.kp_m)
                last_contour_el = el

            if 0 < idx < len(inside_pts) - 1:
                prev_el = inside_pts[idx - 1].effective_elevation_m()
                next_el = inside_pts[idx + 1].effective_elevation_m()
                # Strict inequality avoids flagging every point on flat terrain
                is_strict_peak = el > prev_el and el > next_el
                is_strict_valley = el < prev_el and el < next_el
                if (is_strict_peak or is_strict_valley) and not _is_forbidden(pt.kp_m, forbidden):
                    win_lo = max(0, idx - 4)
                    win_hi = min(len(inside_pts), idx + 5)
                    if is_strict_peak:
                        prom = el - max(min(p.effective_elevation_m() for p in inside_pts[win_lo:idx]), min(p.effective_elevation_m() for p in inside_pts[idx + 1 : win_hi]))
                    else:
                        prom = min(max(p.effective_elevation_m() for p in inside_pts[win_lo:idx]), max(p.effective_elevation_m() for p in inside_pts[idx + 1 : win_hi])) - el
                    if prom >= 1.0:
                        extrema_kps.append(pt.kp_m)

            if idx % step == 0 and not _is_forbidden(pt.kp_m, forbidden):
                raw.append(pt.kp_m)

        # Cap extrema & contour candidates proportionally to max_candidates
        extrema_cap = max(50, max_candidates // 3)
        contour_cap = max(40, max_candidates // 2)
        if len(extrema_kps) > extrema_cap:
            ex_step = max(1, len(extrema_kps) // extrema_cap)
            extrema_kps = extrema_kps[::ex_step]
        if len(contour_kps) > contour_cap:
            c_step = max(1, len(contour_kps) // contour_cap)
            contour_kps = contour_kps[::c_step]
        raw.extend(extrema_kps)
        raw.extend(contour_kps)

    # Add uniform grid points so long flat spans can split cleanly near max_length_m
    span_len = span_end - span_start
    if span_len > 500.0:
        n_grid = min(60, max(10, int(span_len // 500.0)))
        for k in range(1, n_grid):
            kp = span_start + (span_len * k) / n_grid
            if not _is_forbidden(kp, forbidden):
                raw.append(kp)

    deduped = _dedupe_sorted(raw, tol_m=5.0, priority_values=[span_start, span_end, *water_kps])
    if len(deduped) > max_candidates:
        cap = max(2, max_candidates - 2)
        interior = deduped[1:-1]
        water_set = {round(w, 3) for w in water_kps}
        kept_water = _uniform_sample([kp for kp in interior if kp in water_set], max(1, cap // 3))
        kept_water_set = set(kept_water)
        other_interior = [kp for kp in interior if kp not in kept_water_set]
        rem_cap = max(0, cap - len(kept_water))
        kept_other = _uniform_sample(other_interior, rem_cap)
        deduped = sorted([deduped[0], *kept_water, *kept_other, deduped[-1]])
    return deduped


def _local_slope_ratio(kps: list[float], elevs: list[float], kp_m: float) -> float:
    if len(kps) < 2:
        return 0.0
    idx = max(0, min(len(kps) - 2, bisect_right(kps, kp_m) - 1))
    dk = kps[idx + 1] - kps[idx]
    if dk <= 1e-6:
        return 0.0
    return abs(elevs[idx + 1] - elevs[idx]) / dk


def _inside_horizontal_curve(kp_m: float, profile: PipelineProfile) -> bool:
    for c in profile.horizontal_curves:
        if c.to_kp_m is not None and c.tf_kp_m is not None and c.tf_kp_m > c.to_kp_m:
            if c.to_kp_m + 1.0 < kp_m < c.tf_kp_m - 1.0:
                return True
    return False


def _header_penalty(
    kp_m: float,
    profile: PipelineProfile,
    policy: SectioningPolicy,
    kps: list[float] | None = None,
    elevs: list[float] | None = None,
) -> float:
    """Lower penalty means closer to a preferred water source, gentle slope, and tangent alignment."""
    pen = 0.0
    if profile.water_sources and policy.water_source_preference_weight > 0:
        best_score = float("inf")
        for ws in profile.water_sources:
            dist_km = abs(ws.kp_m - kp_m) / 1000.0
            access_bonus = 0.0 if ws.has_road_access else 0.5
            best_score = min(best_score, dist_km + access_bonus)
        pen += best_score * policy.water_source_preference_weight

    if policy.penalize_steep_headers:
        if kps and elevs:
            slope = _local_slope_ratio(kps, elevs, kp_m)
            if slope > 0.12:
                pen += min((slope - 0.12) * 10.0, 2.5)
        if _inside_horizontal_curve(kp_m, profile):
            pen += 0.35
    return pen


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
    # Partition overlapping WT segments cleanly so weakest SMYS wins on overlaps
    resolved_wt: list[tuple[float, float, float, float]] = []
    if wt_segs:
        breaks = sorted(
            {profile.min_kp_m, profile.max_kp_m, *(s.start_kp_m for s in wt_segs), *(s.end_kp_m for s in wt_segs)}
        )
        for a, b in zip(breaks, breaks[1:]):
            if b - a <= 1e-6:
                continue
            mid = 0.5 * (a + b)
            cov = [s for s in wt_segs if s.start_kp_m <= mid <= s.end_kp_m]
            if cov:
                ch = min(
                    cov,
                    key=lambda s: smys_pressure_bar(s.od_mm or profile.od_mm, s.wall_thickness_mm, s.smys_mpa or profile.smys_mpa),
                )
                od_c = ch.od_mm or profile.od_mm
                smys_c = ch.smys_mpa or profile.smys_mpa
                vpm = pipe_internal_volume_m3(od_c, ch.wall_thickness_mm, 1.0)
                p100 = round(smys_pressure_bar(od_c, ch.wall_thickness_mm, smys_c), 3)
            else:
                vpm = pipe_internal_volume_m3(profile.od_mm, profile.default_wall_thickness_mm, 1.0)
                p100 = round(smys_pressure_bar(profile.od_mm, profile.default_wall_thickness_mm, profile.smys_mpa), 3)
            resolved_wt.append((a, b, vpm, p100))

    def_vol_per_m = pipe_internal_volume_m3(profile.od_mm, profile.default_wall_thickness_mm, 1.0)
    def_p100 = round(smys_pressure_bar(profile.od_mm, profile.default_wall_thickness_mm, profile.smys_mpa), 3)
    cls_tuples = [(z.start_kp_m, z.end_kp_m, z.location_class) for z in profile.class_zones]
    return {
        "kps": kps,
        "elevs": elevs,
        "head_factor": head_factor,
        "wt_tuples": resolved_wt,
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


def _min_elev_on_interval(
    kps: list[float], elevs: list[float], a_kp: float, b_kp: float
) -> float:
    min_el = min(_interp_elev_fast(kps, elevs, a_kp), _interp_elev_fast(kps, elevs, b_kp))
    lo_idx = bisect_right(kps, a_kp + 1e-6)
    hi_idx = bisect_left(kps, b_kp - 1e-6)
    if hi_idx > lo_idx:
        s_min = min(elevs[lo_idx:hi_idx])
        if s_min < min_el:
            min_el = s_min
    return min_el


def _fast_eval_pair(
    ctx: dict,
    start_kp: float,
    end_kp: float,
    pre_min_el: float | None = None,
    pre_max_el: float | None = None,
    local_smys: bool = False,
) -> tuple[bool, bool, bool, float, float, float, float]:
    """Fast scalar evaluation matching evaluate_section physics for DP inner loop."""
    kps = ctx["kps"]
    elevs = ctx["elevs"]
    if pre_min_el is not None and pre_max_el is not None:
        min_el = pre_min_el
        max_el = pre_max_el
    else:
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

    # Volume & limiting 100% SMYS pressure across non-overlapping WT intervals
    wt_tuples = ctx["wt_tuples"]
    covered_spans: list[tuple[float, float, float]] = []
    if not wt_tuples:
        vol_m3 = ctx["def_vol_per_m"] * length_m
        limiting_p100 = ctx["def_p100"]
        covered_spans.append((start_kp, end_kp, ctx["def_p100"]))
    else:
        vol_m3 = 0.0
        limiting_p100 = float("inf")
        cursor = start_kp
        for s_k, e_k, v_per_m, p100 in wt_tuples:
            if e_k <= start_kp + 1e-6 or s_k >= end_kp - 1e-6:
                continue
            ov_start = start_kp if s_k < start_kp else s_k
            ov_end = end_kp if e_k > end_kp else e_k
            if ov_start > cursor + 1e-3:
                vol_m3 += ctx["def_vol_per_m"] * (ov_start - cursor)
                if ctx["def_p100"] < limiting_p100:
                    limiting_p100 = ctx["def_p100"]
                covered_spans.append((cursor, ov_start, ctx["def_p100"]))
            s_cur = cursor if cursor > ov_start else ov_start
            seg_len = ov_end - s_cur
            if seg_len > 1e-3:
                vol_m3 += v_per_m * seg_len
                if p100 < limiting_p100:
                    limiting_p100 = p100
                covered_spans.append((s_cur, ov_end, p100))
                cursor = ov_end
        if cursor < end_kp - 1e-3:
            vol_m3 += ctx["def_vol_per_m"] * (end_kp - cursor)
            if ctx["def_p100"] < limiting_p100:
                limiting_p100 = ctx["def_p100"]
            covered_spans.append((cursor, end_kp, ctx["def_p100"]))
        if limiting_p100 == float("inf"):
            limiting_p100 = ctx["def_p100"]
            vol_m3 = ctx["def_vol_per_m"] * length_m
            covered_spans = [(start_kp, end_kp, ctx["def_p100"])]

    vol_m3 = round(vol_m3, 3)

    # Explicit class zone coverage vs default fallback on uncovered gaps
    cls_hits = [
        (max(start_kp, z_s), min(end_kp, z_e), z_cls)
        for z_s, z_e, z_cls in ctx["cls_tuples"]
        if z_e > start_kp + 1e-6 and z_s < end_kp - 1e-6
    ]
    if not cls_hits:
        gov_cls = ctx["default_cls"]
    else:
        gov_cls = max(c[2] for c in cls_hits)
        intervals = sorted((a, b) for a, b, _ in cls_hits)
        cov_m = 0.0
        ca, cb = intervals[0]
        for a, b in intervals[1:]:
            if a <= cb + 1e-3:
                cb = max(cb, b)
            else:
                cov_m += cb - ca
                ca, cb = a, b
        cov_m += cb - ca
        if cov_m < length_m - 1e-2 and ctx["default_cls"] > gov_cls:
            gov_cls = ctx["default_cls"]

    min_factor = CLASS_3_4_MIN_FACTOR if gov_cls >= 3 else CLASS_1_2_MIN_FACTOR
    p_min = ctx["design_p"] * min_factor

    if local_smys and len(covered_spans) > 1:
        max_local_util = 0.0
        worst_p_loc = p_min
        worst_allow = max(limiting_p100 * ctx["smys_pct"] - ctx["margin_bar"], 0.0)
        local_exceeded = False
        for seg_a, seg_b, seg_p100 in covered_spans:
            seg_min_el = _min_elev_on_interval(kps, elevs, seg_a, seg_b)
            p_loc = p_min + (max_el - seg_min_el) * ctx["head_factor"]
            seg_allow = max(seg_p100 * ctx["smys_pct"] - ctx["margin_bar"], 0.0)
            util = (p_loc / seg_p100 * 100.0) if seg_p100 > 0 else 999.0
            if util > max_local_util:
                max_local_util = util
                worst_p_loc = p_loc
                worst_allow = seg_allow
            if p_loc > seg_allow + 1e-6:
                local_exceeded = True
        p_max = worst_p_loc
        allowable_p_max = worst_allow
        smys_util = max_local_util
        within_p = not local_exceeded
    else:
        p_max = p_min + (max_el - min_el) * ctx["head_factor"]
        allowable_p_max = max(limiting_p100 * ctx["smys_pct"] - ctx["margin_bar"], 0.0)
        smys_util = (p_max / limiting_p100 * 100.0) if limiting_p100 > 0 else 999.0
        within_p = p_max <= allowable_p_max + 1e-6

    within_len = length_m <= ctx["max_len"] + 1e-6
    within_vol = vol_m3 <= ctx["max_vol"] + 1e-6
    feasible = within_len and within_vol and within_p
    return feasible, within_p, within_vol, p_max, allowable_p_max, vol_m3, smys_util


def _run_span_dp_candidates(
    profile: PipelineProfile,
    candidates: list[float],
    policy: SectioningPolicy,
    ctx: dict,
) -> tuple[list[float], bool]:
    n = len(candidates)
    if n <= 2:
        return [], False

    kps = ctx["kps"]
    elevs = ctx["elevs"]
    header_pens = [_header_penalty(kp, profile, policy, kps, elevs) for kp in candidates]
    cand_elevs = [_interp_elev_fast(kps, elevs, kp) for kp in candidates]
    sliver_weight = max(4.0, 2.0 + 3.0 * policy.water_source_preference_weight)

    inf = (10**9, float("inf"))
    dp: list[tuple[int, float]] = [inf] * n
    parent: list[int] = [-1] * n
    dp[0] = (0, 0.0)

    # Also track minimum-violation fallback if strict feasibility cannot bridge a steep cliff / wide gap
    # Tuple order: (infeasible_count, excess_bucket, section_count, penalty_tiebreak)
    fb_dp: list[tuple[int, float, int, float]] = [(10**9, float("inf"), 10**9, float("inf"))] * n
    fb_parent: list[int] = [-1] * n
    fb_dp[0] = (0, 0.0, 0, 0.0)

    for i in range(n - 1):
        if dp[i][0] >= 10**9 and fb_dp[i][0] >= 10**9:
            continue
        c_i = candidates[i]
        e_i = cand_elevs[i]

        # O(1) amortized incremental elevation tracking across inner loop j
        inc_min = e_i
        inc_max = e_i
        pt_ptr = bisect_right(kps, c_i + 1e-6)
        kps_len = len(kps)

        bridged_over_max_len = False
        for j in range(i + 1, n):
            c_j = candidates[j]
            seg_len = c_j - c_i
            over_len = seg_len > policy.max_length_m + 1e-6
            if over_len and bridged_over_max_len:
                break

            while pt_ptr < kps_len and kps[pt_ptr] < c_j - 1e-6:
                v = elevs[pt_ptr]
                if v < inc_min:
                    inc_min = v
                if v > inc_max:
                    inc_max = v
                pt_ptr += 1

            sec_min_el = inc_min if inc_min < cand_elevs[j] else cand_elevs[j]
            sec_max_el = inc_max if inc_max > cand_elevs[j] else cand_elevs[j]

            feasible, within_p, within_vol, p_max, allow_p, vol_m3, smys_util = _fast_eval_pair(
                ctx,
                c_i,
                c_j,
                pre_min_el=sec_min_el,
                pre_max_el=sec_max_el,
                local_smys=policy.local_smys_check,
            )

            sliver_penalty = sliver_weight if seg_len < 200.0 and n > 2 else 0.0
            boundary_pen = (header_pens[j] if j < n - 1 else 0.0) + sliver_penalty + (smys_util / 1000.0)

            if feasible and not over_len and dp[i][0] < 10**9:
                cand_cost = (dp[i][0] + 1, dp[i][1] + boundary_pen)
                if cand_cost < dp[j]:
                    dp[j] = cand_cost
                    parent[j] = i

            infeasible_count = 0 if feasible else 1
            excess = 0.0
            if over_len:
                excess += max(seg_len - policy.max_length_m, 0.0) / 100.0
            if not within_p:
                excess += max(p_max - allow_p, 0.0) * 10.0
            if not within_vol:
                excess += max(vol_m3 - policy.max_volume_m3, 0.0) / 100.0
            fb_cand = (
                fb_dp[i][0] + infeasible_count,
                round(fb_dp[i][1] + excess, 1),
                fb_dp[i][2] + 1,
                fb_dp[i][3] + boundary_pen,
            )
            if fb_cand < fb_dp[j]:
                fb_dp[j] = fb_cand
                fb_parent[j] = i

            if over_len:
                bridged_over_max_len = True

    exact_feasible = dp[-1][0] < 10**9
    chosen_parent = parent if exact_feasible else fb_parent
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
    return splits, exact_feasible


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
    quick_ok, *_ = _fast_eval_pair(
        ctx, span_start, span_end, local_smys=policy.local_smys_check
    )
    if quick_ok and (span_end - span_start) <= ctx["max_len"] + 1e-6:
        return []

    min_wt = min(
        [profile.default_wall_thickness_mm, *[w.wall_thickness_mm for w in profile.wt_segments]],
        default=profile.default_wall_thickness_mm,
    )
    span_class = max(
        [
            profile.default_location_class,
            *[
                z.location_class
                for z in profile.class_zones
                if z.end_kp_m > span_start + 1e-6 and z.start_kp_m < span_end - 1e-6
            ],
        ]
    )
    min_factor = 1.50 if span_class >= 3 else 1.25
    p_min = min_factor * profile.design_pressure_bar
    p_lim = (2.0 * profile.smys_mpa * min_wt / profile.od_mm) * 10.0 * (
        policy.smys_limit_pct / 100.0
    ) - policy.pressure_margin_bar
    allowable_dz = max(5.0, (p_lim - p_min) / 0.0981)
    adaptive_elev_step = max(3.5, min(15.0, allowable_dz * 0.35))

    span_pts_count = sum(1 for pt in profile.points if span_start + 5.0 < pt.kp_m < span_end - 5.0)
    base_max_cands = 180 if allowable_dz >= 60.0 else min(max(180, span_pts_count + 2), 420)

    candidates = _generate_candidates_for_span(
        profile,
        span_start,
        span_end,
        forbidden,
        max_candidates=base_max_cands,
        elev_step_m=adaptive_elev_step,
    )
    splits, exact_ok = _run_span_dp_candidates(profile, candidates, policy, ctx)
    if exact_ok:
        return splits

    # High-resolution refinement pass on steep/tight pressure windows when coarse candidates cannot bridge a slope
    span_elev_lo = _interp_elev_fast(ctx["kps"], ctx["elevs"], span_start)
    span_elev_hi = _interp_elev_fast(ctx["kps"], ctx["elevs"], span_end)
    span_dz = abs(span_elev_hi - span_elev_lo)
    needed_grid = int(math.ceil(span_dz / max(allowable_dz * 0.5, 2.0))) + 4
    fine_max_cands = min(max(base_max_cands, span_pts_count + 2, needed_grid), 1500)
    fine_cands = _generate_candidates_for_span(
        profile,
        span_start,
        span_end,
        forbidden,
        max_candidates=fine_max_cands,
        elev_step_m=max(2.5, allowable_dz * 0.25),
    )
    if needed_grid > len(fine_cands) and span_end - span_start > 500.0:
        grid_n = min(max(needed_grid, 20), 250)
        extra = [
            span_start + (span_end - span_start) * (k / grid_n)
            for k in range(1, grid_n)
            if not _is_forbidden(span_start + (span_end - span_start) * (k / grid_n), forbidden)
        ]
        fine_cands = _dedupe_sorted([*fine_cands, *extra], tol_m=1.0, priority_values=[span_start, span_end])
    if len(fine_cands) > len(candidates):
        fine_splits, fine_ok = _run_span_dp_candidates(profile, fine_cands, policy, ctx)
        if fine_ok or len(fine_splits) > len(splits):
            return fine_splits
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
    mandatory_kps, locked_kps = _collect_mandatory_splits(sorted_profile, policy, forbidden=forbidden)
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

    final_splits = _dedupe_sorted(all_splits, tol_m=1.0, priority_values=mandatory_kps)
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
    cascade_reusable = (
        round(
            sum(min(sections[k].volume_m3, sections[k + 1].volume_m3) for k in range(len(sections) - 1)) * 0.8,
            2,
        )
        if len(sections) > 1
        else 0.0
    )
    peak_sec_vol = max((s.volume_m3 for s in sections), default=0.0)
    net_water_demand = round(max(total_vol - cascade_reusable, peak_sec_vol), 2)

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
        net_water_demand_m3=net_water_demand,
        cascade_reusable_m3=cascade_reusable,
    )


def _synthesize_existing_section_points(sec: ExistingSectionInput) -> list[ElevationPoint]:
    """Build authoritative profile points when manual entry or override is active or curve points are absent."""
    s_kp = float(sec.start_kp_m)
    e_kp = float(sec.end_kp_m)
    span = e_kp - s_kp

    if sec.points and len(sec.points) >= 2 and not sec.manual_override:
        sorted_pts = sorted(sec.points, key=lambda p: p.kp_m)
        if (
            sorted_pts[0].kp_m <= s_kp + 1.0
            and sorted_pts[-1].kp_m >= e_kp - 1.0
            and abs(sorted_pts[0].effective_elevation_m() - sec.hs_m) <= 0.15
            and abs(sorted_pts[-1].effective_elevation_m() - sec.he_m) <= 0.15
            and abs(max(p.effective_elevation_m() for p in sorted_pts) - sec.hmax_m) <= 0.15
            and abs(min(p.effective_elevation_m() for p in sorted_pts) - sec.hmin_m) <= 0.15
        ):
            return sorted_pts

    raw_pts: list[tuple[float, float]] = [(s_kp, float(sec.hs_m)), (e_kp, float(sec.he_m))]
    if sec.hmax_m > max(sec.hs_m, sec.he_m) + 0.01:
        cand_hmax_kp = sec.hmax_kp_m if sec.hmax_kp_m is not None else (s_kp + 0.35 * span)
        kp_max = min(e_kp - min(0.5, span * 0.1), max(s_kp + min(0.5, span * 0.1), float(cand_hmax_kp)))
        raw_pts.append((kp_max, float(sec.hmax_m)))
    if sec.hmin_m < min(sec.hs_m, sec.he_m) - 0.01:
        cand_hmin_kp = sec.hmin_kp_m if sec.hmin_kp_m is not None else (s_kp + 0.65 * span)
        kp_min = min(e_kp - min(0.5, span * 0.1), max(s_kp + min(0.5, span * 0.1), float(cand_hmin_kp)))
        if any(abs(kp_min - k) <= 0.25 for k, _ in raw_pts):
            for frac in (0.65, 0.35, 0.5, 0.25, 0.75):
                alt_kp = s_kp + frac * span
                if all(abs(alt_kp - k) > 0.25 for k, _ in raw_pts):
                    kp_min = alt_kp
                    break
            else:
                kp_min = min(e_kp - 0.1, kp_min + 0.3)
        raw_pts.append((kp_min, float(sec.hmin_m)))

    dedup: list[ElevationPoint] = []
    for k, z in sorted(raw_pts, key=lambda pair: pair[0]):
        if dedup and abs(k - dedup[-1].kp_m) <= 0.05:
            continue
        dedup.append(
            ElevationPoint(
                kp_m=round(k, 3),
                ground_elev_m=round(z, 3),
                pipe_elev_m=round(z, 3),
                source_file=sec.source_file or "manuel",
                confidence=round(sec.confidence, 3),
            )
        )
    return dedup


def evaluate_existing_sections(
    pipe_spec: dict[str, object],
    sections_in: list[ExistingSectionInput],
    policy: SectioningPolicy | None = None,
) -> tuple[PipelineProfile, SectioningPlanResult]:
    """Evaluate pre-defined or manually entered test sections through the NGTL 5007 engine."""
    if not sections_in:
        raise ValueError("Kontrol için en az bir test bölümü girilmelidir.")
    if policy is None:
        policy = SectioningPolicy()

    project_name = str(pipe_spec.get("project_name") or "Mevcut Bölüm Kontrolü")
    od_mm = float(pipe_spec.get("od_mm") or 406.4)
    default_wt_mm = float(pipe_spec.get("default_wall_thickness_mm") or 6.4)
    smys_mpa = float(pipe_spec.get("smys_mpa") or 415.0)
    material_grade = str(pipe_spec.get("material_grade") or "API 5L X60")
    design_p = float(pipe_spec.get("design_pressure_bar") or 75.0)
    default_cls = int(pipe_spec.get("default_location_class") or 1)

    ordered = sorted(sections_in, key=lambda s: (s.start_kp_m, s.section_no))
    evaluated_sections: list[TestSectionResult] = []
    all_points: list[ElevationPoint] = []
    all_wt_segs: list[WallThicknessSegment] = []
    all_cls_zones: list[LocationClassZone] = []
    all_features = []
    all_waters = []
    warnings: list[str] = []
    boundary_kps: list[float] = []

    for idx, sec in enumerate(ordered):
        sec_label = (sec.name or "").strip() or f"Bölüm {idx + 1}"
        if sec.end_kp_m <= sec.start_kp_m:
            raise ValueError(
                f"{sec_label}: Bitiş KP ({format_kp(sec.end_kp_m)}), başlangıç KP ({format_kp(sec.start_kp_m)}) değerinden büyük olmalıdır."
            )
        if sec.hmin_m > min(sec.hs_m, sec.he_m) + 0.05:
            raise ValueError(
                f"{sec_label}: Hmin ({sec.hmin_m:.2f} m), Hs ({sec.hs_m:.2f} m) ve He ({sec.he_m:.2f} m) değerlerinden büyük olamaz."
            )
        if sec.hmax_m < max(sec.hs_m, sec.he_m) - 0.05:
            raise ValueError(
                f"{sec_label}: Hmax ({sec.hmax_m:.2f} m), Hs ({sec.hs_m:.2f} m) ve He ({sec.he_m:.2f} m) değerlerinden küçük olamaz."
            )

        sec_points = _synthesize_existing_section_points(sec)
        sec_wt = list(sec.wt_segments)
        if not sec_wt:
            sec_wt = [
                WallThicknessSegment(
                    start_kp_m=round(sec.start_kp_m, 3),
                    end_kp_m=round(sec.end_kp_m, 3),
                    wall_thickness_mm=default_wt_mm,
                    od_mm=od_mm,
                    smys_mpa=smys_mpa,
                    material_grade=material_grade,
                    confidence=sec.confidence,
                )
            ]
        sec_cls = (
            [
                LocationClassZone(
                    start_kp_m=round(sec.start_kp_m, 3),
                    end_kp_m=round(sec.end_kp_m, 3),
                    location_class=sec.location_class,
                    confidence=1.0,
                )
            ]
            if sec.location_class is not None
            else []
        )

        sub_profile = PipelineProfile(
            project_name=project_name,
            od_mm=od_mm,
            default_wall_thickness_mm=default_wt_mm,
            smys_mpa=smys_mpa,
            material_grade=material_grade,
            design_pressure_bar=design_p,
            default_location_class=sec.location_class or default_cls,
            points=sec_points,
            wt_segments=sec_wt,
            class_zones=sec_cls,
            features=list(sec.features),
            water_sources=list(sec.water_sources),
            warnings=list(sec.warnings),
        )
        sec_nos = [s.section_no for s in ordered]
        use_sec_no = len(sec_nos) == len(set(sec_nos)) and all(n > 0 for n in sec_nos)
        target_sec_no = sec.section_no if use_sec_no else (idx + 1)
        res = evaluate_section(sub_profile, sec.start_kp_m, sec.end_kp_m, policy, section_no=target_sec_no)
        if sec.name:
            res = res.model_copy(update={"section_name": sec.name.strip()})
        evaluated_sections.append(res)

        all_points.extend(sec_points)
        all_wt_segs.extend(sec_wt)
        all_cls_zones.extend(sec_cls)
        all_features.extend(sec.features)
        all_waters.extend(sec.water_sources)
        warnings.extend(sec.warnings)
        if idx == 0:
            boundary_kps.append(round(sec.start_kp_m, 3))
        elif abs(sec.start_kp_m - ordered[idx - 1].end_kp_m) > 50.0:
            boundary_kps.append(round(sec.start_kp_m, 3))
        boundary_kps.append(round(sec.end_kp_m, 3))

    # Deduplicate points at exact shared boundaries across sequential sections
    all_points.sort(key=lambda p: (p.kp_m, -p.confidence))
    dedup_points: list[ElevationPoint] = []
    for p in all_points:
        if dedup_points and abs(p.kp_m - dedup_points[-1].kp_m) <= 0.1:
            continue
        dedup_points.append(p)

    # Deduplicate overlapping WT segments safely
    merged_wt: list[WallThicknessSegment] = []
    for seg in sorted(all_wt_segs, key=lambda s: (s.start_kp_m, s.end_kp_m)):
        s_kp = seg.start_kp_m
        if merged_wt and s_kp < merged_wt[-1].end_kp_m - 1e-3:
            s_kp = merged_wt[-1].end_kp_m
        if seg.end_kp_m <= s_kp + 1e-3:
            continue
        merged_wt.append(seg.model_copy(update={"start_kp_m": round(s_kp, 3)}))

    merged_profile = PipelineProfile(
        project_name=project_name,
        od_mm=od_mm,
        default_wall_thickness_mm=merged_wt[0].wall_thickness_mm if merged_wt else default_wt_mm,
        smys_mpa=smys_mpa,
        material_grade=material_grade,
        design_pressure_bar=design_p,
        default_location_class=default_cls,
        points=dedup_points,
        wt_segments=merged_wt,
        class_zones=all_cls_zones,
        features=all_features,
        water_sources=all_waters,
        warnings=list(dict.fromkeys(warnings)),
    )

    total_len = sum(s.length_m for s in evaluated_sections)
    total_vol = sum(s.volume_m3 for s in evaluated_sections)
    feasible_all = all(s.feasible for s in evaluated_sections) and len(evaluated_sections) > 0
    cascade_reusable = 0.0
    for k in range(len(evaluated_sections) - 1):
        if abs(evaluated_sections[k + 1].start_kp_m - evaluated_sections[k].end_kp_m) <= 50.0:
            cascade_reusable += min(evaluated_sections[k].volume_m3, evaluated_sections[k + 1].volume_m3) * 0.8
    cascade_reusable = round(cascade_reusable, 2)
    peak_sec_vol = max((s.volume_m3 for s in evaluated_sections), default=0.0)
    net_water_demand = round(max(total_vol - cascade_reusable, peak_sec_vol), 2)

    plan = SectioningPlanResult(
        project_name=project_name,
        total_length_m=round(total_len, 2),
        total_volume_m3=round(total_vol, 3),
        section_count=len(evaluated_sections),
        feasible_all=feasible_all,
        split_kps=boundary_kps,
        locked_split_kps=[],
        forbidden_intervals=[],
        sections=evaluated_sections,
        warnings=list(dict.fromkeys(warnings)),
        policy=policy,
        net_water_demand_m3=net_water_demand,
        cascade_reusable_m3=cascade_reusable,
    )
    return merged_profile, plan
