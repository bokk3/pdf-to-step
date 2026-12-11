"""v6.0c Deterministic build123d Involute Spur Gear & DIN 5480 External Spline Family (Zero-AI-CAD).

Builds exact B-spline involute flanks (no circular-arc approximation), optional raised hub,
precision bore (H7), optional DIN 6885 keyway, and generates an EN ISO 286 QC inspection plan
with mandatory DIN 3960 / DIN 5480 over-pins measurement (M_dk) and base tangent span (W_k).
"""

from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any

from app.schemas.product_families import (
    FamilyBuildResult,
    FamilyId,
    InvariantCheckResult,
    InvoluteGearSplineParams,
)
from app.schemas.qc_report import QCInspectionPlan, QCSpecItem
from app.services.families._cad_helpers import (
    export_family_artifacts,
    face_cylinder_info,
    is_z_coaxial,
    validate_watertight_solid,
)
from app.services.families.base import ProductFamily
from app.services.families.invariants import compute_gear_metrology, validate_involute_gear_invariants
from app.services.iso286 import lookup_iso286


def build_gear_spline_qc_plan(
    params: InvoluteGearSplineParams,
    job_id: str,
    version: int = 1,
) -> QCInspectionPlan:
    """Deterministic v3.0 QC plan with mandatory M_dk (over-pins) and W_k (base tangent span)."""
    met = compute_gear_metrology(params)
    items: list[QCSpecItem] = []
    b = 1

    # 1. Mandatory M_dk (measurement over two pins — DIN 3960 / DIN 5480)
    mdk = met["m_dk_mm"]
    pin_d = met["measuring_pin_d_mm"]
    tol_mdk = round(max(0.02, 0.015 * params.module_mm), 3)
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_TEETH_MDK",
            label=f"Meetrolmaat M_dk over 2 rollen Ø{pin_d:g} mm ({params.kind})",
            check_type="dimension",
            nominal_mm=mdk,
            tolerance_class=f"0 / -{tol_mdk:g} mm (DIN 5480 / 3960)",
            lower_dev_um=round(-tol_mdk * 1000.0, 1),
            upper_dev_um=0.0,
            min_mm=round(mdk - tol_mdk, 4),
            max_mm=round(mdk, 4),
            suggested_instrument=f"Buitenmicrometer + 2× meetpen Ø{pin_d:g} mm",
            critical=True,
            notes=f"m={params.module_mm:g}, z={params.teeth_count}, α={params.pressure_angle_deg:g}°, x={params.profile_shift_x:g}",
        )
    )
    b += 1

    # 2. Mandatory W_k (base tangent span over k teeth — Wildhaber)
    wk = met["w_k_mm"]
    k_teeth = int(met["span_k_teeth"])
    tol_wk = round(max(0.02, 0.012 * params.module_mm), 3)
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_TEETH_WK",
            label=f"Tandwijdte W_{k_teeth} over {k_teeth} tanden",
            check_type="dimension",
            nominal_mm=wk,
            tolerance_class=f"0 / -{tol_wk:g} mm",
            lower_dev_um=round(-tol_wk * 1000.0, 1),
            upper_dev_um=0.0,
            min_mm=round(wk - tol_wk, 4),
            max_mm=round(wk, 4),
            suggested_instrument="Schijfmicrometer (tandwijdte-micrometer)",
            critical=True,
            notes=f"Steekcirkel d={met['pitch_diam_mm']:g} mm · basiscirkel d_b={met['base_diam_mm']:g} mm",
        )
    )
    b += 1

    # 3. Tip diameter d_a & face width b
    da = met["tip_diam_mm"]
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_TIP_DA",
            label=f"Kopdiameter d_a Ø{da:g} mm",
            check_type="dimension",
            nominal_mm=da,
            tolerance_class="±0.1 mm",
            lower_dev_um=-100.0,
            upper_dev_um=100.0,
            min_mm=round(da - 0.1, 4),
            max_mm=round(da + 0.1, 4),
            suggested_instrument="Schuifmaat / buitenmicrometer",
            critical=False,
        )
    )
    b += 1

    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_WIDTH",
            label=f"Tandbreedte b = {params.face_width_mm:g} mm",
            check_type="dimension",
            nominal_mm=params.face_width_mm,
            tolerance_class="±0.1 mm",
            lower_dev_um=-100.0,
            upper_dev_um=100.0,
            min_mm=round(params.face_width_mm - 0.1, 4),
            max_mm=round(params.face_width_mm + 0.1, 4),
            suggested_instrument="Buitenmicrometer / schuifmaat",
            critical=False,
        )
    )
    b += 1

    # 4. Precision central bore (if bored)
    if params.bore_diameter_mm > 0.0:
        bfit = (params.bore_iso_fit or "H7").strip()
        try:
            lim = lookup_iso286(params.bore_diameter_mm, bfit)
            items.append(
                QCSpecItem(
                    balloon_id=f"QC-{b:02d}",
                    feature_id="F_BORE",
                    label=f"Asboring Ø{params.bore_diameter_mm:g} {bfit}",
                    check_type="dimension",
                    nominal_mm=params.bore_diameter_mm,
                    tolerance_class=bfit,
                    lower_dev_um=lim.lower_dev_um,
                    upper_dev_um=lim.upper_dev_um,
                    min_mm=lim.min_mm,
                    max_mm=lim.max_mm,
                    suggested_instrument="3-punts binnenmicrometer / pasdoorn",
                    critical=True,
                    notes="XCAF Rood — kritische aspassing",
                )
            )
            b += 1
        except ValueError:
            pass

    # 5. Optional DIN 6885 keyway
    if params.keyway_width_mm and params.keyway_depth_mm:
        kw = params.keyway_width_mm
        items.append(
            QCSpecItem(
                balloon_id=f"QC-{b:02d}",
                feature_id="F_KEYWAY",
                label=f"Spiebaan DIN 6885 breedte {kw:g} JS9 (diepte {params.keyway_depth_mm:g} mm)",
                check_type="dimension",
                nominal_mm=kw,
                tolerance_class="JS9 (±0.018 mm)",
                lower_dev_um=-18.0,
                upper_dev_um=18.0,
                min_mm=round(kw - 0.018, 4),
                max_mm=round(kw + 0.018, 4),
                suggested_instrument="Eindmaten / spiebaankaliber",
                critical=True,
            )
        )
        b += 1

    # 6. Circular runout of pitch circle relative to bore datum A
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_RUNOUT",
            label="Rondloop vertanding t.o.v. boring A (↗ 0.025 mm)",
            check_type="visual",
            nominal_mm=0.0,
            min_mm=0.0,
            max_mm=0.025,
            tolerance_class="ISO 1328 / DIN 5480",
            suggested_instrument="Meetklok op opspandoorn + meetpen",
            critical=True,
        )
    )

    return QCInspectionPlan(
        job_id=job_id,
        version=version,
        part_name=params.part_name,
        material=params.material,
        general_tolerance="ISO 2768-mK / DIN 5480",
        items=items,
    )


