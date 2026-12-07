from __future__ import annotations

from datetime import date
from io import BytesIO

from pydantic import BaseModel
from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, A4, landscape
from reportlab.pdfgen import canvas

from section_engine.domain.models import PipelineProfile, SectioningPlanResult, TestSectionResult, format_kp
from section_engine.domain.physics import (
    GRAVITY_M_PER_S2,
    hydraulic_head_bar,
    pipe_internal_volume_m3,
    slice_elevation_points,
    smys_pressure_bar,
    water_density_kg_per_m3,
)
from section_engine.exporters.font_utils import register_unicode_fonts

NAVY = colors.HexColor("#0F172A")
SLATE = colors.HexColor("#1E3A5F")
MUTED = colors.HexColor("#475569")
BORDER = colors.HexColor("#94A3B8")
LIGHT_BG = colors.HexColor("#F8FAFC")
PASS_BG = colors.HexColor("#DCFCE7")
PASS_FG = colors.HexColor("#166534")
FAIL_BG = colors.HexColor("#FEE2E2")
FAIL_FG = colors.HexColor("#991B1B")
ACCENT_BLUE = colors.HexColor("#1D4ED8")
ACCENT_AMBER = colors.HexColor("#D97706")
ACCENT_RED = colors.HexColor("#DC2626")
ACCENT_TEAL = colors.HexColor("#0F766E")


class ReportMetadata(BaseModel):
    contractor_name: str = "YÜKLENİCİ FİRMA"
    client_name: str = "BOTAŞ / İDARE"
    document_title: str = "HİDROSTATİK TEST VE KURUTMA PROSEDÜRÜ"
    revision: str = "REV: 0"
    report_date: str = ""


def _draw_corporate_header(
    c: canvas.Canvas,
    page_w: float,
    page_h: float,
    meta: ReportMetadata,
    project_name: str,
    subtitle: str,
    page_no: int,
    reg: str,
    bold: str,
) -> float:
    """Draw bordered corporate title block at top of page; return bottom Y of header."""
    mx = 36.0
    top_y = page_h - 32.0
    box_h = 56.0
    box_w = page_w - 2 * mx
    bot_y = top_y - box_h

    c.setStrokeColor(NAVY)
    c.setLineWidth(1.1)
    c.rect(mx, bot_y, box_w, box_h, fill=0, stroke=1)

    col1_w = box_w * 0.23
    col3_w = box_w * 0.23
    col2_w = box_w - col1_w - col3_w
    mid_y = bot_y + 20.0

    # Vertical dividers & horizontal split
    c.line(mx + col1_w, bot_y, mx + col1_w, top_y)
    c.line(mx + col1_w + col2_w, bot_y, mx + col1_w + col2_w, top_y)
    c.line(mx, mid_y, mx + box_w, mid_y)

    # Top cells
    c.setFillColor(SLATE)
    c.setFont(bold, 9)
    c.drawCentredString(mx + col1_w * 0.5, top_y - 22, meta.contractor_name[:26])
    c.setFillColor(NAVY)
    c.setFont(bold, 10)
    c.drawCentredString(mx + col1_w + col2_w * 0.5, top_y - 22, project_name[:56])
    c.setFillColor(ACCENT_RED)
    c.setFont(bold, 9.5)
    c.drawCentredString(mx + col1_w + col2_w + col3_w * 0.5, top_y - 22, meta.client_name[:26])

    # Bottom row cells
    report_dt = meta.report_date or date.today().strftime("%d.%m.%Y")
    c.setFillColor(NAVY)
    c.setFont(bold, 8)
    c.drawCentredString(mx + col1_w * 0.5, bot_y + 6, meta.revision)
    c.setFont(bold, 8.5)
    c.drawCentredString(mx + col1_w + col2_w * 0.5, bot_y + 6, subtitle[:68])
    c.setFont(reg, 8)
    c.drawCentredString(mx + col1_w + col2_w + col3_w * 0.5, bot_y + 6, f"TARİH: {report_dt} | S.{page_no}")

    return bot_y


def _draw_footer_signatures(
    c: canvas.Canvas, page_w: float, page_no: int, reg: str, bold: str
) -> None:
    mx = 36.0
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.7)
    c.line(mx, 44, page_w - mx, 44)
    c.setFillColor(MUTED)
    c.setFont(reg, 6.8)
    left_label = (
        "4-NGTL 0-GN-P-002-5007 R4 | HydroSection Raporu"
        if page_w < 650
        else "4-NGTL 0-GN-P-002-5007 R4 Hidrostatik Test ve İçten Denetleme Şartnamesi | HydroSection Raporu"
    )
    c.drawString(mx, 30, left_label)
    c.setFont(bold, 7.0)
    c.drawRightString(page_w - mx, 30, f"Hazırlayan / Kontrol / İdare Onayı: __________________  (Sayfa {page_no})")


