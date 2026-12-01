from __future__ import annotations

from dataclasses import dataclass
import re
from pydantic import BaseModel, Field

from section_engine.domain.models import (
    ElevationPoint,
    FeatureType,
    HorizontalCurve,
    LocationClassZone,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
)

KP_PATTERN = re.compile(r"(?<!\d)(-?\d{1,3})\s*\+\s*(\d{1,3}(?:[.,]\d+)?)")
WT_PATTERN = re.compile(
    r"(?i)(?:wt|w\.t\.|s\.t\.|et\s*kal[ıi]nl[ıi][ğg][ıi]|wall\s*thickness)?\s*[:=]?\s*(?<![\d.,])(\d{1,2}(?:[.,]\d{1,2})?)\s*mm\b"
)
LABELED_WT_PATTERN = re.compile(
    r"(?i)(?:wt|w\.t\.|s\.t\.|et\s*kal[ıi]nl[ıi][ğg\u00b7]?[ıi]|kal[ıi]nl[ıi][ğg\u00b7]?[ıi]|wall\s*thickness)\s*[:=]?\s*(?<![\d.,])(\d{1,2}(?:[.,]\d{1,2})?)\s*mm\b"
)
OD_PATTERN = re.compile(
    r"(?i)(?:od|d[ıi][şs]\s*[çc]ap|pipe\s*diameter|dp(?:\s*\([^)]+\))?)\s*[:=]?\s*(?:\d+\s*[\"”]\s*\()?\s*(\d{2,4}(?:[.,]\d{1,2})?)\s*mm"
)
SMYS_PATTERN = re.compile(r"(?i)smys\s*[:=]?\s*(\d{3}(?:[.,]\d+)?)\s*mpa")
GRADE_PATTERN = re.compile(
    r"(?i)\b("
    r"API[\s\-]*5L\s*(?:PSL\s*[12]\s*)?(?:GR\.?\s*B|GRADE\s*B|B(?=\b)|L\s*\d{3}[A-Z]?|X\s*\d{2}[A-Z]?)"
    r"|API[\s\-]+X\s*\d{2}[A-Z]?"
    r"|X(?:42|46|52|56|60|65|70|80)[A-Z]?"
    r"|L(?:245|290|320|360|390|415|450|485|555)[A-Z]?"
    r")\b"
)
DESIGN_P_PATTERN = re.compile(
    r"(?i)(?:\b(?:dizayn|tasar[ıi]m|design|[ıi][şs]letme|operating)\s*(?:bas[ıi]nc[ıi]|pressure|p)|(?:maop|mop|dp))"
    r"\s*[:=]?\s*(\d{1,3}(?:[.,]\d+)?)\s*bar(?:g)?\b"
)
CLASS_PATTERN = re.compile(
    r"(?i)(?:\bclass|\b(?:lokasyon|b[öo]lge|hat|tasar[ıi]m|location)\s*s[ıi]n[ıi]f[ıi]?)\s*[:=\-]?\s*([1-4])(?:\s*[&,/]\s*([1-4]))?\b"
)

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

API_5L_GRADE_SMYS_MPA: dict[str, float] = {
    "B": 245.0,
    "L245": 245.0,
    "X42": 290.0,
    "L290": 290.0,
    "X46": 320.0,
    "L320": 320.0,
    "X52": 360.0,
    "L360": 360.0,
    "X56": 390.0,
    "L390": 390.0,
    "X60": 415.0,
    "L415": 415.0,
    "X65": 450.0,
    "L450": 450.0,
    "X70": 485.0,
    "L485": 485.0,
    "X80": 555.0,
    "L555": 555.0,
}

_OD_INCH_SYMBOL_RE = re.compile(r'(?i)(?:Ø|∅)\s*(\d{1,2})\s*(?:"|”|\'\'|″|inch\b|inç\b)')
_OD_CAP_INCH_RE = re.compile(
    r'(?i)(?:d[ıi][şs]\s*[çc]ap|boru\s*[çc]ap[ıi]|[çc]ap|cap|od)\s*[:=]?\s*(\d{1,2})\s*(?:"|”|\'\'|″|inch\b|inç\b)'
)
_OD_PIPELINE_INCH_RE = re.compile(
    r'(?i)(\d{1,2})\s*(?:"|”|\'\'|″|inch\b|inç\b)\s*(?:gas\s+pipeline|pipeline|do[ğg]al\s*gaz|boru\s*hatt[ıi]|dgbh|api\s*5l|api\s*x)'
)


