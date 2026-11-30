from __future__ import annotations

import math

import pytest

from section_engine.domain import (
    ElevationPoint,
    LocationClassZone,
    PipelineProfile,
    SectioningPolicy,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
    compute_probes,
    evaluate_custom_splits,
    evaluate_section,
    hydraulic_head_bar,
    optimize_sections,
    pipe_internal_volume_m3,
    smys_pressure_bar,
)


def _didim_section_1_profile() -> PipelineProfile:
    """Reference parameters from Didim DGBH H.Test-revize.pdf."""
    return PipelineProfile(
        project_name="Didim DGBH Section-1",
        od_mm=406.4,
        default_wall_thickness_mm=5.2,
        smys_mpa=415.0,
        material_grade="API 5L PSL2 X60",
        design_pressure_bar=75.0,
        default_location_class=1,
        points=[
            ElevationPoint(kp_m=34670.0, ground_elev_m=-7.425),
            ElevationPoint(kp_m=36000.0, ground_elev_m=42.0),
            ElevationPoint(kp_m=38152.0, ground_elev_m=96.168),
        ],
        wt_segments=[
            WallThicknessSegment(start_kp_m=34670.0, end_kp_m=37989.37, wall_thickness_mm=5.2),
            WallThicknessSegment(start_kp_m=37989.37, end_kp_m=38152.0, wall_thickness_mm=6.4),
        ],
    )


def test_didim_physics_matches_spec():
    profile = _didim_section_1_profile()
    policy = SectioningPolicy(smys_limit_pct=100.0)
    res = evaluate_section(profile, 34670.0, 38152.0, policy, section_no=1)

    assert res.length_m == pytest.approx(3482.0, abs=0.1)
    assert res.p_min_bar == pytest.approx(93.75, abs=0.01)
    assert res.limiting_wt_mm == pytest.approx(5.2, abs=0.001)
    assert res.limiting_p_100_smys_bar == pytest.approx(106.201, abs=0.05)
    # Hydrostatic head for 103.593 m at 15 °C (~10.15 bar); feasible < 106.2 bar
    assert res.p_max_bar == pytest.approx(93.75 + hydraulic_head_bar(96.168 - (-7.425)), abs=0.02)
    assert res.feasible is True
    # Volume for 5.2 mm (3319.37 m) + 6.4 mm (162.63 m)
    expected_vol = pipe_internal_volume_m3(406.4, 5.2, 3319.37) + pipe_internal_volume_m3(
        406.4, 6.4, 162.63
    )
    assert res.volume_m3 == pytest.approx(expected_vol, abs=0.2)


def test_probe_placement_ngtl_10_4_3():
    probes = compute_probes(0.0, 5000.0)
    assert probes[0].kp_m == pytest.approx(1.0)
    assert probes[-1].kp_m == pytest.approx(4999.0)
    for a, b in zip(probes, probes[1:]):
        assert (b.kp_m - a.kp_m) <= 2500.0 + 1e-6


def test_optimizer_splits_when_length_exceeds_20km():
    pts = [ElevationPoint(kp_m=float(i * 1000), ground_elev_m=100.0) for i in range(46)]
    profile = PipelineProfile(
        project_name="Flat 45km",
        od_mm=406.4,
        default_wall_thickness_mm=10.0,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=pts,
    )
    plan = optimize_sections(profile, SectioningPolicy())
    assert plan.feasible_all is True
    assert plan.section_count == 3  # 45 km / 20 km -> minimum 3 sections
    assert all(s.length_m <= 20000.0 for s in plan.sections)


def test_optimizer_splits_when_volume_exceeds_12500_m3():
    # Large pipe: OD = 1219.2 mm (48"), WT = 14.3 mm -> ID = 1.1906 m -> ~1.113 m³/m
    # 12500 m³ / 1.113 m³/m ≈ 11,227 m max length!
    pts = [ElevationPoint(kp_m=float(i * 500), ground_elev_m=50.0) for i in range(37)]  # 18 km
    profile = PipelineProfile(
        project_name="48-inch Volume Limit",
        od_mm=1219.2,
        default_wall_thickness_mm=14.3,
        smys_mpa=450.0,
        design_pressure_bar=75.0,
        points=pts,
    )
    plan = optimize_sections(profile, SectioningPolicy())
    assert plan.feasible_all is True
    assert plan.section_count >= 2
    assert all(s.volume_m3 <= 12500.0 for s in plan.sections)


