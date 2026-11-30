from __future__ import annotations

import json
from io import BytesIO, StringIO

import ezdxf
import openpyxl
import pytest

from section_engine.domain import ElevationPoint, PipelineProfile, SectioningPolicy, WallThicknessSegment, optimize_sections
from section_engine.exporters import (
    export_dxf_bytes,
    export_excel_bytes,
    export_hydro_sessions_json_bytes,
    export_pdf_bytes,
)


def _sample_profile_and_plan():
    profile = PipelineProfile(
        project_name="Örnek İletim Hattı",
        od_mm=406.4,
        default_wall_thickness_mm=6.4,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=[
            ElevationPoint(kp_m=0.0, ground_elev_m=100.0, pipe_elev_m=98.5),
            ElevationPoint(kp_m=5000.0, ground_elev_m=145.0, pipe_elev_m=143.5),
            ElevationPoint(kp_m=10000.0, ground_elev_m=92.0, pipe_elev_m=90.5),
        ],
        wt_segments=[
            WallThicknessSegment(start_kp_m=0.0, end_kp_m=6000.0, wall_thickness_mm=6.4),
            WallThicknessSegment(start_kp_m=6000.0, end_kp_m=10000.0, wall_thickness_mm=8.0),
        ],
    )
    plan = optimize_sections(profile, SectioningPolicy())
    return profile, plan


def test_exporters_produce_valid_outputs():
    profile, plan = _sample_profile_and_plan()

    xlsx_bytes = export_excel_bytes(profile, plan)
    wb = openpyxl.load_workbook(BytesIO(xlsx_bytes))
    assert "Test Bölümleri Özeti" in wb.sheetnames
    assert "Sıcaklık Probları (10.4.3)" in wb.sheetnames

    pdf_bytes = export_pdf_bytes(profile, plan)
    assert pdf_bytes.startswith(b"%PDF")
    assert len(pdf_bytes) > 1500

    dxf_bytes = export_dxf_bytes(profile, plan)
    doc = ezdxf.read(StringIO(dxf_bytes.decode("utf-8")))
    assert len(doc.modelspace()) >= 4

    json_bytes = export_hydro_sessions_json_bytes(profile, plan)
    data = json.loads(json_bytes.decode("utf-8"))
    assert data["schema"] == "hydro_test_sessions_v1"
    assert len(data["sessions"]) == plan.section_count
    assert "geometry_segments" in data["sessions"][0]
    assert "inputs" in data["sessions"][0]


def test_exporters_many_sections_and_infeasible_branch():
    # 13 sections (> 11 row limit in single-page PDF summary table) including an infeasible drop
    pts = [ElevationPoint(kp_m=float(i * 1000), ground_elev_m=200.0 if i % 2 == 0 else 50.0) for i in range(14)]
    profile = PipelineProfile(
        project_name="Çok Bölümlü & Aşımlı Hat",
        od_mm=406.4,
        default_wall_thickness_mm=5.0,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=pts,
    )
    from section_engine.domain import evaluate_custom_splits

    plan = evaluate_custom_splits(profile, [float(i * 1000) for i in range(1, 13)])
    assert plan.section_count == 13
    assert plan.feasible_all is False

    xlsx_bytes = export_excel_bytes(profile, plan)
    wb = openpyxl.load_workbook(BytesIO(xlsx_bytes))
    assert wb["Test Bölümleri Özeti"].cell(row=4, column=24).value == "UYGUN DEĞİL"

    pdf_bytes = export_pdf_bytes(profile, plan)
    assert pdf_bytes.startswith(b"%PDF")


