"""Deterministic build123d Precision Flange & Bearing Hub Product Family (SPEC_V5_0 §3.1)."""

from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any

from app.schemas.product_families import (
    FamilyBuildResult,
    FamilyId,
    FlangeHubParams,
    InvariantCheckResult,
)
from app.schemas.qc_report import QCInspectionPlan, QCSpecItem
from app.services.families._cad_helpers import (
    export_family_artifacts,
    face_cylinder_info,
    is_z_coaxial,
    validate_watertight_solid,
)
from app.services.families.base import ProductFamily
from app.services.families.invariants import validate_flange_hub_invariants
from app.services.iso286 import lookup_iso286


def build_flange_hub_qc_plan(params: FlangeHubParams, job_id: str, version: int = 1) -> QCInspectionPlan:
    """Build deterministic EN ISO 286 QC inspection plan for a Precision Flange / Bearing Hub."""
    items: list[QCSpecItem] = []
    b = 1

    # 1. Bearing / central bore with ISO fit (e.g. H7)
    bore_fit = (params.bore_iso_fit or "").strip() or None
    if bore_fit:
        lim = lookup_iso286(params.bore_diameter_mm, bore_fit)
        items.append(
            QCSpecItem(
                balloon_id=f"QC-{b:02d}",
                feature_id="F_BORE",
                label=f"Lagerzitting / Pasboring Ø{params.bore_diameter_mm:g} {bore_fit}",
                check_type="dimension",
                nominal_mm=params.bore_diameter_mm,
                tolerance_class=bore_fit,
                lower_dev_um=lim.lower_dev_um,
                upper_dev_um=lim.upper_dev_um,
                min_mm=lim.min_mm,
                max_mm=lim.max_mm,
                suggested_instrument="Driepuntsbinnenmicrometer",
                critical=True,
                notes="XCAF Rood — kritische passing",
            )
        )
    else:
        items.append(
            QCSpecItem(
                balloon_id=f"QC-{b:02d}",
                feature_id="F_BORE",
                label=f"Boring Ø{params.bore_diameter_mm:g}",
                check_type="dimension",
                nominal_mm=params.bore_diameter_mm,
                tolerance_class="ISO 2768-mK",
                lower_dev_um=-200.0,
                upper_dev_um=200.0,
                min_mm=round(params.bore_diameter_mm - 0.2, 4),
                max_mm=round(params.bore_diameter_mm + 0.2, 4),
                suggested_instrument="Schuifmaat / binnenmicrometer",
                critical=False,
            )
        )
    b += 1

    # 2. Optional pilot spigot OD (e.g. g6)
    if params.pilot_spigot_od_mm and params.pilot_spigot_height_mm > 0.0:
        pfit = (params.pilot_iso_fit or "g6").strip()
        lim = lookup_iso286(params.pilot_spigot_od_mm, pfit)
        items.append(
            QCSpecItem(
                balloon_id=f"QC-{b:02d}",
                feature_id="F_PILOT",
                label=f"Centreerkraag Ø{params.pilot_spigot_od_mm:g} {pfit}",
                check_type="dimension",
                nominal_mm=params.pilot_spigot_od_mm,
                tolerance_class=pfit,
                lower_dev_um=lim.lower_dev_um,
                upper_dev_um=lim.upper_dev_um,
                min_mm=lim.min_mm,
                max_mm=lim.max_mm,
                suggested_instrument="Buitenmicrometer",
                critical=True,
                notes="XCAF Rood — centreerpassing",
            )
        )
        b += 1

    # 3. Flange OD & Total Height
    for fid, lbl, nom, tol in (
        ("F_OD", f"Flens buitendiameter Ø{params.outer_diameter_mm:g}", params.outer_diameter_mm, 0.2),
        ("F_FLANGE_T", f"Flensdikte {params.flange_thickness_mm:g} mm", params.flange_thickness_mm, 0.1),
        ("F_HEIGHT", f"Totale hoogte {params.total_height_mm:g} mm", params.total_height_mm, 0.15),
    ):
        items.append(
            QCSpecItem(
                balloon_id=f"QC-{b:02d}",
                feature_id=fid,
                label=lbl,
                check_type="dimension",
                nominal_mm=nom,
                tolerance_class=f"±{tol:g} mm",
                lower_dev_um=-tol * 1000.0,
                upper_dev_um=tol * 1000.0,
                min_mm=round(nom - tol, 4),
                max_mm=round(nom + tol, 4),
                suggested_instrument="Schuifmaat / hoogtemeter",
                critical=False,
            )
        )
        b += 1

    # 4. Bolt circle holes / threads
    if params.bolt_thread_spec:
        items.append(
            QCSpecItem(
                balloon_id=f"QC-{b:02d}",
                feature_id="F_BOLTS",
                label=f"{params.bolt_count}× {params.bolt_thread_spec} op PCD Ø{params.pcd_mm:g}",
                check_type="thread_gauge",
                nominal_mm=params.bolt_hole_diam_mm,
                tolerance_class=f"{params.bolt_thread_spec} 6H",
                suggested_instrument="Draadkaliber GO/NO-GO",
                quantity=params.bolt_count,
                critical=True,
                notes="XCAF Blauw — schroefdraad",
            )
        )
    else:
        items.append(
            QCSpecItem(
                balloon_id=f"QC-{b:02d}",
                feature_id="F_BOLTS",
                label=f"{params.bolt_count}× Ø{params.bolt_hole_diam_mm:g} op PCD Ø{params.pcd_mm:g}",
                check_type="dimension",
                nominal_mm=params.bolt_hole_diam_mm,
                tolerance_class="±0.15 mm",
                lower_dev_um=-150.0,
                upper_dev_um=150.0,
                min_mm=round(params.bolt_hole_diam_mm - 0.15, 4),
                max_mm=round(params.bolt_hole_diam_mm + 0.15, 4),
                suggested_instrument="Pengatkaliber / schuifmaat",
                quantity=params.bolt_count,
                critical=False,
            )
        )
    b += 1

    # 5. Circular runout check between bore & flange face
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_RUNOUT",
            label="Slag (↗) flensvlak t.o.v. pasboring (datum A)",
            check_type="dimension",
            nominal_mm=0.0,
            tolerance_class="<= 0.02 mm",
            lower_dev_um=0.0,
            upper_dev_um=20.0,
            min_mm=0.0,
            max_mm=0.02,
            suggested_instrument="Meetklok op opspandoorn",
            critical=True,
        )
    )

    return QCInspectionPlan(
        job_id=job_id,
        version=version,
        part_name=params.part_name,
        material=params.material,
        general_tolerance="ISO 2768-mK",
        items=items,
    )


