from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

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
    INCH_TO_MM,
    KP_PATTERN,
    LABELED_WT_PATTERN,
    OD_PATTERN,
    SMYS_PATTERN,
    WT_PATTERN,
    ParsedSheet,
    classify_feature_text,
    deduplicate_features,
    extract_od_mm_from_lines,
    infer_smys_from_grade,
    is_interdistance_or_depth_band,
    normalize_turkish_mojibake,
    parse_kp_to_m,
    parse_number,
)


_TURKISH_LAYER_TRANS = str.maketrans("İıŞşĞğÜüÖöÇç", "IISSGGUUOOCC")


def _norm_layer(layer: str) -> str:
    """Normalize CAD layer name to uppercase ASCII for resilient Turkish matching."""
    return (layer or "").translate(_TURKISH_LAYER_TRANS).upper().strip()


_SKIP_SURVEY_CLOUD_LAYERS = {
    "Y_KOT_NOKTASI",
    "NKOT",
    "N_TAKEOMETRI",
    "UCGEN_MODEL",
    "EGRI_1M",
    "EGRI_2M",
}

_EXCLUDE_ELEV_LAYER_KEYWORDS = (
    "ARAMESAFE",
    "ARA_MESAFE",
    "YATAY_ARA",
    "EGIK_ARA",
    "EÐIK_ARA",
    "DERINLIK",
    "BORU_ALT_KOT",
    "KAZI_DERINLIGI",
)

_NON_FEATURE_LAYER_KEYWORDS = (
    "ANTET",
    "REFERANS_DOK",
    "LEJANT",
    "LEJ_",
    "KAZISINIFI",
    "KAPAK",
    "GECIS_HAKKI_TABLO",
    "PAFTA_SIYAH",
)

_EXPLICIT_KP_LAYERS = {
    "PR_ENK_KM",
    "PRF KILOMETRE",
    "PRF_KILOMETRE",
    "MVS_PROFIL_KM",
    "BKF2_GUZ_KMYAZI",
}
_EXPLICIT_GROUND_LAYERS = {
    "PR_ENK_Z",
    "PRF ARAZI KOTU",
    "PRF_ARAZI_KOTU",
    "ARAZI_KOT",
    "ARAZI_KOTU",
    "ZEMIN_KOT",
    "ZEMIN_KOTU",
}
_EXPLICIT_PIPE_LAYERS = {
    "PR_BORU_UST",
    "PLATFORM_KOT",
    "PRF KIRMIZI KOT",
    "PRF_KIRMIZI_KOT",
    "BORU_USTU",
    "BORU_KOTU",
    "BORU_UST_KOT",
    "KIRMIZI_KOT",
}
_MIXED_PROFILE_LAYERS = {
    "PR_YAZ",
    "BOY_YAZI",
    "PROFIL YAZI",
    "PROFIL_YAZI",
    "PRF_YAZI",
}


def _extract_od_from_texts(texts: list[tuple[str, float, float, str]]) -> float | None:
    """Extract main pipeline OD (mm) from explicit mm strings or nominal inch annotations."""
    return extract_od_mm_from_lines([t for _, _, _, t in texts])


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
        "timeout": 300,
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
            f"DWG->DXF dönüşümü zaman aşımına uğradı ({dwg_path.name}, >300 sn)."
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


def _sanitize_dxf_zero_handles(dxf_path: Path) -> Path:
    """Replace invalid handle '0' (group code 5 or 105) produced by dwg2dxf so ezdxf can load the file."""
    raw_lines = dxf_path.read_text(encoding="latin-1", errors="replace").splitlines()
    next_handle = 0xF000000
    changed = False
    for i in range(0, len(raw_lines) - 1, 2):
        code = raw_lines[i].strip()
        if code in ("5", "105") and raw_lines[i + 1].strip() == "0":
            raw_lines[i + 1] = f"{next_handle:X}"
            next_handle += 1
            changed = True
    if not changed:
        return dxf_path
    sanitized = dxf_path.with_name(f"{dxf_path.stem}.sanitized.dxf")
    sanitized.write_text("\n".join(raw_lines) + "\n", encoding="latin-1")
    return sanitized


def _read_dxf_document(dxf_path: Path):
    """Read DXF with normal loader first and fall back to ezdxf.recover and zero-handle sanitization."""
    try:
        return ezdxf.readfile(str(dxf_path))
    except (ezdxf.DXFError, ValueError) as exc:
        try:
            doc, _ = recover.readfile(str(dxf_path))
            return doc
        except (ezdxf.DXFError, ValueError) as rec_exc:
            if "Invalid handle 0" in str(exc) or "Invalid handle 0" in str(rec_exc):
                sanitized_path = _sanitize_dxf_zero_handles(dxf_path)
                if sanitized_path != dxf_path:
                    try:
                        return ezdxf.readfile(str(sanitized_path))
                    except (ezdxf.DXFError, ValueError):
                        doc, _ = recover.readfile(str(sanitized_path))
                        return doc
            raise


