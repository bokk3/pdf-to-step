"""REST API for EN ISO 286 lookup, ballooned QC plans, live QC sessions & PDF reports (SPEC_V3_0 §8)."""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse

from app.api.jobs import _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, get_current_user
from app.schemas.qc_report import (
    ISO286LookupResponse,
    QCInspectionPlan,
    QCMeasurementRecord,
    QCMeasurementsPatch,
    QCSessionCreate,
    QCSessionDetail,
    QCSessionSummary,
)
from app.services.iso286 import lookup_iso286
from app.services.qc_planner import build_qc_plan, evaluate_measurement
from app.services.qc_sheet_pdf import generate_qc_pdf

router = APIRouter(prefix="/api", tags=["qc"])


def _qc_qr_url(request: Request, job_id: str) -> str | None:
    base = (_pipeline(request).s.public_tailscale_url or "").strip().rstrip("/")
    return f"{base}/jobs/{job_id}/qc" if base else None


async def _plan_for_job(request: Request, job: dict, version: int | None = None) -> QCInspectionPlan:
    pipeline = _pipeline(request)
    store = _store(request)
    v = version or job["current_version"] or 1

    # v5.0 Parametric Product Family QC plan
    fam_qc_path = pipeline.job_dir(job["id"]) / "family" / "family_qc_plan.json"
    if job.get("input_mode") == "parametric_family" or (
        fam_qc_path.is_file() and not (job.get("current_version") and pipeline.spec_path(job["id"], v).exists())
    ):
        if fam_qc_path.is_file():
            return QCInspectionPlan.model_validate_json(fam_qc_path.read_text(encoding="utf-8"))

    # v4.5 Turn-Mill rotational QC plan (PartSpecV3)
    tm_spec_path = pipeline.job_dir(job["id"]) / "turn_mill" / "part_spec_v3.json"
    if job.get("input_mode") == "turn_mill" or (
        tm_spec_path.is_file() and not (job.get("current_version") and pipeline.spec_path(job["id"], v).exists())
    ):
        if tm_spec_path.is_file():
            from app.schemas.part_spec_v3 import PartSpecV3
            from app.services.turn_mill.rotational_qc import build_rotational_qc_plan

            tm_spec = PartSpecV3.model_validate_json(tm_spec_path.read_text(encoding="utf-8"))
            return build_rotational_qc_plan(tm_spec, job_id=job["id"], version=v)

    if job.get("input_mode") == "dual_input" or not (job.get("current_version") and pipeline.spec_path(job["id"], v).exists()):
        dual_dir = pipeline.job_dir(job["id"]) / "dual_input"
        inv_path = dual_dir / "step_inventory.json"
        ann_path = dual_dir / "pdf_annotations.json"
        if inv_path.is_file() and ann_path.is_file():
            from app.schemas.dual_input import FaceAnnotationBinding, PdfAnnotationSet, StepGeometryInventory
            from app.services.dual_input.qc_bridge import build_qc_plan_from_dual_input

            inv = StepGeometryInventory.model_validate_json(inv_path.read_text(encoding="utf-8"))
            ann = PdfAnnotationSet.model_validate_json(ann_path.read_text(encoding="utf-8"))
            rows = await store.list_dual_bindings(job["id"])
            bindings = [
                FaceAnnotationBinding.model_validate({
                    "callout": r["callout"],
                    "status": r["status"],
                    "confidence": r["confidence"],
                    "bound_face_indices": r["bound_face_indices"],
                    "candidate_face_indices": r["candidate_face_indices"],
                    "match_reason": r.get("match_reason") or "",
                    "iso286": r.get("iso286"),
                })
                for r in rows
            ]
            return build_qc_plan_from_dual_input(
                job_id=job["id"], version=v, annotations=ann, bindings=bindings, inventory=inv
            )
        raise HTTPException(409, "Job heeft nog geen geldig PartSpec of Dual-Input bindings.")

    spec = pipeline.load_spec(job["id"], v)
    return build_qc_plan(spec, job_id=job["id"], version=v)


def _merge_measurements(plan: QCInspectionPlan, rows: list[dict]) -> list[QCMeasurementRecord]:
    by_balloon = {r["balloon_id"]: r for r in rows}
    out: list[QCMeasurementRecord] = []
    for item in plan.items:
        r = by_balloon.get(item.balloon_id)
        if r:
            dev_um = (
                round((r["measured_mm"] - item.nominal_mm) * 1000.0, 1)
                if (r.get("measured_mm") is not None and item.nominal_mm is not None)
                else None
            )
            out.append(
                QCMeasurementRecord(
                    id=r["id"],
                    session_id=r["session_id"],
                    balloon_id=item.balloon_id,
                    feature_id=item.feature_id,
                    label=item.label,
                    check_type=item.check_type,
                    nominal_mm=item.nominal_mm,
                    tolerance_class=item.tolerance_class,
                    min_mm=item.min_mm,
                    max_mm=item.max_mm,
                    measured_mm=r["measured_mm"],
                    deviation_um=dev_um,
                    bool_result=r["bool_result"],
                    instrument=r["instrument"] or item.suggested_instrument,
                    status=r["status"],
                    recorded_at=r["recorded_at"],
                )
            )
    return out


