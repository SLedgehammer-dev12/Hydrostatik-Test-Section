from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

INCH_TO_MM: dict[int, float] = {
    4: 114.3,
    6: 168.3,
    8: 219.1,
    10: 273.1,
    12: 323.9,
    14: 355.6,
    16: 406.4,
    18: 457.2,
    20: 508.0,
    22: 558.8,
    24: 609.6,
    26: 660.4,
    28: 711.2,
    30: 762.0,
    32: 812.8,
    34: 863.6,
    36: 914.4,
    38: 965.2,
    40: 1016.0,
    42: 1066.8,
    44: 1117.6,
    46: 1168.4,
    48: 1219.2,
    52: 1320.8,
    56: 1422.4,
}

_OD_INCH_SYMBOL_RE = re.compile(r'(?i)(?:Ø|∅)\s*(\d{1,2})\s*(?:"|”|\'\'|INCH)')
_OD_PIPELINE_INCH_RE = re.compile(
    r'(?i)(\d{1,2})\s*(?:"|”|\'\'|INCH)\s*(?:GAS\s+PIPELINE|PIPELINE|DOĞAL\s*GAZ|BORU\s*HATTI)'
)


def _extract_od_from_texts(texts: list[tuple[str, float, float, str]]) -> float | None:
    """Extract main pipeline OD (mm) from explicit mm strings or nominal inch annotations like ( Ø 48\" )."""
    for _, _, _, t in texts:
        m = OD_PATTERN.search(t)
        if m:
            val = parse_number(m.group(1))
            if val and 50.0 <= val <= 2000.0:
                return val

    sym_hits: list[int] = []
    pipe_hits: list[int] = []
    for _, _, _, t in texts:
        up = t.upper()
        if "ÖLÇÜLERİ" in up or "OLCULERI" in up or "<" in t or ">" in t:
            continue
        for m in _OD_INCH_SYMBOL_RE.finditer(t):
            inch_val = int(m.group(1))
            if 4 <= inch_val <= 60:
                sym_hits.append(inch_val)
        for m in _OD_PIPELINE_INCH_RE.finditer(t):
            inch_val = int(m.group(1))
            if 4 <= inch_val <= 60:
                pipe_hits.append(inch_val)

    chosen_inch = (max(sym_hits) if sym_hits else None) or (max(pipe_hits) if pipe_hits else None)
    if chosen_inch is not None:
        return INCH_TO_MM.get(chosen_inch, round(chosen_inch * 25.4, 1))
    return None

import ezdxf
from ezdxf import recover
from section_engine.domain.models import (
    ElevationPoint,
    HorizontalCurve,
    LocationClassZone,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
)

from .common import (
    CLASS_PATTERN,
    DESIGN_P_PATTERN,
    GRADE_PATTERN,
    OD_PATTERN,
    SMYS_PATTERN,
    WT_PATTERN,
    ParsedSheet,
    classify_feature_text,
    parse_kp_to_m,
    parse_number,
)


