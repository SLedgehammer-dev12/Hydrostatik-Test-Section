from __future__ import annotations

import io
import math
import re
import tempfile
from pathlib import Path

from PIL import Image, ImageOps, ImageSequence

from section_engine.domain.models import (
    ElevationPoint,
    LocationClassZone,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
)

from .common import (
    CLASS_PATTERN,
    DESIGN_P_PATTERN,
    GRADE_PATTERN,
    LABELED_WT_PATTERN,
    OD_PATTERN,
    SMYS_PATTERN,
    OcrToken,
    ParsedSheet,
    classify_feature_text,
    extract_od_mm_from_text,
    extract_profile_from_tokens,
    infer_smys_from_grade,
    parse_kp_to_m,
    parse_number,
)

MAX_OCR_IMAGE_PIXELS = 64_000_000
MAX_TIFF_FRAMES = 100

_RAPID_OCR_ENGINE = None


def _get_rapid_ocr_engine():
    global _RAPID_OCR_ENGINE
    if _RAPID_OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        _RAPID_OCR_ENGINE = RapidOCR()
    return _RAPID_OCR_ENGINE


def _run_tokens_single_image(
    pil_img: Image.Image, tmp_dir: Path, offset_x: float = 0.0, offset_y: float = 0.0
) -> tuple[list[OcrToken], str, str | None]:
    """Run local offline OCR on a single Pillow RGB image and return positioned tokens."""
    tmp_img = tmp_dir / "tile.png"
    pil_img.save(tmp_img, format="PNG")
    w, h = pil_img.size
    errors: list[str] = []

    try:
        from ocrmac import ocrmac

        annotations = ocrmac.OCR(str(tmp_img), language_preference=["tr-TR", "en-US"]).recognize()
        tokens: list[OcrToken] = []
        for item in annotations or []:
            if not item or not item[0]:
                continue
            txt = str(item[0]).strip()
            if not txt:
                continue
            conf = float(item[1]) if len(item) > 1 and item[1] is not None else 0.75
            bbox = item[2] if len(item) > 2 and item[2] else (0.0, 0.0, 0.0, 0.0)
            # ocrmac returns normalized (x, y_bottom, bw, bh) with origin at bottom-left
            bx, by_bot, bw, bh = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])) if len(bbox) == 4 else (0.0, 0.0, 0.0, 0.0)
            x0 = offset_x + bx * w
            x1 = offset_x + (bx + bw) * w
            y0 = offset_y + (1.0 - (by_bot + bh)) * h
            y1 = offset_y + (1.0 - by_bot) * h
            tokens.append(OcrToken(text=txt, confidence=conf, x0=x0, y0=y0, x1=x1, y1=y1))
        if tokens:
            return (tokens, "macos_vision", None)
    except Exception as exc:
        errors.append(f"ocrmac: {exc}")

    try:
        engine = _get_rapid_ocr_engine()
        result, _ = engine(str(tmp_img))
        tokens = []
        for item in result or []:
            if not item or len(item) < 2 or not str(item[1]).strip():
                continue
            poly = item[0]
            txt = str(item[1]).strip()
            conf = float(item[2]) if len(item) > 2 and item[2] is not None else 0.72
            xs = [float(p[0]) for p in poly] if poly else [0.0]
            ys = [float(p[1]) for p in poly] if poly else [0.0]
            tokens.append(
                OcrToken(
                    text=txt,
                    confidence=conf,
                    x0=offset_x + min(xs),
                    y0=offset_y + min(ys),
                    x1=offset_x + max(xs),
                    y1=offset_y + max(ys),
                )
            )
        if tokens:
            return (tokens, "rapidocr", None)
    except Exception as exc:
        errors.append(f"rapidocr: {exc}")

    try:
        import pytesseract

        try:
            data = pytesseract.image_to_data(
                pil_img, lang="tur+eng", timeout=20, output_type=pytesseract.Output.DICT
            )
        except Exception:
            data = pytesseract.image_to_data(
                pil_img, lang="eng", timeout=20, output_type=pytesseract.Output.DICT
            )
        tokens = []
        n_items = len(data.get("text", []))
        for i in range(n_items):
            txt = str(data["text"][i] or "").strip()
            if not txt:
                continue
            raw_conf = float(data["conf"][i]) if data["conf"][i] not in ("-1", -1, None) else 65.0
            conf = max(0.0, min(1.0, raw_conf / 100.0))
            x0 = offset_x + float(data["left"][i])
            y0 = offset_y + float(data["top"][i])
            x1 = x0 + float(data["width"][i])
            y1 = y0 + float(data["height"][i])
            tokens.append(OcrToken(text=txt, confidence=conf, x0=x0, y0=y0, x1=x1, y1=y1))
        if tokens:
            return (tokens, "tesseract", None)
    except Exception as exc:
        errors.append(f"tesseract: {exc}")

    warn = "; ".join(errors) if errors else "OCR motoru metin algılayamadı."
    return ([], "none", warn)


