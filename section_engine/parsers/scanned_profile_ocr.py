from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Sequence

import numpy as np
from PIL import Image, ImageEnhance, ImageOps

from section_engine.domain.models import (
    ElevationPoint,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
)

from .common import (
    KP_PATTERN,
    LABELED_WT_PATTERN,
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
    r"(?i)\b(H\s*(?:max|min|s|e)(?:\s*[/&]?\s*H\s*(?:max|min|s|e))?)\s*[:;=.]?\s*([0-9][0-9., ]{1,11})"
)
_CALLOUT_LABEL_ONLY_RE = re.compile(
    r"(?i)\b(H\s*(?:max|min|s|e)(?:\s*[/&]?\s*H\s*(?:max|min|s|e))?)\b"
)
_EM_KP_RE = re.compile(r"(?i)\bEM\s*[:;.]?\s*(-?\d{1,3}\s*[+/I|]\s*\d{1,3}(?:[.,]\d+)?)")
_YM_KP_RE = re.compile(r"(?i)\bYM\s*[:;.]?\s*(-?\d{1,3}\s*[+/I|]\s*\d{1,3}(?:[.,]\d+)?)")
_TITLE_EM_RANGE_RE = re.compile(
    r"(?i)EM\s*[:;.]?\s*(-?\d{1,3}\s*\+\s*\d{1,3}[.,]\d+)\s*[&\-–]\s*EM\s*[:;.]?\s*(-?\d{1,3}\s*\+\s*\d{1,3}[.,]\d+)"
)
_SECTION_NUM_RE = re.compile(
    r"(?i)(?:\bSECTION\s*[-:#]?\s*(\d+)\b|\b(\d+)\s*\.\s*B[ÖO]L[ÜU]M\b|\bB[ÖO]L[ÜU]M\s*[-:#]?\s*(\d+)\b)"
)
_WT_MM_RE = re.compile(r"(?i)(\d{1,2}\s*[.,]\s*\d{1,2})\s*mm\b")
_LEN_M_RE = re.compile(r"(?i)(\d{1,4}\s*[.,]\s*\d{1,2})\s*m\b")
_LEN_SPACE_M_RE = re.compile(r"(?i)\b(\d{1,4})\s+(\d{2})\s*m\b")
_UZUNLUK_RE = re.compile(
    r"(?i)\bUZUNLUK\s*[:;=]?\s*([0-9]{1,3}(?:\.[0-9]{3})*,[0-9]{1,2}|[0-9]{1,6}[.,][0-9]{1,2}|[0-9]{1,6})\s*m\.?"
)

_OCR_LOOKALIKE_TRANS = str.maketrans(
    {
        "\u201a": ",",  # ‚ low-9 single comma
        "\u00b8": ",",
        "Н": "H",
        "е": "e",
        "О": "O",
        "о": "o",
        "Р": "P",
        "С": "C",
        "Т": "T",
        "М": "M",
        "А": "A",
        "ł": "H",
    }
)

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


def _norm_ocr_text(text: str) -> str:
    return text.translate(_OCR_LOOKALIKE_TRANS)


def _strip_box_noise(text: str) -> str:
    return text.strip().strip("|[](){}<>«»\"' ")


def _extract_section_num(text: str) -> int | None:
    m = _SECTION_NUM_RE.search(text)
    if not m:
        return None
    for grp in m.groups():
        if grp:
            try:
                return int(grp)
            except ValueError:
                pass
    return None


def _clean_kp_token(raw: str) -> float | None:
    cleaned = re.sub(r"\s+", "", _norm_ocr_text(raw))
    cleaned = cleaned.replace("/+", "+").replace("+/", "+").replace("|+", "+").replace("+|", "+")
    cleaned = cleaned.replace("/", "+") if "+" not in cleaned else cleaned
    # Fix OCR O/I/l confusions around '+' in KP tokens like '42+O10' -> '42+010'
    if "+" in cleaned:
        km_p, m_p = cleaned.split("+", 1)
        km_p = km_p.replace("O", "0").replace("o", "0").replace("D", "0").replace("I", "1").replace("l", "1")
        m_p = m_p.replace("O", "0").replace("o", "0").replace("D", "0").replace("I", "1").replace("l", "1")
        cleaned = f"{km_p}+{m_p}"
    return parse_kp_to_m(cleaned)


