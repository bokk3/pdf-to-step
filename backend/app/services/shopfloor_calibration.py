"""v6.5 Closed-Loop Shopfloor Calibration Engine (QC measurements & actual cycle times -> SOP & Quoting v2).

Deterministic statistical feedback loop (zero LLM):
1. Aggregates real shopfloor cycle-time logs (``actual_cycle_sec`` vs ``estimated_cycle_sec`` and
   ``actual_setup_min``) by machine class & material group to propose damped calibrations for
   ``quoting_rates_v2.json`` (``cam_verified_shopfloor_buffer``, ``machinability_time_factor``,
   and per-machine ``setup_minutes``).
2. Aggregates real EN ISO 286 QC measurements (``measured_mm - nominal_mm``) by material group &
   feature category (H7 bores, pocket walls, outer contours, Z-depths) to compute bias (µm),
   spread (σ), and process capability (Cpk), proposing targeted adjustments to the 7-step
   ``SOPRecipe`` JSONs (e.g. enabling ``spring_pass``, tuning ``finish_feed_factor``, or adjusting
   ``ream_stock_allowance_mm``).
3. Applies any engineer-approved proposal atomically with strict bounds checks and writes a
   permanent audit record to ``calibration_audit_log``.
"""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path
from typing import Any

from app.config import Settings
from app.schemas.calibration import (
    CalibrationApplyRequest,
    CalibrationAuditRecord,
    CalibrationDashboard,
    CalibrationProposal,
    CalibrationSummary,
    CycleGroupStat,
    CycleTimeLogRecord,
    QCDriftStat,
)
from app.schemas.cam_sop import SOPRecipe
from app.services.cam_5ax.quoting_v2 import load_quoting_rates
from app.services.tool_library import material_group as classify_material_group

MIN_SAMPLES_FOR_PROPOSAL = 2
DAMPING_FACTOR = 0.5  # damped exponential smoothing prevents chasing single-part noise

_CATEGORY_LABELS: dict[str, str] = {
    "hole_fit": "Pasboringen / H7 gaten",
    "pocket_wall": "Kamer- & sleufwanden",
    "outer_contour": "Buitenomtrek & stappen",
    "depth_z": "Dieptes & Z-hoogtes",
}

_MAT_TO_QUOTING_KEY: dict[str, str] = {
    "aluminum": "aluminum",
    "steel": "steel",
    "stainless": "stainless",
    "plastic": "plastic",
    "brass_copper": "brass",
}


def _damped(current: float, target: float, lo: float, hi: float, digits: int = 3) -> float:
    val = current + DAMPING_FACTOR * (target - current)
    return round(max(lo, min(hi, val)), digits)


def _classify_feature_category(
    feature_id: str | None,
    spec_features: dict[str, dict[str, Any]],
    nominal_mm: float | None,
    min_mm: float | None,
    max_mm: float | None,
) -> str:
    fid = (feature_id or "").strip()
    feat = spec_features.get(fid) if fid else None
    if feat:
        ftype = str(feat.get("type") or "").lower()
        if ftype in ("hole", "bore", "counterbore", "countersink"):
            return "hole_fit"
        if ftype in ("pocket_rect", "pocket_circ", "pocket_poly", "slot", "profile_groove"):
            return "pocket_wall"
        if ftype in ("step", "contour", "boss"):
            return "outer_contour"

    low = fid.lower()
    if any(k in low for k in ("hole", "bore", "h7", "h6", "gat", "boring", "ream", "m_dk", "pin")):
        return "hole_fit"
    if any(k in low for k in ("pocket", "slot", "kamer", "sleuf", "groove", "spie")):
        return "pocket_wall"
    if any(k in low for k in ("depth", "diepte", "z_", "thick", "hoogte", "dikte")):
        return "depth_z"
    if min_mm is not None and max_mm is not None and (max_mm - min_mm) <= 0.04 and nominal_mm:
        return "hole_fit"
    return "outer_contour"