def _dedupe_tokens(tokens: list[OcrToken]) -> list[OcrToken]:
    """Merge duplicate tokens detected across overlapping tiles."""
    kept: list[OcrToken] = []
    for tok in sorted(tokens, key=lambda t: (-t.confidence, t.y0, t.x0)):
        duplicate = False
        for prev in kept:
            if (
                prev.text == tok.text
                and abs(prev.cx - tok.cx) <= 18.0
                and abs(prev.cy - tok.cy) <= 18.0
            ):
                duplicate = True
                break
        if not duplicate:
            kept.append(tok)
    kept.sort(key=lambda t: (t.y0, t.x0))
    return kept


def tokens_to_lines(tokens: list[OcrToken]) -> str:
    """Group positioned OCR tokens into horizontal text lines preserving same-line structure."""
    if not tokens:
        return ""
    ordered = sorted(tokens, key=lambda t: (t.cy, t.x0))
    lines: list[list[OcrToken]] = []
    line_ys: list[float] = []
    for tok in ordered:
        tok_h = max(abs(tok.y1 - tok.y0), 8.0)
        tol = max(12.0, 0.65 * tok_h)
        if lines and abs(tok.cy - line_ys[-1]) <= tol:
            lines[-1].append(tok)
            line_ys[-1] = sum(t.cy for t in lines[-1]) / len(lines[-1])
        else:
            lines.append([tok])
            line_ys.append(tok.cy)
    return "\n".join(
        " ".join(t.text for t in sorted(line, key=lambda item: item.x0))
        for line in lines
    )


def _prepare_rgb_frame(frame: Image.Image) -> Image.Image:
    rgb_img = ImageOps.exif_transpose(frame).convert("RGB")
    w, h = rgb_img.size
    if w * h > MAX_OCR_IMAGE_PIXELS and w > 0 and h > 0:
        scale = math.sqrt(MAX_OCR_IMAGE_PIXELS / float(w * h))
        rgb_img = rgb_img.resize(
            (max(1, int(w * scale)), max(1, int(h * scale))),
            Image.Resampling.LANCZOS,
        )
    return ImageOps.autocontrast(rgb_img, cutoff=1)