def _session_summary(sess: dict, plan: QCInspectionPlan, meas_rows: list[dict]) -> QCSessionSummary:
    passed = sum(1 for r in meas_rows if r["status"] in ("PASS", "WAIVED"))
    failed = sum(1 for r in meas_rows if r["status"] == "FAIL")
    return QCSessionSummary(
        id=sess["id"],
        job_id=sess["job_id"],
        batch_id=sess.get("batch_id"),
        serial_number=sess["serial_number"],
        inspector=sess["inspector"],
        overall_status=sess["overall_status"],
        notes=sess.get("notes"),
        created_at=sess["created_at"],
        completed_at=sess.get("completed_at"),
        passed_count=passed,
        failed_count=failed,
        total_items=len(plan.items),
        report_pdf_url=f"/api/qc/sessions/{sess['id']}/report.pdf",
    )


@router.get("/iso286/lookup", response_model=ISO286LookupResponse)
async def iso286_lookup(
    nominal: float = Query(..., gt=0, le=500, description="Nominal diameter in mm (0 < D <= 500)"),
    fit: str = Query(..., min_length=2, max_length=6, description="EN ISO 286 fit class, e.g. H7, g6, JS7"),
) -> ISO286LookupResponse:
    try:
        res = lookup_iso286(nominal, fit)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ISO286LookupResponse(
        nominal_mm=res.nominal_mm,
        fit_class=res.iso_class,
        kind=res.feature_kind,
        upper_dev_um=res.upper_dev_um,
        lower_dev_um=res.lower_dev_um,
        max_mm=res.max_mm,
        min_mm=res.min_mm,
        tolerance_width_um=res.tolerance_band_um,
        mean_mm=round((res.min_mm + res.max_mm) / 2, 4),
    )


@router.get("/jobs/{job_id}/qc/plan", response_model=QCInspectionPlan)
async def get_qc_plan(request: Request, job_id: str, version: int | None = None) -> QCInspectionPlan:
    job = await _require_job(request, job_id)
    return await _plan_for_job(request, job, version)


