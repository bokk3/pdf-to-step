"""Intake fast paths + sketch template (DRAWING_SPEC.md §6): sketch photo, layered DXF, direct STEP."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.jobs import MAX_UPLOAD_BYTES, _artifact_urls, _pipeline, _require_job, _store

router = APIRouter(prefix="/api", tags=["intake"])
IMAGE_TYPES = {b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png", b"RIFF": ".webp", b"BM": ".bmp"}


@router.get("/templates/sketch-a4.pdf")
async def sketch_template() -> Response:
    from app.services.sketch_template import template_pdf

    data = await asyncio.to_thread(template_pdf)
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="schetssjabloon_A4.pdf"',
                             "Cache-Control": "public, max-age=3600"})


async def _read(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "bestand groter dan 50 MB")
    if not data:
        raise HTTPException(400, "leeg bestand")
    return data


async def _new_job(request: Request, name: str, files: dict[str, bytes], *, manufacturing_mode: str = "cnc") -> dict:
    store, pipeline = _store(request), _pipeline(request)
    job = await store.create_job(name, manufacturing_mode=manufacturing_mode)
    jd = pipeline.job_dir(job["id"])
    jd.mkdir(parents=True, exist_ok=True)
    for fname, data in files.items():
        (jd / fname).write_bytes(data)
    return job


@router.post("/jobs/from-dxf", status_code=202)
async def from_dxf(
    request: Request,
    file: UploadFile = File(...),
    manufacturing_mode: Literal["cnc", "fdm_print"] = Query("cnc"),
    preprocess: bool = Query(True, description="Auto-deskew & lighting cleanup for handheld camera photos"),
) -> dict:
    """Layered DXF -> PartSpec -> STEP + drawing, zero AI calls."""
    from app.services.dxf_parser import DxfError, parse_dxf, render_dxf_pdf

    name = Path(file.filename or "part.dxf").name
    data = await _read(file)
    try:
        res = await asyncio.to_thread(parse_dxf, data, Path(name).stem)
    except DxfError as exc:
        raise HTTPException(422, str(exc)) from exc
    job = await _new_job(request, name, {"original.dxf": data}, manufacturing_mode=manufacturing_mode)
    jd = _pipeline(request).job_dir(job["id"])
    try:
        await asyncio.to_thread(render_dxf_pdf, data, jd / "original.pdf")
    except Exception:  # noqa: BLE001 - the preview is optional
        pass
    layers = ", ".join(f"{k} ({v})" for k, v in res.layers.items())
    await _store(request).add_event(job["id"], "queued", f"{name}: lagen {layers}", progress=0.02,
                                    data={"warnings": res.warnings})
    _pipeline(request).start_from_spec(job["id"], res.spec, "dxf", reason="; ".join(res.warnings)[:2000])
    return {"job_id": job["id"], "status": "queued", "filename": name, "warnings": res.warnings}


@router.post("/jobs/from-step", status_code=202)
async def from_step(
    request: Request,
    file: UploadFile = File(...),
    manufacturing_mode: Literal["cnc", "fdm_print"] = Query("cnc"),
    preprocess: bool = Query(True, description="Auto-deskew & lighting cleanup for handheld camera photos"),
) -> dict:
    """Existing 3D STEP: no vision, DFM + drawing on the uploaded B-Rep."""
    name = Path(file.filename or "part.step").name
    data = await _read(file)
    if b"ISO-10303-21" not in data[:200]:
        raise HTTPException(415, "geen STEP-bestand (ISO-10303-21)")
    job = await _new_job(request, name, {"original.step": data}, manufacturing_mode=manufacturing_mode)
    await _store(request).add_event(job["id"], "queued", f"{name} ontvangen ({len(data) / 1024:.0f} KB)", progress=0.01)
    _pipeline(request).start_step_job(job["id"], name)
    return {"job_id": job["id"], "status": "queued", "filename": name}


@router.post("/jobs/from-mesh", status_code=201)
async def from_mesh(
    request: Request,
    file: UploadFile = File(...),
    printer_id: str = Query(""),
    filament_id: str = Query(""),
) -> dict:
    """Direct 3D mesh intake (.stl / .3mf) for the FDM 3D-printing workflow (zero AI, instant analysis)."""
    from app.schemas.printing import PrintSettings
    from app.services.printing import get_filament, get_printer
    from app.services.printing.mesh_io import (
        export_binary_stl,
        export_mesh_glb,
        export_threemf,
        load_mesh_bytes,
        orient_and_ground_mesh,
    )
    from app.services.printing.print_dfm import analyze_printability

    name = Path(file.filename or "model.stl").name
    ext = Path(name).suffix.lower()
    if ext not in (".stl", ".3mf"):
        raise HTTPException(415, "meshbestand verwacht (.stl of .3mf)")
    data = await _read(file)
    try:
        mesh = await asyncio.to_thread(load_mesh_bytes, data, name)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, f"Kan meshbestand niet inlezen: {exc}") from exc

    grounded = await asyncio.to_thread(orient_and_ground_mesh, mesh, (0.0, 0.0, 0.0))
    job = await _new_job(request, name, {f"original{ext}": data}, manufacturing_mode="fdm_print")
    job_id = job["id"]
    store, pipeline = _store(request), _pipeline(request)
    jd = pipeline.job_dir(job_id)
    vdir = jd / "versions" / "v1"
    vdir.mkdir(parents=True, exist_ok=True)
    print_dir = jd / "print"
    print_dir.mkdir(parents=True, exist_ok=True)

    stem = Path(name).stem
    await asyncio.to_thread(export_binary_stl, grounded, vdir / "model.stl")
    await asyncio.to_thread(export_threemf, grounded, vdir / "model.3mf", part_name=stem)
    await asyncio.to_thread(export_mesh_glb, grounded, vdir / "preview.glb")

    s = request.app.state.settings
    printer = get_printer(s, printer_id)
    filament = get_filament(s, filament_id)
    cfg = PrintSettings(printer_id=printer.id, filament_id=filament.id)
    ov_path = print_dir / "print_overhang.glb"
    ov_url = f"/api/jobs/{job_id}/artifacts/print/print_overhang.glb"
    report = await asyncio.to_thread(
        analyze_printability,
        job_id,
        grounded,
        printer,
        filament,
        cfg,
        overhang_glb_path=ov_path,
        overhang_glb_url=ov_url,
    )
    (print_dir / "print_analysis.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")

    dx, dy, dz = report.mesh.bbox_mm
    msg = (
        f"3D-mesh gereed ({dx:.1f} × {dy:.1f} × {dz:.1f} mm · {report.mesh.triangles:,} driehoeken · "
        f"{report.errors} fout, {report.warnings} waarsch.)"
    )
    await store.update_job(
        job_id,
        input_mode="mesh",
        manufacturing_mode="fdm_print",
        current_version=1,
        status="ready",
        stage="ready",
        progress=1.0,
        message=msg,
    )
    await store.add_event(job_id, "ready", msg, progress=1.0)
    return {
        "job_id": job_id,
        "status": "ready",
        "filename": name,
        "input_mode": "mesh",
        "manufacturing_mode": "fdm_print",
        "analysis": report.model_dump(mode="json"),
    }


def _image_bytes_to_pdf(data: bytes) -> tuple[bytes, int, int]:
    """Convert a screenshot/photo (PNG/JPEG/WebP/BMP) into a crisp 1-page PDF for the Vision pipeline."""
    import pymupdf
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as raw:
            im = ImageOps.exif_transpose(raw)
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.getchannel("A"))
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
            w, h = im.size
            if w <= 0 or h <= 0:
                raise ValueError("lege afbeeldingsafmetingen")
            png_buf = io.BytesIO()
            im.save(png_buf, format="PNG")
            png_bytes = png_buf.getvalue()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(415, f"ongeldige afbeelding: {exc}") from exc

    # Align PDF page size with parse_pdf's 300 DPI rasterizer:
    # - large images (>= 2400 px long edge) render 1:1 at 300 DPI without upscaling bloat
    # - smaller screenshots scale neatly to an A4-like 576 pt long edge for crisp tiles & viewer display
    long_edge = max(w, h)
    if long_edge >= 2400:
        scale_pt = 72.0 / 300.0
    else:
        scale_pt = (2400.0 * 72.0 / 300.0) / float(long_edge)
    page_w, page_h = max(72.0, w * scale_pt), max(72.0, h * scale_pt)

    doc = pymupdf.open()
    try:
        page = doc.new_page(width=page_w, height=page_h)
        page.insert_image(page.rect, stream=png_bytes)
        pdf_bytes = doc.tobytes(deflate=True)
    finally:
        doc.close()
    return pdf_bytes, w, h


async def _start_sketch_upload(request: Request, name: str, ext: str, data: bytes, *, manufacturing_mode: str = "cnc") -> dict:
    upload = f"sketch_upload{ext}"
    job = await _new_job(request, name, {upload: data}, manufacturing_mode=manufacturing_mode)
    await _store(request).add_event(job["id"], "queued", f"{name} ontvangen ({len(data) / 1024:.0f} KB)", progress=0.01)
    _pipeline(request).start_sketch_job(job["id"], name, upload)
    return {"job_id": job["id"], "status": "queued", "filename": name, "resolved_mode": "sketch"}


@router.post("/jobs/from-sketch", status_code=202)
async def from_sketch(
    request: Request,
    file: UploadFile = File(...),
    manufacturing_mode: Literal["cnc", "fdm_print"] = Query("cnc"),
    preprocess: bool = Query(True, description="Auto-deskew & lighting cleanup for handheld camera photos"),
) -> dict:
    """Photo / scan of the A4 sketch template: ArUco rectification + sketch extraction, confidence <= 0.75."""
    name = Path(file.filename or "schets.jpg").name
    data = await _read(file)
    ext = next((e for magic, e in IMAGE_TYPES.items() if data.startswith(magic)), None)
    if ext is None:
        raise HTTPException(415, "afbeelding verwacht (JPEG, PNG, WebP of BMP; zet HEIC op de telefoon om naar JPEG)")
    from app.services.sketch_ingestor import MIN_MARKERS, SketchError, decode_image, detect_markers

    try:  # decide before a job exists: enough markers -> sketch pipeline, otherwise a normal drawing (soft fallback)
        found = await asyncio.to_thread(lambda: detect_markers(decode_image(data)))
    except SketchError as exc:
        raise HTTPException(422, str(exc)) from exc  # unreadable / tiny image: nothing to fall back to
    if len(found) >= MIN_MARKERS:
        return await _start_sketch_upload(request, name, ext, data, manufacturing_mode=manufacturing_mode)
    missing = sorted({0, 1, 2, 3} - set(found))
    out = await _start_image_as_pdf(
        request, name, ext, data,
        note=f"ArUco-merker(s) {missing} niet gevonden: verwerkt als gewone tekening (foto → PDF)",
        manufacturing_mode=manufacturing_mode,
    )
    return {**out, "fallback": "image_as_pdf", "markers_found": sorted(found)}


@router.post("/jobs/from-image", status_code=202)
async def from_image(
    request: Request,
    file: UploadFile = File(...),
    mode: Literal["auto", "pdf", "sketch"] = Query(
        "auto",
        description="auto = detect A4 ArUco sketch markers, else treat as PDF drawing; pdf = always treat as PDF; sketch = require A4 ArUco markers",
    ),
    manufacturing_mode: Literal["cnc", "fdm_print"] = Query("cnc"),
    preprocess: bool = Query(True, description="Auto-deskew & lighting cleanup for handheld camera photos"),
) -> dict:
    """Smart image intake: screenshots/scans -> lossless 1-page PDF (full Vision pipeline), A4 ArUco photos -> sketch pipeline."""
    name = Path(file.filename or "screenshot.png").name
    data = await _read(file)
    ext = next((e for magic, e in IMAGE_TYPES.items() if data.startswith(magic)), None)
    if ext is None:
        raise HTTPException(415, "afbeelding verwacht (PNG, JPEG, WebP of BMP; zet HEIC op de telefoon om naar JPEG)")

    note = ""
    if mode in ("auto", "sketch"):
        from app.services.sketch_ingestor import MIN_MARKERS, SketchError, decode_image, detect_markers

        try:
            found = await asyncio.to_thread(lambda: detect_markers(decode_image(data)))
        except SketchError as exc:
            if mode == "sketch":
                raise HTTPException(422, str(exc)) from exc
            found = {}
        if len(found) >= MIN_MARKERS:
            return await _start_sketch_upload(request, name, ext, data, manufacturing_mode=manufacturing_mode)
        if mode == "sketch":  # soft fallback: still a usable job, the operator sees why
            note = (f"ArUco-merker(s) {sorted({0, 1, 2, 3} - set(found))} niet gevonden: verwerkt als gewone tekening "
                    "(foto → PDF). Fotografeer het hele schetssjabloon voor de schetsroute.")
    out = await _start_image_as_pdf(
        request, name, ext, data, note=note, manufacturing_mode=manufacturing_mode, preprocess=preprocess
    )
    return {**out, **({"fallback": "image_as_pdf"} if note else {})}


async def _start_image_as_pdf(
    request: Request,
    name: str,
    ext: str,
    data: bytes,
    note: str = "",
    *,
    manufacturing_mode: str = "cnc",
    preprocess: bool = True,
) -> dict:
    """Treat an image (screenshot / scanned drawing / photo) as a 1-page PDF drawing (full vision pipeline)."""
    img_for_pdf = data
    out_ext = ext
    pre_note: str | None = None
    extra_files: dict[str, bytes] = {}

    if preprocess:
        try:
            from app.services.photo_preprocess import preprocess_drawing_photo

            pre = await asyncio.to_thread(preprocess_drawing_photo, data, ext=ext)
            if pre.perspective_warped or pre.lighting_normalized:
                extra_files[f"original_image_raw{ext}"] = data
                img_for_pdf = pre.image_bytes
                out_ext = pre.ext
                pre_note = pre.summary_nl()
        except Exception:  # noqa: BLE001 - preprocessing must never block upload
            pass

    pdf_bytes, w, h = await asyncio.to_thread(_image_bytes_to_pdf, img_for_pdf)
    store, pipeline = _store(request), _pipeline(request)
    files = {"original.pdf": pdf_bytes, f"original_image{out_ext}": img_for_pdf, **extra_files}
    job = await _new_job(request, name, files, manufacturing_mode=manufacturing_mode)
    await store.add_event(
        job["id"],
        "queued",
        f"{name} ontvangen ({w}×{h} px afbeelding → PDF, {len(pdf_bytes) / 1024:.0f} KB)",
        progress=0.01,
    )
    if pre_note:
        await store.add_event(job["id"], "queued", pre_note, progress=0.02)
    if note:
        await store.add_event(job["id"], "queued", note, level="warning", progress=0.01)
    try:
        from app.services.webhooks import emit_webhook_event

        await emit_webhook_event(
            pipeline.s,
            store,
            "job.created",
            {"job_id": job["id"], "filename": name, "source": "image_as_pdf"},
        )
    except Exception:  # noqa: BLE001
        pass
    pipeline.start_new_job(job["id"], name)
    return {"job_id": job["id"], "status": "queued", "filename": name, "resolved_mode": "pdf"}


class DrawingRequest(BaseModel):
    """DRAWING_SPEC §6: optional overrides; anything left out comes from part_spec.drawing_metadata."""
    sheet_size: Literal["AUTO", "A4_LANDSCAPE", "A3_LANDSCAPE"] | None = None
    scale: str | None = Field(None, pattern=r"^(AUTO|\d+(\.\d+)?:\d+(\.\d+)?)$")
    language: Literal["EN", "EN_NL"] | None = None
    section_view: Literal["AUTO", "NONE"] | None = None
    engine: str = Field("builtin", description="drawing engine (see GET /api/drawing-engines)")
    version: int | None = None


@router.post("/jobs/{job_id}/drawing")
async def generate_drawing(request: Request, job_id: str, body: DrawingRequest | None = None) -> dict:
    """(Re)generate the EN ISO detail drawing (PDF/SVG/DXF) of the current (or given) built version."""
    job = await _require_job(request, job_id)
    pipeline = _pipeline(request)
    body = body or DrawingRequest()
    v = body.version or job["current_version"]
    if not v or not (pipeline.job_dir(job_id) / "versions" / f"v{v}" / "model.step").exists():
        raise HTTPException(409, "deze versie heeft nog geen STEP-model")
    from app.services.drawing_engine import get_engine

    try:
        get_engine(body.engine)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        info = await pipeline.regenerate_drawing(job_id, v, body.model_dump(exclude={"version"}))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"tekening mislukt: {type(exc).__name__}: {exc}") from exc
    return {**info, "artifacts": _artifact_urls(pipeline, job_id, v)}


@router.post("/jobs/{job_id}/setup-sheet")
async def generate_setup_sheet(request: Request, job_id: str, version: int | None = None) -> dict:
    """v1.5 §2.5: (re)generate the A4 setup sheet (instelblad) of the current (or given) built version."""
    job = await _require_job(request, job_id)
    pipeline = _pipeline(request)
    v = version or job["current_version"]
    if not v or not (pipeline.job_dir(job_id) / "versions" / f"v{v}" / "model.step").exists():
        raise HTTPException(409, "deze versie heeft nog geen STEP-model")
    try:
        await pipeline.regenerate_setup_sheet(job_id, v)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"instelblad mislukt: {type(exc).__name__}: {exc}") from exc
    return {"job_id": job_id, "version": v, "artifacts": _artifact_urls(pipeline, job_id, v)}

@router.get("/drawing-engines")
async def drawing_engines() -> list[dict]:
    """DRAWING_SPEC §4: engines behind the DrawingEngine protocol and whether they can be used here."""
    from app.services.drawing_engine import ENGINES

    return [{"name": n, "description": e.description, "available": e.available(),
             "installed": e.available() or getattr(e, "probe_installed", lambda: False)()} for n, e in ENGINES.items()]