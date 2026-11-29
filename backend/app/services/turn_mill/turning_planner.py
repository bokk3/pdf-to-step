"""Zero-LLM Deterministic ISO Turning NC Planner & Safety Validator (SPEC_V4_5 §5.2).

HARD SAFETY INVARIANTS:
1. NEVER uses an LLM for NC generation. Pure deterministic planning -> `iso_turning.nc.j2`.
2. Calls `validate_revolve_profile()` FIRST before any coordinate generation.
3. Strict RADIUS -> DIAMETER conversion: every `ProfileVertex.r_mm` is converted
   via `x_diam_mm = 2.0 * r_mm`, with `Z0.0` on the finished front face (part in -Z).
4. Mandatory `G50 S<max_css_rpm>` immediately before EVERY `G96` (CSS) command,
   clamped to `min(profile.max_rpm, profile.chuck_max_rpm)`.
5. Threading (`G76`) ALWAYS runs under fixed RPM `G97` (NEVER `G96`).
6. Machine envelope & boring bar clearance safety checks raise `TurningSafetyError` (HTTP 422).
"""

from __future__ import annotations

import datetime as dt
import math
import re
from pathlib import Path
from typing import Any

from jinja2 import Environment, StrictUndefined
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.schemas.part_spec_v3 import PartSpecV3, ProfileValidationResult, ProfileVertex
from app.services.tool_library import material_group
from app.services.turn_mill.profile_validator import validate_revolve_profile
from app.services.turn_mill.turn_mill_planner import LatheProfile, LatheToolSpec, load_lathe_profiles

TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "nc_templates" / "iso_turning.nc.j2"

# Deterministic material cutting parameters for carbide turning inserts (zero LLM)
_TURNING_PARAMS: dict[str, dict[str, float]] = {
    "aluminum": {
        "vc_rough": 320.0,
        "vc_finish": 400.0,
        "vc_groove": 180.0,
        "vc_drill": 100.0,
        "vc_thread": 120.0,
        "doc_rough": 2.5,
        "f_rough": 0.30,
        "f_finish": 0.14,
        "f_groove": 0.10,
        "f_drill": 0.16,
    },
    "steel": {
        "vc_rough": 180.0,
        "vc_finish": 220.0,
        "vc_groove": 110.0,
        "vc_drill": 65.0,
        "vc_thread": 90.0,
        "doc_rough": 1.8,
        "f_rough": 0.25,
        "f_finish": 0.12,
        "f_groove": 0.08,
        "f_drill": 0.14,
    },
    "stainless": {
        "vc_rough": 130.0,
        "vc_finish": 160.0,
        "vc_groove": 80.0,
        "vc_drill": 45.0,
        "vc_thread": 65.0,
        "doc_rough": 1.2,
        "f_rough": 0.20,
        "f_finish": 0.10,
        "f_groove": 0.06,
        "f_drill": 0.10,
    },
    "brass_copper": {
        "vc_rough": 260.0,
        "vc_finish": 320.0,
        "vc_groove": 150.0,
        "vc_drill": 90.0,
        "vc_thread": 110.0,
        "doc_rough": 2.0,
        "f_rough": 0.28,
        "f_finish": 0.12,
        "f_groove": 0.09,
        "f_drill": 0.15,
    },
    "plastic": {
        "vc_rough": 250.0,
        "vc_finish": 300.0,
        "vc_groove": 150.0,
        "vc_drill": 90.0,
        "vc_thread": 100.0,
        "doc_rough": 2.5,
        "f_rough": 0.25,
        "f_finish": 0.12,
        "f_groove": 0.08,
        "f_drill": 0.15,
    },
}


class TurningSafetyError(Exception):
    """Raised when a turning NC request fails deterministic pre-export safety gates (HTTP 422)."""

    def __init__(self, errors: list[str], warnings: list[str] | None = None):
        super().__init__("; ".join(errors))
        self.errors = errors
        self.warnings = warnings or []


class TurningNCResult(BaseModel):
    filename: str
    machine_profile_id: str
    machine_name: str
    dialect: str = "iso_turning"
    max_css_rpm: int
    raw_od_mm: float
    saw_length_mm: float
    total_length_mm: float
    code: str
    line_count: int
    warnings: list[str] = Field(default_factory=list)
    operations: list[str] = Field(default_factory=list)
    download_url: str | None = None


def _pick_lathe_tool(tools: list[LatheToolSpec], kind: str) -> LatheToolSpec | None:
    for t in tools:
        if t.kind == kind:
            return t
    return None