@router.get("/jobs/{job_id}/qc/plan.pdf")
async def get_qc_plan_pdf(
    request: Request,
    job_id: str,
    version: int | None = None,
    download: bool = False,
) -> FileResponse:
    job = await _require_job(request, job_id)
    plan = await _plan_for_job(request, job, version)
    out_pdf = _pipeline(request).job_dir(job_id) / "qc" / f"qc_plan_v{plan.version}.pdf"
    generate_qc_pdf(plan, out_pdf, qr_url=_qc_qr_url(request, job_id))
    return FileResponse(
        out_pdf,
        media_type="application/pdf",
        filename=f"{plan.part_number or job_id}_v{plan.version}_qc_plan.pdf",
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/jobs/{job_id}/qc/sessions", response_model=list[QCSessionSummary])
async def list_qc_sessions(request: Request, job_id: str) -> list[QCSessionSummary]:
    job = await _require_job(request, job_id)
    plan = await _plan_for_job(request, job)
    store = _store(request)
    sessions = await store.list_qc_sessions(job_id)
    out: list[QCSessionSummary] = []
    for s in sessions:
        mrows = await store.list_qc_measurements(s["id"])
        out.append(_session_summary(s, plan, mrows))
    return out


@router.post("/jobs/{job_id}/qc/sessions", response_model=QCSessionDetail, status_code=201)
async def create_qc_session(
    request: Request,
    job_id: str,
    body: QCSessionCreate,
    user: TailscaleUser = Depends(get_current_user),
) -> QCSessionDetail:
    job = await _require_job(request, job_id)
    plan = await _plan_for_job(request, job)
    store = _store(request)
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    sess = await store.create_qc_session(
        job_id=job_id,
        batch_id=body.batch_id or job.get("batch_id"),
        serial_number=body.serial_number.strip(),
        inspector=user.login,
        notes=body.notes,
        created_at=now_iso,
    )
    summary = _session_summary(sess, plan, [])
    return QCSessionDetail(**summary.model_dump(), plan=plan, measurements=[])


@router.get("/qc/sessions/{session_id}", response_model=QCSessionDetail)
async def get_qc_session(request: Request, session_id: str) -> QCSessionDetail:
    store = _store(request)
    sess = await store.get_qc_session(session_id)
    if not sess:
        raise HTTPException(404, "QC-sessie niet gevonden.")
    job = await _require_job(request, sess["job_id"])
    plan = await _plan_for_job(request, job)
    mrows = await store.list_qc_measurements(session_id)
    summary = _session_summary(sess, plan, mrows)
    return QCSessionDetail(**summary.model_dump(), plan=plan, measurements=_merge_measurements(plan, mrows))


@router.patch("/qc/sessions/{session_id}/measurements", response_model=QCSessionDetail)
async def patch_qc_measurements(
    request: Request,
    session_id: str,
    body: QCMeasurementsPatch,
    user: TailscaleUser = Depends(get_current_user),
) -> QCSessionDetail:
    store = _store(request)
    pipeline = _pipeline(request)
    sess = await store.get_qc_session(session_id)
    if not sess:
        raise HTTPException(404, "QC-sessie niet gevonden.")
    job = await _require_job(request, sess["job_id"])
    plan = await _plan_for_job(request, job)
    items_by_id = {it.balloon_id: it for it in plan.items}
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

    for entry in body.measurements:
        item = items_by_id.get(entry.balloon_id)
        if item is None:
            raise HTTPException(422, f"Onbekend ballonnummer '{entry.balloon_id}' voor deze job.")
        status, _ = evaluate_measurement(
            item,
            measured_mm=entry.measured_mm,
            bool_result=entry.bool_result,
            waived=entry.waived,
        )
        if status == "PENDING":
            continue
        await store.upsert_qc_measurement(
            session_id=session_id,
            balloon_id=item.balloon_id,
            feature_id=item.feature_id,
            nominal_mm=item.nominal_mm,
            min_mm=item.min_mm,
            max_mm=item.max_mm,
            measured_mm=entry.measured_mm,
            bool_result=entry.bool_result,
            instrument=entry.instrument or item.suggested_instrument,
            status=status,
            recorded_at=now_iso,
        )

    mrows = await store.list_qc_measurements(session_id)
    statuses_by_balloon = {r["balloon_id"]: r["status"] for r in mrows}
    any_fail = any(st == "FAIL" for st in statuses_by_balloon.values())
    all_recorded = len(statuses_by_balloon) >= len(plan.items) and all(
        it.balloon_id in statuses_by_balloon for it in plan.items
    )

    prev_status = sess["overall_status"]
    if any_fail:
        overall = "FAILED"
        completed_at = now_iso if all_recorded else sess.get("completed_at")
    elif all_recorded:
        overall = "PASSED"
        completed_at = now_iso
    else:
        overall = "IN_PROGRESS"
        completed_at = None

    update_fields: dict = {"overall_status": overall, "completed_at": completed_at, "inspector": user.login}
    if body.notes is not None:
        update_fields["notes"] = body.notes
    await store.update_qc_session(session_id, **update_fields)
    sess = await store.get_qc_session(session_id)  # type: ignore[assignment]

    # Fire qc.passed / qc.failed webhook on status transition
    if overall in ("PASSED", "FAILED") and overall != prev_status:
        try:
            from app.services.webhooks import emit_webhook_event

            await emit_webhook_event(
                pipeline.s,
                store,
                "qc.passed" if overall == "PASSED" else "qc.failed",
                {
                    "job_id": sess["job_id"],
                    "session_id": session_id,
                    "batch_id": sess.get("batch_id"),
                    "serial_number": sess["serial_number"],
                    "inspector": sess["inspector"],
                    "overall_status": overall,
                    "report_pdf_url": f"/api/qc/sessions/{session_id}/report.pdf",
                },
            )
        except Exception:  # noqa: BLE001
            pass

    summary = _session_summary(sess, plan, mrows)
    return QCSessionDetail(**summary.model_dump(), plan=plan, measurements=_merge_measurements(plan, mrows))


@router.get("/qc/sessions/{session_id}/report.pdf")
async def get_qc_session_report_pdf(
    request: Request,
    session_id: str,
    download: bool = False,
) -> FileResponse:
    store = _store(request)
    sess = await store.get_qc_session(session_id)
    if not sess:
        raise HTTPException(404, "QC-sessie niet gevonden.")
    job = await _require_job(request, sess["job_id"])
    plan = await _plan_for_job(request, job)
    mrows = await store.list_qc_measurements(session_id)
    summary = _session_summary(sess, plan, mrows)
    merged = _merge_measurements(plan, mrows)

    safe_sn = "".join(c if c.isalnum() or c in "-_" else "_" for c in sess["serial_number"]) or session_id
    out_pdf = _pipeline(request).job_dir(sess["job_id"]) / "qc" / f"qc_report_{safe_sn}_{session_id}.pdf"
    generate_qc_pdf(
        plan,
        out_pdf,
        session=summary,
        measurements=merged,
        qr_url=_qc_qr_url(request, sess["job_id"]),
    )
    return FileResponse(
        out_pdf,
        media_type="application/pdf",
        filename=f"qc_report_{safe_sn}.pdf",
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "no-cache"},
    )
