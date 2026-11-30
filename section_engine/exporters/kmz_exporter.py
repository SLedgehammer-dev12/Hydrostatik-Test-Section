from __future__ import annotations

import zipfile
from io import BytesIO
from xml.sax.saxutils import escape

from section_engine.domain.alignment import build_utm_evaluator
from section_engine.domain.geodesy import (
    KmzCrsConfig,
    detect_turkey_location_from_text,
    tm_to_wgs84,
)
from section_engine.domain.models import PipelineProfile, SectioningPlanResult, format_kp
from section_engine.domain.physics import slice_elevation_points

_SECTION_HEX = ["#0284c7", "#0d9488", "#d97706", "#7c3aed", "#059669", "#2563eb"]


def _hex_to_kml_aabbggrr(hex_color: str, alpha: str = "ff") -> str:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return f"{alpha}c78402"
    rr, gg, bb = h[0:2], h[2:4], h[4:6]
    return f"{alpha}{bb}{gg}{rr}"


def _interpolate_elev(profile: PipelineProfile, kp_m: float) -> float:
    pts = sorted(profile.points, key=lambda p: p.kp_m)
    if not pts:
        return 0.0
    if kp_m <= pts[0].kp_m:
        return pts[0].effective_elevation_m()
    if kp_m >= pts[-1].kp_m:
        return pts[-1].effective_elevation_m()
    lo, hi = 0, len(pts) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if pts[mid].kp_m <= kp_m:
            lo = mid
        else:
            hi = mid
    span = pts[hi].kp_m - pts[lo].kp_m
    if span <= 1e-6:
        return pts[lo].effective_elevation_m()
    frac = (kp_m - pts[lo].kp_m) / span
    e0 = pts[lo].effective_elevation_m()
    e1 = pts[hi].effective_elevation_m()
    return e0 + frac * (e1 - e0)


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
            "warning": "Yüklenen paftada gerçek Y/X (UTM) veya SOME kurp tablosu bulunamadı; .kmz çıktısı için CAD (DWG/DXF) pafta gerekir.",
        }

    s_e, s_n = eval_utm(profile.min_kp_m)
    e_e, e_n = eval_utm(profile.max_kp_m)
    s_lat, s_lon = tm_to_wgs84(s_e, s_n, cfg.crs_type, cfg.central_meridian, cfg.utm_zone)
    e_lat, e_lon = tm_to_wgs84(e_e, e_n, cfg.crs_type, cfg.central_meridian, cfg.utm_zone)

    warnings: list[str] = []
    if cfg.crs_type in ("ITRF96_TM3", "ED50_TM3") and (
        abs(s_e - 500000.0) > 165000.0 or abs(e_e - 500000.0) > 165000.0
    ):
        warnings.append(
            f"Sağa (Y) değeri {s_e:,.0f} m (500.000 m merkezinden >165 km uzakta); pafta 6° UTM diliminde veya farklı DOM meridyeni olabilir."
        )
    if not (35.5 <= s_lat <= 42.5 and 25.5 <= s_lon <= 45.2):
        warnings.append(
            f"Hesaplanan başlangıç konumu ({s_lat:.4f}°K, {s_lon:.4f}°D) Türkiye sınırları dışında kalıyor; il/ilçe veya projeksiyon seçimini kontrol edin."
        )

    return {
        "has_utm_coords": True,
        "start_lat": round(s_lat, 6),
        "start_lon": round(s_lon, 6),
        "end_lat": round(e_lat, 6),
        "end_lon": round(e_lon, 6),
        "suggested_location": suggested,
        "warning": " ".join(warnings) if warnings else None,
    }


