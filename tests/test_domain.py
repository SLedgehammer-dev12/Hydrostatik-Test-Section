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
    assert profile.od_mm == pytest.approx(1219.2)

    # With default X60 (415 MPa) fallback on 48" thin-wall pipe, steep crossing buffers require relaxing crossing header buffer
    plan = optimize_sections(profile, SectioningPolicy(forbid_header_in_crossings=False))
    assert plan.section_count >= 2
    assert plan.feasible_all is True
    assert plan.total_length_m == pytest.approx(profile.max_kp_m - profile.min_kp_m, abs=0.1)
    assert plan.split_kps[-1] == pytest.approx(profile.max_kp_m, abs=0.01)

    # With API 5L X70 (485 MPa) for 48" 75-bar mainline, default policy solves fully feasible sections
    plan_x70 = optimize_sections(profile.model_copy(update={"smys_mpa": 485.0}), SectioningPolicy())
    assert plan_x70.section_count >= 2
    assert plan_x70.feasible_all is True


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

    # Boundary transition at KP 2500 (elev 107.5m -> P_loc=112.61 bar > 112.33 bar) must be caught on 5.5 mm
    prof_boundary_fail = prof.model_copy(
        update={
            "wt_segments": [
                WallThicknessSegment(start_kp_m=0.0, end_kp_m=1500.0, wall_thickness_mm=5.5),
                WallThicknessSegment(start_kp_m=1500.0, end_kp_m=2500.0, wall_thickness_mm=12.7),
                WallThicknessSegment(start_kp_m=2500.0, end_kp_m=4000.0, wall_thickness_mm=5.5),
            ]
        }
    )
    sec_boundary = evaluate_section(prof_boundary_fail, 0.0, 4000.0, SectioningPolicy(local_smys_check=True))
    assert sec_boundary.feasible is False
    assert sec_boundary.limiting_wt_mm == pytest.approx(5.5)

    # When heavy wall covers the valley out to 2600m (elev 119m -> P_loc < 112.33 bar), local_smys_check passes!
    prof_local = prof.model_copy(
        update={
            "wt_segments": [
                WallThicknessSegment(start_kp_m=0.0, end_kp_m=1500.0, wall_thickness_mm=5.5),
                WallThicknessSegment(start_kp_m=1500.0, end_kp_m=2600.0, wall_thickness_mm=12.7),
                WallThicknessSegment(start_kp_m=2600.0, end_kp_m=4000.0, wall_thickness_mm=5.5),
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


def test_phase1_domain_optimizer_geodesy_regressions():
    import time
    from section_engine.domain.geodesy import detect_coordinate_anomalies, tm_to_wgs84
    from section_engine.domain.optimizer import _generate_candidates_for_span

    # 1. Zero-length evaluate_section guard must not raise ValueError
    p_zero = PipelineProfile(
        od_mm=406.4,
        default_wall_thickness_mm=10.0,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=[ElevationPoint(kp_m=100.0, ground_elev_m=50.0)],
    )
    sec_zero = evaluate_section(p_zero, 100.0, 100.0, SectioningPolicy())
    assert sec_zero.length_m == 0.0
    assert sec_zero.limiting_wt_mm == 10.0

    # 2. Candidate cap (e.g. 250 interior points) must span the full [0, span_end] range and keep water sources
    pts_250 = [ElevationPoint(kp_m=float(i * 100), ground_elev_m=100.0) for i in range(251)]
    prof_250 = PipelineProfile(
        points=pts_250,
        water_sources=[WaterSourcePoint(kp_m=23500.0, name="Tail Water", has_road_access=True)],
    )
    cands = _generate_candidates_for_span(prof_250, 0.0, 25000.0, [], max_candidates=180)
    assert len(cands) <= 180
    assert 23500.0 in cands
    assert any(18000.0 <= c < 25000.0 for c in cands)

    # 3. Overlapping pretest crossings must not place a header inside either crossing
    prof_overlap = PipelineProfile(
        od_mm=406.4,
        default_wall_thickness_mm=10.0,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=[ElevationPoint(kp_m=float(i * 100), ground_elev_m=100.0) for i in range(51)],
        features=[
            SpecialFeature(kp_start_m=2000.0, kp_end_m=2100.0, feature_type="wet_stream", name="Dere A"),
            SpecialFeature(kp_start_m=2080.0, kp_end_m=2180.0, feature_type="highway", name="Otoyol B"),
        ],
    )
    ov_plan = optimize_sections(
        prof_overlap,
        SectioningPolicy(isolate_crossings_as_pretest=True, forbid_header_in_crossings=True, crossing_buffer_m=30.0),
    )
    assert not any("yasak geçiş bölgesi" in w for w in ov_plan.warnings)
    assert any(s.is_pretest_crossing and s.start_kp_m == 1970.0 and s.end_kp_m == 2210.0 for s in ov_plan.sections)

    # 4. local_smys_check=True DP must run rapidly on 1,000+ points and match evaluate_section
    dense_pts = [
        ElevationPoint(kp_m=float(i * 30), ground_elev_m=200.0 - 80.0 * math.sin(i / 40.0))
        for i in range(1001)  # 0..30,000 m
    ]
    dense_prof = PipelineProfile(
        project_name="Dense Local SMYS",
        od_mm=406.4,
        default_wall_thickness_mm=6.4,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=dense_pts,
        wt_segments=[
            WallThicknessSegment(start_kp_m=0.0, end_kp_m=10000.0, wall_thickness_mm=6.4),
            WallThicknessSegment(start_kp_m=10000.0, end_kp_m=20000.0, wall_thickness_mm=12.7),
            WallThicknessSegment(start_kp_m=20000.0, end_kp_m=30000.0, wall_thickness_mm=6.4),
        ],
    )
    t0 = time.perf_counter()
    dense_plan = optimize_sections(dense_prof, SectioningPolicy(local_smys_check=True))
    elapsed = time.perf_counter() - t0
    assert elapsed < 3.0
    assert dense_plan.section_count >= 2

    # 5. Zone-prefixed Easting stripped properly in tm_to_wgs84 & detected when swapped
    anom_swapped = detect_coordinate_anomalies(4_300_000.0, 33_500_000.0)
    assert anom_swapped["swapped_xy"] is True
    assert anom_swapped["zone_prefixed"] is True
    assert anom_swapped["zone_prefix"] == 33
    lat_a, lon_a = tm_to_wgs84(500_000.0, 4_300_000.0, crs_type="ITRF96_TM3", central_meridian=33)
    lat_b, lon_b = tm_to_wgs84(33_500_000.0, 4_300_000.0, crs_type="ITRF96_TM3", central_meridian=33)
    assert lat_a == pytest.approx(lat_b, abs=1e-6)
    assert lon_a == pytest.approx(lon_b, abs=1e-6)


def test_phase5_ngtl_5007_ab_coefficients_vp_dpdt_and_probes():
    from section_engine.domain import generate_ab_table, water_ab_coefficients

    a_15, b_15 = water_ab_coefficients(15.0, 100.0)
    assert 35.0 <= a_15 <= 55.0
    assert 80.0 <= b_15 <= 200.0

    table = generate_ab_table(temp_min_c=10, temp_max_c=15, pressures_bar=(75, 100))
    assert len(table) == 12
    assert all("a_1e6_per_bar" in r and "b_1e6_per_c" in r for r in table)

    # Check K=1.02 and internal radius r_i formula on a flat 1000m 16" pipe
    prof = PipelineProfile(
        od_mm=406.4,
        default_wall_thickness_mm=10.0,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=[ElevationPoint(kp_m=0.0, ground_elev_m=100.0), ElevationPoint(kp_m=1000.0, ground_elev_m=100.0)],
        water_sources=[WaterSourcePoint(kp_m=1000.0, name="Boşaltma Deresi", purpose="discharge")],
    )
    sec = evaluate_section(prof, 0.0, 1000.0, SectioningPolicy(water_temp_c=15.0))
    r_i = (406.4 - 20.0) * 0.5
    p_avg = 0.5 * (sec.p_min_bar + sec.p_max_bar)
    a_c, b_c = water_ab_coefficients(15.0, p_avg)
    pipe_term = 0.884 * r_i / 10.0
    expected_vp = ((pipe_term + a_c) * 1e-6) * sec.volume_m3 * 1.02
    expected_dpdt = b_c / (pipe_term + a_c)
    assert sec.vp_m3_per_bar == pytest.approx(expected_vp, abs=1e-3)
    assert sec.dp_dt_bar_per_c == pytest.approx(expected_dpdt, abs=1e-2)
    assert all(p.has_soil_probe and p.soil_probe_offset_cm == 30.0 for p in sec.probes)
    assert prof.water_sources[0].purpose == "discharge"


def test_geodesy_ignores_botas_sur_discipline_code():
    from section_engine.domain.geodesy import detect_turkey_location_from_text

    assert detect_turkey_location_from_text("BTE-NGTL-BLDN-SUR-PPL-DWG-0003.DWG") is None
    assert detect_turkey_location_from_text("BTE-DOSB-SUR-PPL-ALS-0001-2.dwg") is None
    hit = detect_turkey_location_from_text("Diyarbakır Sur Doğalgaz Hattı")
    assert hit is not None
    assert hit["province"] == "Diyarbakır"
    assert hit["district"] == "Sur"


def test_evaluate_existing_sections_manual_disjoint_and_validation():
    from section_engine.domain import ExistingSectionInput, evaluate_existing_sections

    # 1) Manual 6-value section must match direct evaluate_section identically
    manual_sec = ExistingSectionInput(
        section_no=1,
        name="Section 13",
        source_file="manuel",
        start_kp_m=31138.40,
        end_kp_m=33773.76,
        hs_m=2037.330,
        he_m=1941.930,
        hmax_m=2104.516,
        hmin_m=1941.930,
        manual_override=True,
    )
    pipe_spec = {
        "project_name": "Hizan Kontrol",
        "od_mm": 273.1,
        "default_wall_thickness_mm": 5.2,
        "smys_mpa": 290.0,
        "material_grade": "API 5L X42",
        "design_pressure_bar": 75.0,
        "default_location_class": 1,
    }
    policy = SectioningPolicy(water_temp_c=15.0)
    merged_prof, audit_plan = evaluate_existing_sections(pipe_spec, [manual_sec], policy)
    assert audit_plan.section_count == 1
    r = audit_plan.sections[0]
    assert r.section_name == "Section 13"
    assert r.start_elevation_m == pytest.approx(2037.330, abs=0.01)
    assert r.end_elevation_m == pytest.approx(1941.930, abs=0.01)
    assert r.max_elevation_m == pytest.approx(2104.516, abs=0.01)
    assert r.min_elevation_m == pytest.approx(1941.930, abs=0.01)

    direct_ref = evaluate_section(merged_prof, 31138.40, 33773.76, policy, section_no=1)
    assert r.p_min_bar == pytest.approx(direct_ref.p_min_bar, abs=1e-3)
    assert r.p_max_bar == pytest.approx(direct_ref.p_max_bar, abs=1e-3)
    assert r.p_start_bar == pytest.approx(direct_ref.p_start_bar, abs=1e-3)
    assert r.p_end_bar == pytest.approx(direct_ref.p_end_bar, abs=1e-3)
    assert r.volume_m3 == pytest.approx(direct_ref.volume_m3, abs=1e-2)
    assert r.smys_utilization_pct == pytest.approx(direct_ref.smys_utilization_pct, abs=1e-2)
    assert len(r.probes) == len(direct_ref.probes)

    # 2) Disjoint sections must NOT get cascade reuse credit, and Class 3 / excess SMYS flags infeasible
    disjoint_2 = ExistingSectionInput(
        section_no=2,
        name="Section 18 (Aşım)",
        start_kp_m=38000.0,
        end_kp_m=41000.0,
        hs_m=1700.0,
        he_m=1650.0,
        hmax_m=2100.0,
        hmin_m=1650.0,
        location_class=3,
        manual_override=True,
    )
    _, disjoint_plan = evaluate_existing_sections(pipe_spec, [manual_sec, disjoint_2], policy)
    assert disjoint_plan.section_count == 2
    assert disjoint_plan.cascade_reusable_m3 == pytest.approx(0.0)
    assert disjoint_plan.sections[1].governing_class == 3
    assert disjoint_plan.sections[1].min_test_factor == pytest.approx(1.5)
    assert disjoint_plan.sections[1].feasible is False
    assert disjoint_plan.feasible_all is False

    # 3) Invalid elevation/KP bounds raise clear ValueError
    with pytest.raises(ValueError, match="Hmax"):
        evaluate_existing_sections(
            pipe_spec,
            [manual_sec.model_copy(update={"hmax_m": 2000.0})],
            policy,
        )
    with pytest.raises(ValueError, match="Hmin"):
        evaluate_existing_sections(
            pipe_spec,
            [manual_sec.model_copy(update={"hmin_m": 2000.0})],
            policy,
        )
    with pytest.raises(ValueError, match="Bitiş KP"):
        evaluate_existing_sections(
            pipe_spec,
            [manual_sec.model_copy(update={"end_kp_m": 30000.0})],
            policy,
        )


def test_audit_regressions_format_kp_low_temp_single_wt_and_hmin_collision():
    from section_engine.domain.models import ExistingSectionInput, format_kp
    from section_engine.domain.optimizer import _synthesize_existing_section_points
    from section_engine.domain.physics import water_ab_coefficients

    # 1) format_kp boundary carry (no 0+1000)
    assert format_kp(999.996) == "1+000"
    assert format_kp(1999.995) == "2+000"

    # 2) Low-temperature B coefficient must be negative at 2 °C (water contraction below 4 °C)
    _, b_2c = water_ab_coefficients(2.0, 100.0)
    assert b_2c < 0.0

    # 3) Single partial WT segment & single partial Class zone trigger splits and has_multiple_wall_thicknesses
    prof = PipelineProfile(
        od_mm=406.4,
        default_wall_thickness_mm=6.4,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        default_location_class=1,
        points=[
            ElevationPoint(kp_m=0.0, ground_elev_m=100.0),
            ElevationPoint(kp_m=10000.0, ground_elev_m=100.0),
        ],
        wt_segments=[WallThicknessSegment(start_kp_m=4000.0, end_kp_m=5000.0, wall_thickness_mm=10.0)],
        class_zones=[LocationClassZone(start_kp_m=4000.0, end_kp_m=5000.0, location_class=3)],
    )
    assert prof.has_multiple_wall_thicknesses is True
    assert prof.distinct_wall_thicknesses == [6.4, 10.0]
    plan = optimize_sections(prof, SectioningPolicy(split_on_wt_change=True, split_on_class_change=True))
    assert 4000.0 in plan.split_kps and 5000.0 in plan.split_kps

    # 4) _synthesize_existing_section_points preserves Hmin when hmax_kp_m == hmin_kp_m == 65%
    sec_in = ExistingSectionInput(
        section_no=1,
        start_kp_m=0.0,
        end_kp_m=1000.0,
        hs_m=100.0,
        he_m=100.0,
        hmax_m=150.0,
        hmin_m=50.0,
        hmax_kp_m=650.0,
        hmin_kp_m=650.0,
    )
    pts = _synthesize_existing_section_points(sec_in)
    assert min(p.ground_elev_m for p in pts) == pytest.approx(50.0)
    assert max(p.ground_elev_m for p in pts) == pytest.approx(150.0)

    # 5) 3-decimal split under local_smys_check=True does not drop covering thick-WT segment
    local_prof = PipelineProfile(
        od_mm=406.4,
        default_wall_thickness_mm=6.4,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=[
            ElevationPoint(kp_m=0.0, ground_elev_m=500.0),
            ElevationPoint(kp_m=1000.006, ground_elev_m=500.0),
            ElevationPoint(kp_m=2000.0, ground_elev_m=900.0),
            ElevationPoint(kp_m=5000.0, ground_elev_m=1000.0),
        ],
        wt_segments=[
            WallThicknessSegment(start_kp_m=0.0, end_kp_m=2000.0, wall_thickness_mm=12.7),
            WallThicknessSegment(start_kp_m=2000.0, end_kp_m=5000.0, wall_thickness_mm=6.4),
        ],
    )
    res_local = evaluate_section(local_prof, 1000.006, 5000.0, SectioningPolicy(local_smys_check=True))
    assert res_local.within_pressure_limit is True

    # 6) Sparse steep Class 3 span refines into feasible sections
    steep_c3 = PipelineProfile(
        od_mm=406.4,
        default_wall_thickness_mm=6.4,
        smys_mpa=415.0,
        design_pressure_bar=82.0,
        default_location_class=3,
        points=[
            ElevationPoint(kp_m=0.0, ground_elev_m=0.0),
            ElevationPoint(kp_m=5000.0, ground_elev_m=1000.0),
        ],
    )
    steep_plan = optimize_sections(steep_c3, SectioningPolicy())
    assert steep_plan.feasible_all is True
    assert steep_plan.section_count >= 13






