"""REST API for the 3D Printing (FDM / Prusa) workflow."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.api.jobs import _detail, _pipeline, _require_job, _store
from app.auth_tailscale import resolve_user
from app.schemas.printing import (
    FilamentLibrary,
    FleetStatusResponse,
    ManufacturingModePatch,
    MeshRepairRequest,
    PrintAnalysisReport,
    PrintExportResponse,
    PrintQueueDispatchRequest,
    PrintQueueItemCreate,
    PrintQueueItemPatch,
    PrintQueueItemView,
    PrintQuoteResult,
    PrintSettings,
    PrintSliceResult,
    PrinterBedStatePatch,
    PrinterControlRequest,
    PrinterControlResponse,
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
from app.services.printing.fleet_manager import (
    control_printer,
    fetch_camera_snapshot,
    match_compatible_printers,
    poll_fleet_status,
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
    """Upload the latest sliced .gcode/.bgcode (or .3mf for Bambu LAN) to a configured local 3D printer."""
    job = await _require_job(request, job_id)
    s = _settings(request)
    jd = _pipeline(request).job_dir(job_id)
    printer = get_printer(s, body.printer_id)

    fpath = _resolve_printable_artifact(jd, body.artifact_key, printer.network_protocol)
    if fpath is None:
        raise HTTPException(
            409,
            "Geen geslicete G-code gevonden voor deze job. Slice eerst met een lokale CLI-slicer (OrcaSlicer / PrusaSlicer / CuraEngine) of exporteer .3MF.",
        )

    remote_name = f"{Path(job['filename']).stem}{fpath.suffix}"
    try:
        res = await send_to_printer(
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

    if body.start_print:
        user = resolve_user(request.headers, s)
        await _store(request).set_printer_bed_state(
            printer.id,
            bed_clear=False,
            updated_by=user.login,
            last_job_id=job_id,
        )
    return res


def _resolve_printable_artifact(job_dir: Path, artifact_key: str, protocol: str) -> Path | None:
    pdir = job_dir / "print"
    candidates: list[Path] = []
    if artifact_key == "bgcode":
        candidates = [pdir / "model_print.bgcode", pdir / "model_print.gcode"]
    elif artifact_key == "threemf":
        candidates = [pdir / "model_print.3mf", pdir / "model_print.gcode"]
    elif artifact_key == "auto" and protocol == "bambu_lan":
        candidates = [pdir / "model_print.gcode", pdir / "model_print.3mf"]
    else:
        candidates = [pdir / "model_print.gcode", pdir / "model_print.bgcode"]
        if protocol == "bambu_lan":
            candidates.append(pdir / "model_print.3mf")
    for p in candidates:
        if p.is_file():
            return p
    return None


def _cached_part_bbox(job_dir: Path) -> tuple[float, float, float] | None:
    analysis_path = job_dir / "print" / "print_analysis.json"
    if not analysis_path.is_file():
        return None
    try:
        data = json.loads(analysis_path.read_text(encoding="utf-8"))
        bbox = (data.get("mesh") or {}).get("bbox_mm")
        if isinstance(bbox, list) and len(bbox) == 3:
            return (float(bbox[0]), float(bbox[1]), float(bbox[2]))
    except Exception:  # noqa: BLE001
        return None
    return None


async def _enrich_queue_item(
    request: Request,
    row: dict[str, Any],
    *,
    statuses_by_id: dict[str, Any],
    bed_states: dict[str, dict[str, Any]],
) -> PrintQueueItemView:
    s = _settings(request)
    store = _store(request)
    pipeline = _pipeline(request)
    job = await store.get_job(row["job_id"])
    jd = pipeline.job_dir(row["job_id"])
    printers = load_printers(s).profiles
    filament = get_filament(s, row.get("filament_id") or "") if row.get("filament_id") else None
    bbox = _cached_part_bbox(jd)
    matches = match_compatible_printers(
        part_bbox_mm=bbox,
        filament=filament,
        printers=printers,
        statuses_by_id=statuses_by_id,
        bed_states=bed_states,
    )
    pdir = jd / "print"
    return PrintQueueItemView(
        id=row["id"],
        job_id=row["job_id"],
        job_filename=job["filename"] if job else row["job_id"],
        printer_id=row.get("printer_id") or "",
        assigned_printer_id=row.get("assigned_printer_id"),
        filament_id=row.get("filament_id") or "",
        copies=int(row.get("copies") or 1),
        copies_completed=int(row.get("copies_completed") or 0),
        priority=int(row.get("priority") or 5),
        status=row.get("status") or "queued",
        settings=row.get("settings") or {},
        notes=row.get("notes") or "",
        last_error=row.get("last_error"),
        created_by=row.get("created_by") or "",
        created_at=row.get("created_at") or "",
        updated_at=row.get("updated_at") or "",
        compatible_printers=matches,
        has_gcode=(pdir / "model_print.gcode").is_file() or (pdir / "model_print.bgcode").is_file(),
        has_threemf=(pdir / "model_print.3mf").is_file(),
    )


# ---- 3D Printer Fleet Manager Endpoints ------------------------------------------------------------------


@router.get("/fleet/status", response_model=FleetStatusResponse)
async def get_fleet_status(request: Request) -> FleetStatusResponse:
    """Poll live telemetry (temps, state, progress, camera & bed-clear status) for all configured 3D printers."""
    s = _settings(request)
    store = _store(request)
    printers = load_printers(s).profiles
    bed_states = await store.list_printer_bed_states()
    fleet = await poll_fleet_status(printers, bed_states)
    # If any printer reports finished/printing, reflect bed occupancy accurately
    for p in fleet.printers:
        if p.state in ("finished", "printing"):
            p.bed_clear = False
    fleet.summary["idle_ready"] = sum(1 for r in fleet.printers if r.online and r.state == "idle" and r.bed_clear)
    fleet.summary["needs_bed_clear"] = sum(1 for r in fleet.printers if (not r.bed_clear) or r.state == "finished")
    return fleet


@router.post("/printers/{printer_id}/control", response_model=PrinterControlResponse)
async def post_printer_control(
    request: Request,
    printer_id: str,
    body: PrinterControlRequest,
) -> PrinterControlResponse:
    """Send safe pause / resume / cancel command to a configured local 3D printer."""
    s = _settings(request)
    printers = {p.id: p for p in load_printers(s).profiles}
    printer = printers.get(printer_id)
    if not printer:
        raise HTTPException(404, f"Printer '{printer_id}' niet gevonden")
    try:
        return await control_printer(printer, body.action, api_key_override=body.api_key_override)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.post("/printers/{printer_id}/bed-clear")
async def post_printer_bed_clear(
    request: Request,
    printer_id: str,
    body: PrinterBedStatePatch,
) -> dict[str, Any]:
    """Operator confirmation that a printer's build plate has been cleared (or marked occupied)."""
    s = _settings(request)
    printers = {p.id: p for p in load_printers(s).profiles}
    if printer_id not in printers:
        raise HTTPException(404, f"Printer '{printer_id}' niet gevonden")
    user = resolve_user(request.headers, s)
    return await _store(request).set_printer_bed_state(
        printer_id,
        bed_clear=body.bed_clear,
        updated_by=user.login,
    )


