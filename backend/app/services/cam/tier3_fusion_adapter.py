"""Tier 3 CAM backend: Local Fusion 360 resident Add-In pull-queue & heartbeat bridge (SPEC_V3_5 §5)."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import uuid
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db import JobStore
from app.schemas.part_spec import DFMReport
from app.services.cam.base import CAMBackend, CAMBackendId, CAMHealthStatus, CAMRequest, CAMResult
from app.services.cam.cam_router import load_cam_config
from app.services.cam.safety_header import ensure_safety_header
from app.services.nc_planner import get_machine_profile


def fusion_templates_dir(settings: Settings) -> Path:
    d = settings.data_dir / "fusion_templates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_fusion_templates(settings: Settings) -> list[str]:
    d = fusion_templates_dir(settings)
    return sorted(p.name for p in d.iterdir() if p.is_file() and p.name.lower().endswith(".f3dhsm-template"))


_LOG = logging.getLogger(__name__)
_VERIFY_TASKS: set = set()  # keep background NC checks referenced until they finish

class Tier3FusionAdapter(CAMBackend):
    """Pull-queue CAM backend for the local Fusion 360 Python Add-In."""

    backend_id = CAMBackendId.FUSION_BRIDGE

    def __init__(self, settings: Settings, store: JobStore, pipeline: Any):
        self.settings = settings
        self.store = store
        self.pipeline = pipeline

    async def healthcheck(self) -> CAMHealthStatus:
        cfg = load_cam_config(self.settings)
        ttl_s = int(cfg.fusion_heartbeat_ttl_sec or self.settings.fusion_heartbeat_ttl_s)
        hb = await self.store.get_latest_heartbeat(self.backend_id.value)
        if not hb:
            return CAMHealthStatus(
                backend=self.backend_id,
                available=False,
                version=None,
                detail="Offline — Fusion Add-In niet actief (taken komen in wachtrij).",
                last_heartbeat_at=None,
                capabilities={"templates": list_fusion_templates(self.settings)},
            )

        now = dt.datetime.now(dt.timezone.utc)
        try:
            last_dt = dt.datetime.fromisoformat(hb["last_seen_at"])
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=dt.timezone.utc)
            age_s = (now - last_dt).total_seconds()
        except Exception:  # noqa: BLE001
            age_s = 9999.0

        online = age_s <= ttl_s
        worker_status = hb.get("status", "IDLE")
        if not online and age_s > 3 * ttl_s:  # long gone: nothing is still running over there
            await self.store.fail_stale_running_cam_tasks(
                self.backend_id.value, now.isoformat(),
                "Fusion ging offline tijdens deze taak (crash?) - start de CAM-taak opnieuw.", now.isoformat())
        if online:
            detail = (
                f"Bezig op {hb.get('hostname') or 'werkstation'}"
                if worker_status == "BUSY"
                else f"Online ({hb.get('hostname') or 'werkstation'}, {int(age_s)}s geleden)"
            )
        else:
            detail = f"Offline (laatste heartbeat {int(age_s)}s geleden — taken komen in wachtrij)"

        return CAMHealthStatus(
            backend=self.backend_id,
            available=online,
            version=hb.get("version"),
            detail=detail,
            last_heartbeat_at=hb["last_seen_at"],
            capabilities={
                **(hb.get("capabilities") or {}),
                "worker_status": worker_status if online else "OFFLINE",
                "templates": list_fusion_templates(self.settings),
            },
        )

    async def run(
        self,
        request: CAMRequest,
        created_by: str,
        *,
        extra_payload: dict[str, Any] | None = None,
    ) -> CAMResult:
        """Enqueue a Tier-3 task in SQLite (works even while Fusion is offline)."""
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        task_id = "cam_" + uuid.uuid4().hex[:12]

        job = await self.store.get_job(request.job_id)
        if not job or not job.get("current_version"):
            await self.store.create_cam_task(
                task_id=task_id,
                job_id=request.job_id,
                setup_index=request.setup_index,
                backend=self.backend_id.value,
                machine_profile_id=request.machine_profile_id,
                strategy_preset=request.strategy_preset,
                fusion_template_name=request.fusion_template_name,
                status="FAILED",
                created_by=created_by,
                created_at=now_iso,
            )
            await self.store.update_cam_task(
                task_id, error_message="Job niet gevonden of heeft nog geen STEP/PartSpec.", completed_at=now_iso
            )
            return CAMResult(
                task_id=task_id,
                job_id=request.job_id,
                setup_index=request.setup_index,
                backend=self.backend_id,
                status="FAILED",
                error_message="Job niet gevonden of heeft nog geen STEP/PartSpec.",
            )

        profile = get_machine_profile(self.settings, request.machine_profile_id)
        if profile is None:
            await self.store.create_cam_task(
                task_id=task_id,
                job_id=request.job_id,
                setup_index=request.setup_index,
                backend=self.backend_id.value,
                machine_profile_id=request.machine_profile_id,
                strategy_preset=request.strategy_preset,
                fusion_template_name=request.fusion_template_name,
                status="FAILED",
                created_by=created_by,
                created_at=now_iso,
            )
            await self.store.update_cam_task(
                task_id, error_message=f"Machineprofiel '{request.machine_profile_id}' niet gevonden.", completed_at=now_iso
            )
            return CAMResult(
                task_id=task_id,
                job_id=request.job_id,
                setup_index=request.setup_index,
                backend=self.backend_id,
                status="FAILED",
                error_message=f"Machineprofiel '{request.machine_profile_id}' niet gevonden.",
            )

        health = await self.healthcheck()
        warnings: list[str] = []
        if not health.available:
            warnings.append("Fusion Bridge is momenteel offline; taak staat in QUEUED totdat Fusion wordt geopend.")

        await self.store.create_cam_task(
            task_id=task_id,
            job_id=request.job_id,
            setup_index=request.setup_index,
            backend=self.backend_id.value,
            machine_profile_id=request.machine_profile_id,
            strategy_preset=request.strategy_preset,
            fusion_template_name=request.fusion_template_name,
            status="QUEUED",
            created_by=created_by,
            created_at=now_iso,
        )
        if warnings:
            await self.store.update_cam_task(task_id, warnings=warnings)
        if extra_payload:
            cam_dir = self.pipeline.job_dir(request.job_id) / "cam" / task_id
            cam_dir.mkdir(parents=True, exist_ok=True)
            (cam_dir / "fusion_extra_payload.json").write_text(
                json.dumps(extra_payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )

        return CAMResult(
            task_id=task_id,
            job_id=request.job_id,
            setup_index=request.setup_index,
            backend=self.backend_id,
            status="QUEUED",
            warnings=warnings,
        )

    async def record_heartbeat(
        self,
        *,
        worker_id: str,
        status: str,
        version: str | None = None,
        hostname: str | None = None,
        capabilities: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = dt.datetime.now(dt.timezone.utc)
        now_iso = now.isoformat()
        if status == "IDLE":  # an idle worker has no task: RUNNING ones older than a minute died with Fusion
            await self.store.fail_stale_running_cam_tasks(
                self.backend_id.value, (now - dt.timedelta(seconds=60)).isoformat(),
                "Fusion is gecrasht of herstart tijdens deze taak - start de CAM-taak opnieuw.", now_iso)
        return await self.store.upsert_worker_heartbeat(
            worker_id=worker_id,
            backend=self.backend_id.value,
            status=status,
            version=version,
            hostname=hostname,
            capabilities=capabilities or {},
            last_seen_at=now_iso,
        )

    async def claim_next_task(self) -> dict[str, Any] | None:
        """Atomically claim the next QUEUED Fusion task and format the payload for ``cam_executor.py``."""
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        row = await self.store.claim_next_cam_task(self.backend_id.value, started_at=now_iso)
        if not row:
            return None

        job_id = row["job_id"]
        job = await self.store.get_job(job_id)
        v = job["current_version"] if job else 1
        jd = self.pipeline.job_dir(job_id)
        spec = self.pipeline.load_spec(job_id, v) if (job and self.pipeline.spec_path(job_id, v).exists()) else None
        rp = jd / "versions" / f"v{v}" / "dfm_report.json"
        report = DFMReport.model_validate_json(rp.read_text(encoding="utf-8")) if rp.exists() else None
        allow = report.stock_recommendation.allowances if (report and report.stock_recommendation) else None

        profile = get_machine_profile(self.settings, row["machine_profile_id"])
        tmpl_name = row.get("fusion_template_name")
        tmpl_url = None
        if tmpl_name and (fusion_templates_dir(self.settings) / tmpl_name).is_file():
            tmpl_url = f"/api/cam/fusion/templates/{tmpl_name}"

        # Optional Op 2 softjaw fixture STEP if already generated
        softjaws_url = None
        sj_dir = jd / "versions" / f"v{v}" / "softjaws"
        if sj_dir.is_dir():
            step_jaws = sorted(sj_dir.glob("*.step"))
            if step_jaws:
                softjaws_url = f"/api/jobs/{job_id}/artifacts/softjaws/{step_jaws[0].name}?version={v}"

        # v4.5 Turn-Mill setup metadata (if rotational job)
        tm_plan_path = jd / "turn_mill" / "setup_plan.json"
        tm_plan = json.loads(tm_plan_path.read_text(encoding="utf-8")) if tm_plan_path.is_file() else None
        if tm_plan and row["setup_index"] == 1:
            bar = tm_plan.get("bar_stock") or {}
            step0 = (tm_plan.get("steps") or [{}])[0]
            tm_allow = step0.get("stock_allowance_mm") or {}
            setup_plan_payload: dict[str, Any] = {
                "process": "turning",
                "followup_milling": bool(tm_plan.get("requires_milling_ops")),
                "route": tm_plan.get("route"),
                "stock_allowance_mm": {
                    "radial_mm": float(tm_allow.get("radial_mm", 2.0)),
                    "z_front_mm": float(tm_allow.get("z_front_mm", bar.get("face_allowance_mm", 1.0))),
                    "chuck_grip_mm": float(tm_allow.get("chuck_grip_mm", bar.get("chuck_grip_mm", 25.0))),
                },
            }
        else:
            setup_plan_payload = {
                "process": "milling",
                "stock_allowance_mm": {
                    "x_each_side": allow.xy_per_side_mm if allow else 1.0,
                    "y_each_side": allow.xy_per_side_mm if allow else 1.0,
                    "z_top": allow.z_top_face_mm if allow else 1.0,
                    "z_bottom": allow.z_clamp_margin_mm if allow else 2.0,
                },
            }

        # Deterministic Op 1 3D vise fixture STEP for Fusion tool/holder-vs-vise collision detection
        vise_fixture_url = self._ensure_op1_vise_fixture(
            job_id=job_id,
            version=v,
            stock_allowance=setup_plan_payload.get("stock_allowance_mm")
            if setup_plan_payload.get("process") == "milling"
            else None,
        )

        # v4.8 Multi-Setup Handoff payload (if linked to a multi_setup_handoffs row)
        handoff = await self.store.get_handoff_by_cam_task(row["id"])
        multi_setups_payload: list[dict[str, Any]] | None = None
        requires_cam_human_review = False
        handoff_id: str | None = None
        if handoff:
            handoff_id = handoff["id"]
            await self.store.update_multi_setup_handoff(handoff_id, status="RUNNING")
            h_plan = handoff.get("plan") or {}
            requires_cam_human_review = bool(h_plan.get("requires_cam_human_review"))
            multi_setups_payload = []
            for st_item in h_plan.get("setups") or []:
                st_copy = dict(st_item)
                st_tmpl = st_copy.get("fusion_template_name")
                if st_tmpl and (fusion_templates_dir(self.settings) / st_tmpl).is_file():
                    st_copy["template_download_url"] = f"/api/cam/fusion/templates/{st_tmpl}"
                else:
                    st_copy["template_download_url"] = None
                fix_name = st_copy.get("fixture_artifact")
                st_proc = str(st_copy.get("process", "milling_3ax")).lower()
                if fix_name == "softjaws.step" and softjaws_url:
                    st_copy["fixture_download_url"] = softjaws_url
                elif int(st_copy.get("setup_index", 0)) == 1 and st_proc != "turning" and vise_fixture_url:
                    st_copy["fixture_download_url"] = vise_fixture_url
                else:
                    st_copy["fixture_download_url"] = None
                multi_setups_payload.append(st_copy)

        payload: dict[str, Any] = {
            "task_id": row["id"],
            "job_id": job_id,
            "setup_index": row["setup_index"],
            "part_name": (spec.part_name if spec else None) or (job["filename"] if job else job_id),
            "strategy_preset": row["strategy_preset"],
            # v6.1: the CAM model (sharp rims, the 2D chamfer op breaks them) when the part has general edge breaks
            "step_download_url": (f"/api/jobs/{job_id}/artifacts/versions/v{v}/model_cam.step"
                                  if (jd / "versions" / f"v{v}" / "model_cam.step").is_file()
                                  else f"/api/jobs/{job_id}/artifacts/model.step?version={v}"),
            "template_download_url": tmpl_url,
            "fusion_template_name": tmpl_name,
            "softjaws_download_url": softjaws_url if row["setup_index"] >= 2 or multi_setups_payload else None,
            "fixture_download_url": (
                vise_fixture_url
                if row["setup_index"] == 1 and setup_plan_payload.get("process") == "milling"
                else softjaws_url
            ),
            "setup_plan": setup_plan_payload,
            "requires_cam_human_review": requires_cam_human_review,
            "machine_profile": profile.model_dump(mode="json") if profile else {
                "id": row["machine_profile_id"],
                "dialect": "heidenhain_klartext",
                "file_extension": ".h",
            },
        }
        if handoff_id is not None and multi_setups_payload is not None:
            payload["handoff_id"] = handoff_id
            payload["setups"] = multi_setups_payload

        # v5.5 7-Step CAM SOP / v6.1 3+2 payload (if enqueued via /cam/sop/run or /cam/3plus2/run)
        extra_p = jd / "cam" / row["id"] / "fusion_extra_payload.json"
        if extra_p.is_file():
            try:
                extra_data = json.loads(extra_p.read_text(encoding="utf-8"))
                if isinstance(extra_data, dict):
                    if isinstance(extra_data.get("setups_3plus2"), list):
                        for st3 in extra_data["setups_3plus2"]:
                            if not isinstance(st3, dict) or st3.get("fixture_download_url"):
                                continue
                            s_idx = int(st3.get("setup_index", 1))
                            if s_idx == 1 and vise_fixture_url:
                                # Re-ensure vise fixture matches the 3+2 clamp stock when specified
                                st3_stock = st3.get("stock") if isinstance(st3.get("stock"), dict) else None
                                st3_vise = self._ensure_op1_vise_fixture(
                                    job_id=job_id,
                                    version=v,
                                    stock_allowance=st3_stock,
                                    filename="fixture_vise_3plus2.step",
                                ) if (st3_stock and st3_stock.get("mode") != "previoussetup") else vise_fixture_url
                                st3["fixture_download_url"] = st3_vise or vise_fixture_url
                            elif s_idx >= 2 and softjaws_url:
                                st3["fixture_download_url"] = softjaws_url
                    payload.update(extra_data)
            except Exception:  # noqa: BLE001
                pass
        return payload

    async def complete_task(
        self,
        task_id: str,
        *,
        project_bytes: bytes | None = None,
        project_filename: str | None = None,
        nc_bytes: bytes | None = None,
        nc_filename: str | None = None,
        estimated_cycle_sec: float | None = None,
        warnings: list[str] | None = None,
        holder_collisions: list[dict[str, Any]] | None = None,
        setup_cycle_times: dict[str, Any] | None = None,
    ) -> CAMResult:
        row = await self.store.get_cam_task(task_id)
        if not row:
            raise KeyError(f"CAM task '{task_id}' niet gevonden.")

        job_id = row["job_id"]
        jd = self.pipeline.job_dir(job_id)
        cam_dir = jd / "cam" / task_id
        cam_dir.mkdir(parents=True, exist_ok=True)

        profile = get_machine_profile(self.settings, row["machine_profile_id"])
        dialect = profile.dialect if profile else "heidenhain_klartext"
        ext = profile.file_extension if profile else ".h"

        job = await self.store.get_job(job_id)
        part_name = job["filename"] if job else job_id
        if job and job.get("current_version") and self.pipeline.spec_path(job_id, job["current_version"]).exists():
            spec = self.pipeline.load_spec(job_id, job["current_version"])
            part_name = spec.part_name or part_name

        final_warnings = list(warnings or [])
        saved_proj: str | None = None
        saved_nc: str | None = None

        if project_bytes:
            safe_proj = Path(project_filename or f"cam_op{row['setup_index']}_fusion.f3d").name
            (cam_dir / safe_proj).write_bytes(project_bytes)
            saved_proj = safe_proj

        # v4.8 85%-Handoff Safety Gate: evaluate collisions & 5-axis simultaneous flags BEFORE allowing NC release!
        handoff = await self.store.get_handoff_by_cam_task(task_id)
        block_direct_nc = False
        parsed_cycles: dict[str, float] = {}
        for k, v_sec in (setup_cycle_times or {}).items():
            try:
                fv = float(v_sec)
                if fv > 0:
                    parsed_cycles[str(k)] = round(fv, 2)
            except (TypeError, ValueError):
                pass
        if not parsed_cycles and estimated_cycle_sec and estimated_cycle_sec > 0:
            parsed_cycles[str(row["setup_index"])] = round(float(estimated_cycle_sec), 2)

        if handoff:
            from app.api.cam_5ax import quoting_rates_v2_path
            from app.schemas.dual_input import StepGeometryInventory
            from app.schemas.multi_setup_5ax import (
                AccessibilityReport,
                HolderCollisionFinding,
                MultiSetupPlan,
            )
            from app.services.cam_5ax.handoff_evaluator import evaluate_handoff
            from app.services.cam_5ax.multi_setup_planner import build_quote_request_from_plan
            from app.services.cam_5ax.quoting_v2 import calculate_multi_machine_quote, load_quoting_rates

            plan_obj = MultiSetupPlan.model_validate(handoff["plan"])
            acc_row = await self.store.get_accessibility_report(job_id)
            acc_obj = (
                AccessibilityReport(
                    job_id=job_id,
                    kinematic_profile_id=acc_row["kinematic_profile_id"],
                    recommended_route=acc_row["recommended_machine_class"],
                    setup_count_3ax=acc_row["setup_count_3ax"],
                    setup_count_5ax=acc_row["setup_count_5ax"],
                    requires_5ax_simultaneous=acc_row["requires_5ax_simultaneous"],
                    rotational_hint=acc_row["rotational_hint"],
                    orientations=acc_row["orientations"],
                    simultaneous_5ax_face_indices=acc_row["simultaneous_5ax_face_indices"],
                    unreachable_face_indices=acc_row["unreachable_face_indices"],
                    notes=acc_row["notes"],
                )
                if acc_row
                else None
            )
            dfm_3d = await self.store.get_dfm_3d_report(job_id)
            col_objs = [HolderCollisionFinding.model_validate(c) for c in (holder_collisions or [])]

            eval_res = evaluate_handoff(
                handoff_id=handoff["id"],
                job_id=job_id,
                plan=plan_obj,
                accessibility=acc_obj,
                collisions=col_objs,
                dfm_3d=dfm_3d,
                f3d_filename=saved_proj,
                base_status="READY_FOR_CAM_REVIEW",
            )
            block_direct_nc = not eval_res.can_auto_release_nc
            if block_direct_nc and nc_bytes:
                final_warnings.append(
                    "85%-Handoff veiligheidsgate: directe NC-export geblokkeerd (status READY_FOR_CAM_REVIEW) "
                    "totdat programmeur het .f3d model in Fusion simuleert en vrijgeeft."
                )

            await self.store.update_multi_setup_handoff(
                handoff["id"],
                status=eval_res.status,
                can_auto_release_nc=eval_res.can_auto_release_nc,
                collisions=[c.model_dump(mode="json") for c in eval_res.collisions],
                checklist=[c.model_dump(mode="json") for c in eval_res.checklist],
                setup_cycle_times=parsed_cycles,
                f3d_filename=saved_proj,
            )

            # Auto-upgrade Multi-Machine Quote v2 to source="cam_verified" when cycle times arrive!
            if parsed_cycles:
                inv_path = jd / "dual_input" / "step_inventory.json"
                if not inv_path.is_file():
                    inv_path = jd / "cam_5ax" / "step_inventory.json"
                if inv_path.is_file():
                    inv_obj = StepGeometryInventory.model_validate_json(inv_path.read_text(encoding="utf-8"))
                    q_req = build_quote_request_from_plan(
                        plan_obj,
                        inv_obj,
                        setup_cycle_times_sec=parsed_cycles,
                    )
                    rates = load_quoting_rates(quoting_rates_v2_path(self.settings))
                    q_res = calculate_multi_machine_quote(q_req, rates=rates)
                    await self.store.save_quote_v2(
                        job_id=job_id,
                        source=q_res.source,
                        material=q_res.material,
                        currency=q_res.currency,
                        breakdown=q_res.model_dump(mode="json"),
                        quantity_breaks=[qb.model_dump(mode="json") for qb in q_res.quantity_breaks],
                        created_by="fusion_bridge",
                        created_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                    )
        elif any(str(c.get("severity", "")).upper() == "ERROR" for c in (holder_collisions or [])):
            block_direct_nc = True
            final_warnings.append("Houder-botsing ERROR gedetecteerd: directe NC-vrijgave geblokkeerd.")

        if nc_bytes and not block_direct_nc:
            safe_nc_name = Path(nc_filename or f"cam_op{row['setup_index']}_fusion{ext}").name
            raw_nc = nc_bytes.decode("utf-8", errors="replace")
            # v6.1: a program that silently lacks operations (Fusion's post skips invalid toolpaths) is
            # flagged in its own header - never a quiet partial program
            missing = nc_missing_sop_operations(raw_nc, _payload_op_names(cam_dir), final_warnings)
            if missing and not any("NC ONVOLLEDIG" in w for w in final_warnings):
                final_warnings.insert(0, "NC ONVOLLEDIG: deze bewerkingen staan niet in het NC-programma: "
                                      + ", ".join(missing) + ". Niet op de machine gebruiken.")
            safe_nc = ensure_safety_header(
                nc_text=raw_nc,
                dialect=dialect,
                backend_label="Tier 3 (Fusion 360 Bridge)",
                part_name=part_name,
                setup_index=row["setup_index"],
                machine_profile_id=row["machine_profile_id"],
                warnings=final_warnings,
            )
            (cam_dir / safe_nc_name).write_bytes(safe_nc.encode("utf-8"))
            saved_nc = safe_nc_name

        done_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        _verifiable_dialects = {
            "heidenhain_klartext",
            "fanuc_iso",
            "haas_ngc",
            "iso_gcode",
            "generic_iso",
            "linuxcnc",
            "siemens_840d",
        }
        if saved_nc and dialect in _verifiable_dialects and getattr(self.settings, "nc_verify_enabled", True):
            model = self._model_step(job_id, job)
            if model is not None:
                fixture = self._fixture_step(job_id, job, row["setup_index"])
                t = asyncio.get_running_loop().create_task(
                    self._verify_nc_later(task_id, cam_dir / saved_nc, model, dialect, fixture_step=fixture))
                _VERIFY_TASKS.add(t)
                t.add_done_callback(_VERIFY_TASKS.discard)
        await self.store.update_cam_task(
            task_id,
            status="COMPLETED",
            nc_filename=saved_nc,
            project_filename=saved_proj,
            estimated_cycle_sec=estimated_cycle_sec,
            warnings=final_warnings,
            error_message=None,
            completed_at=done_iso,
        )
        return CAMResult(
            task_id=task_id,
            job_id=job_id,
            setup_index=row["setup_index"],
            backend=self.backend_id,
            status="COMPLETED",
            nc_filename=saved_nc,
            project_filename=saved_proj,
            estimated_cycle_sec=estimated_cycle_sec,
            warnings=final_warnings,
        )

    def _ensure_op1_vise_fixture(
        self,
        *,
        job_id: str,
        version: int,
        stock_allowance: dict[str, Any] | None,
        filename: str = "fixture_vise.step",
    ) -> str | None:
        """Best-effort deterministic Op 1 CNC vise STEP for Fusion collision checks."""
        if stock_allowance is None:
            return None
        jd = self.pipeline.job_dir(job_id)
        vdir = jd / "versions" / f"v{version}"
        step_p = vdir / "model_cam.step"
        if not step_p.is_file():
            step_p = vdir / "model.step"
        if not step_p.is_file():
            return None
        out_p = vdir / "fixtures" / filename
        try:
            if not out_p.is_file() or out_p.stat().st_mtime < step_p.stat().st_mtime:
                from app.services.cam.fixture_model import build_vise_fixture_step
                from app.services.softjaw_generator import load_vises

                vises = load_vises(self.settings).vises
                build_vise_fixture_step(
                    step_p,
                    out_p,
                    vises=vises,
                    stock_allowance=stock_allowance,
                )
            if out_p.is_file():
                return f"/api/jobs/{job_id}/artifacts/versions/v{version}/fixtures/{filename}"
        except Exception:  # noqa: BLE001 - fixture synthesis must never block Fusion CAM claiming
            _LOG.warning("Op 1 klem-fixture generatie overgeslagen voor job %s", job_id, exc_info=True)
        return None

    def _model_step(self, job_id: str, job: dict[str, Any] | None) -> Path | None:
        if not job or not job.get("current_version"):
            return None
        p = self.pipeline.job_dir(job_id) / "versions" / f"v{job['current_version']}" / "model.step"
        return p if p.is_file() else None

    def _fixture_step(self, job_id: str, job: dict[str, Any] | None, setup_index: int) -> Path | None:
        if not job or not job.get("current_version"):
            return None
        vdir = self.pipeline.job_dir(job_id) / "versions" / f"v{job['current_version']}"
        if setup_index >= 2:
            sj_dir = vdir / "softjaws"
            if sj_dir.is_dir():
                jaws = sorted(sj_dir.glob("*.step"))
                if jaws:
                    return jaws[0]
        vise_p = vdir / "fixtures" / "fixture_vise.step"
        return vise_p if vise_p.is_file() else None

    async def _verify_nc_later(
        self,
        task_id: str,
        nc_path: Path,
        model: Path,
        dialect: str,
        fixture_step: Path | None = None,
    ) -> None:
        """v6.1: replay the posted program against the CAD model (2.5D Z-map or 3+2 voxel grid) to catch
        gouges, fixture collisions, leftover material, rapids through material, and tap depth errors."""
        from app.services.cam.nc_verify import summary_line, verify_nc
        from app.services.cam.safety_header import add_header_note

        try:
            text = nc_path.read_text(encoding="utf-8")
            rep = await asyncio.to_thread(
                verify_nc,
                text,
                model,
                image_path=nc_path.parent / "nc_verify.png",
                fixture_step=fixture_step,
            )
            (nc_path.parent / "nc_verify.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False),
                                                         encoding="utf-8")
            line = summary_line(rep)
            nc_path.write_text(add_header_note(text, dialect, line), encoding="utf-8")
            row = await self.store.get_cam_task(task_id)
            if row:
                await self.store.update_cam_task(task_id, warnings=[line, *(row.get("warnings") or [])])
        except Exception:  # noqa: BLE001 - a failed check must never break the CAM task
            _LOG.exception("NC-controle van %s mislukt", task_id)

    async def fail_task(self, task_id: str, error_message: str, traceback_text: str | None = None) -> CAMResult:
        row = await self.store.get_cam_task(task_id)
        if not row:
            raise KeyError(f"CAM task '{task_id}' niet gevonden.")
        handoff = await self.store.get_handoff_by_cam_task(task_id)
        if handoff:
            await self.store.update_multi_setup_handoff(handoff["id"], status="FAILED", can_auto_release_nc=False)
        done_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        msg = error_message if not traceback_text else f"{error_message}\n{traceback_text[:600]}"
        await self.store.update_cam_task(
            task_id,
            status="FAILED",
            error_message=msg[:1500],
            completed_at=done_iso,
        )
        return CAMResult(
            task_id=task_id,
            job_id=row["job_id"],
            setup_index=row["setup_index"],
            backend=self.backend_id,
            status="FAILED",
            error_message=msg[:1500],
        )


def _payload_op_names(cam_dir: Path) -> list[str]:
    """Operation names the add-in was asked to build (fusion_extra_payload.json of the task)."""
    import json

    p = cam_dir / "fusion_extra_payload.json"
    try:
        ops = json.loads(p.read_text(encoding="utf-8")).get("fusion_sop_operations") or []
    except (OSError, ValueError, AttributeError):
        return []
    return [str(o.get("name")) for o in ops if isinstance(o, dict) and o.get("name")]


def nc_missing_sop_operations(nc_text: str, op_names: list[str], warnings: list[str]) -> list[str]:
    """SOP operations absent from a posted program. Operations the add-in reported as empty or failed
    (a warning that starts with their name) are expected to be absent."""
    reported = [w for w in warnings]
    missing = []
    for name in op_names:
        if name in nc_text:
            continue
        if any(w.startswith(name) for w in reported):
            continue
        missing.append(name)
    return missing