class FlangeHubFamily(ProductFamily[FlangeHubParams]):
    """Deterministic `build123d` Precision Flange & Bearing Hub generator."""

    family_id = FamilyId.PRECISION_FLANGE_HUB
    display_name = "Precisie-Flens & Lagerhuis"
    description = (
        "Deterministische flensplaat met naaf, H7 lagerzitting, optionele g6 centreerkraag "
        "en axiale boutcirkel (doorlopend, verzonken of getapt)."
    )
    params_model = FlangeHubParams
    is_dynamic_safety_part = False

    def validate_invariants(self, params: FlangeHubParams) -> InvariantCheckResult:
        return validate_flange_hub_invariants(params)

    def build_step(
        self,
        params: FlangeHubParams,
        job_id: str,
        output_dir: Path,
    ) -> FamilyBuildResult:
        # 1. INVARIANTS FIRST — never touch OCCT if invalid
        inv = self.validate_invariants(params)
        if not inv.is_valid:
            msgs = "; ".join(f"[{v.code}] {v.message}" for v in inv.violations if v.severity == "ERROR")
            raise ValueError(f"Invariant-validatie mislukt: {msgs}")

        from build123d import (
            Axis,
            BuildLine,
            BuildSketch,
            Cylinder,
            GeomType,
            Location,
            Plane,
            Polyline,
            chamfer,
            fillet,
            make_face,
            revolve,
        )

        warnings: list[str] = [v.message for v in inv.violations if v.severity == "WARNING"]

        r_od = params.outer_diameter_mm / 2.0
        r_hub = params.hub_od_mm / 2.0
        r_bore = params.bore_diameter_mm / 2.0
        t_flange = params.flange_thickness_mm
        h_total = params.total_height_mm
        has_pilot = bool(params.pilot_spigot_od_mm and params.pilot_spigot_height_mm > 0.0)
        r_pilot = float(params.pilot_spigot_od_mm) / 2.0 if has_pilot else 0.0
        h_pilot = float(params.pilot_spigot_height_mm) if has_pilot else 0.0

        # 2. Construct closed 2D (R, Z) revolve contour in XZ half-plane
        pts: list[tuple[float, float]] = []
        if has_pilot:
            pts.extend(
                [
                    (r_bore, -h_pilot),
                    (r_pilot, -h_pilot),
                    (r_pilot, 0.0),
                    (r_od, 0.0),
                ]
            )
        else:
            pts.extend(
                [
                    (r_bore, 0.0),
                    (r_od, 0.0),
                ]
            )

        pts.append((r_od, t_flange))
        if h_total > t_flange + 0.05:
            pts.append((r_hub, t_flange))
            pts.append((r_hub, h_total))
        pts.append((r_bore, h_total))

        rz_plane = Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, -1, 0))
        with BuildSketch(rz_plane) as sk:
            with BuildLine():
                Polyline(pts, close=True)
            make_face()
        part = revolve(sk.sketch, axis=Axis.Z, revolution_arc=360)

        # 3. Safe flange-to-hub transition fillet
        if params.hub_root_fillet_mm > 0.0 and h_total > t_flange + 0.5:
            max_r_z = max(0.2, (h_total - t_flange) * 0.45)
            max_r_rad = max(0.2, (params.pcd_mm - params.bolt_hole_diam_mm - params.hub_od_mm) * 0.40)
            safe_fillet = min(params.hub_root_fillet_mm, max_r_z, max_r_rad)
            if safe_fillet >= 0.3:
                junction_edges = [
                    e
                    for e in part.edges()
                    if e.geom_type == GeomType.CIRCLE
                    and abs(e.center().Z - t_flange) <= 0.1
                    and abs(e.radius - r_hub) <= 0.1
                ]
                if junction_edges:
                    try:
                        part = fillet(junction_edges, radius=safe_fillet)
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(f"Naaf-fillet R{safe_fillet:.1f} overgeslagen: {exc}")

        # 4. Safe lead-in chamfers on bore ends & flange outer rim
        lead_chamfer = min(0.8, (r_hub - r_bore) * 0.15, t_flange * 0.12)
        if lead_chamfer >= 0.25:
            z_lo_bore = -h_pilot if has_pilot else 0.0
            chamf_edges = [
                e
                for e in part.edges()
                if e.geom_type == GeomType.CIRCLE
                and (
                    (abs(e.radius - r_bore) <= 0.1 and (abs(e.center().Z - z_lo_bore) <= 0.1 or abs(e.center().Z - h_total) <= 0.1))
                    or (abs(e.radius - r_od) <= 0.1 and (abs(e.center().Z) <= 0.1 or abs(e.center().Z - t_flange) <= 0.1))
                )
            ]
            if chamf_edges:
                try:
                    part = chamfer(chamf_edges, length=lead_chamfer)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"Afschuining {lead_chamfer:.2f} mm overgeslagen: {exc}")

        # 5. Axial bolt circle (clearance or tapped + optional counterbore)
        r_pcd = params.pcd_mm / 2.0
        r_hole = params.bolt_hole_diam_mm / 2.0
        cut_h = t_flange + h_pilot + 10.0
        z_mid = (t_flange - h_pilot) * 0.5
        cb_r = (
            float(params.counterbore_diam_mm) / 2.0
            if params.counterbore_diam_mm and params.counterbore_diam_mm > params.bolt_hole_diam_mm + 0.2
            else None
        )
        cb_d = (
            min(float(params.counterbore_depth_mm), t_flange - 2.0)
            if (cb_r is not None and params.counterbore_depth_mm and params.counterbore_depth_mm > 0.2)
            else None
        )

        for i in range(params.bolt_count):
            ang = math.radians(i * (360.0 / params.bolt_count))
            cx = r_pcd * math.cos(ang)
            cy = r_pcd * math.sin(ang)
            drill = Location((cx, cy, z_mid)) * Cylinder(radius=r_hole, height=cut_h)
            part = part - drill
            if cb_r is not None and cb_d is not None and cb_d > 0.2:
                cb_cyl = Location((cx, cy, t_flange - cb_d * 0.5 + 0.5)) * Cylinder(
                    radius=cb_r, height=cb_d + 1.0
                )
                part = part - cb_cyl

        # 6. WATERTIGHT B-REP GATE
        metrics = validate_watertight_solid(part)

        # 7. XCAF semantic face coloring + GLB + StepGeometryInventory
        def _classify_face(ocp_face: Any) -> str | None:
            info = face_cylinder_info(ocp_face)
            if info is None:
                return None
            rad, origin, axis_dir = info
            if is_z_coaxial(origin, axis_dir):
                if params.bore_iso_fit and abs(rad - r_bore) <= 0.15:
                    return "tight_fit"
                if has_pilot and params.pilot_iso_fit and abs(rad - r_pilot) <= 0.15:
                    return "tight_fit"
            elif params.bolt_thread_spec and abs(axis_dir[2]) > 0.99:
                dist_from_z = math.hypot(origin[0], origin[1])
                if abs(dist_from_z - r_pcd) <= 0.35 and abs(rad - r_hole) <= 0.15:
                    return "thread"
            return None

        step_path, glb_path, colored_counts, step_inv = export_family_artifacts(
            metrics.solid,
            output_dir,
            part_name=params.part_name,
            face_classifier=_classify_face,
        )

        # Persist QC plan & metadata for downstream v3.0 QC & v4.8 Multi-Setup/Quote
        qc_plan = build_flange_hub_qc_plan(params, job_id=job_id, version=1)
        (output_dir / "family_qc_plan.json").write_text(qc_plan.model_dump_json(indent=1), encoding="utf-8")
        if step_inv is not None:
            (output_dir / "step_inventory.json").write_text(step_inv.model_dump_json(indent=1), encoding="utf-8")

        meta = {
            "family_id": self.family_id.value,
            "part_name": params.part_name,
            "material": params.material,
            "recommended_route": "LATHE_PLUS_3AX",
            "colored_faces": colored_counts,
            "derived_dimensions": inv.derived_dimensions,
            "params": params.model_dump(mode="json"),
        }
        (output_dir / "family_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

        return FamilyBuildResult(
            build_id=f"fb_{uuid.uuid4().hex[:10]}",
            job_id=job_id,
            family_id=self.family_id,
            step_filename=step_path.name,
            glb_filename=glb_path.name if glb_path.is_file() else None,
            volume_mm3=metrics.volume_mm3,
            bbox_mm=metrics.bbox_mm,
            recommended_route="LATHE_PLUS_3AX",
            warnings=warnings,
        )