def _build_gear_outline_wire(params: InvoluteGearSplineParams):
    """Build exact single-wire closed B-spline involute gear/spline outline in the XY plane."""
    from build123d import Edge, Vector, Wire

    met = compute_gear_metrology(params)
    z = params.teeth_count
    r_p = met["pitch_diam_mm"] / 2.0
    r_b = met["base_diam_mm"] / 2.0
    r_a = met["tip_diam_mm"] / 2.0
    r_f = met["root_diam_mm"] / 2.0
    alpha = math.radians(params.pressure_angle_deg)
    inv_alpha = math.tan(alpha) - alpha
    # Half angular tooth thickness on pitch circle
    half_tooth_pitch_ang = (math.pi / (2.0 * z)) + (2.0 * params.profile_shift_x * math.tan(alpha)) / z
    # Half angular tooth thickness at base circle
    half_tooth_base_ang = half_tooth_pitch_ang + inv_alpha

    # Parameter t where r(t) = r_b * sqrt(1 + t^2)
    r_start = max(r_b, r_f)
    t_start = math.sqrt(max(0.0, (r_start / r_b) ** 2 - 1.0)) if r_start > r_b else 0.0
    t_end = math.sqrt(max(1e-6, (r_a / r_b) ** 2 - 1.0))

    n_samples = 11
    ts = [t_start + (t_end - t_start) * i / (n_samples - 1) for i in range(n_samples)]

    def involute_polar(t: float) -> tuple[float, float]:
        r = r_b * math.sqrt(1.0 + t * t)
        phi = t - math.atan(t)
        return r, phi

    def xy(r: float, ang: float) -> Vector:
        return Vector(r * math.cos(ang), r * math.sin(ang), 0.0)

    pitch_step = 2.0 * math.pi / z
    edges: list[Edge] = []

    for k in range(z):
        center_ang = k * pitch_step
        next_center_ang = (k + 1) * pitch_step

        # Right flank of tooth k (rising from root/base to tip, angle = center_ang - half_tooth_base_ang + phi)
        r_pts = [xy(r, center_ang - half_tooth_base_ang + phi) for r, phi in (involute_polar(t) for t in ts)]
        # Left flank of tooth k (falling from tip to root/base, angle = center_ang + half_tooth_base_ang - phi)
        l_pts = [xy(r, center_ang + half_tooth_base_ang - phi) for r, phi in (involute_polar(t) for t in reversed(ts))]

        # Root point on right side of tooth k
        ang_r_root = center_ang - half_tooth_base_ang + (involute_polar(ts[0])[1])
        ang_l_root = center_ang + half_tooth_base_ang - (involute_polar(ts[0])[1])
        ang_next_r_root = next_center_ang - half_tooth_base_ang + (involute_polar(ts[0])[1])

        # 1) Radial root stub if r_f < r_b
        if r_f < r_b - 1e-4:
            edges.append(Edge.make_line(xy(r_f, ang_r_root), r_pts[0]))

        # 2) Right involute flank (exact OCCT B-spline!)
        edges.append(Edge.make_spline(r_pts))

        # 3) Tip circular arc between right tip and left tip
        ang_r_tip = center_ang - half_tooth_base_ang + involute_polar(ts[-1])[1]
        ang_l_tip = center_ang + half_tooth_base_ang - involute_polar(ts[-1])[1]
        ang_tip_mid = 0.5 * (ang_r_tip + ang_l_tip)
        if (l_pts[0] - r_pts[-1]).length > 1e-4:
            edges.append(Edge.make_three_point_arc(r_pts[-1], xy(r_a, ang_tip_mid), l_pts[0]))

        # 4) Left involute flank (exact OCCT B-spline!)
        edges.append(Edge.make_spline(l_pts))

        # 5) Radial root stub down to r_f if r_f < r_b
        if r_f < r_b - 1e-4:
            edges.append(Edge.make_line(l_pts[-1], xy(r_f, ang_l_root)))

        # 6) Root circular arc to next tooth's right root point
        ang_root_mid = 0.5 * (ang_l_root + ang_next_r_root)
        p_root_a = xy(r_f, ang_l_root) if r_f < r_b - 1e-4 else l_pts[-1]
        p_root_b = xy(r_f, ang_next_r_root) if r_f < r_b - 1e-4 else xy(r_start, ang_next_r_root)
        r_arc = r_f if r_f < r_b - 1e-4 else r_start
        if (p_root_b - p_root_a).length > 1e-4:
            edges.append(Edge.make_three_point_arc(p_root_a, xy(r_arc, ang_root_mid), p_root_b))

    return Wire(edges)


