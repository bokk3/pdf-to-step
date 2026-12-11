"""Parametric templates + blank jobs (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.3, §5). Zero AI calls."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.api.drawings import _new_job
from app.api.jobs import _pipeline, _require_job, _store
from app.schemas.part_spec import PartSpec
from app.schemas.template import TemplateFromJobRequest, TemplateInstantiateRequest
from app.services import template_engine as te

router = APIRouter(prefix="/api", tags=["templates"])


def _get(request: Request, template_id: str):
    try:
        return te.get_template(_pipeline(request).s, template_id)
    except KeyError as exc:
        raise HTTPException(404, f"onbekend sjabloon '{template_id}'") from exc


@router.get("/templates")
async def list_templates(request: Request) -> list[dict]:
    return [te.summary(t).model_dump() for t in te.list_templates(_pipeline(request).s)]


@router.get("/templates/{template_id}")
async def get_template(request: Request, template_id: str) -> dict:
    return _get(request, template_id).model_dump(mode="json")


@router.post("/templates/{template_id}/preview")
async def preview(request: Request, template_id: str, body: TemplateInstantiateRequest | None = None) -> dict:
    """Parameters + constraints -> PartSpec 2.0 (nothing written to disk)."""
    return te.preview(_get(request, template_id), (body or TemplateInstantiateRequest()).params).model_dump(mode="json")


@router.post("/templates/{template_id}/instantiate", status_code=202)
async def instantiate(request: Request, template_id: str, body: TemplateInstantiateRequest | None = None) -> dict:
    """Create a job and compile STEP, GLB, ISO drawing and setup sheet deterministically."""
    body = body or TemplateInstantiateRequest()
    t = _get(request, template_id)
    try:
        spec = te.instantiate(t, body.params, body.part_name)
    except te.TemplateFailure as exc:
        raise HTTPException(422, detail=[e.model_dump() for e in exc.errors]) from exc
    name = f"{spec.part_name or template_id}.template"
    job = await _new_job(request, name, {})
    await _store(request).add_event(job["id"], "queued", f"Sjabloon {t.name}: {len(spec.features)} features", progress=0.01,
                                    data={"template_id": template_id, "params": te.resolve_params(t, body.params)[0]})
    _pipeline(request).start_from_spec(job["id"], spec, "template", reason=f"template {template_id}")
    return {"job_id": job["id"], "status": "queued", "filename": name, "part_name": spec.part_name}


@router.post("/templates/from-job/{job_id}", status_code=201)
async def from_job(request: Request, job_id: str, body: TemplateFromJobRequest) -> dict:
    job = await _require_job(request, job_id)
    pipeline = _pipeline(request)
    v = body.version or job["current_version"]
    if not v:
        raise HTTPException(409, "job heeft nog geen PartSpec")
    try:
        t = te.template_from_spec(pipeline.load_spec(job_id, v), body, job_id)
        path = te.save_custom(pipeline.s, t)
        te.instantiate(t, {})  # the saved template must reproduce the job
    except te.TemplateFailure as exc:
        raise HTTPException(422, detail=[e.model_dump() for e in exc.errors]) from exc
    return {"template_id": t.template_id, "file": path.name, "parameters": [p.key for p in t.parameters]}


@router.post("/jobs/blank", status_code=202)
async def blank_job(request: Request, body: dict | None = None) -> dict:
    """Empty PartSpec 2.0 (stock only) to draft from scratch in the 2D sketchpad; compiled without AI."""
    body = body or {}
    mfg_mode = "fdm_print" if body.get("manufacturing_mode") == "fdm_print" else "cnc"
    default_mat = "Prusament PETG" if mfg_mode == "fdm_print" else "AlMgSi1 (6082-T6)"
    stock = {"length_x": float(body.get("length_x", 150)), "width_y": float(body.get("width_y", 80)),
             "thickness_z": float(body.get("thickness_z", 20)), "confidence": 1.0}
    try:
        spec = PartSpec.model_validate({"schema_version": "2.0", "input_source": "manual",
                                        "part_name": body.get("part_name") or "Nieuw onderdeel",
                                        "material": body.get("material") or default_mat,
                                        "general_tolerance": "ISO 2768-mK", "stock": stock})
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    name = f"{spec.part_name}.sketch2d"
    job = await _new_job(request, name, {}, manufacturing_mode=mfg_mode)
    await _store(request).add_event(job["id"], "queued", "Leeg onderdeel (2D-schetsblok)", progress=0.01)
    _pipeline(request).start_from_spec(job["id"], spec, "manual", reason="blank part (sketchpad)")
    return {"job_id": job["id"], "status": "queued", "filename": name, "manufacturing_mode": mfg_mode}