@router.get("/printers/{printer_id}/camera/snapshot")
async def get_printer_camera_snapshot(request: Request, printer_id: str) -> Response:
    """Proxy a single webcam JPEG/PNG frame server-side so browser never needs direct LAN/API-key access."""
    s = _settings(request)
    printers = {p.id: p for p in load_printers(s).profiles}
    printer = printers.get(printer_id)
    if not printer:
        raise HTTPException(404, f"Printer '{printer_id}' niet gevonden")
    try:
        content, ctype = await fetch_camera_snapshot(printer)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"Webcam niet bereikbaar: {exc}") from exc
    return Response(content=content, media_type=ctype, headers={"Cache-Control": "no-store"})


# ---- Print Queue Endpoints -------------------------------------------------------------------------------


@router.get("/print/queue", response_model=list[PrintQueueItemView])
async def get_print_queue(
    request: Request,
    include_done: bool = Query(True),
    poll_live: bool = Query(False),
) -> list[PrintQueueItemView]:
    s = _settings(request)
    store = _store(request)
    rows = await store.list_print_queue(include_done=include_done)
    bed_states = await store.list_printer_bed_states()
    statuses_by_id: dict[str, Any] = {}
    if poll_live:
        fleet = await poll_fleet_status(load_printers(s).profiles, bed_states)
        statuses_by_id = {p.printer_id: p for p in fleet.printers}
    return [
        await _enrich_queue_item(request, r, statuses_by_id=statuses_by_id, bed_states=bed_states)
        for r in rows
    ]