class InvoluteGearSplineFamily(ProductFamily[InvoluteGearSplineParams]):
    family_id = FamilyId.INVOLUTE_GEAR_SPLINE
    display_name = "Tandwiel & DIN 5480 Spline (Exacte Evolvente)"
    description = (
        "Deterministische B-spline evolvente tandwielen en DIN 5480 spie-assen met naaf, "
        "H7-asboring, DIN 6885 spiebaan en verplichte M_dk / W_k QC-meetwaarden."
    )
    params_model = InvoluteGearSplineParams

    def validate_invariants(self, params: InvoluteGearSplineParams) -> InvariantCheckResult:
        return validate_involute_gear_invariants(params)

    def build_step(
        self,
        params: InvoluteGearSplineParams,
        job_id: str,
        output_dir: Path,
    ) -> FamilyBuildResult:
        inv = self.validate_invariants(params)
        if not inv.is_valid:
            err_msg = "; ".join(v.message for v in inv.violations if v.severity == "ERROR")
            raise ValueError(f"Geometrie-invariant geschonden: {err_msg}")

        from build123d import Align, Box, Cylinder, Face as BFace, Pos, extrude

        wire = _build_gear_outline_wire(params)
        gear_face = BFace(wire)
        solid = extrude(gear_face, amount=params.face_width_mm, dir=(0, 0, 1))

        total_h = params.face_width_mm
        if params.hub_od_mm > 0.0 and params.hub_extension_mm > 0.0:
            hub = Pos(0, 0, params.face_width_mm - 0.2) * Cylinder(
                params.hub_od_mm / 2.0,
                params.hub_extension_mm + 0.2,
                align=(Align.CENTER, Align.CENTER, Align.MIN),
            )
            solid = solid.fuse(hub)
            total_h = params.face_width_mm + params.hub_extension_mm

        if params.bore_diameter_mm > 0.0:
            bore = Pos(0, 0, -1.0) * Cylinder(
                params.bore_diameter_mm / 2.0,
                total_h + 2.0,
                align=(Align.CENTER, Align.CENTER, Align.MIN),
            )
            solid = solid.cut(bore)

            if params.keyway_width_mm and params.keyway_depth_mm:
                r_bore = params.bore_diameter_mm / 2.0
                kw_box = Pos(0, r_bore + params.keyway_depth_mm / 2.0 - 0.5, -1.0) * Box(
                    params.keyway_width_mm,
                    params.keyway_depth_mm + 1.0,
                    total_h + 2.0,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                )
                solid = solid.cut(kw_box)

        metrics = validate_watertight_solid(solid)

        # XCAF semantic face coloring: precision bore = tight_fit (Red), top/bottom faces = fine_finish
        r_bore = params.bore_diameter_mm / 2.0

        def _classify_face(ocp_face: Any) -> str | None:
            if params.bore_diameter_mm > 0.0:
                cyl = face_cylinder_info(ocp_face)
                if cyl is not None:
                    r, loc, d = cyl
                    if is_z_coaxial(loc, d) and abs(r - r_bore) < 0.08:
                        return "tight_fit"
            return None

        step_path, glb_path, _counts, _step_inv = export_family_artifacts(
            metrics.solid,
            output_dir,
            part_name=params.part_name,
            face_classifier=_classify_face,
            linear_deflection=0.15,
        )

        qc = build_gear_spline_qc_plan(params, job_id=job_id)
        (output_dir / "qc_plan.json").write_text(qc.model_dump_json(indent=2), encoding="utf-8")

        met = compute_gear_metrology(params)
        (output_dir / "gear_metrology.json").write_text(json.dumps(met, indent=2), encoding="utf-8")

        warnings = [v.message for v in inv.violations if v.severity == "WARNING"]
        route = (
            "Op 1 Draaibank (blank + H7 boring) → Op 2 Tandwiel-frezen / draadvonken (EDM) / steken"
            if params.bore_diameter_mm > 0.0
            else "Op 1 Draaibank → Op 2 4-As / Hobben / Draadvonken (DIN 5480)"
        )
        return FamilyBuildResult(
            build_id="fam_" + uuid.uuid4().hex[:12],
            job_id=job_id,
            family_id=self.family_id,
            step_filename=step_path.name,
            glb_filename=glb_path.name,
            volume_mm3=metrics.volume_mm3,
            bbox_mm=metrics.bbox_mm,
            recommended_route=route,
            warnings=warnings,
        )
