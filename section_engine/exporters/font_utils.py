from __future__ import annotations

import sys
import threading
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

_FONT_LOCK = threading.Lock()
_CACHED_FONTS: tuple[str, str] | None = None


def _bundled_font_candidates(names: tuple[str, ...]) -> list[str]:
    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass) / "assets" / "fonts")
    roots.append(Path(__file__).resolve().parents[2] / "assets" / "fonts")
    roots.append(Path(__file__).resolve().parents[1] / "data" / "fonts")
    candidates: list[str] = []
    for root in roots:
        for n in names:
            candidates.append(str(root / n))
    return candidates


def register_unicode_fonts() -> tuple[str, str]:
    """Thread-safely register and cache regular/bold Unicode TTF fonts for ReportLab PDFs."""
    global _CACHED_FONTS
    with _FONT_LOCK:
        if _CACHED_FONTS is not None:
            return _CACHED_FONTS

        regular_candidates = [
            *_bundled_font_candidates(("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf")),
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/Library/Fonts/Arial.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "/System/Library/Fonts/Supplemental/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
        bold_candidates = [
            *_bundled_font_candidates(("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "Arial Bold.ttf")),
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/Library/Fonts/Arial Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "/System/Library/Fonts/Supplemental/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]

        reg = "Helvetica"
        bold = "Helvetica-Bold"
        for p in regular_candidates:
            if Path(p).is_file():
                try:
                    pdfmetrics.registerFont(TTFont("HydroCorpSans", p))
                    reg = "HydroCorpSans"
                    break
                except Exception:
                    continue
        for p in bold_candidates:
            if Path(p).is_file():
                try:
                    pdfmetrics.registerFont(TTFont("HydroCorpSansBold", p))
                    bold = "HydroCorpSansBold"
                    break
                except Exception:
                    continue
        if bold == "Helvetica-Bold" and reg != "Helvetica":
            bold = reg

        _CACHED_FONTS = (reg, bold)
        return _CACHED_FONTS