def _score_orientation(tokens: Sequence[OcrToken], width: int, height: int) -> float:
    if not tokens or width <= 0 or height <= 0:
        return 0.0
    score = 0.0
    top_hits = 0
    bottom_hits = 0
    kp_horiz_hits = 0
    left_ticks: list[tuple[float, float]] = []
    right_ticks: list[tuple[float, float]] = []
    for tok in tokens:
        txt = _norm_ocr_text(tok.text.strip())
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
        if any(kw in up for kw in _DOMAIN_KEYWORDS) or "BOLUM" in up or "UZUNLUK" in up or "YUKSEKLIK" in up:
            score += 3.5 if horiz else 0.5
        if KP_PATTERN.search(txt) or _WT_MM_RE.search(txt):
            if horiz:
                if KP_PATTERN.search(txt):
                    if kp_horiz_hits < 4:
                        score += 2.0
                    kp_horiz_hits += 1
                else:
                    score += 2.0
            else:
                score += 0.3

        # Positional upright checks (top title vs bottom footer/table)
        is_top_kw = any(k in up for k in ("SECTION", "HIDROSTATIK TEST PROFILI", "HIDROSTATIK TEST AKTIVITESI", "BOLUM", "PROJESI", "HMAX", "HS:"))
        if is_top_kw:
            if tok.cy < 0.35 * height:
                top_hits += 1
            elif tok.cy > 0.65 * height and "HMAX" not in up:
                top_hits -= 1
        is_bot_kw = any(k in up for k in ("DWG BORU", "BOTAS", "SETYOL", "YATAY", "EGIK", "ARAZI", "ZEMIN", "UZUNLUK", "ET KALIN", "HESAPLAMALARI"))
        if is_bot_kw:
            if tok.cy > 0.60 * height:
                bottom_hits += 1
            elif tok.cy < 0.35 * height:
                bottom_hits -= 1

        # Collect candidate Y-axis tick values for upright monotonicity check
        if horiz and 0.15 * height <= tok.cy <= 0.78 * height:
            val = parse_number(_strip_box_noise(txt))
            if val is not None and re.fullmatch(r"\d+[.,]\d{2}", _strip_box_noise(txt)):
                if tok.cx < 0.22 * width:
                    left_ticks.append((tok.cy, val))
                elif tok.cx > 0.78 * width:
                    right_ticks.append((tok.cy, val))

    score += 4.0 * max(-3, min(5, top_hits + bottom_hits))

    # Y-axis monotonicity check: upright sheet has left-side ticks decreasing downward
    if len(left_ticks) >= 3:
        left_ticks.sort(key=lambda p: p[0])
        if left_ticks[0][1] > left_ticks[-1][1] + 1.0:
            score += 6.0
        elif left_ticks[0][1] < left_ticks[-1][1] - 1.0:
            score -= 6.0
    if len(right_ticks) >= 3:
        right_ticks.sort(key=lambda p: p[0])
        if right_ticks[0][1] < right_ticks[-1][1] - 1.0:
            # Right-side ticks increasing downward indicates 180° flip
            score -= 6.0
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


def is_excel_hydrotest_profile(tokens: Sequence[OcrToken]) -> bool:
    """Return True when OCR tokens match an Excel-chart Hydrostatic Test Profile sheet (e.g. 'N. BÖLÜM')."""
    if not tokens:
        return False
    joined = _norm_ocr_text("\n".join(t.text for t in tokens))
    up = _ascii_upper(joined)
    if re.search(r"HIDROSTATIK\s+TEST\s+AKTIVITESI\s+PROFILI", up) and "DWG BORU" in up:
        return False
    has_title = bool(
        re.search(r"HIDROSTATIK\s+TEST\s+PROFILI", up)
        or (re.search(r"\b\d+\s*\.\s*BOLUM\b", up) and ("HIDROSTATIK" in up or "UZUNLUK" in up))
    )
    if not has_title:
        return False
    kp_hits = sum(1 for t in tokens if KP_PATTERN.search(_norm_ocr_text(t.text)))
    has_uzunluk = "UZUNLUK" in up
    has_callout = bool(_CALLOUT_ELEV_RE.search(joined))
    has_h_table = bool(re.search(r"(?i)\bH\s*(?:s|e|max|min)\b", joined))
    signals = int(kp_hits >= 4) + int(has_uzunluk) + int(has_callout or has_h_table)
    return signals >= 2


def is_hydrotest_section_profile(tokens: Sequence[OcrToken]) -> bool:
    """Return True when OCR tokens match a graphical Hydrostatic Test Profile sheet (BOTAŞ hatched or Excel chart)."""
    if not tokens:
        return False
    if is_excel_hydrotest_profile(tokens):
        return True
    joined = _norm_ocr_text("\n".join(t.text for t in tokens))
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
        txt = _norm_ocr_text(t.text.strip())
        if not sec_name:
            if m_sec := _SECTION_NUM_RE.search(txt):
                sec_num = _extract_section_num(txt)
                if sec_num is not None:
                    sec_name = f"{sec_num}. BÖLÜM" if "BOLUM" in _ascii_upper(txt) else f"Section {sec_num}"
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


