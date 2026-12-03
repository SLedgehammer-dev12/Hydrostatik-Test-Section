from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Sequence

import numpy as np
from PIL import Image

from section_engine.domain.models import (
    ElevationPoint,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
)

from .common import (
    KP_PATTERN,
    OcrToken,
    ParsedSheet,
    classify_feature_text,
    extract_od_mm_from_text,
    infer_smys_from_grade,
    parse_kp_to_m,
    parse_number,
    DESIGN_P_PATTERN,
    GRADE_PATTERN,
    SMYS_PATTERN,
    CLASS_PATTERN,
)
from .image_parser import _dedupe_tokens, ocr_pil_image, tokens_to_lines


_DOMAIN_KEYWORDS = (
    "HIDROSTATIK",
    "HYDROSTATIC",
    "PROFIL",
    "SECTION",
    "HMAX",
    "HMIN",
    "BOTAS",
    "KILOMETRE",
    "BORU",
    "DWG",
    "PLAN",
    "ARAZI",
    "ZEMIN",
    "ET KALIN",
)

_CALLOUT_ELEV_RE = re.compile(
    r"(?i)\b(H(?:s|e|max|min)(?:\s*/\s*H(?:s|e|max|min))?)\s*[:;.]?\s*([0-9][0-9., ]{2,11})"
)
_CALLOUT_LABEL_ONLY_RE = re.compile(
    r"(?i)\b(H(?:s|e|max|min)(?:\s*/\s*H(?:s|e|max|min))?)\b"
)
_EM_KP_RE = re.compile(r"(?i)\bEM\s*[:;.]?\s*(-?\d{1,3}\s*[+/I|]\s*\d{1,3}(?:[.,]\d+)?)")
_YM_KP_RE = re.compile(r"(?i)\bYM\s*[:;.]?\s*(-?\d{1,3}\s*[+/I|]\s*\d{1,3}(?:[.,]\d+)?)")
_TITLE_EM_RANGE_RE = re.compile(
    r"(?i)EM\s*[:;.]?\s*(-?\d{1,3}\s*\+\s*\d{1,3}[.,]\d+)\s*[&\-–]\s*EM\s*[:;.]?\s*(-?\d{1,3}\s*\+\s*\d{1,3}[.,]\d+)"
)
_SECTION_NUM_RE = re.compile(r"(?i)\bSECTION\s*[-:#]?\s*(\d+)\b")
_WT_MM_RE = re.compile(r"(?i)(\d{1,2}\s*[.,]\s*\d{1,2})\s*mm\b")
_LEN_M_RE = re.compile(r"(?i)(\d{1,4}\s*[.,]\s*\d{1,2})\s*m\b")
_LEN_SPACE_M_RE = re.compile(r"(?i)\b(\d{1,4})\s+(\d{2})\s*m\b")

_STAMP_NOISE_RE = re.compile(
    r"(?i)(?:H[İI]ZAN|DO[ĞG]AL\s*GAZ|YAPIM\s*[İI][ŞS][İI]|H[İI]DROSTAT[İI]K|AKT[İI]V[İI]TES[İI]"
    r"|SETYOL|BOTA[ŞS]|DWG\s*BORU|PROF[İI]L[İI]|ORGAN[İI]ZE\s*SANAY|SAN\.?\s*TES"
    r"|YAP[Iİ]\s*DENET|MUSTAFA|YAZICI|T[İI]CARET\s*S[İI]C[İI]L|BATMAN|HERK[İI]|SECTION)"
)


@dataclass
class _CalloutBlock:
    cx: float
    cy: float
    label: str = ""
    elev_m: float | None = None
    em_kp_m: float | None = None
    ym_kp_m: float | None = None
    feature_texts: list[str] | None = None


def _ascii_upper(text: str) -> str:
    return (
        text.replace("İ", "I")
        .replace("ı", "i")
        .replace("Ş", "S")
        .replace("ş", "s")
        .replace("Ğ", "G")
        .replace("ğ", "g")
        .replace("Ü", "U")
        .replace("ü", "u")
        .replace("Ö", "O")
        .replace("ö", "o")
        .replace("Ç", "C")
        .replace("ç", "c")
        .upper()
    )


def _clean_kp_token(raw: str) -> float | None:
    cleaned = re.sub(r"\s+", "", raw)
    cleaned = cleaned.replace("/+", "+").replace("+/", "+").replace("|+", "+").replace("+|", "+")
    cleaned = cleaned.replace("/", "+") if "+" not in cleaned else cleaned
    return parse_kp_to_m(cleaned)


def _score_orientation(tokens: Sequence[OcrToken], width: int, height: int) -> float:
    if not tokens or width <= 0 or height <= 0:
        return 0.0
    score = 0.0
    top_hits = 0
    bottom_hits = 0
    for tok in tokens:
        txt = tok.text.strip()
        if len(txt) < 2:
            continue
        bw = max(1.0, tok.x1 - tok.x0)
        bh = max(1.0, tok.y1 - tok.y0)
        horiz = bw > bh * 1.05
        up = _ascii_upper(txt)
        if horiz:
            score += 1.0
        else:
            score += 0.25
        if any(kw in up for kw in _DOMAIN_KEYWORDS):
            score += 3.5 if horiz else 0.5
        if KP_PATTERN.search(txt) or _WT_MM_RE.search(txt):
            score += 2.0 if horiz else 0.3
        # Positional upright checks
        if any(k in up for k in ("SECTION", "HIDROSTATIK", "HMAX", "HS:")):
            if tok.cy < 0.55 * height:
                top_hits += 1
            else:
                top_hits -= 1
        if any(k in up for k in ("DWG BORU", "BOTAS", "SETYOL", "YATAY", "EGIK", "ARAZI", "ZEMIN")):
            if tok.cy > 0.55 * height:
                bottom_hits += 1
            else:
                bottom_hits -= 1
    score += 4.0 * max(-2, min(4, top_hits + bottom_hits))
    return score


