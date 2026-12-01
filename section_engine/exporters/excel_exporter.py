from __future__ import annotations

from io import BytesIO

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from section_engine.domain.models import PipelineProfile, SectioningPlanResult, format_kp
from section_engine.domain.physics import generate_ab_table

_THIN_SIDE = Side(border_style="thin", color="CBD5E1")
_CELL_BORDER = Border(left=_THIN_SIDE, right=_THIN_SIDE, top=_THIN_SIDE, bottom=_THIN_SIDE)


def _safe_cell(val: object) -> object:
    """Neutralize leading formula characters in user-supplied string cells."""
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@"):
        return f"'{val}"
    return val


def _style_header(ws, row_idx: int, col_count: int) -> None:
    fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    font = Font(bold=True, color="FFFFFF", size=10)
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = fill
        cell.font = font
        cell.border = _CELL_BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _apply_table_formatting(
    ws,
    start_row: int,
    end_row: int,
    col_formats: dict[int, str] | None = None,
) -> None:
    col_formats = col_formats or {}
    row_count = end_row - start_row + 1
    if row_count > 1500:
        for c_idx, num_fmt in col_formats.items():
            for (cell,) in ws.iter_rows(
                min_row=start_row, max_row=end_row, min_col=c_idx, max_col=c_idx
            ):
                if isinstance(cell.value, (int, float)):
                    cell.number_format = num_fmt
        return

    for row in ws.iter_rows(min_row=start_row, max_row=end_row, max_col=ws.max_column):
        for c_idx, cell in enumerate(row, start=1):
            cell.border = _CELL_BORDER
            if c_idx in col_formats and isinstance(cell.value, (int, float)):
                cell.number_format = col_formats[c_idx]


def _auto_fit(ws) -> None:
    max_row = ws.max_row or 0
    max_col = ws.max_column or 0
    if max_row == 0 or max_col == 0:
        return
    widths = [0] * max_col
    row_ranges = [(1, max_row)] if max_row <= 300 else [(1, 200), (max(201, max_row - 49), max_row)]
    for r0, r1 in row_ranges:
        for row in ws.iter_rows(min_row=r0, max_row=r1, max_col=max_col, values_only=True):
            for idx, raw_val in enumerate(row):
                val = str(raw_val or "")
                if val.startswith("="):
                    val = "123456.78"
                if len(val) > widths[idx]:
                    widths[idx] = len(val)
    for idx, max_len in enumerate(widths, start=1):
        col_letter = get_column_letter(idx)
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 42)