def _draw_cover_page(
    c: canvas.Canvas,
    profile: PipelineProfile,
    plan: SectioningPlanResult,
    meta: ReportMetadata,
    page_no: int,
    reg: str,
    bold: str,
) -> None:
    pw, ph = A4
    c.setPageSize(A4)
    bot_y = _draw_corporate_header(
        c, pw, ph, meta, plan.project_name, meta.document_title, page_no, reg, bold
    )

    mx = 36.0
    # Outer cover frame
    c.setStrokeColor(NAVY)
    c.setLineWidth(1.0)
    c.rect(mx, 64, pw - 2 * mx, bot_y - 72, fill=0, stroke=1)

    c.setFillColor(NAVY)
    c.setFont(bold, 17)
    c.drawCentredString(pw * 0.5, ph * 0.62, "HİDROSTATİK TEST BÖLÜMLERİ HESAPLAMALARI")
    c.setFillColor(SLATE)
    c.setFont(reg, 11)
    c.drawCentredString(pw * 0.5, ph * 0.58, "Bölüm Bazlı SMYS Uygunluk Raporu ve 2D Profil Paftaları")

    # Project parameters box
    box_x = mx + 36
    box_w = pw - 2 * (mx + 36)
    y = ph * 0.49
    rows = [
        ("Proje Adı", plan.project_name),
        ("Uygulanan Şartname", "4-NGTL 0-GN-P-002-5007 R4 & ASME B31.8"),
        ("Boru Dış Çapı (D)", f"{profile.od_mm:.2f} mm ({profile.od_mm / 25.4:.1f}\")"),
        ("Malzeme / SMYS", f"{profile.material_grade} ({profile.smys_mpa:.1f} MPa = {profile.smys_mpa * 10:.1f} bar)"),
        ("Dizayn Basıncı (Pd)", f"{profile.design_pressure_bar:.2f} bar"),
        ("Üst Basınç Limiti Politikası", f"%{plan.policy.smys_limit_pct:.1f} SMYS (Ek marj: {plan.policy.pressure_margin_bar:.1f} bar)"),
        ("Test Suyu Sıcaklığı", f"{plan.policy.water_temp_c:.1f} °C (ρ = {water_density_kg_per_m3(plan.policy.water_temp_c):.2f} kg/m³)"),
        ("Et Kalınlığı Stratejisi", "Farklı WT'de Ayrı Section" if plan.policy.split_on_wt_change else "Birleşik (Muhafazakâr: En Düşük Kot × En İnce WT)"),
        ("Toplam Hat Uzunluğu / Hacmi", f"{plan.total_length_m:,.2f} m ({plan.total_length_m / 1000:.2f} km) / {plan.total_volume_m3:,.2f} m³"),
        ("Oluşturulan Test Bölümü Sayısı", f"{plan.section_count} adet ({'TÜMÜ UYGUN' if plan.feasible_all else 'SINIR AŞIMI VAR'})"),
    ]
    c.setStrokeColor(BORDER)
    for idx, (k, v) in enumerate(rows):
        ry = y - idx * 22
        if idx % 2 == 0:
            c.setFillColor(LIGHT_BG)
            c.rect(box_x, ry - 6, box_w, 22, fill=1, stroke=0)
        c.rect(box_x, ry - 6, box_w, 22, fill=0, stroke=1)
        c.setFillColor(SLATE)
        c.setFont(bold, 8.5)
        c.drawString(box_x + 8, ry + 1, k)
        c.setFillColor(NAVY)
        c.setFont(reg, 8.5)
        c.drawString(box_x + box_w * 0.44, ry + 1, str(v)[:54])

    # Signature grid at bottom of cover
    sig_y = 84
    sig_w = (pw - 2 * mx - 24) / 3.0
    for i, role in enumerate(["HAZIRLAYAN (Yüklenici)", "KONTROL (Yapı Denetim)", "ONAY (İdare)"]):
        sx = mx + 12 + i * sig_w
        c.setStrokeColor(BORDER)
        c.rect(sx, sig_y, sig_w - 8, 56, fill=0, stroke=1)
        c.setFillColor(SLATE)
        c.setFont(bold, 8)
        c.drawCentredString(sx + (sig_w - 8) * 0.5, sig_y + 42, role)
        c.setFillColor(MUTED)
        c.setFont(reg, 7.5)
        c.drawCentredString(sx + (sig_w - 8) * 0.5, sig_y + 12, "Ad Soyad / İmza / Tarih")

    _draw_footer_signatures(c, pw, page_no, reg, bold)
    c.showPage()