def _scale_tokens(tokens: list[OcrToken], scale_x: float, scale_y: float) -> list[OcrToken]:
    if abs(scale_x - 1.0) < 1e-6 and abs(scale_y - 1.0) < 1e-6:
        return tokens
    return [
        OcrToken(
            text=t.text,
            confidence=t.confidence,
            x0=t.x0 * scale_x,
            y0=t.y0 * scale_y,
            x1=t.x1 * scale_x,
            y1=t.y1 * scale_y,
        )
        for t in tokens
    ]


def auto_orient_scanned_page(
    pil_img: Image.Image,
    probe_max_side: int = 2700,
) -> tuple[Image.Image, int, list[OcrToken], str, str | None]:
    """
    Detect upright orientation (0°, 90° CCW, 180°, 270° CCW) of a scanned drawing or sheet.
    Returns (oriented_pil_img, ccw_deg, full_scale_probe_tokens, engine, warn).
    """
    w, h = pil_img.size
    if w <= 0 or h <= 0:
        return (pil_img, 0, [], "none", "Boş görsel.")

    def _run_probe(candidate: Image.Image) -> tuple[list[OcrToken], str, str | None, float]:
        cw, ch = candidate.size
        max_dim = max(cw, ch)
        if max_dim > probe_max_side:
            s = probe_max_side / float(max_dim)
            scaled = candidate.resize((max(1, int(cw * s)), max(1, int(ch * s))), Image.Resampling.BILINEAR)
            toks, eng, warn = ocr_pil_image(scaled)
            toks = _scale_tokens(toks, cw / float(scaled.size[0]), ch / float(scaled.size[1]))
        else:
            toks, eng, warn = ocr_pil_image(candidate)
        return (toks, eng, warn, _score_orientation(toks, cw, ch))

    candidates: list[int] = [90, 270, 0] if h > w else [0, 180, 90, 270]
    best_deg = candidates[0]
    best_img = pil_img if best_deg == 0 else pil_img.rotate(best_deg, expand=True)
    best_toks: list[OcrToken] = []
    best_eng = "none"
    best_warn: str | None = None
    best_score = -1e9

    for idx, deg in enumerate(candidates):
        cand_img = pil_img if deg == 0 else pil_img.rotate(deg, expand=True)
        toks, eng, warn, sc = _run_probe(cand_img)
        if sc > best_score:
            best_score = sc
            best_deg = deg
            best_img = cand_img
            best_toks = toks
            best_eng = eng
            best_warn = warn
        # Fast exit on clearly upright 0° landscape scans so tabular BOTAŞ scans incur zero extra probes
        if deg == 0 and h <= w and sc >= 20.0:
            break
        # Fast exit after checking both +90° and -90° on portrait landscape scans when one clearly wins
        if idx == 1 and h > w and best_score >= 28.0:
            break

    return (best_img, best_deg, best_toks, best_eng, best_warn)


def is_hydrotest_section_profile(tokens: Sequence[OcrToken]) -> bool:
    """Return True when OCR tokens match a graphical Hydrostatic Test Activity Section Profile sheet."""
    if not tokens:
        return False
    joined = "\n".join(t.text for t in tokens)
    up = _ascii_upper(joined)
    has_banner = bool(
        re.search(r"HIDROSTATIK\s+TEST\s+AKTIVITESI\s+PROFILI", up)
        or (re.search(r"\bSECTION\s*\d+\b", up) and "DWG BORU" in up)
    )
    callout_hits = len(_CALLOUT_ELEV_RE.findall(joined))
    has_em = bool(re.search(r"(?i)\bEM\s*[:;.]?\s*-?\d+\+\d+", joined))
    has_ym = bool(re.search(r"(?i)\bYM\s*[:;.]?\s*-?\d+\+\d+", joined))
    signals = int(has_banner) + int(callout_hits >= 1) + int(has_em and has_ym)
    return signals >= 2


def _parse_elev_value(raw_num: str) -> float | None:
    cleaned = re.sub(r"\s+", "", raw_num.strip())
    val = parse_number(cleaned)
    if val is None:
        return None
    # Guard OCR drop of thousands dot (e.g. '2037,330' is fine, '2.037,330' -> 2037.33)
    if -200.0 <= val <= 5000.0:
        return round(val, 3)
    return None


