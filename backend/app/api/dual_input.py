"""REST API for v4.0 STEP + PDF Dual-Input, 3D Face Binding, XCAF Export & 3D-DFM (SPEC_V4_0 §9)."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.jobs import MAX_UPLOAD_BYTES, _detail, _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, get_current_user
from app.schemas.dual_input import (
    Dfm3DReport,
    DualInputBindingResult,
    FaceAnnotationBinding,
    FaceBindingStatus,
    PdfAnnotationSet,
    StepGeometryInventory,
)
from app.services.dual_input.brep_matcher import match_annotations_to_step
from app.services.dual_input.dfm_3d import analyze_step_dfm_3d
from app.services.dual_input.pdf_annotator import extract_pdf_annotations
from app.services.dual_input.qc_bridge import build_qc_plan_from_dual_input
from app.services.dual_input.step_inspector import export_face_indexed_glb, inspect_step_geometry
from app.services.dual_input.xcaf_annotator import export_annotated_step
from app.services.pipeline import _write_text_atomic

router = APIRouter(prefix="/api", tags=["dual_input"])


def _dual_dir(request: Request, job_id: str) -> Path:
    d = _pipeline(request).job_dir(job_id) / "dual_input"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _rows_to_bindings(rows: list[dict[str, Any]]) -> list[FaceAnnotationBinding]:
    out: list[FaceAnnotationBinding] = []
    for r in rows:
        out.append(
            FaceAnnotationBinding.model_validate({
                "callout": r["callout"],
                "status": r["status"],
                "confidence": r["confidence"],
                "bound_face_indices": r["bound_face_indices"],
                "candidate_face_indices": r["candidate_face_indices"],
                "match_reason": r.get("match_reason") or "",
                "iso286": r.get("iso286"),
            })
        )
    return out


def _binding_summary(job_id: str, bindings: list[FaceAnnotationBinding]) -> DualInputBindingResult:
    return DualInputBindingResult(
        job_id=job_id,
        auto_matched_count=sum(1 for b in bindings if b.status == FaceBindingStatus.AUTO_MATCHED),
        ambiguous_count=sum(1 for b in bindings if b.status == FaceBindingStatus.AMBIGUOUS),
        unmatched_count=sum(1 for b in bindings if b.status == FaceBindingStatus.UNMATCHED),
        bindings=bindings,
    )


async def _run_dual_input_pipeline(
    request: Request,
    *,
    job_id: str,
    step_bytes: bytes,
    step_filename: str,
    pdf_filename: str,
    user: TailscaleUser,
    material_override: str | None = None,
) -> dict[str, Any]:
    pipeline = _pipeline(request)
    store = _store(request)
    jd = pipeline.job_dir(job_id)
    d_dir = _dual_dir(request, job_id)
    vdir = jd / "versions" / "v1"
    vdir.mkdir(parents=True, exist_ok=True)

    step_path = jd / "original.step"
    step_path.write_bytes(step_bytes)
    model_step_v1 = vdir / "model.step"
    shutil.copyfile(step_path, model_step_v1)

    await store.add_event(job_id, "parsing_pdf", f"Dual-Input: STEP '{step_filename}' + PDF '{pdf_filename}' analyseren", 0.2)

    # 1. Inspect B-Rep STEP geometry & export per-face selectable GLB
    inv = await asyncio.to_thread(inspect_step_geometry, step_path)
    _write_text_atomic(d_dir / "step_inventory.json", inv.model_dump_json(indent=1))

    glb_path = d_dir / "preview_faces.glb"
    face_map_path = d_dir / "face_map.json"
    await asyncio.to_thread(export_face_indexed_glb, step_path, glb_path, face_map_path, inv)
    shutil.copyfile(glb_path, vdir / "preview.glb")

    await store.add_event(
        job_id,
        "extracting_features",
        f"STEP geïnspecteerd: {len(inv.faces)} vlakken, {len(inv.cylinder_groups)} cilindergroepen",
        0.45,
    )

    # 2. Extract strict PdfAnnotationSet (NEVER 3D geometry or CAD code)
    ann = await extract_pdf_annotations(jd / "original.pdf", jd, pipeline.s, llm=pipeline.llm, filename=pdf_filename)
    if material_override and material_override.strip():
        ann.material = material_override.strip()
    _write_text_atomic(d_dir / "pdf_annotations.json", ann.model_dump_json(indent=1))

    # 3. Deterministic B-Rep feature matcher (never guesses silently on AMBIGUOUS)
    matched = match_annotations_to_step(job_id, inv, ann)
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    await store.replace_dual_bindings(
        job_id,
        [b.model_dump(mode="json") for b in matched.bindings],
        updated_by=user.login,
        updated_at=now_iso,
    )

    # 4. Real 3D-DFM Engine v3 (undercuts, thin walls, tool reach)
    mat = ann.material or material_override or "Aluminum"
    dfm_3d = await asyncio.to_thread(
        analyze_step_dfm_3d,
        step_path,
        job_id=job_id,
        material=mat,
        settings=pipeline.s,
        inventory=inv,
    )
    await store.save_dfm_3d_report(
        job_id=job_id,
        material=dfm_3d.material,
        recommended_axes=dfm_3d.recommended_axes,
        requires_5_axis=dfm_3d.requires_5_axis,
        rotational_hint=dfm_3d.rotational_hint,
        findings=[f.model_dump(mode="json") for f in dfm_3d.findings],
        summary={
            "error_count": dfm_3d.error_count,
            "warning_count": dfm_3d.warning_count,
            "binding_auto": matched.auto_matched_count,
            "binding_ambiguous": matched.ambiguous_count,
            "binding_unmatched": matched.unmatched_count,
        },
        created_at=now_iso,
    )

    await store.update_job(
        job_id,
        input_mode="dual_input",
        status="ready",
        stage="ready",
        progress=1.0,
        current_version=1,
        part_number=ann.part_number,
        revision=ann.revision,
        message=(
            f"Dual-Input gereed: {matched.auto_matched_count} auto-matched, "
            f"{matched.ambiguous_count} te bevestigen, {dfm_3d.error_count} 3D-DFM fout(en)"
        ),
        error=None,
    )
    await store.add_event(job_id, "ready", "Dual-Input analyse voltooid", 1.0)
    return {"job_id": job_id, "binding_result": matched, "dfm_3d": dfm_3d, "inventory": inv}


# --------------------------------------------------------------------------- #
# Endpoints (SPEC_V4_0 §9)
# --------------------------------------------------------------------------- #


@router.post("/jobs/dual-input", status_code=201)
async def upload_dual_input(
    request: Request,
    step_file: UploadFile = File(...),
    pdf_file: UploadFile = File(...),
    material: str | None = Form(default=None),
    user: TailscaleUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Combined STEP + PDF upload: STEP provides exact B-Rep geometry, PDF provides annotations only."""
    step_name = Path(step_file.filename or "part.step").name
    pdf_name = Path(pdf_file.filename or "drawing.pdf").name
    step_bytes = await step_file.read()
    pdf_bytes = await pdf_file.read()

    if len(step_bytes) > MAX_UPLOAD_BYTES or len(pdf_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Bestand groter dan 50 MB.")
    if b"ISO-10303-21" not in step_bytes[:300]:
        raise HTTPException(415, "Ongeldig STEP-bestand (ISO-10303-21 header ontbreekt).")
    if pdf_bytes[:5] != b"%PDF-":
        raise HTTPException(415, "Ongeldig PDF-bestand (%PDF- header ontbreekt).")

    store = _store(request)
    pipeline = _pipeline(request)
    job = await store.create_job(f"{step_name} + {pdf_name}")
    jd = pipeline.job_dir(job["id"])
    jd.mkdir(parents=True, exist_ok=True)
    (jd / "original.pdf").write_bytes(pdf_bytes)

    try:
        res = await _run_dual_input_pipeline(
            request,
            job_id=job["id"],
            step_bytes=step_bytes,
            step_filename=step_name,
            pdf_filename=pdf_name,
            user=user,
            material_override=material,
        )
    except Exception as exc:  # noqa: BLE001
        await store.update_job(job["id"], status="failed", stage="failed", error=f"{type(exc).__name__}: {exc}"[:1000])
        raise HTTPException(422, f"Dual-Input verwerking mislukt: {exc}") from exc

    job_row = await store.get_job(job["id"])
    return {
        **_detail(pipeline, job_row),
        "inventory": res["inventory"].model_dump(mode="json"),
        "bindings": res["binding_result"].model_dump(mode="json"),
        "dfm_3d": res["dfm_3d"].model_dump(mode="json"),
    }


@router.post("/jobs/{job_id}/attach-step")
async def attach_step_to_job(
    request: Request,
    job_id: str,
    step_file: UploadFile = File(...),
    material: str | None = Form(default=None),
    user: TailscaleUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Upgrade an ``awaiting_step`` (or existing PDF) job into Dual-Input by attaching a .step file."""
    job = await _require_job(request, job_id)
    pipeline = _pipeline(request)
    jd = pipeline.job_dir(job_id)
    if not (jd / "original.pdf").is_file():
        raise HTTPException(409, "Deze job heeft geen originele PDF om aan te koppelen.")
    if pipeline.is_running(job_id):
        raise HTTPException(409, "Pipeline is nog actief voor deze job.")

    step_name = Path(step_file.filename or "part.step").name
    step_bytes = await step_file.read()
    if len(step_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "STEP-bestand groter dan 50 MB.")
    if b"ISO-10303-21" not in step_bytes[:300]:
        raise HTTPException(415, "Ongeldig STEP-bestand (ISO-10303-21 header ontbreekt).")

    res = await _run_dual_input_pipeline(
        request,
        job_id=job_id,
        step_bytes=step_bytes,
        step_filename=step_name,
        pdf_filename=job["filename"],
        user=user,
        material_override=material,
    )
    job_row = await _store(request).get_job(job_id)
    return {
        **_detail(pipeline, job_row),
        "inventory": res["inventory"].model_dump(mode="json"),
        "bindings": res["binding_result"].model_dump(mode="json"),
        "dfm_3d": res["dfm_3d"].model_dump(mode="json"),
    }


@router.post("/jobs/{job_id}/force-2-5d", status_code=202)
async def force_2_5d_pipeline(request: Request, job_id: str) -> dict[str, Any]:
    """Override Complexity Gatekeeper ``awaiting_step`` pause and continue standard v1-v3.5 pipeline."""
    job = await _require_job(request, job_id)
    pipeline = _pipeline(request)
    if pipeline.is_running(job_id):
        raise HTTPException(409, "Job is already running")
    if not (pipeline.job_dir(job_id) / "original.pdf").is_file():
        raise HTTPException(409, "PDF ontbreekt voor deze job")
    await _store(request).update_job(job_id, status="parsing_pdf", stage="parsing_pdf", progress=0.1, error=None)
    pipeline.start_force_2_5d(job_id, job["filename"])
    return {"job_id": job_id, "status": "parsing_pdf", "forced_2_5d": True}


@router.get("/jobs/{job_id}/dual-input/inventory")
async def get_dual_input_inventory(request: Request, job_id: str) -> dict[str, Any]:
    await _require_job(request, job_id)
    d_dir = _dual_dir(request, job_id)
    inv_path = d_dir / "step_inventory.json"
    if not inv_path.is_file():
        raise HTTPException(404, "Geen STEP-inventaris beschikbaar (geen Dual-Input job).")
    inv = StepGeometryInventory.model_validate_json(inv_path.read_text(encoding="utf-8"))
    ann_path = d_dir / "pdf_annotations.json"
    ann = PdfAnnotationSet.model_validate_json(ann_path.read_text(encoding="utf-8")) if ann_path.is_file() else None
    return {
        "job_id": job_id,
        "inventory": inv.model_dump(mode="json"),
        "annotations": ann.model_dump(mode="json") if ann else None,
        "preview_faces_url": f"/api/jobs/{job_id}/artifacts/dual_input/preview_faces.glb",
        "face_map_url": f"/api/jobs/{job_id}/artifacts/dual_input/face_map.json",
    }


@router.get("/jobs/{job_id}/dual-input/bindings", response_model=DualInputBindingResult)
async def get_dual_input_bindings(request: Request, job_id: str) -> DualInputBindingResult:
    await _require_job(request, job_id)
    rows = await _store(request).list_dual_bindings(job_id)
    if not rows:
        raise HTTPException(404, "Geen Dual-Input bindings gevonden voor deze job.")
    return _binding_summary(job_id, _rows_to_bindings(rows))


class BindingPatchBody(BaseModel):
    status: Literal["USER_CONFIRMED", "REJECTED"] = "USER_CONFIRMED"
    bound_face_indices: list[int] = Field(default_factory=list)
    match_reason: str | None = None


@router.patch("/jobs/{job_id}/dual-input/bindings/{callout_id}", response_model=DualInputBindingResult)
async def patch_dual_input_binding(
    request: Request,
    job_id: str,
    callout_id: str,
    body: BindingPatchBody,
    user: TailscaleUser = Depends(get_current_user),
) -> DualInputBindingResult:
    await _require_job(request, job_id)
    store = _store(request)
    existing = await store.get_dual_binding(job_id, callout_id)
    if not existing:
        raise HTTPException(404, f"Callout '{callout_id}' niet gevonden voor job '{job_id}'.")

    clean_faces = sorted({int(fi) for fi in body.bound_face_indices if int(fi) >= 0})
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    reason = body.match_reason or (
        f"Handmatig bevestigd in 3D door {user.login} (vlakken: {clean_faces})."
        if body.status == "USER_CONFIRMED"
        else f"Verworpen door {user.login}."
    )
    await store.update_dual_binding(
        job_id,
        callout_id,
        status=body.status,
        bound_face_indices=clean_faces if body.status == "USER_CONFIRMED" else [],
        updated_by=user.login,
        updated_at=now_iso,
        match_reason=reason,
    )
    rows = await store.list_dual_bindings(job_id)
    return _binding_summary(job_id, _rows_to_bindings(rows))


@router.post("/jobs/{job_id}/dual-input/export-xcaf")
async def export_dual_input_xcaf(request: Request, job_id: str) -> dict[str, Any]:
    """Export ``annotated_model.step`` with AP214/XCAF face colors & sync the v3.0 QC plan."""
    job = await _require_job(request, job_id)
    pipeline = _pipeline(request)
    store = _store(request)
    jd = pipeline.job_dir(job_id)
    d_dir = _dual_dir(request, job_id)

    step_path = jd / "original.step"
    if not step_path.is_file():
        raise HTTPException(409, "Origineel STEP-bestand ontbreekt.")
    rows = await store.list_dual_bindings(job_id)
    if not rows:
        raise HTTPException(409, "Geen Dual-Input bindings om te exporteren.")

    bindings = _rows_to_bindings(rows)
    out_step = d_dir / "annotated_model.step"
    counts = await asyncio.to_thread(
        export_annotated_step,
        step_path,
        bindings,
        out_step,
        settings=pipeline.s,
        schema=pipeline.s.step_schema,
        part_name=job.get("part_number") or Path(job["filename"]).stem,
    )

    # Keep versions/v1/model.step updated with XCAF colors so Tier 2 FreeCAD & Tier 3 Fusion receive them
    v1_step = jd / "versions" / "v1" / "model.step"
    v1_step.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(out_step, v1_step)

    # Sync QC plan summary
    inv = StepGeometryInventory.model_validate_json((d_dir / "step_inventory.json").read_text(encoding="utf-8"))
    ann = PdfAnnotationSet.model_validate_json((d_dir / "pdf_annotations.json").read_text(encoding="utf-8"))
    qc_plan = build_qc_plan_from_dual_input(
        job_id=job_id,
        version=job.get("current_version") or 1,
        annotations=ann,
        bindings=bindings,
        inventory=inv,
    )
    _write_text_atomic(d_dir / "qc_plan.json", qc_plan.model_dump_json(indent=1))

    return {
        "job_id": job_id,
        "annotated_step_url": f"/api/jobs/{job_id}/artifacts/dual_input/annotated_model.step?download=true",
        "colored_faces": counts,
        "qc_items_count": len(qc_plan.items),
    }


@router.get("/jobs/{job_id}/dfm-3d", response_model=Dfm3DReport)
async def get_dfm_3d_report(request: Request, job_id: str) -> Dfm3DReport:
    """Return 3D-DFM Engine v3 report (computes on demand if a STEP file exists)."""
    job = await _require_job(request, job_id)
    store = _store(request)
    pipeline = _pipeline(request)

    existing = await store.get_dfm_3d_report(job_id)
    if existing:
        return Dfm3DReport(
            job_id=job_id,
            material=existing["material"] or "Onbekend",
            recommended_axes=existing["recommended_axes"],
            requires_5_axis=existing["requires_5_axis"],
            rotational_hint=existing["rotational_hint"],
            error_count=int(existing["summary"].get("error_count", 0)),
            warning_count=int(existing["summary"].get("warning_count", 0)),
            findings=existing["findings"],
        )

    jd = pipeline.job_dir(job_id)
    v = job.get("current_version") or 1
    step_path = jd / "original.step"
    if not step_path.is_file():
        step_path = jd / "versions" / f"v{v}" / "model.step"
    if not step_path.is_file():
        raise HTTPException(404, "Geen STEP-bestand beschikbaar voor 3D-DFM analyse.")

    mat = None
    if job.get("current_version") and pipeline.spec_path(job_id, v).exists():
        try:
            mat = pipeline.load_spec(job_id, v).material
        except Exception:  # noqa: BLE001
            pass

    rep = await asyncio.to_thread(analyze_step_dfm_3d, step_path, job_id=job_id, material=mat, settings=pipeline.s)
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    await store.save_dfm_3d_report(
        job_id=job_id,
        material=rep.material,
        recommended_axes=rep.recommended_axes,
        requires_5_axis=rep.requires_5_axis,
        rotational_hint=rep.rotational_hint,
        findings=[f.model_dump(mode="json") for f in rep.findings],
        summary={"error_count": rep.error_count, "warning_count": rep.warning_count},
        created_at=now_iso,
    )
    return rep