def _draw_smys_reference_page(
    c: canvas.Canvas,
    profile: PipelineProfile,
    plan: SectioningPlanResult,
    meta: ReportMetadata,
    page_no: int,
    reg: str,
    bold: str,
) -> int:
    pw, ph = A4
    mx = 36.0
    headers = [
        "Et Kalınlığı\nt (mm)",
        "Malzeme /\nSMYS (MPa)",
        "SMYS\n(psi)",
        "Dış Çap\nD (mm)",
        "İç Çap\nDi (mm)",
        "%100 SMYS\nPt (bar)",
        "İzin Verilen Üst\nLimit (bar)",
        "Birim Hacim\nVpipe (m³/m)",
    ]
    col_x = [mx, mx + 62, mx + 148, mx + 206, mx + 260, mx + 314, mx + 378, mx + 455]

    def _start_smys_page(cur_page: int, is_cont: bool) -> float:
        c.setPageSize(A4)
        bot_y = _draw_corporate_header(
            c, pw, ph, meta, plan.project_name, "BORU DAYANIMI (%100 SMYS) VE BİRİM HACİM TABLOSU", cur_page, reg, bold
        )
        y_cur = bot_y - 26
        c.setFillColor(NAVY)
        c.setFont(bold, 11)
        title_txt = (
            "1. Boru Et Kalınlıklarına Göre %100 SMYS Basınç ve Birim Hacim Hesabı (Devam)"
            if is_cont
            else "1. Boru Et Kalınlıklarına Göre %100 SMYS Basınç ve Birim Hacim Hesabı"
        )
        c.drawString(mx, y_cur, title_txt)
        y_cur -= 16
        c.setFillColor(MUTED)
        c.setFont(reg, 8.5)
        c.drawString(mx, y_cur, "Formül: Pt (%100 SMYS) = (2 × S × t / D) × 10 [bar]    |    Di = D - 2t [mm]    |    Vpipe = π × (Di / 1000)² / 4 [m³/m]")
        y_cur -= 24
        c.setFillColor(SLATE)
        c.rect(mx, y_cur - 6, pw - 2 * mx, 26, fill=1, stroke=0)
        c.setFillColor(colors.white)
        c.setFont(bold, 7.5)
        for title, cx in zip(headers, col_x):
            lines = title.split("\n")
            c.drawString(cx + 4, y_cur + 9, lines[0])
            if len(lines) > 1:
                c.drawString(cx + 4, y_cur - 1, lines[1])
        return y_cur - 24

    cur_page = page_no
    row_y = _start_smys_page(cur_page, False)

    # Collect unique (wt, od, smys, grade) pairs from both profile.wt_segments and evaluated section breakdowns
    seen: dict[tuple[float, float, float], str] = {}
    for seg in profile.wt_segments:
        key = (
            round(seg.wall_thickness_mm, 3),
            round(seg.od_mm or profile.od_mm, 2),
            round(seg.smys_mpa or profile.smys_mpa, 1),
        )
        seen.setdefault(key, seg.material_grade or profile.material_grade)
    for sec in plan.sections:
        for item in sec.wt_breakdown:
            key = (
                round(item.wall_thickness_mm, 3),
                round(item.od_mm, 2),
                round(item.smys_mpa, 1),
            )
            seen.setdefault(key, item.material_grade or profile.material_grade)
    if not seen:
        seen[(round(profile.default_wall_thickness_mm, 3), round(profile.od_mm, 2), round(profile.smys_mpa, 1))] = profile.material_grade

    for idx, ((wt, od, smys), grade) in enumerate(sorted(seen.items())):
        if row_y < 105:
            _draw_footer_signatures(c, pw, cur_page, reg, bold)
            c.showPage()
            cur_page += 1
            row_y = _start_smys_page(cur_page, True)

        di = od - 2.0 * wt
        pt = smys_pressure_bar(od, wt, smys)
        allow = max(pt * (plan.policy.smys_limit_pct / 100.0) - plan.policy.pressure_margin_bar, 0.0)
        vpipe = pipe_internal_volume_m3(od, wt, 1.0)
        smys_psi = smys * 145.0377

        if idx % 2 == 0:
            c.setFillColor(LIGHT_BG)
            c.rect(mx, row_y - 5, pw - 2 * mx, 20, fill=1, stroke=0)
        c.setStrokeColor(BORDER)
        c.rect(mx, row_y - 5, pw - 2 * mx, 20, fill=0, stroke=1)
        c.setFillColor(NAVY)
        c.setFont(reg, 8.2)
        vals = [
            f"{wt:.2f}",
            f"{grade[:10]} ({smys:.0f})",
            f"{smys_psi:,.0f}",
            f"{od:.1f}",
            f"{di:.1f}",
            f"{pt:.2f}",
            f"{allow:.2f}",
            f"{vpipe:.4f}",
        ]
        for val, cx in zip(vals, col_x):
            c.drawString(cx + 4, row_y + 1, val)
        row_y -= 20

    # Acceptance rules summary box
    if row_y < 200:
        _draw_footer_signatures(c, pw, cur_page, reg, bold)
        c.showPage()
        cur_page += 1
        bot_y = _draw_corporate_header(
            c, pw, ph, meta, plan.project_name, "ŞARTNAME KABUL KRİTERLERİ", cur_page, reg, bold
        )
        row_y = bot_y - 26
    else:
        row_y -= 20
    c.setFillColor(SLATE)
    c.setFont(bold, 10)
    c.drawString(mx, row_y, "2. Şartname Kabul Kriterleri (4-NGTL 0-GN-P-002-5007 R4)")
    notes = [
        f"• Madde 4.1: Maksimum test bölümü uzunluğu L <= {plan.policy.max_length_m:,.0f} m ve maksimum su hacmi Vsec <= {plan.policy.max_volume_m3:,.0f} m³.",
        f"• Madde 4.2 (Class 1 & 2): Minimum test basıncı Pmin >= 1.25 × Pd = {profile.design_pressure_bar * 1.25:.2f} bar.",
        f"• Madde 4.2 (Class 3 & 4): Minimum test basıncı Pmin >= 1.50 × Pd = {profile.design_pressure_bar * 1.50:.2f} bar.",
        f"• Madde 4.2 (Üst Basınç Limiti): En düşük kot noktasında Pmax <= %{plan.policy.smys_limit_pct:.1f} SMYS - {plan.policy.pressure_margin_bar:.1f} bar.",
        f"• Madde 5.6: Hidrolik yük ΔP = ρ({plan.policy.water_temp_c:.1f} °C) × Δh × {GRAVITY_M_PER_S2:.5f} / 100.000 [bar].",
        "• Madde 10.4.3: Gömülü başlangıç/bitiş noktalarından 1 m içeride ve arada en fazla 2.500 m mesafede sıcaklık probu yerleştirilir.",
    ]
    row_y -= 18
    c.setFillColor(NAVY)
    c.setFont(reg, 8.5)
    for line in notes:
        c.drawString(mx + 6, row_y, line)
        row_y -= 15

    _draw_footer_signatures(c, pw, cur_page, reg, bold)
    c.showPage()
    return cur_page + 1