def find_dwg2dxf_binary() -> str | None:
    """Locate local dwg2dxf converter (LibreDWG) without external network."""
    exe_names = ("dwg2dxf.exe", "dwg2dxf") if os.name == "nt" else ("dwg2dxf",)
    search_dirs: list[Path] = []

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        search_dirs.append(Path(meipass) / "bin")
        search_dirs.append(Path(meipass))

    exe_dir = Path(sys.executable).resolve().parent
    search_dirs.append(exe_dir / "_internal" / "bin")
    search_dirs.append(exe_dir / "bin")
    search_dirs.append(exe_dir)

    repo_root = Path(__file__).resolve().parents[2]
    search_dirs.append(repo_root / "bundled_bin")

    if os.name == "nt":
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            search_dirs.append(Path(local_appdata) / "Programs" / "HydroSection" / "_internal" / "bin")
            search_dirs.append(Path(local_appdata) / "Programs" / "HydroSection" / "bin")

    for directory in search_dirs:
        for exe_name in exe_names:
            cand = directory / exe_name
            try:
                if cand.is_file() and (os.name == "nt" or os.access(cand, os.X_OK)):
                    return str(cand)
            except OSError:
                continue

    candidates: list[str | None] = [
        shutil.which("dwg2dxf"),
        shutil.which("dwg2dxf.exe"),
        str(Path.home() / ".local" / "bin" / "dwg2dxf"),
        "/usr/local/bin/dwg2dxf",
        "/opt/homebrew/bin/dwg2dxf",
    ]
    if os.name == "nt":
        for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(env_key)
            if base:
                candidates.append(str(Path(base) / "LibreDWG" / "dwg2dxf.exe"))
                candidates.append(str(Path(base) / "LibreDWG" / "bin" / "dwg2dxf.exe"))
        candidates.append(r"C:\LibreDWG\dwg2dxf.exe")
        candidates.append(r"C:\LibreDWG\bin\dwg2dxf.exe")

    for cand in candidates:
        if not cand:
            continue
        try:
            if os.path.isfile(cand) and (os.name == "nt" or os.access(cand, os.X_OK)):
                return cand
        except OSError:
            continue
    return None


def _convert_dwg_to_dxf(dwg_path: Path, tmp_dir: Path, *, minimal: bool = False) -> Path:
    binary = find_dwg2dxf_binary()
    if not binary:
        raise RuntimeError(
            ".DWG dosyalarını okumak için yerel 'dwg2dxf' (LibreDWG) dönüştürücüsü gereklidir. "
            "Alternatif olarak dosyayı AutoCAD/QCAD ile .DXF olarak kaydedip yükleyebilirsiniz."
        )

    work_in = tmp_dir / "input.dwg"
    if not work_in.exists():
        shutil.copyfile(dwg_path, work_in)

    out_name = "output_min.dxf" if minimal else "output.dxf"
    out_dxf = tmp_dir / out_name

    bin_dir = str(Path(binary).resolve().parent)
    env = os.environ.copy()
    existing_path = env.get("PATH", "")
    env["PATH"] = f"{bin_dir}{os.pathsep}{existing_path}" if existing_path else bin_dir

    run_kwargs: dict[str, object] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 180,
        "cwd": str(tmp_dir),
        "env": env,
    }
    if os.name == "nt":
        run_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    cmd = [binary, *(["-m"] if minimal else []), "-y", "-o", out_name, "input.dwg"]
    try:
        proc = subprocess.run(
            cmd,
            **run_kwargs,  # type: ignore[arg-type]
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"DWG->DXF dönüşümü zaman aşımına uğradı ({dwg_path.name}, >180 sn)."
        ) from exc
    if proc.returncode != 0 and (not out_dxf.exists() or out_dxf.stat().st_size == 0):
        raise RuntimeError(
            f"DWG->DXF dönüşümü başarısız (kod {proc.returncode}, {dwg_path.name}): {(proc.stderr or proc.stdout or '').strip()}"
        )
    if not out_dxf.exists() or out_dxf.stat().st_size == 0:
        raise RuntimeError(
            f"DWG->DXF dönüşümü başarısız ({dwg_path.name}): {(proc.stderr or proc.stdout or '').strip()}"
        )
    return out_dxf


def _read_dxf_document(dxf_path: Path):
    """Read DXF with normal loader first and fall back to ezdxf.recover on minor structural flaws."""
    try:
        return ezdxf.readfile(str(dxf_path))
    except (ezdxf.DXFError, ValueError):
        doc, _ = recover.readfile(str(dxf_path))
        return doc


