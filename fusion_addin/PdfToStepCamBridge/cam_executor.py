"""Main-thread Fusion 360 CAM executor (Tier 3) — zero external dependencies.

Runs exclusively inside Fusion's CustomEventHandler on the UI thread:
1. Downloads `model.step` (and optional `softjaws.step` + `.f3dhsm-template`).
2. Imports STEP (preserving XCAF face colors from v1.5) into a temporary doc.
3. Switches to `CAMProductType`, creates Setup + Stock + WCS.
4. Applies `.f3dhsm-template` via `setup.createFromTemplate(...)`.
5. Generates toolpaths synchronously (`generateAllToolpaths(False)`).
6. Post-processes to `.h` / `.nc` using mapped `.cps` post-processor.
7. Exports editable `.f3d` via `createFusionArchiveExportOptions`.
8. Closes document without save prompt (`doc.close(False)`).
9. Uploads `.f3d`, NC file, cycle time & warnings to FastAPI `/complete`.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import shutil
import tempfile
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Optional


def post_json(url: str, payload: dict[str, Any], timeout: float = 15.0) -> bytes:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def download_file(url: str, dest: Path, timeout: float = 30.0) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        dest.write_bytes(resp.read())
    return dest


def build_multipart_body(
    fields: dict[str, str],
    files: dict[str, Path],
) -> tuple[bytes, str]:
    """Encode multipart/form-data using Python stdlib only (no `requests`)."""
    boundary = f"----PdfToStepBridge{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")

    for field_name, file_path in files.items():
        if not file_path.exists():
            continue
        mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{file_path.name}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {mime}\r\n\r\n".encode("utf-8"))
        chunks.append(file_path.read_bytes())
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def upload_task_completion(
    base_url: str,
    task_id: str,
    f3d_path: Optional[Path],
    nc_path: Optional[Path],
    estimated_cycle_sec: Optional[float],
    warnings: list[str],
    timeout: float = 60.0,
) -> None:
    fields: dict[str, str] = {
        "warnings_json": json.dumps(warnings, ensure_ascii=False),
    }
    if estimated_cycle_sec is not None:
        fields["estimated_cycle_sec"] = f"{estimated_cycle_sec:.2f}"

    files: dict[str, Path] = {}
    if f3d_path and f3d_path.exists():
        files["project_file"] = f3d_path
    if nc_path and nc_path.exists():
        files["nc_file"] = nc_path

    body, content_type = build_multipart_body(fields, files)
    url = f"{base_url.rstrip('/')}/api/cam/fusion/queue/{task_id}/complete"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"Completion upload returned HTTP {resp.status}")


def _resolve_post_path(cam: Any, post_filename: str, custom_post_dir: str) -> str:
    if custom_post_dir:
        candidate = Path(custom_post_dir) / post_filename
        if candidate.exists():
            return str(candidate)
    return os.path.join(cam.genericPostFolder, post_filename)


def execute_cam_task_on_main_thread(
    app: Any,
    task: dict[str, Any],
    config: dict[str, Any],
    logger: logging.Logger,
) -> None:
    """Execute one Tier-3 Fusion CAM task on the main thread and upload outputs."""
    import adsk.cam  # type: ignore
    import adsk.core  # type: ignore
    import adsk.fusion  # type: ignore

    task_id = str(task["task_id"])
    setup_index = int(task.get("setup_index", 1))
    base_url = config["api_base_url"].rstrip("/")
    timeout = float(config.get("request_timeout_sec", 30.0))
    warnings: list[str] = []

    work_dir = Path(tempfile.mkdtemp(prefix=f"f360_cam_{task_id}_"))
    doc = None
    try:
        # 1. Download STEP (and optional template + softjaws)
        step_url = task["step_download_url"]
        if step_url.startswith("/"):
            step_url = f"{base_url}{step_url}"
        local_step = download_file(step_url, work_dir / "model.step", timeout=timeout)

        local_template: Optional[Path] = None
        template_url = task.get("template_download_url")
        if template_url:
            if template_url.startswith("/"):
                template_url = f"{base_url}{template_url}"
            tmpl_name = task.get("fusion_template_name") or "template.f3dhsm-template"
            local_template = download_file(template_url, work_dir / tmpl_name, timeout=timeout)

        # 2. Import STEP into a clean document
        import_mgr = app.importManager
        step_opts = import_mgr.createSTEPImportOptions(str(local_step))
        doc = import_mgr.importToNewDocument(step_opts)
        if doc is None:
            raise RuntimeError("Fusion STEP import returned None document.")

        design = adsk.fusion.Design.cast(doc.products.itemByProductType("DesignProductType"))
        root = design.rootComponent

        # Optional Op 2 fixture import (softjaws.step)
        fixture_bodies = adsk.core.ObjectCollection.create()
        softjaws_url = task.get("softjaws_download_url")
        if softjaws_url:
            if softjaws_url.startswith("/"):
                softjaws_url = f"{base_url}{softjaws_url}"
            local_jaws = download_file(softjaws_url, work_dir / "softjaws.step", timeout=timeout)
            jaws_opts = import_mgr.createSTEPImportOptions(str(local_jaws))
            import_mgr.importToTarget(jaws_opts, root)
            if root.occurrences.count > 0:
                last_occ = root.occurrences.item(root.occurrences.count - 1)
                for b in last_occ.bRepBodies:
                    fixture_bodies.add(b)

        # 3. Switch to Manufacture / CAM product
        cam_product = doc.products.itemByProductType("CAMProductType")
        if cam_product is None:
            cam_product = doc.products.add("CAMProductType")
        cam = adsk.cam.CAM.cast(cam_product)
        if cam is None:
            raise RuntimeError("Could not initialize Fusion CAMProductType.")

        # 4. Create Setup (MillingOperation or v4.5 TurningOperation)
        setup_plan = task.get("setup_plan", {}) or {}
        process_kind = str(setup_plan.get("process", "milling")).lower()
        is_turning = process_kind in ("turning", "turn_mill")

        op_type = (
            adsk.cam.OperationTypes.TurningOperation
            if is_turning
            else adsk.cam.OperationTypes.MillingOperation
        )
        setup_input = cam.setups.createInput(op_type)
        setup_input.name = f"OP{setup_index}_{'TURN' if is_turning else 'MILL'}_{task.get('part_name', 'PART')}"
        if fixture_bodies.count > 0:
            setup_input.fixtureEnabled = True
            setup_input.fixtures = fixture_bodies
        setup = cam.setups.add(setup_input)

        # Apply relative stock allowances from SetupPlan (Fusion internal units = cm!)
        stock_cfg = setup_plan.get("stock_allowance_mm", {}) or {}
        params = setup.parameters
        if is_turning:
            if params.itemByName("job_stockMode"):
                params.itemByName("job_stockMode").expression = "'relativecylinder'"
            if params.itemByName("job_stockOffsetRadial"):
                rad_mm = float(stock_cfg.get("radial_mm", stock_cfg.get("x_each_side", 2.0)))
                params.itemByName("job_stockOffsetRadial").expression = f"{rad_mm} mm"
            if params.itemByName("job_stockOffsetFront"):
                front_mm = float(stock_cfg.get("z_front_mm", stock_cfg.get("z_top", 1.0)))
                params.itemByName("job_stockOffsetFront").expression = f"{front_mm} mm"
            if params.itemByName("job_stockOffsetBack"):
                back_mm = float(stock_cfg.get("chuck_grip_mm", stock_cfg.get("z_bottom", 25.0)))
                params.itemByName("job_stockOffsetBack").expression = f"{back_mm} mm"
        else:
            if params.itemByName("job_stockMode"):
                params.itemByName("job_stockMode").expression = "'relativebox'"
            if params.itemByName("job_stockOffsetSides"):
                side_mm = float(stock_cfg.get("x_each_side", 1.0))
                params.itemByName("job_stockOffsetSides").expression = f"{side_mm} mm"
            if params.itemByName("job_stockOffsetTop"):
                top_mm = float(stock_cfg.get("z_top", 1.0))
                params.itemByName("job_stockOffsetTop").expression = f"{top_mm} mm"
            if params.itemByName("job_stockOffsetBottom"):
                bot_mm = float(stock_cfg.get("z_bottom", 2.0))
                params.itemByName("job_stockOffsetBottom").expression = f"{bot_mm} mm"

        # 5. Apply .f3dhsm-template if provided
        if local_template and local_template.exists():
            setup.createFromTemplate(str(local_template))
        else:
            warnings.append(
                "Geen .f3dhsm-template gekoppeld; lege CAM-setup met stock/opspanning opgeslagen in .f3d."
            )

        # 5b. v4.5 Multi-Process chaining: add Op 2 MillingOperation with 'fromprecedingsetup' stock
        if is_turning and bool(setup_plan.get("followup_milling")):
            mill_input = cam.setups.createInput(adsk.cam.OperationTypes.MillingOperation)
            mill_input.name = f"OP{setup_index + 1}_MILL_{task.get('part_name', 'PART')}"
            mill_setup = cam.setups.add(mill_input)
            m_params = mill_setup.parameters
            if m_params.itemByName("job_stockMode"):
                m_params.itemByName("job_stockMode").expression = "'fromprecedingsetup'"

        # 6. Generate toolpaths synchronously
        estimated_cycle_sec: Optional[float] = None
        if setup.allOperations.count > 0:
            future = cam.generateAllToolpaths(False)
            while not future.isGenerationCompleted:
                adsk.doEvents()
            try:
                machining_time = cam.getMachiningTime(setup, 100, 100, 100)
                estimated_cycle_sec = float(machining_time.machiningTime)
            except Exception as exc:
                warnings.append(f"Kon machinetijd niet uitlezen uit Fusion: {exc}")

        # 7. Post-process NC file if operations exist
        out_nc_path: Optional[Path] = None
        if setup.allOperations.count > 0:
            dialect = task.get("machine_profile", {}).get("dialect", "heidenhain_klartext")
            ext = task.get("machine_profile", {}).get("file_extension", ".h")
            post_map = config.get("post_processors", {})
            post_file = post_map.get(dialect, "heidenhain.cps")
            post_config_path = _resolve_post_path(cam, post_file, config.get("custom_post_dir", ""))

            if Path(post_config_path).exists():
                nc_program_name = f"cam_op{setup_index}_fusion"
                post_input = adsk.cam.PostProcessInput.create(
                    nc_program_name,
                    post_config_path,
                    str(work_dir),
                    adsk.cam.PostOutputUnitOptions.MillimetersOutput,
                )
                post_input.isOpenInEditor = False
                cam.postProcess(setup, post_input)
                # Locate produced NC file (Fusion may append .h / .nc / .tap)
                candidates = [
                    p for p in work_dir.iterdir()
                    if p.is_file() and p.stem == nc_program_name
                ]
                if candidates:
                    out_nc_path = candidates[0]
                    if out_nc_path.suffix.lower() != ext.lower():
                        renamed = work_dir / f"{nc_program_name}{ext}"
                        out_nc_path.rename(renamed)
                        out_nc_path = renamed
                else:
                    warnings.append(f"Post-processor '{post_file}' leverde geen NC-bestand op.")
            else:
                warnings.append(f"Post-processor niet gevonden: {post_config_path}")

        # 8. Export editable .f3d archive
        out_f3d_path = work_dir / f"cam_op{setup_index}_fusion.f3d"
        export_mgr = design.exportManager
        f3d_opts = export_mgr.createFusionArchiveExportOptions(str(out_f3d_path))
        export_mgr.execute(f3d_opts)

        # 9. Upload artifacts back to FastAPI
        upload_task_completion(
            base_url=base_url,
            task_id=task_id,
            f3d_path=out_f3d_path,
            nc_path=out_nc_path,
            estimated_cycle_sec=estimated_cycle_sec,
            warnings=warnings,
            timeout=60.0,
        )
    finally:
        if doc is not None:
            try:
                doc.close(False)
            except Exception as close_exc:
                logger.warning("Failed closing temporary Fusion doc: %s", close_exc)
        shutil.rmtree(work_dir, ignore_errors=True)
