from __future__ import annotations

import functools
import zipfile
from io import BytesIO
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw

from section_engine.domain.alignment import build_utm_evaluator
from section_engine.domain.geodesy import (
    KmzCrsConfig,
    detect_coordinate_anomalies,
    detect_turkey_location_from_text,
    tm_to_wgs84,
)
from section_engine.domain.models import (
    ElevationPoint,
    PipelineProfile,
    SectioningPlanResult,
    format_kp,
)
from section_engine.domain.physics import slice_elevation_points

_SECTION_HEX = ["#0284c7", "#0d9488", "#d97706", "#7c3aed", "#059669", "#2563eb"]


def _hex_to_kml_aabbggrr(hex_color: str, alpha: str = "ff") -> str:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return f"{alpha}c78402"
    rr, gg, bb = h[0:2], h[2:4], h[4:6]
    return f"{alpha}{bb}{gg}{rr}"


def _interpolate_elev_pts(sorted_pts: list[ElevationPoint], kp_m: float) -> float:
    if not sorted_pts:
        return 0.0
    if kp_m <= sorted_pts[0].kp_m:
        return sorted_pts[0].effective_elevation_m()
    if kp_m >= sorted_pts[-1].kp_m:
        return sorted_pts[-1].effective_elevation_m()
    lo, hi = 0, len(sorted_pts) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if sorted_pts[mid].kp_m <= kp_m:
            lo = mid
        else:
            hi = mid
    span = sorted_pts[hi].kp_m - sorted_pts[lo].kp_m
    if span <= 1e-6:
        return sorted_pts[lo].effective_elevation_m()
    frac = (kp_m - sorted_pts[lo].kp_m) / span
    e0 = sorted_pts[lo].effective_elevation_m()
    e1 = sorted_pts[hi].effective_elevation_m()
    return e0 + frac * (e1 - e0)


def _safe_cdata(html_str: str) -> str:
    """Prevent premature CDATA termination if user text contains ']]>'."""
    return html_str.replace("]]>", "]]]]><![CDATA[>")


@functools.lru_cache(maxsize=1)
def _build_offline_kmz_icons() -> dict[str, bytes]:
    """Generate 5 crisp 32x32 RGBA PNG icons once and cache them for offline KMZ bundles."""
    specs = [
        ("files/split.png", (37, 99, 235, 255), "diamond"),
        ("files/probe.png", (5, 150, 105, 255), "circle"),
        ("files/crossing.png", (217, 119, 6, 255), "triangle"),
        ("files/water.png", (14, 165, 233, 255), "drop"),
        ("files/some.png", (249, 115, 22, 255), "square"),
    ]
    out: dict[str, bytes] = {}
    for path_key, fill, shape in specs:
        img = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        outline = (255, 255, 255, 240)
        if shape == "diamond":
            draw.polygon([(16, 3), (29, 16), (16, 29), (3, 16)], fill=fill, outline=outline, width=2)
        elif shape == "circle":
            draw.ellipse([(4, 4), (28, 28)], fill=fill, outline=outline, width=2)
        elif shape == "triangle":
            draw.polygon([(16, 4), (29, 27), (3, 27)], fill=fill, outline=outline, width=2)
        elif shape == "drop":
            draw.polygon([(16, 3), (26, 17), (6, 17)], fill=fill)
            draw.ellipse([(6, 11), (26, 29)], fill=fill, outline=outline, width=2)
        else:
            draw.rectangle([(5, 5), (27, 27)], fill=fill, outline=outline, width=2)
        buf = BytesIO()
        img.save(buf, format="PNG")
        out[path_key] = buf.getvalue()
    return out