def _ocr_single_rgb_frame(rgb_img: Image.Image, tmp_dir: Path) -> tuple[list[OcrToken], str, str | None]:
    w, h = rgb_img.size
    if w <= 2400 and h <= 2400:
        return _run_tokens_single_image(rgb_img, tmp_dir)

    # Wide engineering drawing: slice into overlapping tiles so PP-OCR/Vision preserve small digits
    tile_w, tile_h = 1600, 1400
    step_x, step_y = 1360, 1180
    all_tokens: list[OcrToken] = []
    engine_used = "none"
    last_warn: str | None = None

    for y0 in range(0, h, step_y):
        y1 = min(h, y0 + tile_h)
        for x0 in range(0, w, step_x):
            x1 = min(w, x0 + tile_w)
            crop = rgb_img.crop((x0, y0, x1, y1))
            toks, eng, warn = _run_tokens_single_image(
                crop, tmp_dir, offset_x=float(x0), offset_y=float(y0)
            )
            if toks:
                all_tokens.extend(toks)
            if eng != "none":
                engine_used = eng
            elif warn and last_warn is None:
                last_warn = warn
            if x1 >= w:
                break
        if y1 >= h:
            break

    # Bottom profile band (bottom 40%): also run 90-degree clockwise pass for rotated vertical ticks
    band_y0 = int(h * 0.60)
    band_crop = rgb_img.crop((0, band_y0, w, h))
    rot = band_crop.rotate(-90, expand=True)
    rot_w, _rot_h = rot.size
    rot_toks, eng_rot, _ = _run_tokens_single_image(rot, tmp_dir)
    for t in rot_toks:
        # Map rotated (90 deg CW: rx = bh - y, ry = x) coords back to original band image space
        orig_x0 = t.y0
        orig_x1 = t.y1
        orig_y0 = band_y0 + (rot_w - t.x1)
        orig_y1 = band_y0 + (rot_w - t.x0)
        if parse_kp_to_m(t.text) is not None or parse_number(t.text) is not None:
            all_tokens.append(
                OcrToken(
                    text=t.text,
                    confidence=t.confidence,
                    x0=min(orig_x0, orig_x1),
                    y0=min(orig_y0, orig_y1),
                    x1=max(orig_x0, orig_x1),
                    y1=max(orig_y0, orig_y1),
                )
            )
    if eng_rot != "none" and engine_used == "none":
        engine_used = eng_rot

    deduped = _dedupe_tokens(all_tokens)
    return (deduped, engine_used, last_warn if not deduped else None)


def run_offline_ocr_tokens(image_bytes: bytes) -> tuple[list[OcrToken], str, str | None]:
    """
    Run preprocessed, tiled (for wide A1/A0 engineering sheets) offline OCR
    returning positioned tokens with confidences and engine diagnostics.
    """
    frames: list[Image.Image] = []
    try:
        with Image.open(io.BytesIO(image_bytes)) as raw_img:
            for idx, frame in enumerate(ImageSequence.Iterator(raw_img)):
                if idx >= MAX_TIFF_FRAMES:
                    break
                frames.append(_prepare_rgb_frame(frame))
    except Exception as exc:
        return ([], "none", f"Görsel çözümlenemedi: {exc}")

    if not frames:
        return ([], "none", "Görsel çerçevesi okunamadı.")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp_dir = Path(tmpdir)
        if len(frames) == 1:
            return _ocr_single_rgb_frame(frames[0], tmp_dir)

        combined_tokens: list[OcrToken] = []
        engine_used = "none"
        last_warn: str | None = None
        y_offset = 0.0
        for frame in frames:
            toks, eng, warn = _ocr_single_rgb_frame(frame, tmp_dir)
            if toks:
                for t in toks:
                    combined_tokens.append(
                        OcrToken(
                            text=t.text,
                            confidence=t.confidence,
                            x0=t.x0,
                            y0=t.y0 + y_offset,
                            x1=t.x1,
                            y1=t.y1 + y_offset,
                        )
                    )
            if eng != "none":
                engine_used = eng
            elif warn and last_warn is None:
                last_warn = warn
            y_offset += float(frame.size[1]) + 40.0
        return (combined_tokens, engine_used, last_warn if not combined_tokens else None)


def run_offline_ocr_on_image_bytes(image_bytes: bytes) -> str:
    """Run local offline OCR and return line-grouped recognized text."""
    tokens, _, _ = run_offline_ocr_tokens(image_bytes)
    return tokens_to_lines(tokens)


_DEFAULT_OCR_TEXT_FN = run_offline_ocr_on_image_bytes


def extract_lines_points(ocr_text: str, filename: str) -> list[ElevationPoint]:
    points: list[ElevationPoint] = []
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
    return points


