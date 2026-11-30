from __future__ import annotations

import io
import re
import tempfile
from pathlib import Path

from section_engine.domain.models import ElevationPoint, SpecialFeature, WallThicknessSegment

from .common import (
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


_RAPID_OCR_ENGINE = None


def _get_rapid_ocr_engine():
    global _RAPID_OCR_ENGINE
    if _RAPID_OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        _RAPID_OCR_ENGINE = RapidOCR()
    return _RAPID_OCR_ENGINE


def run_offline_ocr_on_image_bytes(image_bytes: bytes) -> str:
    """Run local offline OCR using macOS Vision, RapidOCR (Windows/Linux), or Tesseract."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp_img = Path(tmpdir) / "page.png"
        tmp_img.write_bytes(image_bytes)

        try:
            from ocrmac import ocrmac

            annotations = ocrmac.OCR(str(tmp_img), language_preference=["tr-TR", "en-US"]).recognize()
            # annotations: list of (text, confidence, bbox)
            lines = [str(item[0]) for item in annotations if item and item[0]]
            if lines:
                return "\n".join(lines)
        except Exception:
            pass

        try:
            engine = _get_rapid_ocr_engine()
            result, _ = engine(str(tmp_img))
            if result:
                lines = [str(item[1]).strip() for item in result if item and len(item) >= 2 and str(item[1]).strip()]
                if lines:
                    return "\n".join(lines)
        except Exception:
            pass

        try:
            import pytesseract
            from PIL import Image

            with Image.open(io.BytesIO(image_bytes)) as img:
                return pytesseract.image_to_string(img, lang="tur+eng")
        except Exception:
            return ""


def parse_image_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse scanned plan-profile images (.png, .jpg, .tiff, etc.) via offline OCR."""
    path = Path(file_path)
    filename = original_name or path.name
    ocr_text = run_offline_ocr_on_image_bytes(path.read_bytes())

    points: list[ElevationPoint] = []
    features: list[SpecialFeature] = []
    warnings: list[str] = []

    for line in ocr_text.splitlines():
        kp = parse_kp_to_m(line)
        if kp is not None:
            cleaned = re.sub(r"-?\d{1,3}\s*\+\s*\d{1,3}(?:[.,]\d+)?", " ", line, count=1)
            nums = [parse_number(tok) for tok in re.findall(r"-?\d{1,4}(?:[.,]\d{1,3})?", cleaned)]
            nums = [n for n in nums if n is not None and -100.0 <= n <= 3500.0]
            if nums:
                points.append(
                    ElevationPoint(
                        kp_m=round(kp, 2),
                        ground_elev_m=round(nums[0], 3),
                        pipe_elev_m=round(nums[1], 3) if len(nums) > 1 else None,
                        source_file=filename,
                        confidence=0.62,
                    )
                )
        cls_info = classify_feature_text(line)
        if cls_info:
            ftype, force_split, forbid_header = cls_info
            kp_f = kp if kp is not None else 0.0
            features.append(
                SpecialFeature(
                    kp_start_m=kp_f,
                    kp_end_m=kp_f,
                    feature_type=ftype,
                    name=line.strip()[:60],
                    force_split=force_split,
                    forbid_header=forbid_header,
                    confidence=0.55,
                )
            )

    if not points:
        warnings.append(
            f"{filename}: Görsel OCR sonrası KP-kot satırları eksik; lütfen doğrulama ekranından kontrol edin."
        )

    od_mm = parse_number(m.group(1)) if (m := OD_PATTERN.search(ocr_text)) else None
    smys_mpa = parse_number(m.group(1)) if (m := SMYS_PATTERN.search(ocr_text)) else None
    grade = m.group(1).upper() if (m := GRADE_PATTERN.search(ocr_text)) else None
    design_p = parse_number(m.group(1)) if (m := DESIGN_P_PATTERN.search(ocr_text)) else None

    wt_segments: list[WallThicknessSegment] = []
    if points and (m_wt := WT_PATTERN.search(ocr_text)):
        wt_val = parse_number(m_wt.group(1))
        if wt_val and 2.0 <= wt_val <= 60.0:
            wt_segments.append(
                WallThicknessSegment(
                    start_kp_m=min(p.kp_m for p in points),
                    end_kp_m=max(p.kp_m for p in points),
                    wall_thickness_mm=wt_val,
                    confidence=0.6,
                )
            )

    return ParsedSheet(
        filename=filename,
        file_type="image",
        parser_mode="image_offline_ocr",
        points=sorted(points, key=lambda p: p.kp_m),
        wt_segments=wt_segments,
        features=features,
        od_mm=od_mm,
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
        confidence=0.62 if points else 0.2,
        warnings=warnings,
    )
