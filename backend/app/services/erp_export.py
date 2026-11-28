"""ERP / Work-Order export engine: JSON, European/US CSV (';' or ','), and XML (SPEC_V3_0 §5.1)."""

from __future__ import annotations

import csv
import datetime as dt
import io
import xml.etree.ElementTree as ET
from collections import OrderedDict
from typing import Any

from app.db import JobStore
from app.schemas.erp_export import ERPBlankSize, ERPOperationRow, ERPToolRow, ERPWorkOrderPayload
from app.schemas.part_spec import DFMReport
from app.schemas.quote import QuoteInputs, QuoteRequest
from app.services.quoting_engine import compute_quote, load_rates
from app.services.setup_planner import deck_off_from_stock, plan_setups
from app.services.tool_library import material_group


async def build_erp_payload(
    pipeline: Any,
    store: JobStore,
    job: dict[str, Any],
    *,
    version: int | None = None,
) -> ERPWorkOrderPayload:
    """Assemble a complete work-order & BOM payload for ERP / bookkeeping export.

    Prefers v4.8 Multi-Machine Quote v2 (`quotes_v2`) when present while keeping
    100% backward compatibility with v2.0 single-machine 3-axis quotes.
    """
    import json

    job_id = job["id"]
    v = version or job["current_version"] or 1
    jd = pipeline.job_dir(job_id)
    vdir = jd / "versions" / f"v{v}"
    has_part_spec = bool(job["current_version"] and pipeline.spec_path(job_id, v).exists())

    latest_q2 = await store.get_latest_quote_v2(job_id)

    if not has_part_spec:
        # Support v4.0 Dual-Input and v4.5 Turn-Mill jobs in ERP export!
        inv_path = jd / "dual_input" / "step_inventory.json"
        ann_path = jd / "dual_input" / "pdf_annotations.json"
        tm_spec_path = jd / "turn_mill" / "part_spec_v3.json"
        fam_meta_path = jd / "family" / "family_meta.json"
        if not inv_path.is_file() and not tm_spec_path.is_file() and not fam_meta_path.is_file():
            raise ValueError("Job heeft nog geen geldig PartSpec.")

        inv_data = json.loads(inv_path.read_text(encoding="utf-8")) if inv_path.is_file() else {}
        ann_data = json.loads(ann_path.read_text(encoding="utf-8")) if ann_path.is_file() else {}
        tm_data = json.loads(tm_spec_path.read_text(encoding="utf-8")) if tm_spec_path.is_file() else {}
        fam_data = json.loads(fam_meta_path.read_text(encoding="utf-8")) if fam_meta_path.is_file() else {}

        bmin = inv_data.get("bbox_min") or [0.0, 0.0, 0.0]
        bmax = inv_data.get("bbox_max") or [100.0, 100.0, 20.0]
        finished_bbox = (
            round(float(bmax[0]) - float(bmin[0]), 3),
            round(float(bmax[1]) - float(bmin[1]), 3),
            round(float(bmax[2]) - float(bmin[2]), 3),
        )
        material_name = (
            (latest_q2["material"] if latest_q2 else None)
            or fam_data.get("material")
            or tm_data.get("material")
            or ann_data.get("material")
            or "AlMgSi1 (6082-T6)"
        )
        mat_grp = material_group(material_name)
        q2_bd = latest_q2["breakdown"] if latest_q2 else {}
        q2_breaks = latest_q2["quantity_breaks"] if latest_q2 else []
        q2_lines = q2_bd.get("setup_lines") or []
        raw_blank = ERPBlankSize(
            x_mm=finished_bbox[0],
            y_mm=finished_bbox[1],
            z_mm=finished_bbox[2],
            profile_label="Multi-Setup / Rotational stock" if inv_data.get("rotational_hint") or tm_data else "Dual-Input STEP stock",
            raw_mass_kg=q2_bd.get("raw_weight_kg"),
            part_mass_kg=q2_bd.get("finished_weight_kg"),
        )
        operations = [
            ERPOperationRow(
                setup_index=int(sl["setup_index"]),
                workholding=str(sl.get("machine_class", "mill_5ax")),
                clamping=str(sl.get("name", f"Op {sl['setup_index']}")),
                faces=[],
                feature_ids=[],
            )
            for sl in q2_lines
        ]
        b1 = next((b for b in q2_breaks if int(b.get("quantity", 0)) == 1), q2_breaks[0] if q2_breaks else None)
        qc_sessions = await store.list_qc_sessions(job_id)
        qc_status = qc_sessions[0]["overall_status"] if qc_sessions else "NOT_STARTED"
        qc_latest_id = qc_sessions[0]["id"] if qc_sessions else None
        acc = await store.get_accessibility_report(job_id)

        return ERPWorkOrderPayload(
            exported_at=dt.datetime.now(dt.timezone.utc).isoformat(),
            job_id=job_id,
            version=v,
            batch_id=job.get("batch_id"),
            customer=job.get("customer"),
            order_ref=job.get("order_ref"),
            part_number=job.get("part_number") or tm_data.get("part_number") or ann_data.get("part_number"),
            part_name=tm_data.get("part_name") or ann_data.get("part_name") or job["filename"],
            revision=job.get("revision") or tm_data.get("revision") or ann_data.get("revision"),
            status=job["status"],
            verified_at=job.get("verified_at"),
            material=material_name,
            material_group=mat_grp,
            general_tolerance=tm_data.get("general_tolerance") or ann_data.get("general_tolerance") or "ISO 2768-mK",
            finished_bbox_mm=finished_bbox,
            raw_blank=raw_blank,
            setups_3axis=int(acc["setup_count_3ax"]) if acc else max(1, len(operations)),
            setups_5axis_3plus2=int(acc["setup_count_5ax"]) if acc else max(1, len(operations)),
            softjaws_recommended=len(operations) >= 2,
            estimated_setup_min=round(sum(float(sl.get("setup_minutes", 0.0)) for sl in q2_lines), 2) if q2_lines else None,
            estimated_cycle_min=q2_bd.get("total_cycle_minutes_per_part"),
            estimated_material_cost=q2_bd.get("material_cost_per_part_eur"),
            estimated_unit_price_qty1=b1.get("unit_price_eur") if b1 else None,
            currency=latest_q2["currency"] if latest_q2 else "EUR",
            qc_status=qc_status,
            qc_latest_session_id=qc_latest_id,
            dfm_passed=True,
            dfm_errors=0,
            dfm_warnings=0,
            operations=operations,
            tools=[],
            artifacts={"model.step": f"/api/jobs/{job_id}/artifacts/model.step?version={v}"},
        )

    spec = pipeline.load_spec(job_id, v)
    rp = vdir / "dfm_report.json"
    report = DFMReport.model_validate_json(rp.read_text(encoding="utf-8")) if rp.exists() else None

    (x0, y0, z0), (x1, y1, z1) = spec.stock_bbox()
    finished_bbox = (round(x1 - x0, 3), round(y1 - y0, 3), round(z1 - z0, 3))

    rec = report.stock_recommendation if report else None
    if rec:
        raw_blank = ERPBlankSize(
            x_mm=rec.recommended_blank_mm.x,
            y_mm=rec.recommended_blank_mm.y,
            z_mm=rec.recommended_blank_mm.z,
            profile_label=rec.profile_label,
            raw_mass_kg=rec.raw_mass_kg,
            part_mass_kg=rec.part_mass_kg,
        )
    else:
        raw_blank = ERPBlankSize(
            x_mm=finished_bbox[0],
            y_mm=finished_bbox[1],
            z_mm=finished_bbox[2],
            profile_label="Handmatig / stock",
        )

    mat_grp = (report.material_group if (report and report.material_group) else material_group(spec.material))
    splan = (
        report.setup_plan
        if (report and report.setup_plan)
        else plan_setups(spec, deck_off_from_stock(spec, rec))
    )

    operations = [
        ERPOperationRow(
            setup_index=st.index,
            workholding=st.workholding,
            clamping=st.clamping,
            faces=list(st.faces),
            feature_ids=list(st.feature_ids),
        )
        for st in splan.setups_3axis
    ]

    unique_tools: OrderedDict[str, ERPToolRow] = OrderedDict()
    for ta in (report.recommended_tools if report else []):
        if ta.tool_id not in unique_tools:
            unique_tools[ta.tool_id] = ERPToolRow(
                tool_id=ta.tool_id,
                tool_name=ta.tool_name,
                tool_type=ta.tool_type,
                diameter_mm=ta.diameter_mm,
                flute_length_mm=ta.flute_length_mm,
            )

    # Quoting info: prefer v4.8 Multi-Machine Quote v2 when saved (single source of truth),
    # else fall back cleanly to v2.0 single-machine quote_inputs.json (100% backward compatible).
    est_setup_min: float | None = None
    est_cycle_min: float | None = None
    est_mat_cost: float | None = None
    est_unit_price_qty1: float | None = None
    currency = "EUR"

    rates = load_rates(pipeline.s)
    currency = rates.currency
    qi_path = vdir / "quote_inputs.json"
    qr_path = vdir / "quote_request.json"
    if latest_q2:
        q2_bd = latest_q2["breakdown"]
        q2_breaks = latest_q2["quantity_breaks"]
        q2_lines = q2_bd.get("setup_lines") or []
        currency = latest_q2["currency"] or currency
        est_setup_min = round(sum(float(sl.get("setup_minutes", 0.0)) for sl in q2_lines), 2) if q2_lines else None
        est_cycle_min = q2_bd.get("total_cycle_minutes_per_part")
        est_mat_cost = q2_bd.get("material_cost_per_part_eur")
        b1 = next((b for b in q2_breaks if int(b.get("quantity", 0)) == 1), q2_breaks[0] if q2_breaks else None)
        if b1:
            est_unit_price_qty1 = b1.get("unit_price_eur")
    elif qi_path.exists():
        try:
            q_inputs = QuoteInputs.model_validate_json(qi_path.read_text(encoding="utf-8"))
            q_req = QuoteRequest.model_validate_json(qr_path.read_text(encoding="utf-8")) if qr_path.exists() else QuoteRequest()
            qb = compute_quote(q_inputs, rates, q_req, job_id)
            mq = qb.machines.get(qb.selected) or next(iter(qb.machines.values()))
            est_setup_min = mq.t_setup_min
            est_cycle_min = mq.t_cycle_min
            est_mat_cost = qb.c_mat
            b1 = next((b for b in mq.price_breaks if b.quantity == 1), mq.price_breaks[0] if mq.price_breaks else None)
            if b1:
                est_unit_price_qty1 = b1.unit_price
        except Exception:  # noqa: BLE001
            pass
    elif raw_blank.raw_mass_kg is not None:
        m_rate = rates.materials.get(mat_grp) or rates.materials.get("steel")
        if m_rate:
            est_mat_cost = round(raw_blank.raw_mass_kg * m_rate.price_per_kg * (1 + rates.saw_waste_factor), 2)

    # Latest QC session status
    qc_sessions = await store.list_qc_sessions(job_id)
    qc_status = qc_sessions[0]["overall_status"] if qc_sessions else "NOT_STARTED"
    qc_latest_id = qc_sessions[0]["id"] if qc_sessions else None

    # Artifact URLs
    base = f"/api/jobs/{job_id}/artifacts"
    artifacts: dict[str, str] = {}
    for fname in ("model.step", "drawing.pdf", "setup_sheet.pdf", "preview.glb"):
        if (vdir / fname).exists():
            artifacts[fname] = f"{base}/{fname}?version={v}"
    nc_list = await store.list_nc_artifacts(job_id)
    if nc_list:
        artifacts["latest_nc"] = f"/api/jobs/{job_id}/nc/{nc_list[0]['id']}/download"
    if qc_latest_id:
        artifacts["qc_report.pdf"] = f"/api/qc/sessions/{qc_latest_id}/report.pdf"
    else:
        artifacts["qc_plan.pdf"] = f"/api/jobs/{job_id}/qc/plan.pdf"

    return ERPWorkOrderPayload(
        exported_at=dt.datetime.now(dt.timezone.utc).isoformat(),
        job_id=job_id,
        version=v,
        batch_id=job.get("batch_id"),
        customer=job.get("customer"),
        order_ref=job.get("order_ref"),
        part_number=job.get("part_number") or spec.part_number or spec.drawing_metadata.drawing_number,
        part_name=spec.part_name or job["filename"],
        revision=job.get("revision") or spec.revision or spec.drawing_metadata.revision,
        status=job["status"],
        verified_at=job.get("verified_at"),
        material=spec.material,
        material_group=mat_grp,
        general_tolerance=spec.general_tolerance,
        finished_bbox_mm=finished_bbox,
        raw_blank=raw_blank,
        setups_3axis=splan.min_setups_3axis,
        setups_5axis_3plus2=splan.min_setups_5axis_3plus2,
        softjaws_recommended=splan.softjaws_recommended,
        estimated_setup_min=est_setup_min,
        estimated_cycle_min=est_cycle_min,
        estimated_material_cost=est_mat_cost,
        estimated_unit_price_qty1=est_unit_price_qty1,
        currency=currency,
        qc_status=qc_status,
        qc_latest_session_id=qc_latest_id,
        dfm_passed=report.passed if report else None,
        dfm_errors=len(report.errors) if report else 0,
        dfm_warnings=sum(1 for i in report.issues if i.severity.value == "warning") if report else 0,
        operations=operations,
        tools=list(unique_tools.values()),
        artifacts=artifacts,
    )