def _extract_texts(msp) -> list[tuple[str, float, float, str]]:
    items: list[tuple[str, float, float, str]] = []
    for e in msp:
        etype = e.dxftype()
        if etype in ("TEXT", "MTEXT"):
            layer = e.dxf.layer
            if _norm_layer(layer) in _SKIP_SURVEY_CLOUD_LAYERS:
                continue
            if etype == "TEXT":
                txt = (e.dxf.text or "").strip()
            else:
                txt = e.plain_text().strip().replace("\n", " ")
            if txt:
                items.append((layer, float(e.dxf.insert.x), float(e.dxf.insert.y), txt))
        elif etype == "INSERT":
            if _norm_layer(getattr(e.dxf, "layer", "")) in _SKIP_SURVEY_CLOUD_LAYERS:
                continue
            for att in getattr(e, "attribs", []):
                if _norm_layer(att.dxf.layer) in _SKIP_SURVEY_CLOUD_LAYERS:
                    continue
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


def _is_some_table_layer(layer: str) -> bool:
    nl = _norm_layer(layer)
    if nl in {"TABLO_SOME_TABLOSU", "BOY_SOME_TABLO_YAZI", "KM_TABSOM", "SOME_TABLO"}:
        return True
    return "SOME" in nl and ("TABLO" in nl or "TABSOM" in nl or "YAZI" in nl)


def _extract_botas_some_table(
    texts: list[tuple[str, float, float, str]],
    filename: str,
    min_kp: float,
    max_kp: float,
) -> list[HorizontalCurve]:
    """Parse TABLO_SOME_TABLOSU / BOY_SOME_TABLO_YAZI / KM_TABSOM or mixed/layer-0 SOME blocks from BOTAŞ CAD sheets."""
    row_keys = {"A", "R", "T", "L", "D", "B", "TO", "TF", "Y", "X"}

    def _parse_some_rows(some_txt: list[tuple[float, float, str]]) -> list[HorizontalCurve]:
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

        curves: list[HorizontalCurve] = []
        idx = 0
        while idx < len(rows):
            _, header_items = rows[idx]
            hdr_label = header_items[0][1].strip().upper() if header_items else ""
            if hdr_label not in {"SOME", "IP"} or len(header_items) < 2:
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
            while sub_idx < len(rows) and sub_idx <= idx + 16:
                _, row_items = rows[sub_idx]
                if not row_items:
                    sub_idx += 1
                    continue
                label = row_items[0][1].strip().upper()
                if label in {"SOME", "IP"}:
                    break
                if label not in row_keys:
                    sub_idx += 1
                    continue
                for vx, vtxt in row_items[1:]:
                    # Support both centered columns (BTE_SLF_01) and right-aligned columns (00_04)
                    nearest_k = min(range(len(cols)), key=lambda k: abs(vx - cols[k][0]))
                    if abs(vx - cols[nearest_k][0]) <= 0.42 * dx:
                        assigned_k = nearest_k
                    else:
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
                if (
                    easting is not None
                    and northing is not None
                    and easting > 1_500_000.0
                    and northing < 1_000_000.0
                ):
                    easting, northing = northing, easting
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

                arc_val = parse_number(d.get("L") or d.get("D") or "") or 0.0
                curves.append(
                    HorizontalCurve(
                        some_no=some_no,
                        kp_m=round(kp_m, 3),
                        to_kp_m=round(to_kp, 3) if to_kp is not None else None,
                        tf_kp_m=round(tf_kp, 3) if tf_kp is not None else None,
                        radius_m=parse_number(d.get("R", "")) or 0.0,
                        angle_grad=parse_number(d.get("A", "")) or 0.0,
                        tangent_m=parse_number(d.get("T", "")) or 0.0,
                        arc_length_m=arc_val,
                        bisectrix_m=parse_number(d.get("B", "")) or 0.0,
                        easting_m=easting,
                        northing_m=northing,
                        source_file=filename,
                    )
                )
            idx = sub_idx
        return curves

    layer_txt = [(x, y, t) for layer, x, y, t in texts if _is_some_table_layer(layer)]
    curves = _parse_some_rows(layer_txt)
    if curves:
        return curves

    # Fallback 1: collect texts on the same layer as each 'SOME'/'IP' header anchor (e.g. TMK-KGZ-0001 layer '0')
    anchors = [
        (layer, x, y)
        for layer, x, y, t in texts
        if t.strip().upper() in {"SOME", "IP"}
    ]
    seen_xy: set[tuple[float, float, str]] = set()
    same_layer_txt: list[tuple[float, float, str]] = []
    for a_layer, hx, hy in anchors:
        a_norm = _norm_layer(a_layer)
        for layer, x, y, t in texts:
            if _norm_layer(layer) != a_norm:
                continue
            if hx - 80.0 <= x <= hx + 4000.0 and hy - 500.0 <= y <= hy + 40.0:
                key = (round(x, 3), round(y, 3), t)
                if key not in seen_xy:
                    seen_xy.add(key)
                    same_layer_txt.append((x, y, t))
    curves = _parse_some_rows(same_layer_txt)
    if curves:
        return curves

    # Fallback 2: collect mixed SOME-layer + layer '0' texts near header anchors (e.g. TMK-KGZ-0002 KM_TABSOM + '0')
    seen_xy.clear()
    mixed_txt: list[tuple[float, float, str]] = []
    for a_layer, hx, hy in anchors:
        a_norm = _norm_layer(a_layer)
        for layer, x, y, t in texts:
            nl = _norm_layer(layer)
            if nl != a_norm and nl != "0" and not _is_some_table_layer(layer):
                continue
            if hx - 80.0 <= x <= hx + 2000.0 and hy - 500.0 <= y <= hy + 40.0:
                key = (round(x, 3), round(y, 3), t)
                if key not in seen_xy:
                    seen_xy.add(key)
                    mixed_txt.append((x, y, t))
    return _parse_some_rows(mixed_txt)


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