def _extract_title_em_range(tokens: Sequence[OcrToken], w: int, h: int) -> tuple[float | None, float | None, str | None]:
    start_em: float | None = None
    end_em: float | None = None
    sec_name: str | None = None

    for t in tokens:
        txt = t.text.strip()
        if not sec_name and (m_sec := _SECTION_NUM_RE.search(txt)):
            sec_name = f"Section {m_sec.group(1)}"
        if t.cy >= 0.78 * h and (m_rng := _TITLE_EM_RANGE_RE.search(txt)):
            k0 = parse_kp_to_m(m_rng.group(1))
            k1 = parse_kp_to_m(m_rng.group(2))
            if k0 is not None and k1 is not None and k1 > k0:
                start_em, end_em = k0, k1

    # Cross-check or fallback from bottom-axis endpoint KPs (y ≈ 0.72..0.82 * h)
    if start_em is None or end_em is None:
        left_kps: list[float] = []
        right_kps: list[float] = []
        for t in tokens:
            if not (0.72 * h <= t.cy <= 0.83 * h):
                continue
            kp = _clean_kp_token(t.text)
            if kp is None:
                continue
            if t.cx < 0.35 * w:
                left_kps.append(kp)
            elif t.cx > 0.65 * w:
                right_kps.append(kp)
        if start_em is None and left_kps:
            start_em = left_kps[0]
        if end_em is None and right_kps:
            end_em = right_kps[0]

    return (start_em, end_em, sec_name)


def _group_callout_blocks(tokens: Sequence[OcrToken], w: int, h: int) -> list[_CalloutBlock]:
    """Cluster callout lines (Hs/Hmax/Hmin/He, EM:, YM:, crossing name) above the WT bar."""
    # Deduplicate overlapping callout tokens keeping highest-confidence clean reads
    cands = [t for t in tokens if 0.04 * h <= t.cy <= 0.71 * h]
    kept: list[OcrToken] = []
    for t in sorted(cands, key=lambda x: (-_token_cleanliness(x), x.y0, x.x0)):
        dup = False
        for p in kept:
            if abs(p.cx - t.cx) <= 0.025 * w and abs(p.cy - t.cy) <= 0.012 * h:
                dup = True
                break
        if not dup:
            kept.append(t)

    # Sort top-to-bottom within horizontal bands
    kept.sort(key=lambda t: (t.cx, t.cy))

    # Build vertical clusters
    clusters: list[list[OcrToken]] = []
    for tok in sorted(kept, key=lambda t: (t.cy, t.cx)):
        txt = tok.text.strip()
        if _STAMP_NOISE_RE.search(txt):
            continue
        is_elev = bool(_CALLOUT_ELEV_RE.search(txt))
        is_em = bool(_EM_KP_RE.search(txt))
        is_ym = bool(_YM_KP_RE.search(txt))
        is_feat = bool(classify_feature_text(txt))
        if not (is_elev or is_em or is_ym or is_feat):
            continue

        matched_cluster: list[OcrToken] | None = None
        best_dist = 1e9
        for cl in clusters:
            cl_cx = sum(item.cx for item in cl) / len(cl)
            cl_max_y = max(item.cy for item in cl)
            dx = abs(tok.cx - cl_cx)
            dy = abs(tok.cy - cl_max_y)
            if dx <= 0.045 * w and dy <= 0.042 * h and (dx + dy) < best_dist:
                best_dist = dx + dy
                matched_cluster = cl
        if matched_cluster is not None:
            matched_cluster.append(tok)
        else:
            clusters.append([tok])

    blocks: list[_CalloutBlock] = []
    for cl in clusters:
        blk = _CalloutBlock(
            cx=sum(item.cx for item in cl) / len(cl),
            cy=sum(item.cy for item in cl) / len(cl),
            feature_texts=[],
        )
        for item in sorted(cl, key=lambda x: x.cy):
            txt = item.text.strip()
            if m_el := _CALLOUT_ELEV_RE.search(txt):
                z = _parse_elev_value(m_el.group(2))
                if z is not None:
                    blk.label = m_el.group(1).strip()
                    blk.elev_m = z
            if m_em := _EM_KP_RE.search(txt):
                kp = _clean_kp_token(m_em.group(1))
                if kp is not None:
                    blk.em_kp_m = kp
            elif m_ym := _YM_KP_RE.search(txt):
                kp = _clean_kp_token(m_ym.group(1))
                if kp is not None:
                    blk.ym_kp_m = kp
            elif classify_feature_text(txt) and not _STAMP_NOISE_RE.search(txt):
                if blk.feature_texts is not None:
                    blk.feature_texts.append(txt)
        if blk.elev_m is not None or blk.em_kp_m is not None or blk.ym_kp_m is not None:
            blocks.append(blk)

    blocks.sort(key=lambda b: b.cx)
    return blocks


def _token_cleanliness(tok: OcrToken) -> float:
    txt = tok.text.strip()
    bonus = 0.0
    if _CALLOUT_ELEV_RE.search(txt) or _EM_KP_RE.search(txt) or _YM_KP_RE.search(txt):
        bonus += 1.0
    if KP_PATTERN.search(txt):
        bonus += 0.5
    if "/" in txt and "+" not in txt:
        bonus -= 0.5
    return tok.confidence + bonus


