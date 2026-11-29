"""Deterministic Jinja2 NC code generator & Heidenhain block-numbering validator (SPEC_V3_0 §2).

STRICT: Zero LLM usage. Renders verified Jinja2 templates (``heidenhain_tnc.h.j2`` /
``iso_gcode.nc.j2``), enforces pre-export safety checks, and applies the exact Heidenhain
TNC block-numbering rule (continuation lines inside ``CYCL DEF ... ~`` blocks never get
their own block numbers).
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from app.config import Settings
from app.schemas.machine_profile import MachineProfile
from app.schemas.nc_program import NCProgramResult
from app.schemas.part_spec import DFMReport, PartSpec
from app.schemas.tooling import ToolLibrary
from app.services.nc_planner import NCPlan, plan_nc_operations

TEMPLATES_DIR = Path(__file__).resolve().parent / "nc_templates"

_JINJA_ENV = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    trim_blocks=True,
    lstrip_blocks=True,
    autoescape=False,
)


class NCSafetyError(ValueError):
    """Raised when pre-export safety checks block NC generation (maps to HTTP 422)."""

    def __init__(self, errors: list[str], warnings: list[str] | None = None):
        self.errors = errors
        self.warnings = warnings or []
        super().__init__("; ".join(errors))


def sanitize_pgm_name(raw: str, max_len: int = 24) -> str:
    """Heidenhain/ISO safe uppercase program name (A-Z, 0-9, _)."""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", (raw or "PART").upper()).strip("_")
    return (cleaned or "PART")[:max_len]


def number_heidenhain_blocks(raw_code: str) -> str:
    """Apply Heidenhain Klartext block numbering starting at 0.

    CRITICAL RULE:
    - Blank lines are removed.
    - Continuation lines inside ``CYCL DEF ... ~`` blocks MUST NOT receive their own block
      numbers. Only increment and prepend the block number when the *previous* non-empty
      line did NOT end with ``~``.
    """
    numbered: list[str] = []
    block_num = 0
    prev_ended_with_tilde = False

    for raw_line in raw_code.splitlines():
        stripped_right = raw_line.rstrip()
        if not stripped_right.strip():
            continue

        if prev_ended_with_tilde:
            numbered.append(stripped_right)
        else:
            numbered.append(f"{block_num} {stripped_right.lstrip()}")
            block_num += 1

        prev_ended_with_tilde = stripped_right.endswith("~")

    return "\n".join(numbered) + "\n"


def normalize_iso_gcode(raw_code: str) -> str:
    """Drop empty lines and trailing whitespace from rendered ISO G-code."""
    lines = [ln.rstrip() for ln in raw_code.splitlines() if ln.strip()]
    return "\n".join(lines) + "\n"


def validate_rendered_nc(code: str, profile: MachineProfile, plan: NCPlan) -> None:
    """Post-render deterministic sanity check (never bypasses simulator verification)."""
    lines = [ln for ln in code.splitlines() if ln.strip()]
    if not lines:
        raise NCSafetyError(["Gegenereerd NC-programma is leeg."])

    if profile.dialect == "heidenhain_klartext":
        if not lines[0].startswith("0 BEGIN PGM "):
            raise NCSafetyError(["Heidenhain programma begint niet met '0 BEGIN PGM ...'."])
        if "END PGM " not in lines[-1]:
            raise NCSafetyError(["Heidenhain programma eindigt niet met 'END PGM ...'."])
        if "DRAFT SIMULATOR SKELETON" not in code:
            raise NCSafetyError(["Verplichte simulator-waarschuwing ontbreekt in Heidenhain header."])
        # Verify continuation lines inside CYCL DEF ... ~ blocks have no block numbers
        prev_tilde = False
        for ln in lines:
            if prev_tilde:
                if re.match(r"^\d+\s+", ln):
                    raise NCSafetyError([f"Ongeldig regelnummer op vervolgregel na '~': {ln}"])
            else:
                if not re.match(r"^\d+\s+", ln):
                    raise NCSafetyError([f"Ontbrekend regelnummer op Heidenhain-regel: {ln}"])
            prev_tilde = ln.rstrip().endswith("~")
    else:
        if lines[0] != "%" or lines[-1] != "%":
            raise NCSafetyError(["ISO G-code programma moet starten en eindigen met '%'."])
        if "DRAFT SIMULATOR SKELETON" not in code:
            raise NCSafetyError(["Verplichte simulator-waarschuwing ontbreekt in ISO header."])

    # Sanity check RPM & feed values
    for op in plan.operations:
        if op.skipped_complex_3d:
            continue
        if op.rpm <= 0 or op.rpm > profile.max_rpm:
            raise NCSafetyError([f"Ongeldig toerental S{op.rpm} in {op.title} (max {profile.max_rpm})."])
        if op.feed <= 0 or op.feed > profile.max_feed_mm_min + 1e-6:
            raise NCSafetyError([f"Ongeldige voeding F{op.feed} in {op.title} (max {profile.max_feed_mm_min})."])


def render_nc_code(
    spec: PartSpec,
    profile: MachineProfile,
    plan: NCPlan,
    *,
    preset_number: int | None = None,
    work_offset: str | None = None,
    pgm_number: str = "1001",
    generated_at: str | None = None,
) -> str:
    """Render NC program text from a validated ``NCPlan``."""
    ts = generated_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    raw_name = spec.part_number or spec.part_name or "PART"
    pgm_name = sanitize_pgm_name(f"{raw_name}_OP{plan.setup_index}")
    revision = spec.revision or spec.drawing_metadata.revision or "A"

    hole_patterns_map = {pat.lbl: pat.points for pat in plan.hole_patterns}

    context = {
        "pgm_name": pgm_name,
        "pgm_number": pgm_number,
        "part_name": spec.part_name or raw_name,
        "revision": revision,
        "material": spec.material or "ONBEKEND",
        "setup_index": plan.setup_index,
        "setup_label": plan.setup_label,
        "preset_number": profile.default_preset_number if preset_number is None else preset_number,
        "work_offset": work_offset or profile.default_work_offset or "G54",
        "datum_origin": spec.datum_origin,
        "stock": spec.stock,
        "generated_at": ts,
        "warnings": plan.safety.warnings,
        "blk": plan.blk,
        "setup_clearance": profile.setup_clearance_mm,
        "rapid_z": profile.rapid_z_clearance_mm,
        "rough_allowance": 0.2,
        "has_tilted_planes": plan.has_tilted_planes,
        "spindle_cw": profile.spindle_cw_m_code,
        "coolant_on": profile.coolant_m_code,
        "coolant_off": profile.coolant_off_m_code,
        "program_end": profile.program_end_m_code,
        "operations": plan.operations,
        "hole_patterns": plan.hole_patterns,
        "hole_patterns_map": hole_patterns_map,
        "contour_programs": plan.contour_programs,
    }

    tpl_name = "heidenhain_tnc.h.j2" if profile.dialect == "heidenhain_klartext" else "iso_gcode.nc.j2"
    rendered = _JINJA_ENV.get_template(tpl_name).render(**context)
    code = number_heidenhain_blocks(rendered) if profile.dialect == "heidenhain_klartext" else normalize_iso_gcode(rendered)
    validate_rendered_nc(code, profile, plan)
    return code


def generate_nc_skeleton(
    spec: PartSpec,
    profile: MachineProfile,
    *,
    job_id: str,
    setup_index: int = 1,
    tools: ToolLibrary | None = None,
    settings: Settings | None = None,
    report: DFMReport | None = None,
    allow_placeholder_tools: bool = False,
    preset_number: int | None = None,
    work_offset: str | None = None,
    created_by: str = "local-user",
) -> tuple[str, str, NCPlan]:
    """Full deterministic NC generation pipeline: plan -> safety check -> render -> validate.

    Returns ``(filename, code, plan)`` or raises ``NCSafetyError`` (HTTP 422).
    """
    plan = plan_nc_operations(
        spec,
        profile,
        setup_index=setup_index,
        tools=tools,
        settings=settings,
        report=report,
        allow_placeholder_tools=allow_placeholder_tools,
    )
    if not plan.safety.passed:
        raise NCSafetyError(plan.safety.blocking_errors, plan.safety.warnings)

    code = render_nc_code(
        spec,
        profile,
        plan,
        preset_number=preset_number,
        work_offset=work_offset,
    )
    base_name = sanitize_pgm_name(spec.part_number or spec.part_name or job_id, max_len=32)
    filename = f"{base_name}_OP{setup_index}_{profile.id}{profile.file_extension}"
    return filename, code, plan


def build_nc_result(
    *,
    artifact_id: str,
    job_id: str,
    profile: MachineProfile,
    filename: str,
    code: str,
    plan: NCPlan,
    created_by: str,
    created_at: str,
) -> NCProgramResult:
    return NCProgramResult(
        artifact_id=artifact_id,
        job_id=job_id,
        setup_index=plan.setup_index,
        machine_profile_id=profile.id,
        machine_name=profile.name,
        dialect=profile.dialect,
        filename=filename,
        code=code,
        line_count=len(code.splitlines()),
        warnings=plan.safety.warnings,
        used_tools=plan.used_tools,
        operations_count=len(plan.operations),
        created_by=created_by,
        created_at=created_at,
        download_url=f"/api/jobs/{job_id}/nc/{artifact_id}/download",
    )