def infer_smys_from_grade(grade: str | None) -> float | None:
    """Map API 5L / ISO 3183 steel grade strings (e.g. 'API-5L X 46', 'API X65M', 'Gr.B') to SMYS (MPa)."""
    if not grade:
        return None
    up = re.sub(r"\b([XL])\s+(\d{2,3})([A-Z]?)\b", r"\1\2\3", grade.upper())
    m_xl = re.search(r"\b([XL]\d{2,3})[A-Z]?\b", up)
    if m_xl:
        return API_5L_GRADE_SMYS_MPA.get(m_xl.group(1))
    if re.search(r"\b(?:GR\.?\s*B|GRADE\s*B|PSL\s*[12]\s*B|5L\s*B)\b", up) or up.strip() == "B":
        return API_5L_GRADE_SMYS_MPA["B"]
    return None


_MOJIBAKE_TRANS = str.maketrans(
    {
        "Ý": "İ",
        "ý": "ı",
        "Þ": "Ş",
        "þ": "ş",
        "Ð": "Ğ",
        "ð": "ğ",
    }
)


def normalize_turkish_mojibake(text: str) -> str:
    """Repair legacy AutoCAD / Win-1254 Turkish font mojibake inside extracted PDF text."""
    if not text:
        return ""
    fixed = text.translate(_MOJIBAKE_TRANS)
    # Em-dash and dot-above glyphs embedded inside words in legacy Turkish CAD SHX/TTF fonts
    fixed = re.sub(
        r"(?<=[A-ZÇĞİÖŞÜ])—(?=[A-ZÇĞİÖŞÜ])",
        "Ğ",
        fixed,
    )
    fixed = re.sub(
        r"(?<=[A-Za-zÇĞİÖŞÜçğıöşü])—(?=[A-Za-zÇĞİÖŞÜçğıöşü])",
        "ğ",
        fixed,
    )
    fixed = re.sub(
        r"(?<=[A-ZÇĞİÖŞÜ])˙(?=[A-ZÇĞİÖŞÜ])",
        "Ç",
        fixed,
    )
    fixed = re.sub(
        r"(?<=[A-Za-zÇĞİÖŞÜçğıöşü])˙(?=[A-Za-zÇĞİÖŞÜçğıöşü])",
        "ç",
        fixed,
    )
    return fixed


def extract_od_mm_from_lines(lines: list[str]) -> float | None:
    """Extract main pipeline OD (mm) from explicit mm strings or nominal inch annotations across text lines."""
    for t in lines:
        m = OD_PATTERN.search(t)
        if m:
            val = parse_number(m.group(1))
            if val and 50.0 <= val <= 2000.0:
                return val

    sym_hits: list[int] = []
    cap_hits: list[int] = []
    pipe_hits: list[int] = []
    for t in lines:
        up = t.upper()
        if "ÖLÇÜLERİ" in up or "OLCULERI" in up or "<" in t or ">" in t:
            continue
        for m in _OD_INCH_SYMBOL_RE.finditer(t):
            inch_val = int(m.group(1))
            if 4 <= inch_val <= 60:
                sym_hits.append(inch_val)
        for m in _OD_CAP_INCH_RE.finditer(t):
            inch_val = int(m.group(1))
            if 4 <= inch_val <= 60:
                cap_hits.append(inch_val)
        for m in _OD_PIPELINE_INCH_RE.finditer(t):
            inch_val = int(m.group(1))
            if 4 <= inch_val <= 60:
                pipe_hits.append(inch_val)

    chosen_inch = (
        (max(sym_hits) if sym_hits else None)
        or (max(cap_hits) if cap_hits else None)
        or (max(pipe_hits) if pipe_hits else None)
    )
    if chosen_inch is not None:
        return INCH_TO_MM.get(chosen_inch, round(chosen_inch * 25.4, 1))
    return None


