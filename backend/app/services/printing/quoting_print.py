"""Deterministic FDM 3D-printing quoting engine with multi-part plate nesting & CNC vs. Print comparison."""

from __future__ import annotations

import math
from typing import Any

import trimesh

from app.schemas.printing import (
    CncComparisonSummary,
    FilamentProfile,
    PrintQuantityBreak,
    PrintQuoteResult,
    PrintSettings,
    PrinterProfile,
)
from app.services.printing.mesh_io import inspect_mesh_stats, orient_and_ground_mesh
from app.services.printing.slicer_engine import estimate_fdm_metrics

DEFAULT_QTY_BREAKS = (1, 5, 10, 25, 50)
LABOR_RATE_EUR_HR = 45.0
OVERHEAD_FACTOR = 0.15


def parts_per_build_plate(dx_mm: float, dy_mm: float, printer: PrinterProfile, margin_mm: float = 10.0, gap_mm: float = 6.0) -> int:
    """Compute how many copies fit cleanly on one build plate (tries both 0° and 90° Z orientations)."""
    usable_x = max(printer.bed_x_mm - 2.0 * margin_mm, 1.0)
    usable_y = max(printer.bed_y_mm - 2.0 * margin_mm, 1.0)
    if dx_mm <= 0 or dy_mm <= 0:
        return 1

    def count_fit(w: float, h: float) -> int:
        if w > usable_x + 0.05 or h > usable_y + 0.05:
            return 0
        nx = max(1, int(math.floor((usable_x + gap_mm) / (w + gap_mm))))
        ny = max(1, int(math.floor((usable_y + gap_mm) / (h + gap_mm))))
        return nx * ny

    best = max(count_fit(dx_mm, dy_mm), count_fit(dy_mm, dx_mm))
    return max(1, best)


def compute_print_quote(
    job_id: str,
    base_mesh: trimesh.Trimesh,
    printer: PrinterProfile,
    filament: FilamentProfile,
    settings: PrintSettings,
    *,
    last_slice: dict[str, Any] | None = None,
    cnc_quote_v2: dict[str, Any] | None = None,
    quantities: tuple[int, ...] = DEFAULT_QTY_BREAKS,
) -> PrintQuoteResult:
    """Calculate FDM material, printer runtime, setup/post-processing, plate-nested quantity breaks & CNC comparison."""
    oriented = orient_and_ground_mesh(base_mesh, settings.rotation_xyz_deg)
    stats = inspect_mesh_stats(oriented)
    dx, dy, _dz = stats.bbox_mm

    if last_slice and last_slice.get("printer_id") == printer.id and last_slice.get("filament_id") == filament.id:
        tier = last_slice.get("tier", "estimator")
        time_min = float(last_slice.get("estimated_time_min") or 0)
        total_grams = float(last_slice.get("total_grams") or last_slice.get("estimated_grams") or 0)
    else:
        est = estimate_fdm_metrics(oriented, printer, filament, settings)
        tier = "estimator"
        time_min = float(est["estimated_time_min"])
        total_grams = float(est["total_grams"])

    ppp = parts_per_build_plate(dx, dy, printer)
    warmup_min = 4.5
    per_part_extrude_min = max(1.0, time_min - warmup_min)
    support_post_min = 3.0 if settings.supports != "none" else 0.5

    mat_cost_1 = round((total_grams / 1000.0) * filament.cost_eur_kg, 2)
    mach_cost_1 = round((time_min / 60.0) * printer.hourly_rate_eur, 2)
    setup_post_1 = round(((printer.setup_minutes + support_post_min) / 60.0) * LABOR_RATE_EUR_HR, 2)
    subtotal_1 = mat_cost_1 + mach_cost_1 + setup_post_1
    overhead_1 = round(subtotal_1 * OVERHEAD_FACTOR, 2)
    unit_1 = round(subtotal_1 + overhead_1, 2)

    breaks: list[PrintQuantityBreak] = []
    for qty in quantities:
        plates = int(math.ceil(qty / ppp))
        # Warmup happens once per plate, extrusion scales with qty (tiny 2% travel penalty for multi-part plates)
        multi_travel = 1.02 if qty > 1 and ppp > 1 else 1.0
        total_time = round(plates * warmup_min + qty * per_part_extrude_min * multi_travel, 1)
        total_mat = (qty * total_grams / 1000.0) * filament.cost_eur_kg
        total_mach = (total_time / 60.0) * printer.hourly_rate_eur
        # Slicing setup once + 2 min bed clearing per plate + support removal per part
        total_labor = ((printer.setup_minutes + plates * 2.0 + qty * support_post_min) / 60.0) * LABOR_RATE_EUR_HR
        total_cost = round((total_mat + total_mach + total_labor) * (1.0 + OVERHEAD_FACTOR), 2)
        breaks.append(
            PrintQuantityBreak(
                quantity=qty,
                parts_per_plate=ppp,
                plates_needed=plates,
                unit_cost_eur=round(total_cost / qty, 2),
                total_cost_eur=total_cost,
                total_time_min=total_time,
            )
        )

    cnc_comp: CncComparisonSummary | None = None
    if cnc_quote_v2:
        q_breaks = cnc_quote_v2.get("quantity_breaks") or []
        q1 = next((b for b in q_breaks if b.get("quantity") == 1), q_breaks[0] if q_breaks else None)
        q10 = next((b for b in q_breaks if b.get("quantity") == 10), None)
        c1 = float(q1["unit_price_eur"]) if q1 and q1.get("unit_price_eur") is not None else None
        c10 = float(q10["unit_price_eur"]) if q10 and q10.get("unit_price_eur") is not None else None
        savings = round(c1 - unit_1, 2) if c1 is not None else None
        cnc_comp = CncComparisonSummary(
            available=True,
            cnc_machine_label=cnc_quote_v2.get("recommended_machine_label") or cnc_quote_v2.get("machine_label"),
            cnc_material=cnc_quote_v2.get("material"),
            cnc_unit_cost_qty1_eur=c1,
            cnc_unit_cost_qty10_eur=c10,
            savings_qty1_eur=savings,
            note="Vergeleken met opgeslagen CNC-offerte v2 voor hetzelfde onderdeel.",
        )

    return PrintQuoteResult(
        job_id=job_id,
        printer_id=printer.id,
        printer_name=printer.name,
        filament_id=filament.id,
        filament_name=filament.name,
        tier=tier,  # type: ignore[arg-type]
        estimated_time_min=time_min,
        total_grams=total_grams,
        material_cost_eur=mat_cost_1,
        machine_cost_eur=mach_cost_1,
        setup_post_cost_eur=setup_post_1,
        overhead_cost_eur=overhead_1,
        unit_cost_qty1_eur=unit_1,
        parts_per_plate=ppp,
        quantity_breaks=breaks,
        cnc_comparison=cnc_comp,
    )