def _cluster_by_y(
    items: list[tuple[float, float, object]], tol_y: float = 8.0
) -> list[tuple[float, list[tuple[float, float, object]]]]:
    """Cluster (x, y, payload) tuples into horizontal Y bands."""
    bands: list[tuple[float, list[tuple[float, float, object]]]] = []
    for x, y, val in sorted(items, key=lambda it: it[1]):
        placed = False
        for idx, (band_y, bucket) in enumerate(bands):
            if abs(y - band_y) <= tol_y:
                bucket.append((x, y, val))
                # Update running mean Y to handle slight text baseline drift across long strips
                bands[idx] = (sum(b[1] for b in bucket) / len(bucket), bucket)
                placed = True
                break
        if not placed:
            bands.append((y, [(x, y, val)]))
    return bands


def _split_kp_band_into_strips(
    band_y: float, items: list[tuple[float, float, float]]
) -> list[tuple[float, list[tuple[float, float]]]]:
    """Split a horizontal KP band into separate sheets when large X-gaps or KP resets occur."""
    ordered = sorted(items, key=lambda it: it[0])
    if len(ordered) < 2:
        return []
    dxs = sorted(ordered[i + 1][0] - ordered[i][0] for i in range(len(ordered) - 1) if ordered[i + 1][0] > ordered[i][0] + 1.0)
    median_dx = dxs[len(dxs) // 2] if dxs else 40.0
    gap_thresh = max(300.0, 8.0 * median_dx)

    strips: list[list[tuple[float, float]]] = [[(ordered[0][0], ordered[0][2])]]
    prev_x, _, prev_kp = ordered[0]
    for x, _, kp in ordered[1:]:
        if (x - prev_x) > gap_thresh or kp < prev_kp - 50.0:
            strips.append([(x, kp)])
        else:
            strips[-1].append((x, kp))
        prev_x, prev_kp = x, kp

    return [(band_y, st) for st in strips if len(st) >= 2]


def _dedupe_overlapping_kp_strips(
    tagged_strips: list[tuple[bool, float, list[tuple[float, float]]]],
    all_elev_bands: list[tuple[str, float, float, float, list[tuple[float, float]], list[float]]],
    texts: list[tuple[str, float, float, str]] | None = None,
) -> list[tuple[float, list[tuple[float, float]]]]:
    """Deduplicate dual KP bands belonging to the same sheet, preferring EĞİK MESAFE over YATAY MESAFE."""
    if len(tagged_strips) <= 1:
        return [(y_kp, kps) for _, y_kp, kps in tagged_strips]

    def _bounds(kps: list[tuple[float, float]]) -> tuple[float, float, float, float]:
        xs = [x for x, _ in kps]
        ks = [k for _, k in kps]
        return (min(xs), max(xs), min(ks), max(ks))

    has_y_coords = any(s[1] != 0.0 for s in tagged_strips)

    def _priority(strip: tuple[bool, float, list[tuple[float, float]]]) -> tuple[int, int, int]:
        is_mixed, y_kp, kps = strip
        sx0, sx1, _, _ = _bounds(kps)
        egik_score = 0
        if texts and has_y_coords:
            lbl_txt = " ".join(
                t.replace("İ", "I").replace("ı", "I").upper()
                for _, lx, ly, t in texts
                if lx < sx0 + 180.0 and abs(ly - y_kp) <= 22.0
            )
            has_egik = (
                any(k in lbl_txt for k in ("EĞİK", "EGIK", "EÐIK", "SLOPE", "BORU BOYU"))
                and "ARA" not in lbl_txt
            )
            if has_egik:
                egik_score = 1
            elif "YATAY" in lbl_txt:
                egik_score = -1
        has_explicit_elev = any(
            role in {"ground", "pipe"} and bx1 >= sx0 - 50.0 and bx0 <= sx1 + 50.0
            for role, _, bx0, bx1, _, _ in all_elev_bands
        )
        # Prefer EĞİK MESAFE first, then explicit KP row when explicit elev layers exist
        role_score = 1 if (has_explicit_elev and not is_mixed) or (not has_explicit_elev and is_mixed) else 0
        return (egik_score, role_score, len(kps))

    kept: list[tuple[bool, float, list[tuple[float, float]]]] = []
    # Process higher-priority strips first so duplicate grid KP rows are cleanly dropped
    for cand in sorted(tagged_strips, key=_priority, reverse=True):
        _, cy, ckps = cand
        cx0, cx1, ck0, ck1 = _bounds(ckps)
        is_dup = False
        for _, ky, kkps in kept:
            if abs(cy - ky) > 600.0:
                continue
            kx0, kx1, kk0, kk1 = _bounds(kkps)
            ov_x = max(0.0, min(cx1, kx1) - max(cx0, kx0))
            ov_k = max(0.0, min(ck1, kk1) - max(ck0, kk0))
            min_span_x = max(1e-6, min(cx1 - cx0, kx1 - kx0))
            min_span_k = max(1e-6, min(ck1 - ck0, kk1 - kk0))
            if ov_x >= 0.5 * min_span_x and ov_k >= 0.5 * min_span_k:
                is_dup = True
                break
        if not is_dup:
            kept.append(cand)

    return [(y_kp, kps) for _, y_kp, kps in sorted(kept, key=lambda s: _bounds(s[2])[2])]


def _extract_strips_for_layout(
    texts: list[tuple[str, float, float, str]], filename: str
) -> tuple[list[ElevationPoint], list[tuple[float, float, float, object]]]:
    """Extract profile points and strip mappers (y_kp, x_min, x_max, map_x) within one CAD layout space."""
    explicit_kp_layers = _EXPLICIT_KP_LAYERS - {"BKF2_GUZ_KMYAZI"}

    def collect_kp_strips(allowed_layers: set[str], is_mixed: bool) -> list[tuple[bool, float, list[tuple[float, float]]]]:
        kp_raw: list[tuple[float, float, object]] = []
        for layer, x, y, t in texts:
            nl = _norm_layer(layer)
            if nl not in allowed_layers:
                continue
            if len(KP_PATTERN.findall(t)) != 1:
                continue
            kp = parse_kp_to_m(t)
            if kp is not None:
                kp_raw.append((x, y, kp))
        out: list[tuple[bool, float, list[tuple[float, float]]]] = []
        for band_y, bucket in _cluster_by_y(kp_raw, tol_y=8.0):
            if len(bucket) < 3:
                continue
            for sy, st in _split_kp_band_into_strips(band_y, bucket):  # type: ignore[arg-type]
                out.append((is_mixed, sy, st))
        return out

    tagged_strips = collect_kp_strips(_MIXED_PROFILE_LAYERS, True) + collect_kp_strips(explicit_kp_layers, False)
    if not tagged_strips:
        # Fallback if sheet places profile KPs strictly on BKF2_GUZ_KMYAZI or explicit KP + fewer than 3 per band
        kp_fallback: list[tuple[float, float]] = []
        for layer, x, _, t in texts:
            nl = _norm_layer(layer)
            if nl in _EXPLICIT_KP_LAYERS and len(KP_PATTERN.findall(t)) == 1:
                kp = parse_kp_to_m(t)
                if kp is not None:
                    kp_fallback.append((x, kp))
        if len(kp_fallback) >= 2:
            tagged_strips = [(False, 0.0, sorted(kp_fallback, key=lambda p: p[0]))]

    if not tagged_strips:
        return ([], [])

    # Collect numeric elevation candidates grouped by (role, band_y)
    # role: "ground" | "pipe" | "mixed"
    role_raw: dict[str, list[tuple[float, float, object]]] = {"ground": [], "pipe": [], "mixed": []}
    for layer, x, y, t in texts:
        nl = _norm_layer(layer)
        if any(kw in nl for kw in _EXCLUDE_ELEV_LAYER_KEYWORDS):
            continue
        if nl in _EXPLICIT_GROUND_LAYERS:
            role = "ground"
        elif nl in _EXPLICIT_PIPE_LAYERS:
            role = "pipe"
        elif nl in _MIXED_PROFILE_LAYERS:
            role = "mixed"
        else:
            continue
        if "+" in t or KP_PATTERN.search(t):
            continue
        val = parse_number(t)
        if val is not None and -150.0 <= val <= 4200.0:
            role_raw[role].append((x, y, val))

    # Build elevation band records: (role, band_y, x_min, x_max, [(x, val), ...], vals)
    all_elev_bands: list[tuple[str, float, float, float, list[tuple[float, float]], list[float]]] = []
    for role, items in role_raw.items():
        for band_y, bucket in _cluster_by_y(items, tol_y=8.0):
            if len(bucket) < 2:
                continue
            pts_xy = [(x, float(v)) for x, _, v in bucket]  # type: ignore[arg-type]
            vals = [v for _, v in pts_xy]
            if is_interdistance_or_depth_band(vals):
                continue
            xs = [x for x, _ in pts_xy]
            all_elev_bands.append((role, band_y, min(xs), max(xs), pts_xy, vals))

    if not all_elev_bands:
        return ([], [])

    strips = _dedupe_overlapping_kp_strips(tagged_strips, all_elev_bands, texts=texts)

    # Assign each elevation band exclusively to the closest X-overlapping KP strip
    strip_elevs: list[list[tuple[str, float, list[tuple[float, float]], list[float]]]] = [[] for _ in strips]
    strip_bounds = [
        (y_kp, min(x for x, _ in kps), max(x for x, _ in kps))
        for y_kp, kps in strips
    ]
    use_y_dist = len(strips) > 1 or any(y_kp != 0.0 for y_kp, _ in strips)

    for role, band_y, bx0, bx1, pts_xy, vals in all_elev_bands:
        best_s = None
        best_dist = float("inf")
        for s_idx, (y_kp, sx0, sx1) in enumerate(strip_bounds):
            if role == "mixed" and use_y_dist and abs(band_y - y_kp) <= 4.0:
                continue
            if bx1 < sx0 - 50.0 or bx0 > sx1 + 50.0:
                continue
            dy = abs(band_y - y_kp) if use_y_dist else 0.0
            if use_y_dist and dy > 1500.0:
                continue
            if dy < best_dist:
                best_dist = dy
                best_s = s_idx
        if best_s is not None:
            strip_elevs[best_s].append((role, band_y, pts_xy, vals))

    all_points: list[ElevationPoint] = []
    strip_mappers: list[tuple[float, float, float, object]] = []

    for s_idx, (y_kp, kp_band) in enumerate(strips):
        kp_sorted = sorted(kp_band, key=lambda p: p[0])
        xs_kp = [x for x, _ in kp_sorted]
        dxs = sorted(xs_kp[i + 1] - xs_kp[i] for i in range(len(xs_kp) - 1) if xs_kp[i + 1] > xs_kp[i] + 0.5)
        median_dx = dxs[len(dxs) // 2] if dxs else 40.0
        tol_x = max(4.0, min(40.0, median_dx * 0.45))

        cand_bands = strip_elevs[s_idx]
        if not cand_bands:
            continue

        # Exclude shallow depth/interdistance bands (< 35 m) when strip clearly has terrain > 40 m
        has_elevated = any(sorted(vals)[len(vals) // 2] > 40.0 for _, _, _, vals in cand_bands)
        if has_elevated:
            cand_bands = [
                b for b in cand_bands if not (min(b[3]) >= 0.0 and max(b[3]) <= 35.0)
            ]
        if not cand_bands:
            continue

        ground_cands = [b for b in cand_bands if b[0] == "ground"]
        pipe_cands = [b for b in cand_bands if b[0] == "pipe"]
        mixed_cands = [b for b in cand_bands if b[0] == "mixed"]

        ground_pts: list[tuple[float, float]] = []
        pipe_pts: list[tuple[float, float]] = []

        if ground_cands or pipe_cands:
            if ground_cands:
                ground_pts = max(ground_cands, key=lambda b: len(b[2]))[2]
            if pipe_cands:
                pipe_pts = max(pipe_cands, key=lambda b: len(b[2]))[2]
        elif mixed_cands:
            # Score bands by how many KP stations they match within tol_x
            scored_mixed: list[tuple[int, float, list[tuple[float, float]]]] = []
            for _, _, pts_xy, vals in mixed_cands:
                matched_cnt = sum(
                    1 for xk, _ in kp_sorted if any(abs(xe - xk) <= tol_x for xe, _ in pts_xy)
                )
                if matched_cnt >= 2:
                    avg_v = sum(vals) / len(vals)
                    scored_mixed.append((matched_cnt, avg_v, pts_xy))
            if not scored_mixed:
                continue
            scored_mixed.sort(key=lambda it: it[1])
            if len(scored_mixed) >= 2:
                # Pick highest-matched pair whose averages stay within buried-pipe cover difference (~25 m)
                best_pair = None
                for i in range(len(scored_mixed)):
                    for j in range(i + 1, len(scored_mixed)):
                        low_b, high_b = scored_mixed[i], scored_mixed[j]
                        if abs(high_b[1] - low_b[1]) <= 25.0:
                            score = (high_b[0] + low_b[0], -abs(high_b[1] - low_b[1]))
                            if best_pair is None or score > best_pair[0]:
                                best_pair = (score, high_b[2], low_b[2])
                if best_pair is not None:
                    ground_pts = best_pair[1]
                    pipe_pts = best_pair[2]
                else:
                    ground_pts = max(scored_mixed, key=lambda it: (it[0], it[1]))[2]
            else:
                ground_pts = scored_mixed[0][2]

        if not ground_pts and not pipe_pts:
            continue

        def match_val(pts_list: list[tuple[float, float]], target_x: float) -> float | None:
            if not pts_list:
                return None
            best = min(pts_list, key=lambda kv: abs(kv[0] - target_x))
            return best[1] if abs(best[0] - target_x) <= tol_x else None

        strip_pts: list[ElevationPoint] = []
        for xk, kp_val in kp_sorted:
            g_val = match_val(ground_pts, xk)
            p_val = match_val(pipe_pts, xk)
            if g_val is None and p_val is None:
                continue
            strip_pts.append(
                ElevationPoint(
                    kp_m=round(kp_val, 3),
                    ground_elev_m=round(g_val if g_val is not None else p_val, 3),
                    pipe_elev_m=round(p_val, 3) if p_val is not None else None,
                    source_file=filename,
                    confidence=0.98,
                )
            )
        if len(strip_pts) >= 2:
            all_points.extend(strip_pts)
            strip_mappers.append((y_kp, xs_kp[0], xs_kp[-1], _x_to_kp_mapper(kp_sorted)))

    return (all_points, strip_mappers)


def _map_x_across_strips(
    x: float,
    y: float,
    layout_mappers: list[tuple[float, float, float, object]],
    global_min_kp: float,
    global_max_kp: float,
) -> float:
    """Map an annotation (x, y) to KP using the nearest strip mapper within that layout space."""
    if len(layout_mappers) == 1:
        kp = layout_mappers[0][3](x)  # type: ignore[operator]
        return max(global_min_kp, min(global_max_kp, kp))

    def strip_dist(m: tuple[float, float, float, object]) -> tuple[float, float]:
        y_kp, x0, x1, _ = m
        dx_out = 0.0 if x0 - 60.0 <= x <= x1 + 60.0 else min(abs(x - x0), abs(x - x1))
        return (dx_out, abs(y - y_kp))

    best = min(layout_mappers, key=strip_dist)
    kp = best[3](x)  # type: ignore[operator]
    return max(global_min_kp, min(global_max_kp, kp))


_PROTECTION_CODE_RE = re.compile(r"^(CCW|LCW|CS|HDD|CASING)$", re.IGNORECASE)


def _extract_protection_entries(space_texts: list[tuple[str, float, float, str]]) -> list[dict]:
    """Pair crossing protection codes (CCW, LCW, CS, HDD, CASING) with their lengths on PR_OZEL_GECIS layers."""
    codes: list[tuple[float, float, str]] = []
    lengths: list[tuple[float, float, float]] = []

    for layer, x, y, t in space_texts:
        nl = _norm_layer(layer)
        if ("OZEL_GECIS" not in nl and "OZELGECIS" not in nl) or "ADI" in nl:
            continue
        txt = t.strip()
        m_code = _PROTECTION_CODE_RE.match(txt)
        if m_code:
            codes.append((x, y, m_code.group(1).upper()))
            continue
        m_len = re.fullmatch(r"(\d+(?:[.,]\d+)?)", txt)
        if m_len:
            try:
                val = float(m_len.group(1).replace(",", "."))
                if 3.0 <= val <= 500.0:
                    lengths.append((x, y, val))
            except ValueError:
                pass

    used_len_idx: set[int] = set()
    entries: list[dict] = []
    for cx, cy, code in sorted(codes, key=lambda c: c[0]):
        best_idx = None
        best_score = float("inf")
        for idx, (lx, ly, _val) in enumerate(lengths):
            if idx in used_len_idx:
                continue
            dx = abs(lx - cx)
            dy = ly - cy
            if dx <= 14.0 and -10.0 <= dy <= 45.0:
                score = dx + (0.25 * abs(dy) if dy >= 0 else 10.0 + abs(dy))
                if score < best_score:
                    best_score = score
                    best_idx = idx
        length_m = None
        if best_idx is not None:
            used_len_idx.add(best_idx)
            length_m = round(lengths[best_idx][2], 2)
        entries.append({"x": cx, "y": cy, "code": code, "length_m": length_m})
    return entries


def _match_protection_entry(
    ftype: str,
    x: float,
    entries: list[dict],
    used_indices: set[int],
) -> dict | None:
    """Find nearest compatible protection entry along CAD X within +-30 units."""
    preferred: dict[str, set[str]] = {
        "wet_stream": {"CCW", "LCW", "HDD"},
        "dry_stream": {"LCW", "CCW"},
        "road": {"CS", "CASING"},
        "highway": {"CS", "CASING"},
        "railway": {"CASING", "CS"},
        "hdd": {"HDD"},
    }
    pref_codes = preferred.get(ftype, set())
    best_idx = None
    best_score = float("inf")
    for idx, entry in enumerate(entries):
        if idx in used_indices:
            continue
        dx = abs(entry["x"] - x)
        if dx > 30.0:
            continue
        compat_penalty = 0.0 if entry["code"] in pref_codes else 25.0
        score = compat_penalty + dx
        if score < best_score:
            best_score = score
            best_idx = idx
    if best_idx is None:
        return None
    used_indices.add(best_idx)
    return entries[best_idx]


def _parse_botas_profile_bands(
    layout_spaces: list[tuple[str, object, list[tuple[str, float, float, str]]]],
    msp,
    filename: str,
) -> ParsedSheet | None:
    """Parse standard & multi-template BOTAŞ plan-profile CAD sheets across ModelSpace & PaperSpace."""
    all_points: list[ElevationPoint] = []
    space_mappers: list[tuple[list[tuple[str, float, float, str]], list[tuple[float, float, float, object]]]] = []
    all_texts: list[tuple[str, float, float, str]] = []

    for _space_name, _layout_obj, space_texts in layout_spaces:
        all_texts.extend(space_texts)
        pts, mappers = _extract_strips_for_layout(space_texts, filename)
        if pts and mappers:
            all_points.extend(pts)
            space_mappers.append((space_texts, mappers))

    if len(all_points) < 2:
        return None

    # Deduplicate overlapping points within 0.5 m, preferring points that also carry pipe_elev_m
    all_points.sort(key=lambda p: (p.kp_m, -(1 if p.pipe_elev_m is not None else 0), -p.confidence))
    points: list[ElevationPoint] = []
    for pt in all_points:
        if not points or abs(pt.kp_m - points[-1].kp_m) > 0.5:
            points.append(pt)
        elif points[-1].pipe_elev_m is None and pt.pipe_elev_m is not None:
            points[-1] = pt

    if len(points) < 2:
        return None

    min_kp = points[0].kp_m
    max_kp = points[-1].kp_m

    # Extract Wall Thickness segments from CVRL_ETKALINLIĞI, BOY_ET_KALINLIGI, etc.
    wt_points_raw: list[tuple[float, float]] = []
    for space_texts, mappers in space_mappers:
        for layer, x, y, t in space_texts:
            nl = _norm_layer(layer)
            if "ETKALIN" in nl or "ET_KALIN" in nl or "ET KALIN" in nl or "WALL" in nl or nl == "WT":
                m = WT_PATTERN.search(t)
                if m:
                    val = parse_number(m.group(1))
                    if val and 2.0 <= val <= 60.0:
                        kp_w = _map_x_across_strips(x, y, mappers, min_kp, max_kp)
                        wt_points_raw.append((kp_w, val))

    if not wt_points_raw and max_kp > min_kp:
        # Fallback 1: scan horizontally aligned WT values next to 'ET KALINLIĞI' / 'WALL THICKNESS' band labels
        for space_texts, mappers in space_mappers:
            wt_anchors = [
                (x, y)
                for _layer, x, y, t in space_texts
                if any(k in t.upper() for k in ("ET KALINLIĞI", "ET KALINLIGI", "WALL THICKNESS"))
            ]
            for ax, ay in wt_anchors:
                for _layer, x, y, t in space_texts:
                    if abs(y - ay) <= 25.0 and x > ax + 10.0:
                        m = WT_PATTERN.search(t)
                        if m:
                            val = parse_number(m.group(1))
                            if val and 2.0 <= val <= 60.0:
                                kp_w = _map_x_across_strips(x, y, mappers, min_kp, max_kp)
                                wt_points_raw.append((kp_w, val))
        # Fallback 2: explicit labeled WT strings on non-legend profile annotation layers
        if not wt_points_raw:
            for space_texts, mappers in space_mappers:
                for layer, x, y, t in space_texts:
                    nl = _norm_layer(layer)
                    if any(kw in nl for kw in _NON_FEATURE_LAYER_KEYWORDS) or "HATICE" in nl:
                        continue
                    m = LABELED_WT_PATTERN.search(t)
                    if m:
                        val = parse_number(m.group(1))
                        if val and 2.0 <= val <= 60.0:
                            kp_w = _map_x_across_strips(x, y, mappers, min_kp, max_kp)
                            wt_points_raw.append((kp_w, val))

    wt_segments: list[WallThicknessSegment] = []
    if wt_points_raw and max_kp > min_kp:
        wt_points = sorted(wt_points_raw, key=lambda item: item[0])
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

    # Extract special features & water sources (excluding legend / cover / antet layers)
    features: list[SpecialFeature] = []
    water_sources: list[WaterSourcePoint] = []
    class_zones: list[LocationClassZone] = []

    for space_texts, mappers in space_mappers:
        prot_entries = _extract_protection_entries(space_texts)
        used_prot: set[int] = set()
        for layer, x, y, t in space_texts:
            nl = _norm_layer(layer)
            if any(kw in nl for kw in _NON_FEATURE_LAYER_KEYWORDS):
                continue
            cls_info = classify_feature_text(t)
            if cls_info is not None:
                ftype, force_split, forbid_header = cls_info
                kp_m = round(_map_x_across_strips(x, y, mappers, min_kp, max_kp), 1)
                if ftype in {"pig_station", "valve_station"} and (
                    abs(kp_m - min_kp) <= 5.0 or abs(kp_m - max_kp) <= 5.0
                ):
                    t_up = t.upper()
                    if KP_PATTERN.search(t) is None or any(
                        dw in t_up for dw in ("YÖNÜ", "YONU", "YON", "İSTİKAMET", "ISTIKAMET", "TARAF")
                    ):
                        force_split = False
                matched_prot = _match_protection_entry(ftype, x, prot_entries, used_prot)
                prot_code = matched_prot["code"] if matched_prot else ""
                prot_len = matched_prot["length_m"] if matched_prot else None
                half_w = (
                    max(2.0, 0.5 * prot_len)
                    if prot_len is not None
                    else (15.0 if ftype not in {"pig_station", "valve_station"} else 0.0)
                )
                features.append(
                    SpecialFeature(
                        kp_start_m=round(max(min_kp, kp_m - half_w), 1),
                        kp_end_m=round(min(max_kp, kp_m + half_w), 1),
                        feature_type=ftype,
                        name=t.replace("_", " ").strip()[:60],
                        typical_ref=prot_code,
                        protection_type=prot_code,
                        crossing_length_m=prot_len,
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
            if ("SINIF" in nl or "CLASS" in t.upper()) and "TABLO" not in nl:
                m_cls = CLASS_PATTERN.search(t)
                if m_cls:
                    cls_num = int(m_cls.group(1))
                    kp_c = _map_x_across_strips(x, y, mappers, min_kp, max_kp)
                    s_c = round(max(min_kp, kp_c - 100.0), 1)
                    e_c = round(min(max_kp, kp_c + 100.0), 1)
                    if e_c >= s_c:
                        class_zones.append(
                            LocationClassZone(
                                start_kp_m=s_c,
                                end_kp_m=e_c,
                                location_class=cls_num,
                                confidence=0.75,
                            )
                        )

    features = deduplicate_features(features, kp_tol_m=45.0)

    # Extract metadata (OD, SMYS, Grade, Design Pressure) across all Model + PaperSpace texts
    od_mm = _extract_od_from_texts(all_texts)
    smys_mpa = None
    grade_counts: dict[str, int] = {}
    design_p = None

    for _, _, _, raw_t in all_texts:
        t = normalize_turkish_mojibake(raw_t)
        if smys_mpa is None:
            m = SMYS_PATTERN.search(t)
            if m:
                smys_mpa = parse_number(m.group(1))
        for m in GRADE_PATTERN.finditer(t):
            g_norm = re.sub(r"\s+", " ", m.group(1).upper()).strip()
            grade_counts[g_norm] = grade_counts.get(g_norm, 0) + 1
        if design_p is None:
            m = DESIGN_P_PATTERN.search(t)
            if m:
                design_p = parse_number(m.group(1))

    grade = (
        max(grade_counts, key=lambda g: (grade_counts[g], "API" in g, len(g)))
        if grade_counts
        else None
    )
    if smys_mpa is None and grade is not None:
        smys_mpa = infer_smys_from_grade(grade)

    warnings: list[str] = []
    if od_mm is None:
        warnings.append(f"{filename}: Boru dış çapı (OD) CAD paftasında bulunamadı; doğrulama ekranında kontrol edin.")
    if smys_mpa is None:
        warnings.append(f"{filename}: SMYS değeri CAD paftasında bulunamadı; malzeme sınıfını doğrulayın.")

    horizontal_curves = _extract_botas_some_table(all_texts, filename, min_kp, max_kp)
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


def _parse_generic_dxf(
    all_texts: list[tuple[str, float, float, str]], msp, filename: str
) -> ParsedSheet:
    """Fallback generic CAD parser for arbitrary DXF plan-profile drawings."""
    kp_anchors: list[tuple[float, float]] = []
    for layer, x, _, t in all_texts:
        nl = _norm_layer(layer)
        if any(kw in nl for kw in ("KAPAK", "ANTET", "LEJANT")):
            continue
        if len(KP_PATTERN.findall(t)) != 1:
            continue
        kp = parse_kp_to_m(t)
        if kp is not None:
            kp_anchors.append((x, kp))

    # Select longest LWPOLYLINE / POLYLINE whose Y bounds fit realistic elevations (-200..4500 m)
    best_poly: list[tuple[float, float]] = []
    skipped_utm_poly = False
    for e in msp:
        etype = e.dxftype()
        if etype == "LWPOLYLINE":
            pts = [(float(p[0]), float(p[1])) for p in e.get_points("xy")]
        elif etype == "POLYLINE":
            pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in e.vertices]
        else:
            continue
        if len(pts) < 2:
            continue
        ys = [pt[1] for pt in pts]
        if min(ys) < -200.0 or max(ys) > 4500.0:
            skipped_utm_poly = True
            continue
        if len(pts) > len(best_poly):
            best_poly = pts

    points: list[ElevationPoint] = []
    warnings: list[str] = []

    all_txt_upper = " ".join(normalize_turkish_mojibake(t).upper() for _, _, _, t in all_texts)
    has_elev_header = any(
        k in all_txt_upper
        for k in (
            "ZEMİN KOTU",
            "ZEMIN KOTU",
            "BORU ÜSTÜ",
            "BORU USTU",
            "REFERANS YÜKSEKLİK",
            "REFERANS YUKSEKLIK",
            "REFERANS YÜKSEKLİĞİ",
        )
    )
    has_non_profile_markers = any(
        k in all_txt_upper
        for k in (
            "YER KONTROL NOKTALARI",
            "NİRENGİ",
            "NIRENGI",
            "VAZİYET PLANI",
            "VAZIYET PLANI",
            "KAPAK PAFTASI",
        )
    )
    is_non_profile_sheet = (
        len(kp_anchors) < 2
        and not has_elev_header
        and (
            has_non_profile_markers
            or (bool(best_poly) and min(pt[1] for pt in best_poly) > 2000.0 and not re.search(r"\bKOT\b", all_txt_upper))
        )
    )

    if is_non_profile_sheet:
        warnings.append(
            f"{filename}: Bu CAD paftası boykesit/profil içermiyor (kapak veya yer kontrol noktası paftası olabilir); atlandı."
        )
    elif len(best_poly) >= 2:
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
        points.sort(key=lambda p: p.kp_m)
    elif skipped_utm_poly:
        warnings.append(
            f"{filename}: Dosyada okunabilir boykesit kot şeridi bulunamadı (yalnızca plan/UTM koordinatları veya şablon içeriyor olabilir)."
        )
    else:
        warnings.append(f"{filename}: Profil polyline veya kot bandı tespit edilemedi.")

    features: list[SpecialFeature] = []
    wt_segments: list[WallThicknessSegment] = []
    od_mm = _extract_od_from_texts(all_texts)
    smys_mpa = None
    grade = None
    design_p = None
    for _, _, _, t in all_texts:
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
    if smys_mpa is None and grade is not None:
        smys_mpa = infer_smys_from_grade(grade)

    if points:
        min_kp, max_kp = points[0].kp_m, points[-1].kp_m
        map_x = _x_to_kp_mapper(kp_anchors) if len(kp_anchors) >= 2 else (lambda x: x)
        if max_kp > min_kp:
            # Prefer explicitly labeled WT ("et kalınlığı = 8.7 mm") before bare "<n> mm"
            wt_val = None
            for _, _, _, t in all_texts:
                m_lbl = LABELED_WT_PATTERN.search(t)
                if m_lbl:
                    cand = parse_number(m_lbl.group(1))
                    if cand and 2.0 <= cand <= 60.0:
                        wt_val = cand
                        break
            if wt_val is None:
                for _, _, _, t in all_texts:
                    m_wt = WT_PATTERN.search(t)
                    if m_wt:
                        cand = parse_number(m_wt.group(1))
                        if cand and 2.0 <= cand <= 60.0:
                            wt_val = cand
                            break
            if wt_val is not None:
                wt_segments.append(
                    WallThicknessSegment(
                        start_kp_m=min_kp,
                        end_kp_m=max_kp,
                        wall_thickness_mm=wt_val,
                        confidence=0.7,
                    )
                )

        for layer, x, _, t in all_texts:
            nl = _norm_layer(layer)
            if any(kw in nl for kw in _NON_FEATURE_LAYER_KEYWORDS):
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
        od_mm=od_mm,
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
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
    layout_spaces: list[tuple[str, object, list[tuple[str, float, float, str]]]] = [
        ("Model", msp, _extract_texts(msp))
    ]
    for layout in doc.layouts:
        if layout.name.lower() != "model":
            lt = _extract_texts(layout)
            if lt:
                layout_spaces.append((layout.name, layout, lt))

    botas_sheet = _parse_botas_profile_bands(layout_spaces, msp, filename)
    if botas_sheet is not None:
        return botas_sheet

    all_texts = [item for _, _, items in layout_spaces for item in items]
    return _parse_generic_dxf(all_texts, msp, filename)