def _draw_master_summary_pages(
    c: canvas.Canvas,
    plan: SectioningPlanResult,
    meta: ReportMetadata,
    start_page_no: int,
    reg: str,
    bold: str,
) -> int:
    pw, ph = A4
    mx = 36.0
    cols = [
        ("SEC", mx + 4),
        ("SINIF", mx + 30),
        ("BAŞLANGIÇ\nKP", mx + 64),
        ("BİTİŞ\nKP", mx + 112),
        ("UZUNLUK\n(m)", mx + 160),
        ("HACİM\n(m³)", mx + 206),
        ("KOT MİN/MAX\n(m)", mx + 252),
        ("ΔH\n(m)", mx + 322),
        ("Pmin\n(bar)", mx + 356),
        ("Pmax\n(bar)", mx + 394),
        ("%SMYS", mx + 432),
        ("DURUM", mx + 474),
    ]

    page_no = start_page_no
    per_page = 28
    chunks = [plan.sections[i : i + per_page] for i in range(0, max(len(plan.sections), 1), per_page)]

    for chunk in chunks:
        c.setPageSize(A4)
        bot_y = _draw_corporate_header(
            c, pw, ph, meta, plan.project_name, "HİDROSTATİK TEST BÖLÜMLERİ ÖZET TABLOSU", page_no, reg, bold
        )
        y = bot_y - 24
        c.setFillColor(SLATE)
        c.rect(mx, y - 6, pw - 2 * mx, 24, fill=1, stroke=0)
        c.setFillColor(colors.white)
        c.setFont(bold, 6.8)
        for title, cx in cols:
            parts = title.split("\n")
            c.drawString(cx, y + 7, parts[0])
            if len(parts) > 1:
                c.drawString(cx, y - 2, parts[1])

        ry = y - 23
        for idx, sec in enumerate(chunk):
            if idx % 2 == 0:
                c.setFillColor(LIGHT_BG)
                c.rect(mx, ry - 4, pw - 2 * mx, 18, fill=1, stroke=0)
            c.setStrokeColor(BORDER)
            c.rect(mx, ry - 4, pw - 2 * mx, 18, fill=0, stroke=1)
            c.setFillColor(NAVY)
            c.setFont(reg, 7.2)
            cls_tag = "C3/4" if sec.governing_class >= 3 else "C1/2"
            dh = sec.max_elevation_m - sec.min_elevation_m
            vals = [
                str(sec.section_no),
                cls_tag,
                sec.start_kp_formatted,
                sec.end_kp_formatted,
                f"{sec.length_m:.1f}",
                f"{sec.volume_m3:.1f}",
                f"{sec.min_elevation_m:.1f} / {sec.max_elevation_m:.1f}",
                f"{dh:.2f}",
                f"{sec.p_min_bar:.2f}",
                f"{sec.p_max_bar:.2f}",
                f"%{sec.smys_utilization_pct:.1f}",
                "UYGUN" if sec.feasible else "AŞIM",
            ]
            for idx_col, (val, (_, cx)) in enumerate(zip(vals, cols)):
                if idx_col == len(vals) - 1:
                    c.setFillColor(PASS_FG if sec.feasible else FAIL_FG)
                    c.setFont(bold, 7.2)
                c.drawString(cx, ry + 1, val)
            ry -= 18

        if ry >= 100:
            c.setFillColor(MUTED)
            c.setFont(reg, 7.8)
            c.drawString(
                mx,
                ry - 8,
                f"Toplam Uzunluk: {plan.total_length_m:,.1f} m  |  Toplam Hacim: {plan.total_volume_m3:,.1f} m³  |  "
                f"Kademeli Yeniden Kullanım: {plan.cascade_reusable_m3:,.1f} m³  |  Net Su İhtiyacı: {plan.net_water_demand_m3 or plan.total_volume_m3:,.1f} m³",
            )

        _draw_footer_signatures(c, pw, page_no, reg, bold)
        c.showPage()
        page_no += 1

    return page_no


