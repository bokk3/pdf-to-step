"""Pydantic v2 contracts for PartSpec v3.0 — Turn-Mill & Rotational Geometry (v4.5).

Backward-compatible with v1.0 / v2.0 prismatic `PartSpec` (`stock_type="block"`).
CRITICAL CONVENTION: All radial coordinates in `RevolveProfile` are stored in
RADIUS (`r_mm >= 0.0`) for direct 1:1 compilation in `build123d.revolve(Axis.Z)`.
Conversion to lathe DIAMETER (`X = 2.0 * r_mm`) happens strictly inside the
ISO turning planner/template.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class StockType(str, Enum):
    BLOCK = "block"
    CYLINDER = "cylinder"
    TUBE = "tube"
    RING = "ring"
    FORGING = "forging"


class StockSpecV3(BaseModel):
    stock_type: StockType = StockType.BLOCK
    # Prismatic dimensions (used when stock_type == "block")
    length_x: Optional[float] = Field(default=None, gt=0.0)
    width_y: Optional[float] = Field(default=None, gt=0.0)
    thickness_z: Optional[float] = Field(default=None, gt=0.0)
    # Rotational dimensions (used when stock_type in cylinder/tube/ring/forging)
    outer_diameter_mm: Optional[float] = Field(default=None, gt=0.0)
    inner_diameter_mm: Optional[float] = Field(default=None, ge=0.0)
    length_mm: Optional[float] = Field(default=None, gt=0.0)
    forging_allowance_mm: float = Field(default=0.0, ge=0.0)
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_stock_fields(self) -> "StockSpecV3":
        if self.stock_type == StockType.BLOCK:
            if not (self.length_x and self.width_y and self.thickness_z):
                raise ValueError("Block stock requires length_x, width_y, and thickness_z.")
        else:
            if not (self.outer_diameter_mm and self.length_mm):
                raise ValueError(
                    f"Rotational stock '{self.stock_type.value}' requires outer_diameter_mm and length_mm."
                )
            if self.inner_diameter_mm is not None and self.inner_diameter_mm >= self.outer_diameter_mm:
                raise ValueError("inner_diameter_mm must be strictly smaller than outer_diameter_mm.")
        return self


class ProfileVertex(BaseModel):
    """Single vertex along a 2D (R, Z) half-section profile.

    Convention: Front finished face is Z = 0.0; part extends along negative Z
    (Z <= 0.0). `segment_type` defines the segment leading INTO this vertex
    from the previous vertex.
    """
    r_mm: float = Field(..., ge=0.0)
    z_mm: float
    segment_type: Literal["line", "arc_cw", "arc_ccw"] = "line"
    arc_radius_mm: Optional[float] = Field(default=None, gt=0.0)
    edge_break_kind: Literal["none", "chamfer", "fillet"] = "none"
    edge_break_mm: float = Field(default=0.0, ge=0.0)
    iso_fit: Optional[str] = None          # e.g. "g6" on OD journal, "H7" on ID bore
    roughness_ra: Optional[float] = None   # e.g. 0.8, 1.6
    runout_tol_mm: Optional[float] = None  # e.g. 0.02 (circular runout relative to datum A)


class RevolveProfile(BaseModel):
    """Axisymmetric half-section profile revolved 360 deg around Axis.Z.

    - `od_vertices`: ordered from front face (Z = 0) to back face (Z = -L).
    - `id_vertices`: optional bore profile ordered from front face (Z = 0) to
      back face (Z = -L). If empty, the part is solid to the centerline (r = 0).
    """
    od_vertices: list[ProfileVertex] = Field(..., min_length=2)
    id_vertices: list[ProfileVertex] = Field(default_factory=list)
    datum_axis_ref: str = "A"
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)


class TurnGroove(BaseModel):
    id: str
    location: Literal["od", "id", "front_face", "back_face"]
    z_start_mm: float
    width_mm: float = Field(..., gt=0.0)
    depth_mm: float = Field(..., gt=0.0)
    bottom_radius_mm: float = Field(default=0.2, ge=0.0)
    standard_ref: Optional[str] = None     # e.g. "DIN 509-E", "DIN 471"


class TurnThread(BaseModel):
    id: str
    location: Literal["od", "id"]
    thread_spec: str                       # e.g. "M20x1.5", "M42x1.5"
    nominal_diameter_mm: float = Field(..., gt=0.0)
    pitch_mm: float = Field(..., gt=0.0)
    z_start_mm: float
    z_end_mm: float
    thread_class: str = "6g"               # "6g" external, "6H" internal
    lead_out_chamfer_mm: float = Field(default=1.0, ge=0.0)


class PolarPatternFeature(BaseModel):
    feature_type: Literal["hole", "pocket_circle", "slot"] = "hole"
    diameter_mm: float = Field(..., gt=0.0)
    depth_mm: Optional[float] = Field(default=None, gt=0.0)
    through_all: bool = False
    thread_spec: Optional[str] = None      # e.g. "M14x1.5"
    iso_fit: Optional[str] = None          # e.g. "H7"
    counterbore_diameter_mm: Optional[float] = Field(default=None, gt=0.0)
    counterbore_depth_mm: Optional[float] = Field(default=None, gt=0.0)
    countersink_angle_deg: Optional[float] = Field(default=None, gt=0.0)
    slot_length_mm: Optional[float] = Field(default=None, gt=0.0)


class PolarPattern(BaseModel):
    id: str
    orientation: Literal["axial", "radial"] = "axial"
    face: Literal["front", "back", "od"] = "front"
    count: int = Field(..., ge=1)
    pcd_mm: Optional[float] = Field(default=None, gt=0.0)   # Required for axial patterns
    z_mm: float = 0.0                                       # Start Z (axial) or center Z (radial)
    start_angle_deg: float = 0.0
    span_angle_deg: float = Field(default=360.0, gt=0.0, le=360.0)
    feature: PolarPatternFeature
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_polar(self) -> "PolarPattern":
        if self.orientation == "axial" and self.pcd_mm is None:
            raise ValueError("Axial PolarPattern requires pcd_mm.")
        return self


class WrenchFlat(BaseModel):
    id: str
    kind: Literal["two_flats", "hex"] = "two_flats"
    across_flats_mm: float = Field(..., gt=0.0)
    z_start_mm: float
    z_end_mm: float
    angle_offset_deg: float = 0.0


class PartSpecV3(BaseModel):
    schema_version: str = "3.0"
    part_name: str
    part_number: Optional[str] = None
    revision: str = "A"
    units: Literal["mm"] = "mm"
    material: str = "AlMgSi1 (6082-T6)"
    general_tolerance: str = "ISO 2768-mK"
    datum_origin: str = "centerline_front_face"
    stock: StockSpecV3
    revolve_profile: Optional[RevolveProfile] = None
    turn_grooves: list[TurnGroove] = Field(default_factory=list)
    turn_threads: list[TurnThread] = Field(default_factory=list)
    polar_patterns: list[PolarPattern] = Field(default_factory=list)
    wrench_flats: list[WrenchFlat] = Field(default_factory=list)
    # Prismatic v1/v2 features remain allowed for hybrid parts
    features: list[dict] = Field(default_factory=list)
    edge_treatments: list[dict] = Field(default_factory=list)
    requires_complex_3d_fallback: bool = False
    ambiguities: list[str] = Field(default_factory=list)

    @property
    def is_rotational(self) -> bool:
        return self.stock.stock_type != StockType.BLOCK or self.revolve_profile is not None

    @property
    def requires_milling_ops(self) -> bool:
        return bool(self.polar_patterns or self.wrench_flats or self.features)


class ProfileValidationResult(BaseModel):
    is_valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    max_od_mm: float = 0.0
    min_id_mm: float = 0.0
    total_length_mm: float = 0.0
    revolved_volume_mm3: float = 0.0
    closed_rz_loop: list[tuple[float, float]] = Field(default_factory=list)
    requires_op1b_flip: bool = False
    recommended_raw_stock_type: Literal["cylinder", "tube"] = "cylinder"
    recommended_raw_od_mm: float = 0.0
    recommended_raw_id_mm: float = 0.0
    recommended_saw_length_mm: float = 0.0