def _recover_missing_callout_rois(
    pil_img: Image.Image,
    blocks: list[_CalloutBlock],
    all_tokens: Sequence[OcrToken],
) -> None:
    """High-res 2x ROI OCR for any callout cluster missing its H*: elevation or EM: KP."""
    w, h = pil_img.size

    # Also catch orphan YM-only or EM-only clusters directly from tokens if needed
    for blk in blocks:
        if blk.elev_m is not None and blk.em_kp_m is not None:
            continue
        x0 = max(0, int(blk.cx - 0.08 * w))
        x1 = min(w, int(blk.cx + 0.08 * w))
        y0 = max(0, int(blk.cy - 0.075 * h))
        y1 = min(h, int(blk.cy + 0.065 * h))
        if x1 - x0 < 30 or y1 - y0 < 20:
            continue
        crop = pil_img.crop((x0, y0, x1, y1))
        up = crop.resize((crop.size[0] * 2, crop.size[1] * 2), Image.Resampling.LANCZOS)
        roi_toks, _, _ = ocr_pil_image(up)
        for t in roi_toks:
            txt = t.text.strip()
            if blk.elev_m is None and (m_el := _CALLOUT_ELEV_RE.search(txt)):
                z = _parse_elev_value(m_el.group(2))
                if z is not None:
                    blk.label = m_el.group(1).strip()
                    blk.elev_m = z
            if blk.em_kp_m is None and (m_em := _EM_KP_RE.search(txt)):
                kp = _clean_kp_token(m_em.group(1))
                if kp is not None:
                    blk.em_kp_m = kp


def _clean_wt_length_tokens(tokens: Sequence[OcrToken], w: int, h: int) -> tuple[list[tuple[float, float, float, float]], list[tuple[float, float, float, float]]]:
    """Extract deduplicated (val, cx, cy, score) tuples for WT (mm) and lengths (m)."""
    wt_cands: list[tuple[float, float, float, float]] = []
    len_cands: list[tuple[float, float, float, float]] = []

    for tok in tokens:
        if not (0.68 * h <= tok.cy <= 0.835 * h):
            continue
        txt = tok.text.strip()
        if m_wt := _WT_MM_RE.search(txt):
            val = parse_number(re.sub(r"\s+", "", m_wt.group(1)))
            if val is not None and 2.5 <= val <= 45.0:
                wt_cands.append((round(val, 2), tok.cx, tok.cy, tok.confidence + 1.0))
        # Match length in meters (avoid matching WT mm or KP endpoints)
        if "+" not in txt and "mm" not in txt.lower():
            if m_len := _LEN_M_RE.search(txt):
                val = parse_number(re.sub(r"\s+", "", m_len.group(1)))
                if val is not None and 0.5 <= val <= 25_000.0:
                    # Prefer fuller strings without leading truncation like ',36 m'
                    bonus = 0.0 if txt.lstrip().startswith((",", ".")) else 1.0
                    len_cands.append((round(val, 2), tok.cx, tok.cy, tok.confidence + bonus))
            elif m_sp := _LEN_SPACE_M_RE.search(txt):
                val = parse_number(f"{m_sp.group(1)}.{m_sp.group(2)}")
                if val is not None and 0.5 <= val <= 25_000.0:
                    len_cands.append((round(val, 2), tok.cx, tok.cy, tok.confidence + 0.6))

    def _dedupe_vals(items: list[tuple[float, float, float, float]]) -> list[tuple[float, float, float, float]]:
        out: list[tuple[float, float, float, float]] = []
        for val, cx, cy, sc in sorted(items, key=lambda it: (-it[3], -it[0], it[1])):
            if any(abs(cx - px) <= max(24.0, 0.013 * w) and abs(cy - py) <= max(22.0, 0.015 * h) for _, px, py, _ in out):
                continue
            out.append((val, cx, cy, sc))
        out.sort(key=lambda it: it[1])
        return out

    return (_dedupe_vals(wt_cands), _dedupe_vals(len_cands))


def _pair_wt_and_lengths(
    wt_cands: list[tuple[float, float, float, float]],
    len_cands: list[tuple[float, float, float, float]],
    w: int,
    h: int,
) -> list[tuple[float, float, float]]:
    """Pair each length label with its nearest WT thickness label directly above or left of it."""
    used_wt: set[int] = set()
    pairs: list[tuple[float, float, float]] = []

    for len_val, lcx, lcy, _ in len_cands:
        best_idx: int | None = None
        best_d = 1e9
        for i, (wt_val, wcx, wcy, _) in enumerate(wt_cands):
            if i in used_wt:
                continue
            dx = abs(lcx - wcx)
            dy = lcy - wcy
            # Same stack: WT is above length (0..0.045*h), OR side-by-side narrow label (|dy|<=0.02*h, dx<=0.04*w)
            if dx <= 0.032 * w and -0.020 * h <= dy <= 0.045 * h:
                dist = dx + 1.4 * abs(dy)
                if dist < best_d:
                    best_d = dist
                    best_idx = i
        if best_idx is not None:
            used_wt.add(best_idx)
            wt_val = wt_cands[best_idx][0]
            pairs.append((wt_val, len_val, 0.5 * (lcx + wt_cands[best_idx][1])))
        elif wt_cands:
            # Nearest WT horizontally within wider window
            nearest_i = min(range(len(wt_cands)), key=lambda i: abs(wt_cands[i][1] - lcx) + 2.0 * abs(wt_cands[i][2] - lcy))
            if abs(wt_cands[nearest_i][1] - lcx) <= 0.055 * w and abs(wt_cands[nearest_i][2] - lcy) <= 0.055 * h:
                pairs.append((wt_cands[nearest_i][0], len_val, lcx))

    pairs.sort(key=lambda p: p[2])
    return pairs