@router.post("/print/queue", response_model=PrintQueueItemView)
async def create_print_queue(request: Request, body: PrintQueueItemCreate) -> PrintQueueItemView:
    await _require_job(request, body.job_id)
    s = _settings(request)
    store = _store(request)
    user = resolve_user(request.headers, s)
    filament_id = body.filament_id or (load_filaments(s).filaments[0].id if load_filaments(s).filaments else "petg")
    row = await store.create_print_queue_item(
        job_id=body.job_id,
        printer_id=body.printer_id.strip(),
        filament_id=filament_id,
        copies=body.copies,
        priority=body.priority,
        settings=body.settings,
        notes=body.notes.strip(),
        created_by=user.login,
    )
    bed_states = await store.list_printer_bed_states()
    return await _enrich_queue_item(request, row, statuses_by_id={}, bed_states=bed_states)


@router.patch("/print/queue/{queue_id}", response_model=PrintQueueItemView)
async def patch_print_queue(
    request: Request,
    queue_id: str,
    body: PrintQueueItemPatch,
) -> PrintQueueItemView:
    s = _settings(request)
    store = _store(request)
    existing = await store.get_print_queue_item(queue_id)
    if not existing:
        raise HTTPException(404, f"Wachtrij-item '{queue_id}' niet gevonden")
    updates: dict[str, Any] = {}
    if body.printer_id is not None:
        updates["printer_id"] = body.printer_id.strip()
    if body.filament_id is not None:
        updates["filament_id"] = body.filament_id.strip()
    if body.copies is not None:
        updates["copies"] = body.copies
    if body.copies_completed is not None:
        updates["copies_completed"] = body.copies_completed
    if body.priority is not None:
        updates["priority"] = body.priority
    if body.notes is not None:
        updates["notes"] = body.notes.strip()
    if body.status is not None:
        updates["status"] = body.status

    if body.increment_completed:
        done = int(existing["copies_completed"]) + 1
        total = int(updates.get("copies", existing["copies"]))
        updates["copies_completed"] = min(done, total)
        if done >= total:
            updates["status"] = "completed"
        else:
            updates["status"] = "waiting_bed_clear"
        if existing.get("assigned_printer_id"):
            user = resolve_user(request.headers, s)
            await store.set_printer_bed_state(
                existing["assigned_printer_id"],
                bed_clear=False,
                updated_by=user.login,
                last_job_id=existing["job_id"],
                last_queue_id=queue_id,
            )

    updated = await store.update_print_queue_item(queue_id, **updates)
    bed_states = await store.list_printer_bed_states()
    return await _enrich_queue_item(request, updated, statuses_by_id={}, bed_states=bed_states)  # type: ignore[arg-type]


@router.delete("/print/queue/{queue_id}")
async def delete_print_queue(request: Request, queue_id: str) -> dict[str, bool]:
    deleted = await _store(request).delete_print_queue_item(queue_id)
    if not deleted:
        raise HTTPException(404, f"Wachtrij-item '{queue_id}' niet gevonden")
    return {"ok": True}


