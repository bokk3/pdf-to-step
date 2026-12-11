"""REST API for the 3D Printing (FDM / Prusa) workflow."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app.api.jobs import _detail, _pipeline, _require_job, _store
from app.auth_tailscale import resolve_user
from app.schemas.printing import (
    FilamentLibrary,
    ManufacturingModePatch,
    MeshRepairRequest,
    PrintAnalysisReport,
    PrintExportResponse,
    PrintQuoteResult,
    PrintSettings,
    PrintSliceResult,
    PrinterLibrary,
    PrinterSendRequest,
    PrinterSendResponse,
)
from app.services.printing import (
    get_filament,
    get_printer,
    load_filaments,
    load_printers,
    save_filaments,
    save_printers,
)
from app.services.printing.mesh_io import (
    export_binary_stl,
    export_mesh_glb,
    export_threemf,
    orient_and_ground_mesh,
    repair_mesh,
    resolve_job_mesh,
)
from app.services.printing.print_dfm import analyze_printability
from app.services.printing.quoting_print import compute_print_quote
from app.services.printing.slicer_engine import (
    get_print_health,
    run_print_slice,
    send_to_printer,
)

router = APIRouter(prefix="/api", tags=["printing"])


def _settings(request: Request):
    return request.app.state.settings


def _load_job_spec_opt(pipeline, job_id: str, version: int | None) -> dict[str, Any] | None:
    if not version:
        return None
    sp = pipeline.spec_path(job_id, version)
    if not sp.is_file():
        return None
    try:
        return json.loads(sp.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


@router.get("/print/health")
async def print_health(request: Request) -> dict[str, Any]:
    """Live availability of Tier 1 estimator and Tier 2 PrusaSlicer CLI."""
    return await asyncio.to_thread(get_print_health, _settings(request))


@router.get("/printers", response_model=PrinterLibrary)
async def get_printers(request: Request) -> PrinterLibrary:
    return load_printers(_settings(request))


@router.put("/printers", response_model=PrinterLibrary)
async def put_printers(request: Request, body: PrinterLibrary) -> PrinterLibrary:
    return save_printers(_settings(request), body)


@router.get("/filaments", response_model=FilamentLibrary)
async def get_filaments(request: Request) -> FilamentLibrary:
    return load_filaments(_settings(request))


@router.put("/filaments", response_model=FilamentLibrary)
async def put_filaments(request: Request, body: FilamentLibrary) -> FilamentLibrary:
    return save_filaments(_settings(request), body)


@router.patch("/jobs/{job_id}/manufacturing-mode")
async def patch_manufacturing_mode(request: Request, job_id: str, body: ManufacturingModePatch) -> dict[str, Any]:
    """Switch a job between CNC and 3D Print lens without mutating any CAD/CAM data."""
    await _require_job(request, job_id)
    store = _store(request)
    await store.update_job(job_id, manufacturing_mode=body.manufacturing_mode)
    job = await store.get_job(job_id)
    return _detail(_pipeline(request), job)  # type: ignore[arg-type]


@router.post("/jobs/{job_id}/print/analyze", response_model=PrintAnalysisReport)
async def analyze_job_print(
    request: Request,
    job_id: str,
    body: PrintSettings | None = None,
) -> PrintAnalysisReport:
    """Run FDM Printability DFM, generate overhang heatmap GLB, and rank print orientations."""
    job = await _require_job(request, job_id)
    s = _settings(request)
    pipeline = _pipeline(request)
    jd = pipeline.job_dir(job_id)
    cfg = body or PrintSettings(resolution=s.print_default_resolution)
    printer = get_printer(s, cfg.printer_id)
    filament = get_filament(s, cfg.filament_id)

    try:
        base_mesh, _src = await asyncio.to_thread(resolve_job_mesh, jd, job["current_version"], cfg.resolution)
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, f"Kan 3D-model niet laden voor printanalyse: {exc}") from exc

    part_spec = _load_job_spec_opt(pipeline, job_id, job["current_version"])
    print_dir = jd / "print"
    print_dir.mkdir(parents=True, exist_ok=True)
    ov_path = print_dir / "print_overhang.glb"
    ov_url = f"/api/jobs/{job_id}/artifacts/print/print_overhang.glb"

    report = await asyncio.to_thread(
        analyze_printability,
        job_id,
        base_mesh,
        printer,
        filament,
        cfg,
        part_spec=part_spec,
        overhang_glb_path=ov_path,
        overhang_glb_url=ov_url,
    )
    (print_dir / "print_analysis.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return report


@router.get("/jobs/{job_id}/print/analysis", response_model=PrintAnalysisReport)
async def get_job_print_analysis(
    request: Request,
    job_id: str,
    printer_id: str = Query(""),
    filament_id: str = Query(""),
) -> PrintAnalysisReport:
    """Return latest saved printability report, or compute one on first visit."""
    await _require_job(request, job_id)
    jd = _pipeline(request).job_dir(job_id)
    cached = jd / "print" / "print_analysis.json"
    if cached.is_file():
        try:
            return PrintAnalysisReport.model_validate_json(cached.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    return await analyze_job_print(
        request,
        job_id,
        PrintSettings(printer_id=printer_id, filament_id=filament_id),
    )


@router.post("/jobs/{job_id}/print/repair")
async def repair_job_mesh(request: Request, job_id: str, body: MeshRepairRequest) -> dict[str, Any]:
    """Repair and/or rescale an uploaded mesh (STL/3MF) into a new version and re-run print analysis."""
    job = await _require_job(request, job_id)
    s = _settings(request)
    pipeline = _pipeline(request)
    store = _store(request)
    jd = pipeline.job_dir(job_id)

    try:
        mesh, src = await asyncio.to_thread(resolve_job_mesh, jd, job["current_version"], "standard")
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc)) from exc

    if not src.startswith("mesh:") and (job.get("input_mode") or "") != "mesh":
        raise HTTPException(400, "Mesh-herstel/schaling is alleen bedoeld voor STL/3MF mesh-uploads (bewerk voor B-Rep de PartSpec).")

    repaired, notes = await asyncio.to_thread(
        repair_mesh,
        mesh,
        fill_holes=body.fill_holes,
        fix_normals=body.fix_normals,
        scale_factor=body.scale_factor,
    )
    repaired = orient_and_ground_mesh(repaired, (0.0, 0.0, 0.0))

    new_v = int(job["current_version"] or 0) + 1
    vdir = jd / "versions" / f"v{new_v}"
    vdir.mkdir(parents=True, exist_ok=True)
    stem = Path(job["filename"]).stem
    await asyncio.to_thread(export_binary_stl, repaired, vdir / "model.stl")
    await asyncio.to_thread(export_threemf, repaired, vdir / "model.3mf", part_name=stem)
    await asyncio.to_thread(export_mesh_glb, repaired, vdir / "preview.glb")

    await store.update_job(
        job_id,
        current_version=new_v,
        status="ready",
        stage="ready",
        progress=1.0,
        message=f"Mesh v{new_v}: " + "; ".join(notes),
    )
    await store.add_event(job_id, "ready", f"Mesh hersteld (v{new_v}): " + "; ".join(notes), progress=1.0)

    # Refresh cached print analysis on the repaired mesh
    report = await analyze_job_print(request, job_id, PrintSettings())
    updated = await store.get_job(job_id)
    return {
        "job": _detail(pipeline, updated),  # type: ignore[arg-type]
        "notes": notes,
        "analysis": report.model_dump(mode="json"),
    }


@router.post("/jobs/{job_id}/print/export", response_model=PrintExportResponse)
async def export_job_print_files(
    request: Request,
    job_id: str,
    body: PrintSettings | None = None,
) -> PrintExportResponse:
    """Export oriented high-resolution binary STL and PrusaSlicer-ready 3MF for any job (B-Rep or mesh)."""
    job = await _require_job(request, job_id)
    s = _settings(request)
    pipeline = _pipeline(request)
    jd = pipeline.job_dir(job_id)
    cfg = body or PrintSettings(resolution=s.print_default_resolution)

    try:
        base_mesh, _src = await asyncio.to_thread(resolve_job_mesh, jd, job["current_version"], cfg.resolution)
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, f"Kan 3D-model niet exporteren naar STL/3MF: {exc}") from exc

    oriented = await asyncio.to_thread(orient_and_ground_mesh, base_mesh, cfg.rotation_xyz_deg)
    print_dir = jd / "print"
    print_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(job["filename"]).stem

    stl_path = print_dir / "model_print.stl"
    threemf_path = print_dir / "model_print.3mf"
    printer = get_printer(s, cfg.printer_id)
    filament = get_filament(s, cfg.filament_id)

    stl_bytes = await asyncio.to_thread(export_binary_stl, oriented, stl_path)
    threemf_bytes = await asyncio.to_thread(
        export_threemf,
        oriented,
        threemf_path,
        part_name=stem,
        metadata={
            "Printer": printer.name,
            "Filament": filament.name,
            "Resolution": cfg.resolution,
            "RotationXYZ": ",".join(f"{a:g}" for a in cfg.rotation_xyz_deg),
        },
    )
    return PrintExportResponse(
        job_id=job_id,
        resolution=cfg.resolution,
        rotation_xyz_deg=cfg.rotation_xyz_deg,
        triangles=int(len(oriented.faces)),
        stl_url=f"/api/jobs/{job_id}/artifacts/print/model_print.stl?download=true",
        threemf_url=f"/api/jobs/{job_id}/artifacts/print/model_print.3mf?download=true",
        stl_bytes=stl_bytes,
        threemf_bytes=threemf_bytes,
    )


@router.post("/jobs/{job_id}/print/slice", response_model=PrintSliceResult)
async def slice_job_print(
    request: Request,
    job_id: str,
    body: PrintSettings | None = None,
    prefer_cli: bool = Query(True),
) -> PrintSliceResult:
    """Export STL/3MF and run Tier 2 PrusaSlicer CLI (when installed) or Tier 1 estimator; stores run in DB."""
    job = await _require_job(request, job_id)
    s = _settings(request)
    pipeline = _pipeline(request)
    store = _store(request)
    jd = pipeline.job_dir(job_id)
    cfg = body or PrintSettings(resolution=s.print_default_resolution)
    printer = get_printer(s, cfg.printer_id)
    filament = get_filament(s, cfg.filament_id)

    try:
        base_mesh, _src = await asyncio.to_thread(resolve_job_mesh, jd, job["current_version"], cfg.resolution)
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, f"Slicen mislukt bij laden van 3D-model: {exc}") from exc

    stem = Path(job["filename"]).stem
    result, output_files = await asyncio.to_thread(
        run_print_slice,
        s,
        job_id,
        jd,
        stem,
        base_mesh,
        printer,
        filament,
        cfg,
        prefer_cli=prefer_cli,
    )

    user = resolve_user(request.headers, s)
    saved = await store.create_print_run(
        job_id=job_id,
        printer_id=printer.id,
        filament_id=filament.id,
        tier=result.tier,
        status=result.status,
        settings=cfg.model_dump(mode="json"),
        estimated_time_min=result.estimated_time_min,
        estimated_grams=result.total_grams,
        estimated_cost_eur=result.estimated_cost_eur,
        output_files=output_files,
        warnings=result.warnings,
        created_by=user.login,
    )
    result.run_id = saved["id"]
    result.created_at = saved["created_at"]
    return result


@router.get("/jobs/{job_id}/print/runs")
async def list_job_print_runs(request: Request, job_id: str) -> list[dict[str, Any]]:
    await _require_job(request, job_id)
    return await _store(request).list_print_runs(job_id)


@router.post("/jobs/{job_id}/print/quote", response_model=PrintQuoteResult)
async def quote_job_print(
    request: Request,
    job_id: str,
    body: PrintSettings | None = None,
) -> PrintQuoteResult:
    """Compute FDM print quote with plate nesting and optional side-by-side CNC vs. 3D Print comparison."""
    job = await _require_job(request, job_id)
    s = _settings(request)
    pipeline = _pipeline(request)
    store = _store(request)
    jd = pipeline.job_dir(job_id)
    cfg = body or PrintSettings(resolution=s.print_default_resolution)
    printer = get_printer(s, cfg.printer_id)
    filament = get_filament(s, cfg.filament_id)

    try:
        base_mesh, _src = await asyncio.to_thread(resolve_job_mesh, jd, job["current_version"], cfg.resolution)
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc)) from exc

    runs = await store.list_print_runs(job_id)
    last_slice = runs[0] if runs else None

    # Fetch latest CNC quote v2 if available for side-by-side comparison
    cnc_quote: dict[str, Any] | None = None
    try:
        cnc_quote = await store.get_latest_quote_v2(job_id)
    except Exception:  # noqa: BLE001
        cnc_quote = None

    return await asyncio.to_thread(
        compute_print_quote,
        job_id,
        base_mesh,
        printer,
        filament,
        cfg,
        last_slice=last_slice,
        cnc_quote_v2=cnc_quote,
    )


@router.post("/jobs/{job_id}/print/send-to-printer", response_model=PrinterSendResponse)
@router.post("/jobs/{job_id}/print/send-prusalink", response_model=PrinterSendResponse, include_in_schema=False)
async def send_job_to_printer(
    request: Request,
    job_id: str,
    body: PrinterSendRequest,
) -> PrinterSendResponse:
    """Upload the latest sliced .gcode/.bgcode to a configured local 3D printer (Moonraker / OctoPrint / PrusaLink)."""
    job = await _require_job(request, job_id)
    s = _settings(request)
    jd = _pipeline(request).job_dir(job_id)
    printer = get_printer(s, body.printer_id)

    ext = "bgcode" if body.artifact_key == "bgcode" else "gcode"
    fpath = jd / "print" / f"model_print.{ext}"
    if not fpath.is_file():
        alt = jd / "print" / ("model_print.gcode" if ext == "bgcode" else "model_print.bgcode")
        if alt.is_file():
            fpath = alt
        else:
            raise HTTPException(
                409,
                "Geen geslicete G-code gevonden voor deze job. Slice eerst met een lokale CLI-slicer (OrcaSlicer / PrusaSlicer / CuraEngine) of open de .3mf in je slicer.",
            )

    remote_name = f"{Path(job['filename']).stem}{fpath.suffix}"
    try:
        return await send_to_printer(
            printer,
            fpath,
            remote_filename=remote_name,
            start_print=body.start_print,
            api_key_override=body.api_key_override,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
