from __future__ import annotations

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
    r"(?i)(?:wt|et\s*kal[ıi]nl[ıi][ğg][ıi]|wall\s*thickness)?\s*[:=]?\s*(?<![\d.,])(\d{1,2}(?:[.,]\d{1,2})?)\s*mm\b"
)
OD_PATTERN = re.compile(
    r"(?i)(?:od|d[ıi][şs]\s*[çc]ap|pipe\s*diameter|dp(?:\s*\([^)]+\))?)\s*[:=]?\s*(?:\d+\s*[\"”]\s*\()?\s*(\d{2,4}(?:[.,]\d{1,2})?)\s*mm"
)
SMYS_PATTERN = re.compile(r"(?i)smys\s*[:=]?\s*(\d{3}(?:[.,]\d+)?)\s*mpa")
GRADE_PATTERN = re.compile(r"(?i)(API\s*5L\s*(?:PSL\s*[12]\s*)?X\d{2}|X\d{2})")
DESIGN_P_PATTERN = re.compile(r"(?i)(?:dizayn|design|işletme|operating)\s*(?:bas[ıi]nc[ıi]|pressure|p)\s*[:=]?\s*(\d{1,3}(?:[.,]\d+)?)\s*bar")
CLASS_PATTERN = re.compile(r"(?i)class\s*([1-4])(?:\s*[&,/]\s*([1-4]))?")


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
    km = int(m.group(1))
    rem_str = m.group(2).replace(",", ".")
    try:
        rem = float(rem_str)
    except ValueError:
        return None
    sign = -1.0 if km < 0 or cleaned.lstrip().startswith("-") else 1.0
    return sign * (abs(km) * 1000.0 + rem)


def classify_feature_text(text: str) -> tuple[FeatureType, bool, bool] | None:
    """Classify a CAD/PDF feature label into (feature_type, force_split, forbid_header)."""
    low = text.replace("İ", "i").replace("I", "ı").lower().replace("\u0307", "")
    low = re.sub(r"[_\-\u2010\u2011]+", " ", low).strip()
    if not low:
        return None
    if any(k in low for k in ["pig", "launcher", "receiver", "pig istasyon"]):
        return ("pig_station", True, False)
    if any(k in low for k in ["vana", "valve", "mlv", "block valve", "hat vanas"]):
        return ("valve_station", True, False)
    if "hdd" in low or "yatay sondaj" in low or "directional" in low:
        return ("hdd", False, True)
    if any(k in low for k in ["demiryolu", "railway", "tren", "ddyol"]):
        return ("railway", False, True)
    if any(k in low for k in ["otoyol", "karayolu", "highway", "devlet yolu", "asfalt yol"]):
        return ("highway", False, True)
    if any(k in low for k in ["sulu dere", "nehir", "akarsu", "ırmak", "çay", "stream", "river"]):
        return ("wet_stream", False, True)
    if any(k in low for k in ["kuru dere", "dere", "kanal", "canal", "channel", "bot-typ-pl-30", "bot‐typ‐pl‐30"]):
        return ("dry_stream", False, True)
    if any(k in low for k in ["toprak_yol", "toprak yol", "road", "yol", "bot-typ-pl-20", "bot‐typ‐pl‐20"]):
        return ("road", False, True)
    return None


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