def _extract_uniform_wt_from_text(text_dump: str) -> float | None:
    wt_matches: list[float] = []
    for raw_wt in LABELED_WT_PATTERN.findall(text_dump):
        val = parse_number(raw_wt)
        if val is not None and 2.5 <= val <= 45.0:
            wt_matches.append(round(val, 3))
    unique_wts = sorted(set(wt_matches))
    return unique_wts[0] if len(unique_wts) == 1 else None


def _calibrate_excel_y_axis(
    tokens: Sequence[OcrToken], w: int, h: int
) -> tuple[float, float, float, float, float, float] | None:
    """
    Calibrate z(y) = slope * y + intercept from left-aligned Y-axis numeric ticks.
    Returns (slope, intercept, axis_cx, y_plot_top, y_plot_bot, z_span) or None.
    """
    cands: list[tuple[float, float, float]] = []
    for tok in tokens:
        if not (0.04 * w <= tok.cx <= 0.22 * w and 0.16 * h <= tok.cy <= 0.75 * h):
            continue
        raw = _strip_box_noise(_norm_ocr_text(tok.text))
        if not re.fullmatch(r"-?\d+[.,]\d{2}", raw):
            continue
        val = parse_number(raw)
        if val is not None and -200.0 <= val <= 5000.0:
            cands.append((tok.cx, tok.cy, float(val)))

    if len(cands) < 3:
        return None

    # Find dominant X column for Y-axis tick labels
    best_cluster: list[tuple[float, float, float]] = []
    for cx0, _, _ in cands:
        cl = [c for c in cands if abs(c[0] - cx0) <= 0.025 * w]
        if len(cl) > len(best_cluster):
            best_cluster = cl
    if len(best_cluster) < 3:
        return None

    # Keep unique Y positions sorted top-to-bottom and verify monotonic decrease
    best_cluster.sort(key=lambda c: c[1])
    dedup: list[tuple[float, float, float]] = []
    for item in best_cluster:
        if dedup and abs(item[1] - dedup[-1][1]) <= 0.012 * h:
            continue
        dedup.append(item)
    if len(dedup) < 3:
        return None

    # Filter out any single stray token breaking downward monotonicity
    mono: list[tuple[float, float, float]] = [dedup[0]]
    for item in dedup[1:]:
        if item[2] < mono[-1][2] - 0.1:
            mono.append(item)
    if len(mono) < 3:
        return None

    ys = np.asarray([m[1] for m in mono], dtype=float)
    zs = np.asarray([m[2] for m in mono], dtype=float)
    slope, intercept = np.polyfit(ys, zs, 1)
    if not (-5.0 <= float(slope) <= -0.002):
        return None
    pred = slope * ys + intercept
    ss_res = float(np.sum((zs - pred) ** 2))
    ss_tot = float(np.sum((zs - np.mean(zs)) ** 2))
    r2 = 1.0 - ss_res / max(ss_tot, 1e-9)
    if r2 < 0.99 or float(np.max(np.abs(zs - pred))) > max(1.5, 0.02 * float(np.ptp(zs))):
        return None

    axis_cx = float(np.median([m[0] for m in mono]))
    y_plot_top = float(mono[0][1])
    y_plot_bot = float(mono[-1][1])
    z_span = max(1.0, float(mono[0][2] - mono[-1][2]))
    return (float(slope), float(intercept), axis_cx, y_plot_top, y_plot_bot, z_span)