def _find_sop_recipe_for_material(recipes: list[SOPRecipe], mat_group: str) -> SOPRecipe | None:
    target_mat = mat_group if mat_group in ("aluminum", "steel", "stainless", "plastic") else "steel"
    for r in recipes:
        if r.material_group == target_mat:
            return r
    return recipes[0] if recipes else None


def compute_cycle_calibration(
    cycle_logs: list[dict[str, Any]],
    rates: dict[str, Any],
) -> tuple[list[CycleGroupStat], list[CalibrationProposal], float | None]:
    """Aggregate actual vs estimated machining times and propose damped Quoting v2 calibrations."""
    if not cycle_logs:
        return [], [], None

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    all_ratios: list[float] = []
    by_mat_ratios: dict[str, list[float]] = {}
    by_machine_setups: dict[str, list[float]] = {}

    for row in cycle_logs:
        est = float(row.get("estimated_cycle_sec") or 0.0)
        act = float(row.get("actual_cycle_sec") or 0.0)
        if est <= 0 or act <= 0:
            continue
        ratio = act / est
        all_ratios.append(ratio)
        mcls = str(row.get("machine_class") or "mill_3ax")
        mgrp = str(row.get("material_group") or "aluminum")
        groups.setdefault((mcls, mgrp), []).append(row)
        by_mat_ratios.setdefault(mgrp, []).append(ratio)
        if row.get("actual_setup_min") is not None:
            by_machine_setups.setdefault(mcls, []).append(float(row["actual_setup_min"]))

    stats: list[CycleGroupStat] = []
    for (mcls, mgrp), rows in sorted(groups.items()):
        ratios = [float(r["actual_cycle_sec"]) / float(r["estimated_cycle_sec"]) for r in rows]
        setups = [float(r["actual_setup_min"]) for r in rows if r.get("actual_setup_min") is not None]
        mean_r = statistics.mean(ratios)
        med_r = statistics.median(ratios)
        stats.append(
            CycleGroupStat(
                machine_class=mcls,
                material_group=mgrp,
                sample_count=len(rows),
                mean_ratio=round(mean_r, 3),
                median_ratio=round(med_r, 3),
                mean_error_pct=round((mean_r - 1.0) * 100.0, 1),
                avg_estimated_min=round(statistics.mean(float(r["estimated_cycle_sec"]) for r in rows) / 60.0, 2),
                avg_actual_min=round(statistics.mean(float(r["actual_cycle_sec"]) for r in rows) / 60.0, 2),
                avg_setup_min=round(statistics.mean(setups), 1) if setups else None,
            )
        )

    overall_err_pct = round((statistics.mean(all_ratios) - 1.0) * 100.0, 1) if all_ratios else None
    proposals: list[CalibrationProposal] = []

    # 1. Global shopfloor buffer calibration (`cam_verified_shopfloor_buffer`)
    cur_buf = float(rates.get("cam_verified_shopfloor_buffer", 1.15))
    if len(all_ratios) >= MIN_SAMPLES_FOR_PROPOSAL:
        med_ratio = statistics.median(all_ratios)
        target_buf = cur_buf * med_ratio
        if abs(med_ratio - 1.0) >= 0.05:
            new_buf = _damped(cur_buf, target_buf, 0.90, 1.60, digits=2)
            if abs(new_buf - cur_buf) >= 0.02:
                pct_diff = round((med_ratio - 1.0) * 100.0, 1)
                proposals.append(
                    CalibrationProposal(
                        proposal_id="cal_quoting_shopfloor_buffer",
                        category="quoting_buffer",
                        severity="recommended" if abs(pct_diff) < 15.0 else "high",
                        title=f"Werkplaatsbuffer kalibreren ({cur_buf:.2f} → {new_buf:.2f})",
                        target_kind="quoting_v2",
                        target_id="quoting_rates_v2.json",
                        parameter_path="cam_verified_shopfloor_buffer",
                        current_value=round(cur_buf, 2),
                        proposed_value=new_buf,
                        unit="×",
                        sample_count=len(all_ratios),
                        rationale=(
                            f"Over {len(all_ratios)} gemeten cyclustijden wijkt de werkelijke tijd mediaan "
                            f"{pct_diff:+.1f}% af t.o.v. de schatting. Gedempte bijstelling naar {new_buf:.2f}×."
                        ),
                    )
                )

    # 2. Per-material machinability calibration (`materials.<key>.machinability_time_factor`)
    mats_cfg = rates.get("materials") or {}
    for mgrp, ratios in sorted(by_mat_ratios.items()):
        if len(ratios) < MIN_SAMPLES_FOR_PROPOSAL:
            continue
        q_key = _MAT_TO_QUOTING_KEY.get(mgrp, mgrp)
        if q_key not in mats_cfg:
            continue
        med_r = statistics.median(ratios)
        if abs(med_r - 1.0) < 0.08:
            continue
        cur_f = float(mats_cfg[q_key].get("machinability_time_factor", 1.0))
        new_f = _damped(cur_f, cur_f * med_r, 0.5, 4.5, digits=2)
        if abs(new_f - cur_f) >= 0.03:
            proposals.append(
                CalibrationProposal(
                    proposal_id=f"cal_quoting_mat_{q_key}",
                    category="quoting_machinability",
                    severity="recommended",
                    title=f"Verspaanbaarheidsfactor {q_key} ({cur_f:.2f} → {new_f:.2f})",
                    target_kind="quoting_v2",
                    target_id="quoting_rates_v2.json",
                    parameter_path=f"materials.{q_key}.machinability_time_factor",
                    current_value=round(cur_f, 2),
                    proposed_value=new_f,
                    unit="×",
                    sample_count=len(ratios),
                    rationale=(
                        f"Voor materiaal '{q_key}' ({len(ratios)} metingen) is de werkelijke cyclustijd "
                        f"{(med_r - 1.0) * 100.0:+.1f}% t.o.v. geschat."
                    ),
                )
            )

    # 3. Per-machine setup-time calibration (`machines.<cls>.setup_minutes`)
    mach_cfg = rates.get("machines") or {}
    for mcls, setups in sorted(by_machine_setups.items()):
        if len(setups) < MIN_SAMPLES_FOR_PROPOSAL or mcls not in mach_cfg:
            continue
        cur_s = float(mach_cfg[mcls].get("setup_minutes", 30.0))
        med_s = statistics.median(setups)
        if abs(med_s - cur_s) >= max(5.0, cur_s * 0.12):
            new_s = round(_damped(cur_s, med_s, 5.0, 240.0, digits=1))
            if abs(new_s - cur_s) >= 2.0:
                proposals.append(
                    CalibrationProposal(
                        proposal_id=f"cal_quoting_setup_{mcls}",
                        category="quoting_setup",
                        severity="info",
                        title=f"Omsteltijd {mcls} ({cur_s:.0f} → {new_s:.0f} min)",
                        target_kind="quoting_v2",
                        target_id="quoting_rates_v2.json",
                        parameter_path=f"machines.{mcls}.setup_minutes",
                        current_value=round(cur_s, 1),
                        proposed_value=float(new_s),
                        unit="min",
                        sample_count=len(setups),
                        rationale=(
                            f"Gemeten omsteltijd voor {mcls} ({len(setups)} logs) is mediaan {med_s:.1f} min "
                            f"tegenover {cur_s:.0f} min in Calculatie v2."
                        ),
                    )
                )

    return stats, proposals, overall_err_pct