def test_conservative_multi_wt_vs_split_on_wt():
    # Steep elevation drop in WT=17.5mm zone; combined would test thinnest WT=14.3mm at lowest elev
    pts = [
        ElevationPoint(kp_m=0.0, ground_elev_m=500.0),
        ElevationPoint(kp_m=2000.0, ground_elev_m=500.0),
        ElevationPoint(kp_m=4000.0, ground_elev_m=200.0),
    ]
    profile = PipelineProfile(
        project_name="Multi WT",
        od_mm=1016.0,
        default_wall_thickness_mm=14.3,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=pts,
        wt_segments=[
            WallThicknessSegment(start_kp_m=0.0, end_kp_m=2000.0, wall_thickness_mm=14.3),
            WallThicknessSegment(start_kp_m=2000.0, end_kp_m=4000.0, wall_thickness_mm=17.5),
        ],
    )
    # 100% SMYS for 14.3 mm is ~116.8 bar; Pmin=93.75 + 300 m head (~29.4 bar) = 123.15 bar > 116.8 bar
    combined = evaluate_section(profile, 0.0, 4000.0, SectioningPolicy(split_on_wt_change=False))
    assert combined.limiting_wt_mm == pytest.approx(14.3)
    assert combined.feasible is False

    # When split_on_wt_change=True, 0..2000 is flat (93.75 bar <= 116.8) and 2000..4000 uses 17.5mm (142.9 bar)!
    split_plan = optimize_sections(profile, SectioningPolicy(split_on_wt_change=True))
    assert split_plan.section_count == 2
    assert split_plan.feasible_all is True
    assert 2000.0 in split_plan.split_kps


def test_user_smys_margin_triggers_extra_split():
    # Elevation span 150 m -> ~14.7 bar; Pmin=93.75 -> Pmax ~108.45 bar
    # 100% SMYS for OD=406.4 WT=5.4 SMYS=415 -> ~110.28 bar (feasible at 100%, infeasible at 95% = 104.77 bar)
    pts = [ElevationPoint(kp_m=float(i * 500), ground_elev_m=float(i * 15)) for i in range(11)]  # 0..150 m
    profile = PipelineProfile(
        project_name="Margin Test",
        od_mm=406.4,
        default_wall_thickness_mm=5.4,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=pts,
    )
    plan_100 = optimize_sections(profile, SectioningPolicy(smys_limit_pct=100.0))
    assert plan_100.section_count == 1
    assert plan_100.feasible_all is True

    plan_95 = optimize_sections(profile, SectioningPolicy(smys_limit_pct=95.0))
    assert plan_95.feasible_all is True
    assert plan_95.section_count >= 2


def test_station_split_forbid_crossing_and_water_source_preference():
    pts = [ElevationPoint(kp_m=float(i * 500), ground_elev_m=100.0) for i in range(61)]  # 0..30 km
    profile = PipelineProfile(
        project_name="Features & Water",
        od_mm=406.4,
        default_wall_thickness_mm=10.0,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=pts,
        features=[
            SpecialFeature(
                kp_start_m=10000.0,
                kp_end_m=10000.0,
                feature_type="valve_station",
                name="Vana İstasyonu 1",
                force_split=True,
            ),
            SpecialFeature(
                kp_start_m=19800.0,
                kp_end_m=20200.0,
                feature_type="wet_stream",
                name="Sulu Dere Geçişi",
                forbid_header=True,
            ),
        ],
        water_sources=[
            WaterSourcePoint(kp_m=21000.0, name="Dere Su Alma Noktası", has_road_access=True),
        ],
    )
    plan = optimize_sections(
        profile,
        SectioningPolicy(
            split_at_stations=True,
            forbid_header_in_crossings=True,
            crossing_buffer_m=50.0,
        ),
    )
    assert plan.feasible_all is True
    assert 10000.0 in plan.split_kps
    # No split inside [19750, 20250]
    for kp in plan.split_kps[1:-1]:
        assert not (19750.0 < kp < 20250.0)
    # 10 km -> 30 km is 20 km so either 1 section [10000..30000] or if split, avoids crossing
    assert plan.section_count == 2


