from __future__ import annotations

from io import BytesIO

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from section_engine.domain.models import PipelineProfile, SectioningPlanResult, format_kp


def _style_header(ws, row_idx: int, col_count: int) -> None:
    fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    font = Font(bold=True, color="FFFFFF", size=10)
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _auto_fit(ws) -> None:
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            val = str(cell.value or "")
            max_len = max(max_len, len(val))
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 42)


def export_excel_bytes(profile: PipelineProfile, plan: SectioningPlanResult) -> bytes:
    """Export sectioning plan to Excel aligned with NGTL 5007 Sections 5.1-5.4 & 10.4.3."""
    wb = openpyxl.Workbook()

    # Sheet 1: Test Bölümleri Özeti
    ws1 = wb.active
    ws1.title = "Test Bölümleri Özeti"
    ws1.append([f"Proje: {plan.project_name}", f"OD: {profile.od_mm:.1f} mm", f"SMYS: {profile.smys_mpa:.1f} MPa ({profile.material_grade})", f"Dizayn Basıncı: {profile.design_pressure_bar:.1f} bar", f"Bölüm Sayısı: {plan.section_count}"])
    ws1.append([])

    headers1 = [
        "Bölüm No",
        "Etiket",
        "Başlangıç KP",
        "Bitiş KP",
        "Uzunluk (m)",
        "Hacim (m³)",
        "Başlangıç Kotu (m)",
        "Bitiş Kotu (m)",
        "Min Kot (m)",
        "Max Kot (m)",
        "Yöneten Class",
        "Pmin (bar)",
        "Hidrolik Yük ΔP (bar)",
        "Pmax (bar)",
        "Pstart (bar)",
        "Pend (bar)",
        "Limit Et Kalınlığı (mm)",
        "100% SMYS (bar)",
        "İzin Verilen Üst Limit (bar)",
        "%SMYS Kullanımı",
        "Prob Sayısı",
        "Başlangıç Su Kaynağı",
        "Bitiş Su Kaynağı",
        "Uygunluk",
        "Uygunsuzluk / Not",
    ]
    ws1.append(headers1)
    _style_header(ws1, 3, len(headers1))

    pass_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    fail_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")

    for s in plan.sections:
        row_vals = [
            s.section_no,
            s.label,
            s.start_kp_formatted,
            s.end_kp_formatted,
            s.length_m,
            s.volume_m3,
            s.start_elevation_m,
            s.end_elevation_m,
            s.min_elevation_m,
            s.max_elevation_m,
            f"Class {s.governing_class} ({s.min_test_factor:.2f}x)",
            s.p_min_bar,
            s.hydraulic_span_bar,
            s.p_max_bar,
            s.p_start_bar,
            s.p_end_bar,
            s.limiting_wt_mm,
            s.limiting_p_100_smys_bar,
            s.allowable_p_max_bar,
            s.smys_utilization_pct,
            len(s.probes),
            s.nearest_start_water_source or "-",
            s.nearest_end_water_source or "-",
            "UYGUN" if s.feasible else "UYGUN DEĞİL",
            "; ".join(s.infeasible_reasons) if s.infeasible_reasons else "-",
        ]
        ws1.append(row_vals)
        status_cell = ws1.cell(row=ws1.max_row, column=24)
        status_cell.fill = pass_fill if s.feasible else fail_fill
        status_cell.font = Font(bold=True)

    _auto_fit(ws1)

    # Sheet 2: Et Kalınlığı Dağılımı
    ws2 = wb.create_sheet("Et Kalınlığı Dağılımı")
    headers2 = [
        "Bölüm No",
        "Başlangıç KP",
        "Bitiş KP",
        "Segment Uzunluğu (m)",
        "Dış Çap OD (mm)",
        "Et Kalınlığı WT (mm)",
        "SMYS (MPa)",
        "Malzeme",
        "Hacim (m³)",
        "100% SMYS Basıncı (bar)",
    ]
    ws2.append(headers2)
    _style_header(ws2, 1, len(headers2))
    for s in plan.sections:
        for item in s.wt_breakdown:
            ws2.append([
                s.section_no,
                format_kp(item.start_kp_m),
                format_kp(item.end_kp_m),
                item.length_m,
                item.od_mm,
                item.wall_thickness_mm,
                item.smys_mpa,
                item.material_grade,
                item.volume_m3,
                item.p_100_smys_bar,
            ])
    _auto_fit(ws2)

    # Sheet 3: Sıcaklık Probları (Madde 10.4.3)
    ws3 = wb.create_sheet("Sıcaklık Probları (10.4.3)")
    headers3 = ["Bölüm No", "Prob No", "KP (m)", "KP", "Bölüm Başından Mesafe (m)", "Konum Rolü"]
    ws3.append(headers3)
    _style_header(ws3, 1, len(headers3))
    role_map = {
        "start_offset": "Başlangıç +1 m (Gömülü)",
        "end_offset": "Bitiş -1 m (Gömülü)",
        "intermediate": "Ara Prob (<= 2.5 km)",
    }
    for s in plan.sections:
        for p in s.probes:
            ws3.append([
                s.section_no,
                p.index,
                p.kp_m,
                p.kp_formatted,
                p.distance_from_start_m,
                role_map.get(p.role, p.role),
            ])
    _auto_fit(ws3)

    # Sheet 4: Profil Verisi
    ws4 = wb.create_sheet("Birleştirilmiş Profil")
    headers4 = ["KP (m)", "KP", "Zemin Kotu (m)", "Boru Kotu (m)", "Kaynak Dosya"]
    ws4.append(headers4)
    _style_header(ws4, 1, len(headers4))
    for pt in profile.points:
        ws4.append([
            pt.kp_m,
            format_kp(pt.kp_m),
            pt.ground_elev_m,
            pt.pipe_elev_m if pt.pipe_elev_m is not None else "",
            pt.source_file,
        ])
    _auto_fit(ws4)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