def _extract_wt_segments_closed(
    pil_img: Image.Image,
    tokens: list[OcrToken],
    start_em: float | None,
    end_em: float | None,
    x_start: int | None,
    x_end: int | None,
) -> tuple[list[WallThicknessSegment], float]:
    """
    Extract WT segments along the bottom dimension bar and verify mathematical length closure
    |sum(lengths) - (end_em - start_em)| <= 0.5 m; re-scans a 2.5x multi-orientation crop when incomplete.
    """
    if start_em is None or end_em is None or end_em <= start_em:
        return ([], 0.0)
    w, h = pil_img.size
    expected_len = end_em - start_em

    wt_cands, len_cands = _clean_wt_length_tokens(tokens, w, h)
    pairs = _pair_wt_and_lengths(wt_cands, len_cands, w, h)
    total_len = sum(p[1] for p in pairs)

    # If WT length closure does not match section length within 0.5 m, run high-res tiled & rotated crop
    if abs(total_len - expected_len) > 0.5:
        bx0 = max(0, (x_start - 90) if x_start is not None else int(0.08 * w))
        bx1 = min(w, (x_end + 90) if x_end is not None else int(0.92 * w))
        by0 = max(0, int(0.69 * h))
        by1 = min(h, int(0.835 * h))
        band = pil_img.crop((bx0, by0, bx1, by1))
        scale = 2.5
        up_band = band.resize((max(1, int(band.size[0] * scale)), max(1, int(band.size[1] * scale))), Image.Resampling.LANCZOS)
        uw, uh = up_band.size

        extra_tokens: list[OcrToken] = list(tokens)
        # Split horizontally into overlapping tiles for high-res 0° OCR
        tile_w = min(uw, 1800)
        step_x = 1400 if uw > tile_w else tile_w
        tx = 0
        while tx < uw:
            tx1 = min(uw, tx + tile_w)
            crop_t = up_band.crop((tx, 0, tx1, uh))
            t0, _, _ = ocr_pil_image(crop_t)
            for tok in t0:
                extra_tokens.append(
                    OcrToken(
                        text=tok.text,
                        confidence=tok.confidence,
                        x0=bx0 + (tx + tok.x0) / scale,
                        y0=by0 + tok.y0 / scale,
                        x1=bx0 + (tx + tok.x1) / scale,
                        y1=by0 + tok.y1 / scale,
                    )
                )
            # If still missing vertical narrow labels, probe 90° CCW on tile
            t90, _, _ = ocr_pil_image(crop_t.rotate(90, expand=True))
            strip_w = tx1 - tx
            for tok in t90:
                sx0 = bx0 + (tx + (strip_w - tok.y1)) / scale
                sx1 = bx0 + (tx + (strip_w - tok.y0)) / scale
                sy0 = by0 + tok.x0 / scale
                sy1 = by0 + tok.x1 / scale
                extra_tokens.append(
                    OcrToken(
                        text=tok.text,
                        confidence=tok.confidence,
                        x0=min(sx0, sx1),
                        y0=min(sy0, sy1),
                        x1=max(sx0, sx1),
                        y1=max(sy0, sy1),
                    )
                )
            if tx1 >= uw:
                break
            tx += step_x

        wt2, len2 = _clean_wt_length_tokens(extra_tokens, w, h)
        pairs2 = _pair_wt_and_lengths(wt2, len2, w, h)
        sum2 = sum(p[1] for p in pairs2)
        if abs(sum2 - expected_len) < abs(total_len - expected_len):
            pairs = pairs2
            total_len = sum2

    if not pairs:
        return ([], expected_len)

    segments: list[WallThicknessSegment] = []
    cur_kp = float(start_em)
    closure_err = abs(total_len - expected_len)
    for idx, (wt_mm, seg_len, _) in enumerate(pairs):
        if idx == len(pairs) - 1 and closure_err <= 0.6:
            nxt_kp = float(end_em)
        else:
            nxt_kp = min(float(end_em), round(cur_kp + seg_len, 2))
        if nxt_kp > cur_kp + 0.05:
            segments.append(
                WallThicknessSegment(
                    start_kp_m=round(cur_kp, 2),
                    end_kp_m=round(nxt_kp, 2),
                    wall_thickness_mm=round(wt_mm, 2),
                    confidence=0.94 if closure_err <= 0.5 else 0.78,
                )
            )
            cur_kp = nxt_kp

    # Merge adjacent identical WT segments only? Keep individual or merge exact consecutive identical WT?
    # Keeping consecutive segments with same WT merged reduces segment count cleanly without altering geometry:
    merged: list[WallThicknessSegment] = []
    for seg in segments:
        if merged and abs(merged[-1].wall_thickness_mm - seg.wall_thickness_mm) < 1e-6 and abs(merged[-1].end_kp_m - seg.start_kp_m) <= 0.05:
            merged[-1] = WallThicknessSegment(
                start_kp_m=merged[-1].start_kp_m,
                end_kp_m=seg.end_kp_m,
                wall_thickness_mm=seg.wall_thickness_mm,
                confidence=min(merged[-1].confidence, seg.confidence),
            )
        else:
            merged.append(seg)
    return (merged, round(closure_err, 3))