def _rpm_for_vc(vc_m_min: float, diam_mm: float, max_rpm: int) -> int:
    if diam_mm <= 0.1:
        return min(800, max_rpm)
    raw = int(round((1000.0 * vc_m_min) / (math.pi * diam_mm)))
    return max(100, min(raw, max_rpm))


def _sanitize_pgm_name(name: str) -> str:
    clean = re.sub(r"[^A-Z0-9_]", "_", (name or "TURN_PART").upper())
    return re.sub(r"_+", "_", clean).strip("_")[:24] or "TURN_PART"


def _local_od_diam_at_z(od_vertices: list[ProfileVertex], z_mm: float) -> float:
    for i in range(1, len(od_vertices)):
        z0, r0 = od_vertices[i - 1].z_mm, od_vertices[i - 1].r_mm
        z1, r1 = od_vertices[i].z_mm, od_vertices[i].r_mm
        lo, hi = min(z0, z1), max(z0, z1)
        if lo - 1e-4 <= z_mm <= hi + 1e-4:
            if abs(z1 - z0) < 1e-6:
                return round(2.0 * min(r0, r1), 4)
            t = (z_mm - z0) / (z1 - z0)
            return round(2.0 * (r0 + t * (r1 - r0)), 4)
    best = min(od_vertices, key=lambda v: abs(v.z_mm - z_mm))
    return round(2.0 * best.r_mm, 4)


def _assert_turning_nc_invariants(code: str, max_css_rpm: int) -> None:
    """Post-render deterministic safety check enforcing G50 before every G96 and G97 on G76."""
    lines = [ln.strip() for ln in code.splitlines()]
    if not lines or lines[0] != "%" or lines[-1] != "%":
        raise TurningSafetyError(["ISO draaiprogramma mist verplichte '%' start/eind-regels."])
    if "DRAFT SIMULATOR SKELETON" not in code:
        raise TurningSafetyError(["Verplichte simulator-waarschuwingsheader ontbreekt in draai-NC."])

    in_thread_section = False
    for idx, ln in enumerate(lines):
        if "(SCHROEFDRAAD " in ln:
            in_thread_section = True
        elif ln.startswith("(OP ") or ln.startswith("(STEEKGROEF ") or ln.startswith("(EINDE "):
            in_thread_section = False

        if ln.startswith("G96 "):
            if in_thread_section:
                raise TurningSafetyError(["VEILIGHEIDSFOUT: G96 (CSS) is verboden tijdens draadsnijden (G76)."])
            prev = lines[idx - 1] if idx > 0 else ""
            expected = f"G50 S{max_css_rpm}"
            if not prev.startswith(expected):
                raise TurningSafetyError(
                    [f"VEILIGHEIDSFOUT: G96 op regel {idx + 1} wordt niet voorafgegaan door '{expected}' (vond '{prev}')."]
                )


