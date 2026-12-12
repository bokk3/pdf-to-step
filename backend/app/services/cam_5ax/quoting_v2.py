"""Deterministic Multi-Machine & Multi-Setup Quoting Engine v2 (v4.8).

Computes transparent material, setup, programming, machining, QC, and batch
pricing across mixed processes (e.g. Op 1 Lathe + Op 2 5-Axis Mill).
Automatically prefers CAM-verified Fusion cycle times when available.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from app.schemas.multi_setup_5ax import (
    MultiMachineQuoteRequest,
    MultiMachineQuoteResult,
    QuantityBreakPrice,
    SecondaryProcessCostLine,
    SetupCostLine,
)

# v6.0a deterministic workshop pricing for Layer-0 secondary processes:
# (Dutch label, one-time setup/lot EUR, recurring EUR/part, extra lead hours)
_SECONDARY_PROCESS_RATES: dict[str, tuple[str, float, float, float]] = {
    "surface_grinding": ("Vlakslijpen", 45.0, 14.0, 1.0),
    "cylindrical_grinding": ("Rondslijpen", 55.0, 18.0, 1.5),
    "honing": ("Honen", 35.0, 12.0, 1.0),
    "heat_treatment": ("Warmtebehandeling / Harden (2-staps)", 95.0, 8.0, 24.0),
    "wire_edm": ("Draadvonken (EDM)", 75.0, 28.0, 2.5),
    "anodizing": ("Anodiseren / Oppervlaktebehandeling", 65.0, 4.5, 16.0),
    "engraving": ("Graveren / Markeren", 15.0, 2.5, 0.25),
}

DEFAULT_RATES_PATH = Path(__file__).resolve().parents[4] / "data/quoting_rates_v2.json"
SHIPPED_RATES_PATH = Path(__file__).resolve().parents[2] / "defaults/quoting_rates_v2.json"


def load_quoting_rates(rates_path: Optional[Path] = None) -> dict[str, Any]:
    path = rates_path or DEFAULT_RATES_PATH
    if not path.is_file() and SHIPPED_RATES_PATH.is_file():
        path = SHIPPED_RATES_PATH
    return json.loads(path.read_text(encoding="utf-8"))


def match_material_key(material_name: str, rates: dict[str, Any]) -> str:
    """The rate family of a material name. The most specific (longest) keyword wins: '1.2312 gereedschapsstaal'
    is alloy / tool steel, not plain 'staal'. Unknown names fall back to steel."""
    low = (material_name or "").lower()
    best, best_len = None, 0
    for key, cfg in rates["materials"].items():
        for kw in [key, *cfg.get("keywords", [])]:
            if kw and kw.lower() in low and len(kw) > best_len:
                best, best_len = key, len(kw)
    if best:
        return best
    return "steel" if "steel" in rates["materials"] else next(iter(rates["materials"]))


def calculate_multi_machine_quote(
    req: MultiMachineQuoteRequest,
    rates: Optional[dict[str, Any]] = None,
) -> MultiMachineQuoteResult:
    """Compute full multi-machine cost breakdown and quantity breaks."""
    cfg = rates or load_quoting_rates()
    mat_key = match_material_key(req.material, cfg)
    mat_cfg = cfg["materials"][mat_key]

    # 1. Material weight & raw stock cost
    density = float(mat_cfg["density_kg_dm3"])  # kg per 1000 cm^3
    raw_weight_kg = round((req.raw_stock_volume_cm3 / 1000.0) * density, 3)
    finished_weight_kg = round((req.finished_part_volume_cm3 / 1000.0) * density, 3)
    chip_weight_kg = round(max(0.0, raw_weight_kg - finished_weight_kg), 3)
    material_cost = round(raw_weight_kg * float(mat_cfg["raw_cost_eur_kg"]), 2)

    machinability = float(mat_cfg["machinability_time_factor"])
    prog_rate = float(cfg["programming_rate_eur_hr"])
    qc_rate = float(cfg["qc_rate_eur_hr"])
    qc_min_per_feat = float(cfg["qc_minutes_per_critical_feature"])
    tool_change_sec = float(cfg["tool_change_seconds"])
    cam_buffer = float(cfg["cam_verified_shopfloor_buffer"])
    margin = float(cfg["default_overhead_margin_factor"])
    complexity_mults = cfg["complexity_finish_multiplier"]

    # 2. Per-setup time & cost calculation
    setup_lines: list[SetupCostLine] = []
    all_cam_verified = True
    total_one_time = 0.0
    total_cycle_min = 0.0

    for setup in req.setups:
        m_cfg = cfg["machines"][setup.machine_class.value]
        hourly_rate = float(m_cfg["hourly_rate_eur"])
        setup_min = float(m_cfg["setup_minutes"])
        comp_mult = float(complexity_mults.get(setup.complexity_mode, 1.0))
        prog_min = round(float(m_cfg["programming_minutes_base"]) * comp_mult, 1)
        load_min = float(m_cfg["part_load_unload_minutes"])

        if setup.cam_verified_cycle_sec is not None:
            cycle_min = round((setup.cam_verified_cycle_sec / 60.0) * cam_buffer + load_min, 2)
            src = "cam_verified"
        else:
            all_cam_verified = False
            eff_mrr = float(m_cfg["base_mrr_cm3_min"]) / machinability
            eff_surf = float(m_cfg["surface_finish_cm2_min"]) / (machinability * comp_mult)
            rough_min = setup.removed_volume_cm3 / max(0.5, eff_mrr)
            finish_min = setup.finished_surface_cm2 / max(1.0, eff_surf)
            tc_min = (setup.tool_count * tool_change_sec) / 60.0
            cycle_min = round(rough_min + finish_min + tc_min + load_min, 2)
            src = "mrr_estimated"

        one_time_eur = round((setup_min / 60.0) * hourly_rate + (prog_min / 60.0) * prog_rate, 2)
        recurring_eur = round((cycle_min / 60.0) * hourly_rate, 2)

        total_one_time += one_time_eur
        total_cycle_min += cycle_min

        setup_lines.append(
            SetupCostLine(
                setup_index=setup.setup_index,
                name=setup.name,
                machine_class=setup.machine_class,
                hourly_rate_eur=hourly_rate,
                setup_minutes=setup_min,
                programming_minutes=prog_min,
                cycle_minutes_per_part=cycle_min,
                cycle_time_source=src,
                one_time_cost_eur=one_time_eur,
                recurring_cost_per_part_eur=recurring_eur,
            )
        )

    # 3. QC inspection cost per part + Layer-0 secondary processes (v6.0a)
    qc_minutes = req.critical_qc_features * qc_min_per_feat
    qc_cost_per_part = round((qc_minutes / 60.0) * qc_rate, 2)

    secondary_lines: list[SecondaryProcessCostLine] = []
    sec_one_time = 0.0
    sec_recurring = 0.0
    sec_lead_hours = 0.0
    for idx, pa in enumerate(req.process_attributes or []):
        proc = str(pa.get("process") or "")
        if proc not in _SECONDARY_PROCESS_RATES:
            continue
        lbl, one_t, rec, lead_h = _SECONDARY_PROCESS_RATES[proc]
        details: list[str] = []
        if pa.get("stock_allowance_mm"):
            details.append(f"+{float(pa['stock_allowance_mm']):g} mm overmaat")
        if pa.get("ra_um"):
            details.append(f"Ra {float(pa['ra_um']):g}")
        if pa.get("hardness_hrc"):
            details.append(str(pa["hardness_hrc"]))
        if pa.get("parallelism_mm"):
            details.append(f"// {float(pa['parallelism_mm']):g} mm")
        sec_one_time += one_t
        sec_recurring += rec
        sec_lead_hours += lead_h
        secondary_lines.append(
            SecondaryProcessCostLine(
                id=str(pa.get("id") or f"PROC{idx + 1}"),
                process=proc,
                label=lbl,
                target=str(pa.get("target") or "whole_part"),
                one_time_cost_eur=one_t,
                recurring_cost_per_part_eur=rec,
                lead_hours=lead_h,
                note=" · ".join(details) if details else str(pa.get("note") or ""),
            )
        )

    recurring_machining = sum(s.recurring_cost_per_part_eur for s in setup_lines)
    total_setup_prog_hours = sum((s.setup_minutes + s.programming_minutes) / 60.0 for s in setup_lines)

    # 4. Quantity breaks
    qtys = req.quantity_breaks or [int(q) for q in cfg["quantity_breaks"]]
    q_breaks: list[QuantityBreakPrice] = []
    for qty in sorted(set(qtys)):
        if qty < 1:
            continue
        raw_unit = (
            material_cost
            + recurring_machining
            + sec_recurring
            + qc_cost_per_part
            + ((total_one_time + sec_one_time) / qty)
        )
        unit_price = round(raw_unit * margin, 2)
        total_price = round(unit_price * qty, 2)
        lead_hours = round(total_setup_prog_hours + sec_lead_hours + ((total_cycle_min + qc_minutes) * qty) / 60.0, 2)
        q_breaks.append(
            QuantityBreakPrice(
                quantity=qty,
                unit_price_eur=unit_price,
                total_price_eur=total_price,
                lead_hours_total=lead_hours,
            )
        )

    return MultiMachineQuoteResult(
        job_id=req.job_id,
        material=req.material,
        matched_material_key=mat_key,
        source="cam_verified" if all_cam_verified else "mrr_estimated",
        currency=str(cfg.get("currency", "EUR")),
        raw_weight_kg=raw_weight_kg,
        finished_weight_kg=finished_weight_kg,
        chip_weight_kg=chip_weight_kg,
        material_cost_per_part_eur=material_cost,
        qc_cost_per_part_eur=qc_cost_per_part,
        total_one_time_setup_prog_eur=round(total_one_time + sec_one_time, 2),
        total_cycle_minutes_per_part=round(total_cycle_min, 2),
        secondary_process_cost_per_part_eur=round(sec_recurring, 2),
        setup_lines=setup_lines,
        secondary_processes=secondary_lines,
        quantity_breaks=q_breaks,
    )
