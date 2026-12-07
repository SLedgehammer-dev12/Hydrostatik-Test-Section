from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator


FeatureType = Literal[
    "pig_station",
    "valve_station",
    "wet_stream",
    "dry_stream",
    "highway",
    "road",
    "railway",
    "hdd",
    "power_line",
    "telecom",
    "foreign_pipe",
    "special_crossing",
]


def format_kp(kp_m: float) -> str:
    """Format distance in meters to standard K+MMM.MM notation."""
    sign = "-" if kp_m < 0 else ""
    val = round(abs(float(kp_m)), 2)
    km = int(val // 1000.0)
    rem = val - km * 1000.0
    if abs(rem - round(rem)) < 1e-2:
        rem_int = int(round(rem))
        if rem_int >= 1000:
            km += rem_int // 1000
            rem_int %= 1000
        return f"{sign}{km}+{rem_int:03d}"
    return f"{sign}{km}+{rem:06.2f}"


class ElevationPoint(BaseModel):
    kp_m: float
    ground_elev_m: float
    pipe_elev_m: float | None = None
    plan_x_m: float | None = None
    plan_z_m: float | None = None
    source_file: str = ""
    confidence: float = 1.0

    def effective_elevation_m(self) -> float:
        return self.pipe_elev_m if self.pipe_elev_m is not None else self.ground_elev_m


class HorizontalCurve(BaseModel):
    some_no: str = ""
    kp_m: float
    to_kp_m: float | None = None
    tf_kp_m: float | None = None
    radius_m: float = 0.0
    angle_grad: float = 0.0
    tangent_m: float = 0.0
    arc_length_m: float = 0.0
    bisectrix_m: float = 0.0
    easting_m: float | None = None
    northing_m: float | None = None
    source_file: str = ""


class WallThicknessSegment(BaseModel):
    start_kp_m: float
    end_kp_m: float
    wall_thickness_mm: float = Field(..., gt=0)
    od_mm: float | None = Field(default=None, gt=0)
    smys_mpa: float | None = Field(default=None, gt=0)
    material_grade: str = ""
    confidence: float = 1.0

    @field_validator("end_kp_m")
    @classmethod
    def check_order(cls, v: float, info) -> float:
        start = info.data.get("start_kp_m")
        if start is not None and v < start:
            raise ValueError("end_kp_m must be >= start_kp_m")
        return v


class LocationClassZone(BaseModel):
    start_kp_m: float
    end_kp_m: float
    location_class: int = Field(default=1, ge=1, le=4)
    confidence: float = 1.0

    @field_validator("end_kp_m")
    @classmethod
    def check_order(cls, v: float, info) -> float:
        start = info.data.get("start_kp_m")
        if start is not None and v < start:
            raise ValueError("end_kp_m must be >= start_kp_m")
        return v


class SpecialFeature(BaseModel):
    kp_start_m: float
    kp_end_m: float
    feature_type: FeatureType = "special_crossing"
    name: str
    typical_ref: str = ""
    protection_type: str = ""
    crossing_length_m: float | None = None
    force_split: bool = False
    forbid_header: bool = True
    isolate_pretest: bool = False
    confidence: float = 1.0

    @field_validator("kp_end_m")
    @classmethod
    def check_order(cls, v: float, info) -> float:
        start = info.data.get("kp_start_m")
        if start is not None and v < start:
            raise ValueError("kp_end_m must be >= kp_start_m")
        return v


class WaterSourcePoint(BaseModel):
    kp_m: float
    name: str
    has_road_access: bool = True
    purpose: Literal["supply", "discharge", "both"] = "supply"
    notes: str = ""


class PipelineProfile(BaseModel):
    project_name: str = "Boru Hattı Projesi"
    od_mm: float = Field(default=406.4, gt=0)
    default_wall_thickness_mm: float = Field(default=6.4, gt=0)
    smys_mpa: float = Field(default=415.0, gt=0)
    material_grade: str = "API 5L PSL2 X60"
    design_pressure_bar: float = Field(default=75.0, gt=0)
    default_location_class: int = Field(default=1, ge=1, le=4)
    points: list[ElevationPoint] = Field(default_factory=list)
    wt_segments: list[WallThicknessSegment] = Field(default_factory=list)
    class_zones: list[LocationClassZone] = Field(default_factory=list)
    features: list[SpecialFeature] = Field(default_factory=list)
    water_sources: list[WaterSourcePoint] = Field(default_factory=list)
    horizontal_curves: list[HorizontalCurve] = Field(default_factory=list)
    source_files: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    confidence: float = 1.0

    @property
    def min_kp_m(self) -> float:
        return min(p.kp_m for p in self.points) if self.points else 0.0

    @property
    def max_kp_m(self) -> float:
        return max(p.kp_m for p in self.points) if self.points else 0.0

    @property
    def distinct_wall_thicknesses(self) -> list[float]:
        wts = {round(seg.wall_thickness_mm, 3) for seg in self.wt_segments}
        if not wts:
            return [round(self.default_wall_thickness_mm, 3)]
        if self.points and self.max_kp_m > self.min_kp_m + 1e-3:
            lo, hi = self.min_kp_m, self.max_kp_m
            intervals = sorted(
                (max(lo, s.start_kp_m), min(hi, s.end_kp_m))
                for s in self.wt_segments
                if s.end_kp_m > lo + 1e-6 and s.start_kp_m < hi - 1e-6
            )
            covered = 0.0
            if intervals:
                cur_a, cur_b = intervals[0]
                for a, b in intervals[1:]:
                    if a <= cur_b + 1e-2:
                        cur_b = max(cur_b, b)
                    else:
                        covered += max(cur_b - cur_a, 0.0)
                        cur_a, cur_b = a, b
                covered += max(cur_b - cur_a, 0.0)
            if covered < (hi - lo) - 1.0:
                wts.add(round(self.default_wall_thickness_mm, 3))
        return sorted(wts)

    @property
    def has_multiple_wall_thicknesses(self) -> bool:
        return len(self.distinct_wall_thicknesses) > 1


class SectioningPolicy(BaseModel):
    max_length_m: float = Field(default=20000.0, gt=0)
    max_volume_m3: float = Field(default=12500.0, gt=0)
    smys_limit_pct: float = Field(default=100.0, gt=0, le=100.0)
    pressure_margin_bar: float = Field(default=0.0, ge=0.0)
    water_temp_c: float = Field(default=15.0, ge=0.0, le=40.0)
    split_on_wt_change: bool = False
    split_on_class_change: bool = False
    split_at_stations: bool = True
    forbid_header_in_crossings: bool = True
    crossing_buffer_m: float = Field(default=25.0, ge=0.0)
    isolate_crossings_as_pretest: bool = False
    locked_split_kps: list[float] = Field(default_factory=list)
    water_source_preference_weight: float = Field(default=1.0, ge=0.0)
    local_smys_check: bool = False
    penalize_steep_headers: bool = True


class WtBreakdownItem(BaseModel):
    start_kp_m: float
    end_kp_m: float
    length_m: float
    wall_thickness_mm: float
    od_mm: float
    smys_mpa: float
    material_grade: str
    volume_m3: float
    p_100_smys_bar: float


class ProbeLocation(BaseModel):
    index: int
    kp_m: float
    kp_formatted: str
    distance_from_start_m: float
    role: str  # "start_offset", "intermediate", "end_offset"
    has_soil_probe: bool = True
    soil_probe_offset_cm: float = 30.0


class TestSectionResult(BaseModel):
    section_no: int
    section_name: str = ""
    label: str
    start_kp_m: float
    end_kp_m: float
    start_kp_formatted: str
    end_kp_formatted: str
    length_m: float
    volume_m3: float
    start_elevation_m: float
    end_elevation_m: float
    min_elevation_m: float
    min_elevation_kp_m: float
    max_elevation_m: float
    max_elevation_kp_m: float
    governing_class: int
    min_test_factor: float
    design_pressure_bar: float
    p_min_bar: float
    hydraulic_span_bar: float
    p_max_bar: float
    p_start_bar: float
    p_end_bar: float
    limiting_wt_mm: float
    limiting_od_mm: float
    limiting_smys_mpa: float
    limiting_p_100_smys_bar: float
    allowable_p_max_bar: float
    smys_utilization_pct: float
    within_length_limit: bool
    within_volume_limit: bool
    within_pressure_limit: bool
    feasible: bool
    infeasible_reasons: list[str] = Field(default_factory=list)
    wt_breakdown: list[WtBreakdownItem] = Field(default_factory=list)
    probes: list[ProbeLocation] = Field(default_factory=list)
    nearest_start_water_source: str | None = None
    nearest_end_water_source: str | None = None
    is_pretest_crossing: bool = False
    features_inside: list[str] = Field(default_factory=list)
    header_rating_bar: float = 0.0
    vp_m3_per_bar: float = 0.0
    dp_dt_bar_per_c: float = 0.0
    yield_volume_02pct_m3: float = 0.0
    fill_direction: str = ""
    air_vent_kps: list[float] = Field(default_factory=list)
    drain_kps: list[float] = Field(default_factory=list)
    infeasibility_causes: list[str] = Field(default_factory=list)


class SectioningPlanResult(BaseModel):
    project_name: str
    total_length_m: float
    total_volume_m3: float
    section_count: int
    feasible_all: bool
    split_kps: list[float]
    locked_split_kps: list[float]
    forbidden_intervals: list[tuple[float, float]] = Field(default_factory=list)
    sections: list[TestSectionResult]
    warnings: list[str] = Field(default_factory=list)
    policy: SectioningPolicy
    net_water_demand_m3: float = 0.0
    cascade_reusable_m3: float = 0.0


class ExistingSectionInput(BaseModel):
    section_no: int = 1
    name: str = ""
    source_file: str = "manuel"
    start_kp_m: float
    end_kp_m: float
    hs_m: float
    he_m: float
    hmax_m: float
    hmin_m: float
    hmax_kp_m: float | None = None
    hmin_kp_m: float | None = None
    location_class: int | None = Field(default=None, ge=1, le=4)
    wt_segments: list[WallThicknessSegment] = Field(default_factory=list)
    points: list[ElevationPoint] = Field(default_factory=list)
    features: list[SpecialFeature] = Field(default_factory=list)
    water_sources: list[WaterSourcePoint] = Field(default_factory=list)
    confidence: float = 1.0
    warnings: list[str] = Field(default_factory=list)
    manual_override: bool = False
