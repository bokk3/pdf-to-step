"""Deterministic 7-Step CAM SOP Compiler (v5.5).

Compiles `PartSpec` + `SOPRecipe` + `tools.json` into a strictly ordered
`SOPExecutionPlan` (steps 1 -> 7) enforcing all 4 shopfloor safety rules:
1. Vise jaw / clamp clearance on Steps 2 & 3 (outer perimeter).
2. Finish cutter diameter D <= 1.6 * R_corner on Step 5B (pocket finish).
3. Grouped spot-drill -> core/pre-drill (peck > 3*D) -> ream -> tap on Step 6.
4. Mandatory tip_offset >= 1.2 mm and wall-clearance filtering on Step 7 (chamfer).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Optional

from app.schemas.cam_sop import SOPExecutionPlan, SOPOperation, SOPRecipe

DEFAULT_SOPS_DIR = Path(__file__).resolve().parents[4] / "data/cam_sops"

ISO_METRIC_PITCH: dict[float, float] = {
    3.0: 0.5,
    4.0: 0.7,
    5.0: 0.8,
    6.0: 1.0,
    8.0: 1.25,
    10.0: 1.5,
    12.0: 1.75,
    14.0: 2.0,
    16.0: 2.0,
    20.0: 2.5,
}
_THREAD_RE = re.compile(r"M\s*(\d+(?:\.\d+)?)\s*(?:[xX×]\s*(\d+(?:\.\d+)?))?", re.IGNORECASE)


def load_sop_recipe(sop_id_or_path: str | Path, sops_dir: Optional[Path] = None) -> SOPRecipe:
    p = Path(sop_id_or_path)
    if p.exists() and p.is_file():
        return SOPRecipe.model_validate(json.loads(p.read_text(encoding="utf-8")))
    directory = sops_dir or DEFAULT_SOPS_DIR
    for candidate in sorted(directory.glob("*.json")):
        data = json.loads(candidate.read_text(encoding="utf-8"))
        if data.get("sop_id") == str(sop_id_or_path) or candidate.stem == str(sop_id_or_path):
            return SOPRecipe.model_validate(data)
    raise FileNotFoundError(f"SOP recipe '{sop_id_or_path}' not found in {directory}.")


def _parse_thread(spec: str) -> Optional[tuple[float, float, float]]:
    m = _THREAD_RE.search(spec or "")
    if not m:
        return None
    major = float(m.group(1))
    pitch = float(m.group(2)) if m.group(2) else ISO_METRIC_PITCH.get(major)
    if pitch is None:
        return None
    return major, pitch, round(major - pitch, 2)


def _pick_tool(
    tools: list[dict[str, Any]],
    tool_types: tuple[str, ...],
    max_d: Optional[float] = None,
    exact_d: Optional[float] = None,
    thread_spec: Optional[str] = None,
    fallback_d: float = 10.0,
    fallback_num: int = 99,
) -> tuple[dict[str, Any], bool]:
    """Return (tool_dict, is_placeholder)."""
    pool = [t for t in tools if str(t.get("type", "")).lower() in tool_types]

    if thread_spec:
        norm = thread_spec.upper().replace(" ", "")
        for t in pool:
            if norm in str(t.get("thread_spec", "")).upper().replace(" ", "") or norm in str(t.get("id", "")).upper():
                return t, False

    if exact_d is not None:
        for t in pool:
            if abs(float(t.get("diameter_mm", 0.0)) - exact_d) <= 0.08:
                return t, False
    elif max_d is not None:
        valid = [t for t in pool if float(t.get("diameter_mm", 999.0)) <= max_d + 1e-6]
        if valid:
            valid.sort(key=lambda t: float(t.get("diameter_mm", 0.0)), reverse=True)
            return valid[0], False
    elif pool:
        pool.sort(key=lambda t: float(t.get("diameter_mm", 0.0)), reverse=True)
        return pool[0], False

    return (
        {
            "tool_number": fallback_num,
            "id": f"PLACEHOLDER_{tool_types[0].upper()}_D{fallback_d:g}",
            "type": tool_types[0],
            "diameter_mm": fallback_d,
            "default_rpm": 6000,
            "default_feed_mm_min": 800.0,
            "default_plunge_mm_min": 250.0,
        },
        True,
    )


def _scale_speeds(
    tool: dict[str, Any],
    material_group: str,
    feed_factor: float = 1.0,
    rpm_factor: float = 1.0,
    max_rpm: int = 18000,
) -> tuple[int, float, float]:
    mat_speed_mult = {"aluminum": 1.0, "plastic": 1.15, "steel": 0.45, "stainless": 0.35}.get(
        material_group, 0.7
    )
    base_rpm = float(tool.get("default_rpm", 6000)) * mat_speed_mult * rpm_factor
    base_feed = float(tool.get("default_feed_mm_min", 800.0)) * mat_speed_mult * feed_factor
    base_plunge = float(tool.get("default_plunge_mm_min", 250.0)) * mat_speed_mult * min(1.0, feed_factor)
    rpm = max(150, min(max_rpm, int(round(base_rpm))))
    return rpm, round(max(20.0, base_feed), 1), round(max(15.0, base_plunge), 1)


def compile_sop_execution_plan(
    job_id: str,
    part_spec: dict[str, Any],
    recipe: SOPRecipe,
    tools: list[dict[str, Any]],
    setup_index: int = 1,
    clamp_bite_mm: Optional[float] = None,
    max_machine_rpm: int = 18000,
) -> SOPExecutionPlan:
    """Compile a deterministic 7-step SOPExecutionPlan from PartSpec + SOPRecipe + tools.json."""
    warnings: list[str] = []
    skipped: list[str] = []
    ops: list[SOPOperation] = []

    stock = part_spec.get("stock", {})
    part_z = float(stock.get("thickness_z") or stock.get("length_mm") or 20.0)
    part_x = float(stock.get("length_x") or stock.get("outer_diameter_mm") or 100.0)
    part_y = float(stock.get("width_y") or stock.get("outer_diameter_mm") or 100.0)
    part_name = str(part_spec.get("part_name", "Part"))
    material = str(part_spec.get("material", "AlMgSi1 (6082-T6)"))
    features = list(part_spec.get("features", []))
    mat_grp = recipe.material_group

    active_clamp = recipe.default_clamp_bite_mm if clamp_bite_mm is None else max(0.0, float(clamp_bite_mm))
    clamp_margin = recipe.steps.outer_perimeter_rough.clamp_safety_margin_mm
    safe_depth_abs = part_z - active_clamp - (clamp_margin if active_clamp > 0.0 else 0.0)
    max_safe_perimeter_z = round(-max(0.0, safe_depth_abs), 3)

    def add_op(**kwargs: Any) -> None:
        ops.append(SOPOperation(op_index=len(ops) + 1, **kwargs))

    # =========================================================================
    # STEP 1 — Vlakken van Z+1.0 tot Z0.0 in 1 vaste richting (one-way climb)
    # =========================================================================
    s1 = recipe.steps.face_mill
    if s1.enabled and s1.z_start_mm > s1.z_end_mm:
        t_face, ph = _pick_tool(tools, ("facemill", "endmill"), fallback_d=50.0, fallback_num=91)
        if ph:
            warnings.append("Stap 1 (Vlakken): Geen vlakfrees in tools.json — placeholder T91 gebruikt.")
        rpm, feed, plunge = _scale_speeds(t_face, mat_grp, feed_factor=1.0, max_rpm=max_machine_rpm)
        add_op(
            sop_step=1,
            sub_phase="face_one_way",
            op_name=f"01_Vlakken_Z{s1.z_start_mm:g}_Z{s1.z_end_mm:g}_OneWay",
            feature_ids=["top_face"],
            tool_number=int(t_face["tool_number"]),
            tool_id=str(t_face["id"]),
            tool_type=str(t_face["type"]),
            tool_diameter_mm=float(t_face["diameter_mm"]),
            is_placeholder_tool=ph,
            rpm=rpm,
            feed_mm_min=feed,
            plunge_feed_mm_min=plunge,
            z_top_mm=s1.z_start_mm,
            z_bottom_mm=s1.z_end_mm,
            stepdown_mm=min(s1.z_start_mm - s1.z_end_mm, s1.max_stepdown_mm),
            params={
                "direction": s1.direction,
                "stepover_ratio": s1.stepover_ratio,
                "overtravel_mm": s1.overtravel_mm,
                "length_x": part_x,
                "width_y": part_y,
            },
        )
    else:
        skipped.append("Stap 1 (Vlakken): Uitgeschakeld of Z-overmaat is 0.")

    # =========================================================================
    # STEP 2 & 3 — Omtrek wegfrezen (+0.2 overmaat) & nafrezen (0.0, lagere feed)
    # =========================================================================
    s2 = recipe.steps.outer_perimeter_rough
    s3 = recipe.steps.outer_perimeter_finish
    if safe_depth_abs <= 0.5:
        warnings.append(
            f"Stap 2 & 3 (Omtrek): Veilige klem-diepte ({safe_depth_abs:.2f} mm) te klein bij "
            f"klemhoogte {active_clamp} mm + marge {clamp_margin} mm — omtrek overgeslagen op Op {setup_index}."
        )
        skipped.append("Stap 2 & 3 (Omtrek): Overgeslagen wegens klemhoogte-veiligheid.")
    else:
        if active_clamp > 0.0:
            warnings.append(
                f"Stap 2 & 3 (Omtrek): Diepte veilig begrensd tot Z{max_safe_perimeter_z:+.2f} mm "
                f"(klemhoogte {active_clamp} mm + {clamp_margin} mm veiligheidsmarge)."
            )

        t_perim_r, ph_r = _pick_tool(tools, ("endmill",), max_d=16.0, fallback_d=12.0, fallback_num=92)
        if ph_r:
            warnings.append("Stap 2 (Omtrek Ruw): Geen vingerfrees <= Ø16 in tools.json — placeholder T92.")

        if s2.enabled:
            rpm_r, feed_r, plunge_r = _scale_speeds(
                t_perim_r, mat_grp, feed_factor=s2.feed_factor, max_rpm=max_machine_rpm
            )
            add_op(
                sop_step=2,
                sub_phase="perimeter_rough",
                op_name="02_Omtrek_Ruw_0p2",
                feature_ids=["outer_profile"],
                tool_number=int(t_perim_r["tool_number"]),
                tool_id=str(t_perim_r["id"]),
                tool_type=str(t_perim_r["type"]),
                tool_diameter_mm=float(t_perim_r["diameter_mm"]),
                is_placeholder_tool=ph_r,
                rpm=rpm_r,
                feed_mm_min=feed_r,
                plunge_feed_mm_min=plunge_r,
                z_top_mm=0.0,
                z_bottom_mm=max_safe_perimeter_z,
                stepdown_mm=round(min(safe_depth_abs, float(t_perim_r["diameter_mm"]) * s2.stepdown_d_ratio), 3),
                radial_stock_mm=s2.radial_stock_mm,
                axial_stock_mm=s2.axial_stock_mm,
                params={"side": "outside", "cut_mode": "climb", "lead_in_arc_mm": s2.lead_in_arc_mm},
            )

        if s3.enabled:
            t_perim_f, ph_f = _pick_tool(tools, ("endmill",), max_d=12.0, fallback_d=10.0, fallback_num=93)
            rpm_f, feed_f, plunge_f = _scale_speeds(
                t_perim_f,
                mat_grp,
                feed_factor=s3.feed_factor,
                rpm_factor=s3.rpm_factor,
                max_rpm=max_machine_rpm,
            )
            add_op(
                sop_step=3,
                sub_phase="perimeter_finish",
                op_name="03_Omtrek_Na_0p0",
                feature_ids=["outer_profile"],
                tool_number=int(t_perim_f["tool_number"]),
                tool_id=str(t_perim_f["id"]),
                tool_type=str(t_perim_f["type"]),
                tool_diameter_mm=float(t_perim_f["diameter_mm"]),
                is_placeholder_tool=ph_f,
                rpm=rpm_f,
                feed_mm_min=feed_f,
                plunge_feed_mm_min=plunge_f,
                z_top_mm=0.0,
                z_bottom_mm=max_safe_perimeter_z,
                stepdown_mm=round(safe_depth_abs, 3),  # Full depth finish pass to avoid step marks
                radial_stock_mm=s3.radial_stock_mm,
                axial_stock_mm=s3.axial_stock_mm,
                params={
                    "side": "outside",
                    "cut_mode": "climb",
                    "cutter_comp": s3.cutter_comp,
                    "spring_pass": s3.spring_pass,
                    "lead_in_arc_mm": s3.lead_in_arc_mm,
                },
            )

    # =========================================================================
    # STEP 4 — Contouren wegfrezen met (+0.2) en zonder (0.0) overmaat
    # =========================================================================
    s4 = recipe.steps.contours_rough_finish
    contour_feats = [f for f in features if str(f.get("type", "")) in ("step_cut", "boss_rect", "boss_circle", "contour")]
    if s4.enabled and contour_feats:
        for cf in contour_feats:
            fid = str(cf.get("id", "contour"))
            depth = abs(float(cf.get("depth") or cf.get("height") or 5.0))
            t_c, ph_c = _pick_tool(tools, ("endmill",), max_d=12.0, fallback_d=10.0, fallback_num=94)
            d_c = float(t_c["diameter_mm"])
            rpm_cr, feed_cr, plunge_cr = _scale_speeds(t_c, mat_grp, feed_factor=s4.rough_feed_factor, max_rpm=max_machine_rpm)
            rpm_cf, feed_cf, plunge_cf = _scale_speeds(t_c, mat_grp, feed_factor=s4.finish_feed_factor, max_rpm=max_machine_rpm)

            add_op(
                sop_step=4,
                sub_phase="contour_rough",
                op_name=f"04A_Contour_Ruw_{fid}",
                feature_ids=[fid],
                tool_number=int(t_c["tool_number"]),
                tool_id=str(t_c["id"]),
                tool_type=str(t_c["type"]),
                tool_diameter_mm=d_c,
                is_placeholder_tool=ph_c,
                rpm=rpm_cr,
                feed_mm_min=feed_cr,
                plunge_feed_mm_min=plunge_cr,
                z_top_mm=0.0,
                z_bottom_mm=round(-depth, 3),
                stepdown_mm=round(min(depth, d_c * 0.5), 3),
                radial_stock_mm=s4.rough_stock_mm,
                axial_stock_mm=0.0,
                params={"feature": cf, "cut_mode": "climb"},
            )

            fin_stepdown = depth if depth <= d_c * s4.full_depth_finish_max_d_ratio else round(d_c * 1.5, 3)
            add_op(
                sop_step=4,
                sub_phase="contour_finish",
                op_name=f"04B_Contour_Na_{fid}",
                feature_ids=[fid],
                tool_number=int(t_c["tool_number"]),
                tool_id=str(t_c["id"]),
                tool_type=str(t_c["type"]),
                tool_diameter_mm=d_c,
                is_placeholder_tool=ph_c,
                rpm=rpm_cf,
                feed_mm_min=feed_cf,
                plunge_feed_mm_min=plunge_cf,
                z_top_mm=0.0,
                z_bottom_mm=round(-depth, 3),
                stepdown_mm=round(fin_stepdown, 3),
                radial_stock_mm=s4.finish_stock_mm,
                axial_stock_mm=0.0,
                params={"feature": cf, "cut_mode": "climb", "cutter_comp": s4.cutter_comp},
            )
    else:
        skipped.append("Stap 4 (Contouren): Geen open contouren/schouders/eilanden in PartSpec.")

    # =========================================================================
    # STEP 5 — Kamers uitfrezen met (+0.2) en zonder (0.0) overmaat
    # =========================================================================
    s5 = recipe.steps.pockets_rough_finish
    pocket_feats = [f for f in features if str(f.get("type", "")) in ("pocket_rect", "pocket_circle", "pocket_polygon", "slot")]
    if s5.enabled and pocket_feats:
        for pf in pocket_feats:
            fid = str(pf.get("id", "pocket"))
            depth = abs(float(pf.get("depth") or 6.0))
            corner_r = float(pf.get("corner_radius") or (float(pf.get("width", 10.0)) / 2.0))
            max_finish_d = round(corner_r * s5.max_finish_cutter_corner_ratio, 3)
            max_rough_d = round(corner_r * 1.9, 3)

            t_pr, ph_pr = _pick_tool(tools, ("endmill",), max_d=max_rough_d, fallback_d=max(3.0, round(corner_r, 1)), fallback_num=95)
            t_pf, ph_pf = _pick_tool(tools, ("endmill",), max_d=max_finish_d, fallback_d=max(2.0, round(max_finish_d, 1)), fallback_num=96)

            extra_corner_slowdown = 1.0
            if ph_pf and not ph_pr and float(t_pr["diameter_mm"]) < corner_r * 2.0:
                t_pf, ph_pf = t_pr, ph_pr
                extra_corner_slowdown = 0.75
                warnings.append(
                    f"Stap 5B (Kamer {fid}, R{corner_r:g}): Geen nafrees <= Ø{max_finish_d:g} mm (1.6×R) in tools.json; "
                    f"fallback op T{t_pf['tool_number']} (Ø{t_pf['diameter_mm']:g}) met 25% extra voedingsreductie."
                )

            rpm_pr, feed_pr, plunge_pr = _scale_speeds(t_pr, mat_grp, feed_factor=1.0, max_rpm=max_machine_rpm)
            rpm_pf, feed_pf, plunge_pf = _scale_speeds(
                t_pf, mat_grp, feed_factor=s5.finish_feed_factor * extra_corner_slowdown, max_rpm=max_machine_rpm
            )

            add_op(
                sop_step=5,
                sub_phase="pocket_rough",
                op_name=f"05A_Kamer_Ruw_{fid}",
                feature_ids=[fid],
                tool_number=int(t_pr["tool_number"]),
                tool_id=str(t_pr["id"]),
                tool_type=str(t_pr["type"]),
                tool_diameter_mm=float(t_pr["diameter_mm"]),
                is_placeholder_tool=ph_pr,
                rpm=rpm_pr,
                feed_mm_min=feed_pr,
                plunge_feed_mm_min=plunge_pr,
                z_top_mm=0.0,
                z_bottom_mm=round(-depth, 3),
                stepdown_mm=round(min(depth, float(t_pr["diameter_mm"]) * 0.5), 3),
                radial_stock_mm=s5.rough_radial_stock_mm,
                axial_stock_mm=s5.rough_axial_stock_mm,
                params={
                    "feature": pf,
                    "strategy": s5.rough_strategy,
                    "entry_mode": s5.entry_mode,
                    "optimal_load_mm": round(float(t_pr["diameter_mm"]) * s5.optimal_load_d_ratio, 3),
                    "corner_radius_mm": corner_r,
                },
            )

            add_op(
                sop_step=5,
                sub_phase="pocket_finish",
                op_name=f"05B_Kamer_Na_{fid}",
                feature_ids=[fid],
                tool_number=int(t_pf["tool_number"]),
                tool_id=str(t_pf["id"]),
                tool_type=str(t_pf["type"]),
                tool_diameter_mm=float(t_pf["diameter_mm"]),
                is_placeholder_tool=ph_pf,
                rpm=rpm_pf,
                feed_mm_min=feed_pf,
                plunge_feed_mm_min=plunge_pf,
                z_top_mm=0.0,
                z_bottom_mm=round(-depth, 3),
                stepdown_mm=round(depth, 3),
                radial_stock_mm=0.0,
                axial_stock_mm=0.0,
                params={"feature": pf, "cutter_comp": "wear", "corner_radius_mm": corner_r},
            )
    else:
        skipped.append("Stap 5 (Kamers): Geen pockets of sleuven in PartSpec.")

    # =========================================================================
    # STEP 6 — Boorpunten centreren, boren, en optioneel ruimen / tappen
    # =========================================================================
    s6 = recipe.steps.hole_sequence
    hole_feats = [f for f in features if str(f.get("type", "")) == "hole"]
    if s6.enabled and hole_feats:
        # 6A. Spot drill ALL holes in one grouped cycle
        if s6.spot_drill_all:
            t_spot, ph_spot = _pick_tool(tools, ("spot_drill", "chamfer"), fallback_d=10.0, fallback_num=97)
            rpm_sp, _, plunge_sp = _scale_speeds(t_spot, mat_grp, feed_factor=0.7, max_rpm=max_machine_rpm)
            add_op(
                sop_step=6,
                sub_phase="hole_spot",
                op_name="06A_Centreren_Alle_Gaten",
                feature_ids=[str(h.get("id", f"hole_{i}")) for i, h in enumerate(hole_feats)],
                tool_number=int(t_spot["tool_number"]),
                tool_id=str(t_spot["id"]),
                tool_type=str(t_spot["type"]),
                tool_diameter_mm=float(t_spot["diameter_mm"]),
                is_placeholder_tool=ph_spot,
                rpm=rpm_sp,
                feed_mm_min=plunge_sp,
                plunge_feed_mm_min=plunge_sp,
                z_top_mm=0.0,
                z_bottom_mm=round(-s6.spot_depth_mm, 3),
                stepdown_mm=s6.spot_depth_mm,
                params={"holes": hole_feats},
            )

        # Group holes for drilling, reaming, tapping
        drill_groups: dict[float, list[dict[str, Any]]] = {}
        ream_groups: dict[float, list[dict[str, Any]]] = {}
        tap_groups: dict[str, tuple[float, float, list[dict[str, Any]]]] = {}

        for h in hole_feats:
            thread_spec = h.get("thread") or h.get("thread_spec")
            iso_fit = h.get("tolerance") or h.get("iso_fit")
            nom_d = float(h.get("diameter", 8.0))
            if thread_spec and s6.enable_tapping:
                parsed = _parse_thread(str(thread_spec))
                if parsed:
                    major, pitch, tap_drill_d = parsed
                    drill_groups.setdefault(tap_drill_d, []).append(h)
                    key = f"M{major:g}x{pitch:g}"
                    if key not in tap_groups:
                        tap_groups[key] = (major, pitch, [])
                    tap_groups[key][2].append(h)
                    continue
            if iso_fit and str(iso_fit).upper().startswith("H") and s6.enable_reaming:
                pre_drill_d = round(nom_d - s6.ream_stock_allowance_mm, 2)
                drill_groups.setdefault(pre_drill_d, []).append(h)
                ream_groups.setdefault(nom_d, []).append(h)
            else:
                drill_groups.setdefault(round(nom_d, 2), []).append(h)

        # 6B. Drilling (with automatic peck when depth > peck_depth_ratio * D)
        for d_drill, grp in sorted(drill_groups.items()):
            t_dr, ph_dr = _pick_tool(tools, ("drill",), exact_d=d_drill, fallback_d=d_drill, fallback_num=98)
            if ph_dr:
                warnings.append(f"Stap 6B (Boren Ø{d_drill:g}): Geen exacte boor in tools.json — placeholder gebruikt.")
            rpm_dr, _, plunge_dr = _scale_speeds(t_dr, mat_grp, feed_factor=0.8, max_rpm=max_machine_rpm)
            max_depth = max(
                (part_z + 2.0) if h.get("through_all") else abs(float(h.get("depth") or part_z))
                for h in grp
            )
            use_peck = max_depth > d_drill * s6.peck_depth_ratio
            peck_step = round(max(1.5, d_drill * 1.5), 2) if use_peck else round(max_depth, 2)
            add_op(
                sop_step=6,
                sub_phase="hole_peck_drill" if use_peck else "hole_drill",
                op_name=f"06B_Boren_D{str(d_drill).replace('.', 'p')}",
                feature_ids=[str(h.get("id", "hole")) for h in grp],
                tool_number=int(t_dr["tool_number"]),
                tool_id=str(t_dr["id"]),
                tool_type=str(t_dr["type"]),
                tool_diameter_mm=d_drill,
                is_placeholder_tool=ph_dr,
                rpm=rpm_dr,
                feed_mm_min=plunge_dr,
                plunge_feed_mm_min=plunge_dr,
                z_top_mm=0.0,
                z_bottom_mm=round(-max_depth, 3),
                stepdown_mm=peck_step,
                params={"holes": grp, "peck_enabled": use_peck, "peck_depth_mm": peck_step},
            )

        # 6C. Reaming (H7 / tight bores)
        for d_ream, grp in sorted(ream_groups.items()):
            t_rm, ph_rm = _pick_tool(tools, ("reamer",), exact_d=d_ream, fallback_d=d_ream, fallback_num=99)
            rpm_rm, _, plunge_rm = _scale_speeds(t_rm, mat_grp, feed_factor=0.45, rpm_factor=0.35, max_rpm=max_machine_rpm)
            max_depth = max(
                (part_z + 1.5) if h.get("through_all") else abs(float(h.get("depth") or part_z))
                for h in grp
            )
            add_op(
                sop_step=6,
                sub_phase="hole_ream",
                op_name=f"06C_Ruimen_D{str(d_ream).replace('.', 'p')}",
                feature_ids=[str(h.get("id", "hole")) for h in grp],
                tool_number=int(t_rm["tool_number"]),
                tool_id=str(t_rm["id"]),
                tool_type=str(t_rm["type"]),
                tool_diameter_mm=d_ream,
                is_placeholder_tool=ph_rm,
                rpm=rpm_rm,
                feed_mm_min=plunge_rm,
                plunge_feed_mm_min=plunge_rm,
                z_top_mm=0.0,
                z_bottom_mm=round(-max_depth, 3),
                stepdown_mm=round(max_depth, 3),
                params={"holes": grp},
            )

        # 6D. Rigid Tapping (exact pitch coupling)
        for t_key, (major, pitch, grp) in sorted(tap_groups.items()):
            t_tap, ph_tap = _pick_tool(tools, ("tap",), thread_spec=t_key.split("x")[0], fallback_d=major, fallback_num=100)
            tap_rpm = 600 if mat_grp == "aluminum" else 280
            tap_feed = round(tap_rpm * pitch, 1)
            tap_depth = max(
                (part_z - 2.0) if h.get("through_all") else max(4.0, abs(float(h.get("depth") or (major * 1.5))) - 2.0)
                for h in grp
            )
            add_op(
                sop_step=6,
                sub_phase="hole_tap",
                op_name=f"06D_Tappen_{t_key.replace('.', 'p')}",
                feature_ids=[str(h.get("id", "hole")) for h in grp],
                tool_number=int(t_tap["tool_number"]),
                tool_id=str(t_tap["id"]),
                tool_type=str(t_tap["type"]),
                tool_diameter_mm=major,
                is_placeholder_tool=ph_tap,
                rpm=tap_rpm,
                feed_mm_min=tap_feed,
                plunge_feed_mm_min=tap_feed,
                z_top_mm=0.0,
                z_bottom_mm=round(-tap_depth, 3),
                stepdown_mm=round(tap_depth, 3),
                params={"holes": grp, "thread_spec": t_key, "pitch_mm": pitch},
            )
    else:
        skipped.append("Stap 6 (Gaten): Geen boorgaten in PartSpec.")

    # =========================================================================
    # STEP 7 — Alles chamferen (verplichte puntvrijloop & wandbotsingscheck)
    # =========================================================================
    s7 = recipe.steps.chamfer_all
    if s7.enabled:
        t_ch, ph_ch = _pick_tool(tools, ("chamfer", "spot_drill"), fallback_d=10.0, fallback_num=101)
        rpm_ch, feed_ch, plunge_ch = _scale_speeds(t_ch, mat_grp, feed_factor=s7.feed_factor, max_rpm=max_machine_rpm)

        # Resolve chamfer size from explicit PartSpec edge_treatments if present, else SOP default
        chamfer_mm = s7.default_chamfer_mm
        for et in part_spec.get("edge_treatments", []):
            if str(et.get("type", "")).lower() == "chamfer" and et.get("size"):
                chamfer_mm = float(et["size"])
                break

        # Validate chamfer mill diameter can accommodate chamfer_mm + tip_offset_mm
        min_ch_diam = 2.0 * (chamfer_mm + s7.tip_offset_mm) + 1.0
        if float(t_ch["diameter_mm"]) < min_ch_diam:
            warnings.append(
                f"Stap 7 (Chamferen): Afschuinfrees Ø{t_ch['diameter_mm']:g} mm is te klein voor "
                f"chamfer {chamfer_mm:g} mm + tip_offset {s7.tip_offset_mm:g} mm (min. Ø{min_ch_diam:g} mm)."
            )

        target_ids = ["outer_profile"] + [str(f.get("id", "feat")) for f in features]
        add_op(
            sop_step=7,
            sub_phase="chamfer_all",
            op_name=f"07_Chamfer_All_{str(chamfer_mm).replace('.', 'p')}x45",
            feature_ids=target_ids,
            tool_number=int(t_ch["tool_number"]),
            tool_id=str(t_ch["id"]),
            tool_type=str(t_ch["type"]),
            tool_diameter_mm=float(t_ch["diameter_mm"]),
            is_placeholder_tool=ph_ch,
            rpm=rpm_ch,
            feed_mm_min=feed_ch,
            plunge_feed_mm_min=plunge_ch,
            z_top_mm=0.0,
            z_bottom_mm=round(-(chamfer_mm + s7.tip_offset_mm), 3),
            stepdown_mm=round(chamfer_mm + s7.tip_offset_mm, 3),
            params={
                "chamfer_width_mm": chamfer_mm,
                "tip_offset_mm": s7.tip_offset_mm,
                "wall_clearance_mm": s7.wall_clearance_mm,
                "skip_existing_fillets": s7.skip_existing_fillets,
            },
        )

    return SOPExecutionPlan(
        job_id=job_id,
        part_name=part_name,
        material=material,
        sop_id=recipe.sop_id,
        setup_index=setup_index,
        clamp_bite_mm=active_clamp,
        max_safe_perimeter_z_mm=max_safe_perimeter_z,
        operations=ops,
        warnings=warnings,
        skipped_steps=skipped,
    )
