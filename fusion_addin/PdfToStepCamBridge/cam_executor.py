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


def extract_holder_collisions_from_setup(
    setup: Any,
    setup_index: int,
    *,
    max_ld_warn: float = 5.0,
    max_ld_err: float = 7.5,
) -> list[dict[str, Any]]:
    """Inspect Fusion setup operations for errors, warnings, holder collisions & excessive tool L/D stickout.

    Pure main-thread helper (strictly non-interactive; never shows modal UI dialogs).
    """
    findings: list[dict[str, Any]] = []
    ops = getattr(setup, "allOperations", None)
    if ops is None:
        return findings

    raw_count = getattr(ops, "count", None)
    count = raw_count if isinstance(raw_count, int) else (len(ops) if hasattr(ops, "__len__") else 0)
    for idx in range(count):
        op = ops.item(idx) if hasattr(ops, "item") else ops[idx]
        op_name = str(getattr(op, "name", f"Op_{idx + 1}"))
        has_err = bool(getattr(op, "hasError", False))
        has_warn = bool(getattr(op, "hasWarning", False))
        err_msg = str(getattr(op, "error", "") or "").strip()
        warn_msg = str(getattr(op, "warning", "") or "").strip()

        tool = getattr(op, "tool", None)
        t_num: Optional[int] = None
        t_diam: Optional[float] = None
        stickout_mm: Optional[float] = None
        ld_ratio: Optional[float] = None

        if tool is not None:
            t_params = getattr(tool, "parameters", None)
            if t_params is not None and hasattr(t_params, "itemByName"):
                p_num = t_params.itemByName("tool_number")
                p_dia = t_params.itemByName("tool_diameter")
                p_len = t_params.itemByName("tool_bodyLength") or t_params.itemByName("tool_shoulderLength")
                try:
                    if p_num and getattr(p_num, "value", None) is not None:
                        t_num = int(getattr(p_num.value, "value", p_num.value))
                except Exception:
                    pass
                try:
                    if p_dia and getattr(p_dia, "value", None) is not None:
                        # Fusion internal length units are cm; convert to mm if < 10 and value object has cm
                        raw_d = float(getattr(p_dia.value, "value", p_dia.value))
                        t_diam = round(raw_d * 10.0, 3) if hasattr(p_dia.value, "value") else round(raw_d, 3)
                except Exception:
                    pass
                try:
                    if p_len and getattr(p_len, "value", None) is not None:
                        raw_l = float(getattr(p_len.value, "value", p_len.value))
                        stickout_mm = round(raw_l * 10.0, 3) if hasattr(p_len.value, "value") else round(raw_l, 3)
                except Exception:
                    pass
            else:
                t_num = getattr(tool, "number", None)
                t_diam = getattr(tool, "diameter_mm", None)
                stickout_mm = getattr(tool, "body_length_mm", None)

            if t_diam and t_diam > 0.1 and stickout_mm and stickout_mm > 0.1:
                ld_ratio = round(stickout_mm / t_diam, 2)

        def _classify(msg: str) -> str:
            low = msg.lower()
            if "holder" in low or "collision" in low or "botsing" in low:
                return "holder_collision"
            if "shaft" in low or "schacht" in low or "rub" in low:
                return "shaft_rub"
            return "toolpath_error"

        if has_err or err_msg:
            findings.append({
                "setup_index": setup_index,
                "operation_name": op_name,
                "severity": "ERROR",
                "kind": _classify(err_msg),
                "tool_number": t_num,
                "tool_diameter_mm": t_diam,
                "stickout_mm": stickout_mm,
                "ld_ratio": ld_ratio,
                "message": err_msg or "Fusion rapporteerde een botsing of toolpath-fout.",
            })
        elif has_warn or warn_msg:
            findings.append({
                "setup_index": setup_index,
                "operation_name": op_name,
                "severity": "WARNING",
                "kind": _classify(warn_msg),
                "tool_number": t_num,
                "tool_diameter_mm": t_diam,
                "stickout_mm": stickout_mm,
                "ld_ratio": ld_ratio,
                "message": warn_msg or "Fusion rapporteerde een toolpath-waarschuwing.",
            })

        if ld_ratio is not None and ld_ratio >= max_ld_warn:
            sev = "ERROR" if ld_ratio >= max_ld_err else "WARNING"
            findings.append({
                "setup_index": setup_index,
                "operation_name": op_name,
                "severity": sev,
                "kind": "excessive_stickout",
                "tool_number": t_num,
                "tool_diameter_mm": t_diam,
                "stickout_mm": stickout_mm,
                "ld_ratio": ld_ratio,
                "message": f"Grote uitsteeklengte L/D={ld_ratio:.1f} ({stickout_mm:.1f} mm / Ø{t_diam:.1f} mm) — risico op trillingen/afbuiging.",
            })

    return findings