def preview_kmz_coordinates(
    profile: PipelineProfile,
    crs: KmzCrsConfig | None = None,
) -> dict:
    """
    Compute preview WGS84 start/end coordinates and Turkey region auto-suggestion
    before exporting .kmz so the engineer can confirm the selected CRS/DOM zone.
    """
    cfg = crs or KmzCrsConfig()
    eval_utm = build_utm_evaluator(profile.horizontal_curves, profile.min_kp_m, profile.max_kp_m)

    hint_text = " ".join([profile.project_name, *profile.source_files])
    suggested = detect_turkey_location_from_text(hint_text)

    if eval_utm is None:
        return {
            "has_utm_coords": False,
            "start_lat": None,
            "start_lon": None,
            "end_lat": None,
            "end_lon": None,
            "suggested_location": suggested,
            "swap_xy_recommended": False,
            "warning": "Yüklenen paftada gerçek Y/X (UTM) veya SOME kurp tablosu bulunamadı; .kmz çıktısı için CAD (DWG/DXF) pafta gerekir.",
        }

    s_e, s_n = eval_utm(profile.min_kp_m)
    e_e, e_n = eval_utm(profile.max_kp_m)
    anomaly_s = detect_coordinate_anomalies(s_e, s_n)
    anomaly_e = detect_coordinate_anomalies(e_e, e_n)
    swap_recommended = bool(not cfg.swap_xy and (anomaly_s["swapped_xy"] or anomaly_e["swapped_xy"]))

    eff_s_e = s_n if cfg.swap_xy else s_e
    eff_e_e = e_n if cfg.swap_xy else e_e
    s_lat, s_lon = tm_to_wgs84(
        s_e, s_n, cfg.crs_type, cfg.central_meridian, cfg.utm_zone, swap_xy=cfg.swap_xy
    )
    e_lat, e_lon = tm_to_wgs84(
        e_e, e_n, cfg.crs_type, cfg.central_meridian, cfg.utm_zone, swap_xy=cfg.swap_xy
    )

    warnings: list[str] = []
    if swap_recommended:
        warnings.append(
            "Koordinatlarda X/Y eksenleri yer değiştirmiş görünüyor (Sağa > 3.000.000 m); 'Easting/Northing (Y/X) Yer Değiştir' seçeneğini açın."
        )
    elif anomaly_s["zone_prefixed"] or anomaly_e["zone_prefixed"]:
        warnings.append("Dilim önekli 7-8 haneli Doğu (Easting) koordinatı algılandı; DOM/UTM dilim ayarını kontrol edin.")

    if cfg.crs_type in ("ITRF96_TM3", "ED50_TM3"):
        offenders = [val for val in (eff_s_e, eff_e_e) if abs(val - 500000.0) > 165000.0]
        if offenders:
            worst = offenders[0]
            warnings.append(
                f"Sağa (Y) değeri {worst:,.0f} m (500.000 m merkezinden >165 km uzakta); pafta 6° UTM diliminde veya komşu DOM meridyeninde olabilir."
            )

    out_start = not (35.5 <= s_lat <= 42.5 and 25.5 <= s_lon <= 45.2)
    out_end = not (35.5 <= e_lat <= 42.5 and 25.5 <= e_lon <= 45.2)
    if out_start or out_end:
        bad_desc = f"Başlangıç ({s_lat:.4f}°K, {s_lon:.4f}°D)" if out_start else f"Bitiş ({e_lat:.4f}°K, {e_lon:.4f}°D)"
        warnings.append(
            f"Hesaplanan {bad_desc} konumu Türkiye sınırları dışında kalıyor; il/ilçe, projeksiyon veya Y/X sırasını kontrol edin."
        )
    if suggested and suggested.get("ambiguous_provinces"):
        provs = ", ".join(suggested["ambiguous_provinces"])
        warnings.append(
            f"'{suggested['district']}' ilçe adı birden fazla ilde geçiyor ({provs}); seçili ili doğrulayın."
        )

    return {
        "has_utm_coords": True,
        "start_lat": round(s_lat, 6),
        "start_lon": round(s_lon, 6),
        "end_lat": round(e_lat, 6),
        "end_lon": round(e_lon, 6),
        "suggested_location": suggested,
        "swap_xy_recommended": swap_recommended,
        "warning": " ".join(warnings) if warnings else None,
    }


