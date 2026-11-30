"""REST API for v5.5 Standardized 7-Step CAM SOP Engine (SPEC_V5_5 §5)."""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.cam import _cam
from app.api.jobs import _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, get_current_user, require_engineer
from app.config import Settings
from app.schemas.cam_sop import SOPExecutionPlan, SOPRecipe
from app.services.cam.base import CAMBackendId, CAMRequest
from app.services.cam.tools_sync import tools_for_freecad_worker
from app.services.cam_sop.freecad_sop_translator import translate_sop_to_freecad
from app.services.cam_sop.fusion_sop_translator import translate_sop_to_fusion
from app.services.cam_sop.sop_compiler import (
    DEFAULT_SOPS_DIR,
    compile_sop_execution_plan,
    load_sop_recipe,
)
from app.services.nc_planner import get_machine_profile, load_machine_profiles
from app.services.shop_config import DEFAULTS_DIR
from app.services.tool_library import material_group

router = APIRouter(prefix="/api", tags=["cam_sop"])


def sops_dir_for_settings(settings: Settings) -> Path:
    """Return `data/cam_sops/` directory, seeding default Alu/Steel JSON recipes if absent."""
    target = settings.data_dir / "cam_sops"
    target.mkdir(parents=True, exist_ok=True)
    if not any(target.glob("*.json")):
        for src_dir in (DEFAULT_SOPS_DIR, DEFAULTS_DIR / "cam_sops"):
            if src_dir.is_dir():
                for f in sorted(src_dir.glob("*.json")):
                    dst = target / f.name
                    if not dst.exists():
                        shutil.copyfile(f, dst)
                if any(target.glob("*.json")):
                    break
    return target


def list_all_sop_recipes(settings: Settings) -> list[SOPRecipe]:
    d = sops_dir_for_settings(settings)
    recipes: list[SOPRecipe] = []
    for p in sorted(d.glob("*.json")):
        try:
            recipes.append(SOPRecipe.model_validate(json.loads(p.read_text(encoding="utf-8"))))
        except Exception:  # noqa: BLE001
            continue
    return recipes


def _apply_step_overrides(recipe: SOPRecipe, step_overrides: dict[str, Any] | None) -> SOPRecipe:
    """Apply declarative per-step toggles or parameter overrides without mutating the JSON file."""
    if not step_overrides:
        return recipe
    data = recipe.model_dump(mode="python")
    steps_dict = data.get("steps", {})
    for key, val in step_overrides.items():
        if key not in steps_dict:
            continue
        if isinstance(val, bool):
            steps_dict[key]["enabled"] = val
        elif isinstance(val, dict):
            steps_dict[key].update(val)
    return SOPRecipe.model_validate(data)