def _locate_profile_frame(gray: np.ndarray) -> tuple[int, int, int] | None:
    """Detect (x_start, x_end, y_base) of the solid horizontal baseline in the lower profile band."""
    h, w = gray.shape
    dark = gray < 175
    y_lo, y_hi = int(0.64 * h), int(0.75 * h)
    x_probe0, x_probe1 = int(0.14 * w), int(0.86 * w)
    row_fracs = dark[y_lo:y_hi, x_probe0:x_probe1].mean(axis=1)

    peaks: list[list[int]] = []
    for dy in range(len(row_fracs)):
        if row_fracs[dy] > 0.24:
            y = y_lo + dy
            if not peaks or y - peaks[-1][-1] > 12:
                peaks.append([y])
            else:
                peaks[-1].append(y)
    if not peaks:
        return None

    # Prefer the topmost solid baseline row cluster (peaks[0]) that has an empty gap below it or WT rows below
    y_base = int(round(sum(peaks[0]) / len(peaks[0])))
    band_dark = dark[max(0, y_base - 4) : min(h, y_base + 5), int(0.08 * w) : int(0.92 * w)].any(axis=0)
    xs = np.where(band_dark)[0] + int(0.08 * w)
    if len(xs) < 200:
        return None

    # Find the main continuous baseline span allowing small breaks (<= 25 px from text crossings/scan noise)
    runs: list[tuple[int, int]] = []
    r0 = int(xs[0])
    r1 = int(xs[0])
    for x in xs[1:]:
        xi = int(x)
        if xi - r1 <= 30:
            r1 = xi
        else:
            runs.append((r0, r1))
            r0 = r1 = xi
    runs.append((r0, r1))
    x_start, x_end = max(runs, key=lambda pair: pair[1] - pair[0])
    if x_end - x_start < int(0.30 * w):
        return None
    return (x_start, x_end, y_base)


def _trace_profile_curve_y(
    gray: np.ndarray,
    x_start: int,
    x_end: int,
    y_base: int,
    tokens: Sequence[OcrToken],
) -> np.ndarray | None:
    """
    Trace the upper raster profile envelope y_top(x) across [x_start, x_end] using
    vectorized vertical+horizontal morphological closing over the hatched interior
    with tight OCR text-box masking.
    """
    h, w = gray.shape
    mask = (gray < 175).copy()

    # Tightly erase interior of OCR text bounding boxes above y_base (0 px outward padding)
    # while keeping left/right border columns intact
    y_min_allowed = max(0, int(0.08 * h))
    for tok in tokens:
        if tok.cy < y_base - 4:
            tx0 = max(x_start + 3, int(tok.x0))
            tx1 = min(x_end - 2, int(tok.x1))
            ty0 = max(0, int(tok.y0))
            ty1 = min(y_base - 4, int(tok.y1))
            if tx1 > tx0 and ty1 > ty0:
                mask[ty0:ty1, tx0:tx1] = False

    if x_end - x_start + 1 < 50 or y_base <= y_min_allowed + 20:
        return None

    sub = mask[y_min_allowed:y_base, x_start : x_end + 1]
    sh, sw = sub.shape

    # Morphological vertical closing (radius 2) to bridge hairline scan breaks in hatch lines
    vd = sub.copy()
    for d in range(1, 3):
        vd[d:, :] |= sub[:-d, :]
        vd[:-d, :] |= sub[d:, :]
    vc = vd.copy()
    for d in range(1, 3):
        vc[d:, :] &= vd[:-d, :]
        vc[:-d, :] &= vd[d:, :]

    # Morphological horizontal closing (radius 12) to bridge 15-22 px vertical hatch spacing
    hd = vc.copy()
    for d in range(1, 13):
        hd[:, d:] |= vc[:, :-d]
        hd[:, :-d] |= vc[:, d:]
    hc = hd.copy()
    for d in range(1, 13):
        hc[:, d:] &= hd[:, :-d]
        hc[:, :-d] &= hd[:, d:]

    # Bottom-up walk per column from baseline allowing tiny gap <= 6 px
    y_top = np.empty(sw, dtype=float)
    for col in range(sw):
        col_bits = hc[:, col]
        yt = sh - 1
        gap = 0
        for row in range(sh - 3, -1, -1):
            if col_bits[row]:
                yt = row
                gap = 0
            else:
                gap += 1
                if gap > 6:
                    break
        y_top[col] = float(y_min_allowed + yt)

    # Reject completely flat failures
    if float(np.max(y_top) - np.min(y_top)) < 8.0:
        return None

    # Narrow 7-px median smoothing to suppress isolated arrow tips while preserving peaks
    pad = 3
    padded = np.pad(y_top, (pad, pad), mode="edge")
    smoothed = np.empty_like(y_top)
    for i in range(sw):
        smoothed[i] = float(np.median(padded[i : i + 7]))
    return smoothed