def _extended_data(fields: list[tuple[str, str]]) -> str:
    items = "".join(
        f'<Data name="{escape(k)}"><value>{escape(v)}</value></Data>'
        for k, v in fields
    )
    return f"<ExtendedData>{items}</ExtendedData>"


def export_kmz_bytes(
    profile: PipelineProfile,
    plan: SectioningPlanResult,
    crs: KmzCrsConfig | None = None,
) -> bytes:
    """
    Generate an offline Google Earth .kmz package containing 6 toggleable KML folders:
    Sections, Test Headers/Splits, Temperature Probes, Crossings/Stations, Water Sources, and SOME Curves.
    Includes bundled offline PNG icons, StyleMaps, LookAt framing, explicit altitudeMode, and ExtendedData.
    """
    cfg = crs or KmzCrsConfig()
    eval_utm = build_utm_evaluator(profile.horizontal_curves, profile.min_kp_m, profile.max_kp_m)
    if eval_utm is None:
        raise ValueError(
            "KMZ dışa aktarımı için en az 2 adet UTM (Y/X) koordinatlı SOME/kurp noktası gereklidir."
        )

    sorted_pts = sorted(profile.points, key=lambda p: p.kp_m)

    def to_lonlat_elev(
        kp_m: float, easting_override: float | None = None, northing_override: float | None = None
    ) -> tuple[float, float, float]:
        if easting_override is not None and northing_override is not None:
            ex, ny = easting_override, northing_override
        else:
            ex, ny = eval_utm(kp_m)
        lat, lon = tm_to_wgs84(
            ex, ny, cfg.crs_type, cfg.central_meridian, cfg.utm_zone, swap_xy=cfg.swap_xy
        )
        elev = _interpolate_elev_pts(sorted_pts, kp_m)
        return (lon, lat, elev)

    mid_lon, mid_lat, mid_el = to_lonlat_elev(0.5 * (profile.min_kp_m + profile.max_kp_m))
    span_m = max(500.0, profile.max_kp_m - profile.min_kp_m)
    look_range = max(1200.0, span_m * 1.15)
    alt_mode = "absolute" if cfg.extrude_3d else "clampToGround"
    extrude_tag = "<extrude>1</extrude>" if cfg.extrude_3d else ""

    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document>",
        f"<name>{escape(plan.project_name)} — Hidrostatik Test Planı</name>",
        f"<description>{escape(cfg.crs_type)} (DOM {cfg.central_meridian}° / Zone {cfg.utm_zone}N{' | Y/X Değişik' if cfg.swap_xy else ''})</description>",
        "<LookAt>"
        f"<longitude>{mid_lon:.7f}</longitude><latitude>{mid_lat:.7f}</latitude>"
        f"<altitude>{mid_el:.1f}</altitude><heading>0</heading><tilt>50</tilt>"
        f"<range>{look_range:.0f}</range><altitudeMode>{alt_mode}</altitudeMode>"
        "</LookAt>",
    ]

    # Section LineString styles + StyleMaps + Fail style
    for idx, hex_c in enumerate(_SECTION_HEX):
        kml_c = _hex_to_kml_aabbggrr(hex_c)
        poly_c = _hex_to_kml_aabbggrr(hex_c, alpha="55")
        parts.append(
            f'<Style id="sec_{idx}_n"><LineStyle><color>{kml_c}</color><width>5</width></LineStyle>'
            f'<PolyStyle><color>{poly_c}</color></PolyStyle></Style>'
        )
        parts.append(
            f'<Style id="sec_{idx}_h"><LineStyle><color>{kml_c}</color><width>8</width></LineStyle>'
            f'<PolyStyle><color>{_hex_to_kml_aabbggrr(hex_c, alpha="88")}</color></PolyStyle></Style>'
        )
        parts.append(
            f'<StyleMap id="sec_{idx}">'
            f'<Pair><key>normal</key><styleUrl>#sec_{idx}_n</styleUrl></Pair>'
            f'<Pair><key>highlight</key><styleUrl>#sec_{idx}_h</styleUrl></Pair>'
            "</StyleMap>"
        )

    parts.append(
        '<Style id="sec_fail"><LineStyle><color>ff2626dc</color><width>6</width></LineStyle>'
        '<PolyStyle><color>662626dc</color></PolyStyle></Style>'
    )
    for sid, scale, icon_href in [
        ("pt_split", "1.1", "files/split.png"),
        ("pt_probe", "0.85", "files/probe.png"),
        ("pt_feat", "1.0", "files/crossing.png"),
        ("pt_water", "1.05", "files/water.png"),
        ("pt_some", "0.9", "files/some.png"),
    ]:
        parts.append(
            f'<Style id="{sid}_n"><IconStyle><scale>{scale}</scale><Icon><href>{icon_href}</href></Icon></IconStyle></Style>'
        )
        parts.append(
            f'<Style id="{sid}_h"><IconStyle><scale>{float(scale) * 1.25:.2f}</scale><Icon><href>{icon_href}</href></Icon></IconStyle></Style>'
        )
        parts.append(
            f'<StyleMap id="{sid}">'
            f'<Pair><key>normal</key><styleUrl>#{sid}_n</styleUrl></Pair>'
            f'<Pair><key>highlight</key><styleUrl>#{sid}_h</styleUrl></Pair>'
            "</StyleMap>"
        )

    # 1. Test Bölümleri
    parts.append("<Folder><name>1. Test Bölümleri</name><open>1</open>")
    for sec in plan.sections:
        style_id = f"sec_{(sec.section_no - 1) % len(_SECTION_HEX)}" if sec.feasible else "sec_fail"
        kps = [kp for kp, _ in slice_elevation_points(sorted_pts, sec.start_kp_m, sec.end_kp_m)]
        extra_kps: set[float] = set(kps)
        for c in profile.horizontal_curves:
            for ck in (c.to_kp_m, c.kp_m, c.tf_kp_m):
                if ck is not None and sec.start_kp_m < ck < sec.end_kp_m:
                    extra_kps.add(ck)
            if c.to_kp_m is not None and c.tf_kp_m is not None and c.tf_kp_m > c.to_kp_m + 5.0:
                a = max(sec.start_kp_m, c.to_kp_m)
                b = min(sec.end_kp_m, c.tf_kp_m)
                if b > a + 2.0:
                    for step_i in range(1, 7):
                        extra_kps.add(a + (b - a) * (step_i / 7.0))
        coord_str = " ".join(
            f"{lon:.7f},{lat:.7f},{el:.2f}"
            for lon, lat, el in (to_lonlat_elev(k) for k in sorted(extra_kps))
        )
        verdict = "UYGUN" if sec.feasible else "UYGUN DEĞİL"
        dh = sec.max_elevation_m - sec.min_elevation_m
        wt_str = ", ".join(f"{w:.2f}" for w in sorted({round(i.wall_thickness_mm, 2) for i in sec.wt_breakdown})) or f"{sec.limiting_wt_mm:.2f}"
        causes_list = sec.infeasibility_causes or sec.infeasible_reasons
        causes_html = (
            f"<tr><td><b>Uygunsuzluk</b></td><td>{escape('; '.join(causes_list))}</td></tr>"
            if (not sec.feasible and causes_list)
            else ""
        )
        desc = (
            f"<table border='1' cellpadding='4' cellspacing='0' style='border-collapse:collapse;font-family:sans-serif;font-size:12px'>"
            f"<tr><th colspan='2' style='background:#0f172a;color:#fff'>{escape(sec.label)} — {verdict}</th></tr>"
            f"<tr><td><b>KP Aralığı</b></td><td>{escape(sec.start_kp_formatted)} – {escape(sec.end_kp_formatted)}</td></tr>"
            f"<tr><td><b>Uzunluk / Hacim</b></td><td>{sec.length_m:,.1f} m / {sec.volume_m3:,.2f} m³</td></tr>"
            f"<tr><td><b>Et Kalınlığı / Sınıf</b></td><td>{escape(wt_str)} mm / Class {sec.governing_class}</td></tr>"
            f"<tr><td><b>Kot (Hmin / Hmax / ΔH)</b></td><td>{sec.min_elevation_m:.2f} / {sec.max_elevation_m:.2f} m ({dh:.2f} m)</td></tr>"
            f"<tr><td><b>Test Basıncı (Pmin / Pmax)</b></td><td>{sec.p_min_bar:.2f} / {sec.p_max_bar:.2f} bar</td></tr>"
            f"<tr><td><b>%100 SMYS / Kullanım</b></td><td>{sec.limiting_p_100_smys_bar:.2f} bar (%{sec.smys_utilization_pct:.1f})</td></tr>"
            f"<tr><td><b>Başlık Derecesi (1.33×Pmax)</b></td><td>{sec.header_rating_bar:.2f} bar</td></tr>"
            f"<tr><td><b>Sıcaklık Probu</b></td><td>{len(sec.probes)} adet</td></tr>"
            f"{causes_html}</table>"
        )
        ext = _extended_data([
            ("section_no", str(sec.section_no)),
            ("verdict", verdict),
            ("start_kp_m", f"{sec.start_kp_m:.2f}"),
            ("end_kp_m", f"{sec.end_kp_m:.2f}"),
            ("length_m", f"{sec.length_m:.2f}"),
            ("volume_m3", f"{sec.volume_m3:.2f}"),
            ("p_min_bar", f"{sec.p_min_bar:.2f}"),
            ("p_max_bar", f"{sec.p_max_bar:.2f}"),
            ("smys_pct", f"{sec.smys_utilization_pct:.1f}"),
            ("header_rating_bar", f"{sec.header_rating_bar:.2f}"),
        ])
        parts.append(
            "<Placemark>"
            f"<name>{escape(sec.label)} ({escape(sec.start_kp_formatted)}–{escape(sec.end_kp_formatted)})</name>"
            f"<description><![CDATA[{_safe_cdata(desc)}]]></description>"
            f"{ext}"
            f"<styleUrl>#{style_id}</styleUrl>"
            f"<LineString>{extrude_tag}<tessellate>1</tessellate><altitudeMode>{alt_mode}</altitudeMode>"
            f"<coordinates>{coord_str}</coordinates>"
            "</LineString></Placemark>"
        )
    parts.append("</Folder>")

    # 2. Test Başlıkları / Bölünme Noktaları
    parts.append("<Folder><name>2. Test Başlıkları ve Ayırma Noktaları</name>")
    split_kps = plan.split_kps or (
        [plan.sections[0].start_kp_m, *(s.end_kp_m for s in plan.sections)] if plan.sections else []
    )
    for idx, kp in enumerate(split_kps):
        lon, lat, el = to_lonlat_elev(kp)
        role = "Başlangıç" if idx == 0 else ("Bitiş" if idx == len(split_kps) - 1 else f"Ayırma #{idx}")
        parts.append(
            "<Placemark>"
            f"<name>{role}: KP {escape(format_kp(kp))}</name>"
            f"<description>KP {escape(format_kp(kp))} | Kot: {el:.2f} m</description>"
            f"{_extended_data([('role', role), ('kp_m', f'{kp:.2f}'), ('elev_m', f'{el:.2f}')])}"
            "<styleUrl>#pt_split</styleUrl>"
            f"<Point><altitudeMode>{alt_mode}</altitudeMode><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
            "</Placemark>"
        )
    parts.append("</Folder>")

    # 3. Sıcaklık Probları (NGTL 5007 Madde 10.4.3)
    parts.append("<Folder><name>3. Sıcaklık Probları (Madde 10.4.3)</name>")
    for sec in plan.sections:
        for pr in sec.probes:
            lon, lat, el = to_lonlat_elev(pr.kp_m)
            parts.append(
                "<Placemark>"
                f"<name>B{sec.section_no}-P{pr.index} ({escape(pr.kp_formatted)})</name>"
                f"<description>{escape(sec.label)} | Başlangıca mesafe: {pr.distance_from_start_m:.1f} m | Kot: {el:.2f} m</description>"
                f"{_extended_data([('section_no', str(sec.section_no)), ('probe_index', str(pr.index)), ('kp_m', f'{pr.kp_m:.2f}')])}"
                "<styleUrl>#pt_probe</styleUrl>"
                f"<Point><altitudeMode>{alt_mode}</altitudeMode><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
                "</Placemark>"
            )
    parts.append("</Folder>")

    # 4. Özel Geçişler ve İstasyonlar
    parts.append("<Folder><name>4. Özel Geçişler ve İstasyonlar</name>")
    for feat in profile.features:
        mid_kp = 0.5 * (feat.kp_start_m + feat.kp_end_m)
        lon, lat, el = to_lonlat_elev(mid_kp)
        parts.append(
            "<Placemark>"
            f"<name>{escape(feat.name)} ({escape(format_kp(feat.kp_start_m))})</name>"
            f"<description>Tip: {escape(feat.feature_type)} | KP {escape(format_kp(feat.kp_start_m))}–{escape(format_kp(feat.kp_end_m))}</description>"
            f"{_extended_data([('feature_type', feat.feature_type), ('kp_start_m', f'{feat.kp_start_m:.2f}'), ('kp_end_m', f'{feat.kp_end_m:.2f}')])}"
            "<styleUrl>#pt_feat</styleUrl>"
            f"<Point><altitudeMode>{alt_mode}</altitudeMode><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
            "</Placemark>"
        )
    parts.append("</Folder>")

    # 5. Su Kaynakları
    parts.append("<Folder><name>5. Su Kaynakları</name>")
    for ws in profile.water_sources:
        lon, lat, el = to_lonlat_elev(ws.kp_m)
        parts.append(
            "<Placemark>"
            f"<name>{escape(ws.name)}</name>"
            f"<description>KP {escape(format_kp(ws.kp_m))} | Yol Erişimi: {'Var' if ws.has_road_access else 'Yok'}</description>"
            f"{_extended_data([('kp_m', f'{ws.kp_m:.2f}'), ('has_road_access', str(ws.has_road_access))])}"
            "<styleUrl>#pt_water</styleUrl>"
            f"<Point><altitudeMode>{alt_mode}</altitudeMode><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
            "</Placemark>"
        )
    parts.append("</Folder>")

    # 6. Yatay Kurplar (SOME)
    parts.append("<Folder><name>6. Yatay Kurplar (SOME)</name>")
    for c in profile.horizontal_curves:
        lon, lat, el = to_lonlat_elev(c.kp_m, c.easting_m, c.northing_m)
        to_str = format_kp(c.to_kp_m) if c.to_kp_m is not None else "-"
        tf_str = format_kp(c.tf_kp_m) if c.tf_kp_m is not None else "-"
        parts.append(
            "<Placemark>"
            f"<name>SOME {escape(c.some_no or '?')} (KP {escape(format_kp(c.kp_m))})</name>"
            f"<description>R={c.radius_m:.1f} m | A={c.angle_grad:.4f} grad | T={c.tangent_m:.2f} m | L={c.arc_length_m:.2f} m | TO={escape(to_str)} – TF={escape(tf_str)}</description>"
            f"{_extended_data([('some_no', c.some_no or ''), ('kp_m', f'{c.kp_m:.2f}'), ('radius_m', f'{c.radius_m:.2f}')])}"
            "<styleUrl>#pt_some</styleUrl>"
            f"<Point><altitudeMode>{alt_mode}</altitudeMode><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
            "</Placemark>"
        )
    parts.append("</Folder>")

    parts.extend(["</Document>", "</kml>"])
    kml_bytes = "\n".join(parts).encode("utf-8")

    buf = BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", kml_bytes)
        for icon_path, png_bytes in _build_offline_kmz_icons().items():
            zf.writestr(icon_path, png_bytes)
    return buf.getvalue()