def extract_od_mm_from_text(text: str) -> float | None:
    """Extract main pipeline OD (mm) from a multi-line text block."""
    if not text:
        return None
    return extract_od_mm_from_lines(text.splitlines())


def is_interdistance_or_depth_band(vals: list[float]) -> bool:
    """Detect constant spacing (~20 m) or shallow trench depth bands so they are never mistaken for elevations."""
    if not vals:
        return True
    svals = sorted(vals)
    n = len(svals)
    median_v = svals[n // 2]
    p15 = svals[int(0.15 * (n - 1))]
    p85 = svals[int(0.85 * (n - 1))]
    spread = svals[-1] - svals[0]
    if median_v < 30.0 and spread <= 0.5:
        return True
    if n >= 6 and (p85 - p15) <= 0.6 and 0.0 <= svals[0] and median_v <= 105.0:
        return True
    if n >= 10 and svals[0] >= 18.0 and p15 >= 19.5 and median_v <= 22.0 and svals[-1] <= 26.0 and (p85 - p15) <= 2.5:
        return True
    return False


def parse_number(raw: str) -> float | None:
    """Parse Turkish or English formatted number cleanly."""
    if not raw:
        return None
    s = raw.strip().replace("\u00a0", "").replace(" ", "")
    s = re.sub(r"[^0-9.,+\-]", "", s)
    if not s or s in {"-", "+", ".", ","}:
        return None
    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse_kp_to_m(raw: str) -> float | None:
    """Parse K+MMM(.mm) chainage string into meters."""
    if not raw:
        return None
    cleaned = raw.strip().replace("%%U", "").replace("%%u", "")
    m = KP_PATTERN.search(cleaned)
    if not m:
        return None
    km_tok = m.group(1)
    km = int(km_tok)
    rem_str = m.group(2).replace(",", ".")
    try:
        rem = float(rem_str)
    except ValueError:
        return None
    sign = -1.0 if km_tok.startswith("-") else 1.0
    return sign * (abs(km) * 1000.0 + rem)


def classify_feature_text(text: str) -> tuple[FeatureType, bool, bool] | None:
    """Classify a CAD/PDF feature label using word-boundary regexes to avoid substring false positives."""
    if not text:
        return None
    stripped = text.strip()
    if len(stripped) > 140 or re.match(r"^\s*\d+\.\s*\t", text):
        return None
    if re.search(r"\.{4,}|\blm\s*-\s*\.{2,}", text, re.I):
        return None
    low = text.replace("İ", "i").replace("I", "ı").lower().replace("\u0307", "")
    low = re.sub(r"[_\-\u2010\u2011]+", " ", low).strip()
    if not low:
        return None
    if re.search(r"\b(?:lejant|semboller|legend)\b", low):
        return None
    if re.search(r"\b(?:bkz\.?|kurum\s+g[öo]r[üu][şs]leri|raporu\s+ile|bak[ıi]n[ıi]z)\b", low):
        return None
    if re.search(r"\b(?:pig|launcher|receiver|pig istasyon\w*)\b", low):
        return ("pig_station", True, False)
    if re.search(r"\b(?:vana\w*|valve\w*|mlv|block valve|hat vanas\w*)\b", low):
        return ("valve_station", True, False)
    if re.search(r"\b(?:hdd|yatay sondaj|directional)\b", low):
        return ("hdd", False, True)
    if re.search(r"\b(?:demiryol\w*|railway|tren|ddyol)\b", low):
        return ("railway", False, True)
    if re.search(r"\b(?:otoyol\w*|karayol\w*|highway|devlet yolu|asfalt yol)\b", low):
        return ("highway", False, True)
    if re.search(r"\b(?:sulu dere|nehir|akarsu|ırmak|irmak|çay|cay|stream|river)\b", low):
        return ("wet_stream", False, True)
    if re.search(r"\b(?:kuru dere|dere|kanal|canal|channel|bot typ pl 30)\b", low):
        return ("dry_stream", False, True)
    if re.search(r"\b(?:toprak yol|road|yol|yolu|bot typ pl 20)\b", low):
        return ("road", False, True)
    return None


def deduplicate_features(
    features: list[SpecialFeature], kp_tol_m: float = 45.0
) -> list[SpecialFeature]:
    """Merge duplicate same-type feature detections lying within `kp_tol_m` along the pipeline."""
    if len(features) <= 1:
        return list(features)
    ordered = sorted(
        features,
        key=lambda f: (
            0.5 * (f.kp_start_m + f.kp_end_m),
            -(1 if KP_PATTERN.search(f.name) else 0),
            -f.confidence,
            -len(f.name),
        ),
    )
    merged: list[SpecialFeature] = []
    for feat in ordered:
        mid = 0.5 * (feat.kp_start_m + feat.kp_end_m)
        match_idx = None
        for idx, existing in enumerate(merged):
            if existing.feature_type != feat.feature_type:
                continue
            ex_mid = 0.5 * (existing.kp_start_m + existing.kp_end_m)
            if abs(mid - ex_mid) <= kp_tol_m:
                match_idx = idx
                break
        if match_idx is None:
            merged.append(feat)
            continue
        cur = merged[match_idx]
        cur_has_kp = bool(KP_PATTERN.search(cur.name))
        new_has_kp = bool(KP_PATTERN.search(feat.name))
        prefer_new = (new_has_kp and not cur_has_kp) or (
            new_has_kp == cur_has_kp and (feat.confidence, len(feat.name)) > (cur.confidence, len(cur.name))
        )
        winner = feat if prefer_new else cur
        loser = cur if prefer_new else feat
        merged[match_idx] = SpecialFeature(
            kp_start_m=round(min(cur.kp_start_m, feat.kp_start_m), 1),
            kp_end_m=round(max(cur.kp_end_m, feat.kp_end_m), 1),
            feature_type=winner.feature_type,
            name=winner.name,
            typical_ref=winner.typical_ref or loser.typical_ref,
            force_split=winner.force_split if (winner.force_split == loser.force_split) else (winner.force_split or loser.force_split),
            forbid_header=winner.forbid_header or loser.forbid_header,
            isolate_pretest=winner.isolate_pretest or loser.isolate_pretest,
            confidence=max(cur.confidence, feat.confidence),
        )
    return merged


def sanitize_profile_points(
    points: list[ElevationPoint], filename: str
) -> tuple[list[ElevationPoint], list[str]]:
    """Remove gross OCR/fallback KP and elevation outliers while preserving legitimate terrain relief."""
    if not points:
        return ([], [])
    pts = sorted(points, key=lambda p: p.kp_m)
    warnings: list[str] = []
    dropped_kp = 0
    dropped_elev = 0

    if len(pts) >= 6 and (pts[-1].kp_m - pts[0].kp_m) > 30_000.0:
        # Keep the dominant 25 km cluster when stray coordinates/numbers inject phantom KPs (e.g. 990+002)
        kps = [p.kp_m for p in pts]
        best_range: tuple[int, float, float] = (0, kps[0], kps[-1])
        j = 0
        for i in range(len(kps)):
            while j < len(kps) and kps[j] - kps[i] <= 25_000.0:
                j += 1
            cnt = j - i
            if cnt > best_range[0]:
                best_range = (cnt, kps[i] - 500.0, kps[j - 1] + 500.0)
        if best_range[0] >= max(5, int(len(pts) * 0.55)):
            filtered = [p for p in pts if best_range[1] <= p.kp_m <= best_range[2]]
            dropped_kp = len(pts) - len(filtered)
            pts = filtered

    if len(pts) >= 6:
        elevs = sorted(p.ground_elev_m for p in pts)
        n = len(elevs)
        med_e = elevs[n // 2]
        q1_e = elevs[n // 4]
        q3_e = elevs[(3 * n) // 4]
        iqr_e = max(1.0, q3_e - q1_e)
        max_dev = max(250.0, 4.0 * iqr_e)
        elev_filtered: list[ElevationPoint] = []
        for p in pts:
            if abs(p.ground_elev_m) < 1e-6 and med_e > 20.0:
                dropped_elev += 1
                continue
            if abs(p.ground_elev_m - med_e) > max_dev:
                dropped_elev += 1
                continue
            elev_filtered.append(p)
        if len(elev_filtered) >= 3:
            pts = elev_filtered

    if len(pts) >= 5:
        keep_mask = [True] * len(pts)
        for i in range(1, len(pts) - 1):
            dx1 = pts[i].kp_m - pts[i - 1].kp_m
            dx2 = pts[i + 1].kp_m - pts[i].kp_m
            if dx1 > 15.0 and dx2 > 15.0:
                s1 = (pts[i].ground_elev_m - pts[i - 1].ground_elev_m) / dx1
                s2 = (pts[i + 1].ground_elev_m - pts[i].ground_elev_m) / dx2
                if abs(s1) > 1.5 and abs(s2) > 1.5 and (s1 * s2) < 0.0:
                    keep_mask[i] = False
                    dropped_elev += 1
        pts = [p for p, keep in zip(pts, keep_mask) if keep]

    for p in pts:
        if p.pipe_elev_m is not None and abs(p.pipe_elev_m - p.ground_elev_m) > 50.0:
            p.pipe_elev_m = None

    if dropped_kp or dropped_elev:
        warnings.append(
            f"{filename}: Aykırı değer filtresi {dropped_kp} hatalı KP ve {dropped_elev} hatalı kot noktasını temizledi."
        )
    return (pts, warnings)


@dataclass
class OcrToken:
    text: str
    confidence: float
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def cx(self) -> float:
        return 0.5 * (self.x0 + self.x1)

    @property
    def cy(self) -> float:
        return 0.5 * (self.y0 + self.y1)


def extract_profile_from_tokens(
    tokens: list[OcrToken],
    filename: str,
) -> tuple[list[ElevationPoint], list[LocationClassZone], list[WaterSourcePoint], list[SpecialFeature], float]:
    """
    Reconstruct horizontal Y-bands and X-column KP->Elevation alignments from 2D OCR/PDF tokens.
    Falls back cleanly if no horizontal KP band exists.
    """
    if not tokens:
        return ([], [], [], [], 0.0)

    kp_tokens: list[tuple[OcrToken, float]] = []
    for tok in tokens:
        kp = parse_kp_to_m(tok.text)
        if kp is not None:
            kp_tokens.append((tok, kp))

    if len(kp_tokens) < 3:
        return ([], [], [], [], 0.0)

    # Cluster KP tokens sharing a horizontal Y-band (within max(18 px, 1.5 * median height))
    heights = sorted((t.y1 - t.y0) for t, _ in kp_tokens if t.y1 > t.y0)
    tol_y = max(18.0, (heights[len(heights) // 2] * 1.8) if heights else 18.0)

    kp_rows: list[list[tuple[OcrToken, float]]] = []
    for item in sorted(kp_tokens, key=lambda pair: pair[0].cy):
        placed = False
        for row in kp_rows:
            if abs(item[0].cy - row[0][0].cy) <= tol_y:
                row.append(item)
                placed = True
                break
        if not placed:
            kp_rows.append([item])

    best_kp_row = max(kp_rows, key=len)
    if len(best_kp_row) < 3:
        return ([], [], [], [], 0.0)
    best_kp_row.sort(key=lambda pair: pair[0].cx)

    # Determine characteristic X spacing to align numeric elevation rows above/below KP band
    x_spans = [
        best_kp_row[i + 1][0].cx - best_kp_row[i][0].cx
        for i in range(len(best_kp_row) - 1)
        if best_kp_row[i + 1][0].cx > best_kp_row[i][0].cx + 2.0
    ]
    tol_x = max(25.0, min(90.0, (sum(x_spans) / len(x_spans)) * 0.35)) if x_spans else 35.0
    kp_band_y = sum(t.cy for t, _ in best_kp_row) / len(best_kp_row)

    # Collect numeric elevation candidate tokens near profile table (exclude KP tokens themselves)
    kp_tok_ids = {id(t) for t, _ in best_kp_row}
    num_tokens: list[tuple[OcrToken, float]] = []
    for tok in tokens:
        if id(tok) in kp_tok_ids or "+" in tok.text:
            continue
        if abs(tok.cy - kp_band_y) <= tol_y * 0.7:
            continue
        val = parse_number(tok.text)
        if val is not None and -100.0 <= val <= 3500.0:
            num_tokens.append((tok, val))

    # Cluster numeric rows in Y
    elev_rows: list[list[tuple[OcrToken, float]]] = []
    for item in sorted(num_tokens, key=lambda pair: pair[0].cy):
        placed = False
        for row in elev_rows:
            if abs(item[0].cy - row[0][0].cy) <= tol_y:
                row.append(item)
                placed = True
                break
        if not placed:
            elev_rows.append([item])

    # Pair KP row columns with best-aligned elevation rows
    points: list[ElevationPoint] = []
    confs: list[float] = []
    col_matches: dict[int, list[tuple[float, float, float]]] = {i: [] for i in range(len(best_kp_row))}
    for row in elev_rows:
        if len(row) < max(2, len(best_kp_row) // 3):
            continue
        row_y = sum(t.cy for t, _ in row) / len(row)
        if abs(row_y - kp_band_y) > 350.0:
            continue
        for tok, val in row:
            best_i = min(range(len(best_kp_row)), key=lambda i: abs(best_kp_row[i][0].cx - tok.cx))
            if abs(best_kp_row[best_i][0].cx - tok.cx) <= tol_x:
                col_matches[best_i].append((row_y, val, tok.confidence))

    for i, (kp_tok, kp_val) in enumerate(best_kp_row):
        vals = sorted(col_matches[i], key=lambda item: item[0])
        if not vals:
            continue
        g_elev = vals[0][1]
        p_elev = vals[1][1] if len(vals) > 1 and abs(vals[1][1] - g_elev) <= 15.0 else None
        c_here = min(1.0, max(0.3, 0.5 * (kp_tok.confidence + vals[0][2])))
        confs.append(c_here)
        points.append(
            ElevationPoint(
                kp_m=round(kp_val, 2),
                ground_elev_m=round(g_elev, 3),
                pipe_elev_m=round(p_elev, 3) if p_elev is not None else None,
                source_file=filename,
                confidence=round(c_here, 3),
            )
        )

    avg_conf = sum(confs) / len(confs) if confs else 0.0
    return (points, [], [], [], round(avg_conf, 3))


class SheetSummary(BaseModel):
    filename: str
    file_type: str
    min_kp_m: float | None = None
    max_kp_m: float | None = None
    point_count: int = 0
    wt_segment_count: int = 0
    feature_count: int = 0
    curve_count: int = 0
    confidence: float = 1.0
    parser_mode: str = ""
    warnings: list[str] = Field(default_factory=list)


class ParsedSheet(BaseModel):
    filename: str
    file_type: str
    parser_mode: str
    points: list[ElevationPoint] = Field(default_factory=list)
    wt_segments: list[WallThicknessSegment] = Field(default_factory=list)
    class_zones: list[LocationClassZone] = Field(default_factory=list)
    features: list[SpecialFeature] = Field(default_factory=list)
    water_sources: list[WaterSourcePoint] = Field(default_factory=list)
    horizontal_curves: list[HorizontalCurve] = Field(default_factory=list)
    od_mm: float | None = None
    smys_mpa: float | None = None
    material_grade: str | None = None
    design_pressure_bar: float | None = None
    default_location_class: int | None = None
    confidence: float = 1.0
    warnings: list[str] = Field(default_factory=list)

    def to_summary(self) -> SheetSummary:
        kps = [p.kp_m for p in self.points]
        return SheetSummary(
            filename=self.filename,
            file_type=self.file_type,
            min_kp_m=min(kps) if kps else None,
            max_kp_m=max(kps) if kps else None,
            point_count=len(self.points),
            wt_segment_count=len(self.wt_segments),
            feature_count=len(self.features),
            curve_count=len(self.horizontal_curves),
            confidence=round(self.confidence, 3),
            parser_mode=self.parser_mode,
            warnings=self.warnings,
        )
