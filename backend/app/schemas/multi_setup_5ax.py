"""Pydantic v2 contracts for v4.8 5-Axis Accessibility, Multi-Setup Fusion Handoff,
Holder Collision Reporting & Multi-Machine Quoting Engine v2.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class MachineClass(str, Enum):
    LATHE_2AX = "lathe_2ax"
    MILL_3AX = "mill_3ax"
    MILL_5AX = "mill_5ax"
    TURNMILL_CY = "turnmill_cy"


class RecommendedMachineRoute(str, Enum):
    THREE_AXIS = "3_axis"
    THREE_PLUS_TWO = "3plus2_5axis"
    FIVE_AXIS_SIMULTANEOUS = "5axis_simultaneous"
    LATHE_PLUS_3AX = "lathe_plus_3axis"
    LATHE_PLUS_5AX = "lathe_plus_5axis"


class KinematicConfig(BaseModel):
    """5-axis trunnion / head-table kinematic tilt limits."""
    profile_id: str = "hh_tnc640_5ax"
    a_min_deg: float = -110.0
    a_max_deg: float = 110.0
    c_continuous: bool = True
    angle_cluster_deg: float = Field(default=12.0, gt=0.0, le=45.0)
    max_accessible_dot_angle_deg: float = Field(default=75.0, gt=0.0, lt=90.0)


class IndexedOrientation(BaseModel):
    orientation_id: str
    label: str                             # e.g. "TOP (+Z)", "TILT A+45 C+0"
    approach_vector: tuple[float, float, float]
    a_deg: float
    c_deg: float
    spa_deg: float                         # Heidenhain PLANE SPATIAL A
    spb_deg: float                         # Heidenhain PLANE SPATIAL B
    spc_deg: float                         # Heidenhain PLANE SPATIAL C
    within_machine_limits: bool = True
    requires_reclamp_setup: bool = False
    covered_face_indices: list[int] = Field(default_factory=list)
    covered_area_mm2: float = 0.0


class AccessibilityReport(BaseModel):
    job_id: str
    kinematic_profile_id: str
    recommended_route: RecommendedMachineRoute
    setup_count_3ax: int = Field(..., ge=1)
    setup_count_5ax: int = Field(..., ge=1)
    requires_5ax_simultaneous: bool = False
    rotational_hint: bool = False
    orientations: list[IndexedOrientation] = Field(default_factory=list)
    simultaneous_5ax_face_indices: list[int] = Field(default_factory=list)
    unreachable_face_indices: list[int] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class LinkedSetupSpec(BaseModel):
    setup_index: int = Field(..., ge=1)
    name: str
    process: Literal["turning", "milling_3ax", "milling_3plus2", "milling_5ax"]
    machine_class: MachineClass
    stock_from_preceding_setup: bool = False
    fixture_artifact: Optional[str] = None      # e.g. "softjaws.step" or "chuck_3jaw"
    fusion_template_name: Optional[str] = None
    indexed_orientations: list[IndexedOrientation] = Field(default_factory=list)
    estimated_tool_count: int = Field(default=4, ge=1)
    stock_removal_share: float = Field(default=1.0, gt=0.0, le=1.0)
    complexity_mode: Literal["prismatic_2_5d", "indexed_3plus2", "simultaneous_5ax"] = "prismatic_2_5d"


class MultiSetupPlan(BaseModel):
    job_id: str
    part_name: str
    material: str
    setups: list[LinkedSetupSpec] = Field(..., min_length=1)
    requires_cam_human_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)


class HolderCollisionFinding(BaseModel):
    setup_index: int
    operation_name: str
    severity: Literal["WARNING", "ERROR"]
    kind: Literal["holder_collision", "shaft_rub", "excessive_stickout", "toolpath_error"]
    tool_number: Optional[int] = None
    tool_diameter_mm: Optional[float] = None
    stickout_mm: Optional[float] = None
    ld_ratio: Optional[float] = None
    message: str


class HandoffChecklistItem(BaseModel):
    item_id: str
    severity: Literal["INFO", "WARNING", "ERROR"]
    category: Literal["fixture", "collision", "simultaneous_5ax", "thin_wall", "simulation"]
    description: str
    checked: bool = False


class MultiSetupHandoffStatus(BaseModel):
    handoff_id: str
    job_id: str
    status: Literal["PLANNED", "RUNNING", "READY_FOR_CAM_REVIEW", "APPROVED", "FAILED"]
    can_auto_release_nc: bool = False
    f3d_filename: Optional[str] = None
    collisions: list[HolderCollisionFinding] = Field(default_factory=list)
    checklist: list[HandoffChecklistItem] = Field(default_factory=list)
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None


class SetupQuoteInput(BaseModel):
    setup_index: int = Field(..., ge=1)
    name: str
    machine_class: MachineClass
    removed_volume_cm3: float = Field(..., ge=0.0)
    finished_surface_cm2: float = Field(..., ge=0.0)
    tool_count: int = Field(default=4, ge=1)
    complexity_mode: Literal["prismatic_2_5d", "indexed_3plus2", "simultaneous_5ax"] = "prismatic_2_5d"
    cam_verified_cycle_sec: Optional[float] = Field(default=None, gt=0.0)


class MultiMachineQuoteRequest(BaseModel):
    job_id: str
    material: str
    raw_stock_volume_cm3: float = Field(..., gt=0.0)
    finished_part_volume_cm3: float = Field(..., gt=0.0)
    critical_qc_features: int = Field(default=3, ge=0)
    setups: list[SetupQuoteInput] = Field(..., min_length=1)
    quantity_breaks: Optional[list[int]] = None
    process_attributes: list[dict[str, Any]] = Field(default_factory=list)


class SecondaryProcessCostLine(BaseModel):
    """v6.0a Layer-0 secondary workshop process (grinding, heat treatment, EDM, anodizing, engraving)."""
    id: str
    process: str
    label: str
    target: str
    one_time_cost_eur: float
    recurring_cost_per_part_eur: float
    lead_hours: float = 0.0
    note: str = ""


class SetupCostLine(BaseModel):
    setup_index: int
    name: str
    machine_class: MachineClass
    hourly_rate_eur: float
    setup_minutes: float
    programming_minutes: float
    cycle_minutes_per_part: float
    cycle_time_source: Literal["mrr_estimated", "cam_verified"]
    one_time_cost_eur: float
    recurring_cost_per_part_eur: float


class QuantityBreakPrice(BaseModel):
    quantity: int
    unit_price_eur: float
    total_price_eur: float
    lead_hours_total: float


class MultiMachineQuoteResult(BaseModel):
    job_id: str
    material: str
    matched_material_key: str
    source: Literal["mrr_estimated", "cam_verified"]
    currency: str = "EUR"
    raw_weight_kg: float
    finished_weight_kg: float
    chip_weight_kg: float
    material_cost_per_part_eur: float
    qc_cost_per_part_eur: float
    total_one_time_setup_prog_eur: float
    total_cycle_minutes_per_part: float
    secondary_process_cost_per_part_eur: float = 0.0
    setup_lines: list[SetupCostLine] = Field(default_factory=list)
    secondary_processes: list[SecondaryProcessCostLine] = Field(default_factory=list)
    quantity_breaks: list[QuantityBreakPrice] = Field(default_factory=list)