def parse_image_file(file_path: str | Path, original_name: str | None = None) -> ParsedSheet:
    """Parse scanned plan-profile images (.png, .jpg, .tiff, etc.) via spatial + tiled offline OCR."""
    path = Path(file_path)
    filename = original_name or path.name
    raw_bytes = path.read_bytes()

    tokens: list[OcrToken] = []
    ocr_warn: str | None = None
    mean_conf = 0.62
    if run_offline_ocr_on_image_bytes is not _DEFAULT_OCR_TEXT_FN:
        ocr_text = run_offline_ocr_on_image_bytes(raw_bytes)
    else:
        tokens, _eng, ocr_warn = run_offline_ocr_tokens(raw_bytes)
        ocr_text = tokens_to_lines(tokens)

    points: list[ElevationPoint] = []
    warnings: list[str] = []
    if tokens:
        sp_pts, _, _, _, sp_conf = extract_profile_from_tokens(tokens, filename)
        if len(sp_pts) >= 2:
            points = sp_pts
            mean_conf = sp_conf or 0.78

    if not points:
        points = extract_lines_points(ocr_text, filename)
        if tokens and points:
            mean_conf = round(sum(t.confidence for t in tokens) / len(tokens), 3)

    features: list[SpecialFeature] = []
    water_sources: list[WaterSourcePoint] = []
    for line in ocr_text.splitlines():
        cls_info = classify_feature_text(line)
        if not cls_info:
            continue
        ftype, force_split, forbid_header = cls_info
        kp = parse_kp_to_m(line)
        if kp is None:
            continue
        features.append(
            SpecialFeature(
                kp_start_m=kp,
                kp_end_m=kp,
                feature_type=ftype,
                name=line.strip()[:60],
                force_split=force_split,
                forbid_header=forbid_header,
                confidence=0.58,
            )
        )
        if ftype == "wet_stream":
            water_sources.append(WaterSourcePoint(kp_m=kp, name=line.strip()[:45], has_road_access=True))

    if ocr_warn and not points:
        warnings.append(f"{filename}: {ocr_warn}")
    if not points:
        warnings.append(
            f"{filename}: Görsel OCR sonrası KP-kot satırları eksik; lütfen doğrulama ekranından kontrol edin."
        )
    elif mean_conf < 0.75:
        warnings.append(
            f"{filename}: OCR ortalama güven skoru düşük (%{mean_conf * 100:.0f}); KP-kot değerlerini kontrol edin."
        )

    od_mm = extract_od_mm_from_text(ocr_text)
    smys_mpa = parse_number(m.group(1)) if (m := SMYS_PATTERN.search(ocr_text)) else None
    grade = m.group(1).upper() if (m := GRADE_PATTERN.search(ocr_text)) else None
    if smys_mpa is None and grade is not None:
        smys_mpa = infer_smys_from_grade(grade)
    design_p = parse_number(m.group(1)) if (m := DESIGN_P_PATTERN.search(ocr_text)) else None

    wt_segments: list[WallThicknessSegment] = []
    if points and (m_wt := LABELED_WT_PATTERN.search(ocr_text)):
        wt_val = parse_number(m_wt.group(1))
        if wt_val and 2.0 <= wt_val <= 60.0:
            wt_segments.append(
                WallThicknessSegment(
                    start_kp_m=min(p.kp_m for p in points),
                    end_kp_m=max(p.kp_m for p in points),
                    wall_thickness_mm=wt_val,
                    confidence=0.65,
                )
            )

    class_zones: list[LocationClassZone] = []
    if points and (m_cls := CLASS_PATTERN.search(ocr_text)):
        c_val = int(m_cls.group(2) or m_cls.group(1))
        class_zones.append(
            LocationClassZone(
                start_kp_m=min(p.kp_m for p in points),
                end_kp_m=max(p.kp_m for p in points),
                location_class=c_val,
                confidence=0.65,
            )
        )

    return ParsedSheet(
        filename=filename,
        file_type="image",
        parser_mode="image_offline_ocr",
        points=sorted(points, key=lambda p: p.kp_m),
        wt_segments=wt_segments,
        class_zones=class_zones,
        features=features,
        water_sources=water_sources,
        od_mm=od_mm,
        smys_mpa=smys_mpa,
        material_grade=grade,
        design_pressure_bar=design_p,
        confidence=round(mean_conf, 3) if points else 0.2,
        warnings=warnings,
    )
