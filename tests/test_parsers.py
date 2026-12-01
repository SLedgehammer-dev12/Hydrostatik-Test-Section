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