def export_excel_bytes(profile: PipelineProfile, plan: SectioningPlanResult) -> bytes:
    """Export sectioning plan to Excel aligned with NGTL 5007 Sections 5.1-5.5, 10.4.3 & 13-15."""
    wb = openpyxl.Workbook()

    # Sheet 1: Test Bölümleri Özeti
    ws1 = wb.active
    ws1.title = "Test Bölümleri Özeti"
    ws1.append([
        _safe_cell(f"Proje: {plan.project_name}"),
        f"OD: {profile.od_mm:.1f} mm",
        f"SMYS: {profile.smys_mpa:.1f} MPa ({profile.material_grade})",
        f"Dizayn Basıncı: {profile.design_pressure_bar:.1f} bar",
        f"Bölüm Sayısı: {plan.section_count}",
        f"Net Su İhtiyacı: {plan.net_water_demand_m3:.1f} m³",
        f"Kademeli Yeniden Kullanım: {plan.cascade_reusable_m3:.1f} m³",
    ])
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
        "Min Kot KP",
        "Max Kot (m)",
        "Max Kot KP",
        "Yöneten Class",
        "Pmin (bar)",
        "Hidrolik Yük ΔP (bar)",
        "Pmax (bar)",
        "Pstart (bar)",
        "Pend (bar)",
        "Başlık 1.33× (bar)",
        "Limit Et Kalınlığı (mm)",
        "100% SMYS (bar)",
        "İzin Verilen Üst Limit (bar)",
        "%SMYS Kullanımı",
        "Vp (m³/bar)",
        "dP/dT (bar/°C)",
        "%0.2 Akma Hacmi (m³)",
        "Dolum Yönü",
        "Prob Sayısı",
        "Başlangıç Su Kaynağı",
        "Bitiş Su Kaynağı",
        "Uygunluk",
        "Uygunsuzluk / Not",
    ]
    ws1.append(headers1)
    _style_header(ws1, 3, len(headers1))
    ws1.freeze_panes = "A4"

    pass_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    fail_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    total_fill = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")

    data_start_row = 4
    for s in plan.sections:
        causes_txt = "; ".join(s.infeasibility_causes or s.infeasible_reasons) or "-"
        row_vals = [
            s.section_no,
            _safe_cell(s.label),
            _safe_cell(s.start_kp_formatted),
            _safe_cell(s.end_kp_formatted),
            s.length_m,
            s.volume_m3,
            s.start_elevation_m,
            s.end_elevation_m,
            s.min_elevation_m,
            _safe_cell(format_kp(s.min_elevation_kp_m)),
            s.max_elevation_m,
            _safe_cell(format_kp(s.max_elevation_kp_m)),
            f"Class {s.governing_class} ({s.min_test_factor:.2f}x)",
            s.p_min_bar,
            s.hydraulic_span_bar,
            s.p_max_bar,
            s.p_start_bar,
            s.p_end_bar,
            s.header_rating_bar,
            s.limiting_wt_mm,
            s.limiting_p_100_smys_bar,
            s.allowable_p_max_bar,
            s.smys_utilization_pct,
            s.vp_m3_per_bar,
            s.dp_dt_bar_per_c,
            s.yield_volume_02pct_m3,
            _safe_cell(s.fill_direction),
            len(s.probes),
            _safe_cell(s.nearest_start_water_source or "-"),
            _safe_cell(s.nearest_end_water_source or "-"),
            "UYGUN" if s.feasible else "UYGUN DEĞİL",
            _safe_cell(causes_txt),
        ]
        ws1.append(row_vals)
        status_cell = ws1.cell(row=ws1.max_row, column=31)
        status_cell.fill = pass_fill if s.feasible else fail_fill
        status_cell.font = Font(bold=True)

    data_end_row = ws1.max_row
    if plan.sections:
        tot_row_idx = data_end_row + 1
        ws1.append([
            "",
            "TOPLAM / ÖZET",
            _safe_cell(plan.sections[0].start_kp_formatted),
            _safe_cell(plan.sections[-1].end_kp_formatted),
            f"=SUM(E{data_start_row}:E{data_end_row})",
            f"=SUM(F{data_start_row}:F{data_end_row})",
            "",
            "",
            f"=MIN(I{data_start_row}:I{data_end_row})",
            "",
            f"=MAX(K{data_start_row}:K{data_end_row})",
            "",
            "",
            f"=MIN(N{data_start_row}:N{data_end_row})",
            f"=MAX(O{data_start_row}:O{data_end_row})",
            f"=MAX(P{data_start_row}:P{data_end_row})",
            "",
            "",
            f"=MAX(S{data_start_row}:S{data_end_row})",
            f"=MIN(T{data_start_row}:T{data_end_row})",
            "",
            "",
            f"=MAX(W{data_start_row}:W{data_end_row})",
            f"=SUM(X{data_start_row}:X{data_end_row})",
            "",
            f"=SUM(Z{data_start_row}:Z{data_end_row})",
            "",
            f"=SUM(AB{data_start_row}:AB{data_end_row})",
            "",
            "",
            "TÜMÜ UYGUN" if plan.feasible_all else "AŞIM VAR",
            "",
        ])
        for c_idx in range(1, len(headers1) + 1):
            c_cell = ws1.cell(row=tot_row_idx, column=c_idx)
            c_cell.fill = total_fill
            c_cell.font = Font(bold=True)
            c_cell.border = _CELL_BORDER
        _apply_table_formatting(
            ws1,
            data_start_row,
            tot_row_idx,
            {
                5: "#,##0.00",
                6: "#,##0.00",
                7: "0.00",
                8: "0.00",
                9: "0.00",
                11: "0.00",
                14: "0.00",
                15: "0.00",
                16: "0.00",
                17: "0.00",
                18: "0.00",
                19: "0.00",
                20: "0.00",
                21: "0.00",
                22: "0.00",
                23: "0.0",
                24: "0.0000",
                25: "0.000",
                26: "0.000",
            },
        )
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
    ws2.freeze_panes = "A2"
    for s in plan.sections:
        for item in s.wt_breakdown:
            r_idx = ws2.max_row + 1
            ws2.append([
                s.section_no,
                format_kp(item.start_kp_m),
                format_kp(item.end_kp_m),
                item.length_m,
                item.od_mm,
                item.wall_thickness_mm,
                item.smys_mpa,
                _safe_cell(item.material_grade),
                item.volume_m3,
                f"=(2*G{r_idx}*F{r_idx}/E{r_idx})*10",
            ])
    if ws2.max_row >= 2:
        _apply_table_formatting(
            ws2, 2, ws2.max_row, {4: "#,##0.00", 5: "0.0", 6: "0.00", 7: "0.0", 9: "#,##0.00", 10: "0.00"}
        )
    _auto_fit(ws2)

    # Sheet 3: Sıcaklık Probları (Madde 10.4.1 & 10.4.3)
    ws3 = wb.create_sheet("Sıcaklık Probları (10.4.3)")
    headers3 = [
        "Bölüm No",
        "Prob No",
        "KP (m)",
        "KP",
        "Bölüm Başından Mesafe (m)",
        "Konum Rolü",
        "Toprak Probu (30 cm)",
    ]
    ws3.append(headers3)
    _style_header(ws3, 1, len(headers3))
    ws3.freeze_panes = "A2"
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
                f"Var ({p.soil_probe_offset_cm:.0f} cm)" if p.has_soil_probe else "Yok",
            ])
    if ws3.max_row >= 2:
        _apply_table_formatting(ws3, 2, ws3.max_row, {3: "#,##0.00", 5: "#,##0.00"})
    _auto_fit(ws3)

    # Sheet 4: Özel Geçişler ve Su Kaynakları
    ws4 = wb.create_sheet("Özel Geçişler ve Su Kaynakları")
    headers4 = ["Tür", "Ad / Açıklama", "Başlangıç KP", "Bitiş KP", "Amaç / Kural", "Not"]
    ws4.append(headers4)
    _style_header(ws4, 1, len(headers4))
    ws4.freeze_panes = "A2"
    for feat in profile.features:
        ws4.append([
            feat.feature_type,
            _safe_cell(feat.name),
            format_kp(feat.kp_start_m),
            format_kp(feat.kp_end_m),
            "Ön Test / Başlık Yasak" if feat.forbid_header else "Normal",
            _safe_cell(feat.typical_ref or "-"),
        ])
    purpose_map = {"supply": "Su Temin", "discharge": "Su Boşaltma", "both": "Temin + Boşaltma"}
    for ws_pt in profile.water_sources:
        ws4.append([
            "water_source",
            _safe_cell(ws_pt.name),
            format_kp(ws_pt.kp_m),
            format_kp(ws_pt.kp_m),
            purpose_map.get(ws_pt.purpose, ws_pt.purpose),
            _safe_cell(ws_pt.notes or ("Yol erişimi var" if ws_pt.has_road_access else "Yol erişimi yok")),
        ])
    _auto_fit(ws4)

    # Sheet 5: Yatay Kurplar (SOME)
    ws5 = wb.create_sheet("Yatay Kurplar (SOME)")
    headers5 = ["SOME No", "KP (m)", "KP", "TO KP", "TF KP", "Yarıçap R (m)", "Teğet T (m)", "Yay L (m)", "Easting (m)", "Northing (m)"]
    ws5.append(headers5)
    _style_header(ws5, 1, len(headers5))
    ws5.freeze_panes = "A2"
    for c_pt in profile.horizontal_curves:
        ws5.append([
            _safe_cell(c_pt.some_no or "-"),
            c_pt.kp_m,
            format_kp(c_pt.kp_m),
            format_kp(c_pt.to_kp_m) if c_pt.to_kp_m is not None else "-",
            format_kp(c_pt.tf_kp_m) if c_pt.tf_kp_m is not None else "-",
            c_pt.radius_m,
            c_pt.tangent_m,
            c_pt.arc_length_m,
            c_pt.easting_m if c_pt.easting_m is not None else "",
            c_pt.northing_m if c_pt.northing_m is not None else "",
        ])
    _auto_fit(ws5)

    # Sheet 6: NGTL 5.5 A-B Tablosu
    ws6 = wb.create_sheet("NGTL 5.5 A-B Tablosu")
    headers6 = ["Sıcaklık (°C)", "Basınç (bar)", "A (10⁻⁶ / bar)", "B (10⁻⁶ / °C)"]
    ws6.append(headers6)
    _style_header(ws6, 1, len(headers6))
    ws6.freeze_panes = "A2"
    for row in generate_ab_table():
        ws6.append([row["temp_c"], row["pressure_bar"], row["a_1e6_per_bar"], row["b_1e6_per_c"]])
    _apply_table_formatting(ws6, 2, ws6.max_row, {1: "0", 2: "0", 3: "0.000", 4: "0.000"})
    _auto_fit(ws6)

    # Sheet 7: Birleştirilmiş Profil
    ws7 = wb.create_sheet("Birleştirilmiş Profil")
    headers7 = ["KP (m)", "KP", "Zemin Kotu (m)", "Boru Kotu (m)", "Kaynak Dosya"]
    ws7.append(headers7)
    _style_header(ws7, 1, len(headers7))
    ws7.freeze_panes = "A2"
    for pt in profile.points:
        ws7.append([
            pt.kp_m,
            format_kp(pt.kp_m),
            pt.ground_elev_m,
            pt.pipe_elev_m if pt.pipe_elev_m is not None else "",
            _safe_cell(pt.source_file),
        ])
    if ws7.max_row >= 2:
        _apply_table_formatting(ws7, 2, ws7.max_row, {1: "#,##0.00", 3: "0.000", 4: "0.000"})
    _auto_fit(ws7)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