def _extract_texts(msp) -> list[tuple[str, float, float, str]]:
    items: list[tuple[str, float, float, str]] = []
    for e in msp:
        etype = e.dxftype()
        if etype == "TEXT":
            txt = (e.dxf.text or "").strip()
            if txt:
                items.append((e.dxf.layer, float(e.dxf.insert.x), float(e.dxf.insert.y), txt))
        elif etype == "MTEXT":
            txt = e.plain_text().strip().replace("\n", " ")
            if txt:
                items.append((e.dxf.layer, float(e.dxf.insert.x), float(e.dxf.insert.y), txt))
        elif etype == "INSERT":
            for att in getattr(e, "attribs", []):
                txt = (att.dxf.text or "").strip()
                if txt:
                    items.append((att.dxf.layer, float(att.dxf.insert.x), float(att.dxf.insert.y), txt))
    return items


def _x_to_kp_mapper(kp_anchors: list[tuple[float, float]]):
    """Interpolate X coordinate -> KP (meters) from sorted (x, kp_m) pairs."""
    anchors = sorted(kp_anchors, key=lambda pair: pair[0])
    # Deduplicate identical X
    clean: list[tuple[float, float]] = []
    for x, kp in anchors:
        if not clean or abs(x - clean[-1][0]) > 1e-4:
            clean.append((x, kp))

    def map_x(x: float) -> float:
        if len(clean) == 1:
            return clean[0][1] + (x - clean[0][0])
        if x <= clean[0][0]:
            dx = clean[1][0] - clean[0][0]
            slope = (clean[1][1] - clean[0][1]) / dx if abs(dx) > 1e-6 else 1.0
            return clean[0][1] + (x - clean[0][0]) * slope
        if x >= clean[-1][0]:
            dx = clean[-1][0] - clean[-2][0]
            slope = (clean[-1][1] - clean[-2][1]) / dx if abs(dx) > 1e-6 else 1.0
            return clean[-1][1] + (x - clean[-1][0]) * slope
        lo, hi = 0, len(clean) - 1
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if clean[mid][0] <= x:
                lo = mid
            else:
                hi = mid
        x0, k0 = clean[lo]
        x1, k1 = clean[hi]
        frac = (x - x0) / (x1 - x0) if abs(x1 - x0) > 1e-6 else 0.0
        return k0 + frac * (k1 - k0)

    return map_x