def test_detailed_corporate_report_pdf_structure():
    import fitz
    from section_engine.exporters import ReportMetadata, export_detailed_report_pdf_bytes

    profile, plan = _sample_profile_and_plan()
    meta = ReportMetadata(
        contractor_name="TEST MÜHENDİSLİK A.Ş.",
        client_name="BOTAŞ",
        revision="REV: 1",
        report_date="29.11.2026",
    )
    pdf_bytes = export_detailed_report_pdf_bytes(profile, plan, metadata=meta)
    assert pdf_bytes.startswith(b"%PDF")

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    # 1 cover + 1 SMYS ref + 1 master summary + 2 * section_count (calc + 2D profile)
    assert len(doc) == 3 + 2 * plan.section_count

    p1 = doc[0].get_text("text")
    assert "TEST BÖLÜMLERİ HESAPLAMALARI" in p1
    assert "TEST MÜHENDİSLİK A.Ş." in p1

    p2 = doc[1].get_text("text")
    assert "%100 SMYS" in p2

    p3 = doc[2].get_text("text")
    assert "ÖZET TABLOSU" in p3

    sec_calc = doc[3].get_text("text")
    assert "SECTION 1" in sec_calc
    assert "(Shoop)max" in sec_calc
    assert "Vsec" in sec_calc

    sec_prof = doc[4].get_text("text")
    assert "2D BÖLÜM PROFİLİ" in sec_prof
    assert "2D BASINÇ PROFİLİ VE SMYS UYGUNLUĞU" in sec_prof
    # A4 portrait for calculation page, A3 landscape for 2D drawing page
    assert doc[3].rect.width < 610
    assert doc[4].rect.width > 1150
    assert doc[4].rect.height > 820
    assert doc[4].rect.width > doc[4].rect.height


def test_turkey_locations_81_provinces_and_geodesy_accuracy():
    from section_engine.domain.geodesy import (
        detect_turkey_location_from_text,
        load_turkey_locations,
        tm_to_wgs84,
    )

    data = load_turkey_locations()
    provinces = data["provinces"]
    assert len(provinces) == 81
    total_districts = sum(len(p["districts"]) for p in provinces)
    assert total_districts >= 970

    sug_didim = detect_turkey_location_from_text("Didim H.Test Section-1 Revize.pdf")
    assert sug_didim is not None
    assert sug_didim["province"] == "Aydın"
    assert sug_didim["district"] == "Didim"
    assert sug_didim["dom_3deg"] == 27

    sug_hizan = detect_turkey_location_from_text("hizan hesaplama 21.09.2026.pdf")
    assert sug_hizan is not None
    assert sug_hizan["province"] == "Bitlis"
    assert sug_hizan["district"] == "Hizan"
    assert sug_hizan["dom_3deg"] == 42

    sug_cankaya = detect_turkey_location_from_text("Ankara Cankaya Gaz Hatti")
    assert sug_cankaya is not None
    assert sug_cankaya["province"] == "Ankara"
    assert sug_cankaya["district"] == "Çankaya"

    sug_yuksekova = detect_turkey_location_from_text("Yüksekova DGBH")
    assert sug_yuksekova is not None
    assert sug_yuksekova["province"] == "Hakkari"
    assert sug_yuksekova["dom_3deg"] == 45

    # Exact central meridian check: Easting=500000, Northing=4429386 (~40.0 N, 33.0 E) on ITRF96 TM3
    lat, lon = tm_to_wgs84(500000.0, 4429386.0, "ITRF96_TM3", central_meridian=33, utm_zone=36)
    assert lat == pytest.approx(40.0, abs=0.02)
    assert lon == pytest.approx(33.0, abs=0.001)

    # Check other 3 CRS modes run cleanly in Turkey bounds
    for crs_t in ("ED50_TM3", "WGS84_UTM6", "ED50_UTM6"):
        lat_t, lon_t = tm_to_wgs84(500000.0, 4429386.0, crs_t, central_meridian=33, utm_zone=36)
        assert 39.8 <= lat_t <= 40.2
        assert 32.8 <= lon_t <= 33.2


