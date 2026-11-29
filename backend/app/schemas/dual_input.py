"""Pydantic v2 contracts for v4.0 Dual-Input (STEP + PDF), B-Rep matching,
Complexity Gatekeeper, and 3D-DFM Engine v3.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


class PdfCalloutKind(str, Enum):
    HOLE_TOLERANCE = "hole_tolerance"
    THREAD = "thread"
    SURFACE_ROUGHNESS = "surface_roughness"
    GDT = "gdt"
    LINEAR_TOLERANCE = "linear_tolerance"
    NOTE = "note"


class PdfCallout(BaseModel):
    callout_id: str
    kind: PdfCalloutKind
    raw_text: str
    count: int = Field(default=1, ge=1)
    nominal_mm: Optional[float] = None
    iso_fit: Optional[str] = None          # e.g. "H7", "g6", "JS7"
    plus_tol_mm: Optional[float] = None
    minus_tol_mm: Optional[float] = None
    thread_spec: Optional[str] = None      # e.g. "M8", "M14x1.5"
    depth_mm: Optional[float] = None
    through_all: bool = False
    pcd_mm: Optional[float] = None         # Bolt circle diameter if specified (e.g. 112.0)
    roughness_ra: Optional[float] = None   # e.g. 1.6, 0.8
    gdt_symbol: Optional[str] = None       # e.g. "runout", "perpendicularity", "flatness", "position"
    gdt_value_mm: Optional[float] = None
    datum_ref: Optional[str] = None
    target_hint: Optional[str] = None      # e.g. "centerbore", "mounting_face", "top_face"
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)


class PdfAnnotationSet(BaseModel):
    schema_version: str = "1.0"
    part_name: Optional[str] = None
    part_number: Optional[str] = None
    revision: Optional[str] = None
    material: Optional[str] = None
    general_tolerance: str = "ISO 2768-mK"
    units: Literal["mm", "inch"] = "mm"
    callouts: list[PdfCallout] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class StepFaceSummary(BaseModel):
    face_index: int = Field(..., ge=0)
    surface_type: Literal["plane", "cylinder", "cone", "torus", "bspline", "sphere", "other"]
    area_mm2: float = Field(..., ge=0.0)
    centroid: tuple[float, float, float]
    normal: Optional[tuple[float, float, float]] = None
    axis: Optional[tuple[float, float, float]] = None
    diameter_mm: Optional[float] = None
    is_internal: Optional[bool] = None     # True = hole/bore, False = shaft/boss
    z_min: float = 0.0
    z_max: float = 0.0


class StepCylinderGroup(BaseModel):
    group_id: str
    diameter_mm: float
    is_internal: bool
    axis: tuple[float, float, float]
    count: int = Field(..., ge=1)
    face_indices: list[int]
    centers: list[tuple[float, float, float]] = Field(default_factory=list)
    depth_mm: Optional[float] = None
    is_bolt_circle: bool = False
    pcd_mm: Optional[float] = None
    pcd_center: Optional[tuple[float, float, float]] = None


class StepGeometryInventory(BaseModel):
    schema_version: str = "1.0"
    is_valid_solid: bool = True
    solid_count: int = 1
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]
    volume_mm3: float = Field(..., ge=0.0)
    surface_area_mm2: float = Field(..., ge=0.0)
    rotational_surface_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    rotational_hint: bool = False
    faces: list[StepFaceSummary] = Field(default_factory=list)
    cylinder_groups: list[StepCylinderGroup] = Field(default_factory=list)


class FaceBindingStatus(str, Enum):
    AUTO_MATCHED = "AUTO_MATCHED"
    AMBIGUOUS = "AMBIGUOUS"
    UNMATCHED = "UNMATCHED"
    USER_CONFIRMED = "USER_CONFIRMED"
    REJECTED = "REJECTED"


class FaceAnnotationBinding(BaseModel):
    callout: PdfCallout
    status: FaceBindingStatus
    confidence: float = Field(..., ge=0.0, le=1.0)
    bound_face_indices: list[int] = Field(default_factory=list)
    candidate_face_indices: list[int] = Field(default_factory=list)
    match_reason: str
    iso286: Optional[dict] = None


class DualInputBindingResult(BaseModel):
    job_id: str
    auto_matched_count: int
    ambiguous_count: int
    unmatched_count: int
    bindings: list[FaceAnnotationBinding] = Field(default_factory=list)


class ComplexityVerdict(str, Enum):
    PRISMATIC_OK = "PRISMATIC_OK"
    WARN_COMPLEX = "WARN_COMPLEX"
    BLOCK_REQUIRES_STEP = "BLOCK_REQUIRES_STEP"


class PdfVectorMetrics(BaseModel):
    page_count: int = Field(default=1, ge=1)
    line_count: int = Field(default=0, ge=0)
    arc_circle_count: int = Field(default=0, ge=0)
    spline_bezier_count: int = Field(default=0, ge=0)
    section_view_count: int = Field(default=0, ge=0)
    has_text_layer: bool = True
    extracted_text: str = ""


class ComplexityReport(BaseModel):
    verdict: ComplexityVerdict
    score: float = Field(..., ge=0.0, le=1.0)
    spline_ratio: float = Field(..., ge=0.0, le=1.0)
    reasons: list[str] = Field(default_factory=list)
    recommended_action: str


class Dfm3DFinding(BaseModel):
    finding_id: str
    category: Literal["undercut", "thin_wall", "tool_reach", "internal_radius", "setup_count"]
    severity: Literal["INFO", "WARNING", "ERROR"]
    message: str
    measured_value_mm: Optional[float] = None
    limit_value_mm: Optional[float] = None
    face_indices: list[int] = Field(default_factory=list)
    location_xyz: Optional[tuple[float, float, float]] = None
    suggestion: Optional[str] = None


class Dfm3DReport(BaseModel):
    job_id: str
    material: str
    recommended_axes: list[str] = Field(default_factory=list)
    requires_5_axis: bool = False
    rotational_hint: bool = False
    error_count: int = 0
    warning_count: int = 0
    findings: list[Dfm3DFinding] = Field(default_factory=list)