CSV_HEADERS = [
    "job_id",
    "version",
    "batch_id",
    "customer",
    "order_ref",
    "part_number",
    "part_name",
    "revision",
    "status",
    "material",
    "material_group",
    "finished_x_mm",
    "finished_y_mm",
    "finished_z_mm",
    "raw_blank_x_mm",
    "raw_blank_y_mm",
    "raw_blank_z_mm",
    "raw_profile",
    "raw_mass_kg",
    "part_mass_kg",
    "setups_3axis",
    "setups_5axis_3plus2",
    "softjaws_recommended",
    "estimated_setup_min",
    "estimated_cycle_min",
    "estimated_material_cost",
    "estimated_unit_price_qty1",
    "currency",
    "qc_status",
    "dfm_passed",
    "dfm_errors",
    "dfm_warnings",
    "tool_count",
]


def serialize_erp_csv(payloads: list[ERPWorkOrderPayload], delimiter: str = ";") -> str:
    """Serialize one or more ERP work orders to UTF-8 CSV (delimiter ';' or ',')."""
    if delimiter not in (";", ","):
        delimiter = ";"
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    for p in payloads:
        writer.writerow([
            p.job_id,
            p.version,
            p.batch_id or "",
            p.customer or "",
            p.order_ref or "",
            p.part_number or "",
            p.part_name,
            p.revision or "",
            p.status,
            p.material or "",
            p.material_group or "",
            f"{p.finished_bbox_mm[0]:.3f}",
            f"{p.finished_bbox_mm[1]:.3f}",
            f"{p.finished_bbox_mm[2]:.3f}",
            f"{p.raw_blank.x_mm:.2f}",
            f"{p.raw_blank.y_mm:.2f}",
            f"{p.raw_blank.z_mm:.2f}",
            p.raw_blank.profile_label or "",
            "" if p.raw_blank.raw_mass_kg is None else f"{p.raw_blank.raw_mass_kg:.4f}",
            "" if p.raw_blank.part_mass_kg is None else f"{p.raw_blank.part_mass_kg:.4f}",
            p.setups_3axis,
            p.setups_5axis_3plus2,
            str(p.softjaws_recommended).lower(),
            "" if p.estimated_setup_min is None else f"{p.estimated_setup_min:.2f}",
            "" if p.estimated_cycle_min is None else f"{p.estimated_cycle_min:.2f}",
            "" if p.estimated_material_cost is None else f"{p.estimated_material_cost:.2f}",
            "" if p.estimated_unit_price_qty1 is None else f"{p.estimated_unit_price_qty1:.2f}",
            p.currency,
            p.qc_status,
            "" if p.dfm_passed is None else str(p.dfm_passed).lower(),
            p.dfm_errors,
            p.dfm_warnings,
            len(p.tools),
        ])
    return buf.getvalue()