def compute_qc_sop_calibration(
    qc_rows: list[dict[str, Any]],
    job_context: dict[str, tuple[str, dict[str, dict[str, Any]]]],
    recipes: list[SOPRecipe],
) -> tuple[list[QCDriftStat], list[CalibrationProposal], float | None]:
    """Analyze QC dimensional bias & Cpk per material/feature category and propose SOP recipe tunings."""
    if not qc_rows:
        return [], [], None

    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    total_pass = 0
    for row in qc_rows:
        if row.get("status") in ("PASS", "WAIVED"):
            total_pass += 1
        jid = str(row["job_id"])
        mat_grp, feat_map = job_context.get(jid, ("aluminum", {}))
        cat = _classify_feature_category(
            row.get("feature_id"),
            feat_map,
            row.get("nominal_mm"),
            row.get("min_mm"),
            row.get("max_mm"),
        )
        buckets.setdefault((mat_grp, cat), []).append(row)

    overall_pass_rate = round(total_pass / len(qc_rows), 3)
    drift_stats: list[QCDriftStat] = []
    proposals: list[CalibrationProposal] = []

    for (mat_grp, cat), rows in sorted(buckets.items()):
        devs_um = [(float(r["measured_mm"]) - float(r["nominal_mm"])) * 1000.0 for r in rows]
        mean_um = statistics.mean(devs_um)
        std_um = statistics.stdev(devs_um) if len(devs_um) >= 2 else 0.0
        pass_rate = sum(1 for r in rows if r.get("status") in ("PASS", "WAIVED")) / len(rows)

        # Compute pooled Cpk on relative tolerance bands when min/max exist and n >= 3
        cpk: float | None = None
        if len(rows) >= 3 and std_um > 0.5:
            usl_devs = [
                (float(r["max_mm"]) - float(r["nominal_mm"])) * 1000.0
                for r in rows
                if r.get("max_mm") is not None
            ]
            lsl_devs = [
                (float(r["min_mm"]) - float(r["nominal_mm"])) * 1000.0
                for r in rows
                if r.get("min_mm") is not None
            ]
            if usl_devs and lsl_devs:
                usl = statistics.median(usl_devs)
                lsl = statistics.median(lsl_devs)
                cpu = (usl - mean_um) / (3.0 * std_um)
                cpl = (mean_um - lsl) / (3.0 * std_um)
                cpk = round(max(0.0, min(cpu, cpl)), 2)

        drift_stats.append(
            QCDriftStat(
                material_group=mat_grp,
                feature_category=cat,  # type: ignore[arg-type]
                label=_CATEGORY_LABELS.get(cat, cat),
                sample_count=len(rows),
                mean_bias_um=round(mean_um, 1),
                std_um=round(std_um, 1),
                cpk=cpk,
                pass_rate=round(pass_rate, 3),
            )
        )

        # Actionable SOP Recipe proposals (strictly human-approved!)
        if len(rows) < MIN_SAMPLES_FOR_PROPOSAL:
            continue
        recipe = _find_sop_recipe_for_material(recipes, mat_grp)
        if recipe is None:
            continue

        if cat == "outer_contour" and (abs(mean_um) >= 15.0 or (cpk is not None and cpk < 1.33)):
            if not recipe.steps.outer_perimeter_finish.spring_pass:
                proposals.append(
                    CalibrationProposal(
                        proposal_id=f"cal_sop_{recipe.sop_id}_spring_pass",
                        category="sop_finish",
                        severity="high" if (cpk is not None and cpk < 1.0) else "recommended",
                        title=f"SOP {recipe.name}: vrijloopgang (spring pass) inschakelen",
                        target_kind="sop_recipe",
                        target_id=recipe.sop_id,
                        parameter_path="steps.outer_perimeter_finish.spring_pass",
                        current_value=False,
                        proposed_value=True,
                        sample_count=len(rows),
                        rationale=(
                            f"Buitenomtrek in {mat_grp} toont systematische afwijking {mean_um:+.1f} µm "
                            f"(σ={std_um:.1f} µm{f', Cpk={cpk:.2f}' if cpk is not None else ''}) "
                            f"door freesdoorbuiging. Een extra vrijloopgang in Stap 3 stabiliseert de eindmaat."
                        ),
                    )
                )
            elif recipe.steps.outer_perimeter_finish.feed_factor > 0.50:
                cur_ff = recipe.steps.outer_perimeter_finish.feed_factor
                new_ff = round(max(0.45, cur_ff - 0.10), 2)
                proposals.append(
                    CalibrationProposal(
                        proposal_id=f"cal_sop_{recipe.sop_id}_perim_feed",
                        category="sop_finish",
                        severity="recommended",
                        title=f"SOP {recipe.name}: nafreesvoeding Stap 3 verlagen ({cur_ff:.2f} → {new_ff:.2f})",
                        target_kind="sop_recipe",
                        target_id=recipe.sop_id,
                        parameter_path="steps.outer_perimeter_finish.feed_factor",
                        current_value=cur_ff,
                        proposed_value=new_ff,
                        unit="×",
                        sample_count=len(rows),
                        rationale=(
                            f"Ondanks vrijloopgang blijft buitenomtrek {mean_um:+.1f} µm verlopen in {mat_grp}. "
                            f"Lagere nafreesvoeding beperkt snijkracht."
                        ),
                    )
                )

        elif cat == "pocket_wall" and (abs(mean_um) >= 15.0 or (cpk is not None and cpk < 1.33)):
            cur_ff = recipe.steps.pockets_rough_finish.finish_feed_factor
            if cur_ff > 0.45:
                new_ff = round(max(0.45, cur_ff - 0.10), 2)
                proposals.append(
                    CalibrationProposal(
                        proposal_id=f"cal_sop_{recipe.sop_id}_pocket_feed",
                        category="sop_finish",
                        severity="high" if (cpk is not None and cpk < 1.0) else "recommended",
                        title=f"SOP {recipe.name}: kamer-nafreesvoeding Stap 5 ({cur_ff:.2f} → {new_ff:.2f})",
                        target_kind="sop_recipe",
                        target_id=recipe.sop_id,
                        parameter_path="steps.pockets_rough_finish.finish_feed_factor",
                        current_value=cur_ff,
                        proposed_value=new_ff,
                        unit="×",
                        sample_count=len(rows),
                        rationale=(
                            f"Kamer-/sleufwanden in {mat_grp} vertonen gemiddeld {mean_um:+.1f} µm afwijking "
                            f"(n={len(rows)}{f', Cpk={cpk:.2f}' if cpk is not None else ''}). "
                            f"Lagere nafreesvoeding reduceert spiraal-doorbuiging."
                        ),
                    )
                )

        elif cat == "hole_fit" and (abs(mean_um) >= 8.0 or (cpk is not None and cpk < 1.33)):
            cur_ream = recipe.steps.hole_sequence.ream_stock_allowance_mm
            # Oversize reamed holes -> less pre-drill removal; undersize -> slightly more cutting bite
            delta = -0.05 if mean_um > 0 else 0.05
            new_ream = round(max(0.10, min(0.35, cur_ream + delta)), 2)
            if abs(new_ream - cur_ream) >= 0.01:
                proposals.append(
                    CalibrationProposal(
                        proposal_id=f"cal_sop_{recipe.sop_id}_ream_allow",
                        category="sop_ream",
                        severity="high" if (cpk is not None and cpk < 1.0) else "recommended",
                        title=f"SOP {recipe.name}: ruimtoeslag Stap 6 ({cur_ream:.2f} → {new_ream:.2f} mm)",
                        target_kind="sop_recipe",
                        target_id=recipe.sop_id,
                        parameter_path="steps.hole_sequence.ream_stock_allowance_mm",
                        current_value=cur_ream,
                        proposed_value=new_ream,
                        unit="mm",
                        sample_count=len(rows),
                        rationale=(
                            f"Pasboringen in {mat_grp} vallen gemiddeld {mean_um:+.1f} µm t.o.v. nominaal "
                            f"(n={len(rows)}{f', Cpk={cpk:.2f}' if cpk is not None else ''}). "
                            f"Bijstellen van de voorboor-ruimtoeslag optimaliseert de snijdruk van de ruimer."
                        ),
                    )
                )

    return drift_stats, proposals, overall_pass_rate


