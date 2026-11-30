from __future__ import annotations

from bisect import bisect_right
import math
from dataclasses import dataclass
from typing import Callable

from .models import ElevationPoint, HorizontalCurve


@dataclass
class _CurveNode:
    kp_center: float
    to_kp: float
    tf_kp: float
    pt_start: tuple[float, float]
    pt_end: tuple[float, float]
    center: tuple[float, float] | None
    radius: float
    start_angle: float
    sweep_angle: float


def _norm2(dx: float, dy: float) -> tuple[float, float]:
    length = math.hypot(dx, dy)
    if length <= 1e-9:
        return (1.0, 0.0)
    return (dx / length, dy / length)


def build_utm_evaluator(
    curves: list[HorizontalCurve],
    min_kp: float = 0.0,
    max_kp: float = 0.0,
) -> Callable[[float], tuple[float, float]] | None:
    """
    Build a callable mapping chainage kp_m -> exact unshifted UTM (easting_m, northing_m)
    along piecewise straight tangents and circular arcs defined by HorizontalCurve entries.
    Returns None when fewer than 2 curves have valid Easting/Northing coordinates.
    """
    valid_curves = [
        c for c in curves if c.easting_m is not None and c.northing_m is not None
    ]
    if len(valid_curves) < 2:
        return None

    sorted_curves = sorted(
        valid_curves,
        key=lambda c: (c.to_kp_m if c.to_kp_m is not None else c.kp_m),
    )
    dedup: list[HorizontalCurve] = []
    for c in sorted_curves:
        if (
            not dedup
            or math.hypot(
                (c.easting_m or 0.0) - (dedup[-1].easting_m or 0.0),
                (c.northing_m or 0.0) - (dedup[-1].northing_m or 0.0),
            )
            > 1.0
        ):
            dedup.append(c)

    if len(dedup) < 2:
        return None

    nodes: list[_CurveNode] = []
    for i, c in enumerate(dedup):
        ex = float(c.easting_m)
        ny = float(c.northing_m)
        r = abs(float(c.radius_m or 0.0))
        t_len = abs(float(c.tangent_m or 0.0))

        to_kp = c.to_kp_m if c.to_kp_m is not None else c.kp_m
        tf_kp = c.tf_kp_m if c.tf_kp_m is not None else c.kp_m
        if i == 0 and c.to_kp_m is None and c.tf_kp_m is None and abs(c.kp_m) < 1e-6:
            to_kp = min_kp
            tf_kp = min_kp
        elif i == len(dedup) - 1 and c.to_kp_m is None and c.tf_kp_m is None and c.kp_m <= min_kp:
            to_kp = max(max_kp, (nodes[-1].tf_kp if nodes else min_kp) + 1.0)
            tf_kp = to_kp

        if 0 < i < len(dedup) - 1 and r > 1.0 and t_len > 0.05:
            p_prev = (float(dedup[i - 1].easting_m), float(dedup[i - 1].northing_m))
            p_next = (float(dedup[i + 1].easting_m), float(dedup[i + 1].northing_m))
            ux_in, uy_in = _norm2(ex - p_prev[0], ny - p_prev[1])
            ux_out, uy_out = _norm2(p_next[0] - ex, p_next[1] - ny)

            cross = ux_in * uy_out - uy_in * ux_out
            dot = max(-1.0, min(1.0, ux_in * ux_out + uy_in * uy_out))
            deflection = math.acos(dot)
            if abs(cross) > 1e-6 and deflection > 1e-4:
                s = 1.0 if cross > 0 else -1.0
                d_prev = math.hypot(ex - p_prev[0], ny - p_prev[1])
                d_next = math.hypot(p_next[0] - ex, p_next[1] - ny)
                eff_t = min(t_len, 0.48 * d_prev, 0.48 * d_next)
                eff_r = eff_t / max(math.tan(deflection * 0.5), 1e-6)
                pt_start = (ex - ux_in * eff_t, ny - uy_in * eff_t)
                pt_end = (ex + ux_out * eff_t, ny + uy_out * eff_t)
                cx = pt_start[0] + (-s * uy_in) * eff_r
                cy = pt_start[1] + (s * ux_in) * eff_r
                ang_start = math.atan2(pt_start[1] - cy, pt_start[0] - cx)
                sweep = s * deflection
                nodes.append(
                    _CurveNode(
                        kp_center=0.5 * (to_kp + tf_kp),
                        to_kp=min(to_kp, tf_kp),
                        tf_kp=max(to_kp, tf_kp),
                        pt_start=pt_start,
                        pt_end=pt_end,
                        center=(cx, cy),
                        radius=eff_r,
                        start_angle=ang_start,
                        sweep_angle=sweep,
                    )
                )
                continue

        nodes.append(
            _CurveNode(
                kp_center=0.5 * (to_kp + tf_kp),
                to_kp=min(to_kp, tf_kp),
                tf_kp=max(to_kp, tf_kp),
                pt_start=(ex, ny),
                pt_end=(ex, ny),
                center=None,
                radius=0.0,
                start_angle=0.0,
                sweep_angle=0.0,
            )
        )

    is_monotonic = all(
        nodes[idx].to_kp <= nodes[idx].tf_kp
        and (idx == 0 or nodes[idx - 1].to_kp <= nodes[idx].to_kp)
        for idx in range(len(nodes))
    )
    to_kps = [nd.to_kp for nd in nodes] if is_monotonic else []
    center_kps = [nd.kp_center for nd in nodes] if is_monotonic else []

    def _eval_node(nd: _CurveNode, kp: float) -> tuple[float, float]:
        if nd.center is not None and nd.tf_kp > nd.to_kp + 1e-4:
            frac = (kp - nd.to_kp) / (nd.tf_kp - nd.to_kp)
            ang = nd.start_angle + frac * nd.sweep_angle
            return (
                nd.center[0] + nd.radius * math.cos(ang),
                nd.center[1] + nd.radius * math.sin(ang),
            )
        if nd.tf_kp > nd.to_kp + 1e-4:
            frac = (kp - nd.to_kp) / (nd.tf_kp - nd.to_kp)
            return (
                nd.pt_start[0] + frac * (nd.pt_end[0] - nd.pt_start[0]),
                nd.pt_start[1] + frac * (nd.pt_end[1] - nd.pt_start[1]),
            )
        return nd.pt_start

    def eval_xy(kp: float) -> tuple[float, float]:
        if kp <= nodes[0].to_kp:
            ux, uy = _norm2(
                nodes[1].pt_start[0] - nodes[0].pt_end[0],
                nodes[1].pt_start[1] - nodes[0].pt_end[1],
            )
            dk = kp - nodes[0].to_kp
            return (nodes[0].pt_start[0] + ux * dk, nodes[0].pt_start[1] + uy * dk)

        if kp >= nodes[-1].tf_kp:
            ux, uy = _norm2(
                nodes[-1].pt_start[0] - nodes[-2].pt_end[0],
                nodes[-1].pt_start[1] - nodes[-2].pt_end[1],
            )
            dk = kp - nodes[-1].tf_kp
            return (nodes[-1].pt_end[0] + ux * dk, nodes[-1].pt_end[1] + uy * dk)

        if is_monotonic:
            pos = max(0, min(len(nodes) - 1, bisect_right(to_kps, kp) - 1))
            nd = nodes[pos]
            if nd.to_kp <= kp <= nd.tf_kp:
                return _eval_node(nd, kp)
            if pos + 1 < len(nodes):
                nxt = nodes[pos + 1]
                if nd.tf_kp <= kp <= nxt.to_kp:
                    span = max(nxt.to_kp - nd.tf_kp, 1e-6)
                    frac = (kp - nd.tf_kp) / span
                    return (
                        nd.pt_end[0] + frac * (nxt.pt_start[0] - nd.pt_end[0]),
                        nd.pt_end[1] + frac * (nxt.pt_start[1] - nd.pt_end[1]),
                    )
            c_pos = max(0, min(len(nodes) - 2, bisect_right(center_kps, kp) - 1))
            a_nd, b_nd = nodes[c_pos], nodes[c_pos + 1]
            if a_nd.kp_center <= kp <= b_nd.kp_center:
                span = max(b_nd.kp_center - a_nd.kp_center, 1e-6)
                frac = (kp - a_nd.kp_center) / span
                return (
                    a_nd.pt_end[0] + frac * (b_nd.pt_start[0] - a_nd.pt_end[0]),
                    a_nd.pt_end[1] + frac * (b_nd.pt_start[1] - a_nd.pt_end[1]),
                )

        for idx, nd in enumerate(nodes):
            if nd.to_kp <= kp <= nd.tf_kp:
                return _eval_node(nd, kp)

            if idx < len(nodes) - 1:
                nxt = nodes[idx + 1]
                if nd.tf_kp <= kp <= nxt.to_kp:
                    span = max(nxt.to_kp - nd.tf_kp, 1e-6)
                    frac = (kp - nd.tf_kp) / span
                    return (
                        nd.pt_end[0] + frac * (nxt.pt_start[0] - nd.pt_end[0]),
                        nd.pt_end[1] + frac * (nxt.pt_start[1] - nd.pt_end[1]),
                    )
                if nxt.to_kp < kp <= nxt.tf_kp:
                    continue

        # Fallback linear interpolation across out-of-order / overlapping curve intervals
        for idx in range(len(nodes) - 1):
            a_nd, b_nd = nodes[idx], nodes[idx + 1]
            if a_nd.kp_center <= kp <= b_nd.kp_center:
                span = max(b_nd.kp_center - a_nd.kp_center, 1e-6)
                frac = (kp - a_nd.kp_center) / span
                return (
                    a_nd.pt_end[0] + frac * (b_nd.pt_start[0] - a_nd.pt_end[0]),
                    a_nd.pt_end[1] + frac * (b_nd.pt_start[1] - a_nd.pt_end[1]),
                )

        return nodes[-1].pt_end

    return eval_xy


