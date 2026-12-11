from __future__ import annotations

import pathlib

import ezdxf
import fitz
import openpyxl
import pytest
from PIL import Image, ImageDraw
from reportlab.pdfgen import canvas

from section_engine.parsers import (
    classify_feature_text,
    merge_parsed_sheets,
    parse_and_merge_files,
    parse_cad_file,
    parse_image_file,
    parse_kp_to_m,
    parse_number,
    parse_pdf_file,
    parse_table_file,
)
from section_engine.parsers.image_parser import run_offline_ocr_on_image_bytes


def test_csv_and_xlsx_table_parser_and_merger(tmp_path: pathlib.Path):
    csv_path = tmp_path / "part1.csv"
    csv_path.write_text(
        "KP;Zemin Kotu;Boru Kotu;Et Kalınlığı;Özel Nokta;Su Kaynağı\n"
        "0+000;100.0;98.5;14.3;;\n"
        "1+000;110.0;108.5;14.3;Sulu Dere;Dere 1\n"
        "2+000;105.0;103.5;17.5;;\n",
        encoding="utf-8",
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["KP", "Kot", "WT", "Class"])
    ws.append(["2+000", 105.0, 17.5, 1])
    ws.append(["3+000", 120.0, 17.5, 3])
    xlsx_path = tmp_path / "part2.xlsx"
    wb.save(xlsx_path)

    s1 = parse_table_file(csv_path)
    s2 = parse_table_file(xlsx_path)
    profile, summaries = merge_parsed_sheets([s2, s1], project_name="Test Merge")

    assert len(summaries) == 2
    assert profile.min_kp_m == pytest.approx(0.0)
    assert profile.max_kp_m == pytest.approx(3000.0)
    assert len(profile.points) == 4  # 2+000 deduplicated
    assert profile.has_multiple_wall_thicknesses is True
    assert profile.distinct_wall_thicknesses == [14.3, 17.5]
    assert any(f.feature_type == "wet_stream" for f in profile.features)
    assert len(profile.water_sources) == 1


def test_generic_dxf_parser(tmp_path: pathlib.Path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 100.0), (500, 130.0), (1000, 95.0)])
    msp.add_text("0+000", dxfattribs={"insert": (0, 50)})
    msp.add_text("1+000", dxfattribs={"insert": (1000, 50)})
    msp.add_text("12.7 mm", dxfattribs={"insert": (400, 30)})
    msp.add_text("Vana İstasyonu", dxfattribs={"insert": (500, 140)})
    dxf_path = tmp_path / "sample.dxf"
    doc.saveas(dxf_path)

    sheet = parse_cad_file(dxf_path)
    assert len(sheet.points) == 3
    assert sheet.points[0].kp_m == pytest.approx(0.0)
    assert sheet.points[-1].kp_m == pytest.approx(1000.0)
    assert sheet.wt_segments[0].wall_thickness_mm == pytest.approx(12.7)
    assert any(f.feature_type == "valve_station" for f in sheet.features)


def test_real_botas_dwg_pair_merge_if_present():
    hydro_dir = pathlib.Path("/Users/macbook/Documents/Kodlama/HYDRO")
    dwg1 = hydro_dir / "00_04.DWG"
    dwg2 = hydro_dir / "04_08.DWG"
    if not dwg1.exists() or not dwg2.exists():
        pytest.skip("Sample BOTAŞ DWG files not present")

    s1 = parse_cad_file(dwg1)
    s2 = parse_cad_file(dwg2)
    profile, _ = merge_parsed_sheets([s2, s1], project_name="BOTAS 00-08")

    assert len(s1.points) >= 150
    assert len(s2.points) >= 150
    assert profile.min_kp_m == pytest.approx(0.0, abs=5.0)
    assert profile.max_kp_m >= 7500.0
    assert profile.has_multiple_wall_thicknesses is True
    assert 14.3 in profile.distinct_wall_thicknesses
    assert 17.5 in profile.distinct_wall_thicknesses
    assert len(profile.features) >= 1
    assert any(f.feature_type == "wet_stream" for f in s1.features)
    assert len(profile.horizontal_curves) >= 20
    plan_xs = [p.plan_x_m for p in profile.points if p.plan_x_m is not None]
    plan_zs = [p.plan_z_m for p in profile.points if p.plan_z_m is not None]
    assert len(plan_xs) == len(profile.points)
    assert (max(plan_zs) - min(plan_zs)) > 50.0


def test_real_didim_vector_pdf_if_present():
    pdf_path = pathlib.Path("/Users/macbook/Documents/Kodlama/HYDRO/Didim H.Test Section-1 Revize.pdf")
    if not pdf_path.exists():
        pytest.skip("Didim vector PDF not present")

    sheet = parse_pdf_file(pdf_path)
    assert len(sheet.points) >= 20
    assert sheet.od_mm == pytest.approx(406.4, abs=1.0)
    assert sheet.smys_mpa == pytest.approx(415.0, abs=1.0)


def test_common_parsers_and_feature_classification():
    assert parse_number("1.234,56") == pytest.approx(1234.56)
    assert parse_number("1,234.56") == pytest.approx(1234.56)
    assert parse_number("invalid") is None
    assert parse_number("") is None

    assert parse_kp_to_m("%%U12+450.5") == pytest.approx(12450.5)
    assert parse_kp_to_m("-0+500") == pytest.approx(-500.0)
    assert parse_kp_to_m("no kp") is None

    assert classify_feature_text("PİG İSTASYONU")[0] == "pig_station"
    assert classify_feature_text("Hat Vanası MLV-1")[0] == "valve_station"
    assert classify_feature_text("Yatay Sondaj HDD")[0] == "hdd"
    assert classify_feature_text("TCDD Demiryolu Geçişi")[0] == "railway"
    assert classify_feature_text("Devlet Karayolu")[0] == "highway"
    assert classify_feature_text("Sulu Dere")[0] == "wet_stream"
    assert classify_feature_text("SULU_DERE")[0] == "wet_stream"
    assert classify_feature_text("Kuru Dere BOT-TYP-PL-30")[0] == "dry_stream"
    assert classify_feature_text("TOPRAK_YOL")[0] == "road"
    assert classify_feature_text("alakasız etiket") is None


def test_image_parser_and_ocr_fallback(tmp_path: pathlib.Path, monkeypatch):
    img = Image.new("RGB", (600, 180), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 20), "0+000 100.5", fill="black")
    draw.text((20, 60), "1+000 115.2", fill="black")
    png_path = tmp_path / "scan.png"
    img.save(png_path)

    # Smoke test local OCR helper
    _ = run_offline_ocr_on_image_bytes(png_path.read_bytes())

    # Deterministic mocked OCR text path
    monkeypatch.setattr(
        "section_engine.parsers.image_parser.run_offline_ocr_on_image_bytes",
        lambda _b: "OD: 406.4 mm SMYS: 415 MPa API 5L PSL2 X60 Dizayn Basıncı: 75 bar WT: 8.0 mm\n"
                   "0+000 100.0 98.5\n1+000 115.0 113.5 Sulu Dere\n",
    )
    sheet = parse_image_file(png_path)
    assert len(sheet.points) == 2
    assert sheet.od_mm == pytest.approx(406.4)
    assert sheet.smys_mpa == pytest.approx(415.0)
    assert sheet.design_pressure_bar == pytest.approx(75.0)
    assert sheet.wt_segments[0].wall_thickness_mm == pytest.approx(8.0)
    assert any(f.feature_type == "wet_stream" for f in sheet.features)

    # Empty OCR warning path
    monkeypatch.setattr("section_engine.parsers.image_parser.run_offline_ocr_on_image_bytes", lambda _b: "")
    empty_sheet = parse_image_file(png_path)
    assert empty_sheet.points == []
    assert empty_sheet.warnings


