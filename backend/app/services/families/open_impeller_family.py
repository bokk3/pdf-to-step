"""Deterministic build123d Centrifugal Open Impeller / Rotor Family (SPEC_V5_0 §3.3)."""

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
    OpenImpellerParams,
)
from app.schemas.qc_report import QCInspectionPlan, QCSpecItem
from app.services.families._cad_helpers import (
    export_family_artifacts,
    face_cylinder_info,
    is_z_coaxial,
    validate_watertight_solid,
)
from app.services.families.base import ProductFamily
from app.services.families.invariants import validate_open_impeller_invariants
from app.services.iso286 import lookup_iso286


def build_open_impeller_qc_plan(params: OpenImpellerParams, job_id: str, version: int = 1) -> QCInspectionPlan:
    """Build deterministic EN ISO 286 QC inspection plan for a Centrifugal Open Impeller."""
    items: list[QCSpecItem] = []
    b = 1

    # 1. Central shaft bore H7
    lim = lookup_iso286(params.bore_diameter_mm, params.bore_iso_fit or "H7")
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_BORE",
            label=f"Asboring Ø{params.bore_diameter_mm:g} {params.bore_iso_fit}",
            check_type="dimension",
            nominal_mm=params.bore_diameter_mm,
            tolerance_class=params.bore_iso_fit,
            lower_dev_um=lim.lower_dev_um,
            upper_dev_um=lim.upper_dev_um,
            min_mm=lim.min_mm,
            max_mm=lim.max_mm,
            suggested_instrument="Driepuntsbinnenmicrometer",
            critical=True,
            notes="XCAF Rood — aspassing",
        )
    )
    b += 1

    # 2. Optional DIN 6885 keyway
    if params.keyway_width_mm and params.keyway_depth_mm:
        items.append(
            QCSpecItem(
                balloon_id=f"QC-{b:02d}",
                feature_id="F_KEYWAY",
                label=f"DIN 6885 Spiebaan {params.keyway_width_mm:g} JS9 × diepte {params.keyway_depth_mm:g} mm",
                check_type="dimension",
                nominal_mm=params.keyway_width_mm,
                tolerance_class="JS9",
                lower_dev_um=-18.0,
                upper_dev_um=18.0,
                min_mm=round(params.keyway_width_mm - 0.018, 4),
                max_mm=round(params.keyway_width_mm + 0.018, 4),
                suggested_instrument="Spiebaankaliber / eindmaten",
                critical=True,
            )
        )
        b += 1

    # 3. Outer diameter & total height
    total_h = round(params.backplate_thickness_mm + params.blade_height_mm, 3)
    for fid, lbl, nom, tol in (
        ("F_OD", f"Waaier buitendiameter Ø{params.outer_diameter_mm:g}", params.outer_diameter_mm, 0.15),
        ("F_HEIGHT", f"Totale hoogte {total_h:g} mm", total_h, 0.15),
        ("F_BLADE_T", f"Schoepdikte {params.blade_thickness_mm:g} mm ({params.blade_count}×)", params.blade_thickness_mm, 0.15),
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

    # 4. Dynamic balance / runout check
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_RUNOUT",
            label=f"Radiale slag (↗) waaieromtrek (ontwerptoerental {params.operating_rpm:g} RPM)",
            check_type="dimension",
            nominal_mm=0.0,
            tolerance_class="<= 0.05 mm",
            lower_dev_um=0.0,
            upper_dev_um=50.0,
            min_mm=0.0,
            max_mm=0.05,
            suggested_instrument="Meetklok op doorn / balanceerbank",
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


def _swept_blade_polygon(
    r_in: float,
    r_out: float,
    thickness: float,
    sweep_deg: float,
    samples: int = 11,
) -> list[tuple[float, float]]:
    """Build a guaranteed simple closed 2D polygon for one radial or backward-swept impeller blade."""
    sweep_rad = math.radians(sweep_deg)
    center_pts: list[tuple[float, float]] = []
    for i in range(samples):
        t = i / (samples - 1)
        r = r_in + (r_out - r_in) * t
        theta = sweep_rad * (t ** 1.35)
        center_pts.append((r * math.cos(theta), r * math.sin(theta)))

    half_t = thickness / 2.0
    left_pts: list[tuple[float, float]] = []
    right_pts: list[tuple[float, float]] = []

    for i, (px, py) in enumerate(center_pts):
        if i == 0:
            tx = center_pts[1][0] - px
            ty = center_pts[1][1] - py
        elif i == len(center_pts) - 1:
            tx = px - center_pts[-2][0]
            ty = py - center_pts[-2][1]
        else:
            tx = center_pts[i + 1][0] - center_pts[i - 1][0]
            ty = center_pts[i + 1][1] - center_pts[i - 1][1]
        norm = math.hypot(tx, ty) or 1.0
        nx, ny = -ty / norm, tx / norm
        left_pts.append((px + nx * half_t, py + ny * half_t))
        right_pts.append((px - nx * half_t, py - ny * half_t))

    return left_pts + list(reversed(right_pts))


class OpenImpellerFamily(ProductFamily[OpenImpellerParams]):
    """Deterministic `build123d` Centrifugal Open Impeller / Rotor generator."""

    family_id = FamilyId.OPEN_IMPELLER
    display_name = "Centrifugaal Open Waaier / Rotor"
    description = (
        "Open waaier met achterplaat, centrale pasboring (H7), optionele DIN 6885 spiebaan "
        "en parametrisch achterovergebogen schoepen (0°–55°)."
    )
    params_model = OpenImpellerParams
    is_dynamic_safety_part = True

    def validate_invariants(self, params: OpenImpellerParams) -> InvariantCheckResult:
        return validate_open_impeller_invariants(params)

    def build_step(
        self,
        params: OpenImpellerParams,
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
            Box,
            BuildLine,
            BuildSketch,
            Cylinder,
            Location,
            Plane,
            Polyline,
            Rotation,
            extrude,
            fillet,
            make_face,
            revolve,
        )

        warnings: list[str] = [v.message for v in inv.violations if v.severity == "WARNING"]

        r_od = params.outer_diameter_mm / 2.0
        r_hub = params.hub_diameter_mm / 2.0
        r_bore = params.bore_diameter_mm / 2.0
        t_back = params.backplate_thickness_mm
        h_blade = params.blade_height_mm
        total_h = t_back + h_blade

        # 2. Revolve backplate + central hub
        r_hub_top = max(r_bore + 3.0 + (params.keyway_depth_mm or 0.0), r_hub * 0.88)
        r_hub_top = min(r_hub, r_hub_top)
        rz_plane = Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, -1, 0))
        hub_pts = [
            (r_bore, 0.0),
            (r_od, 0.0),
            (r_od, t_back),
            (r_hub, t_back),
            (r_hub_top, total_h),
            (r_bore, total_h),
        ]
        with BuildSketch(rz_plane) as hsk:
            with BuildLine():
                Polyline(hub_pts, close=True)
            make_face()
        part = revolve(hsk.sketch, axis=Axis.Z, revolution_arc=360)

        # 3. Build one swept blade embedded safely into hub & backplate; fuse all, then trim cleanly to R_od
        r_in = max(r_bore + 2.5, r_hub_top - 3.5)
        r_out = r_od + 4.0
        blade_poly = _swept_blade_polygon(r_in, r_out, params.blade_thickness_mm, params.blade_sweep_angle_deg)
        blade_plane = Plane(origin=(0, 0, t_back - 1.5))
        with BuildSketch(blade_plane) as bsk:
            with BuildLine():
                Polyline(blade_poly, close=True)
            make_face()
        raw_blade = extrude(bsk.sketch, amount=h_blade + 1.5)

        # Polar array & union all protruding blades into backplate+hub (avoids co-cylindrical tangency)
        blades = [Rotation(0, 0, i * (360.0 / params.blade_count)) * raw_blade for i in range(params.blade_count)]
        part = part.fuse(*blades)

        # Trim entire impeller cleanly on outer diameter cylinder R_od
        trim_cyl = Location((0, 0, total_h * 0.5)) * Cylinder(
            radius=r_od, height=total_h + 6.0
        )
        part = part & trim_cyl

        # 4. Safe root fillet on blade-to-backplate junction edges (Z == t_back)
        if params.root_fillet_mm >= 0.5:
            root_edges = [
                e
                for e in part.edges()
                if abs(e.bounding_box().min.Z - t_back) <= 0.15
                and abs(e.bounding_box().max.Z - t_back) <= 0.15
                and e.length > 3.0
                and e.bounding_box().max.X < r_od - 0.2
            ]
            # Exclude circular outer rim and hub rim from straight/curved blade root edges
            blade_root_edges = [
                e
                for e in root_edges
                if math.hypot(e.center().X, e.center().Y) > r_hub * 0.92
                and math.hypot(e.center().X, e.center().Y) < r_od - 0.5
            ]
            if blade_root_edges:
                try:
                    part = fillet(blade_root_edges, radius=min(params.root_fillet_mm, h_blade * 0.25))
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"Schoepvoet-fillet R{params.root_fillet_mm:g} overgeslagen: {exc}")

        # 5. Optional DIN 6885 axial keyway cut along +X
        if params.keyway_width_mm and params.keyway_depth_mm:
            kw_w = float(params.keyway_width_mm)
            kw_d = float(params.keyway_depth_mm)
            slot_len = kw_d + 4.0
            slot_cx = r_bore + kw_d - slot_len * 0.5
            keyway_box = Location((slot_cx, 0.0, total_h * 0.5)) * Box(slot_len, kw_w, total_h + 6.0)
            part = part - keyway_box

        # 6. WATERTIGHT B-REP GATE
        metrics = validate_watertight_solid(part)

        # 7. XCAF semantic face coloring (Red = H7 bore) + GLB + StepGeometryInventory
        def _classify_face(ocp_face: Any) -> str | None:
            info = face_cylinder_info(ocp_face)
            if info is None:
                return None
            rad, origin, axis_dir = info
            if is_z_coaxial(origin, axis_dir) and abs(rad - r_bore) <= 0.15:
                return "tight_fit"
            return None

        step_path, glb_path, colored_counts, step_inv = export_family_artifacts(
            metrics.solid,
            output_dir,
            part_name=params.part_name,
            face_classifier=_classify_face,
            linear_deflection=0.30,
        )

        recommended_route = "LATHE_PLUS_5AX" if params.blade_sweep_angle_deg > 10.0 else "LATHE_PLUS_3AX"

        # Persist QC plan & metadata
        qc_plan = build_open_impeller_qc_plan(params, job_id=job_id, version=1)
        (output_dir / "family_qc_plan.json").write_text(qc_plan.model_dump_json(indent=1), encoding="utf-8")
        if step_inv is not None:
            (output_dir / "step_inventory.json").write_text(step_inv.model_dump_json(indent=1), encoding="utf-8")

        meta = {
            "family_id": self.family_id.value,
            "part_name": params.part_name,
            "material": params.material,
            "recommended_route": recommended_route,
            "requires_5ax_simultaneous": params.blade_sweep_angle_deg > 10.0,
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
            recommended_route=recommended_route,
            warnings=warnings,
        )