def _extract_botas_some_table(
    texts: list[tuple[str, float, float, str]],
    filename: str,
    min_kp: float,
    max_kp: float,
) -> list[HorizontalCurve]:
    """Parse TABLO_SOME_TABLOSU blocks from BOTAŞ CAD sheets into HorizontalCurve entries."""
    some_txt = [(x, y, t) for layer, x, y, t in texts if layer.upper() == "TABLO_SOME_TABLOSU"]
    if len(some_txt) < 12:
        return []

    # Group texts into Y rows (tolerance 5 drawing units), sorted top-to-bottom
    rows: list[tuple[float, list[tuple[float, str]]]] = []
    for x, y, t in sorted(some_txt, key=lambda item: -item[1]):
        if not rows or abs(y - rows[-1][0]) > 5.0:
            rows.append((y, [(x, t)]))
        else:
            rows[-1][1].append((x, t))
    for _, items in rows:
        items.sort(key=lambda pair: pair[0])

    row_keys = {"A", "R", "T", "L", "B", "TO", "TF", "Y", "X"}
    curves: list[HorizontalCurve] = []

    idx = 0
    while idx < len(rows):
        _, header_items = rows[idx]
        if not header_items or header_items[0][1].strip().upper() != "SOME" or len(header_items) < 2:
            idx += 1
            continue

        cols = [(hx, htxt.strip()) for hx, htxt in header_items[1:]]
        cols.sort(key=lambda item: item[0])
        if len(cols) >= 2:
            diffs = sorted(cols[k + 1][0] - cols[k][0] for k in range(len(cols) - 1))
            dx = diffs[len(diffs) // 2]
            dx = max(dx, 40.0)
        else:
            dx = 130.0

        col_data: list[dict[str, str]] = [{} for _ in cols]
        sub_idx = idx + 1
        while sub_idx < len(rows) and sub_idx <= idx + 10:
            _, row_items = rows[sub_idx]
            if not row_items:
                sub_idx += 1
                continue
            label = row_items[0][1].strip().upper()
            if label == "SOME":
                break
            if label not in row_keys:
                sub_idx += 1
                continue
            for vx, vtxt in row_items[1:]:
                assigned_k = None
                for k, (col_x, _) in enumerate(cols):
                    if col_x - 0.88 * dx < vx <= col_x + 0.18 * dx:
                        assigned_k = k
                        break
                if assigned_k is None:
                    assigned_k = min(
                        range(len(cols)),
                        key=lambda k: abs(vx - (cols[k][0] - 0.35 * dx)),
                    )
                col_data[assigned_k][label] = vtxt.strip()
            sub_idx += 1

        for k, (_, some_no) in enumerate(cols):
            d = col_data[k]
            to_kp = parse_kp_to_m(d.get("TO", ""))
            tf_kp = parse_kp_to_m(d.get("TF", ""))
            easting = parse_number(d.get("Y", ""))
            northing = parse_number(d.get("X", ""))
            if easting is None and northing is None and to_kp is None and tf_kp is None:
                continue

            if to_kp is not None and tf_kp is not None:
                kp_m = 0.5 * (to_kp + tf_kp)
            elif to_kp is not None:
                kp_m = to_kp
            elif tf_kp is not None:
                kp_m = tf_kp
            else:
                # Start/End SOME without TO/TF
                kp_m = min_kp if not curves else max_kp

            curves.append(
                HorizontalCurve(
                    some_no=some_no,
                    kp_m=round(kp_m, 3),
                    to_kp_m=round(to_kp, 3) if to_kp is not None else None,
                    tf_kp_m=round(tf_kp, 3) if tf_kp is not None else None,
                    radius_m=parse_number(d.get("R", "")) or 0.0,
                    angle_grad=parse_number(d.get("A", "")) or 0.0,
                    tangent_m=parse_number(d.get("T", "")) or 0.0,
                    arc_length_m=parse_number(d.get("L", "")) or 0.0,
                    bisectrix_m=parse_number(d.get("B", "")) or 0.0,
                    easting_m=easting,
                    northing_m=northing,
                    source_file=filename,
                )
            )
        idx = sub_idx

    return curves


def _extract_plan_polyline_fallback(msp, points: list[ElevationPoint]) -> list[ElevationPoint]:
    """Populate plan_x_m/plan_z_m from BKF2_GUZ_EKSEN polyline if SOME table is absent."""
    if len(points) < 2:
        return points

    poly_pts: list[tuple[float, float]] = []
    for e in msp:
        if e.dxf.layer.upper() != "BKF2_GUZ_EKSEN":
            continue
        if e.dxftype() == "LWPOLYLINE":
            pts = [(float(p[0]), float(p[1])) for p in e.get_points("xy")]
        elif e.dxftype() == "POLYLINE":
            pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in e.vertices]
        else:
            pts = []
        if len(pts) > len(poly_pts):
            poly_pts = pts

    if len(poly_pts) < 2:
        return points

    cum_len = [0.0]
    for i in range(1, len(poly_pts)):
        d = math.hypot(poly_pts[i][0] - poly_pts[i - 1][0], poly_pts[i][1] - poly_pts[i - 1][1])
        cum_len.append(cum_len[-1] + d)
    total_len = cum_len[-1]
    if total_len <= 1e-6:
        return points

    min_kp = points[0].kp_m
    span_kp = max(points[-1].kp_m - min_kp, 1.0)
    ox, oy = poly_pts[0]

    def sample_at_frac(frac: float) -> tuple[float, float]:
        target = max(0.0, min(1.0, frac)) * total_len
        lo, hi = 0, len(cum_len) - 1
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if cum_len[mid] <= target:
                lo = mid
            else:
                hi = mid
        seg_d = cum_len[hi] - cum_len[lo]
        t = (target - cum_len[lo]) / seg_d if seg_d > 1e-6 else 0.0
        px = poly_pts[lo][0] + t * (poly_pts[hi][0] - poly_pts[lo][0])
        py = poly_pts[lo][1] + t * (poly_pts[hi][1] - poly_pts[lo][1])
        return (round(px - ox, 3), round(py - oy, 3))

    out: list[ElevationPoint] = []
    for p in points:
        px, pz = sample_at_frac((p.kp_m - min_kp) / span_kp)
        out.append(p.model_copy(update={"plan_x_m": px, "plan_z_m": pz}))
    return out


