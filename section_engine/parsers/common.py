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
    r"(?i)(?:(?:wt|w\.t\.|s\.t\.|et\s*kal[ıi]nl[ıi][ğg\u00b7]?[ıi]|kal[ıi]nl[ıi][ğg\u00b7]?[ıi]|wall\s*thickness)|(?<![a-zA-Z])t)\s*[:=]?\s*(?<![\d.,])(\d{1,2}(?:[.,]\d{1,2})?)\s*mm\b"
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
    r'(?i)(?<!\d)(\d{1,2})\s*(?:"|”|\'\'|’’|″|′′|inch\b|inç\b)\s*(?:[^\n]{0,60}?\b)?(?:gas\s+pipeline|pipeline|do[ğg]al\s*gaz|boru\s*hatt[ıi]|dgbh|api\s*5l|api\s*x)'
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
    if n >= 10 and p15 >= 19.2 and median_v <= 22.5 and p85 <= 24.0 and (p85 - p15) <= 2.5:
        return True
    near_20 = sum(1 for v in svals if 19.7 <= v <= 20.8)
    if n >= 10 and near_20 >= int(0.45 * n) and p85 <= 21.5:
        return True
    if n >= 10 and p15 >= 0.5 and median_v <= 3.5 and p85 <= 4.5 and (p85 - p15) <= 2.5:
        return True
    return False


def parse_number(raw: str) -> float | None:
    """Parse Turkish or English formatted number cleanly."""
    if not raw:
        return None
    s = raw.strip().replace("\u00a0", "").replace(" ", "").replace("\u201a", ",").replace("\u00b8", ",")
    s = re.sub(r"[^0-9.,+\-]", "", s)
    s = s.rstrip(".,")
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
    if re.search(
        r"\b(?:yol\s+dolgusu|kamula[şs]t[ıi]rma\s+s[ıi]n[ıi]r\w*|kanal\s+kaz[ıi]\w*|"
        r"tip\s+kesit\w*|tipik\s+(?:ge[çc]i[şs]\w*|dere|hat)|ge[çc]i[şs]\s+hakk[ıi]|enh\s+dire[ğg]i)\b",
        low,
    ):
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
    if re.search(r"\b(?:sulu dere|ds[iı]\s*(?:sulama\s*)?kanal\w*|sulama\s*kanal\w*|nehir|akarsu|ırmak|irmak|çay|cay|stream|river)\b", low):
        return ("wet_stream", False, True)
    if re.search(r"\b(?:kuru dere|dere|kanal\w*|canal|channel|bot typ pl 0*30)\b", low):
        return ("dry_stream", False, True)
    if re.search(r"\b(?:toprak yol|road|yol|yolu|bot typ pl 0*20)\b", low):
        return ("road", False, True)
    if re.search(r"\b(?:enh|enerji\s+nakil\w*|y[üu]ksek\s+gerilim|elektrik\s+hatt\w*|\d+(?:[.,]\d+)?\s*k[vw])\b", low):
        return ("power_line", False, True)
    if re.search(r"\b(?:t[üu]rk\s+telekom|telekom\w*|fiber\s*optik|fiber\s+hat\w*|\d+\.?\s*fo\s*h|kablo\s+ge[çc]i[şs]\w*|haberle[şs]me)\b", low):
        return ("telecom", False, True)
    if re.search(r"\b(?:mevcut\s+boru|yabanc[ıi]\s+boru|musk[iı]|i[çc]me\s*suyu|at[ıi]k\s*su|kanalizasyon|su\s+hatt\w*|boru\s+ge[çc]i[şs]\w*)\b", low):
        return ("foreign_pipe", False, True)
    return None


_INLINE_PROTECTION_RE = re.compile(r"\b(CCW|LCW|CS|HDD|CASING)\b", re.IGNORECASE)


def extract_protection_code(text: str) -> str:
    """Extract inline crossing protection code (`CCW`, `LCW`, `CS`, `HDD`, `CASING`) from a line."""
    m = _INLINE_PROTECTION_RE.search(text or "")
    return m.group(1).upper() if m else ""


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
            protection_type=winner.protection_type or loser.protection_type,
            crossing_length_m=(
                winner.crossing_length_m
                if winner.crossing_length_m is not None
                else loser.crossing_length_m
            ),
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