def _resolve_job_part_spec(request: Request, job: dict[str, Any]) -> dict[str, Any]:
    """Resolve `PartSpec` dict across prismatic, turn_mill (Op 2), parametric_family & dual_input jobs."""
    pipeline = _pipeline(request)
    job_id = job["id"]
    jd = pipeline.job_dir(job_id)
    v = job.get("current_version") or 1

    if job.get("current_version") and pipeline.spec_path(job_id, v).exists():
        return pipeline.load_spec(job_id, v).model_dump(mode="json")

    op2_tm = jd / "turn_mill" / "op2_part_spec.json"
    if op2_tm.is_file():
        return json.loads(op2_tm.read_text(encoding="utf-8"))

    # Fallback: synthesize from B-Rep StepGeometryInventory (+ family_meta / pdf_annotations)
    inv_path = jd / "dual_input" / "step_inventory.json"
    if not inv_path.is_file():
        inv_path = jd / "cam_5ax" / "step_inventory.json"
    if inv_path.is_file():
        inv = json.loads(inv_path.read_text(encoding="utf-8"))
        fam_p = jd / "family" / "family_meta.json"
        ann_p = jd / "dual_input" / "pdf_annotations.json"
        fam = json.loads(fam_p.read_text(encoding="utf-8")) if fam_p.is_file() else {}
        ann = json.loads(ann_p.read_text(encoding="utf-8")) if ann_p.is_file() else {}
        bmin = inv.get("bbox_min") or [0.0, 0.0, 0.0]
        bmax = inv.get("bbox_max") or [100.0, 100.0, 20.0]
        features: list[dict[str, Any]] = []
        for grp in inv.get("cylinder_groups") or []:
            ax = grp.get("axis") or [0.0, 0.0, 1.0]
            if grp.get("is_internal") and abs(float(ax[2])) > 0.99:
                for idx, ctr in enumerate(grp.get("centers") or [], start=1):
                    features.append(
                        {
                            "id": f"H_{grp.get('group_id', 'cyl')}_{idx}",
                            "type": "hole",
                            "center_x": float(ctr[0]),
                            "center_y": float(ctr[1]),
                            "diameter": float(grp.get("diameter_mm", 8.0)),
                            "depth": grp.get("depth_mm") or (float(bmax[2]) - float(bmin[2])),
                        }
                    )
        return {
            "part_name": fam.get("part_name") or ann.get("part_name") or Path(job["filename"]).stem,
            "material": fam.get("material") or ann.get("material") or "AlMgSi1 (6082-T6)",
            "stock": {
                "length_x": round(float(bmax[0]) - float(bmin[0]), 3),
                "width_y": round(float(bmax[1]) - float(bmin[1]), 3),
                "thickness_z": round(float(bmax[2]) - float(bmin[2]), 3),
            },
            "features": features,
            "edge_treatments": [],
        }

    raise HTTPException(409, "Job heeft nog geen geldig PartSpec of STEP-geometrie voor de 7-staps CAM SOP.")


def _pick_default_sop_id(material_name: str, recipes: list[SOPRecipe]) -> str:
    mgrp = material_group(material_name)
    for r in recipes:
        if r.material_group == mgrp:
            return r.sop_id
    if mgrp in ("steel", "stainless"):
        for r in recipes:
            if r.material_group in ("steel", "stainless"):
                return r.sop_id
    return recipes[0].sop_id if recipes else "standard_milling_alu_v1"


def _compile_for_job(
    request: Request,
    job: dict[str, Any],
    *,
    sop_id: str | None = None,
    setup_index: int = 1,
    clamp_bite_mm: float | None = None,
    machine_profile_id: str | None = None,
    step_overrides: dict[str, Any] | None = None,
) -> tuple[SOPExecutionPlan, SOPRecipe, Any, dict[str, Any]]:
    settings = _pipeline(request).s
    sops_dir = sops_dir_for_settings(settings)
    recipes = list_all_sop_recipes(settings)
    part_spec = _resolve_job_part_spec(request, job)

    chosen_sop_id = sop_id or _pick_default_sop_id(str(part_spec.get("material") or ""), recipes)
    try:
        base_recipe = load_sop_recipe(chosen_sop_id, sops_dir=sops_dir)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc

    effective_recipe = _apply_step_overrides(base_recipe, step_overrides)

    profiles = load_machine_profiles(settings).profiles
    profile = (
        get_machine_profile(settings, machine_profile_id)
        if machine_profile_id
        else (profiles[0] if profiles else None)
    )
    if profile is None:
        raise HTTPException(404, f"Machineprofiel '{machine_profile_id}' niet gevonden.")

    mat_grp = material_group(str(part_spec.get("material") or effective_recipe.material_group))
    tools = tools_for_freecad_worker(settings, mat_grp, profile)

    # Default clamp bite for Op 2 (softjaws/fixture plate) is 0 unless caller explicitly sets clamp_bite_mm
    eff_clamp = clamp_bite_mm if clamp_bite_mm is not None else (0.0 if setup_index >= 2 else effective_recipe.default_clamp_bite_mm)

    plan = compile_sop_execution_plan(
        job_id=job["id"],
        part_spec=part_spec,
        recipe=effective_recipe,
        tools=tools,
        setup_index=setup_index,
        clamp_bite_mm=eff_clamp,
        max_machine_rpm=profile.max_rpm,
    )
    return plan, effective_recipe, profile, part_spec