def test_locked_split_and_class_3_governing_factor():
    pts = [ElevationPoint(kp_m=float(i * 1000), ground_elev_m=100.0) for i in range(11)]
    profile = PipelineProfile(
        project_name="Class 3 & Locked",
        od_mm=406.4,
        default_wall_thickness_mm=10.0,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=pts,
        class_zones=[LocationClassZone(start_kp_m=4000.0, end_kp_m=6000.0, location_class=3)],
    )
    plan = optimize_sections(
        profile,
        SectioningPolicy(locked_split_kps=[5000.0]),
    )
    assert 5000.0 in plan.split_kps
    assert plan.section_count == 2
    # Both sections touch [4000, 6000] so both have Class 3 -> 1.50 * 75 = 112.5 bar
    assert all(s.p_min_bar == pytest.approx(112.5) for s in plan.sections)

    custom = evaluate_custom_splits(profile, [3000.0, 7000.0])
    assert custom.section_count == 3
    assert custom.sections[0].governing_class == 1
    assert custom.sections[1].governing_class == 3


def test_format_kp_and_model_validation():
    from pydantic import ValidationError
    from section_engine.domain import format_kp

    assert format_kp(0.0) == "0+000"
    assert format_kp(12450.0) == "12+450"
    assert format_kp(4200.25) == "4+200.25"
    assert format_kp(-500.0) == "-0+500"

    with pytest.raises(ValidationError):
        WallThicknessSegment(start_kp_m=2000.0, end_kp_m=1000.0, wall_thickness_mm=8.0)


def test_water_density_fallback_and_interpolation_and_short_probes(monkeypatch):
    import builtins
    from section_engine.domain import water_density_kg_per_m3
    from section_engine.domain.physics import interpolate_elevation, slice_elevation_points

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("CoolProp"):
            raise ImportError("mocked no CoolProp")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    rho15 = water_density_kg_per_m3(15.0)
    assert 998.5 < rho15 < 999.5

    assert interpolate_elevation([], 100.0) == 0.0
    pts = [
        ElevationPoint(kp_m=100.0, ground_elev_m=10.0),
        ElevationPoint(kp_m=100.0, ground_elev_m=10.0),
        ElevationPoint(kp_m=200.0, ground_elev_m=20.0),
    ]
    assert interpolate_elevation(pts, 50.0) == 10.0
    assert interpolate_elevation(pts, 250.0) == 20.0
    assert interpolate_elevation(pts, 100.0) == 10.0
    assert interpolate_elevation(pts, 150.0) == pytest.approx(15.0)
    assert slice_elevation_points([], 0.0, 10.0) == [(0.0, 0.0), (10.0, 0.0)]

    assert compute_probes(100.0, 100.0) == []
    short_probes = compute_probes(0.0, 1.5)
    assert len(short_probes) == 1
    assert short_probes[0].kp_m == pytest.approx(0.75)