def _resolve_job_contexts(pipeline: Any, qc_rows: list[dict[str, Any]]) -> dict[str, tuple[str, dict[str, dict[str, Any]]]]:
    ctx: dict[str, tuple[str, dict[str, dict[str, Any]]]] = {}
    seen: set[str] = set()
    for row in qc_rows:
        jid = str(row["job_id"])
        if jid in seen:
            continue
        seen.add(jid)
        v = int(row.get("current_version") or 1)
        mat_grp = "aluminum"
        feat_map: dict[str, dict[str, Any]] = {}
        try:
            sp = pipeline.spec_path(jid, v)
            if sp.is_file():
                data = json.loads(sp.read_text(encoding="utf-8"))
                mat_grp = classify_material_group(str(data.get("material") or ""))
                if mat_grp == "unknown":
                    mat_grp = "aluminum"
                for f in data.get("features") or []:
                    fid = str(f.get("id") or "")
                    if fid:
                        feat_map[fid] = f
        except Exception:  # noqa: BLE001
            pass
        ctx[jid] = (mat_grp, feat_map)
    return ctx


async def build_calibration_dashboard(
    *,
    settings: Settings,
    store: Any,
    pipeline: Any,
    rates_path: Path,
    recipes: list[SOPRecipe],
    days: int = 90,
) -> CalibrationDashboard:
    """Build the full v6.5 closed-loop shopfloor calibration dashboard."""
    rates = load_quoting_rates(rates_path)
    cycle_rows = await store.list_cycle_logs(days=days)
    qc_rows = await store.list_qc_measurements_for_calibration(days=days)
    audit_rows = await store.list_calibration_audits(limit=50)

    cycle_stats, cycle_props, overall_err = compute_cycle_calibration(cycle_rows, rates)
    job_ctx = _resolve_job_contexts(pipeline, qc_rows)
    qc_drift, qc_props, qc_pass = compute_qc_sop_calibration(qc_rows, job_ctx, recipes)

    proposals = [*cycle_props, *qc_props]
    recent_logs = [
        CycleTimeLogRecord(
            id=r["id"],
            job_id=r["job_id"],
            job_filename=r.get("job_filename"),
            cam_task_id=r.get("cam_task_id"),
            setup_index=int(r["setup_index"]),
            machine_class=str(r["machine_class"]),
            material_group=str(r["material_group"]),
            estimated_cycle_sec=float(r["estimated_cycle_sec"]),
            actual_cycle_sec=float(r["actual_cycle_sec"]),
            actual_setup_min=r.get("actual_setup_min"),
            ratio=round(float(r["actual_cycle_sec"]) / max(float(r["estimated_cycle_sec"]), 1e-6), 3),
            error_pct=round(
                ((float(r["actual_cycle_sec"]) / max(float(r["estimated_cycle_sec"]), 1e-6)) - 1.0) * 100.0, 1
            ),
            operator=str(r.get("operator") or "operator"),
            notes=str(r.get("notes") or ""),
            recorded_at=str(r["recorded_at"]),
        )
        for r in cycle_rows[:30]
    ]

    summary = CalibrationSummary(
        days=days,
        cycle_log_count=len(cycle_rows),
        overall_cycle_error_pct=overall_err,
        current_shopfloor_buffer=round(float(rates.get("cam_verified_shopfloor_buffer", 1.15)), 2),
        qc_measurement_count=len(qc_rows),
        overall_qc_pass_rate=qc_pass,
        proposal_count=len(proposals),
        applied_count=len(audit_rows),
    )
    return CalibrationDashboard(
        summary=summary,
        cycle_stats=cycle_stats,
        qc_drift=qc_drift,
        proposals=proposals,
        recent_cycle_logs=recent_logs,
        audit_log=[CalibrationAuditRecord.model_validate(a) for a in audit_rows],
    )