# --------------------------------------------------------------------------- #
# REST Endpoints (SPEC_V5_5 §5)
# --------------------------------------------------------------------------- #


@router.get("/cam/sops")
async def list_cam_sops(request: Request) -> dict[str, Any]:
    """List all declarative 7-step SOP recipes in `data/cam_sops/`."""
    settings = _pipeline(request).s
    recipes = list_all_sop_recipes(settings)
    return {
        "sops_dir": str(sops_dir_for_settings(settings)),
        "recipes": [r.model_dump(mode="json") for r in recipes],
    }


@router.put("/cam/sops/{sop_id}")
async def save_cam_sop_recipe(
    request: Request,
    sop_id: str,
    body: SOPRecipe,
    user: TailscaleUser = Depends(require_engineer),
) -> dict[str, Any]:
    """Save or update a declarative 7-step SOP JSON recipe in `data/cam_sops/`."""
    del user
    if body.sop_id != sop_id:
        body = body.model_copy(update={"sop_id": sop_id})
    d = sops_dir_for_settings(_pipeline(request).s)
    safe_name = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in sop_id)
    out_p = d / f"{safe_name}.json"
    out_p.write_text(body.model_dump_json(indent=2), encoding="utf-8")
    return body.model_dump(mode="json")


class SOPPreviewRequest(BaseModel):
    sop_id: str | None = None
    setup_index: int = Field(default=1, ge=1, le=6)
    clamp_bite_mm: float | None = Field(default=None, ge=0.0, le=30.0)
    machine_profile_id: str | None = None
    step_overrides: dict[str, Any] = Field(default_factory=dict)


@router.post("/jobs/{job_id}/cam/sop/preview")
async def preview_cam_sop(
    request: Request,
    job_id: str,
    body: SOPPreviewRequest | None = None,
) -> dict[str, Any]:
    """Compile a deterministic 7-step `SOPExecutionPlan` in < 20 ms without invoking FreeCAD/Fusion."""
    job = await _require_job(request, job_id)
    req = body or SOPPreviewRequest()
    plan, recipe, profile, _ = _compile_for_job(
        request,
        job,
        sop_id=req.sop_id,
        setup_index=req.setup_index,
        clamp_bite_mm=req.clamp_bite_mm,
        machine_profile_id=req.machine_profile_id,
        step_overrides=req.step_overrides,
    )
    fc_preview = translate_sop_to_freecad(plan, dialect=profile.dialect)
    f360_preview = translate_sop_to_fusion(plan)
    return {
        "plan": plan.model_dump(mode="json"),
        "recipe": recipe.model_dump(mode="json"),
        "machine_profile_id": profile.id,
        "dialect": profile.dialect,
        "freecad_op_count": len(fc_preview["sop_operations"]),
        "fusion_op_count": len(f360_preview["fusion_sop_operations"]),
    }


class SOPRunRequest(BaseModel):
    backend: Literal["freecad_headless", "fusion_bridge"] = "freecad_headless"
    sop_id: str | None = None
    setup_index: int = Field(default=1, ge=1, le=6)
    clamp_bite_mm: float | None = Field(default=None, ge=0.0, le=30.0)
    machine_profile_id: str | None = None
    step_overrides: dict[str, Any] = Field(default_factory=dict)
    fusion_experiment: str | None = Field(default=None, description="debug: extra variant operations in Fusion")