def test_pdf_tabular_ocr_and_encrypted_paths(tmp_path: pathlib.Path, monkeypatch):
    # 1. Tabular text PDF
    pdf_txt = tmp_path / "tabular.pdf"
    c = canvas.Canvas(str(pdf_txt))
    c.drawString(50, 780, "OD: 406.4 mm SMYS: 415 MPa API 5L PSL2 X60 Dizayn Basinci: 75 bar Class 2")
    c.drawString(50, 760, "WT: 6.4 mm WT: 8.0 mm")
    c.drawString(50, 730, "0+000 100.0")
    c.drawString(50, 710, "1+000 120.0 Vana Istasyonu")
    c.drawString(50, 690, "2+000 110.0")
    c.save()

    s_tab = parse_pdf_file(pdf_txt)
    assert len(s_tab.points) == 3
    assert len(s_tab.wt_segments) == 2
    assert s_tab.class_zones[0].location_class == 2
    assert any(f.feature_type == "valve_station" for f in s_tab.features)

    # 2. Image-only scanned PDF triggering OCR fallback
    img = Image.new("RGB", (400, 120), "white")
    img_path = tmp_path / "page.png"
    img.save(img_path)
    pdf_scan = tmp_path / "scan.pdf"
    c2 = canvas.Canvas(str(pdf_scan))
    c2.drawImage(str(img_path), 10, 600, width=300, height=90)
    c2.save()

    monkeypatch.setattr(
        "section_engine.parsers.pdf_parser.run_offline_ocr_on_image_bytes",
        lambda _b: "0+000 50.0\n0+500 65.0\n",
    )
    s_ocr = parse_pdf_file(pdf_scan)
    assert "pdf_ocr" in s_ocr.parser_mode
    assert len(s_ocr.points) == 2

    # 3. Encrypted PDF raises ValueError
    pdf_enc = tmp_path / "locked.pdf"
    doc = fitz.open()
    doc.new_page()
    doc.save(str(pdf_enc), encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    with pytest.raises(ValueError, match="Şifreli"):
        parse_pdf_file(pdf_enc)


def test_table_dxf_and_merger_edge_cases(tmp_path: pathlib.Path, monkeypatch):
    # Empty CSV + headerless CSV + invalid extension
    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("", encoding="utf-8")
    assert parse_table_file(empty_csv).points == []

    no_hdr = tmp_path / "no_hdr.csv"
    no_hdr.write_text("0+000;100.0\n0+500;112.0\n", encoding="utf-8")
    assert len(parse_table_file(no_hdr).points) == 2

    bad_tbl = tmp_path / "bad.bin"
    bad_tbl.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_table_file(bad_tbl)

    # Generic DXF without KP labels -> X-as-meters fallback + POLYLINE entity support
    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_polyline2d([(100.0, 50.0), (600.0, 75.0)])
    dxf_no_kp = tmp_path / "nokp.dxf"
    doc.saveas(dxf_no_kp)
    s_nokp = parse_cad_file(dxf_no_kp)
    assert len(s_nokp.points) == 2
    assert s_nokp.warnings

    # Missing dwg2dxf binary raises RuntimeError
    fake_dwg = tmp_path / "test.dwg"
    fake_dwg.write_bytes(b"AC1018")
    monkeypatch.setattr("section_engine.parsers.dwg_dxf_parser.find_dwg2dxf_binary", lambda: None)
    with pytest.raises(RuntimeError, match="dwg2dxf"):
        parse_cad_file(fake_dwg)

    with pytest.raises(ValueError):
        parse_cad_file(bad_tbl)

    # Merger gap & overlap warnings + parse_and_merge_files mixed formats
    csv_a = tmp_path / "a.csv"
    csv_a.write_text("KP;Kot\n0+000;100\n1+000;110\n", encoding="utf-8")
    csv_b = tmp_path / "b.csv"
    csv_b.write_text("KP;Kot\n1+200;115\n2+000;120\n", encoding="utf-8")
    csv_c = tmp_path / "c.csv"
    csv_c.write_text("KP;Kot\n1+800;118\n2+500;125\n", encoding="utf-8")
    merged, sums = parse_and_merge_files(
        [(csv_a, "a.csv"), (csv_b, "b.csv"), (csv_c, "c.csv")],
        project_name="Gap & Overlap",
    )
    assert len(sums) == 3
    assert any("boşluk" in w for w in merged.warnings)
    assert any("çakışıyor" in w for w in merged.warnings)

    with pytest.raises(ValueError):
        parse_and_merge_files([(bad_tbl, "bad.txt")])


def test_populate_3d_alignment_tangent_and_circular_arc():
    import math
    from section_engine.domain import ElevationPoint, HorizontalCurve, populate_3d_alignment

    # 90-degree right turn at (500, 0): East 500 m then North 500 m with R=100 m (T=100, L=50*pi)
    l_arc = 50.0 * math.pi
    to_kp = 400.0
    tf_kp = round(to_kp + l_arc, 3)
    curves = [
        HorizontalCurve(some_no="S1", kp_m=0.0, easting_m=1000.0, northing_m=2000.0),
        HorizontalCurve(
            some_no="S2",
            kp_m=0.5 * (to_kp + tf_kp),
            to_kp_m=to_kp,
            tf_kp_m=tf_kp,
            radius_m=100.0,
            tangent_m=100.0,
            arc_length_m=l_arc,
            easting_m=1500.0,
            northing_m=2000.0,
        ),
        HorizontalCurve(some_no="S3", kp_m=tf_kp + 400.0, easting_m=1500.0, northing_m=2500.0),
    ]
    pts = [
        ElevationPoint(kp_m=k, ground_elev_m=100.0)
        for k in [0.0, 200.0, 400.0, 0.5 * (to_kp + tf_kp), tf_kp, tf_kp + 200.0, tf_kp + 400.0]
    ]
    aligned = populate_3d_alignment(pts, curves)
    # Origin at (0, 0)
    assert aligned[0].plan_x_m == pytest.approx(0.0, abs=1e-3)
    assert aligned[0].plan_z_m == pytest.approx(0.0, abs=1e-3)
    # Tangent entry (TO = 400): moved 400 m East, 0 m North
    assert aligned[2].plan_x_m == pytest.approx(400.0, abs=1e-2)
    assert aligned[2].plan_z_m == pytest.approx(0.0, abs=1e-2)
    # Midpoint of 90-degree circular arc (R=100 centered at (400, 100)): angle -pi/4 -> (400 + 70.71, 100 - 70.71)
    assert aligned[3].plan_x_m == pytest.approx(400.0 + 100.0 * math.sqrt(0.5), abs=0.2)
    assert aligned[3].plan_z_m == pytest.approx(100.0 - 100.0 * math.sqrt(0.5), abs=0.2)
    # Tangent exit (TF): (500, 100), end: (500, 500)
    assert aligned[4].plan_x_m == pytest.approx(500.0, abs=0.2)
    assert aligned[4].plan_z_m == pytest.approx(100.0, abs=0.2)
    assert aligned[-1].plan_x_m == pytest.approx(500.0, abs=0.2)
    assert aligned[-1].plan_z_m == pytest.approx(500.0, abs=0.2)


def test_find_dwg2dxf_binary_checks_meipass_bin(tmp_path: pathlib.Path, monkeypatch):
    import sys
    from section_engine.parsers import dwg_dxf_parser

    meipass = tmp_path / "meipass"
    bin_dir = meipass / "bin"
    bin_dir.mkdir(parents=True)
    exe_name = "dwg2dxf.exe" if dwg_dxf_parser.os.name == "nt" else "dwg2dxf"
    fake_bin = bin_dir / exe_name
    fake_bin.write_bytes(b"binary")
    fake_bin.chmod(0o755)

    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(dwg_dxf_parser.shutil, "which", lambda _name: None)

    found = dwg_dxf_parser.find_dwg2dxf_binary()
    assert found == str(fake_bin)


def test_run_offline_ocr_cascade_falls_back_to_rapidocr(monkeypatch):
    import builtins
    import sys
    import types
    from PIL import Image
    import io
    from section_engine.parsers import image_parser

    img = Image.new("RGB", (40, 20), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "ocrmac":
            raise ImportError("no ocrmac on windows")
        return real_import(name, *args, **kwargs)

    fake_rapid = types.ModuleType("rapidocr_onnxruntime")

    class DummyRapidOCR:
        def __call__(self, img_path):
            assert pathlib.Path(img_path).is_file()
            return ([[None, "KP 0+500 Kot 124.5", 0.98], [None, "12\"", 0.95]], [0.01])

    fake_rapid.RapidOCR = DummyRapidOCR
    monkeypatch.setattr(image_parser, "_RAPID_OCR_ENGINE", None)
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", fake_rapid)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    text = image_parser.run_offline_ocr_on_image_bytes(png_bytes)
    assert "KP 0+500 Kot 124.5" in text
    assert '12"' in text


def test_v110_parser_word_boundaries_2d_tokens_and_kml_kmz(tmp_path: pathlib.Path):
    import zipfile
    from section_engine.parsers import classify_feature_text, parse_kml_or_kmz_file, parse_kp_to_m
    from section_engine.parsers.common import OcrToken, extract_profile_from_tokens

    # Word-boundary & dashed KP regressions
    assert parse_kp_to_m("- Vana 1+500") == pytest.approx(1500.0)
    assert classify_feature_text("Derece 15 C") is None
    assert classify_feature_text("Çayır Alanı") is None
    assert classify_feature_text("İhale yoluyla alım") is None

    # 2D Y-band / X-column OCR token alignment
    tokens = [
        OcrToken("0+000", 0.92, 100, 400, 140, 415),
        OcrToken("0+500", 0.90, 300, 402, 340, 417),
        OcrToken("1+000", 0.94, 500, 401, 540, 416),
        OcrToken("100.5", 0.91, 102, 440, 138, 455),
        OcrToken("118.2", 0.89, 302, 441, 338, 456),
        OcrToken("105.0", 0.93, 502, 440, 538, 455),
        OcrToken("99.0", 0.90, 102, 480, 138, 495),
        OcrToken("116.7", 0.88, 302, 481, 338, 496),
        OcrToken("103.5", 0.92, 502, 480, 538, 495),
    ]
    pts, _, _, _, conf = extract_profile_from_tokens(tokens, "ocr_sheet.png")
    assert len(pts) == 3
    assert pts[1].ground_elev_m == pytest.approx(118.2)
    assert pts[1].pipe_elev_m == pytest.approx(116.7)
    assert conf > 0.85

    # KML and KMZ route import
    kml_text = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><name>Güzergâh</name>
<LineString><coordinates>33.0000,40.0000,1000 33.0100,40.0000,1050 33.0200,40.0000,1020</coordinates></LineString>
</Placemark></Document></kml>"""
    kml_path = tmp_path / "route.kml"
    kml_path.write_text(kml_text, encoding="utf-8")
    s_kml = parse_kml_or_kmz_file(kml_path)
    assert len(s_kml.points) == 3
    assert s_kml.points[0].kp_m == 0.0
    assert s_kml.points[-1].kp_m > 1500.0
    assert s_kml.points[1].ground_elev_m == pytest.approx(1050.0)

    kmz_path = tmp_path / "route.kmz"
    with zipfile.ZipFile(kmz_path, "w") as zf:
        zf.writestr("doc.kml", kml_text)
    s_kmz = parse_kml_or_kmz_file(kmz_path)
    assert len(s_kmz.points) == 3
    assert s_kmz.points[0].source_file == "route.kmz"


def test_phase3_ocr_lines_rotated_ticks_cp1254_gis_and_merger(monkeypatch, tmp_path: pathlib.Path):
    import io
    import json
    import zipfile
    import openpyxl
    from PIL import Image
    from section_engine.domain.models import ElevationPoint, WallThicknessSegment
    from section_engine.parsers import (
        ParsedSheet,
        merge_parsed_sheets,
        parse_and_merge_files,
        parse_kml_or_kmz_file,
        parse_single_file,
    )
    from section_engine.parsers.common import OcrToken
    from section_engine.parsers.image_parser import run_offline_ocr_tokens, tokens_to_lines

    # 1. tokens_to_lines preserves horizontal row grouping
    row_tokens = [
        OcrToken("105.4", 0.9, 220, 52, 260, 68),
        OcrToken("0+500", 0.95, 50, 50, 100, 66),
        OcrToken("1+000", 0.95, 50, 120, 100, 136),
        OcrToken("112.0", 0.9, 220, 122, 260, 138),
    ]
    lines_text = tokens_to_lines(row_tokens)
    assert lines_text.splitlines() == ["0+500 105.4", "1+000 112.0"]

    # 2. -90 deg CW rotated vertical tick back-projection maps bottom-band coordinates accurately
    wide_img = Image.new("RGB", (2600, 2500), color="white")
    buf = io.BytesIO()
    wide_img.save(buf, format="PNG")
    # band_y0 = 1500, band height = 1000 -> rot_w = 1000, rot_h = 2600
    # Point at original (x=400, y=1700 -> band_y=200) maps under -90 CW to rx = 1000 - 200 = 800, ry = 400
    def fake_single(pil_img, tmp_dir, offset_x=0.0, offset_y=0.0):
        w, _h = pil_img.size
        if w == 1000:  # rotated bottom band
            return ([OcrToken("1+500", 0.95, 790.0, 395.0, 810.0, 405.0)], "mock_rot", None)
        return ([], "mock_tile", None)

    monkeypatch.setattr("section_engine.parsers.image_parser._run_tokens_single_image", fake_single)
    rot_toks, _, _ = run_offline_ocr_tokens(buf.getvalue())
    assert any(
        t.text == "1+500" and 390.0 <= t.x0 <= 410.0 and 1685.0 <= t.y0 <= 1715.0
        for t in rot_toks
    )

    # 3. cp1254 Turkish CSV + KM->m auto-detection + no false 'Süre' water match
    csv_path = tmp_path / "turkce_cp1254.csv"
    csv_text = "KM;Arazi Kotu;Et Kalınlığı;Süre;Özel Geçiş\n0,0;100,0;10,0;5;Dere Geçişi\n1,5;125,0;10,0;5;\n3,0;110,0;12,7;5;\n"
    csv_path.write_bytes(csv_text.encode("cp1254"))
    s_csv = parse_single_file(csv_path)
    assert len(s_csv.points) == 3
    assert s_csv.points[-1].kp_m == pytest.approx(3000.0)
    assert not s_csv.water_sources
    assert any("kilometre" in w.lower() for w in s_csv.warnings)

    # 4. Multi-sheet XLSX combines sheets when cover sheet is empty
    xlsx_path = tmp_path / "multisheet.xlsx"
    wb = openpyxl.Workbook()
    ws0 = wb.active
    ws0.title = "Kapak"
    ws0.append(["Proje", "Test"])
    ws1 = wb.create_sheet("Profil")
    ws1.append(["KP", "Kot"])
    ws1.append(["0+000", 100.0])
    ws1.append(["1+000", 115.0])
    wb.save(xlsx_path)
    s_xlsx = parse_single_file(xlsx_path)
    assert len(s_xlsx.points) == 2

    # 5. GeoJSON, GPX, and LandXML .xml parsers
    gj_path = tmp_path / "route.geojson"
    gj_path.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [[33.0, 40.0, 500.0], [33.01, 40.0, 520.0], [33.02, 40.0, 510.0]],
                        },
                        "properties": {},
                    },
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [33.01, 40.0]},
                        "properties": {"name": "Otoyol D100"},
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    s_gj = parse_single_file(gj_path)
    assert len(s_gj.points) == 3
    assert s_gj.points[-1].kp_m > 1500.0
    assert any(f.feature_type == "highway" for f in s_gj.features)

    gpx_path = tmp_path / "track.gpx"
    gpx_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">
  <wpt lat="40.0" lon="33.01"><name>Dere Su Kaynağı</name></wpt>
  <trk><trkseg>
    <trkpt lat="40.0" lon="33.00"><ele>400</ele></trkpt>
    <trkpt lat="40.0" lon="33.01"><ele>430</ele></trkpt>
    <trkpt lat="40.0" lon="33.02"><ele>410</ele></trkpt>
  </trkseg></trk>
</gpx>""",
        encoding="utf-8",
    )
    s_gpx = parse_single_file(gpx_path)
    assert len(s_gpx.points) == 3
    assert len(s_gpx.water_sources) == 1

    xml_path = tmp_path / "profile.xml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2">
  <Alignments><Alignment name="Hat"><Profile><ProfAlign>
    <PVI>0.0 100.0</PVI>
    <PVI>1200.0 145.0</PVI>
    <PVI>2400.0 110.0</PVI>
  </ProfAlign></Profile></Alignment></Alignments>
</LandXML>""",
        encoding="utf-8",
    )
    s_xml = parse_single_file(xml_path)
    assert len(s_xml.points) == 3
    assert s_xml.points[1].ground_elev_m == pytest.approx(145.0)

    # 6. KMZ zip-bomb guard
    bomb_kmz = tmp_path / "bomb.kmz"
    with zipfile.ZipFile(bomb_kmz, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", " " * 100)
    monkeypatch.setattr("section_engine.parsers.kml_parser.MAX_KMZ_UNCOMPRESSED_BYTES", 50)
    with pytest.raises(ValueError, match="sınırını aşıyor"):
        parse_kml_or_kmz_file(bomb_kmz)

    # 7. Merger preserves nested high-confidence WT segment & emits datum/metadata conflict warnings + partial batch recovery
    sh_a = ParsedSheet(
        filename="a.dxf",
        file_type="cad",
        parser_mode="cad",
        od_mm=406.4,
        points=[ElevationPoint(kp_m=0.0, ground_elev_m=100.0), ElevationPoint(kp_m=2000.0, ground_elev_m=120.0)],
        wt_segments=[WallThicknessSegment(start_kp_m=0.0, end_kp_m=5000.0, wall_thickness_mm=8.0, confidence=0.6)],
    )
    sh_b = ParsedSheet(
        filename="b.xlsx",
        file_type="table",
        parser_mode="table",
        od_mm=508.0,
        points=[ElevationPoint(kp_m=2000.0, ground_elev_m=140.0), ElevationPoint(kp_m=5000.0, ground_elev_m=110.0)],
        wt_segments=[WallThicknessSegment(start_kp_m=2000.0, end_kp_m=3000.0, wall_thickness_mm=12.7, confidence=1.0)],
    )
    merged_prof, _ = merge_parsed_sheets([sh_a, sh_b], project_name="Merge Guard")
    assert any(
        w.start_kp_m == pytest.approx(2000.0) and w.end_kp_m == pytest.approx(3000.0) and w.wall_thickness_mm == pytest.approx(12.7)
        for w in merged_prof.wt_segments
    )
    assert any("datum" in w.lower() for w in merged_prof.warnings)
    assert any("çelişki" in w.lower() for w in merged_prof.warnings)

    bad_path = tmp_path / "broken.bin"
    bad_path.write_bytes(b"corrupt")
    partial_prof, _ = parse_and_merge_files(
        [(gj_path, "route.geojson"), (bad_path, "broken.bin")],
        project_name="Partial Batch",
    )
    assert len(partial_prof.points) == 3
    assert any("broken.bin" in w for w in partial_prof.warnings)


def test_real_botas_edge_cases_od_inch_columnar_pdf_empty_excel_and_negative_kp(tmp_path: pathlib.Path):
    import fitz
    import openpyxl
    from section_engine.parsers.dwg_dxf_parser import _extract_od_from_texts
    from section_engine.parsers.pdf_parser import _extract_columnar_km_kot_table
    from section_engine.parsers import parse_single_file

    # 1. CAD inch OD extraction reads ( Ø 48" ) = 1219.2 mm and ignores typic (< 16") / ÖLÇÜLERİ : 10''
    od_val = _extract_od_from_texts([
        ("0", 10.0, 10.0, "DIAMETER PIPELINE (< 16\") OPEN CUT"),
        ("0", 20.0, 20.0, "ÖLÇÜLERİ : 10''"),
        ("BORU", 30.0, 30.0, "( Ø 48\" )"),
    ])
    assert od_val == pytest.approx(1219.2)

    # 2. Empty/non-profile Excel workbook emits an informative warning
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "TEST KABUL"
    ws.append(["BOTAŞ DİDİM PROJESİ"])
    ws.append(["Basınç", "Süre"])
    xlsx_path = tmp_path / "no_profile.xlsx"
    wb.save(xlsx_path)
    wb.close()
    res_xlsx = parse_single_file(xlsx_path)
    assert len(res_xlsx.points) == 0
    assert any("KP/Kot" in w for w in res_xlsx.warnings)

    # 3. Columnar KM + İNDİRGENMİŞ KOT table with headers BELOW rows (BOTAŞ ELEVASYON.pdf style)
    words = [
        (61.0, 58.0, 85.0, 65.0, "1952.769", 0, 0, 0),
        (98.6, 57.0, 122.9, 64.0, "7994.769", 0, 0, 1),
        (166.7, 54.0, 190.0, 61.0, "TEST", 0, 0, 2),
        (61.0, 69.0, 85.0, 76.0, "2033.975", 0, 1, 0),
        (98.6, 68.0, 122.9, 75.0, "8262.920", 0, 1, 1),
        (53.9, 147.0, 91.8, 154.0, "İNDİRGENMİŞ", 0, 2, 0),
        (67.1, 155.0, 78.9, 162.0, "KOT", 0, 2, 1),
        (106.1, 146.7, 115.1, 154.0, "KM", 0, 2, 2),
    ]
    pts_col = _extract_columnar_km_kot_table(words, "ELEVASYON.pdf")
    assert len(pts_col) == 2
    assert pts_col[0].kp_m == pytest.approx(7994.769)
    assert pts_col[0].ground_elev_m == pytest.approx(1952.769)
    assert pts_col[1].kp_m == pytest.approx(8262.920)
    assert pts_col[1].ground_elev_m == pytest.approx(2033.975)

    # 4. Vector PDF with repeated right/middle grid axis ticks and small negative-KP overshoot clamps to 0.0
    pdf_path = tmp_path / "vector_grid.pdf"
    doc = fitz.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((40, 30), "BOTAŞ PLAN-PROFİL PAFTASI ÖLÇEK 1/2000", fontsize=10)
    for x, lbl in [(100, "1+000"), (250, "2+000"), (400, "3+000")]:
        page.insert_text((x, 350), lbl, fontsize=8)
    for y, lbl in [(100, "2000"), (200, "1950"), (300, "1900")]:
        page.insert_text((390, y), lbl, fontsize=8)
    shape = page.new_shape()
    shape.draw_line((98, 250), (250, 150))
    shape.draw_line((250, 150), (400, 200))
    shape.finish(color=(0, 0, 0), width=1.2)
    shape.commit()
    doc.save(pdf_path)
    doc.close()
    res_pdf = parse_single_file(pdf_path)
    assert res_pdf.parser_mode == "pdf_vector"
    assert len(res_pdf.points) >= 3
    assert res_pdf.points[0].kp_m >= 0.0
    assert 1900.0 <= res_pdf.points[1].ground_elev_m <= 2010.0


def test_dwg_internal_bin_lookup_and_turkish_filename_roundtrip(monkeypatch, tmp_path: pathlib.Path):
    import os
    import sys
    from section_engine.parsers.dwg_dxf_parser import find_dwg2dxf_binary

    # 1. Verify _internal/bin next to sys.executable is found without _MEIPASS
    fake_app_dir = tmp_path / "HydroSection"
    fake_exe = fake_app_dir / "HydroSection"
    internal_bin = fake_app_dir / "_internal" / "bin"
    internal_bin.mkdir(parents=True)
    fake_exe.write_bytes(b"")
    fake_dwg_bin = internal_bin / ("dwg2dxf.exe" if os.name == "nt" else "dwg2dxf")
    fake_dwg_bin.write_bytes(b"bin")
    fake_dwg_bin.chmod(0o755)

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    assert pathlib.Path(find_dwg2dxf_binary() or "").resolve() == fake_dwg_bin.resolve()


def test_dwg_unicode_path_and_minimal_fallback_roundtrip(tmp_path: pathlib.Path):
    import shutil
    import subprocess
    import ezdxf
    from section_engine.parsers.dwg_dxf_parser import find_dwg2dxf_binary, parse_cad_file

    dwg2dxf = find_dwg2dxf_binary()
    dxf2dwg = shutil.which("dxf2dwg") or str(pathlib.Path.home() / ".local" / "bin" / "dxf2dwg")
    if not dwg2dxf or not pathlib.Path(dxf2dwg).is_file():
        pytest.skip("LibreDWG dwg2dxf/dxf2dwg not installed in test environment")

    uni_dir = tmp_path / "Şırnak_İdil_Paftalar"
    uni_dir.mkdir(parents=True)
    dxf_p = tmp_path / "smoke.dxf"
    ascii_dwg = tmp_path / "smoke.dwg"
    dwg_p = uni_dir / "Şırnak_Örnek_01.dwg"

    doc = ezdxf.new("R2000")
    msp = doc.modelspace()
    msp.add_lwpolyline([(0.0, 850.0), (500.0, 875.0), (1000.0, 860.0)])
    msp.add_text("0+000", dxfattribs={"insert": (0.0, 840.0), "height": 2.5})
    msp.add_text("1+000", dxfattribs={"insert": (1000.0, 840.0), "height": 2.5})
    doc.saveas(str(dxf_p))

    subprocess.run([dxf2dwg, "-y", "-o", "smoke.dwg", "smoke.dxf"], cwd=str(tmp_path), check=True)
    ascii_dwg.rename(dwg_p)
    sheet = parse_cad_file(dwg_p)
    assert len(sheet.points) >= 3
    assert sheet.points[0].kp_m == pytest.approx(0.0)
    assert sheet.points[-1].kp_m == pytest.approx(1000.0)


def test_grade_to_smys_mapping_and_inch_od_extraction(tmp_path: pathlib.Path):
    from section_engine.parsers.common import extract_od_mm_from_text, infer_smys_from_grade

    # 1. API 5L / ISO 3183 Grade -> SMYS mapping unit checks
    assert infer_smys_from_grade("API 5L Gr.B") == pytest.approx(245.0)
    assert infer_smys_from_grade("API 5L PSL2 B") == pytest.approx(245.0)
    assert infer_smys_from_grade("L245") == pytest.approx(245.0)
    assert infer_smys_from_grade("API 5L X42") == pytest.approx(290.0)
    assert infer_smys_from_grade("X42") == pytest.approx(290.0)
    assert infer_smys_from_grade("L290") == pytest.approx(290.0)
    assert infer_smys_from_grade("API 5L X46") == pytest.approx(320.0)
    assert infer_smys_from_grade("API 5L PSL2 X52") == pytest.approx(360.0)
    assert infer_smys_from_grade("X56") == pytest.approx(390.0)
    assert infer_smys_from_grade("API 5L PSL2 X60") == pytest.approx(415.0)
    assert infer_smys_from_grade("API X65M") == pytest.approx(450.0)
    assert infer_smys_from_grade("X65 PSL2") == pytest.approx(450.0)
    assert infer_smys_from_grade("API 5L X70M") == pytest.approx(485.0)
    assert infer_smys_from_grade("X80") == pytest.approx(555.0)
    assert infer_smys_from_grade(None) is None
    assert infer_smys_from_grade("S235JR") is None

    # 2. Inch OD extraction across Turkish CAD/PDF patterns
    assert extract_od_mm_from_text("CAP : 10'' API 5L X46") == pytest.approx(273.1)
    assert extract_od_mm_from_text("ÇAP : 40'' API X65M") == pytest.approx(1016.0)
    assert extract_od_mm_from_text('30" DOĞAL GAZ BORU HATTI') == pytest.approx(762.0)

    # 3. CAD sheet without explicit SMYS line infers SMYS from Grade & OD from inch notation
    doc = ezdxf.new()
    msp = doc.modelspace()
    for idx, (kp_str, g_el, p_el) in enumerate(
        [("0+000", "100.0", "98.5"), ("0+500", "112.0", "110.5"), ("1+000", "105.0", "103.5")]
    ):
        x = idx * 100.0
        msp.add_text(kp_str, dxfattribs={"layer": "PR_YAZ", "insert": (x, 10.0)})
        msp.add_text(p_el, dxfattribs={"layer": "PR_YAZ", "insert": (x, 30.0)})
        msp.add_text(g_el, dxfattribs={"layer": "PR_YAZ", "insert": (x, 50.0)})
    msp.add_text("CAP : 10'' API 5L X46", dxfattribs={"layer": "TABLO_ANTET", "insert": (0.0, 200.0)})
    dxf_x46 = tmp_path / "x46_sheet.dxf"
    doc.saveas(str(dxf_x46))

    cad_sheet = parse_cad_file(dxf_x46)
    assert cad_sheet.od_mm == pytest.approx(273.1)
    assert cad_sheet.smys_mpa == pytest.approx(320.0)
    assert "X46" in (cad_sheet.material_grade or "")
    assert not any("SMYS değeri" in w for w in cad_sheet.warnings)

    # 4. Explicit SMYS takes precedence over grade inference; 40'' API X65M PDF sheet works
    pdf_path = tmp_path / "x65m_sheet.pdf"
    pdf_doc = fitz.open()
    page = pdf_doc.new_page(width=1000, height=500)
    page.insert_text((40, 40), "PROJE: ÇAP : 40'' API X65M WT: 12.7 mm")
    page.insert_text((40, 80), "0+000  500.00  498.50")
    page.insert_text((40, 100), "1+000  520.00  518.50")
    pdf_doc.save(str(pdf_path))
    pdf_doc.close()

    pdf_sheet = parse_pdf_file(pdf_path)
    assert pdf_sheet.od_mm == pytest.approx(1016.0)
    assert pdf_sheet.smys_mpa == pytest.approx(450.0)
    assert pdf_sheet.wt_segments[0].smys_mpa == pytest.approx(450.0)

    pdf_explicit = tmp_path / "explicit_smys.pdf"
    pdoc2 = fitz.open()
    p2 = pdoc2.new_page(width=1000, height=500)
    p2.insert_text((40, 40), "OD: 406.4 mm API 5L X60 SMYS: 430 MPa")
    p2.insert_text((40, 80), "0+000  100.0")
    p2.insert_text((40, 100), "1+000  110.0")
    pdoc2.save(str(pdf_explicit))
    pdoc2.close()
    assert parse_pdf_file(pdf_explicit).smys_mpa == pytest.approx(430.0)


def test_botas_pr_yaz_filters_interdistance_band_like_68_72(tmp_path: pathlib.Path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    # Reproduce 68_72.DWG: PR_YAZ contains KP, pipe elev, ground elev, and 20.00..22.244 inter-distance band
    for idx in range(11):
        x = idx * 40.0
        kp_txt = f"68+{idx * 20:03d}"
        pipe_elev = f"{608.5 + idx * 0.4:.3f}"
        ground_elev = f"{610.2 + idx * 0.4:.3f}"
        inter_dist = "22.244" if idx == 10 else "20.000"
        msp.add_text(kp_txt, dxfattribs={"layer": "PR_YAZ", "insert": (x, -955.0)})
        msp.add_text(pipe_elev, dxfattribs={"layer": "PR_YAZ", "insert": (x, -835.0)})
        msp.add_text(ground_elev, dxfattribs={"layer": "PR_YAZ", "insert": (x, -710.0)})
        msp.add_text(inter_dist, dxfattribs={"layer": "PR_YAZ", "insert": (x, -460.0)})

    dxf_path = tmp_path / "botas_68_72_like.dxf"
    doc.saveas(str(dxf_path))
    sheet = parse_cad_file(dxf_path)
    assert sheet.parser_mode == "cad_botas_profile"
    assert len(sheet.points) == 11
    assert sheet.points[0].ground_elev_m == pytest.approx(610.2, abs=0.01)
    assert sheet.points[0].pipe_elev_m == pytest.approx(608.5, abs=0.01)
    assert sheet.points[-1].ground_elev_m == pytest.approx(614.2, abs=0.01)
    assert sheet.points[-1].pipe_elev_m == pytest.approx(612.5, abs=0.01)


def test_botas_multilayer_some_11rows_and_multistrip_paperspace(tmp_path: pathlib.Path):
    # (a) PR_ENK_KM + PR_ENK_Z + PR_BORU_UST + BOY_SOME_TABLO_YAZI (11 rows including d and D)
    doc1 = ezdxf.new()
    msp1 = doc1.modelspace()
    for idx, (kp_txt, g_txt, p_txt) in enumerate(
        [("0+000", "100.5", "99.0"), ("0+500", "125.0", "123.5"), ("1+000", "110.2", "108.7")]
    ):
        x = idx * 100.0
        msp1.add_text(kp_txt, dxfattribs={"layer": "PR_ENK_KM", "insert": (x, 100.0)})
        msp1.add_text(g_txt, dxfattribs={"layer": "PR_ENK_Z", "insert": (x, 140.0)})
        msp1.add_text(p_txt, dxfattribs={"layer": "PR_BORU_UST", "insert": (x, 120.0)})

    # 11-row SOME table in BOY_SOME_TABLO_YAZI (centered columns like BTE_SLF_01.DWG)
    rows_some = [
        ("SOME", ["PB", "S.1", "S.2"]),
        ("A", ["-", "211.4183", "45.12"]),
        ("d", ["-", "0.5", "0.2"]),
        ("R", ["-", "500.0", "300.0"]),
        ("T", ["-", "120.0", "80.0"]),
        ("D", ["-", "230.0", "155.0"]),
        ("B", ["-", "14.2", "6.1"]),
        ("TO", ["-", "0+200.00", "0+650.00"]),
        ("TF", ["-", "0+430.00", "0+805.00"]),
        ("Y", ["578165.994", "578286.529", "578650.100"]),
        ("X", ["4067305.060", "4067195.718", "4067010.200"]),
    ]
    col_xs = [-10.0, 90.0, 190.0]
    for r_i, (label, vals) in enumerate(rows_some):
        ry = 4070.0 - r_i * 25.0
        msp1.add_text(label, dxfattribs={"layer": "BOY_SOME_TABLO_YAZI", "insert": (-90.0, ry)})
        for cx, val in zip(col_xs, vals):
            msp1.add_text(val, dxfattribs={"layer": "BOY_SOME_TABLO_YAZI", "insert": (cx, ry)})

    dxf1 = tmp_path / "bte_slf_like.dxf"
    doc1.saveas(str(dxf1))
    s1 = parse_cad_file(dxf1)
    assert s1.parser_mode == "cad_botas_profile"
    assert len(s1.points) == 3
    assert s1.points[1].ground_elev_m == pytest.approx(125.0)
    assert s1.points[1].pipe_elev_m == pytest.approx(123.5)
    assert len(s1.horizontal_curves) == 3
    c1 = next(c for c in s1.horizontal_curves if c.some_no == "S.1")
    assert c1.easting_m == pytest.approx(578286.529)
    assert c1.northing_m == pytest.approx(4067195.718)
    assert c1.arc_length_m == pytest.approx(230.0)

    # (b) Stacked multi-strip profile (Prf Kilometre / Prf Arazi Kotu / Prf Kirmizi Kot) + PaperSpace metadata
    doc2 = ezdxf.new()
    msp2 = doc2.modelspace()
    # Top strip: 0+000 .. 0+400 at Y ~ 2000
    for idx in range(5):
        x = idx * 50.0
        msp2.add_text(f"0+{idx * 100:03d}", dxfattribs={"layer": "Prf Kilometre", "insert": (x, 2000.0)})
        msp2.add_text(f"{1800.0 + idx * 5:.2f}", dxfattribs={"layer": "Prf Arazi Kotu", "insert": (x, 2040.0)})
        msp2.add_text(f"{1798.5 + idx * 5:.2f}", dxfattribs={"layer": "Prf Kirmizi Kot", "insert": (x, 2020.0)})
    # Bottom strip: 0+400 .. 0+800 at Y ~ 0
    for idx in range(5):
        x = idx * 50.0
        msp2.add_text(f"0+{400 + idx * 100:03d}", dxfattribs={"layer": "Prf Kilometre", "insert": (x, 0.0)})
        msp2.add_text(f"{1820.0 + idx * 4:.2f}", dxfattribs={"layer": "Prf Arazi Kotu", "insert": (x, 40.0)})
        msp2.add_text(f"{1818.5 + idx * 4:.2f}", dxfattribs={"layer": "Prf Kirmizi Kot", "insert": (x, 20.0)})

    # Trench depth trap layer that should be ignored
    for idx in range(5):
        msp2.add_text("2.50", dxfattribs={"layer": "BORU_ALT_KOT", "insert": (idx * 50.0, 10.0)})

    ps = doc2.layouts.new("PP-01")
    ps.add_text('30" DOĞAL GAZ BORU HATTI API 5L X65', dxfattribs={"layer": "ANTET", "insert": (10.0, 10.0)})

    dxf2 = tmp_path / "multistrip_paperspace.dxf"
    doc2.saveas(str(dxf2))
    s2 = parse_cad_file(dxf2)
    assert s2.parser_mode == "cad_botas_profile"
    assert s2.points[0].kp_m == pytest.approx(0.0)
    assert s2.points[-1].kp_m == pytest.approx(800.0)
    assert len(s2.points) >= 8
    assert s2.od_mm == pytest.approx(762.0)
    assert s2.smys_mpa == pytest.approx(450.0)


def test_generic_dxf_fallback_descending_kp_and_utm_plan_guard(tmp_path: pathlib.Path):
    # (a) Descending X -> KP mapping with labeled WT must not raise ValidationError
    doc1 = ezdxf.new()
    msp1 = doc1.modelspace()
    msp1.add_lwpolyline([(0.0, 500.0), (500.0, 540.0), (1000.0, 520.0)])
    msp1.add_text("4+000", dxfattribs={"insert": (0.0, 480.0)})
    msp1.add_text("0+000", dxfattribs={"insert": (1000.0, 480.0)})
    msp1.add_text("et kalınlığı = 8.7 mm", dxfattribs={"insert": (500.0, 460.0)})
    dxf_desc = tmp_path / "descending_kp.dxf"
    doc1.saveas(str(dxf_desc))

    s_desc = parse_cad_file(dxf_desc)
    assert len(s_desc.points) == 3
    assert s_desc.points[0].kp_m == pytest.approx(0.0)
    assert s_desc.points[-1].kp_m == pytest.approx(4000.0)
    assert s_desc.wt_segments[0].start_kp_m == pytest.approx(0.0)
    assert s_desc.wt_segments[0].end_kp_m == pytest.approx(4000.0)
    assert s_desc.wt_segments[0].wall_thickness_mm == pytest.approx(8.7)

    # (b) Plan-only DWG/DXF with UTM coordinates (Y = 4.34M m) must NOT emit fake terrain elevation
    doc2 = ezdxf.new()
    msp2 = doc2.modelspace()
    msp2.add_lwpolyline([(500000.0, 4341100.0), (501500.0, 4342200.0), (503000.0, 4343000.0)])
    msp2.add_text("KM : 0+000 - 4+000", dxfattribs={"layer": "KAPAK_YAZI", "insert": (500000.0, 4341000.0)})
    dxf_utm = tmp_path / "plan_only_utm.dxf"
    doc2.saveas(str(dxf_utm))

    s_utm = parse_cad_file(dxf_utm)
    assert s_utm.points == []
    assert any("boykesit" in w.lower() or "profil" in w.lower() for w in s_utm.warnings)


def test_rotated_vector_pdf_90deg_profile_bands_and_some_table(tmp_path: pathlib.Path):
    # 1. Rotated 90 deg AutoCAD-style vector PDF with horizontal KP/Ground/Pipe bands, interdistance trap, and SOME table
    pdf1 = tmp_path / "rotated_tmk_like.pdf"
    doc1 = fitz.open()
    p1 = doc1.new_page(width=2409, height=3969)
    p1.set_rotation(90)  # Visual rect becomes 3969 x 2409
    derot = p1.derotation_matrix

    def put_vis(vx: float, vy: float, text: str, fontsize: float = 9.0):
        # Map visual point to unrotated mediabox coords; rotate=90 counter-clockwise so +90 CW page rotation renders horizontal
        pt = fitz.Point(vx, vy) * derot
        p1.insert_text(pt, text, fontsize=fontsize, rotate=90)

    put_vis(150, 120, "PROJE: ÇAP : 10'' API 5L X46 ET KALINLIĞI = 6.4 mm", fontsize=11.0)

    # Multi-row SOME table at top
    some_rows = [
        (350, "SOME", ["S1", "S2"]),
        (450, "TO", ["0+050.00", "0+200.00"]),
        (466, "TF", ["0+070.00", "0+225.00"]),
        (482, "Y", ["562922.329", "563050.100"]),
        (498, "X", ["4477100.500", "4477210.800"]),
    ]
    for ry, lbl, vals in some_rows:
        put_vis(200, ry, lbl)
        for ci, val in enumerate(vals):
            put_vis(340 + ci * 140, ry, val)

    # Profile text bands: 15 KP stations, 20.00 inter-distance trap, Ground elev, Pipe elev
    for i in range(15):
        vx = 250.0 + i * 180.0
        put_vis(vx, 1848.0, f"0+{i * 20:03d}")
        put_vis(vx, 1900.0, "20.00" if i < 14 else "21.50")
        put_vis(vx, 1968.0, f"{1908.106 + i * 0.5:.3f}")
        put_vis(vx, 2027.0, f"{1906.737 + i * 0.5:.3f}")

    doc1.save(str(pdf1))
    doc1.close()

    s1 = parse_pdf_file(pdf1)
    assert s1.parser_mode == "pdf_vector"
    assert len(s1.points) == 15
    assert s1.points[0].kp_m == pytest.approx(0.0)
    assert s1.points[0].ground_elev_m == pytest.approx(1908.106, abs=0.002)
    assert s1.points[0].pipe_elev_m == pytest.approx(1906.737, abs=0.002)
    assert s1.od_mm == pytest.approx(273.1)
    assert s1.smys_mpa == pytest.approx(320.0)
    assert s1.wt_segments and s1.wt_segments[0].wall_thickness_mm == pytest.approx(6.4)
    assert len(s1.horizontal_curves) == 2
    assert s1.horizontal_curves[0].easting_m == pytest.approx(562922.329)

    # 2. Rotated 90 deg graphical vector PDF (only chart axes + polyline, no text kot band)
    pdf2 = tmp_path / "rotated_graph_only.pdf"
    doc2 = fitz.open()
    p2 = doc2.new_page(width=800, height=1200)
    p2.set_rotation(90)  # visual: 1200 x 800
    d2 = p2.derotation_matrix

    for idx, elev in enumerate(["2050", "2000", "1950", "1900"]):
        p2.insert_text(fitz.Point(90.0, 120.0 + idx * 140.0) * d2, elev, fontsize=10, rotate=90)
    for idx in range(5):
        p2.insert_text(fitz.Point(160.0 + idx * 200.0, 560.0) * d2, f"{idx}+000", fontsize=10, rotate=90)

    shape = p2.new_shape()
    pts_vis = [
        (160.0, 400.0),
        (360.0, 260.0),
        (560.0, 190.0),
        (760.0, 330.0),
        (960.0, 260.0),
    ]
    pts_raw = [fitz.Point(x, y) * d2 for x, y in pts_vis]
    shape.draw_polyline(pts_raw)
    shape.finish(color=(0, 0, 0), width=1.5)
    shape.commit()
    doc2.save(str(pdf2))
    doc2.close()

    s2 = parse_pdf_file(pdf2)
    assert s2.parser_mode == "pdf_vector"
    assert len(s2.points) >= 4
    assert 1940.0 <= s2.points[2].ground_elev_m <= 2040.0


def test_sidecar_files_skipped_and_dgn_helpful_error(tmp_path: pathlib.Path):
    from section_engine.parsers.merger import parse_single_file

    csv_p = tmp_path / "valid.csv"
    csv_p.write_text("KP;Kot\n0+000;100.0\n1+000;110.0\n", encoding="utf-8")

    dwl_p = tmp_path / "sheet.dwl"
    dwl_p.write_text("user\n", encoding="utf-8")
    bak_p = tmp_path / "sheet.bak"
    bak_p.write_bytes(b"AC1021")
    ctb_p = tmp_path / "plot.ctb"
    ctb_p.write_bytes(b"PIA")
    log_p = tmp_path / "plot.log"
    log_p.write_text("ok\n", encoding="utf-8")

    profile, summaries = parse_and_merge_files(
        [
            (csv_p, "valid.csv"),
            (dwl_p, "sheet.dwl"),
            (bak_p, "sheet.bak"),
            (ctb_p, "plot.ctb"),
            (log_p, "plot.log"),
        ],
        project_name="Yan Dosya Testi",
    )
    assert len(summaries) == 1
    assert len(profile.points) == 2
    assert not any("dwl" in w.lower() or "bak" in w.lower() or "ctb" in w.lower() for w in profile.warnings)

    with pytest.raises(ValueError):
        parse_and_merge_files([(dwl_p, "sheet.dwl"), (bak_p, "sheet.bak")])

    dgn_p = tmp_path / "pafta.dgn"
    dgn_p.write_bytes(b"DGN")
    with pytest.raises(ValueError, match=r"(?i)microstation.*\.dgn.*\.dwg.*\.dxf"):
        parse_single_file(dgn_p)


def test_botas_dual_kp_rows_pr_yaz_and_pr_enk_km_do_not_leak_interdistance(tmp_path: pathlib.Path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    inter_vals = ["20.000", "20.005", "20.012", "20.028", "20.036", "20.173", "20.410", "20.850", "21.205", "22.100", "23.160"]
    for idx in range(11):
        x = idx * 40.0
        msp.add_text(f"{618.7 + idx * 0.9:.3f}", dxfattribs={"layer": "PR_YAZ", "insert": (x, -733.3)})
        msp.add_text(f"{621.8 + idx * 0.9:.3f}", dxfattribs={"layer": "PR_YAZ", "insert": (x, -604.1)})
        # Irregular PR_YAZ vertex KPs (>0.5 m apart from 20 m PR_ENK_KM grid ticks, like 00_04.DWG KP 0+140..3+860)
        msp.add_text(f"0+{idx * 20 + 1:03d}.003", dxfattribs={"layer": "PR_YAZ", "insert": (x, -455.5)})
        msp.add_text(inter_vals[idx], dxfattribs={"layer": "PR_YAZ", "insert": (x, -358.0)})
        msp.add_text(f"0+{idx * 20:03d}.00", dxfattribs={"layer": "PR_ENK_KM", "insert": (x, -292.6)})

    dxf_path = tmp_path / "dual_kp_00_04_like.dxf"
    doc.saveas(str(dxf_path))
    sheet = parse_cad_file(dxf_path)
    assert sheet.parser_mode == "cad_botas_profile"
    assert len(sheet.points) == 11
    assert min(p.ground_elev_m for p in sheet.points) > 600.0
    assert min(p.pipe_elev_m for p in sheet.points if p.pipe_elev_m is not None) > 600.0


def test_grade_mojibake_legend_outlier_and_zero_handle_regressions(tmp_path: pathlib.Path):
    from section_engine.domain.models import ElevationPoint
    from section_engine.parsers.common import (
        GRADE_PATTERN,
        infer_smys_from_grade,
        normalize_turkish_mojibake,
        sanitize_profile_points,
    )
    from section_engine.parsers.dwg_dxf_parser import _sanitize_dxf_zero_handles

    # 1) API-5L X 46 with hyphen & space
    m = GRADE_PATTERN.search("Boru Cinsi: API-5L X 46 PSL2 10 inch")
    assert m is not None
    assert infer_smys_from_grade(m.group(1)) == 320.0

    # 2) Legacy CP1254/AutoCAD Turkish mojibake normalization
    assert normalize_turkish_mojibake("ET KALINLI—I MARMARÝS ÝL˙ESÝ BOTAÞ") == "ET KALINLIĞI MARMARİS İLÇESİ BOTAŞ"

    # 3) Legend/template marker-post lines must not trigger pig/valve splits
    assert classify_feature_text("LM-.... ....+.......... ............ ............ M-5 2+000. PİG") is None
    assert classify_feature_text("LM-.... ....+.......... M-6 2+500. VANA") is None

    # 4) Outlier sanitizer strips bogus KP (990+002) and elevation (0.0 / 2002.0) points
    pts = [
        ElevationPoint(kp_m=4000.0 + i * 200.0, ground_elev_m=100.0 + i * 2.0, source_file="x.pdf")
        for i in range(10)
    ]
    pts.extend([
        ElevationPoint(kp_m=4100.0, ground_elev_m=0.0, source_file="x.pdf"),
        ElevationPoint(kp_m=4500.0, ground_elev_m=2002.0, source_file="x.pdf"),
        ElevationPoint(kp_m=990002.0, ground_elev_m=110.0, source_file="x.pdf"),
    ])
    cleaned, san_warns = sanitize_profile_points(pts, "x.pdf")
    assert san_warns
    assert max(p.kp_m for p in cleaned) < 10_000.0
    assert min(p.ground_elev_m for p in cleaned) >= 90.0
    assert max(p.ground_elev_m for p in cleaned) <= 130.0

    # 5) Zero-handle DXF sanitization allows ezdxf to read converted DXF cleanly
    doc = ezdxf.new("R2010")
    doc.modelspace().add_line((0, 0), (10, 0))
    raw_dxf = tmp_path / "zero_handle.dxf"
    doc.saveas(str(raw_dxf))
    dxf_lines = raw_dxf.read_text(encoding="latin-1").splitlines()
    # Inject an entity handle '0'
    for idx in range(0, len(dxf_lines) - 1, 2):
        if dxf_lines[idx].strip() == "5" and dxf_lines[idx + 1].strip() not in ("", "0"):
            dxf_lines[idx + 1] = "0"
            break
    raw_dxf.write_text("\n".join(dxf_lines) + "\n", encoding="latin-1")
    fixed_dxf = _sanitize_dxf_zero_handles(raw_dxf)
    reloaded = ezdxf.readfile(str(fixed_dxf))
    assert len(list(reloaded.modelspace())) == 1


def test_drive_sheet_regressions_notes_layer0_some_and_anchored_wt(tmp_path: pathlib.Path):
    from section_engine.parsers.dwg_dxf_parser import _extract_botas_some_table

    # 1) Long numbered general-note MTEXT paragraph mentioning HAT VANASI must not force a split
    note = (
        "1.\tBORU HATTI ÜST KOTU, BOTAŞ TİPİK ÇİZİMLERİ DOĞRULTUSUNDA BELİRLENMİŞTİR. "
        "8.\tKP: 16+107.12'DE TÜRKMEN HAT VANASI KAZI PLANI'NA BAKINIZ."
    )
    assert classify_feature_text(note) is None
    assert classify_feature_text("Türkmenköy Hat Vanası") == ("valve_station", True, False)

    # 2) SOME table placed on layer '0' (no SOME layer name) still extracts horizontal curves
    texts = [
        ("0", 100.0, 200.0, "SOME"),
        ("0", 250.0, 200.0, "S1"),
        ("0", 400.0, 200.0, "S2"),
        ("0", 100.0, 180.0, "A"),
        ("0", 250.0, 180.0, "18.5"),
        ("0", 400.0, 180.0, "12.0"),
        ("0", 100.0, 160.0, "R"),
        ("0", 250.0, 160.0, "50"),
        ("0", 400.0, 160.0, "60"),
        ("0", 100.0, 140.0, "TO"),
        ("0", 250.0, 140.0, "0+500.00"),
        ("0", 400.0, 140.0, "1+500.00"),
        ("0", 100.0, 120.0, "TF"),
        ("0", 250.0, 120.0, "0+520.00"),
        ("0", 400.0, 120.0, "1+520.00"),
        ("0", 100.0, 100.0, "Y"),
        ("0", 250.0, 100.0, "500100.00"),
        ("0", 400.0, 100.0, "501100.00"),
        ("0", 100.0, 80.0, "X"),
        ("0", 250.0, 80.0, "4400100.00"),
        ("0", 400.0, 80.0, "4400500.00"),
    ]
    curves = _extract_botas_some_table(texts, "some0.dwg", 0.0, 2000.0)
    assert len(curves) == 2
    assert curves[0].some_no == "S1"
    assert curves[1].some_no == "S2"

    # 3) Wall thickness aligned horizontally to 'ET KALINLIĞI' anchor on another layer is extracted
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    doc.layers.add("PRF KILOMETRE")
    doc.layers.add("PRF ARAZI KOTU")
    doc.layers.add("LEJ_ANTETSK")
    doc.layers.add("PG_ALTYAZI")
    for idx in range(6):
        x = 100.0 + idx * 100.0
        msp.add_text(f"0+{idx * 200:03d}.00", dxfattribs={"layer": "PRF KILOMETRE", "insert": (x, 200.0)})
        msp.add_text(f"{1850.0 + idx:.2f}", dxfattribs={"layer": "PRF ARAZI KOTU", "insert": (x, 260.0)})
    msp.add_text("ET KALINLIĞI", dxfattribs={"layer": "LEJ_ANTETSK", "insert": (20.0, 120.0)})
    msp.add_text("5.2 mm", dxfattribs={"layer": "PG_ALTYAZI", "insert": (200.0, 122.0)})
    msp.add_text("8.7 mm", dxfattribs={"layer": "PG_ALTYAZI", "insert": (500.0, 121.0)})
    dxf_path = tmp_path / "anchored_wt.dxf"
    doc.saveas(str(dxf_path))
    sheet = parse_cad_file(dxf_path)
    assert [round(w.wall_thickness_mm, 1) for w in sheet.wt_segments] == [5.2, 8.7]

    # 4) Mixed-layer SOME table (headers on KM_TABSOM + numeric cells on layer '0')
    mixed_texts = [
        ("KM_TABSOM" if layer == "0" and val in {"SOME", "S1", "S2", "A", "R", "TO", "TF", "Y", "X"} else "0", x, y, val)
        for layer, x, y, val in texts
    ]
    mixed_curves = _extract_botas_some_table(mixed_texts, "mixed_some.dwg", 0.0, 2000.0)
    assert len(mixed_curves) == 2
    assert mixed_curves[0].some_no == "S1"
    assert mixed_curves[1].easting_m == 501100.0


def test_scanned_band_ocr_improvements_and_ccw90_mapping():
    from section_engine.parsers.common import LABELED_WT_PATTERN, OcrToken, extract_profile_from_tokens
    from section_engine.parsers.image_parser import _map_ccw90_token

    # 1) LABELED_WT_PATTERN captures BOTAŞ 'F=0.72/t=11.1 mm' annotations
    m_wt = LABELED_WT_PATTERN.search("F=0.72/t=11.1 mm")
    assert m_wt is not None and m_wt.group(1) == "11.1"

    # 2) extract_profile_from_tokens skips ARA MESAFE=20.00, works >500 px apart, repairs '31:38'/'66 90', pairs ground+pipe
    toks: list[OcrToken] = [
        OcrToken(text="YATAY", confidence=0.9, x0=10.0, y0=1200.0, x1=90.0, y1=1225.0),
        OcrToken(text="EĞİK", confidence=0.9, x0=10.0, y0=1320.0, x1=90.0, y1=1345.0),
    ]
    ground_strs = ["104.20", "108:50", "112 40", "116.80", "120.10"]
    pipe_strs = ["102.60", "106.90", "110.80", "115.20", "118.50"]
    for i in range(5):
        xc = 200.0 + i * 160.0
        # YATAY KP row at y=1210 vs EGIK KP row at y=1330 -> EGIK MESAFE must win
        toks.append(OcrToken(text=f"4+{i * 20:03d}.00", confidence=0.95, x0=xc - 12, y0=1140.0, x1=xc + 12, y1=1280.0))
        toks.append(OcrToken(text=f"4+{i * 20 + 80:03d}.00", confidence=0.95, x0=xc - 12, y0=1290.0, x1=xc + 12, y1=1370.0))
        # ARA MESAFE = 20.00 row at y=1020 (must be rejected!)
        toks.append(OcrToken(text="20.00", confidence=0.99, x0=xc - 10, y0=990.0, x1=xc + 10, y1=1050.0))
        # Ground & pipe elevation rows > 500 px above KP row (y=600 and y=480)
        toks.append(OcrToken(text=ground_strs[i], confidence=0.92, x0=xc - 10, y0=560.0, x1=xc + 10, y1=640.0))
        toks.append(OcrToken(text=pipe_strs[i], confidence=0.92, x0=xc - 10, y0=440.0, x1=xc + 10, y1=520.0))

    pts, _, _, _, conf = extract_profile_from_tokens(toks, "scan_band.pdf")
    assert len(pts) == 5
    assert [p.kp_m for p in pts] == [4080.0, 4100.0, 4120.0, 4140.0, 4160.0]
    assert [p.ground_elev_m for p in pts] == [104.2, 108.5, 112.4, 116.8, 120.1]
    assert [p.pipe_elev_m for p in pts] == [102.6, 106.9, 110.8, 115.2, 118.5]
    assert conf > 0.85

    # 3) Inverse +90 deg CCW mapping preserves strip X/Y coordinates
    # Suppose strip has sw=1000, sh=500; rotated +90 CCW maps (sx=300..320, sy=100..200) -> (rx=100..200, ry=680..700)
    mapped = _map_ccw90_token(OcrToken(text="4+020.00", confidence=0.95, x0=100.0, y0=680.0, x1=200.0, y1=700.0), strip_w=1000, offset_x=500.0)
    assert mapped.x0 == 800.0 and mapped.x1 == 820.0
    assert mapped.y0 == 100.0 and mapped.y1 == 200.0

    # 4) Consensus KP line survives corrupted first KP token ('8+080' before '0+100..0+260') and interpolates missing KP tick
    noisy_toks: list[OcrToken] = [
        OcrToken(text="8+080.00", confidence=0.7, x0=188.0, y0=900.0, x1=212.0, y1=980.0),
    ]
    for i in range(1, 8):
        xc = 200.0 + i * 160.0
        if i != 4:
            noisy_toks.append(OcrToken(text=f"0+{i * 20 + 80:03d}.00", confidence=0.95, x0=xc - 10, y0=900.0, x1=xc + 10, y1=980.0))
        noisy_toks.append(OcrToken(text=f"{50.0 + i:.2f}", confidence=0.9, x0=xc - 10, y0=500.0, x1=xc + 10, y1=560.0))
    n_pts, _, _, _, _ = extract_profile_from_tokens(noisy_toks, "noisy_first.pdf")
    assert len(n_pts) == 7
    assert n_pts[0].kp_m == pytest.approx(100.0, abs=1.0)
    assert any(abs(p.kp_m - 160.0) <= 1.0 and abs(p.ground_elev_m - 54.0) < 0.1 for p in n_pts)

    # 5) Plain-meter monotonic KP row (no '+' sign, e.g. 120.00..1120.00) works when '+' KPs are absent
    plain_toks: list[OcrToken] = []
    for i in range(10):
        xc = 200.0 + i * 160.0
        plain_toks.append(OcrToken(text=f"{120 + i * 100:.2f}", confidence=0.92, x0=xc - 10, y0=900.0, x1=xc + 10, y1=960.0))
        plain_toks.append(OcrToken(text=f"{800.0 + i * 2.5:.2f}", confidence=0.92, x0=xc - 10, y0=500.0, x1=xc + 10, y1=560.0))
    p_pts, _, _, _, _ = extract_profile_from_tokens(plain_toks, "plain_kp.pdf")
    assert len(p_pts) == 10
    assert [p.kp_m for p in p_pts[:3]] == [120.0, 220.0, 320.0]
    assert [p.ground_elev_m for p in p_pts[:3]] == [800.0, 802.5, 805.0]


def test_classify_feature_text_irrigation_and_drainage_canals():
    assert classify_feature_text("Sulama kanalı") == ("wet_stream", False, True)
    assert classify_feature_text("DSİ Sulama Kanalı") == ("wet_stream", False, True)
    assert classify_feature_text("DSİ Kanalı") == ("wet_stream", False, True)
    assert classify_feature_text("Drenaj kanalı") == ("dry_stream", False, True)


def test_scanned_hydrotest_section_profile_orientation_wt_and_curve(monkeypatch: pytest.MonkeyPatch):
    from PIL import Image, ImageDraw
    from section_engine.parsers import scanned_profile_ocr as sp_ocr
    from section_engine.parsers.common import OcrToken

    w, h = 1400, 1000
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    # Baseline at y=710 spanning x=200..1200 plus WT dimension bars below
    draw.line([(200, 710), (1200, 710)], fill=(0, 0, 0), width=2)
    draw.line([(200, 740), (1200, 740)], fill=(0, 0, 0), width=1)
    draw.line([(200, 770), (1200, 770)], fill=(0, 0, 0), width=1)

    # Vertical hatched terrain polygon rising from Hs (x=200, y=500 -> 2000m) to Hmax (x=700, y=220 -> 2140m) to Hmin (x=1200, y=620 -> 1940m)
    def _curve_y(xv: int) -> int:
        if xv <= 700:
            t = (xv - 200) / 500.0
            return int(round(500.0 - 280.0 * t))
        t = (xv - 700) / 500.0
        return int(round(220.0 + 400.0 * t))

    poly_pts = [(x, _curve_y(x)) for x in range(200, 1201, 20)] + [(1200, 710), (200, 710)]
    draw.line([(x, _curve_y(x)) for x in range(200, 1201, 5)], fill=(0, 0, 0), width=2)
    for x in range(200, 1201, 14):
        draw.line([(x, _curve_y(x)), (x, 710)], fill=(0, 0, 0), width=1)

    # Synthetic upright tokens (Hs, Hmax, He/Hmin, EM vs YM, Sulama kanalı, WT with '17 51 m' repair, title block)
    upright_tokens = [
        OcrToken(text="HİDROSTATİK TEST AKTİVİTESİ PROFİLİ SECTION 23", confidence=0.95, x0=100, y0=40, x1=520, y1=65),
        OcrToken(text="Hs: 2.000,000", confidence=0.95, x0=70, y0=430, x1=190, y1=450),
        OcrToken(text="EM: 10+000,00", confidence=0.95, x0=70, y0=452, x1=190, y1=472),
        OcrToken(text="YM: 09+500,00", confidence=0.95, x0=70, y0=474, x1=190, y1=494),
        OcrToken(text="Hmax: 2.140,000", confidence=0.95, x0=630, y0=120, x1=770, y1=140),
        OcrToken(text="EM: 11+000,00", confidence=0.95, x0=630, y0=142, x1=770, y1=162),
        OcrToken(text="YM: 10+450,00", confidence=0.95, x0=630, y0=164, x1=770, y1=184),
        OcrToken(text="He/Hmin: 1.940,000", confidence=0.95, x0=1215, y0=560, x1=1360, y1=580),
        OcrToken(text="EM: 12+000,00", confidence=0.95, x0=1215, y0=582, x1=1350, y1=602),
        OcrToken(text="YM: 11+400,00", confidence=0.95, x0=1215, y0=604, x1=1350, y1=624),
        OcrToken(text="Sulama kanalı", confidence=0.92, x0=1215, y0=626, x1=1330, y1=644),
        OcrToken(text="5,20 mm", confidence=0.95, x0=560, y0=718, x1=640, y1=735),
        OcrToken(text="1982,49 m", confidence=0.95, x0=560, y0=744, x1=640, y1=762),
        OcrToken(text="6,40 mm", confidence=0.95, x0=1140, y0=772, x1=1195, y1=788),
        OcrToken(text="17 51 m", confidence=0.90, x0=1142, y0=790, x1=1195, y1=806),
        OcrToken(text="EM: 10+000,00 & EM: 12+000,00", confidence=0.95, x0=920, y0=860, x1=1220, y1=885),
        OcrToken(text="DWG BORU PROFİLİ", confidence=0.95, x0=920, y0=895, x1=1100, y1=915),
    ]

    def fake_ocr(pil_im, tmp_dir=None):
        cw, ch = pil_im.size
        # Landscape upright matches (w, h); 180° inverted is skipped/low-score; portrait rotations yield vertical tokens
        if cw == w and ch == h:
            # Differentiate 0° vs 180° by checking top/bottom mean brightness in a tiny anchor spot if needed;
            # our poly peak is higher (darker near top-center y=220) in 0°, whereas 180° has darker bottom rotated to top
            return (upright_tokens, "mock", None)
        return ([OcrToken(text="I", confidence=0.3, x0=10, y0=10, x1=20, y1=80)], "mock", None)

    monkeypatch.setattr(sp_ocr, "ocr_pil_image", fake_ocr)

    # Rotate 90° CW (portrait 1000 x 1400) just like scanner output; auto_orient_scanned_page must pick +90° CCW
    scanned_portrait = img.rotate(-90, expand=True)
    assert scanned_portrait.size == (h, w)
    oriented, rot_deg, probe_toks, _, _ = sp_ocr.auto_orient_scanned_page(scanned_portrait)
    assert rot_deg == 90
    assert oriented.size == (w, h)
    assert sp_ocr.is_hydrotest_section_profile(probe_toks) is True

    sheet = sp_ocr.parse_hydrotest_section_profile_image(oriented, "synth_sec23.pdf", initial_tokens=probe_toks)
    assert sheet.parser_mode == "scanned_hydrotest_profile"
    assert len(sheet.points) >= 50
    # Verify EM chainage strictly preserved (never YM 9500..11400)
    assert sheet.points[0].kp_m == pytest.approx(10000.0)
    assert sheet.points[-1].kp_m == pytest.approx(12000.0)
    # Verify mid peak calibrated close to 2140m within <= 3m and no overshoot beyond 2142m
    mid_pt = min(sheet.points, key=lambda p: abs(p.kp_m - 11000.0))
    assert mid_pt.ground_elev_m == pytest.approx(2140.0, abs=3.0)
    assert max(p.ground_elev_m for p in sheet.points) <= 2142.0
    assert min(p.ground_elev_m for p in sheet.points) >= 1938.0
    # Verify WT closure including '17 51 m' repair
    assert len(sheet.wt_segments) == 2
    assert sheet.wt_segments[0].wall_thickness_mm == pytest.approx(5.2)
    assert sheet.wt_segments[0].end_kp_m == pytest.approx(11982.49, abs=0.05)
    assert sheet.wt_segments[1].wall_thickness_mm == pytest.approx(6.4)
    assert sheet.wt_segments[1].end_kp_m == pytest.approx(12000.0)
    # Verify crossing feature mapped to exact EM
    assert len(sheet.features) == 1
    assert sheet.features[0].feature_type == "wet_stream"
    assert sheet.features[0].kp_start_m == pytest.approx(12000.0)
    assert len(sheet.water_sources) == 1


def test_parsers_prefer_egik_mesafe_over_yatay_mesafe(tmp_path: pathlib.Path):
    # 1) CSV table with both Yatay Mesafe (YM) and Eğik Mesafe (EM) prefers EM
    csv_path = tmp_path / "dual_kp.csv"
    csv_path.write_text(
        "Yatay Mesafe (YM);Eğik Mesafe (EM);Zemin Kotu\n"
        "0+000;0+000;100.0\n"
        "1+000;1+045;180.0\n"
        "2+000;2+110;120.0\n",
        encoding="utf-8",
    )
    tab = parse_table_file(csv_path)
    assert [p.kp_m for p in tab.points] == [0.0, 1045.0, 2110.0]

    # 2) Vector PDF with both YATAY MESAFE and EĞİK MESAFE horizontal rows selects EĞİK MESAFE
    pdf_path = tmp_path / "dual_kp_vec.pdf"
    doc = fitz.open()
    page = doc.new_page(width=1200, height=800)
    page.insert_text((30, 620), "YATAY MESAFE", fontsize=8)
    page.insert_text((30, 650), "EĞİK MESAFE", fontsize=8)
    page.insert_text((30, 560), "ARAZİ KOTU", fontsize=8)
    for i in range(6):
        x = 180 + i * 150
        page.insert_text((x, 620), f"0+{i * 100:03d}.00", fontsize=8)
        page.insert_text((x, 650), f"0+{i * 105:03d}.00", fontsize=8)
        page.insert_text((x, 560), f"{500.0 + i * 12.0:.2f}", fontsize=8)
    doc.save(str(pdf_path))
    doc.close()

    vec = parse_pdf_file(pdf_path)
    assert [p.kp_m for p in vec.points] == [0.0, 105.0, 210.0, 315.0, 420.0, 525.0]

    # 3) CAD DXF with overlapping YATAY and EĞİK PR_ENK_KM strips selects EĞİK
    dxf_doc = ezdxf.new()
    msp = dxf_doc.modelspace()
    msp.add_text("YATAY MESAFE", dxfattribs={"layer": "PR_YAZ", "insert": (10.0, -300.0)})
    msp.add_text("EĞİK MESAFE", dxfattribs={"layer": "PR_YAZ", "insert": (10.0, -340.0)})
    for i in range(5):
        x = 200.0 + i * 100.0
        msp.add_text(f"0+{i * 100:03d}.00", dxfattribs={"layer": "PR_ENK_KM", "insert": (x, -300.0)})
        msp.add_text(f"0+{i * 106:03d}.00", dxfattribs={"layer": "PR_ENK_KM", "insert": (x, -340.0)})
        msp.add_text(f"{900.0 + i * 5:.2f}", dxfattribs={"layer": "PR_ENK_Z", "insert": (x, -220.0)})
    dxf_path = tmp_path / "dual_kp_cad.dxf"
    dxf_doc.saveas(str(dxf_path))
    cad = parse_cad_file(dxf_path)
    assert [p.kp_m for p in cad.points] == [0.0, 106.0, 212.0, 318.0, 424.0]


def test_cad_extracts_protection_codes_and_crossing_lengths(tmp_path: Path):
    import ezdxf
    from section_engine.parsers.dwg_dxf_parser import parse_cad_file

    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_text("MESAFE", dxfattribs={"layer": "PR_YAZ", "insert": (10.0, -300.0)})
    for i in range(6):
        x = 200.0 + i * 200.0
        kp_val = i * 200
        msp.add_text(f"{kp_val // 1000}+{kp_val % 1000:03d}.00", dxfattribs={"layer": "PR_ENK_KM", "insert": (x, -300.0)})
        msp.add_text(f"{800.0 + i * 5:.2f}", dxfattribs={"layer": "PR_ENK_Z", "insert": (x, -220.0)})

    # Road + CS / 12.00
    msp.add_text("TOPRAK_YOL", dxfattribs={"layer": "PR_OZELGECIS_ADI", "insert": (405.0, 200.0)})
    msp.add_text("12.00", dxfattribs={"layer": "PR_OZEL_GECIS", "insert": (402.0, -170.0)})
    msp.add_text("CS", dxfattribs={"layer": "PR_OZEL_GECIS", "insert": (402.0, -190.0)})

    # Wet stream + CCW / 24.00
    msp.add_text("SULU_DERE", dxfattribs={"layer": "PR_OZELGECIS_ADI", "insert": (705.0, 200.0)})
    msp.add_text("24.00", dxfattribs={"layer": "PR_OZEL_GECIS", "insert": (700.0, -170.0)})
    msp.add_text("CCW", dxfattribs={"layer": "PR_OZEL_GECIS", "insert": (700.0, -190.0)})

    # Dry stream + LCW / 14.00
    msp.add_text("KURU_DERE", dxfattribs={"layer": "PR_OZELGECIS_ADI", "insert": (1005.0, 200.0)})
    msp.add_text("14.00", dxfattribs={"layer": "PR_OZEL_GECIS", "insert": (1001.0, -170.0)})
    msp.add_text("LCW", dxfattribs={"layer": "PR_OZEL_GECIS", "insert": (1001.0, -190.0)})

    dxf_path = tmp_path / "protection_codes.dxf"
    doc.saveas(str(dxf_path))

    sheet = parse_cad_file(dxf_path)
    by_type = {f.feature_type: f for f in sheet.features}
    assert by_type["road"].protection_type == "CS"
    assert by_type["road"].crossing_length_m == 12.0
    assert abs((by_type["road"].kp_end_m - by_type["road"].kp_start_m) - 12.0) < 0.2

    assert by_type["wet_stream"].protection_type == "CCW"
    assert by_type["wet_stream"].crossing_length_m == 24.0
    assert abs((by_type["wet_stream"].kp_end_m - by_type["wet_stream"].kp_start_m) - 24.0) < 0.2

    assert by_type["dry_stream"].protection_type == "LCW"
    assert by_type["dry_stream"].crossing_length_m == 14.0
    assert abs((by_type["dry_stream"].kp_end_m - by_type["dry_stream"].kp_start_m) - 14.0) < 0.2


def test_bot_typ_pl_zero_padded_and_false_positive_filters():
    from section_engine.parsers.common import classify_feature_text, extract_protection_code

    assert classify_feature_text("BOT-TYP-PL-0020-3") == ("road", False, True)
    assert classify_feature_text("BOT-TYP-PL-0030-2") == ("dry_stream", False, True)

    assert classify_feature_text("Yol dolgusu-Denizel seki") is None
    assert classify_feature_text("KARAYOLLARI KAMULAŞTIRMA SINIRI") is None
    assert classify_feature_text("* Bu bölgelerde kısa mesafeli kanal kazıları yapılmalı") is None
    assert classify_feature_text("YOL GEÇİŞİ TİP KESİTLERİ") is None

    assert extract_protection_code("Toprak Yol (CS) Km:2+467.08") == "CS"
    assert extract_protection_code("Sulu Dere CCW Km:3+200") == "CCW"
    assert extract_protection_code("Kuru Dere LCW Km:4+100") == "LCW"


def test_utility_crossing_classification():
    from section_engine.parsers.common import classify_feature_text

    assert classify_feature_text("4+253.282 ENH 154 KW") == ("power_line", False, True)
    assert classify_feature_text("4+728.964 ENH 34.5 KW") == ("power_line", False, True)
    assert classify_feature_text("TÜRK TELEKOM HATTI") == ("telecom", False, True)
    assert classify_feature_text("4+916.724 36.FO-H") == ("telecom", False, True)
    assert classify_feature_text("MEVCUT BORU GEÇİŞİ") == ("foreign_pipe", False, True)
    assert classify_feature_text("İÇME SUYU HATTI") == ("foreign_pipe", False, True)
    # Legend entries stay excluded
    assert classify_feature_text("ENH DİREĞİ") is None
    assert classify_feature_text("YERALTI YABANCI BORU TİPİK GEÇİŞİ") is None


def test_excel_hydrotest_profile_regexes_and_helpers():
    from section_engine.parsers.common import OcrToken, extract_od_mm_from_text, parse_number
    from section_engine.parsers.scanned_profile_ocr import (
        _CALLOUT_ELEV_RE,
        _extract_section_num,
        is_excel_hydrotest_profile,
        is_hydrotest_section_profile,
    )

    assert extract_od_mm_from_text("16'' POZANTI İLÇESİ DGBH YAPIM İŞİ PROJESİ") == pytest.approx(406.4)
    assert extract_od_mm_from_text('16" POZANTI İLÇESİ DGBH YAPIM İŞİ PROJESİ') == pytest.approx(406.4)
    assert parse_number("230,31.") == pytest.approx(230.31)
    assert parse_number("362\u201a39") == pytest.approx(362.39)
    assert parse_number("17.272,00") == pytest.approx(17272.0)

    for sample in ("Hs =230,31", "HeHmax=42,86", "HsHmin =37,89", "H s : 230,31"):
        m = _CALLOUT_ELEV_RE.search(sample)
        assert m is not None, sample

    assert _extract_section_num("5. BÖLÜM") == 5
    assert _extract_section_num("SECTION 13") == 13

    pozanti_toks = [
        OcrToken(text='16" POZANTI İLÇESİ DGBH YAPIM İŞİ PROJESİ', confidence=0.95, x0=500, y0=100, x1=1500, y1=140),
        OcrToken(text="HİDROSTATİK TEST PROFİLİ", confidence=0.95, x0=700, y0=150, x1=1300, y1=180),
        OcrToken(text="5. BÖLÜM", confidence=0.95, x0=850, y0=190, x1=1050, y1=220),
        OcrToken(text="35+426", confidence=0.9, x0=200, y0=1100, x1=260, y1=1140),
        OcrToken(text="35+965", confidence=0.9, x0=300, y0=1100, x1=360, y1=1140),
        OcrToken(text="36+203", confidence=0.9, x0=400, y0=1100, x1=460, y1=1140),
        OcrToken(text="49+582", confidence=0.9, x0=1500, y0=1100, x1=1560, y1=1140),
        OcrToken(text="UZUNLUK : 14156,00 m.", confidence=0.9, x0=200, y0=1300, x1=500, y1=1340),
        OcrToken(text="Hmax=293,16", confidence=0.9, x0=1200, y0=300, x1=1350, y1=330),
    ]
    assert is_excel_hydrotest_profile(pozanti_toks) is True
    assert is_hydrotest_section_profile(pozanti_toks) is True

    botas_toks = [
        OcrToken(text="HİDROSTATİK TEST AKTİVİTESİ PROFİLİ", confidence=0.95, x0=400, y0=100, x1=1200, y1=140),
        OcrToken(text="DWG BORU", confidence=0.9, x0=200, y0=1200, x1=350, y1=1240),
        OcrToken(text="EM: 31+138.40", confidence=0.9, x0=300, y0=300, x1=450, y1=330),
        OcrToken(text="YM: 31+100.00", confidence=0.9, x0=300, y0=340, x1=450, y1=370),
    ]
    assert is_excel_hydrotest_profile(botas_toks) is False
    assert is_hydrotest_section_profile(botas_toks) is True


def test_real_pozanti_scanned_pdfs_pipe_only_and_cross_validation():
    pozanti_files = sorted(pathlib.Path("test_sheets").glob("*0001.pdf"))
    if len(pozanti_files) < 4:
        pytest.skip("Local Pozantı scanned PDF fixtures not present in test_sheets/")

    from section_engine.domain.models import SectioningPolicy
    from section_engine.domain.optimizer import evaluate_existing_sections
    from section_engine.parsers.merger import parse_existing_section_files

    sections, meta, warnings = parse_existing_section_files(
        [(p, p.name) for p in pozanti_files]
    )
    assert len(sections) == 4
    assert [s.section_no for s in sections] == [1, 2, 5, 6]
    assert meta["od_mm"] == pytest.approx(406.4)
    assert meta["default_wall_thickness_mm"] == pytest.approx(5.2)

    expected = {
        1: [(0, 35.14), (1002, 34.50), (2079, 32.46), (3006, 35.20), (4007, 36.18), (5213, 37.62), (5358, 37.89), (6355, 39.29), (7365, 41.68), (7722, 42.86)],
        2: [(7722, 42.86), (8570, 45.78), (9499, 49.09), (11598, 57.05), (13509, 66.23), (16597, 84.27), (17407, 94.67), (19705, 98.27), (20980, 72.98), (21514, 93.59), (22158, 100.88), (23058, 87.21), (24039, 105.07), (24490, 96.45), (24994, 130.50)],
        5: [(35426, 230.31), (35965, 183.18), (36203, 211.53), (36646, 178.38), (38298, 260.26), (38987, 270.50), (40116, 175.01), (42010, 232.70), (42822, 251.83), (43364, 264.17), (45254, 177.15), (47417, 247.52), (49536, 293.16), (49582, 288.86)],
        6: [(49582, 288.86), (49715, 308.28), (49885, 328.37), (50088, 283.85), (50218, 296.01), (50463, 308.63), (50625, 320.26), (50703, 314.45), (50995, 323.21), (51267, 348.00), (51623, 362.39), (51911, 349.51)],
    }

    for sec in sections:
        gt_pts = expected[sec.section_no]
        assert len(sec.points) == len(gt_pts)
        for pt, (g_kp, g_el) in zip(sec.points, gt_pts):
            assert pt.kp_m == pytest.approx(g_kp, abs=0.5)
            assert pt.pipe_elev_m == pytest.approx(g_el, abs=0.05)
            assert pt.ground_elev_m == pytest.approx(pt.pipe_elev_m, abs=1e-6)

    joined_warn = "\n".join(warnings)
    assert "175.01" in joined_warn and "177.15" in joined_warn
    assert "37.89" in joined_warn and "42.86" in joined_warn
    assert "10,432" in joined_warn

    pipe_spec = {
        "project_name": "16'' POZANTI DGBH",
        "od_mm": 406.4,
        "default_wall_thickness_mm": 5.2,
        "smys_mpa": 415.0,
        "design_pressure_bar": 75.0,
        "default_location_class": 1,
    }
    merged_profile, plan = evaluate_existing_sections(pipe_spec, sections, SectioningPolicy())
    assert [s.section_no for s in plan.sections] == [1, 2, 5, 6]
    assert len(merged_profile.points) == 49  # 51 vertices minus 2 shared boundary KPs (7+722, 49+582)




