def _draw_section_calculation_page(
    c: canvas.Canvas,
    profile: PipelineProfile,
    plan: SectioningPlanResult,
    sec: TestSectionResult,
    meta: ReportMetadata,
    page_no: int,
    reg: str,
    bold: str,
) -> None:
    pw, ph = A4
    c.setPageSize(A4)
    bot_y = _draw_corporate_header(
        c,
        pw,
        ph,
        meta,
        plan.project_name,
        f"BÖLÜM {sec.section_no} HESAPLAMA SAYFASI ({sec.start_kp_formatted} – {sec.end_kp_formatted})",
        page_no,
        reg,
        bold,
    )

    mx = 36.0
    box_w = pw - 2 * mx
    y = bot_y - 22

    # Section title bar + status badge
    c.setFillColor(SLATE)
    c.rect(mx, y - 4, box_w, 22, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont(bold, 10)
    c.drawString(mx + 10, y + 3, f"SECTION {sec.section_no}     {sec.start_kp_formatted}  -  {sec.end_kp_formatted}")

    badge_w = 155
    c.setFillColor(PASS_BG if sec.feasible else FAIL_BG)
    c.rect(mx + box_w - badge_w - 4, y - 1, badge_w, 16, fill=1, stroke=0)
    c.setFillColor(PASS_FG if sec.feasible else FAIL_FG)
    c.setFont(bold, 8.2)
    c.drawCentredString(
        mx + box_w - badge_w * 0.5 - 4,
        y + 3,
        "UYGUN (SMYS LİMİTLERİ İÇİNDE)" if sec.feasible else "SINIR AŞIMI / UYGUN DEĞİL",
    )

    # Block 1: Kot Değerleri & Geometri
    y -= 24
    c.setFillColor(NAVY)
    c.setFont(bold, 9.5)
    c.drawString(mx, y, "1. Kot ve Geometri Değerleri")
    y -= 14

    cls_tag = "Class 3 / 4 (1.50 × Pd)" if sec.governing_class >= 3 else "Class 1 / 2 (1.25 × Pd)"
    dh = sec.max_elevation_m - sec.min_elevation_m
    geo_rows = [
        ("Lokasyon Sınıfı", cls_tag, "Başlangıç KP (Ls)", sec.start_kp_formatted),
        ("Başlangıç Kotu (Hs)", f"{sec.start_elevation_m:.3f} m", "Bitiş KP (Le)", sec.end_kp_formatted),
        ("Bitiş Kotu (He)", f"{sec.end_elevation_m:.3f} m", "Bölüm Uzunluğu (L)", f"{sec.length_m:,.2f} m ({f'<= {plan.policy.max_length_m:,.0f} m UYGUN' if sec.within_length_limit else 'LİMİT AŞIMI'})"),
        ("Maksimum Kot (Hmax)", f"{sec.max_elevation_m:.3f} m @ {format_kp(sec.max_elevation_kp_m)}", "Minimum Basınç (Pmin)", f"{sec.p_min_bar:.2f} bar"),
        ("Minimum Kot (Hmin)", f"{sec.min_elevation_m:.3f} m @ {format_kp(sec.min_elevation_kp_m)}", "Maks. Kot Farkı (ΔH)", f"{dh:.3f} m"),
    ]
    c.setStrokeColor(BORDER)
    for i, (k1, v1, k2, v2) in enumerate(geo_rows):
        ry = y - i * 17
        if i % 2 == 0:
            c.setFillColor(LIGHT_BG)
            c.rect(mx, ry - 4, box_w, 17, fill=1, stroke=0)
        c.rect(mx, ry - 4, box_w, 17, fill=0, stroke=1)
        c.setFont(bold, 7.8)
        c.setFillColor(SLATE)
        c.drawString(mx + 6, ry, k1)
        c.drawString(mx + box_w * 0.51, ry, k2)
        c.setFont(reg, 7.8)
        c.setFillColor(NAVY)
        c.drawString(mx + box_w * 0.23, ry, v1)
        c.drawString(mx + box_w * 0.72, ry, v2)

    # Block 2: Basınç Değerleri (Explicit formulas + substituted values)
    y -= len(geo_rows) * 17 + 14
    rho = water_density_kg_per_m3(plan.policy.water_temp_c)
    c.setFillColor(NAVY)
    c.setFont(bold, 9.5)
    c.drawString(mx, y, f"2. Hidrostatik Basınç Hesaplamaları (ρ = {rho:.2f} kg/m³ @ {plan.policy.water_temp_c:.1f} °C, g = {GRAVITY_M_PER_S2:.5f} m/s²)")
    y -= 15

    p_lines = [
        (f"Pmin = {sec.min_test_factor:.2f} × Pd = {sec.min_test_factor:.2f} × {sec.design_pressure_bar:.2f}", f"= {sec.p_min_bar:.3f} bar"),
        (f"Ps = Pmin + (Hmax - Hs)×ρ×g×10^-5 = {sec.p_min_bar:.2f} + ({sec.max_elevation_m:.2f}-{sec.start_elevation_m:.2f})×{rho:.1f}×{GRAVITY_M_PER_S2:.5f}×10^-5", f"= {sec.p_start_bar:.3f} bar"),
        (f"Pe = Pmin + (Hmax - He)×ρ×g×10^-5 = {sec.p_min_bar:.2f} + ({sec.max_elevation_m:.2f}-{sec.end_elevation_m:.2f})×{rho:.1f}×{GRAVITY_M_PER_S2:.5f}×10^-5", f"= {sec.p_end_bar:.3f} bar"),
        (f"Pmax = Pmin + (Hmax - Hmin)×ρ×g×10^-5 = {sec.p_min_bar:.2f} + {dh:.2f}×{rho:.1f}×{GRAVITY_M_PER_S2:.5f}×10^-5", f"= {sec.p_max_bar:.3f} bar"),
        ("Hidrolik Yük Farkı (Pmax - Pmin)", f"= {sec.hydraulic_span_bar:.3f} bar"),
    ]
    for i, (formula, res_str) in enumerate(p_lines):
        ry = y - i * 16
        c.setFillColor(LIGHT_BG if i % 2 == 0 else colors.white)
        c.rect(mx, ry - 4, box_w, 16, fill=1, stroke=0)
        c.setStrokeColor(BORDER)
        c.rect(mx, ry - 4, box_w, 16, fill=0, stroke=1)
        c.setFillColor(NAVY)
        c.setFont(reg, 6.8)
        c.drawString(mx + 6, ry, formula[:118])
        c.setFont(bold, 7.6)
        c.drawRightString(mx + box_w - 6, ry, res_str)

    # Block 3: SMYS & Çevresel Gerilme (Hoop Stress) Doğrulaması
    y -= len(p_lines) * 16 + 14
    c.setFillColor(NAVY)
    c.setFont(bold, 9.5)
    c.drawString(mx, y, "3. Boru SMYS ve Çevresel Gerilme (Hoop Stress) Doğrulaması")
    y -= 15

    safe_wt = max(sec.limiting_wt_mm, 0.1)
    shoop_min = (sec.p_min_bar * sec.limiting_od_mm) / (2.0 * safe_wt * 10.0)
    if plan.policy.local_smys_check:
        shoop_max = (sec.smys_utilization_pct / 100.0) * sec.limiting_smys_mpa
        p_gov_bar = (shoop_max * 2.0 * safe_wt * 10.0) / max(sec.limiting_od_mm, 0.1)
        wt_label = "Kritik Wt"
        shoop_max_expr = (
            f"(Shoop)max,yerel = (P_kritik × D) / (2 × t × 10) = "
            f"({p_gov_bar:.2f} × {sec.limiting_od_mm:.1f}) / (2 × {sec.limiting_wt_mm:.2f} × 10)"
        )
    else:
        shoop_max = (sec.p_max_bar * sec.limiting_od_mm) / (2.0 * safe_wt * 10.0)
        wt_label = "En İnce Wt"
        shoop_max_expr = (
            f"(Shoop)max = (Pmax × D) / (2 × t × 10) = "
            f"({sec.p_max_bar:.2f} × {sec.limiting_od_mm:.1f}) / (2 × {sec.limiting_wt_mm:.2f} × 10)"
        )
    smys_rows = [
        (f"Limit Boru Kesiti: D = {sec.limiting_od_mm:.1f} mm | Di = {sec.limiting_od_mm - 2 * sec.limiting_wt_mm:.1f} mm | {wt_label} = {sec.limiting_wt_mm:.2f} mm", f"SMYS = {sec.limiting_smys_mpa:.1f} MPa"),
        (f"(Shoop)min = (Pmin × D) / (2 × t × 10) = ({sec.p_min_bar:.2f} × {sec.limiting_od_mm:.1f}) / (2 × {sec.limiting_wt_mm:.2f} × 10)", f"= {shoop_min:.2f} MPa"),
        (shoop_max_expr, f"= {shoop_max:.2f} MPa"),
        (f"%100 SMYS = {sec.limiting_p_100_smys_bar:.2f} bar | İzin Verilen Üst (%{plan.policy.smys_limit_pct:.1f} - {plan.policy.pressure_margin_bar:.1f} bar) = {sec.allowable_p_max_bar:.2f} bar", f"Kullanım: %{sec.smys_utilization_pct:.1f} SMYS"),
    ]
    for i, (left_t, right_t) in enumerate(smys_rows):
        ry = y - i * 16
        c.setFillColor(LIGHT_BG if i % 2 == 0 else colors.white)
        c.rect(mx, ry - 4, box_w, 16, fill=1, stroke=0)
        c.setStrokeColor(BORDER)
        c.rect(mx, ry - 4, box_w, 16, fill=0, stroke=1)
        c.setFillColor(NAVY)
        c.setFont(reg, 6.8)
        c.drawString(mx + 6, ry, left_t[:118])
        c.setFont(bold, 7.8)
        c.setFillColor(PASS_FG if (i == 3 and sec.within_pressure_limit) else (FAIL_FG if (i == 3 and not sec.within_pressure_limit) else NAVY))
        c.drawRightString(mx + box_w - 6, ry, right_t)

    # Block 4: Hacim & Et Kalınlığı Segment Dağılımı
    y -= len(smys_rows) * 16 + 12
    c.setFillColor(NAVY)
    c.setFont(bold, 9.5)
    c.drawString(
        mx,
        y,
        f"4. Test Suyu Hacmi ve Et Kalınlığı Dağılımı (Vsec = {sec.volume_m3:,.2f} m³ — "
        f"{f'<= {plan.policy.max_volume_m3:,.0f} m³ UYGUN' if sec.within_volume_limit else 'LİMİT AŞIMI'})",
    )
    y -= 14

    wt_cols = [mx + 4, mx + 82, mx + 160, mx + 235, mx + 305, mx + 375, mx + 448]
    c.setFillColor(SLATE)
    c.rect(mx, y - 4, box_w, 16, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont(bold, 7.2)
    for h_txt, cx in zip(["Baş. KP", "Bit. KP", "Uzunluk (m)", "WT (mm)", "Vpipe (m³/m)", "Hacim (m³)", "%100 SMYS (bar)"], wt_cols):
        c.drawString(cx, y, h_txt)

    ry = y - 15
    wt_rows_to_draw = sec.wt_breakdown if len(sec.wt_breakdown) <= 7 else sec.wt_breakdown[:6]
    for idx, item in enumerate(wt_rows_to_draw):
        vpipe = pipe_internal_volume_m3(item.od_mm, item.wall_thickness_mm, 1.0)
        c.setFillColor(LIGHT_BG if idx % 2 == 0 else colors.white)
        c.rect(mx, ry - 4, box_w, 15, fill=1, stroke=0)
        c.setStrokeColor(BORDER)
        c.rect(mx, ry - 4, box_w, 15, fill=0, stroke=1)
        c.setFillColor(NAVY)
        c.setFont(reg, 7.3)
        for val, cx in zip(
            [
                format_kp(item.start_kp_m),
                format_kp(item.end_kp_m),
                f"{item.length_m:.2f}",
                f"{item.wall_thickness_mm:.2f}",
                f"{vpipe:.4f}",
                f"{item.volume_m3:.2f}",
                f"{item.p_100_smys_bar:.2f}",
            ],
            wt_cols,
        ):
            c.drawString(cx, ry, val)
        ry -= 15

    if len(sec.wt_breakdown) > 7:
        extra_cnt = len(sec.wt_breakdown) - 6
        c.setFillColor(MUTED)
        c.setFont(reg, 7.2)
        c.drawString(mx + 4, ry, f"... (+{extra_cnt} ek et kalınlığı segmenti — tam liste Excel çıktısında yer alır)")
        ry -= 13

    # Block 5: Genişletilmiş Saha & Test Mühendisliği Parametreleri (NGTL 5007)
    ry -= 8
    c.setFillColor(NAVY)
    c.setFont(bold, 9)
    c.drawString(mx, ry, "5. Saha Test Parametreleri (Madde 6, 11, 13, 14.2, 15.2)")
    ry -= 12
    c.setFillColor(NAVY)
    c.setFont(reg, 7.6)
    c.drawString(
        mx + 4,
        ry,
        f"Başlık 1.33×Pmax: {sec.header_rating_bar:.2f} bar | Vp: {sec.vp_m3_per_bar:.4f} m³/bar | "
        f"dP/dT: {sec.dp_dt_bar_per_c:.3f} bar/°C | %0.2 Akma Hacmi: {sec.yield_volume_02pct_m3:.3f} m³",
    )
    ry -= 12
    c.setFillColor(MUTED)
    vents_str = ", ".join(format_kp(k) for k in sec.air_vent_kps[:4]) or "Yok"
    drains_str = ", ".join(format_kp(k) for k in sec.drain_kps[:4]) or "Yok"
    c.drawString(
        mx + 4,
        ry,
        f"Dolum Yönü: {sec.fill_direction} | Hava Tahliye KP: {vents_str} | Boşaltma KP: {drains_str}",
    )

    # Block 6: Sıcaklık Probları (Madde 10.4.1 / 10.4.3)
    ry -= 14
    c.setFillColor(NAVY)
    c.setFont(bold, 9)
    c.drawString(mx, ry, f"6. Sıcaklık Prob Yerleşimi (NGTL 5007 Madde 10.4.3 — {len(sec.probes)} Boru + {len(sec.probes)} Toprak Probu)")
    ry -= 12
    probe_list_str = ", ".join(p.kp_formatted for p in sec.probes[:16])
    if len(sec.probes) > 16:
        probe_list_str += f" ... (+{len(sec.probes) - 16} adet)"
    c.setFillColor(MUTED)
    c.setFont(reg, 7.6)
    c.drawString(mx + 4, ry, f"Prob KP Konumları (Toprak probu borudan 30 cm): {probe_list_str}")

    if sec.features_inside:
        ry -= 12
        feats_str = ", ".join(sec.features_inside[:6])
        c.drawString(mx + 4, ry, f"Bölüm İçindeki Geçiş/Yapılar: {feats_str}")

    causes_list = sec.infeasibility_causes or sec.infeasible_reasons
    if causes_list:
        ry -= 13
        c.setFillColor(FAIL_FG)
        c.setFont(bold, 7.6)
        c.drawString(mx + 4, ry, f"Uyarı / Aşım Gerekçesi: {'; '.join(causes_list)[:115]}")

    _draw_footer_signatures(c, pw, page_no, reg, bold)
    c.showPage()


def _draw_section_2d_profile_page(
    c: canvas.Canvas,
    profile: PipelineProfile,
    plan: SectioningPlanResult,
    sec: TestSectionResult,
    meta: ReportMetadata,
    page_no: int,
    reg: str,
    bold: str,
) -> None:
    """Render Landscape A3 page with Section 2D KP-Elevation Profile & Continuous Pressure Curve."""
    pw, ph = landscape(A3)
    c.setPageSize(landscape(A3))
    bot_y = _draw_corporate_header(
        c,
        pw,
        ph,
        meta,
        plan.project_name,
        f"BÖLÜM {sec.section_no} — 2D PROFİL ÇİZİMİ VE BASINÇ ZARFI ({sec.start_kp_formatted} – {sec.end_kp_formatted})",
        page_no,
        reg,
        bold,
    )

    mx = 42.0
    chart_x0 = 92.0
    chart_x1 = pw - mx - 16
    top_y1 = bot_y - 28.0
    top_y0 = 408.0
    bot_y1 = 356.0
    bot_y0 = 84.0

    # Upper chart: 2D KP-Elevation Profile
    c.setFillColor(NAVY)
    c.setFont(bold, 11.0)
    c.drawString(
        chart_x0,
        top_y1 + 8,
        f"2D BÖLÜM PROFİLİ — {sec.label} | L = {sec.length_m:,.1f} m | Hs = {sec.start_elevation_m:.2f} m | "
        f"He = {sec.end_elevation_m:.2f} m | Hmin = {sec.min_elevation_m:.2f} m | Hmax = {sec.max_elevation_m:.2f} m",
    )
    c.setStrokeColor(BORDER)
    c.setLineWidth(1.0)
    c.rect(chart_x0, top_y0, chart_x1 - chart_x0, top_y1 - top_y0, fill=0, stroke=1)

    sorted_pts = sorted(profile.points, key=lambda p: p.kp_m)
    sliced = slice_elevation_points(sorted_pts, sec.start_kp_m, sec.end_kp_m)
    min_kp = sec.start_kp_m
    max_kp = max(sec.end_kp_m, min_kp + 1.0)
    elevs = [el for _, el in sliced] or [0.0]
    min_el = min(elevs)
    max_el = max(elevs)
    span_el = max(max_el - min_el, 8.0)
    pad_min_el = min_el - span_el * 0.14
    pad_max_el = max_el + span_el * 0.16

    def sx(kp: float) -> float:
        return chart_x0 + ((kp - min_kp) / (max_kp - min_kp)) * (chart_x1 - chart_x0)

    def sy_el(el: float) -> float:
        return top_y0 + ((el - pad_min_el) / (pad_max_el - pad_min_el)) * (top_y1 - top_y0)

    # Elevation grid
    c.setFont(reg, 8.5)
    for i in range(6):
        el_v = pad_min_el + (pad_max_el - pad_min_el) * (i / 5.0)
        yy = sy_el(el_v)
        c.setStrokeColor(colors.HexColor("#E2E8F0"))
        c.setLineWidth(0.5)
        c.line(chart_x0, yy, chart_x1, yy)
        c.setFillColor(MUTED)
        c.drawRightString(chart_x0 - 6, yy - 3, f"{el_v:.1f} m")

    # Elevation profile shaded area & polyline
    if len(sliced) >= 2:
        c.saveState()
        fill_path = c.beginPath()
        fill_path.moveTo(sx(sliced[0][0]), top_y0)
        for kp, el in sliced:
            fill_path.lineTo(sx(kp), sy_el(el))
        fill_path.lineTo(sx(sliced[-1][0]), top_y0)
        fill_path.close()
        c.setFillColor(colors.HexColor("#CBD5E1"))
        c.setFillAlpha(0.35)
        c.drawPath(fill_path, stroke=0, fill=1)
        c.restoreState()

        c.setStrokeColor(NAVY)
        c.setLineWidth(1.8)
        line_path = c.beginPath()
        line_path.moveTo(sx(sliced[0][0]), sy_el(sliced[0][1]))
        for kp, el in sliced[1:]:
            line_path.lineTo(sx(kp), sy_el(el))
        c.drawPath(line_path, stroke=1, fill=0)

    # Callout dots for Hmin, Hmax, Hs, He (merge coincident points so labels never collide)
    raw_callouts = [
        (sec.start_kp_m, sec.start_elevation_m, "Hs", ACCENT_BLUE),
        (sec.end_kp_m, sec.end_elevation_m, "He", ACCENT_BLUE),
        (sec.max_elevation_kp_m, sec.max_elevation_m, "Hmax", ACCENT_RED),
        (sec.min_elevation_kp_m, sec.min_elevation_m, "Hmin", ACCENT_TEAL),
    ]
    grouped_callouts: list[tuple[float, float, list[str], object]] = []
    for c_kp, c_el, tag, col in raw_callouts:
        matched = False
        for idx_g, (g_kp, g_el, g_tags, g_col) in enumerate(grouped_callouts):
            if abs(c_kp - g_kp) < 2.0 and abs(c_el - g_el) < 0.05:
                g_tags.append(tag)
                if tag in ("Hmax", "Hmin"):
                    grouped_callouts[idx_g] = (g_kp, g_el, g_tags, col)
                matched = True
                break
        if not matched:
            grouped_callouts.append((c_kp, c_el, [tag], col))

    placed_labels: list[tuple[float, float]] = []
    for c_kp, c_el, tags, col in grouped_callouts:
        cx_p, cy_p = sx(c_kp), sy_el(c_el)
        c.setFillColor(col)
        c.circle(cx_p, cy_p, 3.6, fill=1, stroke=0)
        c.setFont(bold, 8.5)
        txt = f"{'/'.join(tags)} {c_el:.1f}m"
        tx = min(max(cx_p, chart_x0 + 44), chart_x1 - 48)
        ty = min(cy_p + 8, top_y1 - 13)
        if any(abs(tx - px) < 74 and abs(ty - py) < 14 for px, py in placed_labels):
            ty = max(cy_p - 14, top_y0 + 8)
        placed_labels.append((tx, ty))
        c.drawCentredString(tx, ty, txt)

    # Temperature probe markers on upper chart baseline
    for pr in sec.probes:
        px = sx(pr.kp_m)
        c.setStrokeColor(ACCENT_TEAL)
        c.setLineWidth(1.0)
        c.line(px, top_y0, px, top_y0 + 9)

    # Lower chart: Continuous Hydrostatic Pressure P(x) vs SMYS limits
    c.setFillColor(NAVY)
    c.setFont(bold, 11.0)
    c.drawString(
        chart_x0,
        bot_y1 + 8,
        f"2D BASINÇ PROFİLİ VE SMYS UYGUNLUĞU — Pmin = {sec.p_min_bar:.2f} bar | "
        f"Pmax = {sec.p_max_bar:.2f} bar | %100 SMYS = {sec.limiting_p_100_smys_bar:.2f} bar (%{sec.smys_utilization_pct:.1f})",
    )
    c.setStrokeColor(BORDER)
    c.setLineWidth(1.0)
    c.rect(chart_x0, bot_y0, chart_x1 - chart_x0, bot_y1 - bot_y0, fill=0, stroke=1)

    p_vals = [
        sec.p_min_bar + hydraulic_head_bar(sec.max_elevation_m - el, plan.policy.water_temp_c)
        for _, el in sliced
    ]
    p_low = max(0.0, sec.p_min_bar * 0.85)
    p_high = max(sec.limiting_p_100_smys_bar, sec.p_max_bar, sec.allowable_p_max_bar) * 1.08

    def sy_p(pv: float) -> float:
        return bot_y0 + ((pv - p_low) / max(p_high - p_low, 1.0)) * (bot_y1 - bot_y0)

    c.setFont(reg, 8.5)
    for i in range(6):
        p_tick = p_low + (p_high - p_low) * (i / 5.0)
        yy = sy_p(p_tick)
        c.setStrokeColor(colors.HexColor("#E2E8F0"))
        c.setLineWidth(0.5)
        c.line(chart_x0, yy, chart_x1, yy)
        c.setFillColor(MUTED)
        c.drawRightString(chart_x0 - 6, yy - 3, f"{p_tick:.1f} bar")

    # Limit lines: %100 SMYS, Allowable Max, Pmin (alternate left/right if vertical gap < 14pt)
    placed_right_y: list[float] = []
    for p_val, col, dash, lbl in [
        (sec.limiting_p_100_smys_bar, ACCENT_RED, (4, 3), f"%100 SMYS ({sec.limiting_p_100_smys_bar:.1f} bar)"),
        (sec.allowable_p_max_bar, ACCENT_AMBER, (6, 3), f"İzin Verilen Üst ({sec.allowable_p_max_bar:.1f} bar)"),
        (sec.p_min_bar, ACCENT_BLUE, None, f"Pmin ({sec.p_min_bar:.1f} bar)"),
    ]:
        yy = sy_p(p_val)
        c.setStrokeColor(col)
        c.setLineWidth(1.4)
        if dash:
            c.setDash(*dash)
        c.line(chart_x0, yy, chart_x1, yy)
        c.setDash()
        c.setFillColor(col)
        c.setFont(bold, 8.5)
        if any(abs(yy - py) < 14 for py in placed_right_y):
            c.drawString(chart_x0 + 8, yy + 4, lbl)
        else:
            placed_right_y.append(yy)
            c.drawRightString(chart_x1 - 6, yy + 4, lbl)

    # Hydrostatic pressure curve along section
    if len(sliced) >= 2:
        c.setStrokeColor(ACCENT_TEAL if sec.within_pressure_limit else ACCENT_RED)
        c.setLineWidth(2.2)
        p_path = c.beginPath()
        p_path.moveTo(sx(sliced[0][0]), sy_p(p_vals[0]))
        for (kp, _), pv in zip(sliced[1:], p_vals[1:]):
            p_path.lineTo(sx(kp), sy_p(pv))
        c.drawPath(p_path, stroke=1, fill=0)

    # Shared KP axis ticks at bottom
    c.setFillColor(NAVY)
    c.setFont(reg, 8.5)
    for i in range(13):
        kp_t = min_kp + (max_kp - min_kp) * (i / 12.0)
        xt = sx(kp_t)
        c.setStrokeColor(colors.HexColor("#E2E8F0"))
        c.setLineWidth(0.5)
        c.line(xt, top_y0, xt, top_y1)
        c.line(xt, bot_y0, xt, bot_y1)
        c.setStrokeColor(NAVY)
        c.line(xt, bot_y0, xt, bot_y0 - 5)
        c.drawCentredString(xt, bot_y0 - 16, format_kp(kp_t))

    _draw_footer_signatures(c, pw, page_no, reg, bold)
    c.showPage()


def export_detailed_report_pdf_bytes(
    profile: PipelineProfile,
    plan: SectioningPlanResult,
    metadata: ReportMetadata | None = None,
) -> bytes:
    """Generate corporate multi-page calculation + per-section 2D profile PDF report."""
    meta = metadata or ReportMetadata()
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    reg, bold = register_unicode_fonts()

    page_no = 1
    _draw_cover_page(c, profile, plan, meta, page_no, reg, bold)
    page_no += 1

    page_no = _draw_smys_reference_page(c, profile, plan, meta, page_no, reg, bold)

    page_no = _draw_master_summary_pages(c, plan, meta, page_no, reg, bold)

    for sec in plan.sections:
        _draw_section_calculation_page(c, profile, plan, sec, meta, page_no, reg, bold)
        page_no += 1
        _draw_section_2d_profile_page(c, profile, plan, sec, meta, page_no, reg, bold)
        page_no += 1

    c.save()
    return buf.getvalue()
