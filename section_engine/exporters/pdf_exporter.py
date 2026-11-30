from __future__ import annotations

from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, landscape
from reportlab.pdfgen import canvas

from section_engine.domain.models import PipelineProfile, SectioningPlanResult, format_kp
from section_engine.exporters.font_utils import register_unicode_fonts

SECTION_COLORS = [
    colors.HexColor("#2563EB"),
    colors.HexColor("#0D9488"),
    colors.HexColor("#D97706"),
    colors.HexColor("#7C3AED"),
    colors.HexColor("#059669"),
    colors.HexColor("#DC2626"),
]


def export_pdf_bytes(profile: PipelineProfile, plan: SectioningPlanResult) -> bytes:
    """Render Didim/Kagizman-style A3 landscape hydrostatic test profile sheet PDF with multi-page table overflow."""
    buf = BytesIO()
    page_w, page_h = landscape(A3)
    c = canvas.Canvas(buf, pagesize=landscape(A3))
    font_name, bold_font = register_unicode_fonts()

    margin_x = 42.0
    chart_x0 = 75.0
    chart_x1 = page_w - 42.0
    chart_y0 = 305.0
    chart_y1 = page_h - 82.0

    # Header bar
    c.setFillColor(colors.HexColor("#0F172A"))
    c.rect(margin_x, page_h - 54, page_w - 2 * margin_x, 30, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont(font_name, 12)
    c.drawString(
        margin_x + 12,
        page_h - 43,
        f"{plan.project_name} — HİDROSTATİK TEST BÖLÜMLEME PROFİL PAFTASI (4-NGTL 0-GN-P-002-5007 R4)",
    )
    c.setFont(font_name, 8.5)
    c.drawRightString(
        page_w - margin_x - 10,
        page_h - 43,
        f"OD: {profile.od_mm:.1f} mm | SMYS: {profile.smys_mpa:.0f} MPa | P_dizayn: {profile.design_pressure_bar:.1f} bar | Bölüm: {plan.section_count}",
    )

    # Chart frame
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.setLineWidth(1.0)
    c.rect(chart_x0, chart_y0, chart_x1 - chart_x0, chart_y1 - chart_y0, fill=0, stroke=1)

    pts = sorted(profile.points, key=lambda p: p.kp_m)
    if len(pts) >= 2:
        min_kp = pts[0].kp_m
        max_kp = max(pts[-1].kp_m, min_kp + 1.0)
        elevs = [p.effective_elevation_m() for p in pts]
        min_el = min(elevs)
        max_el = max(elevs)
        span_el = max(max_el - min_el, 10.0)
        min_el -= span_el * 0.1
        max_el += span_el * 0.12

        def sx(kp: float) -> float:
            return chart_x0 + (kp - min_kp) / (max_kp - min_kp) * (chart_x1 - chart_x0)

        def sy(el: float) -> float:
            return chart_y0 + (el - min_el) / (max_el - min_el) * (chart_y1 - chart_y0)

        # Elevation grid lines
        c.setFont(font_name, 7.5)
        for i in range(6):
            frac = i / 5.0
            el_val = min_el + frac * (max_el - min_el)
            y_pos = sy(el_val)
            c.setStrokeColor(colors.HexColor("#E2E8F0"))
            c.setLineWidth(0.5)
            c.line(chart_x0, y_pos, chart_x1, y_pos)
            c.setFillColor(colors.HexColor("#475569"))
            c.drawRightString(chart_x0 - 6, y_pos - 3, f"{el_val:.0f} m")

        # Section shading & labels
        for idx, sec in enumerate(plan.sections):
            col = SECTION_COLORS[idx % len(SECTION_COLORS)]
            x_a = sx(sec.start_kp_m)
            x_b = sx(sec.end_kp_m)
            c.saveState()
            c.setFillColor(col)
            c.setFillAlpha(0.10 if sec.feasible else 0.16)
            c.rect(x_a, chart_y0, max(x_b - x_a, 1.0), chart_y1 - chart_y0, fill=1, stroke=0)
            c.restoreState()

            c.setStrokeColor(col)
            c.setLineWidth(1.2)
            c.setDash(4, 3)
            c.line(x_a, chart_y0, x_a, chart_y1)
            c.line(x_b, chart_y0, x_b, chart_y1)
            c.setDash()

            c.setFillColor(col)
            c.setFont(font_name, 8)
            c.drawCentredString((x_a + x_b) * 0.5, chart_y1 - 14, f"{sec.label} ({sec.length_m/1000:.2f} km)")

        # Ground / pipe elevation polyline
        c.setStrokeColor(colors.HexColor("#0F172A"))
        c.setLineWidth(1.6)
        path = c.beginPath()
        path.moveTo(sx(pts[0].kp_m), sy(pts[0].effective_elevation_m()))
        for p in pts[1:]:
            path.lineTo(sx(p.kp_m), sy(p.effective_elevation_m()))
        c.drawPath(path, stroke=1, fill=0)

        # KP ticks at bottom
        c.setFillColor(colors.HexColor("#334155"))
        c.setFont(font_name, 7.5)
        for i in range(9):
            kp_t = min_kp + (max_kp - min_kp) * (i / 8.0)
            xt = sx(kp_t)
            c.line(xt, chart_y0, xt, chart_y0 - 4)
            c.drawCentredString(xt, chart_y0 - 14, format_kp(kp_t))

    # Summary table below chart
    tbl_y = 268.0
    c.setFillColor(colors.HexColor("#1E3A5F"))
    c.rect(margin_x, tbl_y, page_w - 2 * margin_x, 18, fill=1, stroke=0)
    cols = [
        ("Bölüm", margin_x + 6),
        ("Başlangıç KP", margin_x + 65),
        ("Bitiş KP", margin_x + 145),
        ("Uzunluk (m)", margin_x + 225),
        ("Hacim (m³)", margin_x + 305),
        ("Kot Min/Max (m)", margin_x + 385),
        ("Pmin (bar)", margin_x + 495),
        ("Pmax (bar)", margin_x + 565),
        ("Pstart / Pend (bar)", margin_x + 640),
        ("Limit WT (mm)", margin_x + 765),
        ("%SMYS", margin_x + 855),
        ("Problar", margin_x + 920),
        ("Durum", margin_x + 985),
    ]
    def _draw_table_header(y_top: float) -> None:
        c.setFillColor(colors.HexColor("#1E3A5F"))
        c.rect(margin_x, y_top, page_w - 2 * margin_x, 18, fill=1, stroke=0)
        c.setFillColor(colors.white)
        c.setFont(bold_font, 8)
        for title, x_c in cols:
            c.drawString(x_c, y_top + 5, title)

    def _draw_section_row(sec, y_row: float) -> None:
        c.setStrokeColor(colors.HexColor("#E2E8F0"))
        c.line(margin_x, y_row - 4, page_w - margin_x, y_row - 4)
        c.setFillColor(colors.HexColor("#0F172A"))
        c.drawString(cols[0][1], y_row, sec.label[:14])
        c.drawString(cols[1][1], y_row, sec.start_kp_formatted)
        c.drawString(cols[2][1], y_row, sec.end_kp_formatted)
        c.drawString(cols[3][1], y_row, f"{sec.length_m:.1f}")
        c.drawString(cols[4][1], y_row, f"{sec.volume_m3:.1f}")
        c.drawString(cols[5][1], y_row, f"{sec.min_elevation_m:.1f} / {sec.max_elevation_m:.1f}")
        c.drawString(cols[6][1], y_row, f"{sec.p_min_bar:.2f}")
        c.drawString(cols[7][1], y_row, f"{sec.p_max_bar:.2f}")
        c.drawString(cols[8][1], y_row, f"{sec.p_start_bar:.2f} / {sec.p_end_bar:.2f}")
        c.drawString(cols[9][1], y_row, f"{sec.limiting_wt_mm:.2f}")
        c.drawString(cols[10][1], y_row, f"{sec.smys_utilization_pct:.1f}%")
        c.drawString(cols[11][1], y_row, f"{len(sec.probes)} adet")
        c.setFillColor(colors.HexColor("#15803D") if sec.feasible else colors.HexColor("#B91C1C"))
        c.drawString(cols[12][1], y_row, "UYGUN" if sec.feasible else "SINIR AŞIMI")

    def _draw_footer(page_idx: int, total_pages: int) -> None:
        c.setStrokeColor(colors.HexColor("#94A3B8"))
        c.rect(margin_x, 22, page_w - 2 * margin_x, 30, fill=0, stroke=1)
        c.setFillColor(colors.HexColor("#334155"))
        c.setFont(font_name, 8)
        c.drawString(
            margin_x + 10,
            34,
            f"Toplam Uzunluk: {plan.total_length_m:.1f} m | Toplam Hacim: {plan.total_volume_m3:.1f} m³ | "
            f"Üst SMYS Limiti: %{plan.policy.smys_limit_pct:.1f} (Marj: {plan.policy.pressure_margin_bar:.1f} bar) | "
            f"Sayfa {page_idx}/{total_pages}",
        )
        c.drawRightString(page_w - margin_x - 10, 34, "Yapı Denetim / Şantiye Şefi Onayı: ________________________")

    first_page_cap = 11
    cont_page_cap = 28
    remaining = plan.sections[first_page_cap:]
    cont_chunks = [remaining[i : i + cont_page_cap] for i in range(0, len(remaining), cont_page_cap)]
    total_pages = 1 + len(cont_chunks)

    _draw_table_header(tbl_y)
    row_y = tbl_y - 16
    c.setFont(font_name, 8)
    for sec in plan.sections[:first_page_cap]:
        _draw_section_row(sec, row_y)
        row_y -= 17

    _draw_footer(1, total_pages)
    c.showPage()

    for c_idx, chunk in enumerate(cont_chunks, start=2):
        c.setFillColor(colors.HexColor("#0F172A"))
        c.rect(margin_x, page_h - 54, page_w - 2 * margin_x, 30, fill=1, stroke=0)
        c.setFillColor(colors.white)
        c.setFont(bold_font, 11)
        c.drawString(
            margin_x + 12,
            page_h - 43,
            f"NGTL 5007 TEST BÖLÜMLERİ TABLOSU (DEVAM) — {plan.project_name}",
        )
        cont_tbl_y = page_h - 90
        _draw_table_header(cont_tbl_y)
        ry = cont_tbl_y - 18
        c.setFont(font_name, 8)
        for sec in chunk:
            _draw_section_row(sec, ry)
            ry -= 18
        _draw_footer(c_idx, total_pages)
        c.showPage()

    c.save()
    return buf.getvalue()
