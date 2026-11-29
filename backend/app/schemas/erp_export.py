"""Pydantic schemas for watch-folder, webhooks, and ERP work-order export (SPEC_V3_0 §4 & §5)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


WebhookEventType = Literal[
    "job.created",
    "job.ready",
    "job.approved",
    "nc.generated",
    "qc.passed",
    "qc.failed",
    "quote.calculated",
    "webhook.test",
]


class WebhookConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1)
    name: str = ""
    url: str = Field(min_length=1)
    secret: str = ""
    events: list[str] = Field(default_factory=lambda: ["job.ready", "job.approved", "qc.passed", "qc.failed"])
    enabled: bool = True


class WebhookConfigFile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = "1.0"
    webhooks: list[WebhookConfig] = Field(default_factory=list)


class WebhookTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    webhook_id: str | None = None
    url: str | None = None
    secret: str = ""


class WebhookDeliveryRecord(BaseModel):
    id: str
    webhook_id: str
    event_type: str
    payload: dict[str, Any]
    status: Literal["PENDING", "DELIVERED", "FAILED"]
    attempts: int
    last_http_status: int | None = None
    last_error: str | None = None
    next_retry_at: str | None = None
    created_at: str


class IngestedFileRecord(BaseModel):
    sha256: str
    original_filename: str
    source_path: str
    job_id: str | None = None
    status: Literal["PROCESSED", "DUPLICATE", "FAILED"]
    error_message: str | None = None
    ingested_at: str


class WatchfolderStatus(BaseModel):
    enabled: bool
    running: bool
    inbox_dir: str
    incoming_count: int
    processing_count: int
    processed_count: int
    failed_count: int
    recent_files: list[IngestedFileRecord] = Field(default_factory=list)


class ERPBlankSize(BaseModel):
    x_mm: float
    y_mm: float
    z_mm: float
    profile_label: str | None = None
    raw_mass_kg: float | None = None
    part_mass_kg: float | None = None


class ERPOperationRow(BaseModel):
    setup_index: int
    workholding: str
    clamping: str
    faces: list[str] = Field(default_factory=list)
    feature_ids: list[str] = Field(default_factory=list)


class ERPToolRow(BaseModel):
    tool_id: str
    tool_name: str
    tool_type: str
    diameter_mm: float
    flute_length_mm: float


class ERPWorkOrderPayload(BaseModel):
    schema_version: str = "3.0"
    exported_at: str
    job_id: str
    version: int
    batch_id: str | None = None
    customer: str | None = None
    order_ref: str | None = None
    part_number: str | None = None
    part_name: str
    revision: str | None = None
    status: str
    verified_at: float | None = None
    material: str | None = None
    material_group: str | None = None
    general_tolerance: str | None = None
    finished_bbox_mm: tuple[float, float, float]
    raw_blank: ERPBlankSize
    setups_3axis: int = 1
    setups_5axis_3plus2: int = 1
    softjaws_recommended: bool = False
    estimated_setup_min: float | None = None
    estimated_cycle_min: float | None = None
    estimated_material_cost: float | None = None
    estimated_unit_price_qty1: float | None = None
    currency: str = "EUR"
    qc_status: str = "NOT_STARTED"
    qc_latest_session_id: str | None = None
    dfm_passed: bool | None = None
    dfm_errors: int = 0
    dfm_warnings: int = 0
    operations: list[ERPOperationRow] = Field(default_factory=list)
    tools: list[ERPToolRow] = Field(default_factory=list)
    artifacts: dict[str, str] = Field(default_factory=dict)
