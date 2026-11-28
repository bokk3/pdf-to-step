"""Deterministic build123d Custom Monoblock Wheel / Wheel Center Family (SPEC_V5_0 §3.2)."""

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
    MonoblockWheelParams,
)
from app.schemas.qc_report import QCInspectionPlan, QCSpecItem
from app.services.families._cad_helpers import (
    export_family_artifacts,
    face_cylinder_info,
    is_z_coaxial,
    validate_watertight_solid,
)
from app.services.families.base import ProductFamily
from app.services.families.invariants import (
    DEFAULT_ETRTO_PATH,
    load_etrto_data,
    validate_monoblock_wheel_invariants,
)
from app.services.iso286 import lookup_iso286
from app.services.shop_config import DEFAULTS_DIR


def _load_etrto_safe() -> dict[str, Any]:
    if DEFAULT_ETRTO_PATH.is_file():
        return load_etrto_data(DEFAULT_ETRTO_PATH)
    return load_etrto_data(DEFAULTS_DIR / "etrto_rim_profiles.json")


def build_monoblock_wheel_qc_plan(
    params: MonoblockWheelParams,
    derived: dict[str, float],
    job_id: str,
    version: int = 1,
) -> QCInspectionPlan:
    """Build deterministic EN ISO 286 QC inspection plan for an ETRTO Monoblock Wheel / Center."""
    items: list[QCSpecItem] = []
    b = 1

    # 1. Centerbore H7
    cb_lim = lookup_iso286(params.centerbore_mm, params.centerbore_iso_fit or "H7")
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_CENTERBORE",
            label=f"Naafgat (Centerbore) Ø{params.centerbore_mm:g} {params.centerbore_iso_fit}",
            check_type="dimension",
            nominal_mm=params.centerbore_mm,
            tolerance_class=params.centerbore_iso_fit,
            lower_dev_um=cb_lim.lower_dev_um,
            upper_dev_um=cb_lim.upper_dev_um,
            min_mm=cb_lim.min_mm,
            max_mm=cb_lim.max_mm,
            suggested_instrument="Driepuntsbinnenmicrometer",
            critical=True,
            notes="XCAF Rood — kritische centreerpassing",
        )
    )
    b += 1

    # 2. Lug bolt circle + seat
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_LUGS",
            label=f"{params.lug_count}× wielboutgat Ø{params.lug_hole_diam_mm:g} ({params.lug_seat}) op PCD Ø{params.pcd_mm:g}",
            check_type="dimension",
            nominal_mm=params.lug_hole_diam_mm,
            tolerance_class="±0.15 mm",
            lower_dev_um=-150.0,
            upper_dev_um=150.0,
            min_mm=round(params.lug_hole_diam_mm - 0.15, 4),
            max_mm=round(params.lug_hole_diam_mm + 0.15, 4),
            suggested_instrument="CMM / steekcirkelkaliber",
            quantity=params.lug_count,
            critical=True,
        )
    )
    b += 1

    # 3. ETRTO bead seat diameter & overall width (for monoblock)
    if params.construction == "monoblock":
        bead_d = derived.get("etrto_bead_seat_diam_mm", round(params.rim_diameter_inch * 25.4, 2))
        items.append(
            QCSpecItem(
                balloon_id=f"QC-{b:02d}",
                feature_id="F_BEAD_SEAT",
                label=f"ETRTO Bead Seat Ø{bead_d:g} mm ({params.rim_diameter_inch}\")",
                check_type="dimension",
                nominal_mm=bead_d,
                tolerance_class="±0.40 mm",
                lower_dev_um=-400.0,
                upper_dev_um=400.0,
                min_mm=round(bead_d - 0.4, 3),
                max_mm=round(bead_d + 0.4, 3),
                suggested_instrument="Grote buitenmicrometer / CMM",
                critical=True,
            )
        )
        b += 1

    # 4. Offset ET
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_OFFSET_ET",
            label=f"Inbouwdiepte ET{params.offset_et_mm:g} mm",
            check_type="dimension",
            nominal_mm=params.offset_et_mm,
            tolerance_class="±0.30 mm",
            lower_dev_um=-300.0,
            upper_dev_um=300.0,
            min_mm=round(params.offset_et_mm - 0.3, 3),
            max_mm=round(params.offset_et_mm + 0.3, 3),
            suggested_instrument="Hoogtemeter op vlakplaat",
            critical=True,
        )
    )
    b += 1

    # 5. Radial & lateral runout (JWL/ETRTO shopfloor check)
    items.append(
        QCSpecItem(
            balloon_id=f"QC-{b:02d}",
            feature_id="F_RUNOUT",
            label="Radiale & axiale slag (↗) velgrand t.o.v. naafgat",
            check_type="dimension",
            nominal_mm=0.0,
            tolerance_class="<= 0.15 mm",
            lower_dev_um=0.0,
            upper_dev_um=150.0,
            min_mm=0.0,
            max_mm=0.15,
            suggested_instrument="Meetklok op balanceer-/meetbank",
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


def _make_rect_face_at_radial(
    r_mm: float,
    angle_rad: float,
    z_center: float,
    tangential_width: float,
    axial_thickness: float,
) -> Any:
    """Create a 2D rectangular `build123d.Face` perpendicular to a radial ray at `(r_mm, angle_rad, z_center)`."""
    from build123d import BuildSketch, Plane, Rectangle

    cx = r_mm * math.cos(angle_rad)
    cy = r_mm * math.sin(angle_rad)
    # Plane normal points radially outward (cos, sin, 0); local X is tangential (-sin, cos, 0); local Y is +Z
    pl = Plane(
        origin=(cx, cy, z_center),
        x_dir=(-math.sin(angle_rad), math.cos(angle_rad), 0.0),
        z_dir=(math.cos(angle_rad), math.sin(angle_rad), 0.0),
    )
    with BuildSketch(pl) as sk:
        Rectangle(tangential_width, axial_thickness)
    return sk.sketch.faces()[0]


class MonoblockWheelFamily(ProductFamily[MonoblockWheelParams]):
    """Deterministic `build123d` ETRTO Monoblock Wheel / 2-3 Piece Wheel Center generator."""

    family_id = FamilyId.MONOBLOCK_WHEEL
    display_name = "Custom Monoblock Velg / Velghart"
    description = (
        "ETRTO-conform gesmede monoblock velg of 2-/3-delig velghart met parametrische "
        "spaken (recht, split-Y, concave), naafgat H7, ET-inbouw en ventielgat Ø11.3 mm."
    )
    params_model = MonoblockWheelParams
    is_dynamic_safety_part = True

    def validate_invariants(self, params: MonoblockWheelParams) -> InvariantCheckResult:
        return validate_monoblock_wheel_invariants(params)

    def build_step(
        self,
        params: MonoblockWheelParams,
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
            Cone,
            Cylinder,
            Location,
            Plane,
            Polyline,
            Rotation,
            loft,
            make_face,
            revolve,
        )

        warnings: list[str] = [v.message for v in inv.violations if v.severity == "WARNING"]
        etrto = _load_etrto_safe()
        j_std = etrto["j_flange_standard_mm"]

        flange_h = float(j_std["flange_height_mm"])           # 17.5 mm
        hump_h = float(j_std["hump_height_mm"])               # 1.2 mm
        drop_d = float(j_std["drop_well_depth_mm"])           # 18.0 mm
        valve_d = float(j_std["valve_hole_diameter_mm"])      # 11.3 mm

        bead_r = (params.rim_diameter_inch * 25.4) / 2.0
        rim_outer_r = bead_r + flange_h
        wall = params.barrel_wall_mm
        inner_barrel_r = bead_r - drop_d - wall               # matches inner_barrel_id_mm / 2
        overall_w = params.rim_width_j * 25.4 + 25.4
        half_w = overall_w / 2.0
        j_half = (params.rim_width_j * 25.4) / 2.0
        lip_t = max(wall, 6.5)

        rz_plane = Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, -1, 0))

        # 2. Outer ETRTO barrel (monoblock) OR mounting flange ring (center_only)
        z_mount = params.offset_et_mm
        z_hub_back = z_mount - params.mounting_pad_thickness_mm / 2.0
        z_hub_front = z_mount + params.mounting_pad_thickness_mm / 2.0

        if params.spoke_style == "concave_tapered":
            z_tip = min(half_w - 14.0, max(z_mount + 16.0, half_w - 24.0))
        else:
            z_tip = min(half_w - 16.0, z_mount + 3.0)
        z_tip = max(-half_w + 16.0, min(half_w - 16.0, z_tip))

        if params.construction == "monoblock":
            # Clean closed ETRTO J-profile with inner & outer flanges, 5 deg bead seats, H2 humps & drop-center well
            z_inner_lip = -half_w
            z_outer_lip = half_w
            z_ib_start = -j_half
            z_ob_start = j_half
            bead_w = min(22.0, j_half * 0.24)
            z_ib_end = z_ib_start + bead_w
            z_ob_end = z_ob_start - bead_w
            # Drop well shifted slightly toward outer face (standard mounting side)
            z_well_lo = z_ib_end + 14.0
            z_well_hi = z_ob_end - 18.0
            if z_well_lo >= z_well_hi - 16.0:
                z_well_lo = -12.0
                z_well_hi = 12.0

            well_r_out = bead_r - drop_d
            hump_r = bead_r + hump_h

            barrel_pts = [
                # Outer profile (inner lip -> outer lip)
                (rim_outer_r, z_inner_lip),
                (rim_outer_r, z_inner_lip + lip_t),
                (bead_r, z_ib_start),
                (bead_r - 1.2, z_ib_end - 3.0),
                (hump_r, z_ib_end),
                (well_r_out, z_well_lo),
                (well_r_out, z_well_hi),
                (hump_r, z_ob_end),
                (bead_r - 1.2, z_ob_end + 3.0),
                (bead_r, z_ob_start),
                (rim_outer_r, z_outer_lip - lip_t),
                (rim_outer_r, z_outer_lip),
                # Inner barrel wall return (outer lip -> inner lip), strictly >= barrel_wall_mm thick
                (bead_r - wall, z_outer_lip),
                (bead_r - wall, z_ob_end + 2.0),
                (inner_barrel_r, z_well_hi + 6.0),
                (inner_barrel_r, z_well_lo - 6.0),
                (bead_r - wall, z_ib_end - 2.0),
                (bead_r - wall, z_inner_lip),
            ]
            with BuildSketch(rz_plane) as bsk:
                with BuildLine():
                    Polyline(barrel_pts, close=True)
                make_face()
            barrel = revolve(bsk.sketch, axis=Axis.Z, revolution_arc=360)

            # Interpolate exact inner barrel radius at z_tip so spokes always penetrate cleanly into the barrel wall
            inner_contour = [
                (bead_r - wall, z_inner_lip),
                (bead_r - wall, z_ib_end - 2.0),
                (inner_barrel_r, z_well_lo - 6.0),
                (inner_barrel_r, z_well_hi + 6.0),
                (bead_r - wall, z_ob_end + 2.0),
                (bead_r - wall, z_outer_lip),
            ]
            r_inner_at_tip = bead_r - wall
            for idx in range(1, len(inner_contour)):
                r0, z0 = inner_contour[idx - 1]
                r1, z1 = inner_contour[idx]
                if z0 - 1e-4 <= z_tip <= z1 + 1e-4:
                    t_seg = 0.0 if abs(z1 - z0) < 1e-6 else (z_tip - z0) / (z1 - z0)
                    r_inner_at_tip = r0 + t_seg * (r1 - r0)
                    break
            r_spoke_end = r_inner_at_tip + wall * 0.60
        else:
            # 2-/3-piece wheel center outer mounting ring
            ring_w = max(params.spoke_thickness_mm + 6.0, 22.0)
            r_ring_in = inner_barrel_r - 10.0
            r_ring_out = inner_barrel_r + 12.0
            ring_pts = [
                (r_ring_in, z_tip - ring_w / 2.0),
                (r_ring_out, z_tip - ring_w / 2.0),
                (r_ring_out, z_tip + ring_w / 2.0),
                (r_ring_in, z_tip + ring_w / 2.0),
            ]
            with BuildSketch(rz_plane) as rsk:
                with BuildLine():
                    Polyline(ring_pts, close=True)
                make_face()
            barrel = revolve(rsk.sketch, axis=Axis.Z, revolution_arc=360)
            r_spoke_end = r_ring_in + 6.0

        # 3. Central hub & mounting pad
        r_hub = params.hub_od_mm / 2.0
        r_cb = params.centerbore_mm / 2.0
        hub_pts = [
            (r_cb, z_hub_back),
            (r_hub, z_hub_back),
            (r_hub, z_hub_front),
            (r_cb, z_hub_front),
        ]
        with BuildSketch(rz_plane) as hsk:
            with BuildLine():
                Polyline(hub_pts, close=True)
            make_face()
        hub = revolve(hsk.sketch, axis=Axis.Z, revolution_arc=360)

        # 4. Parametric spokes (straight, concave_tapered, or split_y)
        r_spoke_start = max(r_cb + 4.0, r_hub - 8.0)
        t_root = min(params.spoke_thickness_mm, params.mounting_pad_thickness_mm - 2.0)
        t_root = max(8.0, t_root)
        t_tip = max(8.0, t_root * 0.82)

        spokes_solids: list[Any] = []
        if params.spoke_style == "split_y":
            r_split = r_spoke_start + (r_spoke_end - r_spoke_start) * 0.36
            z_split = z_mount + (z_tip - z_mount) * 0.36
            branch_w = max(7.0, params.spoke_width_tip_mm * 0.58)
            half_spread_deg = min(13.0, (180.0 / params.spoke_count) * 0.58)

            f_root = _make_rect_face_at_radial(r_spoke_start, 0.0, z_mount, params.spoke_width_root_mm, t_root)
            f_mid = _make_rect_face_at_radial(r_split, 0.0, z_split, params.spoke_width_root_mm * 0.92, (t_root + t_tip) * 0.5)
            trunk = loft([f_root, f_mid])

            branch_a_start = _make_rect_face_at_radial(r_split - 3.0, math.radians(-1.5), z_split, branch_w * 1.05, (t_root + t_tip) * 0.5)
            branch_a_end = _make_rect_face_at_radial(r_spoke_end, math.radians(-half_spread_deg), z_tip, branch_w, t_tip)
            branch_a = loft([branch_a_start, branch_a_end])

            branch_b_start = _make_rect_face_at_radial(r_split - 3.0, math.radians(1.5), z_split, branch_w * 1.05, (t_root + t_tip) * 0.5)
            branch_b_end = _make_rect_face_at_radial(r_spoke_end, math.radians(half_spread_deg), z_tip, branch_w, t_tip)
            branch_b = loft([branch_b_start, branch_b_end])

            proto_spoke = trunk + branch_a + branch_b
        else:
            f_root = _make_rect_face_at_radial(r_spoke_start, 0.0, z_mount, params.spoke_width_root_mm, t_root)
            f_tip = _make_rect_face_at_radial(r_spoke_end, 0.0, z_tip, params.spoke_width_tip_mm, t_tip)
            proto_spoke = loft([f_root, f_tip])

        for i in range(params.spoke_count):
            ang_deg = i * (360.0 / params.spoke_count)
            spokes_solids.append(Rotation(0, 0, ang_deg) * proto_spoke)

        # Fuse barrel + hub + all spokes into a single watertight solid
        part = barrel + hub
        for sp in spokes_solids:
            part = part + sp

        # 5. Subtract lug bolt holes + 60 deg / ball seat countersinks on PCD
        r_pcd = params.pcd_mm / 2.0
        r_lug = params.lug_hole_diam_mm / 2.0
        lug_cut_h = params.mounting_pad_thickness_mm + 16.0
        for i in range(params.lug_count):
            ang = math.radians(i * (360.0 / params.lug_count))
            cx = r_pcd * math.cos(ang)
            cy = r_pcd * math.sin(ang)
            hole = Location((cx, cy, z_mount)) * Cylinder(radius=r_lug, height=lug_cut_h)
            part = part - hole

            if params.lug_seat in ("cone_60", "ball_r13", "ball_r14"):
                seat_depth = 7.5 if params.lug_seat == "cone_60" else 8.5
                r_top_seat = r_lug + seat_depth * math.tan(math.radians(30.0))
                cone = Location((cx, cy, z_hub_front - seat_depth * 0.5 + 0.5)) * Cone(
                    bottom_radius=r_lug,
                    top_radius=r_top_seat + 0.3,
                    height=seat_depth + 1.0,
                )
                part = part - cone

        # 6. Subtract ETRTO Ø11.3 mm valve stem hole (monoblock, midway between two spokes)
        if params.construction == "monoblock":
            valve_ang = math.radians(180.0 / params.spoke_count)
            z_valve = min(half_w - 28.0, max(z_tip + 10.0, 0.0))
            vx = inner_barrel_r * math.cos(valve_ang)
            vy = inner_barrel_r * math.sin(valve_ang)
            # Radial cylinder pointing along valve_ang
            valve_cyl = (
                Location((vx, vy, z_valve))
                * Rotation(0, 0, math.degrees(valve_ang))
                * Rotation(0, 90, 0)
                * Cylinder(radius=valve_d / 2.0, height=drop_d + wall * 4.0 + 20.0)
            )
            part = part - valve_cyl

        # 7. WATERTIGHT B-REP GATE
        metrics = validate_watertight_solid(part)

        # 8. XCAF semantic face colors (Red = Centerbore H7, Amber = lug seats / bead)
        def _classify_face(ocp_face: Any) -> str | None:
            info = face_cylinder_info(ocp_face)
            if info is None:
                return None
            rad, origin, axis_dir = info
            if is_z_coaxial(origin, axis_dir) and abs(rad - r_cb) <= 0.2:
                return "tight_fit"
            return None

        step_path, glb_path, colored_counts, step_inv = export_family_artifacts(
            metrics.solid,
            output_dir,
            part_name=params.part_name,
            face_classifier=_classify_face,
            linear_deflection=0.45,
        )

        # Persist QC plan & metadata for v3.0 QC & v4.8 LATHE_PLUS_5AX 85%-Handoff
        qc_plan = build_monoblock_wheel_qc_plan(params, inv.derived_dimensions, job_id=job_id, version=1)
        (output_dir / "family_qc_plan.json").write_text(qc_plan.model_dump_json(indent=1), encoding="utf-8")
        if step_inv is not None:
            (output_dir / "step_inventory.json").write_text(step_inv.model_dump_json(indent=1), encoding="utf-8")

        meta = {
            "family_id": self.family_id.value,
            "part_name": params.part_name,
            "material": params.material,
            "recommended_route": "LATHE_PLUS_5AX",
            "requires_5ax_simultaneous": True,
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
            recommended_route="LATHE_PLUS_5AX",
            warnings=warnings,
        )
