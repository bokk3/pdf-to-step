"""Tier 1 CAM backend: deterministic Jinja2 cycle templates (wraps v3.0 nc_planner/nc_generator)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from app.config import Settings
from app.db import JobStore
from app.schemas.part_spec import DFMReport, PocketPolygon
from app.services.cam.base import CAMBackend, CAMBackendId, CAMHealthStatus, CAMRequest, CAMResult
from app.services.cam.safety_header import ensure_safety_header
from app.services.nc_generator import NCSafetyError, generate_nc_skeleton
from app.services.nc_planner import get_machine_profile


class Tier1CycleAdapter(CAMBackend):
    """Wraps v3.0 deterministic Heidenhain/ISO cycle-template generator under ``CAMBackend``."""

    backend_id = CAMBackendId.CYCLE_TEMPLATE

    def __init__(self, settings: Settings, store: JobStore, pipeline: Any):
        self.settings = settings
        self.store = store
        self.pipeline = pipeline

    async def healthcheck(self) -> CAMHealthStatus:
        return CAMHealthStatus(
            backend=self.backend_id,
            available=True,
            version="3.0.0",
            detail="Built-in deterministic Jinja2 engine (Heidenhain TNC + ISO G-code)",
            capabilities={"dialects": ["heidenhain_klartext", "iso_gcode"], "tilted_3plus2": True},
        )

    async def run(self, request: CAMRequest, created_by: str) -> CAMResult:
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

        job = await self.store.get_job(request.job_id)
        if not job or not job.get("current_version"):
            return await self._fail(task_id, request, "Job niet gevonden of heeft nog geen geldig PartSpec.")

        profile = get_machine_profile(self.settings, request.machine_profile_id)
        if profile is None:
            return await self._fail(task_id, request, f"Machineprofiel '{request.machine_profile_id}' niet gevonden.")

        v = job["current_version"]
        op2_tm_path = self.pipeline.job_dir(request.job_id) / "turn_mill" / "op2_part_spec.json"
        if self.pipeline.spec_path(request.job_id, v).exists():
            spec = self.pipeline.load_spec(request.job_id, v)
        elif op2_tm_path.is_file():
            from app.schemas.part_spec import PartSpec

            spec = PartSpec.model_validate_json(op2_tm_path.read_text(encoding="utf-8"))
        else:
            return await self._fail(
                task_id,
                request,
                "Tier 1 (Cyclus-Templates) vereist een PartSpec; gebruik voor Dual-Input (.STEP + .PDF) Tier 2 (FreeCAD) of Tier 3 (Fusion Bridge).",
            )
        rp = self.pipeline.job_dir(request.job_id) / "versions" / f"v{v}" / "dfm_report.json"
        report = DFMReport.model_validate_json(rp.read_text(encoding="utf-8")) if rp.exists() else None

        try:
            filename, code, plan = generate_nc_skeleton(
                spec,
                profile,
                job_id=request.job_id,
                setup_index=request.setup_index,
                settings=self.settings,
                report=report,
                allow_placeholder_tools=request.allow_placeholder_tools,
                created_by=created_by,
            )
        except NCSafetyError as exc:
            return await self._fail(task_id, request, "; ".join(exc.errors), warnings=exc.warnings)
        except Exception as exc:  # noqa: BLE001
            return await self._fail(task_id, request, f"{type(exc).__name__}: {exc}")

        warnings = list(plan.safety.warnings)
        if spec.requires_complex_3d_fallback or any(isinstance(f, PocketPolygon) for f in spec.features):
            warnings.append(
                "Bevat vrije contouren/3D-vlakken — overweeg Tier 2 (FreeCAD Headless) of Tier 3 (Fusion Bridge)."
            )

        safe_code = ensure_safety_header(
            nc_text=code,
            dialect=profile.dialect,
            backend_label="Tier 1 (Cyclus-Templates)",
            part_name=spec.part_name or request.job_id,
            setup_index=request.setup_index,
            machine_profile_id=profile.id,
            warnings=warnings,
        )

        cam_dir = self.pipeline.job_dir(request.job_id) / "cam" / task_id
        cam_dir.mkdir(parents=True, exist_ok=True)
        nc_path = cam_dir / filename
        nc_path.write_bytes(safe_code.encode("utf-8"))

        # Also register in v3.0 nc_artifacts so existing NC history / ERP / Kiosk stay in sync
        nc_dir = self.pipeline.job_dir(request.job_id) / "nc"
        nc_dir.mkdir(parents=True, exist_ok=True)
        nc_rec = await self.store.add_nc_artifact(
            job_id=request.job_id,
            setup_index=request.setup_index,
            machine_profile_id=profile.id,
            dialect=profile.dialect,
            filename=filename,
            warnings=warnings,
            created_by=created_by,
            created_at=now_iso,
        )
        (nc_dir / f"{nc_rec['id']}_{filename}").write_bytes(safe_code.encode("utf-8"))

        tools_used = [t.model_dump(mode="json") for t in plan.used_tools]
        done_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        await self.store.update_cam_task(
            task_id,
            status="COMPLETED",
            nc_filename=filename,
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
            nc_filename=filename,
            project_filename=None,
            estimated_cycle_sec=None,
            tools_used=tools_used,
            warnings=warnings,
        )

    async def _fail(
        self,
        task_id: str,
        request: CAMRequest,
        error_message: str,
        warnings: list[str] | None = None,
    ) -> CAMResult:
        done_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        await self.store.update_cam_task(
            task_id,
            status="FAILED",
            error_message=error_message,
            warnings=warnings or [],
            completed_at=done_iso,
        )
        return CAMResult(
            task_id=task_id,
            job_id=request.job_id,
            setup_index=request.setup_index,
            backend=self.backend_id,
            status="FAILED",
            warnings=warnings or [],
            error_message=error_message,
        )