def export_kmz_bytes(
    profile: PipelineProfile,
    plan: SectioningPlanResult,
    crs: KmzCrsConfig | None = None,
) -> bytes:
    """
    Generate an offline Google Earth .kmz package containing 6 toggleable KML folders:
    Sections, Test Headers/Splits, Temperature Probes, Crossings/Stations, Water Sources, and SOME Curves.
    """
    cfg = crs or KmzCrsConfig()
    eval_utm = build_utm_evaluator(profile.horizontal_curves, profile.min_kp_m, profile.max_kp_m)
    if eval_utm is None:
        raise ValueError(
            "KMZ dışa aktarımı için en az 2 adet UTM (Y/X) koordinatlı SOME/kurp noktası gereklidir."
        )

    def to_lonlat_elev(kp_m: float, easting_override: float | None = None, northing_override: float | None = None) -> tuple[float, float, float]:
        if easting_override is not None and northing_override is not None:
            ex, ny = easting_override, northing_override
        else:
            ex, ny = eval_utm(kp_m)
        lat, lon = tm_to_wgs84(ex, ny, cfg.crs_type, cfg.central_meridian, cfg.utm_zone)
        elev = _interpolate_elev(profile, kp_m)
        return (lon, lat, elev)

    sorted_pts = sorted(profile.points, key=lambda p: p.kp_m)
    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document>",
        f"<name>{escape(plan.project_name)} — Hidrostatik Test Planı</name>",
        f"<description>{escape(cfg.crs_type)} (DOM {cfg.central_meridian}° / Zone {cfg.utm_zone}N)</description>",
    ]

    # Section LineString styles + Fail style
    for idx, hex_c in enumerate(_SECTION_HEX):
        parts.append(
            f'<Style id="sec_{idx}"><LineStyle><color>{_hex_to_kml_aabbggrr(hex_c)}</color><width>5</width></LineStyle></Style>'
        )
    parts.append(
        '<Style id="sec_fail"><LineStyle><color>ff2626dc</color><width>6</width></LineStyle></Style>'
    )
    for sid, scale, color in [
        ("pt_split", "1.1", "ffeb6325"),
        ("pt_probe", "0.85", "ff699605"),
        ("pt_feat", "1.0", "ff1658ea"),
        ("pt_water", "1.0", "ffe9a50e"),
        ("pt_some", "0.9", "ff1673f9"),
    ]:
        parts.append(
            f'<Style id="{sid}"><IconStyle><color>{color}</color><scale>{scale}</scale></IconStyle></Style>'
        )

    # 1. Test Bölümleri
    parts.append("<Folder><name>1. Test Bölümleri</name><open>1</open>")
    for sec in plan.sections:
        style_id = f"sec_{(sec.section_no - 1) % len(_SECTION_HEX)}" if sec.feasible else "sec_fail"
        kps = [kp for kp, _ in slice_elevation_points(sorted_pts, sec.start_kp_m, sec.end_kp_m)]
        # Add curve TO/TF breakpoints and intermediate samples inside curves so Google Earth arcs are smooth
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
        desc = (
            f"<b>{escape(sec.label)} ({verdict})</b><br/>"
            f"KP: {escape(sec.start_kp_formatted)} – {escape(sec.end_kp_formatted)}<br/>"
            f"Uzunluk: {sec.length_m:,.1f} m | Hacim: {sec.volume_m3:,.2f} m³<br/>"
            f"Kot (Hmin/Hmax): {sec.min_elevation_m:.2f} / {sec.max_elevation_m:.2f} m<br/>"
            f"Basınç (Pmin/Pmax): {sec.p_min_bar:.2f} / {sec.p_max_bar:.2f} bar<br/>"
            f"%100 SMYS: {sec.limiting_p_100_smys_bar:.2f} bar (Kullanım: %{sec.smys_utilization_pct:.1f})<br/>"
            f"Sıcaklık Probu: {len(sec.probes)} adet"
        )
        parts.append(
            "<Placemark>"
            f"<name>{escape(sec.label)} ({escape(sec.start_kp_formatted)}–{escape(sec.end_kp_formatted)})</name>"
            f"<description><![CDATA[{desc}]]></description>"
            f"<styleUrl>#{style_id}</styleUrl>"
            "<LineString><tessellate>1</tessellate>"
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
            "<styleUrl>#pt_split</styleUrl>"
            f"<Point><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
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
                "<styleUrl>#pt_probe</styleUrl>"
                f"<Point><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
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
            "<styleUrl>#pt_feat</styleUrl>"
            f"<Point><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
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
            "<styleUrl>#pt_water</styleUrl>"
            f"<Point><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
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
            "<styleUrl>#pt_some</styleUrl>"
            f"<Point><coordinates>{lon:.7f},{lat:.7f},{el:.2f}</coordinates></Point>"
            "</Placemark>"
        )
    parts.append("</Folder>")

    parts.extend(["</Document>", "</kml>"])
    kml_bytes = "\n".join(parts).encode("utf-8")

    buf = BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", kml_bytes)
    return buf.getvalue()