def test_optimizer_edge_cases_pretest_class_split_dense_and_infeasible():
    # Empty/1-point profile
    empty_profile = PipelineProfile(points=[ElevationPoint(kp_m=0.0, ground_elev_m=10.0)])
    empty_plan = optimize_sections(empty_profile)
    assert empty_plan.feasible_all is False
    assert empty_plan.section_count == 0

    # Dense profile (> 200 points) with overlapping crossings, pretest isolation, and Class 3 split
    pts = [
        ElevationPoint(
            kp_m=float(i * 40),
            ground_elev_m=100.0 + 18.0 * math.sin(i / 8.0),
        )
        for i in range(251)  # 0 .. 10,000 m
    ]
    profile = PipelineProfile(
        project_name="Dense & Crossings",
        od_mm=406.4,
        default_wall_thickness_mm=10.0,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=pts,
        class_zones=[
            LocationClassZone(start_kp_m=0.0, end_kp_m=4000.0, location_class=1),
            LocationClassZone(start_kp_m=4000.0, end_kp_m=6000.0, location_class=3),
            LocationClassZone(start_kp_m=6000.0, end_kp_m=10000.0, location_class=1),
        ],
        features=[
            SpecialFeature(kp_start_m=2000.0, kp_end_m=2100.0, feature_type="wet_stream", name="Dere 1"),
            SpecialFeature(kp_start_m=2080.0, kp_end_m=2180.0, feature_type="highway", name="Otoyol 1"),
            SpecialFeature(kp_start_m=7500.0, kp_end_m=7500.0, feature_type="pig_station", name="Pig 1", force_split=True),
        ],
        water_sources=[
            WaterSourcePoint(kp_m=3900.0, name="Yol Kenarı Su", has_road_access=False),
            WaterSourcePoint(kp_m=4000.0, name="Ana Su Kaynağı", has_road_access=True),
        ],
    )
    plan = optimize_sections(
        profile,
        SectioningPolicy(
            split_on_class_change=True,
            isolate_crossings_as_pretest=True,
            forbid_header_in_crossings=True,
            crossing_buffer_m=30.0,
        ),
    )
    assert 4000.0 in plan.split_kps
    assert 6000.0 in plan.split_kps
    assert 7500.0 in plan.split_kps
    assert any(s.is_pretest_crossing for s in plan.sections)

    # Custom split placed deliberately inside a forbidden crossing emits warning
    warned = evaluate_custom_splits(
        profile,
        [2050.0],
        SectioningPolicy(forbid_header_in_crossings=True, crossing_buffer_m=25.0),
    )
    assert any("yasak geçiş bölgesi" in w for w in warned.warnings)

    # Unbridgeable steep drop -> fallback marks section infeasible with clear reason
    cliff_profile = PipelineProfile(
        project_name="Cliff",
        od_mm=406.4,
        default_wall_thickness_mm=5.0,  # 100% SMYS ~102.1 bar; Pmin=93.75 -> max head ~8.3 bar (~85 m)
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=[
            ElevationPoint(kp_m=0.0, ground_elev_m=400.0),
            ElevationPoint(kp_m=200.0, ground_elev_m=100.0),
        ],
    )
    cliff_plan = optimize_sections(cliff_profile, SectioningPolicy())
    assert cliff_plan.feasible_all is False
    assert cliff_plan.sections[0].within_pressure_limit is False
    assert cliff_plan.sections[0].infeasible_reasons


def test_optimizer_preserves_3decimal_max_kp_and_splits_24km():
    # Regression: 3-decimal endpoint like 24648.707 must never be dropped by rounding
    pts = [
        ElevationPoint(kp_m=float(i * 500), ground_elev_m=450.0)
        for i in range(49)  # 0 .. 24000
    ]
    pts.append(ElevationPoint(kp_m=24648.707, ground_elev_m=220.0))
    profile = PipelineProfile(
        project_name="24.6km 3-Decimal Endpoint",
        od_mm=406.4,
        default_wall_thickness_mm=14.3,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=pts,
    )
    plan = optimize_sections(profile, SectioningPolicy())
    assert plan.feasible_all is True
    assert plan.section_count >= 2
    assert plan.split_kps[0] == pytest.approx(0.0, abs=0.01)
    assert plan.split_kps[-1] == pytest.approx(24648.707, abs=0.01)
    assert plan.total_length_m == pytest.approx(24648.71, abs=0.05)


def test_real_all_dwg_files_optimize_multiple_sections():
    import pathlib
    from section_engine.parsers import parse_and_merge_files

    hydro = pathlib.Path("/Users/macbook/Documents/Kodlama/HYDRO")
    dwgs = sorted(hydro.glob("*.DWG"))
    if len(dwgs) < 6:
        pytest.skip("Full BOTAŞ DWG set not present")

    profile, _ = parse_and_merge_files([(p, p.name) for p in dwgs], project_name="Full DWG")
    plan = optimize_sections(profile, SectioningPolicy())
    assert plan.section_count >= 2
    assert plan.feasible_all is True
    assert plan.total_length_m == pytest.approx(profile.max_kp_m - profile.min_kp_m, abs=0.1)
    assert plan.split_kps[-1] == pytest.approx(profile.max_kp_m, abs=0.01)


