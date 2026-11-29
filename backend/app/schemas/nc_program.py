"""Pydantic schemas for deterministic NC skeleton planning & generation (SPEC_V3_0 §2)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class NCGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    setup_index: int = Field(default=1, ge=1)
    machine_profile_id: str = Field(min_length=1)
    allow_placeholder_tools: bool = False
    version: int | None = None
    preset_number: int | None = Field(default=None, ge=0)
    work_offset: str | None = None


class TiltedPlaneSpec(BaseModel):
    id: str
    name: str | None = None
    origin_x: float = 0.0
    origin_y: float = 0.0
    origin_z: float = 0.0
    rot_a: float = 0.0
    rot_b: float = 0.0
    rot_c: float = 0.0


class HolePoint(BaseModel):
    x: float
    y: float


class HolePattern(BaseModel):
    lbl: int = Field(ge=1)
    description: str
    face: str = "top"
    points: list[HolePoint] = Field(default_factory=list)


OpKind = Literal[
    "face_mill",
    "outer_contour",
    "pocket_rect",
    "pocket_circle",
    "slot",
    "contour",
    "spot_drill",
    "drill",
    "peck_drill",
    "counterbore",
    "countersink",
    "ream",
    "tap",
    "chamfer",
    "complex_3d_todo",
]


class MachiningOperation(BaseModel):
    """Normalized operation consumed by Jinja2 NC templates (heidenhain_tnc.h.j2 / iso_gcode.nc.j2)."""

    kind: OpKind
    title: str
    comment: str = ""
    feature_id: str | None = None
    face: str = "top"
    tilted_plane: TiltedPlaneSpec | None = None

    # Tooling & cutting parameters
    tool_id: str = "T99"
    tool_number: int = 99
    tool_description: str = "PLACEHOLDER TOOL"
    tool_diameter_mm: float = 10.0
    is_placeholder_tool: bool = False
    rpm: int = 3000
    feed: float = 400.0
    plunge_feed: float = 150.0
    finish_feed: float = 300.0

    # Shared geometry / cycle parameters
    machining_op: int = 0  # Heidenhain Q215: 0=rough+finish, 1=rough, 2=finish
    surface_z: float = 0.0
    depth: float = 0.0
    stepdown: float = 2.0
    min_stepdown: float = 1.0
    chip_break_depth: float = 0.5
    dwell_bottom: float = 0.0
    side_allowance_expr: str = "+0"
    floor_allowance_expr: str = "+0"

    # Face mill fields (CYCL DEF 232)
    start_x: float = 0.0
    start_y: float = 0.0
    start_z: float = 1.0
    end_z: float = 0.0

    # Pocket / slot / contour geometry
    center_x: float = 0.0
    center_y: float = 0.0
    length_x: float = 0.0
    width_y: float = 0.0
    corner_radius: float = 0.0
    rotation_deg: float = 0.0
    diameter: float = 0.0
    length: float = 0.0
    width: float = 0.0

    # v6.1 free contour (Heidenhain SL cycles 14/20/22/23/24 + contour LBLs; ISO: compensated profile passes)
    contour_lbls: list[int] = Field(default_factory=list)  # first = pocket boundary, further = islands
    contour_mode: str = "pocket"  # pocket | island
    contour_path: list[dict] = Field(default_factory=list)  # [{"type": "start"|"line"|"arc", x, y, cx?, cy?, dir?}]
    depth_steps: list[float] = Field(default_factory=list)  # ISO profile pass levels (negative Z)

    # Hole / tapping fields
    pattern_lbl: int | None = None
    pitch: float = 1.25

    # Complex 3D fallback marker
    skipped_complex_3d: bool = False


class UsedToolSummary(BaseModel):
    tool_number: int
    tool_id: str
    description: str
    diameter_mm: float
    rpm: int
    feed_mm_min: float
    is_placeholder: bool = False


class SafetyCheckResult(BaseModel):
    passed: bool
    blocking_errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class NCArtifactSummary(BaseModel):
    id: str
    job_id: str
    setup_index: int
    machine_profile_id: str
    dialect: str
    filename: str
    warnings: list[str] = Field(default_factory=list)
    created_by: str
    created_at: str
    download_url: str


class NCProgramResult(BaseModel):
    artifact_id: str
    job_id: str
    setup_index: int
    machine_profile_id: str
    machine_name: str
    dialect: str
    filename: str
    code: str
    line_count: int
    warnings: list[str] = Field(default_factory=list)
    used_tools: list[UsedToolSummary] = Field(default_factory=list)
    operations_count: int = 0
    created_by: str
    created_at: str
    download_url: str
    safety_banner: str = (
        "SKELETPROGRAMMA - VERPLICHT SIMULEREN (TNC-SIMULATOR / VERIFIER) VOOR UITVOERING OP DE MACHINE. "
        "Controleer nulpunt, spanklemmen, gereedschapslengtes en botsingen."
    )
