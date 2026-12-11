"""Pydantic v2 contracts for v6.5 Closed-Loop Shopfloor Optimization (QC & Cycle-Time Calibration)."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class CycleTimeLogCreate(BaseModel):
    job_id: str = Field(..., min_length=1)
    cam_task_id: Optional[str] = None
    setup_index: int = Field(default=1, ge=1)
    machine_class: Literal["lathe_2ax", "mill_3ax", "mill_5ax", "turnmill_cy"] = "mill_3ax"
    material_group: Literal["aluminum", "steel", "stainless", "plastic", "brass_copper"] = "aluminum"
    estimated_cycle_sec: float = Field(..., gt=0)
    actual_cycle_sec: float = Field(..., gt=0)
    actual_setup_min: Optional[float] = Field(default=None, ge=0)
    notes: str = ""


class CycleTimeLogRecord(BaseModel):
    id: str
    job_id: str
    job_filename: Optional[str] = None
    cam_task_id: Optional[str] = None
    setup_index: int
    machine_class: str
    material_group: str
    estimated_cycle_sec: float
    actual_cycle_sec: float
    actual_setup_min: Optional[float] = None
    ratio: float
    error_pct: float
    operator: str
    notes: str
    recorded_at: str


class CycleGroupStat(BaseModel):
    machine_class: str
    material_group: str
    sample_count: int
    mean_ratio: float
    median_ratio: float
    mean_error_pct: float
    avg_estimated_min: float
    avg_actual_min: float
    avg_setup_min: Optional[float] = None


class QCDriftStat(BaseModel):
    material_group: str
    feature_category: Literal["hole_fit", "pocket_wall", "outer_contour", "depth_z"]
    label: str
    sample_count: int
    mean_bias_um: float
    std_um: float
    cpk: Optional[float] = None
    pass_rate: float


class CalibrationProposal(BaseModel):
    proposal_id: str
    category: Literal["quoting_buffer", "quoting_machinability", "quoting_setup", "sop_finish", "sop_ream"]
    severity: Literal["info", "recommended", "high"]
    title: str
    target_kind: Literal["quoting_v2", "sop_recipe"]
    target_id: str
    parameter_path: str
    current_value: Any
    proposed_value: Any
    unit: str = ""
    sample_count: int
    rationale: str


class CalibrationApplyRequest(BaseModel):
    proposal_id: str
    target_kind: Literal["quoting_v2", "sop_recipe"]
    target_id: str
    parameter_path: str
    new_value: Any
    sample_count: int = 0
    rationale: str = ""


class CalibrationAuditRecord(BaseModel):
    id: str
    proposal_id: str
    target_kind: str
    target_id: str
    parameter_path: str
    old_value: Any
    new_value: Any
    sample_count: int
    rationale: str
    applied_by: str
    applied_at: str


class CalibrationSummary(BaseModel):
    days: int
    cycle_log_count: int
    overall_cycle_error_pct: Optional[float] = None
    current_shopfloor_buffer: float
    qc_measurement_count: int
    overall_qc_pass_rate: Optional[float] = None
    proposal_count: int
    applied_count: int


class CalibrationDashboard(BaseModel):
    summary: CalibrationSummary
    cycle_stats: list[CycleGroupStat] = Field(default_factory=list)
    qc_drift: list[QCDriftStat] = Field(default_factory=list)
    proposals: list[CalibrationProposal] = Field(default_factory=list)
    recent_cycle_logs: list[CycleTimeLogRecord] = Field(default_factory=list)
    audit_log: list[CalibrationAuditRecord] = Field(default_factory=list)
