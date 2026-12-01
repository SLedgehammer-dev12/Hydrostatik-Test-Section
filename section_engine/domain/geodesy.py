from __future__ import annotations

import functools
import json
import math
import re
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    _DATA_PATH = Path(sys._MEIPASS) / "section_engine" / "data" / "turkey_locations.json"
else:
    _DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "turkey_locations.json"

_TR_TRANS = str.maketrans(
    {
        "Ç": "c",
        "ç": "c",
        "Ğ": "g",
        "ğ": "g",
        "İ": "i",
        "I": "i",
        "ı": "i",
        "Ö": "o",
        "ö": "o",
        "Ş": "s",
        "ş": "s",
        "Ü": "u",
        "ü": "u",
    }
)


def _tr_norm(text: str) -> str:
    return text.translate(_TR_TRANS).replace("\u0307", "").lower().strip()


CrsType = Literal["ITRF96_TM3", "ED50_TM3", "WGS84_UTM6", "ED50_UTM6"]


class KmzCrsConfig(BaseModel):
    crs_type: CrsType = "ITRF96_TM3"
    central_meridian: int = 33
    utm_zone: int = 36
    swap_xy: bool = False
    extrude_3d: bool = False


@functools.lru_cache(maxsize=1)
def load_turkey_locations() -> dict:
    """Load the cached 81-province / all-district Turkey CRS dataset."""
    return json.loads(_DATA_PATH.read_text(encoding="utf-8"))


def detect_turkey_location_from_text(text: str) -> dict | None:
    """
    Detect Turkish province/district mentioned in project name or DWG filenames.
    Prioritizes province context so duplicate district names (e.g. İzmir/Kemalpaşa vs Artvin/Kemalpaşa)
    resolve to the right province, and flags ambiguities when no province is mentioned.
    """
    raw_norm = _tr_norm(text or "")
    if not raw_norm:
        return None
    # Strip BOTAŞ/engineering document discipline tokens (e.g. '-SUR-' = Survey, not Diyarbakır/Sur)
    norm_text = re.sub(
        r"(?<=[\-_])(?:bte|ngtl|sur|cvl|ppl|dwg|als|mrs)(?=[\-_])"
        r"|(?:^|(?<=[\s\-_]))(?:bte|ngtl|cvl|ppl|dwg)(?=[\-_])"
        r"|(?:^|(?<=[\s\-_]))sur(?=[\-_](?:ppl|dwg|cvl|als|0\d))",
        " ",
        raw_norm,
    )
    norm_text = re.sub(r"\s+", " ", norm_text).strip()
    if not norm_text:
        return None

    data = load_turkey_locations()
    provinces = data.get("provinces", [])

    def _build_hit(prov: dict, orig_dist: str | None = None, ambiguous: list[str] | None = None) -> dict:
        ov = prov.get("district_overrides", {}).get(orig_dist, {}) if orig_dist else {}
        hit = {
            "plate": prov["plate"],
            "province": prov["name"],
            "district": orig_dist,
            "dom_3deg": ov.get("dom_3deg", prov["dom_3deg"]),
            "utm_6deg": ov.get("utm_6deg", prov["utm_6deg"]),
        }
        if ambiguous:
            hit["ambiguous_provinces"] = ambiguous
        return hit

    # 1. Check matching provinces first (longest name first)
    matched_provinces: list[dict] = []
    for prov in sorted(provinces, key=lambda p: -len(_tr_norm(p["name"]))):
        np_name = _tr_norm(prov["name"])
        if np_name and re.search(rf"(?<![a-z0-9]){re.escape(np_name)}(?![a-z0-9])", norm_text):
            matched_provinces.append(prov)

    # 2. If province(s) found, check their districts first (longest district first)
    if matched_provinces:
        scoped_districts: list[tuple[str, dict, str]] = []
        for prov in matched_provinces:
            for dist in prov.get("districts", []):
                nd = _tr_norm(dist)
                if not nd or nd == "merkez" or len(nd) < 3:
                    continue
                scoped_districts.append((nd, prov, dist))
        scoped_districts.sort(key=lambda item: -len(item[0]))
        for nd, prov, orig_dist in scoped_districts:
            if re.search(rf"(?<![a-z0-9]){re.escape(nd)}(?![a-z0-9])", norm_text):
                return _build_hit(prov, orig_dist)
        return _build_hit(matched_provinces[0], None)

    # 3. Otherwise match districts across all provinces and detect duplicate-name ambiguity
    district_entries: list[tuple[str, dict, str]] = []
    for prov in provinces:
        for dist in prov.get("districts", []):
            nd = _tr_norm(dist)
            if not nd or nd == "merkez" or len(nd) < 3:
                continue
            district_entries.append((nd, prov, dist))
    district_entries.sort(key=lambda item: -len(item[0]))

    for nd, _, _ in district_entries:
        if re.search(rf"(?<![a-z0-9]){re.escape(nd)}(?![a-z0-9])", norm_text):
            same_name_hits = [
                (p, d) for cand_nd, p, d in district_entries if cand_nd == nd
            ]
            first_prov, first_dist = same_name_hits[0]
            ambiguous = [p["name"] for p, _ in same_name_hits] if len(same_name_hits) > 1 else None
            return _build_hit(first_prov, first_dist, ambiguous=ambiguous)

    return None


