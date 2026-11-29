"""Deterministic engineering invariants & analytical FEM pre-estimator (v5.0).

Runs BEFORE any `build123d` / Open CASCADE call so invalid geometry (overlapping
spokes, bolt holes breaking into centerbore, negative wall thickness, broken
ETRTO geometry) is rejected cleanly with actionable engineering feedback.

Also provides a zero-dependency analytical stress pre-estimator (`method="analytical_precheck"`)
for immediate design feedback and graceful fallback when `gmsh`/`ccx` are absent.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional, Union

from app.schemas.product_families import (
    FEM_MANDATORY_DISCLAIMER,
    FamilyId,
    FemLoadCase,
    FemPrecheckReport,
    FlangeHubParams,
    InvariantCheckResult,
    InvariantViolation,
    MonoblockWheelParams,
    OpenImpellerParams,
)

DEFAULT_ETRTO_PATH = Path(__file__).resolve().parents[4] / "data/etrto_rim_profiles.json"
FamilyParamsUnion = Union[FlangeHubParams, MonoblockWheelParams, OpenImpellerParams]


def load_etrto_data(path: Optional[Path] = None) -> dict[str, Any]:
    p = path or DEFAULT_ETRTO_PATH
    return json.loads(p.read_text(encoding="utf-8"))


def lookup_fem_material(material_name: str, data: Optional[dict[str, Any]] = None) -> dict[str, float]:
    cfg = data or load_etrto_data()
    mats = cfg["fem_materials"]
    if material_name in mats:
        return mats[material_name]
    low = material_name.lower()
    for name, props in mats.items():
        if name.lower() in low or any(tok in low for tok in name.lower().replace("(", " ").replace(")", " ").split()):
            return props
    return mats["AlMgSi1 (6082-T6)"]


# ---------------------------------------------------------------------------
# 1. Precision Flange & Bearing Hub Invariants
# ---------------------------------------------------------------------------
def validate_flange_hub_invariants(p: FlangeHubParams) -> InvariantCheckResult:
    violations: list[InvariantViolation] = []
    min_edge_margin = max(4.0, 0.75 * p.bolt_hole_diam_mm)

    if p.total_height_mm < p.flange_thickness_mm:
        violations.append(
            InvariantViolation(
                code="FLANGE_HEIGHT_LT_THICKNESS",
                severity="ERROR",
                field="total_height_mm",
                message=f"Totale hoogte ({p.total_height_mm} mm) is kleiner dan flensdikte ({p.flange_thickness_mm} mm).",
                suggested_fix=f"Verhoog total_height_mm naar minstens {p.flange_thickness_mm + 5.0:.1f} mm.",
            )
        )

    if p.hub_od_mm >= p.outer_diameter_mm - 6.0:
        violations.append(
            InvariantViolation(
                code="HUB_OD_TOO_CLOSE_TO_FLANGE_OD",
                severity="ERROR",
                field="hub_od_mm",
                message=f"Naafdiameter ({p.hub_od_mm} mm) laat te weinig flensrand over binnen OD ({p.outer_diameter_mm} mm).",
                suggested_fix="Verklein hub_od_mm of vergroot outer_diameter_mm.",
            )
        )

    hub_wall = (p.hub_od_mm - p.bore_diameter_mm) / 2.0
    if hub_wall < 4.0:
        violations.append(
            InvariantViolation(
                code="THIN_HUB_WALL",
                severity="ERROR",
                field="bore_diameter_mm",
                message=f"Naafwanddikte ({hub_wall:.2f} mm) is kleiner dan het veilige minimum van 4.0 mm.",
                suggested_fix=f"Vergroot hub_od_mm naar minstens {p.bore_diameter_mm + 10.0:.1f} mm.",
            )
        )

    outer_edge_margin = (p.outer_diameter_mm - p.pcd_mm - p.bolt_hole_diam_mm) / 2.0
    if outer_edge_margin < min_edge_margin:
        violations.append(
            InvariantViolation(
                code="BOLT_OUTER_EDGE_TOO_THIN",
                severity="ERROR",
                field="pcd_mm",
                message=(
                    f"Randafstand boutgaten tot buitendiameter ({outer_edge_margin:.2f} mm) < "
                    f"minimum {min_edge_margin:.2f} mm."
                ),
                suggested_fix=f"Vergroot outer_diameter_mm naar minstens {p.pcd_mm + p.bolt_hole_diam_mm + 2*min_edge_margin:.1f} mm.",
            )
        )

    inner_hub_clearance = (p.pcd_mm - p.bolt_hole_diam_mm - p.hub_od_mm) / 2.0
    if inner_hub_clearance < 2.0 + p.hub_root_fillet_mm:
        violations.append(
            InvariantViolation(
                code="BOLT_COLLIDES_WITH_HUB_FILLET",
                severity="ERROR",
                field="pcd_mm",
                message=(
                    f"Boutgaten op PCD {p.pcd_mm} mm raken de naafovergang/fillet "
                    f"(vrijloop {inner_hub_clearance:.2f} mm < {2.0 + p.hub_root_fillet_mm:.2f} mm)."
                ),
                suggested_fix="Vergroot pcd_mm of verklein hub_od_mm / hub_root_fillet_mm.",
            )
        )

    # Check chord spacing between adjacent bolt holes
    chord = p.pcd_mm * math.sin(math.pi / p.bolt_count)
    if chord < p.bolt_hole_diam_mm * 2.0:
        violations.append(
            InvariantViolation(
                code="BOLT_SPACING_TOO_TIGHT",
                severity="ERROR",
                field="bolt_count",
                message=f"Hartafstand tussen boutgaten ({chord:.2f} mm) is te klein voor Ø{p.bolt_hole_diam_mm} mm.",
                suggested_fix="Verlaag bolt_count of vergroot pcd_mm.",
            )
        )

    if p.pilot_spigot_od_mm is not None and p.pilot_spigot_height_mm > 0.0:
        if p.pilot_spigot_od_mm <= p.bore_diameter_mm + 6.0:
            violations.append(
                InvariantViolation(
                    code="PILOT_SPIGOT_TOO_THIN",
                    severity="ERROR",
                    field="pilot_spigot_od_mm",
                    message="Centreerkraag heeft minder dan 3.0 mm wanddikte rondom de boring.",
                )
            )

    has_error = any(v.severity == "ERROR" for v in violations)
    return InvariantCheckResult(
        family_id=FamilyId.PRECISION_FLANGE_HUB,
        is_valid=not has_error,
        violations=violations,
        derived_dimensions={
            "hub_wall_mm": round(hub_wall, 3),
            "bolt_outer_edge_margin_mm": round(outer_edge_margin, 3),
            "bolt_chord_spacing_mm": round(chord, 3),
        },
    )


# ---------------------------------------------------------------------------
# 2. Custom Monoblock Wheel / Wheel Center Invariants (ETRTO)
# ---------------------------------------------------------------------------
def validate_monoblock_wheel_invariants(p: MonoblockWheelParams) -> InvariantCheckResult:
    violations: list[InvariantViolation] = []

    bead_seat_diam_mm = round(p.rim_diameter_inch * 25.4, 2)
    rim_od_mm = round(bead_seat_diam_mm + 35.0, 2)  # 2 * 17.5 mm J-flange height
    inner_barrel_id_mm = round(bead_seat_diam_mm - 2.0 * (18.0 + p.barrel_wall_mm), 2)
    rim_width_mm = round(p.rim_width_j * 25.4 + 25.4, 2)

    # 1. Centerbore vs. PCD lug wall
    lug_to_cb_wall = (p.pcd_mm - p.lug_hole_diam_mm - p.centerbore_mm) / 2.0
    if lug_to_cb_wall < 6.0:
        violations.append(
            InvariantViolation(
                code="LUG_BREAKS_INTO_CENTERBORE",
                severity="ERROR",
                field="centerbore_mm",
                message=(
                    f"Wanddikte tussen wielboutgaten (PCD {p.pcd_mm}) en naafgat (Ø{p.centerbore_mm}) "
                    f"is slechts {lug_to_cb_wall:.2f} mm (minimum 6.0 mm)."
                ),
                suggested_fix="Verklein centerbore_mm of kies een grotere PCD.",
            )
        )

    # 2. Lug holes must stay safely inside hub pad OD
    lug_outer_margin = (p.hub_od_mm - p.pcd_mm - p.lug_hole_diam_mm) / 2.0
    if lug_outer_margin < 6.0:
        violations.append(
            InvariantViolation(
                code="LUG_OUTSIDE_HUB_PAD",
                severity="ERROR",
                field="hub_od_mm",
                message=(
                    f"Randafstand wielboutgaten tot naaf-buitendiameter ({lug_outer_margin:.2f} mm) < 6.0 mm."
                ),
                suggested_fix=f"Vergroot hub_od_mm naar minstens {p.pcd_mm + p.lug_hole_diam_mm + 14.0:.1f} mm.",
            )
        )

    # 3. Spoke root overlap around hub circumference
    hub_circumference = math.pi * p.hub_od_mm
    total_spoke_root_arc = p.spoke_count * p.spoke_width_root_mm
    if total_spoke_root_arc >= hub_circumference * 0.90:
        violations.append(
            InvariantViolation(
                code="SPOKES_OVERLAP_AT_HUB",
                severity="ERROR",
                field="spoke_count",
                message=(
                    f"{p.spoke_count} spaken × {p.spoke_width_root_mm} mm = {total_spoke_root_arc:.1f} mm "
                    f"overschrijdt 90% van naafomtrek ({hub_circumference:.1f} mm)."
                ),
                suggested_fix="Verlaag spoke_count of verklein spoke_width_root_mm.",
            )
        )

    # 4. Offset (ET) must place mounting pad physically inside barrel width
    max_safe_et = (rim_width_mm / 2.0) - (p.mounting_pad_thickness_mm / 2.0) - 8.0
    if abs(p.offset_et_mm) > max_safe_et:
        violations.append(
            InvariantViolation(
                code="OFFSET_ET_OUTSIDE_BARREL",
                severity="ERROR",
                field="offset_et_mm",
                message=(
                    f"Inbouwdiepte ET{p.offset_et_mm:g} valt buiten de fysieke velgbreedte "
                    f"({rim_width_mm:.1f} mm; max |ET| = {max_safe_et:.1f} mm)."
                ),
                suggested_fix=f"Kies offset_et_mm binnen [-{max_safe_et:.0f}, +{max_safe_et:.0f}] mm.",
            )
        )

    # 5. Brake caliper radial clearance vs. inner barrel ID
    inner_barrel_radius = inner_barrel_id_mm / 2.0
    if p.brake_caliper_clearance_radius_mm > inner_barrel_radius - 3.0:
        violations.append(
            InvariantViolation(
                code="BRAKE_CALIPER_INTERFERENCE",
                severity="ERROR",
                field="brake_caliper_clearance_radius_mm",
                message=(
                    f"Remklauw-vrijloopradius ({p.brake_caliper_clearance_radius_mm} mm) past niet "
                    f"in binnenton-radius ({inner_barrel_radius:.1f} mm; 3 mm veiligheidsmarge vereist)."
                ),
                suggested_fix=f"Kies een grotere velgdiameter (>{p.rim_diameter_inch}\") of kleinere remklauwradius.",
            )
        )

    # 6. Thin spoke vibration/CNC warning
    if p.spoke_thickness_mm < 13.0:
        violations.append(
            InvariantViolation(
                code="THIN_SPOKE_WARNING",
                severity="WARNING",
                field="spoke_thickness_mm",
                message=f"Spaakdikte ({p.spoke_thickness_mm} mm) verhoogt trillingsrisico tijdens 5-assig frezen.",
                suggested_fix="Overweeg spoke_thickness_mm >= 14 mm voor stabiel frezen en hogere sterkte.",
            )
        )

    has_error = any(v.severity == "ERROR" for v in violations)
    return InvariantCheckResult(
        family_id=FamilyId.MONOBLOCK_WHEEL,
        is_valid=not has_error,
        violations=violations,
        derived_dimensions={
            "etrto_bead_seat_diam_mm": bead_seat_diam_mm,
            "rim_outer_diam_mm": rim_od_mm,
            "inner_barrel_id_mm": inner_barrel_id_mm,
            "overall_width_mm": rim_width_mm,
            "lug_to_centerbore_wall_mm": round(lug_to_cb_wall, 2),
        },
    )


# ---------------------------------------------------------------------------
# 3. Centrifugal Open Impeller Invariants
# ---------------------------------------------------------------------------
def validate_open_impeller_invariants(p: OpenImpellerParams) -> InvariantCheckResult:
    violations: list[InvariantViolation] = []

    hub_wall = (p.hub_diameter_mm - p.bore_diameter_mm) / 2.0
    keyway_sub = p.keyway_depth_mm or 0.0
    effective_hub_wall = hub_wall - keyway_sub

    if effective_hub_wall < 4.0:
        violations.append(
            InvariantViolation(
                code="IMPELLER_HUB_WALL_TOO_THIN",
                severity="ERROR",
                field="hub_diameter_mm",
                message=(
                    f"Effectieve naafwanddikte boven boring/spiebaan ({effective_hub_wall:.2f} mm) < 4.0 mm."
                ),
                suggested_fix=f"Vergroot hub_diameter_mm naar minstens {p.bore_diameter_mm + 2*(4.5 + keyway_sub):.1f} mm.",
            )
        )

    blade_radial_span = (p.outer_diameter_mm - p.hub_diameter_mm) / 2.0
    if blade_radial_span < 10.0:
        violations.append(
            InvariantViolation(
                code="IMPELLER_BLADE_SPAN_TOO_SHORT",
                severity="ERROR",
                field="outer_diameter_mm",
                message=f"Radiale schoeplengte ({blade_radial_span:.2f} mm) is kleiner dan 10.0 mm.",
            )
        )

    hub_circ = math.pi * p.hub_diameter_mm
    passage_gap = (hub_circ / p.blade_count) - p.blade_thickness_mm
    if passage_gap < 4.0:
        violations.append(
            InvariantViolation(
                code="IMPELLER_BLADE_PASSAGE_UNMACHINABLE",
                severity="ERROR",
                field="blade_count",
                message=(
                    f"Kanaalbreedte tussen schoepen aan de naaf ({passage_gap:.2f} mm) < 4.0 mm "
                    "(te smal voor stabiele frees)."
                ),
                suggested_fix="Verlaag blade_count of vergroot hub_diameter_mm.",
            )
        )

    if p.root_fillet_mm * 2.0 >= passage_gap:
        violations.append(
            InvariantViolation(
                code="IMPELLER_FILLET_OVERLAPS_PASSAGE",
                severity="ERROR",
                field="root_fillet_mm",
                message="Voet-fillet overlapt aangrenzende schoep in het kanaal.",
                suggested_fix=f"Verklein root_fillet_mm tot max {(passage_gap / 2.5):.1f} mm.",
            )
        )

    has_error = any(v.severity == "ERROR" for v in violations)
    return InvariantCheckResult(
        family_id=FamilyId.OPEN_IMPELLER,
        is_valid=not has_error,
        violations=violations,
        derived_dimensions={
            "effective_hub_wall_mm": round(effective_hub_wall, 3),
            "blade_radial_span_mm": round(blade_radial_span, 3),
            "hub_passage_gap_mm": round(passage_gap, 3),
        },
    )


def validate_family_invariants(params: FamilyParamsUnion) -> InvariantCheckResult:
    if isinstance(params, FlangeHubParams):
        return validate_flange_hub_invariants(params)
    if isinstance(params, MonoblockWheelParams):
        return validate_monoblock_wheel_invariants(params)
    if isinstance(params, OpenImpellerParams):
        return validate_open_impeller_invariants(params)
    raise TypeError(f"Unsupported family params type: {type(params).__name__}")


# ---------------------------------------------------------------------------
# 4. Analytical Quick Stress Pre-Estimator (Fallback when Gmsh/CalculiX absent)
# ---------------------------------------------------------------------------
def run_analytical_stress_precheck(
    job_id: str,
    params: FamilyParamsUnion,
    etrto_data: Optional[dict[str, Any]] = None,
) -> FemPrecheckReport:
    """Fast conservative classical-mechanics pre-check (< 1 ms, zero external deps)."""
    mat = lookup_fem_material(params.material, data=etrto_data)
    E_mpa = float(mat["youngs_modulus_mpa"])
    yield_mpa = float(mat["yield_rp02_mpa"])
    density_kg_m3 = float(mat["density_kg_m3"])
    recs: list[str] = []

    if isinstance(params, MonoblockWheelParams):
        # Combined radial + lateral cornering pre-check (fixed-fixed spoke between hub & rim barrel)
        f_static = params.max_wheel_load_kg * 9.81
        dyn_factor = 2.0
        f_design = f_static * dyn_factor
        inner_r = (params.rim_diameter_inch * 25.4 - 2.0 * (18.0 + params.barrel_wall_mm)) / 2.0
        span_mm = max(20.0, inner_r - params.hub_od_mm / 2.0)
        # Rim barrel distributes lateral cornering force (mu=0.7) across ~50% of spokes (min 2.5)
        active_spokes = max(2.5, params.spoke_count * 0.5)
        f_lat_per_spoke = (0.7 * f_design) / active_spokes
        f_rad_per_spoke = f_design / active_spokes
        b = params.spoke_width_root_mm
        h = params.spoke_thickness_mm
        area_mm2 = b * h
        I_mm4 = (b * (h ** 3)) / 12.0
        section_mod_mm3 = (b * (h ** 2)) / 6.0
        # Guided-fixed spoke bending moment under rim ring stiffness (~0.30 * F_lat * L) + radial axial stress
        moment_n_mm = f_lat_per_spoke * (0.30 * span_mm)
        sigma_bend = moment_n_mm / section_mod_mm3
        sigma_axial = f_rad_per_spoke / area_mm2
        sigma_vm = round((sigma_bend + sigma_axial) * 1.35, 2)  # 1.35 root fillet concentration factor
        disp_mm = round((f_lat_per_spoke * (span_mm ** 3)) / (12.0 * E_mpa * I_mm4), 4)
        req_sf = 2.5
        load_case = FemLoadCase(
            name="wheel_radial_cornering_precheck",
            description=f"Conservatieve voorcheck bij {params.max_wheel_load_kg:g} kg wiellast (dyn. factor 2.0x).",
            applied_force_n=round(f_design, 1),
            dynamic_load_factor=dyn_factor,
        )
        family_id = FamilyId.MONOBLOCK_WHEEL
        if yield_mpa / max(0.1, sigma_vm) < req_sf:
            recs.append(
                f"Verhoog spoke_thickness_mm (nu {h} mm) of spoke_width_root_mm (nu {b} mm) om SF >= {req_sf} te halen."
            )

    elif isinstance(params, FlangeHubParams):
        # Annular plate bending approximation under axial load distributed on PCD
        f_design = max(100.0, params.axial_load_n) * 1.5
        arm_mm = max(5.0, (params.pcd_mm - params.hub_od_mm) / 2.0)
        circumf_mm = math.pi * params.hub_od_mm
        t = params.flange_thickness_mm
        sigma_vm = round((6.0 * f_design * arm_mm) / (circumf_mm * (t ** 2)) * 1.25, 2)
        disp_mm = round((f_design * (arm_mm ** 3)) / (3.0 * E_mpa * (circumf_mm * (t ** 3) / 12.0)), 4)
        req_sf = 2.0
        load_case = FemLoadCase(
            name="flange_axial_clamping_precheck",
            description=f"Axiale flensbelasting {params.axial_load_n:g} N op PCD {params.pcd_mm:g} mm (factor 1.5x).",
            applied_force_n=round(f_design, 1),
            dynamic_load_factor=1.5,
        )
        family_id = FamilyId.PRECISION_FLANGE_HUB
        if yield_mpa / max(0.1, sigma_vm) < req_sf:
            recs.append(f"Verhoog flange_thickness_mm (nu {t} mm) of hub_root_fillet_mm.")

    else:
        # Open impeller: centrifugal root tensile stress on blades + rotating disk hoop stress
        omega = (2.0 * math.pi * params.operating_rpm) / 60.0
        r_outer_m = (params.outer_diameter_mm / 2.0) / 1000.0
        r_hub_m = (params.hub_diameter_mm / 2.0) / 1000.0
        # Centrifugal blade root stress: sigma = 0.5 * rho * omega^2 * (R_o^2 - R_h^2)
        sigma_blade_pa = 0.5 * density_kg_m3 * (omega ** 2) * (r_outer_m ** 2 - r_hub_m ** 2)
        # Rotating disk hoop stress approx: 0.41 * rho * omega^2 * R_o^2
        sigma_disk_pa = 0.41 * density_kg_m3 * (omega ** 2) * (r_outer_m ** 2)
        sigma_vm = round((max(sigma_blade_pa, sigma_disk_pa) / 1e6) * 1.4, 2)
        disp_mm = round((sigma_vm / E_mpa) * (params.outer_diameter_mm / 2.0), 4)
        req_sf = 2.5
        load_case = FemLoadCase(
            name="impeller_centrifugal_rpm_precheck",
            description=f"Centrifugaalbelasting bij {params.operating_rpm:g} RPM.",
            rotational_rpm=params.operating_rpm,
            dynamic_load_factor=1.4,
        )
        family_id = FamilyId.OPEN_IMPELLER
        if yield_mpa / max(0.1, sigma_vm) < req_sf:
            recs.append("Verlaag operating_rpm, kies sterker materiaal (bijv. 7075-T6/Ti) of vergroot root_fillet_mm.")

    sf = round(yield_mpa / max(0.01, sigma_vm), 2)
    if sf >= req_sf:
        verdict = "PASS"
    elif sf >= req_sf * 0.72:
        verdict = "WARN"
    else:
        verdict = "FAIL"

    return FemPrecheckReport(
        job_id=job_id,
        family_id=family_id,
        method="analytical_precheck",
        material=params.material,
        load_case=load_case,
        max_von_mises_mpa=sigma_vm,
        yield_strength_mpa=yield_mpa,
        min_safety_factor=sf,
        required_safety_factor=req_sf,
        max_displacement_mm=disp_mm,
        verdict=verdict,
        stress_glb_filename=None,
        recommendations=recs,
        disclaimer=FEM_MANDATORY_DISCLAIMER,
    )