def test_kmz_exporter_valid_zip_and_kml_folders():
    import zipfile
    from io import BytesIO
    import xml.etree.ElementTree as ET

    from section_engine.domain import HorizontalCurve, KmzCrsConfig, populate_3d_alignment
    from section_engine.exporters import export_kmz_bytes, preview_kmz_coordinates

    profile, plan = _sample_profile_and_plan()
    curves = [
        HorizontalCurve(some_no="S.1", kp_m=0.0, easting_m=500000.0, northing_m=4430000.0),
        HorizontalCurve(
            some_no="S.2",
            kp_m=2050.0,
            to_kp_m=2000.0,
            tf_kp_m=2100.0,
            radius_m=200.0,
            tangent_m=52.0,
            arc_length_m=100.0,
            easting_m=502000.0,
            northing_m=4430500.0,
        ),
        HorizontalCurve(some_no="S.3", kp_m=4000.0, easting_m=504000.0, northing_m=4429800.0),
    ]
    profile = profile.model_copy(
        update={
            "points": populate_3d_alignment(profile.points, curves),
            "horizontal_curves": curves,
        }
    )

    crs = KmzCrsConfig(crs_type="ITRF96_TM3", central_meridian=33, utm_zone=36)
    prev = preview_kmz_coordinates(profile, crs)
    assert prev["has_utm_coords"] is True
    assert 39.5 <= prev["start_lat"] <= 40.5
    assert 32.5 <= prev["start_lon"] <= 33.5

    kmz_bytes = export_kmz_bytes(profile, plan, crs)
    assert kmz_bytes.startswith(b"PK")

    with zipfile.ZipFile(BytesIO(kmz_bytes), "r") as zf:
        assert "doc.kml" in zf.namelist()
        kml_text = zf.read("doc.kml").decode("utf-8")

    root = ET.fromstring(kml_text)
    ns = {"kml": "http://www.opengis.net/kml/2.2"}
    folders = [f.find("kml:name", ns).text for f in root.findall(".//kml:Folder", ns)]
    assert len(folders) == 6
    assert "1. Test Bölümleri" in folders
    assert "6. Yatay Kurplar (SOME)" in folders


def test_v110_duplicate_district_swap_xy_extrude_icons_and_geojson():
    import json
    import zipfile
    from io import BytesIO
    from section_engine.domain import (
        HorizontalCurve,
        KmzCrsConfig,
        detect_coordinate_anomalies,
        detect_turkey_location_from_text,
        populate_3d_alignment,
        tm_to_wgs84,
    )
    from section_engine.exporters import export_geojson_bytes, export_kmz_bytes, preview_kmz_coordinates

    # Province context disambiguates duplicate Turkey districts (İzmir/Kemalpaşa vs Artvin/Kemalpaşa)
    hit_izmir = detect_turkey_location_from_text("İzmir Kemalpaşa DGBH.dwg")
    assert hit_izmir is not None
    assert hit_izmir["province"] == "İzmir"
    assert hit_izmir["dom_3deg"] == 27

    hit_ambig = detect_turkey_location_from_text("Kemalpaşa DGBH.dwg")
    assert hit_ambig is not None
    assert "ambiguous_provinces" in hit_ambig and len(hit_ambig["ambiguous_provinces"]) >= 2

    # Swapped X/Y anomaly detection & swap_xy toggle
    anom = detect_coordinate_anomalies(4430000.0, 500000.0)
    assert anom["swapped_xy"] is True
    lat_sw, lon_sw = tm_to_wgs84(4430000.0, 500000.0, "ITRF96_TM3", central_meridian=33, swap_xy=True)
    assert 39.8 <= lat_sw <= 40.2 and 32.9 <= lon_sw <= 33.1

    profile, plan = _sample_profile_and_plan()
    curves = [
        HorizontalCurve(some_no="S.1", kp_m=0.0, easting_m=500000.0, northing_m=4430000.0),
        HorizontalCurve(some_no="S.2", kp_m=4000.0, easting_m=504000.0, northing_m=4431000.0),
    ]
    profile = profile.model_copy(
        update={"points": populate_3d_alignment(profile.points, curves), "horizontal_curves": curves}
    )

    crs_3d = KmzCrsConfig(crs_type="ITRF96_TM3", central_meridian=33, utm_zone=36, extrude_3d=True)
    prev = preview_kmz_coordinates(profile, crs_3d)
    assert prev["has_utm_coords"] is True

    kmz_bytes = export_kmz_bytes(profile, plan, crs_3d)
    with zipfile.ZipFile(BytesIO(kmz_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "doc.kml" in names
        assert "files/split.png" in names
        assert "files/probe.png" in names
        kml_txt = zf.read("doc.kml").decode("utf-8")
        assert "<altitudeMode>absolute</altitudeMode>" in kml_txt
        assert "<extrude>1</extrude>" in kml_txt
        assert "<LookAt>" in kml_txt
        assert "<ExtendedData>" in kml_txt

    geojson_bytes = export_geojson_bytes(profile, plan, crs_3d)
    gj = json.loads(geojson_bytes.decode("utf-8"))
    assert gj["type"] == "FeatureCollection"
    assert len(gj["features"]) >= 3