def _parse_ocr_elevation(raw: str) -> float | None:
    """Parse an OCR numeric token into a plausible elevation, repairing ':'/';'/space decimal glitches."""
    if not raw:
        return None
    s = raw.strip().strip("/|\\").strip()
    if not s or len(s.replace(" ", "")) > 10:
        return None
    up = s.upper()
    if any(ch in s for ch in ("+", "%", "=")) or any(
        kw in up for kw in ("LM", "STP", "OHM", "PAFTA", "M-")
    ):
        return None
    if re.search(r"[A-Za-zÇĞİÖŞÜçğıöşü]", s):
        return None
    # Repair common OCR decimal-dot misreads like '31:38', '31;38', or '66 90'
    m_sep = re.fullmatch(r"(-?\d{1,4})\s*[:; ]\s*(\d{1,3})", s)
    if m_sep:
        s = f"{m_sep.group(1)}.{m_sep.group(2)}"
    val = parse_number(s)
    if val is not None and -150.0 <= val <= 4200.0:
        return val
    return None


def _fit_monotonic_kp_line(
    items: list[tuple[OcrToken, float]], tol_kp_m: float = 60.0
) -> tuple[list[tuple[OcrToken, float]], float, float] | None:
    """Fit linear X -> KP(m) consensus line (RANSAC-style) rejecting stray OCR/adjacent-sheet KP tokens."""
    if len(items) < 3:
        return None
    pts = sorted(items, key=lambda pair: pair[0].cx)
    n = len(pts)
    step = max(1, n // 45)
    sample_idx = list(range(0, n, step))
    if sample_idx[-1] != n - 1:
        sample_idx.append(n - 1)

    best_inliers: list[tuple[OcrToken, float]] = []
    best_model: tuple[float, float] | None = None
    for a_i, i in enumerate(sample_idx):
        xi, ki = pts[i][0].cx, pts[i][1]
        for j in sample_idx[a_i + 1 :]:
            xj, kj = pts[j][0].cx, pts[j][1]
            dx = xj - xi
            if dx <= 40.0:
                continue
            slope = (kj - ki) / dx
            if not (0.02 <= slope <= 15.0):
                continue
            intercept = ki - slope * xi
            cnt = 0
            for tok, kp in pts:
                if abs(kp - (slope * tok.cx + intercept)) <= tol_kp_m:
                    cnt += 1
            if cnt > len(best_inliers):
                best_model = (slope, intercept)
                best_inliers = [
                    (tok, kp) for tok, kp in pts if abs(kp - (slope * tok.cx + intercept)) <= tol_kp_m
                ]

    if best_model is None or len(best_inliers) < 3:
        return None

    # Least-squares refit on consensus inliers
    mx = sum(t.cx for t, _ in best_inliers) / len(best_inliers)
    mk = sum(kp for _, kp in best_inliers) / len(best_inliers)
    denom = sum((t.cx - mx) ** 2 for t, _ in best_inliers)
    if denom > 1e-6:
        slope = sum((t.cx - mx) * (kp - mk) for t, kp in best_inliers) / denom
        intercept = mk - slope * mx
    else:
        slope, intercept = best_model
    if not (0.02 <= slope <= 15.0):
        slope, intercept = best_model

    final_raw = [
        (tok, kp) for tok, kp in pts if abs(kp - (slope * tok.cx + intercept)) <= tol_kp_m
    ]
    if len(final_raw) < 3:
        return None

    # Deduplicate near-identical X positions keeping closest to fitted KP line
    dedup: list[tuple[OcrToken, float]] = []
    for tok, kp in final_raw:
        err = abs(kp - (slope * tok.cx + intercept))
        if not dedup or abs(tok.cx - dedup[-1][0].cx) > 12.0:
            dedup.append((tok, kp))
        else:
            prev_tok, prev_kp = dedup[-1]
            if err < abs(prev_kp - (slope * prev_tok.cx + intercept)):
                dedup[-1] = (tok, kp)
    return (dedup, slope, intercept) if len(dedup) >= 3 else None


def extract_profile_from_tokens(
    tokens: list[OcrToken],
    filename: str,
) -> tuple[list[ElevationPoint], list[LocationClassZone], list[WaterSourcePoint], list[SpecialFeature], float]:
    """
    Reconstruct horizontal Y-bands and X-column KP->Elevation alignments from 2D OCR/PDF tokens.
    Filters out interdistance (ARA MESAFE) rows, supports plain-meter KP rows, and interpolates missing KPs.
    """
    if not tokens:
        return ([], [], [], [], 0.0)

    kp_tokens: list[tuple[OcrToken, float]] = []
    for tok in tokens:
        if "TO" in tok.text.upper() or "TF" in tok.text.upper():
            continue
        kp = parse_kp_to_m(tok.text)
        if kp is not None:
            kp_tokens.append((tok, kp))

    # Determine stroke thickness tolerance from KP tokens or numeric tokens
    ref_toks = [t for t, _ in kp_tokens] if kp_tokens else tokens
    stroke_hs = sorted(
        (min(t.y1 - t.y0, t.x1 - t.x0) if (t.y1 - t.y0) > 1.8 * max(1.0, t.x1 - t.x0) else (t.y1 - t.y0))
        for t in ref_toks
        if t.y1 > t.y0 and t.x1 > t.x0
    )
    med_h = stroke_hs[len(stroke_hs) // 2] if stroke_hs else 14.0
    tol_y = max(20.0, min(65.0, med_h * 1.8))

    def _cluster_y(items: list[tuple[OcrToken, float]]) -> list[list[tuple[OcrToken, float]]]:
        rows: list[list[tuple[OcrToken, float]]] = []
        for it in sorted(items, key=lambda pair: pair[0].cy):
            placed = False
            for r in rows:
                if abs(it[0].cy - r[0][0].cy) <= tol_y:
                    r.append(it)
                    placed = True
                    break
            if not placed:
                rows.append([it])
        return rows

    def _score_kp_candidate(
        inliers: list[tuple[OcrToken, float]], prefer_count: bool = True
    ) -> tuple[int, float, float]:
        row_y = sum(t.cy for t, _ in inliers) / len(inliers)
        row_min_x = inliers[0][0].cx
        left_lbl = " ".join(
            tok.text.upper()
            for tok in tokens
            if tok.cx < row_min_x + 250.0 and abs(tok.cy - row_y) <= 2.5 * tol_y
        )
        score = 0
        has_egik = (
            any(k in left_lbl for k in ("EĞİK", "EGIK", "EÐIK", "SLOPE", "BORU BOYU"))
            and "ARA" not in left_lbl
        )
        has_yatay = ("YATAY" in left_lbl or "TOPLAM" in left_lbl) and not has_egik
        if has_egik:
            score += 1000
        elif has_yatay:
            score -= 200
        if prefer_count:
            return (score, float(len(inliers)), -inliers[0][1])
        return (score, -inliers[0][1], float(len(inliers)))

    best_kp_row: list[tuple[OcrToken, float]] = []
    kp_slope = 0.0
    kp_intercept = 0.0
    best_rank: tuple[int, float, float] | None = None

    if len(kp_tokens) >= 3:
        for row in _cluster_y(kp_tokens):
            if len(row) < 3:
                continue
            fit = _fit_monotonic_kp_line(row, tol_kp_m=60.0)
            if fit is None:
                continue
            inliers, s_k, i_k = fit
            rank = _score_kp_candidate(inliers, prefer_count=True)
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best_kp_row = inliers
                kp_slope, kp_intercept = s_k, i_k

    # Fallback: plain-meter monotonic KP rows (e.g. '120.00, 140.00, ..., 4000.00' in hybrid-SHX sheets)
    if len(best_kp_row) < 5:
        plain_candidates: list[tuple[OcrToken, float]] = []
        for tok in tokens:
            if "+" in tok.text or "%" in tok.text or "=" in tok.text:
                continue
            if re.search(r"[A-Za-zÇĞİÖŞÜçğıöşü]", tok.text):
                continue
            v = parse_number(tok.text)
            if v is not None and 0.0 <= v <= 200_000.0:
                plain_candidates.append((tok, v))
        plain_best: list[tuple[OcrToken, float]] = []
        plain_rank: tuple[int, float, float] | None = None
        plain_slope, plain_intercept = 0.0, 0.0
        for row in _cluster_y(plain_candidates):
            if len(row) < 8:
                continue
            vals = [v for _, v in row]
            if is_interdistance_or_depth_band(vals):
                continue
            fit = _fit_monotonic_kp_line(row, tol_kp_m=60.0)
            if fit is None:
                continue
            inliers, s_k, i_k = fit
            if len(inliers) >= max(8, int(len(row) * 0.55)) and (inliers[-1][1] - inliers[0][1]) >= 500.0:
                rank = _score_kp_candidate(inliers, prefer_count=False)
                if plain_rank is None or rank > plain_rank:
                    plain_rank = rank
                    plain_best = inliers
                    plain_slope, plain_intercept = s_k, i_k
        if len(plain_best) > len(best_kp_row):
            best_kp_row = plain_best
            kp_slope, kp_intercept = plain_slope, plain_intercept

    if len(best_kp_row) < 3:
        return ([], [], [], [], 0.0)

    x_min_kp = best_kp_row[0][0].cx
    x_max_kp = best_kp_row[-1][0].cx
    dxs = sorted(
        best_kp_row[i + 1][0].cx - best_kp_row[i][0].cx
        for i in range(len(best_kp_row) - 1)
        if best_kp_row[i + 1][0].cx > best_kp_row[i][0].cx + 2.0
    )
    median_dx = dxs[len(dxs) // 2] if dxs else 45.0
    col_dx = (20.0 / kp_slope) if kp_slope > 0.0 else median_dx
    tol_x = max(14.0, min(65.0, min(median_dx, col_dx) * 0.48))
    pad_x = max(2.0 * median_dx, 800.0)
    kp_band_y = sum(t.cy for t, _ in best_kp_row) / len(best_kp_row)
    max_y_dist = max(1400.0, 35.0 * tol_y)

    # Collect numeric elevation candidate tokens within profile X span
    kp_tok_ids = {id(t) for t, _ in best_kp_row}
    num_tokens: list[tuple[OcrToken, float]] = []
    for tok in tokens:
        if id(tok) in kp_tok_ids:
            continue
        if tok.cx < x_min_kp - pad_x - tol_x or tok.cx > x_max_kp + pad_x + tol_x:
            continue
        dy = abs(tok.cy - kp_band_y)
        if dy <= tol_y * 0.7 or dy > max_y_dist:
            continue
        val = _parse_ocr_elevation(tok.text)
        if val is not None:
            num_tokens.append((tok, val))

    if not num_tokens:
        return ([], [], [], [], 0.0)

    elev_rows = _cluster_y(num_tokens)

    min_matches = max(3, int(len(best_kp_row) * 0.25))
    # (row_y, median_val, match_count, [(cx, val, conf)])
    elev_bands: list[tuple[float, float, int, list[tuple[float, float, float]]]] = []
    for row in elev_rows:
        if len(row) < min_matches:
            continue
        vals = [val for _, val in row]
        if is_interdistance_or_depth_band(vals):
            continue
        # Reject monotonic linear chainage rows (e.g. EGIK MESAFE in meters) disguised as elevations
        lin_fit = _fit_monotonic_kp_line(row, tol_kp_m=60.0)
        if (
            lin_fit is not None
            and len(lin_fit[0]) >= max(6, int(len(row) * 0.6))
            and (lin_fit[0][-1][1] - lin_fit[0][0][1]) >= 500.0
        ):
            continue
        col_pts: list[tuple[float, float, float]] = [(tok.cx, val, tok.confidence) for tok, val in row]
        matched = sum(
            1
            for kp_tok, _ in best_kp_row
            if any(abs(cx - kp_tok.cx) <= tol_x for cx, _, _ in col_pts)
        )
        if matched >= min_matches:
            row_y = sum(t.cy for t, _ in row) / len(row)
            med_v = sorted(vals)[len(vals) // 2]
            elev_bands.append((row_y, med_v, matched, col_pts))

    if not elev_bands:
        return ([], [], [], [], 0.0)

    has_elevated = any(med > 40.0 for _, med, _, _ in elev_bands)
    if has_elevated:
        elev_bands = [
            b for b in elev_bands if not (min(v for _, v, _ in b[3]) >= 0.0 and max(v for _, v, _ in b[3]) <= 35.0)
        ]
    if not elev_bands:
        return ([], [], [], [], 0.0)

    ground_pts: list[tuple[float, float, float]] = []
    pipe_pts: list[tuple[float, float, float]] = []
    if len(elev_bands) >= 2:
        elev_bands.sort(key=lambda b: b[1])
        best_pair = None
        for i in range(len(elev_bands)):
            for j in range(i + 1, len(elev_bands)):
                low_b, high_b = elev_bands[i], elev_bands[j]
                if abs(high_b[1] - low_b[1]) <= 25.0:
                    score = (high_b[2] + low_b[2], -abs(high_b[1] - low_b[1]))
                    if best_pair is None or score > best_pair[0]:
                        best_pair = (score, high_b[3], low_b[3])
        if best_pair is not None:
            ground_pts, pipe_pts = best_pair[1], best_pair[2]
        else:
            ground_pts = max(elev_bands, key=lambda b: (b[2], b[1]))[3]
    else:
        ground_pts = elev_bands[0][3]

    def _match_pt(pts_list: list[tuple[float, float, float]], target_x: float) -> tuple[float, float] | None:
        if not pts_list:
            return None
        best = min(pts_list, key=lambda item: abs(item[0] - target_x))
        return (best[1], best[2]) if abs(best[0] - target_x) <= tol_x else None

    points: list[ElevationPoint] = []
    confs: list[float] = []
    matched_g_indices: set[int] = set()
    for kp_tok, kp_val in best_kp_row:
        g_hit = None
        if ground_pts:
            best_idx = min(range(len(ground_pts)), key=lambda idx: abs(ground_pts[idx][0] - kp_tok.cx))
            if abs(ground_pts[best_idx][0] - kp_tok.cx) <= tol_x:
                matched_g_indices.add(best_idx)
                g_hit = (ground_pts[best_idx][1], ground_pts[best_idx][2])
        p_hit = _match_pt(pipe_pts, kp_tok.cx)
        if g_hit is None and p_hit is None:
            continue
        g_elev = g_hit[0] if g_hit is not None else p_hit[0]  # type: ignore[index]
        e_conf = g_hit[1] if g_hit is not None else p_hit[1]  # type: ignore[index]
        p_elev = p_hit[0] if (p_hit is not None and g_hit is not None and abs(p_hit[0] - g_elev) <= 15.0) else None
        c_here = min(1.0, max(0.3, 0.5 * (kp_tok.confidence + e_conf)))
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

    # Interpolate KP via fitted linear mapper for elevation columns whose KP tick was missed by OCR
    if kp_slope > 0.0 and ground_pts:
        x_lo = x_min_kp - pad_x
        x_hi = x_max_kp + pad_x
        for idx, (gx, g_elev, g_conf) in enumerate(ground_pts):
            if idx in matched_g_indices or gx < x_lo or gx > x_hi:
                continue
            est_kp = kp_slope * gx + kp_intercept
            if est_kp < -5.0:
                continue
            est_kp = max(0.0, est_kp)
            p_hit = _match_pt(pipe_pts, gx)
            p_elev = p_hit[0] if (p_hit is not None and abs(p_hit[0] - g_elev) <= 15.0) else None
            c_here = min(0.9, max(0.3, g_conf * 0.9))
            confs.append(c_here)
            points.append(
                ElevationPoint(
                    kp_m=round(est_kp, 2),
                    ground_elev_m=round(g_elev, 3),
                    pipe_elev_m=round(p_elev, 3) if p_elev is not None else None,
                    source_file=filename,
                    confidence=round(c_here, 3),
                )
            )

    # Sort and deduplicate within 2.0 m (preferring direct KP-token matches with higher confidence)
    points.sort(key=lambda p: (p.kp_m, -p.confidence))
    dedup_pts: list[ElevationPoint] = []
    for pt in points:
        if not dedup_pts or abs(pt.kp_m - dedup_pts[-1].kp_m) > 2.0:
            dedup_pts.append(pt)
        elif dedup_pts[-1].pipe_elev_m is None and pt.pipe_elev_m is not None:
            dedup_pts[-1] = pt

    avg_conf = sum(confs) / len(confs) if confs else 0.0
    return (dedup_pts, [], [], [], round(avg_conf, 3))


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
    section_name: str = ""
    points: list[ElevationPoint] = Field(default_factory=list)
    wt_segments: list[WallThicknessSegment] = Field(default_factory=list)
    class_zones: list[LocationClassZone] = Field(default_factory=list)
    features: list[SpecialFeature] = Field(default_factory=list)
    water_sources: list[WaterSourcePoint] = Field(default_factory=list)
    horizontal_curves: list[HorizontalCurve] = Field(default_factory=list)
    od_mm: float | None = None
    default_wall_thickness_mm: float | None = None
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