@router.post("/print/queue/{queue_id}/dispatch")
async def dispatch_print_queue_item(
    request: Request,
    queue_id: str,
    body: PrintQueueDispatchRequest,
) -> dict[str, Any]:
    """Match a compatible printer, verify 'bed clear' safety gate, upload sliced file, and start printing."""
    s = _settings(request)
    store = _store(request)
    pipeline = _pipeline(request)
    item = await store.get_print_queue_item(queue_id)
    if not item:
        raise HTTPException(404, f"Wachtrij-item '{queue_id}' niet gevonden")

    job = await _require_job(request, item["job_id"])
    printers = load_printers(s).profiles
    printers_by_id = {p.id: p for p in printers}
    bed_states = await store.list_printer_bed_states()
    jd = pipeline.job_dir(item["job_id"])
    filament = get_filament(s, item.get("filament_id") or "")
    bbox = _cached_part_bbox(jd)

    requested_pid = (body.printer_id or item.get("printer_id") or "").strip()
    if requested_pid:
        printer = printers_by_id.get(requested_pid)
        if not printer:
            raise HTTPException(404, f"Printer '{requested_pid}' niet gevonden")
    else:
        # Auto-match best compatible network-connected printer
        fleet = await poll_fleet_status(printers, bed_states)
        statuses_by_id = {p.printer_id: p for p in fleet.printers}
        matches = match_compatible_printers(
            part_bbox_mm=bbox,
            filament=filament,
            printers=printers,
            statuses_by_id=statuses_by_id,
            bed_states=bed_states,
        )
        net_compat = [
            m
            for m in matches
            if m.compatible and printers_by_id[m.printer_id].network_protocol != "none"
        ]
        if not net_compat:
            raise HTTPException(
                422,
                "Geen compatibele netwerk-printer gevonden voor dit onderdeel/filament. Koppel een printer in /settings/printers of kies handmatig.",
            )
        printer = printers_by_id[net_compat[0].printer_id]

    # Bed-clear safety gate: never start blindly on an uncleared plate!
    bed_state = bed_states.get(printer.id) or {"bed_clear": True}
    if not bed_state.get("bed_clear", True) and not body.confirm_bed_clear:
        raise HTTPException(
            409,
            f"Bevestig eerst dat het bouwbed van {printer.name} leeg is voordat de volgende print gestart wordt.",
        )

    user = resolve_user(request.headers, s)
    if body.confirm_bed_clear:
        await store.set_printer_bed_state(printer.id, bed_clear=True, updated_by=user.login)

    fpath = _resolve_printable_artifact(jd, body.artifact_key, printer.network_protocol)
    if fpath is None:
        raise HTTPException(
            409,
            "Geen geslicete G-code (of .3MF voor Bambu LAN) gevonden voor deze job. Slice of exporteer het onderdeel eerst.",
        )

    remote_name = f"{Path(job['filename']).stem}{fpath.suffix}"
    try:
        send_res = await send_to_printer(
            printer,
            fpath,
            remote_filename=remote_name,
            start_print=True,
            api_key_override=body.api_key_override,
        )
    except (ValueError, FileNotFoundError) as exc:
        await store.update_print_queue_item(queue_id, last_error=str(exc))
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        await store.update_print_queue_item(queue_id, status="failed", last_error=str(exc))
        raise HTTPException(502, str(exc)) from exc

    # Mark bed occupied and queue item actively printing
    await store.set_printer_bed_state(
        printer.id,
        bed_clear=False,
        updated_by=user.login,
        last_job_id=item["job_id"],
        last_queue_id=queue_id,
    )
    updated = await store.update_print_queue_item(
        queue_id,
        status="printing",
        assigned_printer_id=printer.id,
        last_error=None,
    )
    bed_states = await store.list_printer_bed_states()
    view = await _enrich_queue_item(request, updated, statuses_by_id={}, bed_states=bed_states)  # type: ignore[arg-type]
    return {
        "ok": True,
        "send": send_res.model_dump(mode="json"),
        "queue_item": view.model_dump(mode="json"),
    }