def detect_coordinate_anomalies(easting_m: float, northing_m: float) -> dict:
    """Inspect projected coordinates for swapped X/Y axes or zone-prefixed Eastings."""
    swapped_xy = (
        3_000_000.0 < easting_m < 6_000_000.0
        and (northing_m < 1_500_000.0 or northing_m >= 10_000_000.0)
    )
    eff_e = northing_m if swapped_xy else easting_m
    zone_prefixed = False
    zone_prefix: int | None = None
    stripped_easting = eff_e
    if eff_e >= 2_000_000.0:
        # e.g. 33500000 -> zone/DOM prefix 33, easting 500000 (or single-digit TM3 prefix)
        prefix_val = int(eff_e // 1_000_000)
        rem = eff_e - prefix_val * 1_000_000
        if 100_000.0 <= rem <= 900_000.0 and 2 <= prefix_val <= 60:
            zone_prefixed = True
            zone_prefix = prefix_val
            stripped_easting = rem
    return {
        "swapped_xy": swapped_xy,
        "zone_prefixed": zone_prefixed,
        "zone_prefix": zone_prefix,
        "stripped_easting": stripped_easting,
    }


def _geodetic_to_ecef(lat_rad: float, lon_rad: float, a: float, inv_f: float) -> tuple[float, float, float]:
    f = 1.0 / inv_f
    e2 = f * (2.0 - f)
    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    nu = a / math.sqrt(1.0 - e2 * sin_lat * sin_lat)
    x = nu * cos_lat * math.cos(lon_rad)
    y = nu * cos_lat * math.sin(lon_rad)
    z = nu * (1.0 - e2) * sin_lat
    return (x, y, z)


def _ecef_to_geodetic_wgs84(x: float, y: float, z: float) -> tuple[float, float]:
    a = 6378137.0
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    p = math.hypot(x, y)
    lon = math.atan2(y, x)
    lat = math.atan2(z, p * (1.0 - e2))
    for _ in range(6):
        sin_lat = math.sin(lat)
        nu = a / math.sqrt(1.0 - e2 * sin_lat * sin_lat)
        lat = math.atan2(z + e2 * nu * sin_lat, p)
    return (math.degrees(lat), math.degrees(lon))


def tm_to_wgs84(
    easting_m: float,
    northing_m: float,
    crs_type: CrsType = "ITRF96_TM3",
    central_meridian: int = 33,
    utm_zone: int = 36,
    swap_xy: bool = False,
    strip_zone_prefix: bool = True,
) -> tuple[float, float]:
    """
    Inverse Transverse Mercator projection (Snyder / EPSG 7-2) converting
    Turkish TM3° (k0=1.0) or UTM6° (k0=0.9996) coordinates to WGS84 (lat_deg, lon_deg).
    Supports optional X/Y swap for CAD files ordered as (Northing, Easting).
    """
    raw_e = float(northing_m) if swap_xy else float(easting_m)
    raw_n = float(easting_m) if swap_xy else float(northing_m)

    if strip_zone_prefix and raw_e >= 2_000_000.0:
        prefix_val = int(raw_e // 1_000_000)
        rem = raw_e - prefix_val * 1_000_000
        if 100_000.0 <= rem <= 900_000.0 and 2 <= prefix_val <= 60:
            raw_e = rem

    is_ed50 = crs_type in ("ED50_TM3", "ED50_UTM6")
    is_utm6 = crs_type in ("WGS84_UTM6", "ED50_UTM6")

    a = 6378388.0 if is_ed50 else 6378137.0
    inv_f = 297.0 if is_ed50 else 298.257222101
    f = 1.0 / inv_f
    e2 = f * (2.0 - f)
    ep2 = e2 / (1.0 - e2)

    k0 = 0.9996 if is_utm6 else 1.0
    lon0_deg = (utm_zone - 30) * 6 - 3 if is_utm6 else float(central_meridian)
    lon0 = math.radians(lon0_deg)

    x = raw_e - 500000.0
    y = raw_n

    m = y / k0
    mu = m / (a * (1.0 - e2 / 4.0 - 3.0 * e2**2 / 64.0 - 5.0 * e2**3 / 256.0))
    e1 = (1.0 - math.sqrt(1.0 - e2)) / (1.0 + math.sqrt(1.0 - e2))

    j1 = 3.0 * e1 / 2.0 - 27.0 * e1**3 / 32.0
    j2 = 21.0 * e1**2 / 16.0 - 55.0 * e1**4 / 32.0
    j3 = 151.0 * e1**3 / 96.0
    j4 = 1097.0 * e1**4 / 512.0

    phi1 = (
        mu
        + j1 * math.sin(2.0 * mu)
        + j2 * math.sin(4.0 * mu)
        + j3 * math.sin(6.0 * mu)
        + j4 * math.sin(8.0 * mu)
    )

    sin_phi1 = math.sin(phi1)
    cos_phi1 = math.cos(phi1)
    tan_phi1 = math.tan(phi1)

    c1 = ep2 * cos_phi1 * cos_phi1
    t1 = tan_phi1 * tan_phi1
    n1 = a / math.sqrt(1.0 - e2 * sin_phi1 * sin_phi1)
    r1 = a * (1.0 - e2) / ((1.0 - e2 * sin_phi1 * sin_phi1) ** 1.5)
    d = x / (n1 * k0)

    lat_rad = phi1 - (n1 * tan_phi1 / r1) * (
        d**2 / 2.0
        - (5.0 + 3.0 * t1 + 10.0 * c1 - 4.0 * c1**2 - 9.0 * ep2) * (d**4) / 24.0
        + (61.0 + 90.0 * t1 + 298.0 * c1 + 45.0 * t1**2 - 252.0 * ep2 - 3.0 * c1**2)
        * (d**6)
        / 720.0
    )
    lon_rad = lon0 + (
        d
        - (1.0 + 2.0 * t1 + c1) * (d**3) / 6.0
        + (5.0 - 2.0 * c1 + 28.0 * t1 - 3.0 * c1**2 + 8.0 * ep2 + 24.0 * t1**2)
        * (d**5)
        / 120.0
    ) / cos_phi1

    if is_ed50:
        # Mean ED50 -> WGS84 shift parameters for Turkey (m)
        ex, ey, ez = _geodetic_to_ecef(lat_rad, lon_rad, a, inv_f)
        return _ecef_to_geodetic_wgs84(ex - 84.1, ey - 101.8, ez - 129.7)

    return (math.degrees(lat_rad), math.degrees(lon_rad))