@router.post("/jobs/{job_id}/cam/sop/run")
async def run_cam_sop(
    request: Request,
    job_id: str,
    body: SOPRunRequest,
    user: TailscaleUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Compile + translate the 7-step SOP and dispatch to Tier 2 (FreeCAD 1.1) or Tier 3 (Fusion 360)."""
    job = await _require_job(request, job_id)
    store = _store(request)
    orch = _cam(request)

    plan, _recipe, profile, part_spec = _compile_for_job(
        request,
        job,
        sop_id=body.sop_id,
        setup_index=body.setup_index,
        clamp_bite_mm=body.clamp_bite_mm,
        machine_profile_id=body.machine_profile_id,
        step_overrides=body.step_overrides,
    )

    cam_req = CAMRequest(
        job_id=job_id,
        setup_index=body.setup_index,
        backend=CAMBackendId(body.backend),
        machine_profile_id=profile.id,
        strategy_preset="adaptive_rough_finish",
    )

    if body.backend == "freecad_headless":
        fc_payload = translate_sop_to_freecad(plan, dialect=profile.dialect)
        tier2 = orch.get_backend(CAMBackendId.FREECAD_HEADLESS)
        cam_res = await tier2.run(cam_req, created_by=user.login, extra_manifest=fc_payload)  # type: ignore[call-arg]
    else:
        from app.services.cam.tools_sync import export_fusion_tool_library
        from app.services.cam_sop.fusion_geometry import enrich_fusion_payload

        f360_payload = enrich_fusion_payload(translate_sop_to_fusion(plan), part_spec,
                                             export_fusion_tool_library(_pipeline(request).s, profile=profile),
                                             experiment=body.fusion_experiment, dialect=profile.dialect)
        tier3 = orch.get_backend(CAMBackendId.FUSION_BRIDGE)
        cam_res = await tier3.run(cam_req, created_by=user.login, extra_payload=f360_payload)  # type: ignore[call-arg]

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    all_warnings = list(dict.fromkeys([*plan.warnings, *cam_res.warnings]))
    sop_row = await store.create_cam_sop_run(
        job_id=job_id,
        cam_task_id=cam_res.task_id,
        sop_id=plan.sop_id,
        backend=body.backend,
        setup_index=body.setup_index,
        clamp_bite_mm=plan.clamp_bite_mm,
        overrides=body.step_overrides,
        execution_plan=plan.model_dump(mode="json"),
        warnings=all_warnings,
        created_by=user.login,
        created_at=now_iso,
    )

    return {
        "sop_run_id": sop_row["id"],
        "cam_task_id": cam_res.task_id,
        "cam_result": cam_res.model_dump(mode="json"),
        "execution_plan": plan.model_dump(mode="json"),
        "warnings": all_warnings,
        "nc_download_url": (
            f"/api/jobs/{job_id}/cam/tasks/{cam_res.task_id}/artifact/nc"
            if cam_res.nc_filename
            else None
        ),
        "project_download_url": (
            f"/api/jobs/{job_id}/cam/tasks/{cam_res.task_id}/artifact/project"
            if cam_res.project_filename
            else None
        ),
    }


@router.get("/jobs/{job_id}/cam/sop/runs")
async def list_job_sop_runs(request: Request, job_id: str) -> list[dict[str, Any]]:
    """Return prior 7-step SOP runs for a job enriched with live CAM task status & download links."""
    await _require_job(request, job_id)
    store = _store(request)
    rows = await store.list_cam_sop_runs(job_id)
    tasks = {t["id"]: t for t in await store.list_cam_tasks(job_id)}

    out: list[dict[str, Any]] = []
    for r in rows:
        t = tasks.get(r.get("cam_task_id") or "")
        out.append(
            {
                **r,
                "status": t["status"] if t else "UNKNOWN",
                "nc_filename": t.get("nc_filename") if t else None,
                "project_filename": t.get("project_filename") if t else None,
                "estimated_cycle_sec": t.get("estimated_cycle_sec") if t else None,
                "error_message": t.get("error_message") if t else None,
                "completed_at": t.get("completed_at") if t else None,
                "nc_download_url": (
                    f"/api/jobs/{job_id}/cam/tasks/{t['id']}/artifact/nc"
                    if (t and t.get("nc_filename"))
                    else None
                ),
                "project_download_url": (
                    f"/api/jobs/{job_id}/cam/tasks/{t['id']}/artifact/project"
                    if (t and t.get("project_filename"))
                    else None
                ),
            }
        )
    return out