def _get_nested(obj: dict[str, Any], path: str) -> Any:
    cur: Any = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise KeyError(f"Parameterpad '{path}' niet gevonden.")
        cur = cur[part]
    return cur


def _set_nested(obj: dict[str, Any], path: str, value: Any) -> Any:
    parts = path.split(".")
    cur: Any = obj
    for part in parts[:-1]:
        if not isinstance(cur, dict) or part not in cur:
            raise KeyError(f"Parameterpad '{path}' niet gevonden.")
        cur = cur[part]
    leaf = parts[-1]
    if not isinstance(cur, dict) or leaf not in cur:
        raise KeyError(f"Parameterpad '{path}' niet gevonden.")
    old = cur[leaf]
    cur[leaf] = value
    return old


async def apply_calibration_proposal(
    req: CalibrationApplyRequest,
    *,
    settings: Settings,
    store: Any,
    rates_path: Path,
    sops_dir: Path,
    applied_by: str,
) -> CalibrationAuditRecord:
    """Atomically apply an approved calibration change to Quoting v2 or an SOP Recipe and log audit."""
    if req.target_kind == "quoting_v2":
        rates = load_quoting_rates(rates_path)
        old_val = _get_nested(rates, req.parameter_path)
        val = float(req.new_value)
        # Hard safety guardrails on Quoting v2 rates
        if req.parameter_path == "cam_verified_shopfloor_buffer" and not (0.80 <= val <= 2.0):
            raise ValueError("Werkplaatsbuffer moet tussen 0.80 en 2.00 liggen.")
        if req.parameter_path.endswith(".machinability_time_factor") and not (0.3 <= val <= 5.0):
            raise ValueError("Verspaanbaarheidsfactor moet tussen 0.3 en 5.0 liggen.")
        if req.parameter_path.endswith(".setup_minutes") and not (2.0 <= val <= 480.0):
            raise ValueError("Omsteltijd moet tussen 2 en 480 minuten liggen.")
        _set_nested(rates, req.parameter_path, val)
        rates_path.parent.mkdir(parents=True, exist_ok=True)
        rates_path.write_text(json.dumps(rates, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        new_saved: Any = val

    elif req.target_kind == "sop_recipe":
        sop_path = sops_dir / f"{req.target_id}.json"
        if not sop_path.is_file():
            # Search by sop_id inside JSON files in sops_dir
            found = None
            for cand in sorted(sops_dir.glob("*.json")):
                try:
                    if json.loads(cand.read_text(encoding="utf-8")).get("sop_id") == req.target_id:
                        found = cand
                        break
                except Exception:  # noqa: BLE001
                    continue
            if found is None:
                raise FileNotFoundError(f"SOP-recept '{req.target_id}' niet gevonden.")
            sop_path = found

        raw = json.loads(sop_path.read_text(encoding="utf-8"))
        old_val = _set_nested(raw, req.parameter_path, req.new_value)
        # Validate through Pydantic SOPRecipe so out-of-range values are rejected before writing!
        validated = SOPRecipe.model_validate(raw)
        sop_path.write_text(
            json.dumps(validated.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        new_saved = _get_nested(validated.model_dump(mode="json"), req.parameter_path)
    else:
        raise ValueError(f"Onbekend kalibratiedoel: {req.target_kind}")

    audit = await store.add_calibration_audit(
        proposal_id=req.proposal_id,
        target_kind=req.target_kind,
        target_id=req.target_id,
        parameter_path=req.parameter_path,
        old_value=old_val,
        new_value=new_saved,
        sample_count=req.sample_count,
        rationale=req.rationale,
        applied_by=applied_by,
    )
    return CalibrationAuditRecord.model_validate(audit)
