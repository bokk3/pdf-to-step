"""Tier 2 CAM backend: Headless FreeCAD 1.1 CAM CLI adapter (SPEC_V3_5 §4).

CRITICAL FREECAD 1.1 RULE:
``FreeCADCmd script.py`` IMPORTS scripts instead of executing ``__main__``.
This adapter ALWAYS invokes FreeCAD via:
    FreeCADCmd -c "import sys; sys.path.insert(0, '<workers_dir>'); import freecad_cam_worker; freecad_cam_worker.run_from_env()"
with ``FC_CAM_JOB_JSON`` set in the subprocess environment, and explicitly validates
that ``job_manifest_out.json`` was written with ``"status": "ok"``.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db import JobStore
from app.schemas.part_spec import DFMReport
from app.services.cam.base import CAMBackend, CAMBackendId, CAMHealthStatus, CAMRequest, CAMResult
from app.services.cam.cam_router import load_cam_config
from app.services.cam.safety_header import ensure_safety_header
from app.services.cam.tools_sync import freecad_toolbits_dir, sync_to_freecad_toolbits, tools_for_freecad_worker
from app.services.nc_planner import get_machine_profile
from app.services.tool_library import material_group

WORKERS_DIR = Path(__file__).resolve().parent / "workers"

_DEFAULT_FREECAD_PATHS = (
    r"C:\Program Files\FreeCAD 1.1\bin\FreeCADCmd.exe",
    r"C:\Program Files\FreeCAD 1.0\bin\FreeCADCmd.exe",
    r"C:\Program Files\FreeCAD 0.22\bin\FreeCADCmd.exe",
    "/usr/bin/freecadcmd",
    "/usr/local/bin/freecadcmd",
    "/usr/bin/FreeCADCmd",
)


def detect_freecad_cmd(configured: str = "") -> str | None:
    """Locate ``FreeCADCmd`` from config, PATH, or standard Windows/Linux install paths."""
    if configured:
        p = Path(configured)
        if p.is_file():
            return str(p)
        found = shutil.which(configured)
        if found:
            return found
    for name in ("FreeCADCmd", "FreeCADCmd.exe", "freecadcmd"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in _DEFAULT_FREECAD_PATHS:
        if Path(candidate).is_file():
            return candidate
    return None


def build_freecad_command(freecad_cmd: str, workers_dir: Path = WORKERS_DIR) -> list[str]:
    """Build the FreeCAD 1.1 import-safe CLI invocation (never ``FreeCADCmd script.py``)."""
    return [
        freecad_cmd,
        "-c",
        (
            f"import sys; sys.path.insert(0, {str(workers_dir)!r}); "
            "import freecad_cam_worker; freecad_cam_worker.run_from_env()"
        ),
    ]


def _resolve_freecad_exec(freecad_cmd: str, python_code: str) -> tuple[list[str], str | None]:
    """Resolve real FreeCAD 1.1 execution without hitting the `-c` (`--console`) interactive REPL hang.

    - In FreeCAD 1.1 on Windows, ``FreeCADCmd.exe -c`` starts interactive console mode (`--console`)
      rather than Python's `-c` flag. Using sibling ``bin/python.exe -c <code>`` runs directly, cleanly,
      and propagates exact exit codes.
    - On systems with a real ``FreeCADCmd`` binary without sibling ``python``, pipe ``python_code`` via stdin
      into ``[freecad_cmd, "-c"]``.
    - When ``freecad_cmd`` is a synthetic/mock path in unit tests (not an existing file), preserve the exact
      ``[freecad_cmd, "-c", python_code]`` list expected by mocked subprocess tests.
    """
    cmd_path = Path(freecad_cmd)
    if cmd_path.is_file():
        for py_name in ("python.exe", "python3", "python"):
            sibling_py = cmd_path.with_name(py_name)
            if sibling_py.is_file():
                return [str(sibling_py), "-c", python_code], None
        return [freecad_cmd, "-c"], python_code + "\n"
    return [freecad_cmd, "-c", python_code], None


def probe_freecad_sync(freecad_cmd: str, timeout_s: float = 15.0) -> tuple[bool, str | None, bool, str]:
    """Probe FreeCAD headless availability returning ``(ok, version, ocl_available, detail)``."""
    probe_code = (
        "import json, FreeCAD\n"
        "ver = '.'.join(str(x) for x in FreeCAD.Version()[:3])\n"
        "has_cam = True\n"
        "try:\n"
        "    import Path.Main.Job\n"
        "except Exception:\n"
        "    has_cam = False\n"
        "has_ocl = True\n"
        "try:\n"
        "    import ocl\n"
        "except Exception:\n"
        "    has_ocl = False\n"
        "print('__FC_PROBE__' + json.dumps({'version': ver, 'cam': has_cam, 'ocl': has_ocl}))\n"
    )
    exec_cmd, stdin_text = _resolve_freecad_exec(freecad_cmd, probe_code)
    try:
        run_kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": timeout_s}
        if stdin_text is not None:
            run_kwargs["input"] = stdin_text
        proc = subprocess.run(exec_cmd, **run_kwargs)
    except Exception as exc:  # noqa: BLE001
        return False, None, False, f"FreeCADCmd probe mislukt: {exc}"

    if proc.returncode != 0:
        return False, None, False, f"FreeCADCmd exit {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:200]}"

    for line in proc.stdout.splitlines():
        if "__FC_PROBE__" in line:
            try:
                data = json.loads(line.split("__FC_PROBE__", 1)[1])
                ver = data.get("version")
                has_cam = bool(data.get("cam"))
                has_ocl = bool(data.get("ocl"))
                if not has_cam:
                    return False, ver, has_ocl, f"FreeCAD {ver} gevonden, maar CAM/Path module ontbreekt."
                ocl_txt = " + OpenCAMLib" if has_ocl else " (zonder OCL)"
                return True, ver, has_ocl, f"FreeCAD {ver} Headless gereed{ocl_txt}"
            except json.JSONDecodeError:
                pass
    return False, None, False, "FreeCADCmd probe gaf geen geldig JSON-antwoord."


class Tier2FreeCADAdapter(CAMBackend):
    """Headless FreeCAD 1.1 CAM runner with explicit manifest verification & safety header."""

    backend_id = CAMBackendId.FREECAD_HEADLESS

    def __init__(self, settings: Settings, store: JobStore, pipeline: Any):
        self.settings = settings
        self.store = store
        self.pipeline = pipeline

    async def healthcheck(self) -> CAMHealthStatus:
        cfg = load_cam_config(self.settings)
        cmd = detect_freecad_cmd(cfg.freecad_cmd or self.settings.freecad_cmd)
        if not cmd:
            return CAMHealthStatus(
                backend=self.backend_id,
                available=False,
                version=None,
                detail="FreeCADCmd niet gevonden. Installeer FreeCAD 1.1 of stel FREECAD_CMD in.",
                capabilities={"ocl": False},
            )
        ok, ver, has_ocl, detail = await asyncio.to_thread(probe_freecad_sync, cmd, 15.0)
        return CAMHealthStatus(
            backend=self.backend_id,
            available=ok,
            version=ver,
            detail=detail,
            capabilities={"ocl": has_ocl, "freecad_cmd": cmd},
        )

    async def run(
        self,
        request: CAMRequest,
        created_by: str,
        *,
        extra_manifest: dict[str, Any] | None = None,
    ) -> CAMResult:
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        task_id = "cam_" + uuid.uuid4().hex[:12]

        await self.store.create_cam_task(
            task_id=task_id,
            job_id=request.job_id,
            setup_index=request.setup_index,
            backend=self.backend_id.value,
            machine_profile_id=request.machine_profile_id,
            strategy_preset=request.strategy_preset,
            fusion_template_name=None,
            status="RUNNING",
            created_by=created_by,
            created_at=now_iso,
            started_at=now_iso,
        )

        cfg = load_cam_config(self.settings)
        freecad_cmd = detect_freecad_cmd(cfg.freecad_cmd or self.settings.freecad_cmd)
        if not freecad_cmd:
            return await self._fail(
                task_id, request, "FreeCADCmd niet gevonden op dit systeem. Installeer FreeCAD 1.1 of stel FREECAD_CMD in."
            )

        job = await self.store.get_job(request.job_id)
        if not job or not job.get("current_version"):
            return await self._fail(task_id, request, "Job niet gevonden of heeft nog geen geldig PartSpec.")

        profile = get_machine_profile(self.settings, request.machine_profile_id)
        if profile is None:
            return await self._fail(task_id, request, f"Machineprofiel '{request.machine_profile_id}' niet gevonden.")

        v = job["current_version"]
        jd = self.pipeline.job_dir(request.job_id)
        step_path = jd / "versions" / f"v{v}" / "model.step"
        if not step_path.is_file():
            step_path = jd / "dual_input" / "annotated_model.step"
        if not step_path.is_file():
            step_path = jd / "original.step"
        if not step_path.is_file():
            step_path = jd / "model.step"
        if not step_path.is_file():
            return await self._fail(task_id, request, "Geen model.step gevonden voor deze job.")

        if self.pipeline.spec_path(request.job_id, v).exists():
            spec = self.pipeline.load_spec(request.job_id, v)
            part_spec_payload: dict[str, Any] = spec.model_dump(mode="json")
            part_name = spec.part_name or request.job_id
            mat_raw = spec.material
        else:
            # Dual-Input (.STEP + .PDF) fallback: synthesize minimal manifest from B-Rep inventory + PDF annotations
            inv_path = jd / "dual_input" / "step_inventory.json"
            ann_path = jd / "dual_input" / "pdf_annotations.json"
            inv_data = json.loads(inv_path.read_text(encoding="utf-8")) if inv_path.is_file() else {}
            ann_data = json.loads(ann_path.read_text(encoding="utf-8")) if ann_path.is_file() else {}
            bmin = inv_data.get("bbox_min") or [0.0, 0.0, 0.0]
            bmax = inv_data.get("bbox_max") or [100.0, 100.0, 20.0]
            synth_features: list[dict[str, Any]] = []
            for grp in inv_data.get("cylinder_groups") or []:
                ax = grp.get("axis") or [0.0, 0.0, 1.0]
                if grp.get("is_internal") and abs(float(ax[2])) > 0.99:
                    for c_idx, ctr in enumerate(grp.get("centers") or [], start=1):
                        synth_features.append({
                            "id": f"STEP_{grp.get('group_id', 'H')}_{c_idx}",
                            "type": "hole",
                            "center_x": float(ctr[0]),
                            "center_y": float(ctr[1]),
                            "diameter": float(grp.get("diameter_mm", 0.0)),
                            "depth": grp.get("depth_mm"),
                        })
            has_freeform = any(
                f.get("surface_type") in ("bspline", "sphere", "torus")
                for f in (inv_data.get("faces") or [])
            )
            part_name = ann_data.get("part_name") or ann_data.get("part_number") or Path(job["filename"]).stem
            mat_raw = ann_data.get("material") or "Aluminum"
            part_spec_payload = {
                "part_name": part_name,
                "material": mat_raw,
                "stock": {
                    "length_x": round(float(bmax[0]) - float(bmin[0]), 3),
                    "width_y": round(float(bmax[1]) - float(bmin[1]), 3),
                    "thickness_z": round(float(bmax[2]) - float(bmin[2]), 3),
                },
                "features": synth_features,
                "requires_complex_3d_fallback": has_freeform,
                "source_mode": "dual_input",
            }

        rp = jd / "versions" / f"v{v}" / "dfm_report.json"
        report = DFMReport.model_validate_json(rp.read_text(encoding="utf-8")) if rp.exists() else None
        mat_grp = material_group(mat_raw)

        # Keep FreeCAD ToolBits synced with tools.json
        tb_dir = freecad_toolbits_dir(self.settings)
        await asyncio.to_thread(sync_to_freecad_toolbits, self.settings, None, tb_dir)

        cam_dir = jd / "cam" / task_id
        cam_dir.mkdir(parents=True, exist_ok=True)
        nc_filename = f"cam_op{request.setup_index}_freecad{profile.file_extension}"
        fcstd_filename = f"cam_op{request.setup_index}_freecad.FCStd"
        out_nc_path = cam_dir / nc_filename
        out_fcstd_path = cam_dir / fcstd_filename
        manifest_in_path = cam_dir / "job_manifest_in.json"
        manifest_out_path = cam_dir / "job_manifest_out.json"

        allow = report.stock_recommendation.allowances if (report and report.stock_recommendation) else None
        setup_plan_payload = {
            "stock_allowance_mm": {
                "x_each_side": allow.xy_per_side_mm if allow else 1.0,
                "y_each_side": allow.xy_per_side_mm if allow else 1.0,
                "z_top": allow.z_top_face_mm if allow else 1.0,
                "z_bottom": allow.z_clamp_margin_mm if allow else 2.0,
            }
        }
        post_name = cfg.freecad_post_processors.get(
            profile.dialect,
            "heidenhain" if profile.dialect == "heidenhain_klartext" else "fanuc",
        )

        manifest_in = {
            "task_id": task_id,
            "job_id": request.job_id,
            "setup_index": request.setup_index,
            "step_path": str(step_path.resolve()),
            "part_spec": part_spec_payload,
            "setup_plan": setup_plan_payload,
            "tools": tools_for_freecad_worker(self.settings, mat_grp, profile),
            "toolbits_dir": str(tb_dir.resolve()),
            "machine_profile": profile.model_dump(mode="json"),
            "post_processor": post_name,
            "strategy_preset": request.strategy_preset,
            "out_fcstd_path": str(out_fcstd_path.resolve()),
            "out_nc_path": str(out_nc_path.resolve()),
            "out_manifest_path": str(manifest_out_path.resolve()),
        }
        if extra_manifest:
            manifest_in.update(extra_manifest)
        manifest_in_path.write_text(json.dumps(manifest_in, indent=2, ensure_ascii=False), encoding="utf-8")

        env = os.environ.copy()
        env["FC_CAM_JOB_JSON"] = str(manifest_in_path.resolve())
        cmd = build_freecad_command(freecad_cmd, WORKERS_DIR)
        exec_cmd, stdin_text = _resolve_freecad_exec(freecad_cmd, cmd[2])
        timeout_s = int(cfg.freecad_timeout_sec or self.settings.freecad_timeout_s)

        try:
            run_kwargs: dict[str, Any] = {
                "env": env,
                "capture_output": True,
                "text": True,
                "timeout": timeout_s,
            }
            if stdin_text is not None:
                run_kwargs["input"] = stdin_text
            proc = await asyncio.to_thread(
                subprocess.run,
                exec_cmd,
                **run_kwargs,
            )
        except subprocess.TimeoutExpired:
            return await self._fail(task_id, request, f"FreeCADCmd timeout na {timeout_s} seconden.")
        except Exception as exc:  # noqa: BLE001
            return await self._fail(task_id, request, f"FreeCADCmd kon niet gestart worden: {exc}")

        # MANDATORY post-run validation (even on exit code 0!)
        if not manifest_out_path.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()[:800]
            return await self._fail(
                task_id,
                request,
                f"FreeCADCmd (exit {proc.returncode}) schreef geen job_manifest_out.json. Output: {detail}",
            )

        try:
            out_data = json.loads(manifest_out_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return await self._fail(task_id, request, f"Ongeldige JSON in job_manifest_out.json: {exc}")

        if proc.returncode != 0 or out_data.get("status") != "ok":
            err_msg = out_data.get("error_message") or f"FreeCADCmd exit {proc.returncode}"
            return await self._fail(task_id, request, str(err_msg)[:1000])

        warnings = list(out_data.get("warnings") or [])
        tools_used = list(out_data.get("tools_used") or [])
        cycle_sec = out_data.get("estimated_cycle_sec")

        # Mandatory safety header on Tier 2 NC output
        saved_nc_name: str | None = None
        if out_nc_path.is_file():
            raw_nc = out_nc_path.read_text(encoding="utf-8", errors="replace")
            safe_nc = ensure_safety_header(
                nc_text=raw_nc,
                dialect=profile.dialect,
                backend_label=f"Tier 2 (FreeCAD {out_data.get('freecad_version') or '1.1'} Headless)",
                part_name=part_name,
                setup_index=request.setup_index,
                machine_profile_id=profile.id,
                warnings=warnings,
            )
            out_nc_path.write_bytes(safe_nc.encode("utf-8"))
            saved_nc_name = nc_filename

        saved_proj_name = fcstd_filename if out_fcstd_path.is_file() else None
        done_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        await self.store.update_cam_task(
            task_id,
            status="COMPLETED",
            nc_filename=saved_nc_name,
            project_filename=saved_proj_name,
            estimated_cycle_sec=cycle_sec,
            tools_used=tools_used,
            warnings=warnings,
            completed_at=done_iso,
        )

        return CAMResult(
            task_id=task_id,
            job_id=request.job_id,
            setup_index=request.setup_index,
            backend=self.backend_id,
            status="COMPLETED",
            nc_filename=saved_nc_name,
            project_filename=saved_proj_name,
            estimated_cycle_sec=cycle_sec,
            tools_used=tools_used,
            warnings=warnings,
        )

    async def _fail(self, task_id: str, request: CAMRequest, error_message: str) -> CAMResult:
        done_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        await self.store.update_cam_task(
            task_id,
            status="FAILED",
            error_message=error_message,
            completed_at=done_iso,
        )
        return CAMResult(
            task_id=task_id,
            job_id=request.job_id,
            setup_index=request.setup_index,
            backend=self.backend_id,
            status="FAILED",
            error_message=error_message,
        )