def _extract_excel_x_axis_kps(
    pil_img: Image.Image,
    upright_tokens: Sequence[OcrToken],
    axis_cx: float,
    y_plot_bot: float,
) -> list[tuple[float, float]]:
    """
    Extract ordered (x_px, kp_m) pairs along the categorical Excel X-axis using both
    upright tokens and a 3x upscaled 270°-CCW (90°-CW) rotated crop of the X-axis strip.
    """
    w, h = pil_img.size
    y_lo = max(0, int(y_plot_bot - 0.015 * h))
    y_hi = min(h, int(y_plot_bot + 0.090 * h))
    x_lo = max(0, int(axis_cx + 0.01 * w))
    x_hi = min(w, int(0.95 * w))

    # Candidate tuple: (x_px, kp_m, is_full_3digit, from_rotated_pass, confidence)
    raw_cands: list[tuple[float, float, bool, bool, float]] = []

    def _add_kp_text(raw_text: str, cx_px: float, from_rot: bool, conf: float) -> None:
        norm = _norm_ocr_text(raw_text)
        matches = list(KP_PATTERN.finditer(norm))
        if not matches:
            return
        if len(matches) == 1:
            m = matches[0]
            kp = _clean_kp_token(m.group(0))
            if kp is not None:
                after_plus = m.group(2).split(".")[0].split(",")[0]
                is_full = len(after_plus) >= 3
                raw_cands.append((cx_px, kp, is_full, from_rot, conf))

    # Pass 1: Upright OCR tokens in X-axis strip
    for tok in upright_tokens:
        if x_lo <= tok.cx <= x_hi and y_lo <= tok.cy <= y_hi:
            _add_kp_text(tok.text, tok.cx, False, tok.confidence)

    # Pass 2: High-res 3x crop rotated 270° CCW (90° CW) so vertical Excel ticks read left-to-right
    if x_hi - x_lo > 40 and y_hi - y_lo > 20:
        crop = pil_img.crop((x_lo, y_lo, x_hi, y_hi))
        scale = 3.0
        up_crop = crop.resize(
            (max(1, int(crop.size[0] * scale)), max(1, int(crop.size[1] * scale))),
            Image.Resampling.LANCZOS,
        )
        rot_crop = up_crop.rotate(270, expand=True)
        rot_toks, _, _ = ocr_pil_image(rot_crop)
        for tok in rot_toks:
            # In rotate(270) of (W_up, H_up), original X maps to tok.cy
            orig_cx = x_lo + tok.cy / scale
            _add_kp_text(tok.text, orig_cx, True, tok.confidence)

    if not raw_cands:
        return []

    # Cluster candidates by X position
    raw_cands.sort(key=lambda c: c[0])
    clusters: list[list[tuple[float, float, bool, bool, float]]] = []
    tol_x = max(14.0, 0.018 * w)
    for c in raw_cands:
        if clusters and abs(c[0] - (sum(it[0] for it in clusters[-1]) / len(clusters[-1]))) <= tol_x:
            clusters[-1].append(c)
        else:
            clusters.append([c])

    # Resolve each X-cluster; detect disagreements between upright and 3x rotated pass
    resolved_clusters: list[list[tuple[float, float, bool, bool, float]]] = []
    for cl in clusters:
        full_only = [c for c in cl if c[2]]
        pool = full_only if full_only else cl
        # Group by rounded KP value inside this cluster
        by_kp: dict[float, list[tuple[float, float, bool, bool, float]]] = {}
        for item in pool:
            k_key = round(item[1], 1)
            by_kp.setdefault(k_key, []).append(item)
        opts: list[tuple[float, float, bool, bool, float]] = []
        for k_val, grp in by_kp.items():
            avg_x = sum(g[0] for g in grp) / len(grp)
            has_rot = any(g[3] for g in grp)
            has_up = any(not g[3] for g in grp)
            max_conf = max(g[4] for g in grp)
            # Score: agreement > rotated 3x pass > upright pass
            priority = (2.0 if (has_rot and has_up) else 0.0) + (1.0 if has_rot else 0.0) + max_conf
            opts.append((avg_x, k_val, True, has_rot, priority))
        opts.sort(key=lambda o: -o[4])
        resolved_clusters.append(opts)

    # Pick strictly increasing monotonic KP sequence across clusters (resolves single-digit OCR glitches like 38+987 vs 39+987)
    chosen: list[tuple[float, float]] = []
    for idx, opts in enumerate(resolved_clusters):
        prev_kp = chosen[-1][1] if chosen else -1e12
        # Look ahead at next cluster's top option to keep bracket valid
        next_kp = 1e12
        for j in range(idx + 1, len(resolved_clusters)):
            nxt_top = resolved_clusters[j][0][1]
            if nxt_top > prev_kp:
                next_kp = nxt_top
                break
        valid = [o for o in opts if prev_kp < o[1] < next_kp]
        if valid:
            chosen.append((valid[0][0], valid[0][1]))
        else:
            valid_gt = [o for o in opts if o[1] > prev_kp]
            if valid_gt:
                chosen.append((valid_gt[0][0], valid_gt[0][1]))

    return chosen