def test_v110_local_smys_class_coverage_overlapping_wt_and_field_metrics():
    # Valley with heavy wall (12.7 mm) at low elevation, ridge with thin wall (5.5 mm -> 112.3 bar < 118.2 bar valley Pmax)
    pts = [
        ElevationPoint(kp_m=0.0, ground_elev_m=300.0),
        ElevationPoint(kp_m=2000.0, ground_elev_m=50.0),
        ElevationPoint(kp_m=4000.0, ground_elev_m=280.0),
    ]
    prof = PipelineProfile(
        project_name="Local SMYS & Class",
        od_mm=406.4,
        default_wall_thickness_mm=5.5,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        default_location_class=3,
        points=pts,
        wt_segments=[
            WallThicknessSegment(start_kp_m=0.0, end_kp_m=1500.0, wall_thickness_mm=5.5),
            WallThicknessSegment(start_kp_m=1500.0, end_kp_m=2500.0, wall_thickness_mm=12.7),
            # Overlapping thinner segment at 2200..4000 -> weakest (5.5) wins [2200, 2500]
            WallThicknessSegment(start_kp_m=2200.0, end_kp_m=4000.0, wall_thickness_mm=5.5),
        ],
        class_zones=[LocationClassZone(start_kp_m=0.0, end_kp_m=4000.0, location_class=1)],
    )
    # Full explicit Class 1 coverage must use 1.25x despite default_location_class=3
    sec_cons = evaluate_section(prof, 0.0, 4000.0, SectioningPolicy(local_smys_check=False))
    assert sec_cons.governing_class == 1
    assert sec_cons.min_test_factor == 1.25
    assert sec_cons.header_rating_bar == pytest.approx(1.33 * sec_cons.p_max_bar, abs=0.05)
    assert sec_cons.vp_m3_per_bar > 0.0
    assert sec_cons.dp_dt_bar_per_c > 0.0
    assert sec_cons.feasible is False
    assert sec_cons.infeasibility_causes
    assert any(w.end_kp_m == pytest.approx(2200.0, abs=0.1) and w.wall_thickness_mm == pytest.approx(12.7) for w in sec_cons.wt_breakdown)

    # Without overlap into the valley floor, heavy wall covers the valley and local_smys_check passes!
    prof_local = prof.model_copy(
        update={
            "wt_segments": [
                WallThicknessSegment(start_kp_m=0.0, end_kp_m=1500.0, wall_thickness_mm=5.5),
                WallThicknessSegment(start_kp_m=1500.0, end_kp_m=2500.0, wall_thickness_mm=12.7),
                WallThicknessSegment(start_kp_m=2500.0, end_kp_m=4000.0, wall_thickness_mm=5.5),
            ]
        }
    )
    sec_loc = evaluate_section(prof_local, 0.0, 4000.0, SectioningPolicy(local_smys_check=True))
    assert sec_loc.smys_utilization_pct < sec_cons.smys_utilization_pct
    assert sec_loc.feasible is True

    # Flat noisy 1,000-point profile must solve rapidly via prominence filter + O(1) DP
    flat_pts = [
        ElevationPoint(kp_m=float(i * 45), ground_elev_m=100.0 + (0.01 if i % 2 else 0.0))
        for i in range(1000)
    ]
    flat_prof = PipelineProfile(
        project_name="Flat 45km",
        od_mm=406.4,
        default_wall_thickness_mm=12.7,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=flat_pts,
    )
    flat_plan = optimize_sections(flat_prof, SectioningPolicy())
    assert flat_plan.feasible_all is True
    assert flat_plan.section_count == 3
    assert flat_plan.cascade_reusable_m3 > 0.0
    assert flat_plan.net_water_demand_m3 < flat_plan.total_volume_m3



