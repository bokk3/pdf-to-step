"""Vendor-agnostic Pydantic contracts for Additive Manufacturing (FDM 3D Printing)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ManufacturingMode = Literal["cnc", "fdm_print"]
MeshResolution = Literal["draft", "standard", "fine"]
SupportMode = Literal["none", "buildplate", "everywhere"]
PrinterNetworkProtocol = Literal["none", "moonraker", "octoprint", "prusalink"]
SlicerTier = Literal["estimator", "orcaslicer_cli", "prusaslicer_cli", "cura_cli"]


class PrinterProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    manufacturer: str = "Generic"
    kinematics: Literal["corexy", "bedslinger", "delta", "other"] = "corexy"
    bed_x_mm: float = Field(..., gt=20, le=2000)
    bed_y_mm: float = Field(..., gt=20, le=2000)
    bed_z_mm: float = Field(..., gt=20, le=2000)
    nozzle_mm: float = Field(0.4, gt=0.1, le=2.0)
    supported_nozzles_mm: list[float] = Field(default_factory=lambda: [0.25, 0.4, 0.6, 0.8])
    enclosed: bool = False
    input_shaper: bool = True
    max_nozzle_c: int = Field(290, ge=180, le=500)
    max_bed_c: int = Field(110, ge=0, le=200)
    hourly_rate_eur: float = Field(2.2, ge=0.0, le=200.0)
    speed_factor: float = Field(1.0, gt=0.2, le=5.0)
    setup_minutes: float = Field(5.0, ge=0.0, le=120.0)
    slicer_profile: str = ""
    gcode_flavor: Literal["gcode", "bgcode"] = "gcode"
    # Universal open network printer connector (Moonraker/Klipper, OctoPrint, or PrusaLink)
    network_protocol: PrinterNetworkProtocol = "none"
    network_url: str = ""
    network_api_key_env: str = ""
    # Backward-compatible legacy aliases
    prusaslicer_profile: str = ""
    prusalink_url: str = ""
    prusalink_api_key_env: str = ""

    @model_validator(mode="after")
    def _sync_legacy_fields(self) -> "PrinterProfile":
        if not self.slicer_profile and self.prusaslicer_profile:
            self.slicer_profile = self.prusaslicer_profile
        if not self.network_url and self.prusalink_url:
            self.network_url = self.prusalink_url
            if self.network_protocol == "none":
                self.network_protocol = "prusalink"
        if not self.network_api_key_env and self.prusalink_api_key_env:
            self.network_api_key_env = self.prusalink_api_key_env
        if self.network_url and self.network_protocol == "prusalink":
            self.prusalink_url = self.network_url
            self.prusalink_api_key_env = self.network_api_key_env
        return self


class PrinterLibrary(BaseModel):
    schema_version: str = "1.0"
    profiles: list[PrinterProfile] = Field(default_factory=list)


class FilamentProfile(BaseModel):
    id: str
    name: str
    polymer: str
    density_g_cm3: float = Field(..., gt=0.5, le=5.0)
    cost_eur_kg: float = Field(..., ge=0.0, le=1000.0)
    nozzle_temp_c: int = Field(215, ge=150, le=450)
    bed_temp_c: int = Field(60, ge=0, le=180)
    requires_enclosure: bool = False
    shrinkage_pct: float = Field(0.25, ge=0.0, le=5.0)
    max_overhang_deg: float = Field(45.0, ge=20.0, le=75.0)
    note: str = ""


class FilamentLibrary(BaseModel):
    schema_version: str = "1.0"
    filaments: list[FilamentProfile] = Field(default_factory=list)


class PrintSettings(BaseModel):
    printer_id: str = ""  # empty = first configured printer in printers.json
    filament_id: str = ""  # empty = first configured filament in filaments.json
    nozzle_mm: float = Field(0.4, gt=0.1, le=2.0)
    layer_height_mm: float = Field(0.2, ge=0.05, le=1.0)
    perimeters: int = Field(3, ge=1, le=12)
    infill_pct: int = Field(20, ge=0, le=100)
    supports: SupportMode = "buildplate"
    brim_mm: float = Field(0.0, ge=0.0, le=30.0)
    resolution: MeshResolution = "standard"
    rotation_xyz_deg: tuple[float, float, float] = (0.0, 0.0, 0.0)


class PrintDfmIssue(BaseModel):
    severity: Literal["error", "warning", "info"]
    code: str
    title: str
    detail: str
    metric_value: float | None = None
    recommendation: str = ""


class OrientationCandidate(BaseModel):
    id: str
    label: str
    rotation_xyz_deg: tuple[float, float, float]
    bbox_mm: tuple[float, float, float]
    bed_contact_cm2: float
    overhang_area_cm2: float
    overhang_pct: float
    height_mm: float
    fits_bed: bool
    score: float


class MeshStats(BaseModel):
    triangles: int
    vertices: int
    watertight: bool
    is_volume: bool
    volume_cm3: float
    surface_area_cm2: float
    bbox_mm: tuple[float, float, float]
    open_boundary_edges: int = 0


class PrintAnalysisReport(BaseModel):
    job_id: str
    printer_id: str
    filament_id: str
    rotation_xyz_deg: tuple[float, float, float]
    mesh: MeshStats
    fits_bed: bool
    bed_contact_cm2: float
    overhang_area_cm2: float
    overhang_pct: float
    overhang_threshold_deg: float
    min_wall_mm_est: float | None = None
    recommended_supports: SupportMode
    recommended_brim_mm: float
    passed: bool
    errors: int
    warnings: int
    issues: list[PrintDfmIssue] = Field(default_factory=list)
    orientations: list[OrientationCandidate] = Field(default_factory=list)
    overhang_glb_url: str | None = None


class PrintExportResponse(BaseModel):
    job_id: str
    resolution: MeshResolution
    rotation_xyz_deg: tuple[float, float, float]
    triangles: int
    stl_url: str
    threemf_url: str
    stl_bytes: int
    threemf_bytes: int


class PrintSliceResult(BaseModel):
    run_id: str
    job_id: str
    printer_id: str
    filament_id: str
    tier: SlicerTier
    status: Literal["COMPLETED", "FAILED"]
    estimated_time_min: float
    part_grams: float
    support_grams: float
    total_grams: float
    filament_meters: float
    estimated_cost_eur: float
    layer_count: int
    output_files: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    settings: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""


class PrintQuantityBreak(BaseModel):
    quantity: int
    parts_per_plate: int
    plates_needed: int
    unit_cost_eur: float
    total_cost_eur: float
    total_time_min: float


class CncComparisonSummary(BaseModel):
    available: bool
    cnc_machine_label: str | None = None
    cnc_material: str | None = None
    cnc_unit_cost_qty1_eur: float | None = None
    cnc_unit_cost_qty10_eur: float | None = None
    savings_qty1_eur: float | None = None
    note: str = ""


class PrintQuoteResult(BaseModel):
    job_id: str
    printer_id: str
    printer_name: str
    filament_id: str
    filament_name: str
    tier: SlicerTier
    estimated_time_min: float
    total_grams: float
    material_cost_eur: float
    machine_cost_eur: float
    setup_post_cost_eur: float
    overhead_cost_eur: float
    unit_cost_qty1_eur: float
    parts_per_plate: int
    quantity_breaks: list[PrintQuantityBreak] = Field(default_factory=list)
    cnc_comparison: CncComparisonSummary | None = None


class PrinterSendRequest(BaseModel):
    printer_id: str
    artifact_key: str = "gcode"  # gcode | bgcode
    start_print: bool = False
    api_key_override: str | None = None


class PrinterSendResponse(BaseModel):
    ok: bool
    protocol: PrinterNetworkProtocol
    printer_id: str
    printer_name: str
    remote_filename: str
    started_print: bool
    detail: str


# Backward-compatible aliases
PrusaLinkSendRequest = PrinterSendRequest
PrusaLinkSendResponse = PrinterSendResponse


class ManufacturingModePatch(BaseModel):
    manufacturing_mode: ManufacturingMode


class MeshRepairRequest(BaseModel):
    fill_holes: bool = True
    fix_normals: bool = True
    scale_factor: float = Field(1.0, gt=0.0001, le=10000.0)