def _parse_excel_summary_table(
    tokens: Sequence[OcrToken],
    w: int,
    h: int,
    y_plot_bot: float,
) -> dict[str, float]:
    """Parse bottom-left summary table (Hs, Hmax, Hmin, He, UZUNLUK) by grouping horizontal rows."""
    table_toks = [
        t
        for t in tokens
        if t.cy >= max(y_plot_bot + 0.02 * h, 0.68 * h) and t.cx <= 0.42 * w
    ]
    if not table_toks:
        return {}

    table_toks.sort(key=lambda t: (t.cy, t.cx))
    rows: list[list[OcrToken]] = []
    for tok in table_toks:
        if rows and abs(tok.cy - (sum(r.cy for r in rows[-1]) / len(rows[-1]))) <= 0.015 * h:
            rows[-1].append(tok)
        else:
            rows.append([tok])

    out: dict[str, float] = {}
    parsed_rows: list[tuple[str, float | None, float]] = []
    for row in rows:
        row.sort(key=lambda t: t.cx)
        row_text = _norm_ocr_text(" ".join(t.text.strip() for t in row))
        up = _ascii_upper(row_text)

        # Extract numeric value from main value column (ignore far-right floating ΔH like 116,01 at cx > 0.31*w)
        val_toks = [t for t in row if t.cx <= 0.31 * w]
        val_num: float | None = None
        if m_u := _UZUNLUK_RE.search(row_text):
            val_num = parse_number(m_u.group(1))
        if val_num is None:
            for t in val_toks:
                cand = _strip_box_noise(_norm_ocr_text(t.text))
                if re.fullmatch(r"-?(?:\d{1,3}(?:\.\d{3})*|\d+)[.,]\d{1,2}", cand):
                    v = parse_number(cand)
                    if v is not None:
                        val_num = v
                        break

        row_cy = sum(t.cy for t in row) / len(row)
        label_key = ""
        if "UZUNLUK" in up:
            label_key = "UZUNLUK"
        elif re.search(r"\bH\s*MAX\b", up):
            label_key = "HMAX"
        elif re.search(r"\bH\s*MIN\b", up):
            label_key = "HMIN"
        elif re.search(r"\bH\s*S\b", up):
            label_key = "HS"
        elif re.search(r"\bH\s*E\b", up):
            label_key = "HE"

        if label_key and val_num is not None:
            out[label_key] = round(val_num, 3)
        parsed_rows.append((label_key, val_num, row_cy))

    # If OCR dropped the 'H e' label, infer it from the unlabeled row between HMIN and UZUNLUK
    if "HE" not in out:
        hmin_y = next((cy for lbl, _, cy in parsed_rows if lbl == "HMIN"), None)
        uz_y = next((cy for lbl, _, cy in parsed_rows if lbl == "UZUNLUK"), None)
        for lbl, val_num, cy in parsed_rows:
            if not lbl and val_num is not None:
                if (hmin_y is None or cy > hmin_y + 0.008 * h) and (uz_y is None or cy < uz_y - 0.008 * h):
                    out["HE"] = round(val_num, 3)
                    break

    return out


def _extract_excel_callouts(tokens: Sequence[OcrToken], w: int, h: int, y_plot_bot: float) -> dict[str, float]:
    """Extract callout box values (Hs, Hmax, Hmin, He, HeHmax, HsHmin) inside the chart."""
    callouts: dict[str, float] = {}
    for tok in tokens:
        if not (0.16 * h <= tok.cy <= y_plot_bot + 0.01 * h and 0.12 * w <= tok.cx <= 0.94 * w):
            continue
        txt = _norm_ocr_text(tok.text.strip())
        # Normalize 'НеHmax=42,86' / 'łmax=293.16' -> standard H labels
        txt_clean = re.sub(r"\s+", " ", txt)
        if m := _CALLOUT_ELEV_RE.search(txt_clean):
            lbl = _ascii_upper(re.sub(r"\s+", "", m.group(1)))
            val = _parse_elev_value(m.group(2))
            if val is None:
                continue
            if "HS" in lbl:
                callouts["HS"] = val
            if "HE" in lbl:
                callouts["HE"] = val
            if "HMAX" in lbl:
                callouts["HMAX"] = val
            if "HMIN" in lbl:
                callouts["HMIN"] = val
    return callouts


