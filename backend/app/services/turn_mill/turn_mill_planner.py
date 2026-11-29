"""Multi-Process Turn-Mill Setup Planner & Bar-Stock Advisor (SPEC_V4_5 §5.1).

Splits rotational parts into:
- Pure turning: Op 1 (Turning front) [+ Op 1B soft-jaw flip if undercut]
- Split shop (Route A, default 2-axis lathe): Op 1 (CNC Lathe) -> Op 2 (3/5-Axis Mill)
- Integrated Turn-Mill (Route B, C/Y-axis live tooling): Op 1 (Combined Turn-Mill Setup)
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.schemas.part_spec_v3 import PartSpecV3, ProfileValidationResult
from app.services.shop_config import DEFAULTS_DIR
from app.services.tool_library import material_group
from app.services.turn_mill.profile_validator import validate_revolve_profile

LATHE_PROFILES_FILE = "lathe_profiles.json"

_DENSITY_KG_M3: dict[str, float] = {
    "aluminum": 2700.0,
    "steel": 7850.0,
    "stainless": 7930.0,
    "brass_copper": 8500.0,
    "plastic": 1410.0,
    "unknown": 7850.0,
}


class LatheToolSpec(BaseModel):
    station: str
    kind: str
    description: str
    nose_radius_mm: float = 0.0
    min_bore_mm: Optional[float] = None
    width_mm: Optional[float] = None
    angle_deg: Optional[float] = None


class LatheProfile(BaseModel):
    id: str
    name: str
    dialect: Literal["iso_turning"] = "iso_turning"
    file_extension: Literal[".nc"] = ".nc"
    has_live_tooling: bool = False
    has_c_axis: bool = False
    has_y_axis: bool = False
    has_sub_spindle: bool = False
    max_rpm: int = Field(..., gt=0)
    chuck_max_rpm: int = Field(..., gt=0)
    max_swing_mm: float = Field(..., gt=0.0)
    max_turning_length_mm: float = Field(..., gt=0.0)
    bar_feeder_max_od_mm: float = Field(default=65.0, gt=0.0)
    default_chuck_grip_mm: float = Field(default=25.0, ge=0.0)
    default_face_allowance_mm: float = Field(default=1.0, ge=0.0)
    default_parting_blade_mm: float = Field(default=3.0, ge=0.0)
    default_work_offset: str = "G54"
    safe_tool_change_code: str = "G28 U0. W0."
    coolant_on: str = "M08"
    coolant_off: str = "M09"
    spindle_cw: str = "M03"
    spindle_stop: str = "M05"
    program_end: str = "M30"


class LatheProfileLibrary(BaseModel):
    schema_version: str = "1.0"
    profiles: list[LatheProfile] = Field(default_factory=list)
    default_lathe_tools: list[LatheToolSpec] = Field(default_factory=list)


def lathe_profiles_path(settings: Settings | None = None) -> Path:
    s = settings or get_settings()
    direct = s.data_dir / LATHE_PROFILES_FILE
    if direct.is_file():
        return direct
    cfg = s.data_dir / "config" / LATHE_PROFILES_FILE
    if cfg.is_file():
        return cfg
    direct.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DEFAULTS_DIR / LATHE_PROFILES_FILE, direct)
    return direct


def load_lathe_profiles(settings: Settings | None = None) -> LatheProfileLibrary:
    p = lathe_profiles_path(settings)
    return LatheProfileLibrary.model_validate_json(p.read_text(encoding="utf-8"))


def get_lathe_profile(profile_id: str, settings: Settings | None = None) -> LatheProfile | None:
    lib = load_lathe_profiles(settings)
    for prof in lib.profiles:
        if prof.id == profile_id:
            return prof
    return None


class BarStockAdvice(BaseModel):
    stock_type: Literal["cylinder", "tube"]
    raw_od_mm: float
    raw_id_mm: float
    saw_length_mm: float
    finished_length_mm: float
    face_allowance_mm: float
    chuck_grip_mm: float
    parting_blade_mm: float
    bar_feeder_compatible: bool
    raw_mass_kg: float
    finished_mass_kg: float


class TurnMillOperationStep(BaseModel):
    op_code: str  # "OP1", "OP1B", "OP2"
    process: Literal["turning", "milling", "turn_mill"]
    machine_type: str
    machine_profile_id: str
    workholding: str
    description: str
    operations: list[str] = Field(default_factory=list)
    feature_ids: list[str] = Field(default_factory=list)
    stock_allowance_mm: dict[str, float] = Field(default_factory=dict)


class TurnMillSetupPlan(BaseModel):
    route: Literal["pure_turning", "split_lathe_then_mill", "integrated_turn_mill"]
    lathe_profile_id: str
    requires_op1b_flip: bool
    requires_milling_ops: bool
    bar_stock: BarStockAdvice
    steps: list[TurnMillOperationStep] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def plan_turn_mill_setups(
    spec: PartSpecV3,
    *,
    lathe_profile_id: str = "lathe_fanuc_2ax",
    settings: Settings | None = None,
    validation: ProfileValidationResult | None = None,
) -> TurnMillSetupPlan:
    """Build deterministic multi-process Turn-Mill setup plan (Op 1 Turning -> Op 2 Milling / C-Y Turn-Mill)."""
    if spec.revolve_profile is None:
        raise ValueError("plan_turn_mill_setups vereist een revolve_profile.")

    lib = load_lathe_profiles(settings)
    prof = next((p for p in lib.profiles if p.id == lathe_profile_id), lib.profiles[0])

    val = validation or validate_revolve_profile(
        spec.revolve_profile,
        chuck_grip_mm=prof.default_chuck_grip_mm,
        face_allowance_mm=prof.default_face_allowance_mm,
        parting_blade_mm=prof.default_parting_blade_mm,
    )
    if not val.is_valid:
        raise ValueError("Ongeldig RevolveProfile: " + "; ".join(val.errors))

    density = _DENSITY_KG_M3.get(material_group(spec.material), 7850.0)
    raw_od = val.recommended_raw_od_mm
    raw_id = val.recommended_raw_id_mm
    saw_len = val.recommended_saw_length_mm
    raw_vol_mm3 = math.pi * ((raw_od / 2.0) ** 2 - (raw_id / 2.0) ** 2) * saw_len
    raw_mass_kg = round((raw_vol_mm3 * 1e-9) * density, 3)
    fin_mass_kg = round((val.revolved_volume_mm3 * 1e-9) * density, 3)

    bar_advice = BarStockAdvice(
        stock_type=val.recommended_raw_stock_type,
        raw_od_mm=raw_od,
        raw_id_mm=raw_id,
        saw_length_mm=saw_len,
        finished_length_mm=val.total_length_mm,
        face_allowance_mm=prof.default_face_allowance_mm,
        chuck_grip_mm=prof.default_chuck_grip_mm,
        parting_blade_mm=prof.default_parting_blade_mm,
        bar_feeder_compatible=raw_od <= prof.bar_feeder_max_od_mm + 1e-6,
        raw_mass_kg=raw_mass_kg,
        finished_mass_kg=fin_mass_kg,
    )

    turn_ops: list[str] = [
        f"Kopvlakken Z+{prof.default_face_allowance_mm:g} -> Z0.0",
        f"OD ruw- & nadraaien tot Ø{val.max_od_mm:g} mm",
    ]
    if spec.revolve_profile.id_vertices:
        turn_ops.append(f"Centraal voorboren + ID uitdraaien Ø{val.min_id_mm:g} mm")
    for grv in spec.turn_grooves:
        turn_ops.append(f"Steekgroef {grv.id} ({grv.location}, B={grv.width_mm:g} mm op Z={grv.z_start_mm:g})")
    for thr in spec.turn_threads:
        turn_ops.append(f"Draadsnijden {thr.id}: {thr.thread_spec} ({thr.location})")

    mill_ops: list[str] = []
    mill_feat_ids: list[str] = []
    has_radial = False
    for pat in spec.polar_patterns:
        mill_feat_ids.append(pat.id)
        if pat.orientation == "axial":
            desc = f"{pat.count}× Ø{pat.feature.diameter_mm:g}"
            if pat.feature.thread_spec:
                desc += f" ({pat.feature.thread_spec})"
            mill_ops.append(f"Axiale steekcirkel {pat.id}: {desc} op PCD {pat.pcd_mm:g} mm ({pat.face})")
        else:
            has_radial = True
            mill_ops.append(f"Radiale dwarsgaten {pat.id}: {pat.count}× Ø{pat.feature.diameter_mm:g} op Z={pat.z_mm:g}")
    for wf in spec.wrench_flats:
        mill_feat_ids.append(wf.id)
        kind_nl = "zeskant" if wf.kind == "hex" else "sleutelvlakken"
        mill_ops.append(f"Frezen {kind_nl} {wf.id}: SW{wf.across_flats_mm:g} (Z {wf.z_start_mm:g}..{wf.z_end_mm:g})")

    steps: list[TurnMillOperationStep] = []
    notes: list[str] = list(val.warnings)

    allow_dict = {
        "radial_mm": round(max(0.5, (raw_od - val.max_od_mm) / 2.0), 2),
        "z_front_mm": prof.default_face_allowance_mm,
        "chuck_grip_mm": prof.default_chuck_grip_mm,
    }

    if not spec.requires_milling_ops:
        route: Literal["pure_turning", "split_lathe_then_mill", "integrated_turn_mill"] = "pure_turning"
        steps.append(
            TurnMillOperationStep(
                op_code="OP1",
                process="turning",
                machine_type=prof.name,
                machine_profile_id=prof.id,
                workholding="3-klauwplaat harde bekken" if not bar_advice.bar_feeder_compatible else "Spantang / stangenlader",
                description="Draaien voorzijde + contour + groeven/draad",
                operations=turn_ops,
                stock_allowance_mm=allow_dict,
            )
        )
        if val.requires_op1b_flip:
            steps.append(
                TurnMillOperationStep(
                    op_code="OP1B",
                    process="turning",
                    machine_type=prof.name,
                    machine_profile_id=prof.id,
                    workholding="Sub-spindel overname" if prof.has_sub_spindle else "3-klauwplaat zachte uitgedraaide bekken",
                    description="Omspannen achterzijde voor ondersnijding/achterste kopvlak",
                    operations=["Achterzijde op totale lengte vlakken", "Achterwaartse schouder/ondersnijding nabewerken"],
                    stock_allowance_mm={"z_back_mm": prof.default_parting_blade_mm},
                )
            )
    elif prof.has_live_tooling and prof.has_c_axis:
        route = "integrated_turn_mill"
        steps.append(
            TurnMillOperationStep(
                op_code="OP1",
                process="turn_mill",
                machine_type=prof.name,
                machine_profile_id=prof.id,
                workholding="3-klauwplaat / spantang + C/Y-as aangedreven gereedschap",
                description="Gecombineerde Turn-Mill bewerking in één opspanning",
                operations=turn_ops + mill_ops,
                feature_ids=mill_feat_ids,
                stock_allowance_mm=allow_dict,
            )
        )
        if val.requires_op1b_flip:
            steps.append(
                TurnMillOperationStep(
                    op_code="OP1B",
                    process="turning",
                    machine_type=prof.name,
                    machine_profile_id=prof.id,
                    workholding="Sub-spindel overname",
                    description="Achterzijde nabewerken in sub-spindel",
                    operations=["Overname in sub-spindel + achtervlak/afbraamcyclus"],
                    stock_allowance_mm={"z_back_mm": 1.0},
                )
            )
        notes.append("Route B (Turn-Mill C/Y-as): alle draai- en freesbewerkingen gecombineerd op één machine.")
    else:
        route = "split_lathe_then_mill"
        steps.append(
            TurnMillOperationStep(
                op_code="OP1",
                process="turning",
                machine_type=prof.name,
                machine_profile_id=prof.id,
                workholding="3-klauwplaat harde bekken" if not bar_advice.bar_feeder_compatible else "Spantang / 3-klauwplaat",
                description="Op 1 Draaien: volledige rotatiecontour, boring, groeven & schroefdraad",
                operations=turn_ops,
                stock_allowance_mm=allow_dict,
            )
        )
        if val.requires_op1b_flip:
            steps.append(
                TurnMillOperationStep(
                    op_code="OP1B",
                    process="turning",
                    machine_type=prof.name,
                    machine_profile_id=prof.id,
                    workholding="3-klauwplaat zachte bekken",
                    description="Op 1B Omspannen: achterste schouder/lengte afwerken vóór freesopspanning",
                    operations=["Achterzijde op lengte draaien", "Ondersnijding afwerken"],
                    stock_allowance_mm={"z_back_mm": prof.default_parting_blade_mm},
                )
            )
        mill_machine = "hh_tnc640_5ax" if (has_radial or bool(spec.wrench_flats)) else "haas_vf2_3ax"
        mill_label = "5-Assig / 3+2 Freescentrum (indexeerkop)" if (has_radial or spec.wrench_flats) else "3-Assig VMC Freescentrum"
        steps.append(
            TurnMillOperationStep(
                op_code="OP2",
                process="milling",
                machine_type=mill_label,
                machine_profile_id=mill_machine,
                workholding="3-klauwplaat op machinetafel / zachte bekken op centeras",
                description="Op 2 Frezen: steekcirkels, dwarsgaten en/of sleutelvlakken",
                operations=mill_ops,
                feature_ids=mill_feat_ids,
                stock_allowance_mm={"from_preceding_setup": 1.0},
            )
        )
        notes.append("Route A (Gescheiden machinepark): Op 1 op CNC-draaibank, daarna Op 2 op freesbank.")

    if bar_advice.stock_type == "tube":
        notes.append(
            f"Dikwandige buis Ø{raw_od:g}×Ø{raw_id:g} mm aanbevolen (bespaart voorboren en spaanvolume)."
        )

    return TurnMillSetupPlan(
        route=route,
        lathe_profile_id=prof.id,
        requires_op1b_flip=val.requires_op1b_flip,
        requires_milling_ops=spec.requires_milling_ops,
        bar_stock=bar_advice,
        steps=steps,
        notes=notes,
    )