def upload_task_completion(
    base_url: str,
    task_id: str,
    f3d_path: Optional[Path],
    nc_path: Optional[Path],
    estimated_cycle_sec: Optional[float],
    warnings: list[str],
    holder_collisions: Optional[list[dict[str, Any]]] = None,
    setup_cycle_times: Optional[dict[str, float]] = None,
    timeout: float = 60.0,
) -> None:
    fields: dict[str, str] = {
        "warnings_json": json.dumps(warnings, ensure_ascii=False),
        "holder_collisions_json": json.dumps(holder_collisions or [], ensure_ascii=False),
        "setup_cycle_times_json": json.dumps(setup_cycle_times or {}, ensure_ascii=False),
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


def _set_fusion_param_expr(params: Any, name: str, expr: str) -> bool:
    """Safely set a Fusion CAM operation parameter expression on the main thread."""
    if params is None or not hasattr(params, "itemByName"):
        return False
    p = params.itemByName(name)
    if p is None:
        return False
    try:
        p.expression = expr
        return True
    except Exception:
        return False


def execute_sop_operations(
    setup: Any,
    fusion_sop_ops: list[dict[str, Any]],
    warnings: list[str],
) -> list[str]:
    """Programmatically build the standardized 7-step CAM SOP on Fusion's main UI thread (SPEC_V5_5 §4.2).

    Strictly non-interactive (never opens modal dialogs). Creates cleanly named operations
    (`01_Vlakken_Z1_Z0_OneWay` .. `07_Chamfer_All_*`) via `setup.operations.createInput(strategy)`
    with all declarative SOP parameters applied.
    """
    created_names: list[str] = []
    ops_coll = getattr(setup, "operations", None)
    if ops_coll is None:
        warnings.append("Fusion setup heeft geen operations-collectie voor 7-staps SOP.")
        return created_names

    for op_spec in fusion_sop_ops:
        strategy = str(op_spec.get("strategy", "")).strip()
        op_name = str(op_spec.get("name", f"SOP_{op_spec.get('op_index', 1)}"))
        if not strategy:
            continue
        try:
            op_input = ops_coll.createInput(strategy)
            if hasattr(op_input, "displayName"):
                op_input.displayName = op_name
            params = getattr(op_input, "parameters", None)
            p_cfg = op_spec.get("parameters") or {}
            tool_cfg = op_spec.get("tool") or {}
            heights = op_spec.get("heights") or {}

            # Tool feeds & spindle speed
            if tool_cfg.get("rpm"):
                _set_fusion_param_expr(params, "tool_spindleSpeed", f"{int(tool_cfg['rpm'])} rpm")
            if tool_cfg.get("feed_cutting_mm_min"):
                _set_fusion_param_expr(params, "tool_feedCutting", f"{float(tool_cfg['feed_cutting_mm_min']):.1f} mm/min")
            if tool_cfg.get("feed_plunge_mm_min"):
                _set_fusion_param_expr(params, "tool_feedPlunge", f"{float(tool_cfg['feed_plunge_mm_min']):.1f} mm/min")

            # Heights (top / bottom relative to datum Z0)
            if "top_mm" in heights:
                _set_fusion_param_expr(params, "topHeight_mode", "'from stock top'" if float(heights["top_mm"]) > 0 else "'from model top'")
                _set_fusion_param_expr(params, "topHeight_offset", f"{float(heights['top_mm']):.3f} mm")
            if "bottom_mm" in heights:
                _set_fusion_param_expr(params, "bottomHeight_mode", "'from model top'")
                _set_fusion_param_expr(params, "bottomHeight_offset", f"{float(heights['bottom_mm']):.3f} mm")

            # Strategy-specific SOP parameters
            if strategy == "face":
                _set_fusion_param_expr(params, "passDirection", f"'{p_cfg.get('passDirection', 'oneWay')}'")
                _set_fusion_param_expr(params, "direction", f"'{p_cfg.get('direction', 'climb')}'")
                if p_cfg.get("passExtension_mm") is not None:
                    _set_fusion_param_expr(params, "passExtension", f"{float(p_cfg['passExtension_mm']):.2f} mm")
                if p_cfg.get("maximumStepdown_mm") is not None:
                    _set_fusion_param_expr(params, "doMultipleDepths", "true")
                    _set_fusion_param_expr(params, "maximumStepdown", f"{float(p_cfg['maximumStepdown_mm']):.3f} mm")

            elif strategy == "contour2d":
                r_stock = float(p_cfg.get("stockToLeave_mm", 0.0))
                a_stock = float(p_cfg.get("verticalStockToLeave_mm", 0.0))
                _set_fusion_param_expr(params, "doStockToLeave", "true" if (r_stock > 0 or a_stock > 0) else "false")
                _set_fusion_param_expr(params, "stockToLeave", f"{r_stock:.3f} mm")
                _set_fusion_param_expr(params, "verticalStockToLeave", f"{a_stock:.3f} mm")
                _set_fusion_param_expr(params, "compensationType", f"'{p_cfg.get('compensationType', 'computer')}'")
                if p_cfg.get("doSpringPass"):
                    _set_fusion_param_expr(params, "numberOfFinishingStepovers", "2")
                if p_cfg.get("leadInRadius_mm") is not None:
                    _set_fusion_param_expr(params, "leadRadius", f"{float(p_cfg['leadInRadius_mm']):.2f} mm")
                if p_cfg.get("maximumRoughingStepdown_mm") is not None:
                    _set_fusion_param_expr(params, "doMultipleDepths", "true")
                    _set_fusion_param_expr(params, "maximumRoughingStepdown", f"{float(p_cfg['maximumRoughingStepdown_mm']):.3f} mm")

            elif strategy in ("adaptive2d", "pocket2d"):
                r_stock = float(p_cfg.get("stockToLeave_mm", 0.0))
                a_stock = float(p_cfg.get("verticalStockToLeave_mm", 0.0))
                _set_fusion_param_expr(params, "doStockToLeave", "true" if (r_stock > 0 or a_stock > 0) else "false")
                _set_fusion_param_expr(params, "stockToLeave", f"{r_stock:.3f} mm")
                _set_fusion_param_expr(params, "verticalStockToLeave", f"{a_stock:.3f} mm")
                if p_cfg.get("rampType"):
                    _set_fusion_param_expr(params, "rampType", f"'{p_cfg['rampType']}'")
                if p_cfg.get("optimalLoad_mm") is not None:
                    _set_fusion_param_expr(params, "optimalLoad", f"{float(p_cfg['optimalLoad_mm']):.3f} mm")
                if p_cfg.get("compensationType"):
                    _set_fusion_param_expr(params, "compensationType", f"'{p_cfg['compensationType']}'")
                if p_cfg.get("maximumRoughingStepdown_mm") is not None:
                    _set_fusion_param_expr(params, "doMultipleDepths", "true")
                    _set_fusion_param_expr(params, "maximumRoughingStepdown", f"{float(p_cfg['maximumRoughingStepdown_mm']):.3f} mm")

            elif strategy == "drill":
                cycle_type = str(p_cfg.get("cycleType", "drilling"))
                _set_fusion_param_expr(params, "cycleType", f"'{cycle_type}'")
                if cycle_type == "deep-drilling" and p_cfg.get("peckDepth_mm") is not None:
                    _set_fusion_param_expr(params, "peckingDepth", f"{float(p_cfg['peckDepth_mm']):.3f} mm")

            elif strategy == "chamfer2d":
                if p_cfg.get("chamferWidth_mm") is not None:
                    _set_fusion_param_expr(params, "chamferWidth", f"{float(p_cfg['chamferWidth_mm']):.3f} mm")
                if p_cfg.get("chamferTipOffset_mm") is not None:
                    _set_fusion_param_expr(params, "chamferTipOffset", f"{float(p_cfg['chamferTipOffset_mm']):.3f} mm")
                if p_cfg.get("chamferClearance_mm") is not None:
                    _set_fusion_param_expr(params, "chamferClearance", f"{float(p_cfg['chamferClearance_mm']):.3f} mm")

            created_op = ops_coll.add(op_input)
            if created_op is not None and hasattr(created_op, "name"):
                try:
                    created_op.name = op_name
                except Exception:
                    pass
            created_names.append(op_name)
        except Exception as exc:
            warnings.append(f"Fusion SOP stap '{op_name}' ({strategy}) overgeslagen: {exc}")

    return created_names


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

        # 4. Create Setup(s): v4.8 linked multi-setup array OR single setup
        multi_setups = task.get("setups")
        created_setups: list[tuple[int, Any]] = []
        all_collisions: list[dict[str, Any]] = []
        setup_cycle_times: dict[str, float] = {}

        if isinstance(multi_setups, list) and len(multi_setups) > 0:
            for st_spec in multi_setups:
                st_idx = int(st_spec.get("setup_index", len(created_setups) + 1))
                st_proc = str(st_spec.get("process", "milling_3ax")).lower()
                st_is_turning = st_proc == "turning"
                st_op_type = (
                    adsk.cam.OperationTypes.TurningOperation
                    if st_is_turning
                    else adsk.cam.OperationTypes.MillingOperation
                )
                st_input = cam.setups.createInput(st_op_type)
                st_input.name = str(st_spec.get("name") or f"OP{st_idx}_{task.get('part_name', 'PART')}")

                # Load setup-specific fixture STEP (softjaws.step / chuck_fixture.step) into separate component
                st_fix_url = st_spec.get("fixture_download_url")
                if st_fix_url:
                    if st_fix_url.startswith("/"):
                        st_fix_url = f"{base_url}{st_fix_url}"
                    local_fix = download_file(st_fix_url, work_dir / f"fixture_op{st_idx}.step", timeout=timeout)
                    fix_occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
                    fix_occ.component.name = f"Fixture_OP{st_idx}"
                    fix_opts = import_mgr.createSTEPImportOptions(str(local_fix))
                    import_mgr.importToTarget(fix_opts, fix_occ.component)
                    st_fix_bodies = adsk.core.ObjectCollection.create()
                    for b in fix_occ.bRepBodies:
                        st_fix_bodies.add(b)
                    if st_fix_bodies.count > 0:
                        st_input.fixtureEnabled = True
                        st_input.fixtures = st_fix_bodies
                elif st_idx >= 2 and fixture_bodies.count > 0:
                    st_input.fixtureEnabled = True
                    st_input.fixtures = fixture_bodies

                st_obj = cam.setups.add(st_input)
                st_params = st_obj.parameters
                if bool(st_spec.get("stock_from_preceding_setup")) and st_idx >= 2:
                    if st_params.itemByName("job_stockMode"):
                        st_params.itemByName("job_stockMode").expression = "'fromPrecedingSetup'"
                    for rest_param in ("job_continueRestMachining", "continueRestMachining"):
                        if st_params.itemByName(rest_param):
                            st_params.itemByName(rest_param).expression = "true"
                elif st_is_turning:
                    if st_params.itemByName("job_stockMode"):
                        st_params.itemByName("job_stockMode").expression = "'relativecylinder'"
                    if st_params.itemByName("job_stockOffsetRadial"):
                        st_params.itemByName("job_stockOffsetRadial").expression = "2.0 mm"
                    if st_params.itemByName("job_stockOffsetFront"):
                        st_params.itemByName("job_stockOffsetFront").expression = "1.0 mm"
                    if st_params.itemByName("job_stockOffsetBack"):
                        st_params.itemByName("job_stockOffsetBack").expression = "25.0 mm"
                else:
                    if st_params.itemByName("job_stockMode"):
                        st_params.itemByName("job_stockMode").expression = "'relativebox'"

                st_tmpl_url = st_spec.get("template_download_url")
                if st_tmpl_url:
                    if st_tmpl_url.startswith("/"):
                        st_tmpl_url = f"{base_url}{st_tmpl_url}"
                    st_tmpl_name = st_spec.get("fusion_template_name") or f"op{st_idx}.f3dhsm-template"
                    st_tmpl_path = download_file(st_tmpl_url, work_dir / st_tmpl_name, timeout=timeout)
                    if st_tmpl_path.exists():
                        st_obj.createFromTemplate(str(st_tmpl_path))
                created_setups.append((st_idx, st_obj))

            setup = created_setups[0][1]
        else:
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

            # 5. Apply v5.5 7-Step SOP operations OR .f3dhsm-template
            if task.get("mode") == "sop_7step" and isinstance(task.get("fusion_sop_operations"), list):
                built_sop_names = execute_sop_operations(setup, task["fusion_sop_operations"], warnings)
                logger.info("v5.5 7-Step SOP built %d operations: %s", len(built_sop_names), built_sop_names)
            elif local_template and local_template.exists():
                setup.createFromTemplate(str(local_template))
            else:
                warnings.append(
                    "Geen .f3dhsm-template gekoppeld; lege CAM-setup met stock/opspanning opgeslagen in .f3d."
                )
            created_setups.append((setup_index, setup))

            # 5b. v4.5 Multi-Process chaining: add Op 2 MillingOperation with 'fromPrecedingSetup' stock
            if is_turning and bool(setup_plan.get("followup_milling")):
                mill_input = cam.setups.createInput(adsk.cam.OperationTypes.MillingOperation)
                mill_input.name = f"OP{setup_index + 1}_MILL_{task.get('part_name', 'PART')}"
                mill_setup = cam.setups.add(mill_input)
                m_params = mill_setup.parameters
                if m_params.itemByName("job_stockMode"):
                    m_params.itemByName("job_stockMode").expression = "'fromPrecedingSetup'"
                if m_params.itemByName("job_continueRestMachining"):
                    m_params.itemByName("job_continueRestMachining").expression = "true"
                created_setups.append((setup_index + 1, mill_setup))

        # 6. Generate toolpaths synchronously & extract per-setup cycle times + holder collisions
        estimated_cycle_sec: Optional[float] = None
        any_ops = any(st.allOperations.count > 0 for _, st in created_setups)
        if any_ops:
            future = cam.generateAllToolpaths(False)
            while not future.isGenerationCompleted:
                adsk.doEvents()
            total_sec = 0.0
            for st_idx, st_obj in created_setups:
                all_collisions.extend(extract_holder_collisions_from_setup(st_obj, st_idx))
                if st_obj.allOperations.count > 0:
                    try:
                        machining_time = cam.getMachiningTime(st_obj, 100, 100, 100)
                        st_sec = float(machining_time.machiningTime)
                        setup_cycle_times[str(st_idx)] = round(st_sec, 2)
                        total_sec += st_sec
                    except Exception as exc:
                        warnings.append(f"Kon machinetijd niet uitlezen voor Op {st_idx}: {exc}")
            if total_sec > 0:
                estimated_cycle_sec = round(total_sec, 2)

        # 7. Post-process NC file ONLY if allowed (85%-Handoff Guard: never blind-post 5-ax / ERROR collisions!)
        out_nc_path: Optional[Path] = None
        has_collision_err = any(c.get("severity") == "ERROR" for c in all_collisions)
        block_auto_nc = bool(task.get("requires_cam_human_review")) or has_collision_err
        if block_auto_nc:
            warnings.append(
                "85%-Handoff veiligheidsgate: directe NC-export geblokkeerd wegens 5-assige review of houder-botsing. "
                "Simuleer en post-proces handmatig vanuit het .f3d bestand."
            )
        elif setup.allOperations.count > 0:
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
        f3d_name = "cam_multisetup.f3d" if (isinstance(multi_setups, list) and len(multi_setups) > 1) else f"cam_op{setup_index}_fusion.f3d"
        out_f3d_path = work_dir / f3d_name
        export_mgr = design.exportManager
        f3d_opts = export_mgr.createFusionArchiveExportOptions(str(out_f3d_path))
        export_mgr.execute(f3d_opts)

        # 9. Upload artifacts + collisions + per-setup cycle times back to FastAPI
        upload_task_completion(
            base_url=base_url,
            task_id=task_id,
            f3d_path=out_f3d_path,
            nc_path=out_nc_path,
            estimated_cycle_sec=estimated_cycle_sec,
            warnings=warnings,
            holder_collisions=all_collisions,
            setup_cycle_times=setup_cycle_times,
            timeout=60.0,
        )
    finally:
        if doc is not None:
            try:
                doc.close(False)
            except Exception as close_exc:
                logger.warning("Failed closing temporary Fusion doc: %s", close_exc)
        shutil.rmtree(work_dir, ignore_errors=True)