def _parse_excel_hydrotest_profile_image(
    pil_img: Image.Image,
    filename: str,
    page_idx: int = 0,
    initial_tokens: list[OcrToken] | None = None,
    raw_rgb_img: Image.Image | None = None,
) -> ParsedSheet:
    """
    Parse Excel-chart scanned hydrotest profile sheets (e.g. Pozantı 'N. BÖLÜM'):
      - Calibrates Y-axis from numeric ticks,
      - Reads vertical X-axis KP ticks via 3x 270°-CCW strip OCR (categorical axis — no linear resampling),
      - Isolates the blue polyline in RGB space to locate every vertex Y,
      - Reads boxed per-vertex pipe elevations with 3x ROI recovery,
      - Cross-validates vertices vs callout boxes vs summary table + UZUNLUK,
      - Emits pipe-elevation-only ElevationPoints (pipe_elev_m == ground_elev_m) + uniform WT from prose note.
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

    # Section title (e.g. '1. BÖLÜM', '5. BÖLÜM') from top header
    sec_name = ""
    for t in tokens:
        if t.cy <= 0.25 * h:
            sec_num = _extract_section_num(_norm_ocr_text(t.text))
            if sec_num is not None:
                sec_name = f"{sec_num}. BÖLÜM" if "BOLUM" in _ascii_upper(t.text) else f"Section {sec_num}"
                break

    calib = _calibrate_excel_y_axis(tokens, w, h)
    if calib is None:
        return ParsedSheet(
            filename=filename,
            file_type="image",
            parser_mode="scanned_hydrotest_excel_profile",
            section_name=sec_name,
            confidence=0.3,
            warnings=[f"{filename} (Sayfa {page_idx + 1}): Y-ekseni yükseklik skalası kalibre edilemedi."],
        )

    slope, intercept, axis_cx, y_plot_top, y_plot_bot, z_span = calib
    kp_ticks = _extract_excel_x_axis_kps(pil_img, tokens, axis_cx, y_plot_bot)
    summary = _parse_excel_summary_table(tokens, w, h, y_plot_bot)
    callouts = _extract_excel_callouts(tokens, w, h, y_plot_bot)

    text_dump = _norm_ocr_text(tokens_to_lines(tokens))
    od_mm = extract_od_mm_from_text(text_dump)
    smys_mpa = parse_number(m.group(1)) if (m := SMYS_PATTERN.search(text_dump)) else None
    grade = m.group(1).upper() if (m := GRADE_PATTERN.search(text_dump)) else None
    if smys_mpa is None and grade is not None:
        smys_mpa = infer_smys_from_grade(grade)
    design_p = parse_number(m.group(1)) if (m := DESIGN_P_PATTERN.search(text_dump)) else None
    uniform_wt_mm = _extract_uniform_wt_from_text(text_dump)

    if len(kp_ticks) < 2:
        warnings.append(f"{filename} (Sayfa {page_idx + 1}, {sec_name or 'Profil'}): X-ekseni KP etiketleri okunamadı.")
        return ParsedSheet(
            filename=filename,
            file_type="image",
            parser_mode="scanned_hydrotest_excel_profile",
            section_name=sec_name,
            od_mm=od_mm,
            default_wall_thickness_mm=uniform_wt_mm,
            smys_mpa=smys_mpa,
            material_grade=grade,
            design_pressure_bar=design_p,
            confidence=0.3,
            warnings=warnings,
        )

    # RGB blue-curve isolation strictly inside the chart box (signatures below y_plot_bot excluded)
    rgb_src = raw_rgb_img if (raw_rgb_img is not None and raw_rgb_img.size == pil_img.size) else pil_img
    arr = np.asarray(rgb_src.convert("RGB"), dtype=np.int16)
    blue_mask = (arr[:, :, 2] - np.maximum(arr[:, :, 0], arr[:, :, 1]) > 22) & (arr[:, :, 2] > 80) & (arr[:, :, 0] < 185)
    py0 = max(0, int(y_plot_top - 0.025 * h))
    py1 = min(h, int(y_plot_bot + 0.010 * h))

    dxs = [kp_ticks[i + 1][0] - kp_ticks[i][0] for i in range(len(kp_ticks) - 1)]
    median_dx = float(np.median(dxs)) if dxs else 0.06 * w

    # Sample blue curve elevation at each vertex X
    z_curve: list[float | None] = []
    y_curve_px: list[float | None] = []
    for x_px, _kp in kp_ticks:
        xi0 = max(0, int(round(x_px - 5)))
        xi1 = min(w, int(round(x_px + 6)))
        sub = blue_mask[py0:py1, xi0:xi1]
        ys_hit, _ = np.where(sub)
        if len(ys_hit) == 0:
            # Widen slightly if marker gap occurs right at tick center
            xi0w = max(0, int(round(x_px - 12)))
            xi1w = min(w, int(round(x_px + 13)))
            ys_hit, _ = np.where(blue_mask[py0:py1, xi0w:xi1w])
        if len(ys_hit) > 0:
            ym = float(py0 + np.median(ys_hit))
            y_curve_px.append(ym)
            z_curve.append(float(slope * ym + intercept))
        else:
            y_curve_px.append(None)
            z_curve.append(None)

    # Collect boxed numeric elevation tokens inside the plot area (excluding Y-axis, X-axis, and H* callouts)
    box_nums: list[tuple[float, float, float, float]] = []
    for tok in tokens:
        if not (axis_cx + 0.025 * w <= tok.cx <= 0.94 * w and py0 - 0.02 * h <= tok.cy <= y_plot_bot + 0.008 * h):
            continue
        raw = _norm_ocr_text(tok.text.strip())
        if _CALLOUT_ELEV_RE.search(raw) or KP_PATTERN.search(raw) or "+" in raw:
            continue
        stripped = _strip_box_noise(raw)
        if not re.fullmatch(r"-?\d+[.,]\d{1,2}", stripped):
            continue
        val = _parse_elev_value(stripped)
        if val is not None:
            box_nums.append((tok.cx, tok.cy, val, tok.confidence))

    # Match each vertex to its boxed elevation label; run 3x ROI recovery where missing
    elev_tol = max(2.8, 0.06 * z_span)
    points: list[ElevationPoint] = []
    used_boxes: set[int] = set()

    for idx, (x_px, kp_m) in enumerate(kp_ticks):
        yc = y_curve_px[idx]
        zc = z_curve[idx]

        best_bi: int | None = None
        best_dist = 1e9
        for bi, (bx, by, bval, _bconf) in enumerate(box_nums):
            if bi in used_boxes:
                continue
            dx = abs(bx - x_px)
            if dx > 0.44 * median_dx:
                continue
            if yc is not None:
                dy = abs(by - yc)
                if dy > 0.075 * h:
                    continue
                if zc is not None and abs(bval - zc) > elev_tol:
                    continue
                dist = dx + 1.5 * dy
            else:
                dist = dx
            if dist < best_dist:
                best_dist = dist
                best_bi = bi

        z_pipe: float | None = None
        pt_conf = 0.97

        if best_bi is not None:
            used_boxes.add(best_bi)
            z_pipe = box_nums[best_bi][2]
        elif yc is not None:
            # Targeted 3x ROI recovery around (x_px, yc)
            rx0 = max(int(axis_cx + 0.02 * w), int(round(x_px - 0.68 * median_dx)))
            rx1 = min(w, int(round(x_px + 0.68 * median_dx)))
            ry0 = max(0, int(round(yc - 0.075 * h)))
            ry1 = min(int(y_plot_bot + 0.01 * h), int(round(yc + 0.075 * h)))
            if rx1 - rx0 >= 24 and ry1 - ry0 >= 20:
                roi = pil_img.crop((rx0, ry0, rx1, ry1))
                roi_up = roi.resize((roi.size[0] * 3, roi.size[1] * 3), Image.Resampling.LANCZOS)
                roi_up = ImageEnhance.Contrast(ImageOps.autocontrast(roi_up, cutoff=1)).enhance(1.3)
                roi_toks, _, _ = ocr_pil_image(roi_up)
                roi_cands: list[tuple[float, float]] = []
                for rt in roi_toks:
                    rraw = _norm_ocr_text(rt.text.strip())
                    if _CALLOUT_ELEV_RE.search(rraw) or KP_PATTERN.search(rraw) or "+" in rraw:
                        continue
                    rstr = _strip_box_noise(rraw)
                    if not re.fullmatch(r"-?\d+[.,]\d{1,2}", rstr):
                        continue
                    rv = _parse_elev_value(rstr)
                    if rv is not None and (zc is None or abs(rv - zc) <= elev_tol):
                        rcx = rx0 + rt.cx / 3.0
                        rcy = ry0 + rt.cy / 3.0
                        roi_cands.append((abs(rcx - x_px) + 1.5 * abs(rcy - yc), rv))
                if roi_cands:
                    roi_cands.sort(key=lambda p: p[0])
                    z_pipe = roi_cands[0][1]
                    pt_conf = 0.94

        if z_pipe is None and zc is not None:
            z_pipe = round(zc, 2)
            pt_conf = 0.84

        if z_pipe is not None:
            points.append(
                ElevationPoint(
                    kp_m=round(kp_m, 3),
                    ground_elev_m=round(z_pipe, 3),
                    pipe_elev_m=round(z_pipe, 3),
                    source_file=filename,
                    confidence=pt_conf,
                )
            )

    points.sort(key=lambda p: p.kp_m)

    # 3-way Cross-Validation: Chart vertices vs Summary Table vs Callout Boxes + UZUNLUK
    sec_tag = f"{filename} ({sec_name or f'Sayfa {page_idx + 1}'})"
    if len(points) >= 2:
        pts_len = points[-1].kp_m - points[0].kp_m
        if "UZUNLUK" in summary and abs(pts_len - summary["UZUNLUK"]) > 2.0:
            warnings.append(
                f"{sec_tag}: KP uzunluğu ({pts_len:.2f} m) ile tablo UZUNLUK ({summary['UZUNLUK']:.2f} m) "
                f"arasında {abs(pts_len - summary['UZUNLUK']):.2f} m fark var."
            )

        pts_hs = points[0].effective_elevation_m()
        pts_he = points[-1].effective_elevation_m()
        pts_min_pt = min(points, key=lambda p: p.effective_elevation_m())
        pts_max_pt = max(points, key=lambda p: p.effective_elevation_m())
        pts_hmin = pts_min_pt.effective_elevation_m()
        pts_hmax = pts_max_pt.effective_elevation_m()

        checks = [
            ("Hs", pts_hs, points[0].kp_m, summary.get("HS"), callouts.get("HS")),
            ("He", pts_he, points[-1].kp_m, summary.get("HE"), callouts.get("HE")),
            ("Hmin", pts_hmin, pts_min_pt.kp_m, summary.get("HMIN"), callouts.get("HMIN")),
            ("Hmax", pts_hmax, pts_max_pt.kp_m, summary.get("HMAX"), callouts.get("HMAX")),
        ]
        for field_lbl, g_val, g_kp, tbl_val, cal_val in checks:
            if tbl_val is not None and abs(g_val - tbl_val) > 0.05:
                diff = abs(g_val - tbl_val)
                dp_bar = diff * 0.098
                kp_km = int(g_kp // 1000)
                kp_rem = g_kp - kp_km * 1000
                warnings.append(
                    f"{sec_tag}: Grafik {field_lbl} ({g_val:.2f} m @ {kp_km}+{kp_rem:03.0f}) ile "
                    f"özet tablo {field_lbl} ({tbl_val:.2f} m) arasında {diff:.2f} m ({dp_bar:.2f} bar) fark var; "
                    f"doğrulanmış grafik köşe kotu ({g_val:.2f} m) esas alındı."
                )
            if cal_val is not None and abs(g_val - cal_val) > 0.05:
                diff = abs(g_val - cal_val)
                dp_bar = diff * 0.098
                warnings.append(
                    f"{sec_tag}: Grafik {field_lbl} ({g_val:.2f} m) ile çağrı kutusu {field_lbl} "
                    f"({cal_val:.2f} m) arasında {diff:.2f} m ({dp_bar:.2f} bar) tutarsızlık tespit edildi "
                    f"(yazım/kopyalama hatası olabilir); grafik değeri ({g_val:.2f} m) korundu."
                )

    wt_segs: list[WallThicknessSegment] = []
    if uniform_wt_mm is not None and len(points) >= 2 and points[-1].kp_m > points[0].kp_m:
        wt_segs.append(
            WallThicknessSegment(
                start_kp_m=round(points[0].kp_m, 3),
                end_kp_m=round(points[-1].kp_m, 3),
                wall_thickness_mm=round(uniform_wt_mm, 3),
                confidence=0.94,
            )
        )

    mean_conf = round(sum(p.confidence for p in points) / len(points), 3) if points else 0.3

    return ParsedSheet(
        filename=filename,
        file_type="image",
        parser_mode="scanned_hydrotest_excel_profile",
        section_name=sec_name,
        points=points,
        wt_segments=wt_segs,
        od_mm=od_mm,
        default_wall_thickness_mm=uniform_wt_mm,
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
        confidence=mean_conf,
        warnings=warnings,
    )


def parse_hydrotest_section_profile_image(
    pil_img: Image.Image,
    filename: str,
    page_idx: int = 0,
    initial_tokens: list[OcrToken] | None = None,
    raw_rgb_img: Image.Image | None = None,
) -> ParsedSheet:
    """
    Parse a Hydrostatic Test Profile sheet (either BOTAŞ hatched-polygon 'Section N' or Excel-chart 'N. BÖLÜM'):
      - Extracts pipe elevation points (pipe_elev_m; no separate ground elevation needed),
      - Extracts OD, WT (strip or prose fallback), and emits cross-validation warnings.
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

    if is_excel_hydrotest_profile(tokens):
        return _parse_excel_hydrotest_profile_image(
            pil_img,
            filename,
            page_idx=page_idx,
            initial_tokens=tokens,
            raw_rgb_img=raw_rgb_img,
        )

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
                        pipe_elev_m=round(z_val, 3),
                        source_file=filename,
                        confidence=0.90,
                    )
                )

    # Inject exact OCR anchors (authoritative pipe elevations at exact EM chainages)
    for a_kp, _, a_z, _, _ in anchors:
        if not any(abs(p.kp_m - a_kp) <= 0.1 for p in points):
            points.append(
                ElevationPoint(
                    kp_m=round(a_kp, 2),
                    ground_elev_m=round(a_z, 3),
                    pipe_elev_m=round(a_z, 3),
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

    text_dump = _norm_ocr_text(tokens_to_lines(tokens))
    od_mm = extract_od_mm_from_text(text_dump)
    smys_mpa = parse_number(m.group(1)) if (m := SMYS_PATTERN.search(text_dump)) else None
    grade = m.group(1).upper() if (m := GRADE_PATTERN.search(text_dump)) else None
    if smys_mpa is None and grade is not None:
        smys_mpa = infer_smys_from_grade(grade)
    design_p = parse_number(m.group(1)) if (m := DESIGN_P_PATTERN.search(text_dump)) else None
    uniform_wt_mm = _extract_uniform_wt_from_text(text_dump)
    if not wt_segs and uniform_wt_mm is not None and start_em is not None and end_em is not None and end_em > start_em:
        wt_segs.append(
            WallThicknessSegment(
                start_kp_m=round(start_em, 3),
                end_kp_m=round(end_em, 3),
                wall_thickness_mm=round(uniform_wt_mm, 3),
                confidence=0.90,
            )
        )
    default_wt_mm = wt_segs[0].wall_thickness_mm if wt_segs else uniform_wt_mm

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
        default_wall_thickness_mm=default_wt_mm,
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
        confidence=mean_conf,
        warnings=warnings,
    )