def serialize_erp_xml(payload: ERPWorkOrderPayload) -> str:
    """Serialize a work order + BOM + operations to well-formed UTF-8 XML."""
    root = ET.Element("WorkOrder", attrib={"schemaVersion": payload.schema_version, "exportedAt": payload.exported_at})

    def _sub(parent: ET.Element, tag: str, value: Any) -> ET.Element:
        el = ET.SubElement(parent, tag)
        if value is not None:
            el.text = str(value)
        return el

    meta = ET.SubElement(root, "Header")
    _sub(meta, "JobId", payload.job_id)
    _sub(meta, "Version", payload.version)
    _sub(meta, "BatchId", payload.batch_id or "")
    _sub(meta, "Customer", payload.customer or "")
    _sub(meta, "OrderRef", payload.order_ref or "")
    _sub(meta, "PartNumber", payload.part_number or "")
    _sub(meta, "PartName", payload.part_name)
    _sub(meta, "Revision", payload.revision or "")
    _sub(meta, "Status", payload.status)

    mat = ET.SubElement(root, "MaterialAndStock")
    _sub(mat, "Material", payload.material or "")
    _sub(mat, "MaterialGroup", payload.material_group or "")
    _sub(mat, "GeneralTolerance", payload.general_tolerance or "")
    _sub(mat, "FinishedXmm", f"{payload.finished_bbox_mm[0]:.3f}")
    _sub(mat, "FinishedYmm", f"{payload.finished_bbox_mm[1]:.3f}")
    _sub(mat, "FinishedZmm", f"{payload.finished_bbox_mm[2]:.3f}")
    _sub(mat, "RawBlankXmm", f"{payload.raw_blank.x_mm:.2f}")
    _sub(mat, "RawBlankYmm", f"{payload.raw_blank.y_mm:.2f}")
    _sub(mat, "RawBlankZmm", f"{payload.raw_blank.z_mm:.2f}")
    _sub(mat, "RawProfile", payload.raw_blank.profile_label or "")
    if payload.raw_blank.raw_mass_kg is not None:
        _sub(mat, "RawMassKg", f"{payload.raw_blank.raw_mass_kg:.4f}")
    if payload.raw_blank.part_mass_kg is not None:
        _sub(mat, "PartMassKg", f"{payload.raw_blank.part_mass_kg:.4f}")

    cost = ET.SubElement(root, "Estimation")
    _sub(cost, "Currency", payload.currency)
    _sub(cost, "Setups3Axis", payload.setups_3axis)
    _sub(cost, "Setups5Axis3Plus2", payload.setups_5axis_3plus2)
    _sub(cost, "SoftjawsRecommended", str(payload.softjaws_recommended).lower())
    if payload.estimated_setup_min is not None:
        _sub(cost, "SetupMinutes", f"{payload.estimated_setup_min:.2f}")
    if payload.estimated_cycle_min is not None:
        _sub(cost, "CycleMinutes", f"{payload.estimated_cycle_min:.2f}")
    if payload.estimated_material_cost is not None:
        _sub(cost, "MaterialCost", f"{payload.estimated_material_cost:.2f}")
    if payload.estimated_unit_price_qty1 is not None:
        _sub(cost, "UnitPriceQty1", f"{payload.estimated_unit_price_qty1:.2f}")

    qc = ET.SubElement(root, "Quality")
    _sub(qc, "QCStatus", payload.qc_status)
    _sub(qc, "LatestQCSessionId", payload.qc_latest_session_id or "")
    _sub(qc, "DFMPassed", "" if payload.dfm_passed is None else str(payload.dfm_passed).lower())
    _sub(qc, "DFMErrors", payload.dfm_errors)
    _sub(qc, "DFMWarnings", payload.dfm_warnings)

    ops_el = ET.SubElement(root, "Operations")
    for op in payload.operations:
        op_el = ET.SubElement(ops_el, "Operation", attrib={"setupIndex": str(op.setup_index)})
        _sub(op_el, "Workholding", op.workholding)
        _sub(op_el, "Clamping", op.clamping)
        _sub(op_el, "Faces", ",".join(op.faces))
        _sub(op_el, "Features", ",".join(op.feature_ids))

    tools_el = ET.SubElement(root, "Tools")
    for t in payload.tools:
        t_el = ET.SubElement(tools_el, "Tool", attrib={"id": t.tool_id})
        _sub(t_el, "Name", t.tool_name)
        _sub(t_el, "Type", t.tool_type)
        _sub(t_el, "DiameterMm", f"{t.diameter_mm:g}")
        _sub(t_el, "FluteLengthMm", f"{t.flute_length_mm:g}")

    arts_el = ET.SubElement(root, "Artifacts")
    for k, url in payload.artifacts.items():
        a_el = ET.SubElement(arts_el, "Artifact", attrib={"name": k})
        a_el.text = url

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