def generate_turning_nc(
    spec: PartSpecV3,
    *,
    lathe_profile_id: str = "lathe_fanuc_2ax",
    settings: Settings | None = None,
    pgm_number: str = "2001",
    allow_small_bore_override: bool = False,
) -> TurningNCResult:
    """Deterministically plan & render ISO/Fanuc turning NC from `PartSpecV3` via `iso_turning.nc.j2`."""
    if spec.revolve_profile is None:
        raise TurningSafetyError(["PartSpecV3 mist revolve_profile voor draai-NC generatie."])

    s = settings or get_settings()
    lib = load_lathe_profiles(s)
    profile: LatheProfile | None = next((p for p in lib.profiles if p.id == lathe_profile_id), None)
    if profile is None:
        raise TurningSafetyError([f"Draaibankprofiel '{lathe_profile_id}' niet gevonden in lathe_profiles.json."])

    # HARD CONSTRAINT #5: Profile Validator FIRST
    val: ProfileValidationResult = validate_revolve_profile(
        spec.revolve_profile,
        chuck_grip_mm=profile.default_chuck_grip_mm,
        face_allowance_mm=profile.default_face_allowance_mm,
        parting_blade_mm=profile.default_parting_blade_mm,
    )
    if not val.is_valid:
        raise TurningSafetyError(val.errors, val.warnings)

    errors: list[str] = []
    warnings: list[str] = list(val.warnings)

    # Hard Machine Envelope Safety Checks (SPEC_V4_5 §5.2 #6)
    if val.max_od_mm > profile.max_swing_mm + 1e-6:
        errors.append(
            f"Buitendiameter Ø{val.max_od_mm:.1f} mm overschrijdt maximale zwaai Ø{profile.max_swing_mm:.1f} mm van {profile.name}."
        )
    if val.total_length_mm > profile.max_turning_length_mm + 1e-6:
        errors.append(
            f"Totale lengte {val.total_length_mm:.1f} mm overschrijdt maximale draailengte {profile.max_turning_length_mm:.1f} mm van {profile.name}."
        )

    id_tool = _pick_lathe_tool(lib.default_lathe_tools, "id_rough_finish")
    if spec.revolve_profile.id_vertices and not allow_small_bore_override:
        if id_tool is None:
            errors.append("Geen binnendraaibeitel (id_rough_finish) geconfigureerd in lathe_profiles.json.")
        elif id_tool.min_bore_mm is not None and val.min_id_mm < id_tool.min_bore_mm - 1e-6:
            errors.append(
                f"Minimale boring Ø{val.min_id_mm:.2f} mm is kleiner dan minimale beiteldiameter "
                f"Ø{id_tool.min_bore_mm:.1f} mm ({id_tool.description})."
            )

    if errors:
        raise TurningSafetyError(errors, warnings)

    # HARD CONSTRAINT #3: Clamp max CSS RPM to both spindle and chuck limits!
    max_css_rpm = min(int(profile.max_rpm), int(profile.chuck_max_rpm))

    # Material cutting parameters (zero LLM)
    mat_grp = material_group(spec.material)
    cp = _TURNING_PARAMS.get(mat_grp, _TURNING_PARAMS["steel"])

    # Normalize Z so finished front face = Z0.0 (part extends along Z <= 0.0)
    od_v = spec.revolve_profile.od_vertices
    id_v = spec.revolve_profile.id_vertices
    z_front_raw = max(v.z_mm for v in od_v)
    z_shift = -z_front_raw

    # Check stick-out L/D warning
    stickout_mm = val.total_length_mm + profile.default_parting_blade_mm
    if val.max_od_mm > 0 and (stickout_mm / val.max_od_mm) > 3.5:
        warnings.append(
            f"Hoge uitsteekverhouding L/D={stickout_mm / val.max_od_mm:.1f} (uitsteek {stickout_mm:.1f} mm) — overweeg meedraaiend center."
        )

    # Resolve lathe tools
    od_rough_t = _pick_lathe_tool(lib.default_lathe_tools, "od_rough")
    od_fin_t = _pick_lathe_tool(lib.default_lathe_tools, "od_finish") or od_rough_t
    drill_t = _pick_lathe_tool(lib.default_lathe_tools, "center_drill")
    groove_t = _pick_lathe_tool(lib.default_lathe_tools, "groove")
    thread_t = _pick_lathe_tool(lib.default_lathe_tools, "thread_od")
    if od_rough_t is None or od_fin_t is None:
        raise TurningSafetyError(["OD ruw-/nadraaibeitel (od_rough/od_finish) ontbreekt in lathe_profiles.json."])

    raw_od = val.recommended_raw_od_mm
    saw_len = val.recommended_saw_length_mm
    face_allow = float(profile.default_face_allowance_mm)
    operations: list[str] = []

    # 1. Facing (Z+face_allow -> Z0.0 in steps of <= 1.5 mm)
    facing = None
    if face_allow > 0.01:
        z_passes: list[float] = []
        z_cur = face_allow
        while z_cur > 1.5 + 1e-4:
            z_cur = round(z_cur - 1.5, 3)
            z_passes.append(z_cur)
        z_passes.append(0.0)
        facing = {
            "tool_station": od_rough_t.station,
            "tool_description": od_rough_t.description,
            "vc_m_min": int(round(cp["vc_rough"])),
            "z_start_mm": round(face_allow, 3),
            "z_passes": z_passes,
            "feed_mm_rev": cp["f_rough"] * 0.8,
        }
        operations.append(f"OP 1: Kopvlakken (Z+{face_allow:g} -> Z0.0)")

    # 2. OD Profile (STRICT RADIUS -> DIAMETER: X = 2.0 * r_mm)
    def _seg_gcode(v: ProfileVertex) -> str:
        if v.segment_type == "arc_cw":
            return "G02"
        if v.segment_type == "arc_ccw":
            return "G03"
        return "G01"

    od_profile = [
        {
            "g_code": _seg_gcode(v),
            "x_diam_mm": round(2.0 * v.r_mm, 4),
            "z_mm": round(v.z_mm + z_shift, 4),
            "arc_radius_mm": round(float(v.arc_radius_mm), 4) if v.arc_radius_mm else None,
        }
        for v in od_v
    ]
    od_rough = {
        "tool_station": od_rough_t.station,
        "tool_description": od_rough_t.description,
        "vc_m_min": int(round(cp["vc_rough"])),
        "doc_radial_mm": cp["doc_rough"],
        "retract_mm": 1.0,
        "finish_allow_x_diam_mm": 0.4,
        "finish_allow_z_mm": 0.1,
        "feed_mm_rev": cp["f_rough"],
    }
    od_finish = {
        "tool_station": od_fin_t.station,
        "tool_description": od_fin_t.description,
        "vc_m_min": int(round(cp["vc_finish"])),
        "feed_mm_rev": cp["f_finish"],
    }
    operations.append(f"OP 2/3: OD G71/G70 draaien (Ø{od_profile[0]['x_diam_mm']:g} .. Ø{val.max_od_mm:g} mm)")

    # 3. Center Drill (G74 under G97) & ID Turning (G71 negative U + G70)
    center_drill = None
    id_profile = None
    id_turn = None
    if id_v:
        id_depth = round(abs(min(v.z_mm for v in id_v) - z_front_raw) + 2.0, 3)
        pre_drill_d = max(10.0, min(val.min_id_mm - 2.0, 40.0))
        if val.recommended_raw_stock_type == "cylinder" and drill_t is not None:
            center_drill = {
                "tool_station": drill_t.station,
                "tool_description": f"{drill_t.description} D{pre_drill_d:.1f}",
                "rpm": _rpm_for_vc(cp["vc_drill"], pre_drill_d, max_css_rpm),
                "depth_mm": id_depth,
                "peck_mm": round(max(3.0, min(pre_drill_d * 0.5, 10.0)), 2),
                "feed_mm_rev": cp["f_drill"],
            }
            operations.append(f"OP 4: Centraal voorboren G74 Ø{pre_drill_d:.1f} × {id_depth:.1f} mm")

        id_profile = [
            {
                "g_code": _seg_gcode(v),
                "x_diam_mm": round(2.0 * v.r_mm, 4),
                "z_mm": round(v.z_mm + z_shift, 4),
                "arc_radius_mm": round(float(v.arc_radius_mm), 4) if v.arc_radius_mm else None,
            }
            for v in id_v
        ]
        start_x = (
            max(6.0, val.recommended_raw_id_mm - 1.0)
            if val.recommended_raw_stock_type == "tube" and val.recommended_raw_id_mm > 6.0
            else max(6.0, pre_drill_d - 1.0)
        )
        id_t = id_tool or od_fin_t
        id_turn = {
            "tool_station": id_t.station,
            "tool_description": id_t.description,
            "vc_m_min": int(round(cp["vc_finish"] * 0.85)),
            "start_x_diam_mm": round(start_x, 3),
            "doc_radial_mm": round(min(cp["doc_rough"] * 0.6, 1.2), 3),
            "finish_allow_x_diam_mm": 0.3,
            "finish_allow_z_mm": 0.05,
            "rough_feed_mm_rev": round(cp["f_rough"] * 0.75, 3),
            "finish_feed_mm_rev": cp["f_finish"],
        }
        operations.append(f"OP 5: ID G71 (U-) / G70 uitdraaien Ø{val.min_id_mm:g} mm")

    # 4. Grooves (G75 with G50 + G96)
    grooves_ctx: list[dict[str, Any]] = []
    for grv in spec.turn_grooves:
        if grv.location not in ("od", "id"):
            warnings.append(f"Kopvlakgroef '{grv.id}' ({grv.location}) vereist handmatige steekcyclus.")
            continue
        gt = groove_t or od_fin_t
        blade_w = float(gt.width_mm or 3.0)
        z0 = round(grv.z_start_mm + z_shift, 4)
        z_end = round(z0 - max(0.0, grv.width_mm - blade_w), 4)
        if grv.location == "od":
            surf_d = _local_od_diam_at_z(od_v, grv.z_start_mm)
            approach_d = round(surf_d + 2.0, 3)
            bottom_d = round(max(1.0, surf_d - 2.0 * grv.depth_mm), 3)
        else:
            surf_d = _local_od_diam_at_z(id_v, grv.z_start_mm) if id_v else val.min_id_mm
            approach_d = round(max(2.0, surf_d - 2.0), 3)
            bottom_d = round(surf_d + 2.0 * grv.depth_mm, 3)

        grooves_ctx.append({
            "id": grv.id,
            "tool_station": gt.station,
            "tool_description": gt.description,
            "vc_m_min": int(round(cp["vc_groove"])),
            "z_start_mm": z0,
            "z_end_mm": z_end,
            "width_mm": grv.width_mm,
            "approach_x_diam_mm": approach_d,
            "bottom_x_diam_mm": bottom_d,
            "peck_radial_mm": round(min(1.0, max(0.3, grv.depth_mm * 0.4)), 3),
            "step_z_mm": round(max(0.5, blade_w * 0.75), 3),
            "feed_mm_rev": cp["f_groove"],
        })
        operations.append(f"Steekgroef {grv.id} (G75 op Z{z0:.2f}, Ø{bottom_d:.2f})")

    # 5. Threads (G76 strictly under G97 fixed RPM; H1 = 0.6134 * P)
    threads_ctx: list[dict[str, Any]] = []
    for thr in spec.turn_threads:
        tt = thread_t or od_fin_t
        h1_mm = 0.6134 * thr.pitch_mm
        thread_height_um = max(100, int(round(h1_mm * 1000.0)))
        first_doc_um = max(100, int(round(min(thread_height_um * 0.35, 350.0))))
        min_doc_um = 60 if thr.pitch_mm <= 1.25 else 80

        if thr.location == "od":
            final_x = round(thr.nominal_diameter_mm - 2.0 * h1_mm, 3)
            approach_x = round(thr.nominal_diameter_mm + 2.0, 3)
        else:
            # Internal thread: bore is pre-turned to minor diameter, tool cuts outward to nominal_diameter_mm
            final_x = round(thr.nominal_diameter_mm, 3)
            approach_x = round(max(2.0, thr.nominal_diameter_mm - 2.0 * h1_mm - 2.0), 3)

        # Conservative threading RPM capped at 1200 RPM for Z-axis sync safety
        thr_rpm = min(1200, _rpm_for_vc(cp["vc_thread"], thr.nominal_diameter_mm, max_css_rpm))
        z_start = round(thr.z_start_mm + z_shift, 4)
        z_end = round(thr.z_end_mm + z_shift, 4)

        threads_ctx.append({
            "id": thr.id,
            "thread_spec": thr.thread_spec,
            "tool_station": tt.station,
            "tool_description": tt.description,
            "rpm": thr_rpm,
            "approach_x_diam_mm": approach_x,
            "z_start_mm": z_start,
            "z_end_mm": z_end,
            "final_x_diam_mm": final_x,
            "thread_height_um": thread_height_um,
            "first_doc_um": first_doc_um,
            "min_doc_um": min_doc_um,
            "finish_allow_mm": 0.05,
            "pitch_mm": thr.pitch_mm,
        })
        operations.append(f"Draadsnijden {thr.id}: {thr.thread_spec} (G76 onder G97 S{thr_rpm})")

    env = Environment(undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    tmpl = env.from_string(TEMPLATE_PATH.read_text(encoding="utf-8"))
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    rendered = tmpl.render(
        pgm_number=pgm_number,
        pgm_name=f"{_sanitize_pgm_name(spec.part_name)}_OP1",
        part_name=spec.part_name,
        revision=spec.revision,
        material=spec.material,
        machine_profile_id=profile.id,
        raw_od_mm=raw_od,
        saw_length_mm=saw_len,
        total_length_mm=val.total_length_mm,
        work_offset=profile.default_work_offset,
        generated_at=now_iso,
        warnings=warnings,
        max_css_rpm=max_css_rpm,
        spindle_cw=profile.spindle_cw,
        spindle_stop=profile.spindle_stop,
        coolant_on=profile.coolant_on,
        coolant_off=profile.coolant_off,
        safe_tool_change_code=profile.safe_tool_change_code,
        program_end=profile.program_end,
        facing=facing,
        od_rough=od_rough,
        od_finish=od_finish,
        od_profile=od_profile,
        center_drill=center_drill,
        id_profile=id_profile,
        id_turn=id_turn,
        grooves=grooves_ctx,
        threads=threads_ctx,
    )

    # Post-render hard safety gate (G50 before every G96, no G96 on G76)
    _assert_turning_nc_invariants(rendered, max_css_rpm)

    return TurningNCResult(
        filename="program_op1_turn.nc",
        machine_profile_id=profile.id,
        machine_name=profile.name,
        dialect=profile.dialect,
        max_css_rpm=max_css_rpm,
        raw_od_mm=raw_od,
        saw_length_mm=saw_len,
        total_length_mm=val.total_length_mm,
        code=rendered,
        line_count=len(rendered.splitlines()),
        warnings=warnings,
        operations=operations,
    )