def parse_hydrotest_section_profile_image(
    pil_img: Image.Image,
    filename: str,
    page_idx: int = 0,
    initial_tokens: list[OcrToken] | None = None,
) -> ParsedSheet:
    """
    Parse a Hydrostatic Test Activity Section Profile sheet (such as 'Section 13..23'):
      - Extracts EM range, Hs/Hmax/Hmin/He callouts (excluding YM from KP axis),
      - Runs targeted 2x ROI OCR on any incomplete callout block,
      - Extracts WT dimension bar segments with mathematical closure against section length,
      - Digitizes & linearly calibrates the raster profile curve for continuous elevation points.
    """
    w, h = pil_img.size
    warnings: list[str] = []

    tokens = list(initial_tokens) if initial_tokens is not None else []
    if not tokens or max(w, h) > 2800:
        full_toks, _eng, ocr_warn = ocr_pil_image(pil_img)
        if full_toks:
            tokens = full_toks
        elif ocr_warn and not tokens:
            warnings.append(f"{filename} (Sayfa {page_idx + 1}): {ocr_warn}")

    start_em, end_em, sec_name = _extract_title_em_range(tokens, w, h)
    blocks = _group_callout_blocks(tokens, w, h)
    _recover_missing_callout_rois(pil_img, blocks, tokens)

    # Infer missing start_em / end_em from edge callouts if title block didn't provide them
    if start_em is None:
        em_blocks = [b for b in blocks if b.em_kp_m is not None]
        if em_blocks:
            start_em = em_blocks[0].em_kp_m
    if end_em is None:
        em_blocks = [b for b in blocks if b.em_kp_m is not None]
        if em_blocks:
            end_em = em_blocks[-1].em_kp_m

    # Match edge anchor blocks without explicit EM using start_em / end_em
    for blk in blocks:
        if blk.em_kp_m is None:
            up_lbl = _ascii_upper(blk.label)
            if "HS" in up_lbl and start_em is not None and blk.cx < 0.38 * w:
                blk.em_kp_m = start_em
            elif "HE" in up_lbl and end_em is not None and blk.cx > 0.62 * w:
                blk.em_kp_m = end_em

    gray = np.array(pil_img.convert("L"))
    frame = _locate_profile_frame(gray)
    x_start = frame[0] if frame else None
    x_end = frame[1] if frame else None
    y_base = frame[2] if frame else None

    # WT segments with mathematical closure invariant
    wt_segs, wt_closure_err = _extract_wt_segments_closed(
        pil_img, tokens, start_em, end_em, x_start, x_end
    )
    if wt_segs and wt_closure_err > 1.0:
        warnings.append(
            f"{filename} (Sayfa {page_idx + 1}, {sec_name or 'Profil'}): Et kalınlığı uzunluk toplamı "
            f"bölüm uzunluğundan {wt_closure_err:.2f} m sapıyor."
        )

    # Anchor points from OCR callouts (only exact EM + Elev pairs)
    anchors: list[tuple[float, float | None, float, float, str]] = []
    for blk in blocks:
        if blk.em_kp_m is not None and blk.elev_m is not None:
            anchors.append((blk.em_kp_m, blk.ym_kp_m, blk.elev_m, blk.cx, blk.label))

    # Sort & deduplicate exact anchor KPs
    anchors.sort(key=lambda a: a[0])

    # Digitize & linearly calibrate raster curve
    points: list[ElevationPoint] = []
    curve_y = (
        _trace_profile_curve_y(gray, x_start, x_end, y_base, tokens)
        if frame is not None
        else None
    )

    calibrated = False
    if (
        curve_y is not None
        and start_em is not None
        and end_em is not None
        and end_em > start_em + 10.0
        and x_start is not None
        and x_end is not None
        and len(anchors) >= 2
    ):
        slope: float | None = None
        intercept: float | None = None
        # Primary calibration: exact global curve extrema mapped to labeled Hmax and Hmin
        z_hmax = max((a[2] for a in anchors if "HMAX" in _ascii_upper(a[4])), default=None)
        z_hmin = min((a[2] for a in anchors if "HMIN" in _ascii_upper(a[4])), default=None)
        y_top_min = float(np.min(curve_y))
        y_bot_max = float(np.max(curve_y))
        if (
            z_hmax is not None
            and z_hmin is not None
            and z_hmax > z_hmin + 0.5
            and y_bot_max - y_top_min >= 12.0
        ):
            cand_slope = (z_hmax - z_hmin) / (y_top_min - y_bot_max)
            if -1.5 <= cand_slope <= -0.01:
                slope = cand_slope
                intercept = z_hmax - cand_slope * y_top_min

        # Fallback calibration: least-squares across all anchors (prefer YM X-fraction when available)
        if slope is None:
            ym_vals = [a[1] for a in anchors if a[1] is not None]
            sym, eym = (min(ym_vals), max(ym_vals)) if len(ym_vals) >= 2 and max(ym_vals) > min(ym_vals) else (start_em, end_em)
            calib_pairs: list[tuple[float, float]] = []
            for em_kp, ym_kp, z_m, _cx, lbl in anchors:
                up_lbl = _ascii_upper(lbl)
                if ym_kp is not None and eym > sym:
                    frac = max(0.0, min(1.0, (ym_kp - sym) / (eym - sym)))
                else:
                    frac = max(0.0, min(1.0, (em_kp - start_em) / (end_em - start_em)))
                col_idx = min(len(curve_y) - 1, max(0, int(round(frac * (len(curve_y) - 1)))))
                win = max(8, int(0.05 * len(curve_y)))
                w0, w1 = max(0, col_idx - win), min(len(curve_y), col_idx + win + 1)
                if "HMAX" in up_lbl and "HS" not in up_lbl and "HE" not in up_lbl:
                    y_px = float(np.min(curve_y[w0:w1]))
                elif "HMIN" in up_lbl and "HS" not in up_lbl and "HE" not in up_lbl:
                    y_px = float(np.max(curve_y[w0:w1]))
                elif col_idx < 5 and len(curve_y) > 7:
                    y_px = float(curve_y[6])
                elif col_idx > len(curve_y) - 6 and len(curve_y) > 7:
                    y_px = float(curve_y[-7])
                else:
                    y_px = float(curve_y[col_idx])
                calib_pairs.append((y_px, z_m))

            ys_arr = np.asarray([p[0] for p in calib_pairs], dtype=float)
            zs_arr = np.asarray([p[1] for p in calib_pairs], dtype=float)
            if np.ptp(ys_arr) >= 12.0 and np.ptp(zs_arr) >= 1.0:
                cand_slope, cand_intercept = np.polyfit(ys_arr, zs_arr, 1)
                max_err = float(np.max(np.abs(cand_slope * ys_arr + cand_intercept - zs_arr)))
                if -1.5 <= cand_slope <= -0.01 and max_err <= 3.0:
                    slope, intercept = float(cand_slope), float(cand_intercept)

        if slope is not None and intercept is not None:
            calibrated = True
            total_len = end_em - start_em
            n_samples = max(12, min(160, int(round(total_len / 25.0)) + 1))
            sampled_kps = np.linspace(start_em, end_em, n_samples)
            for kp_val in sampled_kps:
                frac = (kp_val - start_em) / total_len
                col_idx = min(len(curve_y) - 1, max(0, int(round(frac * (len(curve_y) - 1)))))
                z_val = float(slope * curve_y[col_idx] + intercept)
                # Skip sampled points too close to an exact OCR anchor (exact anchors win)
                if any(abs(float(kp_val) - a_kp) < max(8.0, total_len * 0.012) for a_kp, _, _, _, _ in anchors):
                    continue
                points.append(
                    ElevationPoint(
                        kp_m=round(float(kp_val), 2),
                        ground_elev_m=round(z_val, 3),
                        source_file=filename,
                        confidence=0.90,
                    )
                )

    # Inject exact OCR anchors (authoritative elevations at exact EM chainages)
    for a_kp, _, a_z, _, _ in anchors:
        if not any(abs(p.kp_m - a_kp) <= 0.1 for p in points):
            points.append(
                ElevationPoint(
                    kp_m=round(a_kp, 2),
                    ground_elev_m=round(a_z, 3),
                    source_file=filename,
                    confidence=0.96,
                )
            )
    points.sort(key=lambda p: p.kp_m)

    if not calibrated and anchors:
        warnings.append(
            f"{filename} (Sayfa {page_idx + 1}, {sec_name or 'Profil'}): Eğri piksel kalibrasyonu yetersiz olduğu için "
            f"yalnızca kesin çağrı noktaları ({len(anchors)} nokta) alındı."
        )

    # Crossing / special features linked to exact block EM KP
    features: list[SpecialFeature] = []
    waters: list[WaterSourcePoint] = []
    for blk in blocks:
        if blk.em_kp_m is None or not blk.feature_texts:
            continue
        for ftxt in blk.feature_texts:
            cls_info = classify_feature_text(ftxt)
            if not cls_info:
                continue
            ftype, force_split, forbid_header = cls_info
            features.append(
                SpecialFeature(
                    kp_start_m=round(blk.em_kp_m, 2),
                    kp_end_m=round(blk.em_kp_m, 2),
                    feature_type=ftype,
                    name=ftxt.strip()[:60],
                    force_split=force_split,
                    forbid_header=forbid_header,
                    confidence=0.9,
                )
            )
            if ftype == "wet_stream":
                waters.append(
                    WaterSourcePoint(
                        kp_m=round(blk.em_kp_m, 2),
                        name=ftxt.strip()[:45],
                        has_road_access=True,
                    )
                )

    text_dump = tokens_to_lines(tokens)
    od_mm = extract_od_mm_from_text(text_dump)
    smys_mpa = parse_number(m.group(1)) if (m := SMYS_PATTERN.search(text_dump)) else None
    grade = m.group(1).upper() if (m := GRADE_PATTERN.search(text_dump)) else None
    if smys_mpa is None and grade is not None:
        smys_mpa = infer_smys_from_grade(grade)
    design_p = parse_number(m.group(1)) if (m := DESIGN_P_PATTERN.search(text_dump)) else None

    mean_conf = round(sum(p.confidence for p in points) / len(points), 3) if points else 0.3

    return ParsedSheet(
        filename=filename,
        file_type="image",
        parser_mode="scanned_hydrotest_profile",
        section_name=sec_name or "",
        points=points,
        wt_segments=wt_segs,
        features=features,
        water_sources=waters,
        od_mm=od_mm,
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
        confidence=mean_conf,
        warnings=warnings,
    )
