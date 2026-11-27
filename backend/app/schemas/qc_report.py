"""Pydantic schemas for EN ISO 286 QC inspection plans, live sessions & reports (SPEC_V3_0 §3)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


QCCheckType = Literal["dimension", "thread_gauge", "visual"]
QCItemStatus = Literal["PENDING", "PASS", "FAIL", "WAIVED"]
QCSessionStatus = Literal["IN_PROGRESS", "PASSED", "FAILED"]


class ISO286LookupResponse(BaseModel):
    nominal_mm: float
    fit_class: str
    kind: Literal["hole", "shaft"]
    upper_dev_um: float
    lower_dev_um: float
    max_mm: float
    min_mm: float
    tolerance_width_um: float
    mean_mm: float


class QCSpecItem(BaseModel):
    balloon_id: str = Field(description="QC-01, QC-02, ...")
    feature_id: str | None = None
    label: str
    check_type: QCCheckType = "dimension"
    nominal_mm: float | None = None
    tolerance_class: str | None = None
    upper_dev_um: float | None = None
    lower_dev_um: float | None = None
    min_mm: float | None = None
    max_mm: float | None = None
    suggested_instrument: str
    quantity: int = 1
    face: str | None = None
    critical: bool = False
    notes: str | None = None


class QCInspectionPlan(BaseModel):
    job_id: str
    version: int
    part_name: str
    part_number: str | None = None
    revision: str | None = None
    material: str | None = None
    general_tolerance: str = "ISO 2768-mK"
    items: list[QCSpecItem] = Field(default_factory=list)


class QCSessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str | None = None
    serial_number: str = Field(min_length=1, max_length=64)
    notes: str | None = None


class QCMeasurementInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    balloon_id: str = Field(min_length=1)
    measured_mm: float | None = None
    bool_result: bool | None = None
    instrument: str | None = None
    waived: bool = False


class QCMeasurementsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    measurements: list[QCMeasurementInput] = Field(min_length=1)
    notes: str | None = None


class QCMeasurementRecord(BaseModel):
    id: str
    session_id: str
    balloon_id: str
    feature_id: str | None = None
    label: str | None = None
    check_type: QCCheckType = "dimension"
    nominal_mm: float | None = None
    tolerance_class: str | None = None
    min_mm: float | None = None
    max_mm: float | None = None
    measured_mm: float | None = None
    deviation_um: float | None = None
    bool_result: bool | None = None
    instrument: str | None = None
    status: QCItemStatus
    recorded_at: str


class QCSessionSummary(BaseModel):
    id: str
    job_id: str
    batch_id: str | None = None
    serial_number: str
    inspector: str
    overall_status: QCSessionStatus
    notes: str | None = None
    created_at: str
    completed_at: str | None = None
    passed_count: int = 0
    failed_count: int = 0
    total_items: int = 0
    report_pdf_url: str


class QCSessionDetail(QCSessionSummary):
    plan: QCInspectionPlan
    measurements: list[QCMeasurementRecord] = Field(default_factory=list)