def _parse_botas_profile_bands(
    texts: list[tuple[str, float, float, str]],
    msp,
    filename: str,
) -> ParsedSheet | None:
    """Parse standard BOTAŞ plan-profile CAD sheets (e.g., PR_YAZ, CVRL_ETKALINLIĞI, PR_OZELGECIS_ADI)."""
    pr_yaz = [(x, y, t) for layer, x, y, t in texts if layer.upper() == "PR_YAZ"]
    if len(pr_yaz) < 6:
        return None

    # Group PR_YAZ items by Y band (tolerance 8 drawing units)
    y_bands: list[tuple[float, list[tuple[float, str]]]] = []
    for x, y, t in sorted(pr_yaz, key=lambda item: item[1]):
        placed = False
        for band_y, bucket in y_bands:
            if abs(y - band_y) <= 8.0:
                bucket.append((x, t))
                placed = True
                break
        if not placed:
            y_bands.append((y, [(x, t)]))

    kp_band: list[tuple[float, float]] = []
    elev_bands: list[tuple[float, list[tuple[float, float]]]] = []

    for band_y, bucket in y_bands:
        if len(bucket) < 3:
            continue
        kp_vals = [(x, parse_kp_to_m(t)) for x, t in bucket]
        valid_kps = [(x, k) for x, k in kp_vals if k is not None]
        if len(valid_kps) >= max(3, int(len(bucket) * 0.6)):
            kp_band.extend(valid_kps)
            continue

        num_vals = [(x, parse_number(t)) for x, t in bucket]
        valid_nums = [(x, v) for x, v in num_vals if v is not None]
        if len(valid_nums) >= max(3, int(len(bucket) * 0.6)):
            # Skip inter-distance bands like all ~20.00 values
            avg_val = sum(v for _, v in valid_nums) / len(valid_nums)
            spread = max(v for _, v in valid_nums) - min(v for _, v in valid_nums)
            if spread > 0.5 or avg_val > 30.0:
                elev_bands.append((band_y, valid_nums))

    # Fallback: check PR_ENK_KM if PR_YAZ didn't yield KP band
    if len(kp_band) < 2:
        for layer, x, _, t in texts:
            if layer.upper() in {"PR_ENK_KM", "BKF2_GUZ_KMYAZI"}:
                kp = parse_kp_to_m(t)
                if kp is not None:
                    kp_band.append((x, kp))

    if len(kp_band) < 2 or not elev_bands:
        return None

    # Sort elevation bands by average elevation or Y:
    # Ground band is slightly higher elevation than pipe band (buried pipe),
    # and in BOTAŞ profile table: lower Y band = pipe elevation, upper Y band = ground elevation.
    elev_bands.sort(key=lambda item: item[0])  # lowest Y first
    if len(elev_bands) >= 2:
        pipe_band = dict((round(x, 1), v) for x, v in elev_bands[0][1])
        ground_band = dict((round(x, 1), v) for x, v in elev_bands[-1][1])
    else:
        pipe_band = {}
        ground_band = dict((round(x, 1), v) for x, v in elev_bands[0][1])

    kp_by_x = {round(x, 1): kp for x, kp in kp_band}
    all_xs = sorted(set(kp_by_x.keys()) & (set(ground_band.keys()) | set(pipe_band.keys())))
    if len(all_xs) < 2:
        # Try matching within x tolerance of 3.0 units
        points: list[ElevationPoint] = []
        for x_k, kp in sorted(kp_band):
            g_match = min(ground_band.items(), key=lambda kv: abs(kv[0] - x_k), default=(None, None))
            p_match = min(pipe_band.items(), key=lambda kv: abs(kv[0] - x_k), default=(None, None))
            g_val = g_match[1] if g_match[0] is not None and abs(g_match[0] - x_k) <= 4.0 else None
            p_val = p_match[1] if p_match[0] is not None and abs(p_match[0] - x_k) <= 4.0 else None
            if g_val is not None or p_val is not None:
                points.append(
                    ElevationPoint(
                        kp_m=round(kp, 3),
                        ground_elev_m=round(g_val if g_val is not None else p_val, 3),
                        pipe_elev_m=round(p_val, 3) if p_val is not None else None,
                        source_file=filename,
                        confidence=0.98,
                    )
                )
    else:
        points = []
        for xr in all_xs:
            g_val = ground_band.get(xr)
            p_val = pipe_band.get(xr)
            if g_val is None and p_val is None:
                continue
            points.append(
                ElevationPoint(
                    kp_m=round(kp_by_x[xr], 3),
                    ground_elev_m=round(g_val if g_val is not None else p_val, 3),
                    pipe_elev_m=round(p_val, 3) if p_val is not None else None,
                    source_file=filename,
                    confidence=0.98,
                )
            )

    if len(points) < 2:
        return None

    points.sort(key=lambda p: p.kp_m)
    min_kp = points[0].kp_m
    max_kp = points[-1].kp_m
    map_x = _x_to_kp_mapper(kp_band)

    # Extract Wall Thickness segments from CVRL_ETKALINLIĞI or similar layer
    wt_texts = []
    for layer, x, _, t in texts:
        if "ETKALIN" in layer.upper() or "WALL" in layer.upper() or "WT" == layer.upper():
            m = WT_PATTERN.search(t)
            if m:
                val = parse_number(m.group(1))
                if val and 2.0 <= val <= 60.0:
                    wt_texts.append((x, val))
    wt_segments: list[WallThicknessSegment] = []
    if wt_texts:
        # Sort by X and merge contiguous identical WT values; use midpoints as transition KPs
        wt_points = sorted((map_x(x), wt) for x, wt in wt_texts)
        wt_points = [(max(min_kp, min(max_kp, kp)), wt) for kp, wt in wt_points]
        collapsed: list[tuple[float, float]] = []
        for kp, wt in wt_points:
            if not collapsed or abs(collapsed[-1][1] - wt) > 0.05:
                collapsed.append((kp, wt))
        if len(collapsed) == 1:
            wt_segments.append(
                WallThicknessSegment(
                    start_kp_m=round(min_kp, 2),
                    end_kp_m=round(max_kp, 2),
                    wall_thickness_mm=collapsed[0][1],
                    confidence=0.92,
                )
            )
        else:
            boundaries = [min_kp]
            for i in range(len(collapsed) - 1):
                boundaries.append(0.5 * (collapsed[i][0] + collapsed[i + 1][0]))
            boundaries.append(max_kp)
            for i, (_, wt) in enumerate(collapsed):
                s_k = round(boundaries[i], 2)
                e_k = round(boundaries[i + 1], 2)
                if e_k > s_k:
                    wt_segments.append(
                        WallThicknessSegment(
                            start_kp_m=s_k,
                            end_kp_m=e_k,
                            wall_thickness_mm=wt,
                            confidence=0.88,
                        )
                    )

    # Extract special features & water sources
    features: list[SpecialFeature] = []
    water_sources: list[WaterSourcePoint] = []
    seen_feat: set[tuple[int, str]] = set()

    for layer, x, _, t in texts:
        up_layer = layer.upper()
        if up_layer in {"TABLO_ANTET", "TABLO_REFERANS_DOK", "TABLO_LEJANT", "TABLO_KAZISINIFI"}:
            continue
        cls_info = classify_feature_text(t)
        if cls_info is None:
            continue
        ftype, force_split, forbid_header = cls_info
        kp_m = round(max(min_kp, min(max_kp, map_x(x))), 1)
        key = (int(kp_m // 20), ftype)
        if key in seen_feat:
            continue
        seen_feat.add(key)
        half_w = 15.0 if ftype not in {"pig_station", "valve_station"} else 0.0
        features.append(
            SpecialFeature(
                kp_start_m=round(max(min_kp, kp_m - half_w), 1),
                kp_end_m=round(min(max_kp, kp_m + half_w), 1),
                feature_type=ftype,
                name=t.replace("_", " ").strip()[:60],
                force_split=force_split,
                forbid_header=forbid_header,
                confidence=0.85,
            )
        )
        if ftype == "wet_stream":
            water_sources.append(
                WaterSourcePoint(
                    kp_m=kp_m,
                    name=f"{t.replace('_', ' ').strip()[:40]} (Su Kaynağı Adayı)",
                    has_road_access=True,
                )
            )

    # Extract metadata (OD, SMYS, Grade, Class, Design Pressure) if present in annotations
    od_mm = _extract_od_from_texts(texts)
    smys_mpa = None
    grade = None
    design_p = None
    class_zones: list[LocationClassZone] = []

    for layer, x, _, t in texts:
        if smys_mpa is None:
            m = SMYS_PATTERN.search(t)
            if m:
                smys_mpa = parse_number(m.group(1))
        if grade is None:
            m = GRADE_PATTERN.search(t)
            if m:
                grade = m.group(1).upper()
        if design_p is None:
            m = DESIGN_P_PATTERN.search(t)
            if m:
                design_p = parse_number(m.group(1))
        if "SINIF" in layer.upper() or "CLASS" in t.upper():
            m = CLASS_PATTERN.search(t)
            if m and "TABLO" not in layer.upper():
                cls_num = int(m.group(1))
                kp_m = max(min_kp, min(max_kp, map_x(x)))
                class_zones.append(
                    LocationClassZone(
                        start_kp_m=round(max(min_kp, kp_m - 100.0), 1),
                        end_kp_m=round(min(max_kp, kp_m + 100.0), 1),
                        location_class=cls_num,
                        confidence=0.75,
                    )
                )

    warnings: list[str] = []
    if od_mm is None:
        warnings.append(f"{filename}: Boru dış çapı (OD) CAD paftasında bulunamadı; doğrulama ekranında kontrol edin.")
    if smys_mpa is None:
        warnings.append(f"{filename}: SMYS değeri CAD paftasında bulunamadı; malzeme sınıfını doğrulayın.")

    horizontal_curves = _extract_botas_some_table(texts, filename, min_kp, max_kp)
    if not horizontal_curves:
        points = _extract_plan_polyline_fallback(msp, points)

    return ParsedSheet(
        filename=filename,
        file_type="cad",
        parser_mode="cad_botas_profile",
        points=points,
        wt_segments=wt_segments,
        class_zones=class_zones,
        features=features,
        water_sources=water_sources,
        horizontal_curves=horizontal_curves,
        od_mm=od_mm,
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
        confidence=0.95,
        warnings=warnings,
    )


def _parse_generic_dxf(texts: list[tuple[str, float, float, str]], msp, filename: str) -> ParsedSheet:
    """Fallback generic CAD parser for arbitrary DXF plan-profile drawings."""
    kp_anchors: list[tuple[float, float]] = []
    for _, x, _, t in texts:
        kp = parse_kp_to_m(t)
        if kp is not None:
            kp_anchors.append((x, kp))

    # Check longest LWPOLYLINE / POLYLINE for profile curve
    best_poly: list[tuple[float, float]] = []
    for e in msp:
        if e.dxftype() == "LWPOLYLINE":
            pts = [(float(p[0]), float(p[1])) for p in e.get_points("xy")]
            if len(pts) > len(best_poly):
                best_poly = pts
        elif e.dxftype() == "POLYLINE":
            pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in e.vertices]
            if len(pts) > len(best_poly):
                best_poly = pts

    points: list[ElevationPoint] = []
    warnings: list[str] = []

    if len(best_poly) >= 2:
        if len(kp_anchors) >= 2:
            map_x = _x_to_kp_mapper(kp_anchors)
            for x, y in sorted(best_poly, key=lambda p: p[0]):
                points.append(
                    ElevationPoint(
                        kp_m=round(map_x(x), 2),
                        ground_elev_m=round(y, 3),
                        source_file=filename,
                        confidence=0.72,
                    )
                )
        else:
            sorted_poly = sorted(best_poly, key=lambda p: p[0])
            x0 = sorted_poly[0][0]
            for x, y in sorted_poly:
                points.append(
                    ElevationPoint(
                        kp_m=round(x - x0, 2),
                        ground_elev_m=round(y, 3),
                        source_file=filename,
                        confidence=0.55,
                    )
                )
            warnings.append(f"{filename}: KP etiketleri bulunamadı; DXF X koordinatı metre kabul edildi.")
    else:
        warnings.append(f"{filename}: Profil polyline veya kot bandı tespit edilemedi.")

    features: list[SpecialFeature] = []
    wt_segments: list[WallThicknessSegment] = []
    if points:
        min_kp, max_kp = points[0].kp_m, points[-1].kp_m
        map_x = _x_to_kp_mapper(kp_anchors) if len(kp_anchors) >= 2 else (lambda x: x)
        for _, x, _, t in texts:
            if not wt_segments:
                m = WT_PATTERN.search(t)
                if m:
                    val = parse_number(m.group(1))
                    if val and 2.0 <= val <= 60.0:
                        wt_segments.append(
                            WallThicknessSegment(
                                start_kp_m=min_kp,
                                end_kp_m=max_kp,
                                wall_thickness_mm=val,
                                confidence=0.7,
                            )
                        )
                        continue
            cls_info = classify_feature_text(t)
            if cls_info:
                ftype, force_split, forbid_header = cls_info
                kp_m = max(min_kp, min(max_kp, map_x(x)))
                features.append(
                    SpecialFeature(
                        kp_start_m=round(kp_m, 1),
                        kp_end_m=round(kp_m, 1),
                        feature_type=ftype,
                        name=t[:60],
                        force_split=force_split,
                        forbid_header=forbid_header,
                        confidence=0.65,
                    )
                )

    return ParsedSheet(
        filename=filename,
        file_type="cad",
        parser_mode="cad_generic_fallback",
        points=points,
        wt_segments=wt_segments,
        features=features,
        confidence=0.72 if points else 0.2,
        warnings=warnings,
    )


def parse_cad_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse a .DWG or .DXF plan-profile CAD sheet completely offline."""
    path = Path(file_path)
    filename = original_name or path.name
    ext = path.suffix.lower()

    if ext not in (".dwg", ".dxf"):
        raise ValueError(f"Desteklenmeyen CAD uzantısı: {ext}")

    try:
        if ext == ".dwg":
            with tempfile.TemporaryDirectory() as tmp:
                tmp_dir = Path(tmp)
                try:
                    dxf_path = _convert_dwg_to_dxf(path, tmp_dir, minimal=False)
                    doc = _read_dxf_document(dxf_path)
                except (RuntimeError, ezdxf.DXFError, ValueError):
                    if not find_dwg2dxf_binary():
                        raise
                    dxf_path = _convert_dwg_to_dxf(path, tmp_dir, minimal=True)
                    doc = _read_dxf_document(dxf_path)
        else:
            doc = _read_dxf_document(path)
    except (ezdxf.DXFError, OSError, ValueError) as exc:
        raise ValueError(f"CAD dosyası okunamadı ({filename}): {exc}") from exc

    msp = doc.modelspace()
    texts = _extract_texts(msp)

    botas_sheet = _parse_botas_profile_bands(texts, msp, filename)
    if botas_sheet is not None:
        return botas_sheet

    return _parse_generic_dxf(texts, msp, filename)
