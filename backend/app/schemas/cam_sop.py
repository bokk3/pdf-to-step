"""Pydantic v2 contracts for v5.5 Standardized 7-Step CAM SOP Engine."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class SOPStepNumber(int, Enum):
    FACE_MILL = 1
    OUTER_PERIMETER_ROUGH = 2
    OUTER_PERIMETER_FINISH = 3
    CONTOURS_ROUGH_FINISH = 4
    POCKETS_ROUGH_FINISH = 5
    HOLE_SEQUENCE = 6
    CHAMFER_ALL = 7


class FaceMillStepConfig(BaseModel):
    enabled: bool = True
    z_start_mm: float = Field(default=1.0, ge=0.0)
    z_end_mm: float = 0.0
    direction: Literal["one_way_climb", "one_way_conventional"] = "one_way_climb"
    max_stepdown_mm: float = Field(default=1.0, gt=0.0)
    stepover_ratio: float = Field(default=0.70, gt=0.1, le=0.95)
    overtravel_mm: float = Field(default=5.0, ge=0.0)


class OuterPerimeterRoughConfig(BaseModel):
    enabled: bool = True
    radial_stock_mm: float = Field(default=0.2, ge=0.0, le=2.0)
    axial_stock_mm: float = Field(default=0.0, ge=0.0, le=1.0)
    clamp_safety_margin_mm: float = Field(default=2.0, ge=0.5)
    feed_factor: float = Field(default=1.0, gt=0.1, le=1.5)
    stepdown_d_ratio: float = Field(default=0.6, gt=0.1, le=2.0)
    lead_in_arc_mm: float = Field(default=4.0, ge=0.5)


class OuterPerimeterFinishConfig(BaseModel):
    enabled: bool = True
    radial_stock_mm: float = Field(default=0.0, ge=0.0, le=0.5)
    axial_stock_mm: float = Field(default=0.0, ge=0.0, le=0.5)
    feed_factor: float = Field(default=0.65, gt=0.1, lt=1.0)
    rpm_factor: float = Field(default=1.05, ge=0.5, le=1.3)
    cutter_comp: Literal["wear", "in_control", "computer"] = "wear"
    spring_pass: bool = False
    lead_in_arc_mm: float = Field(default=3.0, ge=0.5)


class ContoursStepConfig(BaseModel):
    enabled: bool = True
    rough_stock_mm: float = Field(default=0.2, ge=0.0, le=2.0)
    finish_stock_mm: float = Field(default=0.0, ge=0.0, le=0.5)
    rough_feed_factor: float = Field(default=1.0, gt=0.1, le=1.5)
    finish_feed_factor: float = Field(default=0.65, gt=0.1, lt=1.0)
    cutter_comp: Literal["wear", "in_control", "computer"] = "wear"
    full_depth_finish_max_d_ratio: float = Field(default=2.5, gt=0.5, le=5.0)


class PocketsStepConfig(BaseModel):
    enabled: bool = True
    rough_strategy: Literal["adaptive", "pocket_offset"] = "adaptive"
    rough_radial_stock_mm: float = Field(default=0.2, ge=0.0, le=2.0)
    rough_axial_stock_mm: float = Field(default=0.15, ge=0.0, le=1.0)
    entry_mode: Literal["helical_ramp", "ramp"] = "helical_ramp"
    optimal_load_d_ratio: float = Field(default=0.22, gt=0.05, le=0.6)
    finish_feed_factor: float = Field(default=0.65, gt=0.1, lt=1.0)
    max_finish_cutter_corner_ratio: float = Field(default=1.6, gt=1.0, lt=2.0)


class HoleSequenceStepConfig(BaseModel):
    enabled: bool = True
    spot_drill_all: bool = True
    spot_depth_mm: float = Field(default=1.8, gt=0.2, le=6.0)
    spot_chamfer_for_taps: bool = True
    peck_depth_ratio: float = Field(default=3.0, gt=1.0, le=8.0)
    ream_stock_allowance_mm: float = Field(default=0.2, gt=0.05, le=0.5)
    enable_reaming: bool = True
    enable_tapping: bool = True


class ChamferAllStepConfig(BaseModel):
    enabled: bool = True
    default_chamfer_mm: float = Field(default=0.4, gt=0.05, le=5.0)
    tip_offset_mm: float = Field(default=1.5, ge=1.2, le=5.0)
    wall_clearance_mm: float = Field(default=0.5, ge=0.2, le=3.0)
    feed_factor: float = Field(default=0.80, gt=0.1, le=1.2)
    skip_existing_fillets: bool = True


class SOPStepsBundle(BaseModel):
    face_mill: FaceMillStepConfig = Field(default_factory=FaceMillStepConfig)
    outer_perimeter_rough: OuterPerimeterRoughConfig = Field(default_factory=OuterPerimeterRoughConfig)
    outer_perimeter_finish: OuterPerimeterFinishConfig = Field(default_factory=OuterPerimeterFinishConfig)
    contours_rough_finish: ContoursStepConfig = Field(default_factory=ContoursStepConfig)
    pockets_rough_finish: PocketsStepConfig = Field(default_factory=PocketsStepConfig)
    hole_sequence: HoleSequenceStepConfig = Field(default_factory=HoleSequenceStepConfig)
    chamfer_all: ChamferAllStepConfig = Field(default_factory=ChamferAllStepConfig)


class SOPRecipe(BaseModel):
    schema_version: str = "1.0"
    sop_id: str
    name: str
    material_group: Literal["aluminum", "steel", "stainless", "plastic"] = "aluminum"
    description: str = ""
    default_clamp_bite_mm: float = Field(default=4.0, ge=0.0, le=30.0)
    steps: SOPStepsBundle = Field(default_factory=SOPStepsBundle)


class SOPOperation(BaseModel):
    """Single backend-agnostic deterministic operation inside the 7-step SOP."""
    op_index: int = Field(..., ge=1)
    sop_step: int = Field(..., ge=1, le=7)
    sub_phase: Literal[
        "face_one_way",
        "perimeter_rough",
        "perimeter_finish",
        "contour_rough",
        "contour_finish",
        "pocket_rough",
        "pocket_finish",
        "hole_spot",
        "hole_drill",
        "hole_peck_drill",
        "hole_ream",
        "hole_countersink",
        "hole_tap",
        "chamfer_all",
    ]
    op_name: str                           # e.g. "01_Vlakken_Z1_Z0", "02_Omtrek_Ruw_0p2"
    feature_ids: list[str] = Field(default_factory=list)
    tool_number: int
    tool_id: str
    tool_type: str
    tool_diameter_mm: float
    is_placeholder_tool: bool = False
    rpm: int
    feed_mm_min: float
    plunge_feed_mm_min: float
    z_top_mm: float
    z_bottom_mm: float
    stepdown_mm: float
    radial_stock_mm: float = 0.0
    axial_stock_mm: float = 0.0
    params: dict[str, Any] = Field(default_factory=dict)


class SOPExecutionPlan(BaseModel):
    job_id: str
    part_name: str
    material: str
    sop_id: str
    setup_index: int = 1
    clamp_bite_mm: float = 4.0
    max_safe_perimeter_z_mm: float
    operations: list[SOPOperation] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    skipped_steps: list[str] = Field(default_factory=list)