def populate_3d_alignment(
    points: list[ElevationPoint],
    curves: list[HorizontalCurve],
) -> list[ElevationPoint]:
    """
    Compute local 3-axis horizontal coordinates (plan_x_m = local Easting, plan_z_m = local Northing)
    for ElevationPoints using piecewise straight tangents + circular arcs from HorizontalCurve entries.
    """
    if not points:
        return points

    ordered_pts = sorted(points, key=lambda p: p.kp_m)
    eval_xy = build_utm_evaluator(curves, ordered_pts[0].kp_m, ordered_pts[-1].kp_m)

    if eval_xy is None:
        pts_with_plan = sorted(
            [p for p in ordered_pts if p.plan_x_m is not None and p.plan_z_m is not None],
            key=lambda p: p.kp_m,
        )
        if len(pts_with_plan) >= 2:
            origin_x = pts_with_plan[0].plan_x_m or 0.0
            origin_z = pts_with_plan[0].plan_z_m or 0.0
            pkps = [p.kp_m for p in pts_with_plan]
            pxs = [(p.plan_x_m or 0.0) - origin_x for p in pts_with_plan]
            pzs = [(p.plan_z_m or 0.0) - origin_z for p in pts_with_plan]

            def _interp_plan(k: float) -> tuple[float, float]:
                if k <= pkps[0]:
                    return (pxs[0], pzs[0])
                if k >= pkps[-1]:
                    return (pxs[-1], pzs[-1])
                idx = max(0, min(len(pkps) - 2, bisect_right(pkps, k) - 1))
                sp = max(pkps[idx + 1] - pkps[idx], 1e-6)
                fr = (k - pkps[idx]) / sp
                return (pxs[idx] + fr * (pxs[idx + 1] - pxs[idx]), pzs[idx] + fr * (pzs[idx + 1] - pzs[idx]))

            out = []
            for p in ordered_pts:
                if p.plan_x_m is not None and p.plan_z_m is not None:
                    rx, rz = p.plan_x_m - origin_x, p.plan_z_m - origin_z
                else:
                    rx, rz = _interp_plan(p.kp_m)
                out.append(p.model_copy(update={"plan_x_m": round(rx, 3), "plan_z_m": round(rz, 3)}))
            return out
        return ordered_pts

    raw_coords = [eval_xy(p.kp_m) for p in ordered_pts]
    origin_x, origin_z = raw_coords[0]
    return [
        p.model_copy(
            update={
                "plan_x_m": round(rx - origin_x, 3),
                "plan_z_m": round(rz - origin_z, 3),
            }
        )
        for p, (rx, rz) in zip(ordered_pts, raw_coords)
    ]
