"""Pydantic v2 contracts for v5.0 Parametric 3D Product Families & Local FEM Pre-Check."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

FEM_MANDATORY_DISCLAIMER = (
    "INDICATIEF ONTWERP-VOORFILTER: Deze vereenvoudigde lineair-statische berekening dient "
    "uitsluitend voor vroege geometrie- en wanddiktecontrole. Het vervangt geen vermoeiings-, "
    "impact- of normcertificering (zoals TUV, JWL/VIA, CE of ASME)."
)


class FamilyId(str, Enum):
    PRECISION_FLANGE_HUB = "precision_flange_hub"
    MONOBLOCK_WHEEL = "monoblock_wheel"
    OPEN_IMPELLER = "open_impeller"
    INVOLUTE_GEAR_SPLINE = "involute_gear_spline"


class FlangeHubParams(BaseModel):
    part_name: str = "PrecisionFlange_A1"
    material: str = "AlMgSi1 (6082-T6)"
    outer_diameter_mm: float = Field(..., gt=30.0, le=600.0)
    flange_thickness_mm: float = Field(..., gt=4.0, le=120.0)
    hub_od_mm: float = Field(..., gt=15.0, le=400.0)
    total_height_mm: float = Field(..., gt=8.0, le=250.0)
    bore_diameter_mm: float = Field(..., gt=4.0, le=350.0)
    bore_iso_fit: Optional[str] = "H7"
    pilot_spigot_od_mm: Optional[float] = Field(default=None, gt=10.0)
    pilot_spigot_height_mm: float = Field(default=0.0, ge=0.0, le=30.0)
    pilot_iso_fit: Optional[str] = "g6"
    bolt_count: int = Field(default=6, ge=3, le=24)
    pcd_mm: float = Field(..., gt=20.0, le=560.0)
    bolt_hole_diam_mm: float = Field(..., gt=2.5, le=36.0)
    bolt_thread_spec: Optional[str] = None         # None = clearance hole, e.g. "M8" = tapped
    counterbore_diam_mm: Optional[float] = None
    counterbore_depth_mm: Optional[float] = None
    hub_root_fillet_mm: float = Field(default=3.0, ge=0.0, le=15.0)
    axial_load_n: float = Field(default=5000.0, ge=0.0)


class MonoblockWheelParams(BaseModel):
    part_name: str = "ForgedMonoblock_19x8_5J"
    material: str = "AlSi1MgMn (6061-T6)"
    construction: Literal["monoblock", "center_only"] = "monoblock"
    rim_diameter_inch: Literal[17, 18, 19, 20, 21, 22] = 19
    rim_width_j: float = Field(default=8.5, ge=7.0, le=12.0)
    offset_et_mm: float = Field(default=38.0, ge=-40.0, le=85.0)
    lug_count: int = Field(default=5, ge=4, le=8)
    pcd_mm: float = Field(default=112.0, ge=95.0, le=165.1)
    lug_hole_diam_mm: float = Field(default=15.0, ge=11.0, le=20.0)
    lug_seat: Literal["cone_60", "ball_r13", "ball_r14", "flat"] = "cone_60"
    centerbore_mm: float = Field(default=66.6, ge=50.0, le=115.0)
    centerbore_iso_fit: str = "H7"
    hub_od_mm: float = Field(default=152.0, ge=120.0, le=220.0)
    mounting_pad_thickness_mm: float = Field(default=28.0, ge=16.0, le=60.0)
    spoke_style: Literal["straight", "split_y", "concave_tapered"] = "straight"
    spoke_count: int = Field(default=10, ge=5, le=20)
    spoke_width_root_mm: float = Field(default=22.0, ge=10.0, le=60.0)
    spoke_width_tip_mm: float = Field(default=18.0, ge=8.0, le=55.0)
    spoke_thickness_mm: float = Field(default=18.0, ge=10.0, le=45.0)
    barrel_wall_mm: float = Field(default=5.5, ge=4.5, le=12.0)
    brake_caliper_clearance_radius_mm: float = Field(default=195.0, ge=140.0, le=250.0)
    max_wheel_load_kg: float = Field(default=750.0, ge=350.0, le=1500.0)


class OpenImpellerParams(BaseModel):
    part_name: str = "OpenImpeller_D160"
    material: str = "AlMgSi1 (6082-T6)"
    outer_diameter_mm: float = Field(..., gt=40.0, le=500.0)
    hub_diameter_mm: float = Field(..., gt=16.0, le=250.0)
    bore_diameter_mm: float = Field(..., gt=6.0, le=150.0)
    bore_iso_fit: str = "H7"
    backplate_thickness_mm: float = Field(default=6.0, ge=3.0, le=40.0)
    blade_height_mm: float = Field(default=22.0, ge=5.0, le=120.0)
    blade_count: int = Field(default=7, ge=3, le=24)
    blade_thickness_mm: float = Field(default=3.5, ge=1.5, le=20.0)
    blade_sweep_angle_deg: float = Field(default=25.0, ge=0.0, le=55.0)
    root_fillet_mm: float = Field(default=2.0, ge=0.5, le=10.0)
    keyway_width_mm: Optional[float] = Field(default=None, gt=1.5, le=32.0)
    keyway_depth_mm: Optional[float] = Field(default=None, gt=0.8, le=15.0)
    operating_rpm: float = Field(default=6000.0, gt=0.0, le=60000.0)


class InvoluteGearSplineParams(BaseModel):
    """v6.0c Layer-3 deterministic product family: exact B-spline involute spur gears & DIN 5480 splines."""

    part_name: str = "SpurGear_m2_z24"
    material: str = "42CrMo4"
    kind: Literal["spur_gear", "din5480_external_spline"] = "spur_gear"
    module_mm: float = Field(default=2.0, ge=0.5, le=12.0)
    teeth_count: int = Field(default=24, ge=8, le=120)
    pressure_angle_deg: float = Field(default=20.0, ge=14.5, le=37.5)
    profile_shift_x: float = Field(default=0.0, ge=-0.5, le=0.8)
    face_width_mm: float = Field(default=20.0, ge=3.0, le=200.0)
    bore_diameter_mm: float = Field(default=16.0, ge=0.0, le=300.0)
    bore_iso_fit: Optional[str] = "H7"
    hub_od_mm: float = Field(default=0.0, ge=0.0, le=400.0)
    hub_extension_mm: float = Field(default=0.0, ge=0.0, le=100.0)
    keyway_width_mm: Optional[float] = Field(default=None, gt=1.5, le=32.0)
    keyway_depth_mm: Optional[float] = Field(default=None, gt=0.8, le=15.0)
    torque_nm: float = Field(default=80.0, ge=0.0, le=50000.0)


class InvariantViolation(BaseModel):
    code: str
    severity: Literal["WARNING", "ERROR"]
    field: str
    message: str
    suggested_fix: Optional[str] = None


class InvariantCheckResult(BaseModel):
    family_id: FamilyId
    is_valid: bool
    violations: list[InvariantViolation] = Field(default_factory=list)
    derived_dimensions: dict[str, float] = Field(default_factory=dict)


class FamilyIntakeResult(BaseModel):
    family_id: FamilyId
    extracted_params: dict[str, Any]
    missing_params: list[str] = Field(default_factory=list)
    applied_defaults: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(..., ge=0.0, le=1.0)
    notes: list[str] = Field(default_factory=list)


class FamilyBuildResult(BaseModel):
    build_id: str
    job_id: str
    family_id: FamilyId
    step_filename: str
    glb_filename: Optional[str] = None
    volume_mm3: float
    bbox_mm: tuple[float, float, float]
    recommended_route: str
    warnings: list[str] = Field(default_factory=list)


class FemLoadCase(BaseModel):
    name: str
    description: str
    applied_force_n: Optional[float] = None
    rotational_rpm: Optional[float] = None
    dynamic_load_factor: float = Field(default=1.0, ge=1.0, le=5.0)


class FemPrecheckReport(BaseModel):
    job_id: str
    family_id: Optional[FamilyId] = None
    method: Literal["calculix_fem", "analytical_precheck"]
    material: str
    load_case: FemLoadCase
    max_von_mises_mpa: float = Field(..., ge=0.0)
    yield_strength_mpa: float = Field(..., gt=0.0)
    min_safety_factor: float = Field(..., ge=0.0)
    required_safety_factor: float = Field(..., gt=0.0)
    max_displacement_mm: float = Field(..., ge=0.0)
    verdict: Literal["PASS", "WARN", "FAIL"]
    stress_glb_filename: Optional[str] = None
    recommendations: list[str] = Field(default_factory=list)
    disclaimer: str = FEM_MANDATORY_DISCLAIMER
