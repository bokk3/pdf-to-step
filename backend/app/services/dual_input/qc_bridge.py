"""QC Bridge for Dual-Input (STEP + PDF) jobs (SPEC_V4_0 §6.2).

Builds a deterministic v3.0 ``QCInspectionPlan`` directly from confirmed/matched
``FaceAnnotationBinding`` items + ``StepGeometryInventory``, without requiring a
modeled ``PartSpec``.
"""

from __future__ import annotations

from app.schemas.dual_input import (
    FaceAnnotationBinding,
    FaceBindingStatus,
    PdfAnnotationSet,
    PdfCalloutKind,
    StepGeometryInventory,
)
from app.schemas.qc_report import QCInspectionPlan, QCSpecItem
from app.services.iso286 import lookup_iso2768_linear, lookup_iso286
from app.services.qc_planner import parse_iso2768_class, suggest_instrument


def build_qc_plan_from_dual_input(
    *,
    job_id: str,
    version: int,
    annotations: PdfAnnotationSet,
    bindings: list[FaceAnnotationBinding],
    inventory: StepGeometryInventory,
) -> QCInspectionPlan:
    """Create a ballooned EN ISO 286 + ISO 2768 QC plan directly from Dual-Input bindings."""
    iso2768_cls = parse_iso2768_class(annotations.general_tolerance)
    items: list[QCSpecItem] = []

    def add_item(**kwargs) -> None:
        balloon = f"QC-{len(items) + 1:02d}"
        items.append(QCSpecItem(balloon_id=balloon, **kwargs))

    for b in bindings:
        if b.status not in (FaceBindingStatus.AUTO_MATCHED, FaceBindingStatus.USER_CONFIRMED):
            continue
        c = b.callout
        faces_note = (
            f"STEP vlak(ken): {', '.join(str(fi) for fi in b.bound_face_indices[:8])}"
            + ("…" if len(b.bound_face_indices) > 8 else "")
            if b.bound_face_indices
            else None
        )

        if c.kind == PdfCalloutKind.THREAD:
            spec_str = c.thread_spec or c.raw_text
            pcd_txt = f" (PCD {c.pcd_mm:g})" if c.pcd_mm else ""
            add_item(
                feature_id=c.callout_id,
                label=f"Schroefdraad {c.count}x {spec_str}{pcd_txt}",
                check_type="thread_gauge",
                nominal_mm=c.nominal_mm,
                tolerance_class="6H",
                suggested_instrument=f"Draadkaliber {spec_str} 6H (GO / NO-GO)",
                quantity=c.count,
                critical=True,
                notes=faces_note,
            )

        elif c.kind == PdfCalloutKind.HOLE_TOLERANCE and c.nominal_mm is not None:
            iso = b.iso286
            if not iso and c.iso_fit:
                try:
                    iso = lookup_iso286(c.nominal_mm, c.iso_fit).to_dict()
                except ValueError:
                    iso = None
            if iso:
                lo, hi = float(iso["min_mm"]), float(iso["max_mm"])
                lo_um, hi_um = float(iso["lower_dev_um"]), float(iso["upper_dev_um"])
                tol_cls = str(iso["iso_class"])
                kind = str(iso.get("feature_kind", "hole"))
                instr = str(iso.get("suggested_instrument") or suggest_instrument(
                    kind=kind, nominal_mm=c.nominal_mm, tolerance_width_mm=hi - lo
                ))
            else:
                gen = lookup_iso2768_linear(c.nominal_mm, iso2768_cls)
                lo, hi = gen.min_mm, gen.max_mm
                lo_um, hi_um = -round(gen.plus_minus_mm * 1000.0, 2), round(gen.plus_minus_mm * 1000.0, 2)
                tol_cls = f"ISO 2768-{gen.tolerance_class}"
                instr = suggest_instrument(kind="hole", nominal_mm=c.nominal_mm, tolerance_width_mm=hi - lo)

            add_item(
                feature_id=c.callout_id,
                label=f"Passing {c.count}x Ø{c.nominal_mm:g} {tol_cls}",
                check_type="dimension",
                nominal_mm=c.nominal_mm,
                tolerance_class=tol_cls,
                lower_dev_um=lo_um,
                upper_dev_um=hi_um,
                min_mm=lo,
                max_mm=hi,
                suggested_instrument=instr,
                quantity=c.count,
                critical=bool(iso),
                notes=faces_note,
            )

        elif c.kind == PdfCalloutKind.LINEAR_TOLERANCE and c.nominal_mm is not None:
            plus_t = abs(c.plus_tol_mm) if c.plus_tol_mm is not None else None
            minus_t = abs(c.minus_tol_mm) if c.minus_tol_mm is not None else plus_t
            if plus_t is not None:
                lo = round(c.nominal_mm - (minus_t or 0.0), 4)
                hi = round(c.nominal_mm + plus_t, 4)
                tol_cls = f"+{plus_t:g}/-{minus_t:g}"
                lo_um, hi_um = -round((minus_t or 0.0) * 1000.0, 1), round(plus_t * 1000.0, 1)
                crit = (hi - lo) <= 0.1
            else:
                gen = lookup_iso2768_linear(c.nominal_mm, iso2768_cls)
                lo, hi = gen.min_mm, gen.max_mm
                tol_cls = f"ISO 2768-{gen.tolerance_class}"
                lo_um = -round(gen.plus_minus_mm * 1000.0, 1)
                hi_um = round(gen.plus_minus_mm * 1000.0, 1)
                crit = False
            add_item(
                feature_id=c.callout_id,
                label=f"Kritieke maat {c.raw_text}",
                check_type="dimension",
                nominal_mm=c.nominal_mm,
                tolerance_class=tol_cls,
                lower_dev_um=lo_um,
                upper_dev_um=hi_um,
                min_mm=lo,
                max_mm=hi,
                suggested_instrument="Buitenmicrometer / schuifmaat",
                quantity=c.count,
                critical=crit,
                notes=faces_note,
            )

        elif c.kind == PdfCalloutKind.GDT:
            add_item(
                feature_id=c.callout_id,
                label=f"GD&T {c.gdt_symbol or ''} {c.gdt_value_mm or ''} mm [{c.datum_ref or '-'}]",
                check_type="visual",
                nominal_mm=0.0,
                min_mm=0.0,
                max_mm=c.gdt_value_mm,
                tolerance_class="ISO 1101",
                suggested_instrument="Meetklok / CMM / vlakplaat",
                critical=True,
                notes=faces_note,
            )

        elif c.kind == PdfCalloutKind.SURFACE_ROUGHNESS:
            add_item(
                feature_id=c.callout_id,
                label=f"Oppervlakteruwheid Ra {c.roughness_ra:g} µm" if c.roughness_ra else c.raw_text,
                check_type="visual",
                tolerance_class="ISO 21920-1",
                suggested_instrument="Ruwheidsmeter",
                critical=bool(c.roughness_ra and c.roughness_ra <= 1.6),
                notes=faces_note,
            )

    # Overall STEP envelope dimensions under ISO 2768-1
    dx = round(inventory.bbox_max[0] - inventory.bbox_min[0], 3)
    dy = round(inventory.bbox_max[1] - inventory.bbox_min[1], 3)
    dz = round(inventory.bbox_max[2] - inventory.bbox_min[2], 3)

    if inventory.rotational_hint:
        od = round(max(dx, dy), 3)
        dims = [("Buitendiameter (OD)", od), ("Totale hoogte / lengte (Z)", dz)]
    else:
        dims = [("Buitenmaat X", dx), ("Buitenmaat Y", dy), ("Buitenmaat Z", dz)]

    for lbl, val in dims:
        if val <= 0:
            continue
        gen = lookup_iso2768_linear(val, iso2768_cls)
        dev_um = round(gen.plus_minus_mm * 1000.0, 2)
        add_item(
            feature_id="step_bbox",
            label=lbl,
            check_type="dimension",
            nominal_mm=val,
            tolerance_class=f"ISO 2768-{gen.tolerance_class}",
            lower_dev_um=-dev_um,
            upper_dev_um=dev_um,
            min_mm=gen.min_mm,
            max_mm=gen.max_mm,
            suggested_instrument="Schuifmaat / hoogtemeter",
            quantity=1,
            critical=False,
        )

    add_item(
        feature_id=None,
        label="Kanten gebroken & braamvrij (ISO 13715)",
        check_type="visual",
        tolerance_class="ISO 13715",
        suggested_instrument="Visuele controle",
        critical=False,
    )

    return QCInspectionPlan(
        job_id=job_id,
        version=version,
        part_name=annotations.part_name or job_id,
        part_number=annotations.part_number,
        revision=annotations.revision,
        material=annotations.material,
        general_tolerance=annotations.general_tolerance,
        items=items,
    )
