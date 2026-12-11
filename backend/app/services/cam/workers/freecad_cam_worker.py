"""Headless FreeCAD 1.1 CAM worker (Tier 2).

CRITICAL INVOCATION RULE (FreeCAD 1.1):
`FreeCADCmd script.py` IMPORTS the script instead of executing `__main__`, so
`if __name__ == "__main__":` silently does nothing and exits 0.
Always invoke from `tier2_freecad_adapter.py` via:

    env["FC_CAM_JOB_JSON"] = "/abs/path/to/job_manifest_in.json"
    FreeCADCmd -c "import sys; sys.path.insert(0, '<workers_dir>'); import freecad_cam_worker; freecad_cam_worker.run_from_env()"

Input manifest JSON schema (`FC_CAM_JOB_JSON`):
{
  "task_id": "...",
  "job_id": "...",
  "setup_index": 1,
  "step_path": "/abs/path/model.step",
  "part_spec": { ... },
  "setup_plan": { ... },
  "tools": [ ... ],
  "toolbits_dir": "/abs/path/data/freecad_toolbits",
  "machine_profile": { "id": "...", "dialect": "heidenhain_klartext|iso_gcode", ... },
  "post_processor": "heidenhain|fanuc|linuxcnc",
  "strategy_preset": "standard|adaptive_rough_finish|surface_3d",
  "out_fcstd_path": "/abs/path/cam_op1_freecad.FCStd",
  "out_nc_path": "/abs/path/cam_op1_freecad.h",
  "out_manifest_path": "/abs/path/job_manifest_out.json"
}
"""

from __future__ import annotations

import json
import math
import os
import traceback
from pathlib import Path
from typing import Any, Optional


def _write_manifest(path: str | Path, payload: dict[str, Any]) -> None:
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def _check_ocl_available() -> bool:
    try:
        import ocl  # type: ignore  # noqa: F401
        return True
    except Exception:
        return False


def _select_top_horizontal_faces(shape: Any, z_tol: float = 0.05) -> list[str]:
    """Return FreeCAD face names (e.g. 'Face6') for highest horizontal top faces."""
    max_z = shape.BoundBox.ZMax
    matched: list[str] = []
    for idx, face in enumerate(shape.Faces, start=1):
        try:
            normal = face.normalAt(0.5, 0.5)
        except Exception:
            continue
        if normal.z > 0.99 and abs(face.BoundBox.ZMax - max_z) <= z_tol:
            matched.append(f"Face{idx}")
    return matched


def _match_pocket_floor_faces(
    shape: Any,
    feature: dict[str, Any],
    top_z: float,
    tol_mm: float = 0.15,
) -> list[str]:
    """Deterministically match STEP horizontal floor faces belonging to a PartSpec pocket."""
    depth = abs(float(feature.get("depth") or 0.0))
    if depth <= 0.0:
        return []
    expected_z = top_z - depth
    cx = float(feature.get("center_x", 0.0))
    cy = float(feature.get("center_y", 0.0))
    half_x = float(feature.get("length_x") or feature.get("diameter") or 20.0) * 0.55
    half_y = float(feature.get("width_y") or feature.get("diameter") or 20.0) * 0.55

    matched: list[str] = []
    for idx, face in enumerate(shape.Faces, start=1):
        try:
            normal = face.normalAt(0.5, 0.5)
        except Exception:
            continue
        if normal.z <= 0.99:
            continue
        if abs(face.BoundBox.ZMax - expected_z) > tol_mm:
            continue
        com = face.CenterOfMass
        if abs(com.x - cx) <= half_x and abs(com.y - cy) <= half_y:
            matched.append(f"Face{idx}")
    return matched


def _match_hole_cylinders(
    shape: Any,
    feature: dict[str, Any],
    part_module: Any,
    tol_mm: float = 0.1,
) -> list[str]:
    """Deterministically match cylindrical faces in the STEP for a PartSpec hole."""
    cx = float(feature.get("center_x", 0.0))
    cy = float(feature.get("center_y", 0.0))
    target_r = float(feature.get("diameter", 0.0)) / 2.0
    if target_r <= 0.0:
        return []

    matched: list[str] = []
    for idx, face in enumerate(shape.Faces, start=1):
        surf = getattr(face, "Surface", None)
        if not isinstance(surf, part_module.Cylinder):
            continue
        axis = surf.Axis
        if abs(axis.z) < 0.99:
            continue
        center = surf.Center
        if (
            abs(surf.Radius - target_r) <= tol_mm
            and math.hypot(center.x - cx, center.y - cy) <= tol_mm
        ):
            matched.append(f"Face{idx}")
    return matched


def _pick_tool_for_kind(
    tools: list[dict[str, Any]],
    tool_type: str,
    max_diameter: Optional[float] = None,
    exact_diameter: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Select the best matching tool from `tools.json` payload."""
    candidates = [t for t in tools if str(t.get("type", "")).lower() == tool_type.lower()]
    if exact_diameter is not None:
        exact = [t for t in candidates if abs(float(t.get("diameter_mm", 0.0)) - exact_diameter) <= 0.05]
        if exact:
            return exact[0]
        return None
    if max_diameter is not None:
        fitting = [t for t in candidates if float(t.get("diameter_mm", 999.0)) <= max_diameter + 1e-6]
        if fitting:
            # Prefer largest valid cutter for rigidity & speed
            fitting.sort(key=lambda t: float(t.get("diameter_mm", 0.0)), reverse=True)
            return fitting[0]
        return None
    return candidates[0] if candidates else None


def _ensure_tool_controller(
    doc: Any,
    job: Any,
    tool_spec: dict[str, Any],
    toolbits_dir: Path,
    tc_cache: dict[Any, Any],
    warnings: list[str],
    *,
    cache_key: Any = None,
    tc_name_override: str | None = None,
) -> Any:
    """Create or reuse a FreeCAD Path ToolController bound to a synced ToolBit.

    In v5.5 ``mode="sop_7step"``, ``cache_key`` distinguishes rough vs. finish
    speed tiers (e.g. ``T02_S9000_F1600`` vs. ``T02_S9450_F1040``) so finishing
    passes genuinely receive reduced ``HorizFeed`` in FreeCAD and NC output.
    """
    t_num = int(tool_spec.get("tool_number", 1))
    key = cache_key if cache_key is not None else t_num
    if key in tc_cache:
        return tc_cache[key]

    from Path.Tool import Bit as PathToolBit  # type: ignore
    from Path.Tool import Controller as PathToolController  # type: ignore

    fctb_path = toolbits_dir / f"T{t_num:02d}.fctb"
    diam_mm = float(tool_spec.get("diameter_mm", 10.0))
    flute_len_mm = float(tool_spec.get("flute_length_mm") or max(15.0, diam_mm * 2.5))
    ttype = str(tool_spec.get("type", "endmill")).lower()
    shape_id_map = {
        "endmill": "endmill",
        "facemill": "endmill",
        "ballend": "ballend",
        "drill": "drill",
        "spot_drill": "drill",
        "spotdrill": "drill",
        "tap": "drill",
        "reamer": "drill",
        "chamfer": "chamfer",
        "countersink": "chamfer",
    }
    shape_id = shape_id_map.get(ttype, "endmill")
    bit_label = f"ToolBit_T{t_num:02d}_{tool_spec.get('id', shape_id)}"

    if hasattr(PathToolBit, "Factory"):
        # FreeCAD 0.22 / 1.0 legacy ToolBit Factory API
        if fctb_path.exists():
            tool_bit = PathToolBit.Factory.CreateFrom(str(fctb_path), name=f"ToolBit_T{t_num:02d}")
        else:
            warnings.append(
                f"ToolBit {fctb_path.name} ontbreekt; fallback op standaard FreeCAD ToolBit voor T{t_num}."
            )
            tool_bit = PathToolBit.Factory.Create(name=f"ToolBit_T{t_num:02d}")
            if hasattr(tool_bit, "Diameter"):
                tool_bit.Diameter = f"{diam_mm} mm"
    else:
        # FreeCAD 1.1+ ToolBit model API (`ToolBit.from_file` / `from_shape_id` + `attach_to_doc`)
        tb = None
        if fctb_path.exists():
            try:
                tb = PathToolBit.ToolBit.from_file(fctb_path)
            except Exception as exc:  # noqa: BLE001
                warnings.append(
                    f"ToolBit {fctb_path.name} fallback op ingebouwde vorm '{shape_id}' ({exc})."
                )
        if tb is None:
            tb = PathToolBit.ToolBit.from_shape_id(shape_id, label=bit_label)
        try:
            tb.set_property("Diameter", f"{diam_mm} mm")
        except Exception:  # noqa: BLE001
            pass
        for len_prop in ("CuttingEdgeHeight", "Length"):
            try:
                tb.set_property(len_prop, f"{flute_len_mm} mm")
            except Exception:  # noqa: BLE001
                pass
        tool_bit = tb.attach_to_doc(doc, label=bit_label)

    tc_name = tc_name_override or f"TC_T{t_num:02d}_{tool_spec.get('id', 'tool')}"
    tc = PathToolController.Create(
        name=tc_name,
        tool=tool_bit,
        toolNumber=t_num,
        assignViewProvider=False,
    )
    tc.SpindleSpeed = float(tool_spec.get("default_rpm", 6000))
    tc.HorizFeed = f"{float(tool_spec.get('default_feed_mm_min', 800))} mm/min"
    tc.VertFeed = f"{float(tool_spec.get('default_plunge_mm_min', 250))} mm/min"
    job.Tools.addObject(tc)
    doc.recompute()
    tc_cache[key] = tc
    return tc


def _has_motion_blocks(nc_text: str) -> bool:
    """Return True if an exported NC file contains actual cutting/positioning blocks."""
    for raw in nc_text.splitlines():
        s = raw.strip().upper()
        if any(tok in s for tok in ("TOOL CALL", " L X", " L Y", " L Z", " C X", "G0 ", "G1 ", "G00 ", "G01 ")):
            return True
    return False


def _export_heidenhain_klartext_from_job(
    job: Any,
    postlist: list[Any],
    part_name: str,
    custom_raw_blocks: dict[str, list[str]] | None = None,
) -> str:
    """Deterministic FreeCAD Path -> Heidenhain Klartext (.h) exporter.

    Used as an automatic safeguard when upstream FreeCAD 1.1 `heidenhain_post.py`
    emits 0 motion blocks due to its `SOLVE_COMPENSATION_ACTIVE` loop-skip bug,
    and preserves verbatim v5.5 `Path.Op.Custom` rigid-tapping blocks (`CYCL DEF 207`).
    """
    from PathScripts import PathUtils  # type: ignore

    pgm = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in (part_name or "FC_CAM").upper())[:24] or "FC_CAM"
    raw_lines: list[str] = [f"BEGIN PGM {pgm} MM"]
    custom_map = custom_raw_blocks or {}

    # Stock BLK FORM from FreeCAD Job.Stock bounding box
    try:
        bb = job.Stock.Shape.BoundBox
        raw_lines.append(f"BLK FORM 0.1 Z X{bb.XMin:+.3f} Y{bb.YMin:+.3f} Z{bb.ZMin:+.3f}")
        raw_lines.append(f"BLK FORM 0.2 X{bb.XMax:+.3f} Y{bb.YMax:+.3f} Z{bb.ZMax:+.3f}")
    except Exception:  # noqa: BLE001
        pass

    cur_x, cur_y, cur_z = 0.0, 0.0, 50.0
    spindle_on = False

    for obj in postlist:
        proxy_name = type(getattr(obj, "Proxy", None)).__name__
        if "ToolController" in proxy_name:
            if spindle_on:
                raw_lines.append("M5")
                spindle_on = False
            t_num = int(getattr(obj, "ToolNumber", 1))
            rpm = int(round(float(getattr(obj, "SpindleSpeed", 6000))))
            label = str(getattr(obj, "Label", f"T{t_num}"))
            raw_lines.append(f"TOOL CALL {t_num} Z S{rpm} ; {label}")
            raw_lines.append("L Z+100.000 R0 FMAX M91")
            continue

        # Verbatim v5.5 Path.Op.Custom block (e.g. CYCL DEF 207 rigid tapping)
        obj_key = str(getattr(obj, "Name", ""))
        if obj_key in custom_map:
            if spindle_on:
                raw_lines.append("M5")
                spindle_on = False
            raw_lines.append(f"; --- {getattr(obj, 'Label', obj_key)} ---")
            raw_lines.extend(custom_map[obj_key])
            continue

        if not hasattr(obj, "Path"):
            continue

        op_label = str(getattr(obj, "Label", "OP"))
        raw_lines.append(f"; --- {op_label} ---")
        try:
            commands = PathUtils.getPathWithPlacement(obj).Commands
        except Exception:  # noqa: BLE001
            commands = getattr(obj.Path, "Commands", [])

        for cmd in commands:
            name = str(cmd.Name).upper().strip()
            p = dict(cmd.Parameters)

            if name in ("G0", "G00"):
                coords: list[str] = []
                if "X" in p:
                    cur_x = float(p["X"])
                    coords.append(f"X{cur_x:+.3f}")
                if "Y" in p:
                    cur_y = float(p["Y"])
                    coords.append(f"Y{cur_y:+.3f}")
                if "Z" in p:
                    cur_z = float(p["Z"])
                    coords.append(f"Z{cur_z:+.3f}")
                if coords:
                    m_suffix = ""
                    if not spindle_on:
                        m_suffix = " M3"
                        spindle_on = True
                    raw_lines.append(f"L {' '.join(coords)} R0 FMAX{m_suffix}")
            elif name in ("G1", "G01"):
                coords = []
                if "X" in p:
                    cur_x = float(p["X"])
                    coords.append(f"X{cur_x:+.3f}")
                if "Y" in p:
                    cur_y = float(p["Y"])
                    coords.append(f"Y{cur_y:+.3f}")
                if "Z" in p:
                    cur_z = float(p["Z"])
                    coords.append(f"Z{cur_z:+.3f}")
                if coords:
                    # FreeCAD stores internal Path feedrates in mm/s -> convert to mm/min
                    f_mm_min = max(10, int(round(float(p.get("F", 10.0)) * 60.0))) if "F" in p else None
                    f_part = f" F{f_mm_min}" if f_mm_min is not None else ""
                    raw_lines.append(f"L {' '.join(coords)} R0{f_part}")
            elif name in ("G2", "G02", "G3", "G03"):
                cx = cur_x + float(p.get("I", 0.0))
                cy = cur_y + float(p.get("J", 0.0))
                if "X" in p:
                    cur_x = float(p["X"])
                if "Y" in p:
                    cur_y = float(p["Y"])
                dr = "DR-" if name in ("G2", "G02") else "DR+"
                f_mm_min = max(10, int(round(float(p.get("F", 10.0)) * 60.0))) if "F" in p else None
                f_part = f" F{f_mm_min}" if f_mm_min is not None else ""
                raw_lines.append(f"CC X{cx:+.3f} Y{cy:+.3f}")
                raw_lines.append(f"C X{cur_x:+.3f} Y{cur_y:+.3f} {dr} R0{f_part}")
            elif name in ("G81", "G82", "G83"):
                if "X" in p:
                    cur_x = float(p["X"])
                if "Y" in p:
                    cur_y = float(p["Y"])
                z_bot = float(p.get("Z", cur_z - 5.0))
                r_safe = float(p.get("R", 2.0))
                q_peck = float(p.get("Q", max(2.0, abs(r_safe - z_bot))))
                f_mm_min = max(20, int(round(float(p.get("F", 3.0)) * 60.0)))
                raw_lines.append("CYCL DEF 200 DRILLING ~")
                raw_lines.append("    Q200=+2.000 ;SET-UP CLEARANCE ~")
                raw_lines.append(f"    Q201={-(abs(r_safe - z_bot)):+.3f} ;DEPTH ~")
                raw_lines.append(f"    Q206={f_mm_min} ;FEED RATE FOR PLUNGING ~")
                raw_lines.append(f"    Q202={q_peck:+.3f} ;PLUNGING DEPTH ~")
                raw_lines.append("    Q210=+0.000 ;DWELL TIME AT TOP ~")
                raw_lines.append(f"    Q203={r_safe:+.3f} ;SURFACE COORDINATE ~")
                raw_lines.append("    Q204=+50.000 ;2ND SET-UP CLEARANCE ~")
                raw_lines.append("    Q211=+0.000 ;DWELL TIME AT DEPTH")
                raw_lines.append(f"L X{cur_x:+.3f} Y{cur_y:+.3f} R0 FMAX M99")

    if spindle_on:
        raw_lines.append("M5")
    raw_lines.append("L Z+100.000 R0 FMAX M91")
    raw_lines.append("M30")
    raw_lines.append(f"END PGM {pgm} MM")

    # Apply strict Heidenhain block numbering (continuation lines after `~` get NO block number)
    numbered: list[str] = []
    blk = 0
    prev_ended_tilde = False
    for ln in raw_lines:
        if prev_ended_tilde:
            numbered.append(ln)
        else:
            numbered.append(f"{blk} {ln}")
            blk += 1
        prev_ended_tilde = ln.rstrip().endswith("~")
    return "\n".join(numbered) + "\n"


def _select_top_chamfer_edges(
    shape: Any,
    top_z: float,
    *,
    wall_clearance_mm: float = 0.5,
    skip_fillets: bool = True,
    z_tol: float = 0.12,
) -> list[str]:
    """Select accessible top edges for Step 7 (`Path.Op.Deburr`) while skipping fillets & tight walls."""
    matched: list[str] = []
    # Find faces protruding above top_z (e.g. bosses) for wall-clearance check
    higher_bboxes = [
        f.BoundBox for f in shape.Faces if float(f.BoundBox.ZMax) > top_z + 0.5
    ]
    for idx, edge in enumerate(shape.Edges, start=1):
        bb = edge.BoundBox
        if abs(float(bb.ZMin) - top_z) > z_tol or abs(float(bb.ZMax) - top_z) > z_tol:
            continue
        if skip_fillets:
            # Skip tiny fillet blend edges (< 1.0 mm)
            if float(getattr(edge, "Length", 0.0)) < 1.0:
                continue
        if higher_bboxes:
            cx = (float(bb.XMin) + float(bb.XMax)) * 0.5
            cy = (float(bb.YMin) + float(bb.YMax)) * 0.5
            too_close = any(
                (hb.XMin - wall_clearance_mm <= cx <= hb.XMax + wall_clearance_mm)
                and (hb.YMin - wall_clearance_mm <= cy <= hb.YMax + wall_clearance_mm)
                for hb in higher_bboxes
            )
            if too_close:
                continue
        matched.append(f"Edge{idx}")
    return matched


def _set_if_exists(obj: Any, names: tuple[str, ...], value: Any) -> None:
    for n in names:
        if hasattr(obj, n):
            try:
                setattr(obj, n, value)
                return
            except Exception:  # noqa: BLE001
                continue


def _execute_sop_7step_operations(
    *,
    doc: Any,
    job: Any,
    model_proxy: Any,
    shape: Any,
    part_spec: dict[str, Any],
    sop_ops: list[dict[str, Any]],
    toolbits_dir: Path,
    tc_cache: dict[Any, Any],
    tools_used: list[dict[str, Any]],
    warnings: list[str],
    custom_raw_blocks: dict[str, list[str]],
    part_module: Any,
) -> None:
    """Execute the exact 7-step SOP operation list from `freecad_sop_translator.py` (SPEC_V5_5 §4.1)."""
    from Path.Op import Adaptive as PathAdaptive  # type: ignore
    from Path.Op import Custom as PathCustom  # type: ignore
    from Path.Op import Deburr as PathDeburr  # type: ignore
    from Path.Op import Drilling as PathDrilling  # type: ignore
    from Path.Op import MillFace as PathMillFace  # type: ignore
    from Path.Op import PocketShape as PathPocketShape  # type: ignore
    from Path.Op import Profile as PathProfile  # type: ignore

    top_z = float(shape.BoundBox.ZMax)
    feat_by_id = {str(f.get("id", "")): f for f in (part_spec.get("features") or [])}

    def _tc_for_sop_op(op_spec: dict[str, Any]) -> Any:
        tc_cfg = op_spec.get("tool_controller") or {}
        t_num = int(tc_cfg.get("tool_number", 1))
        tc_key = str(tc_cfg.get("key") or f"T{t_num:02d}")
        sub_phase = str(op_spec.get("sub_phase", ""))
        ttype = (
            "facemill"
            if sub_phase == "face_one_way"
            else "chamfer"
            if sub_phase == "chamfer_all"
            else "drill"
            if sub_phase.startswith("hole_")
            else "endmill"
        )
        t_spec = {
            "tool_number": t_num,
            "id": tc_cfg.get("tool_id") or f"T{t_num:02d}",
            "type": ttype,
            "diameter_mm": float(tc_cfg.get("diameter_mm", 10.0)),
            "default_rpm": float(tc_cfg.get("rpm", 6000)),
            "default_feed_mm_min": float(tc_cfg.get("horiz_feed_mm_min", 800)),
            "default_plunge_mm_min": float(tc_cfg.get("vert_feed_mm_min", 250)),
        }
        tc = _ensure_tool_controller(
            doc,
            job,
            t_spec,
            toolbits_dir,
            tc_cache,
            warnings,
            cache_key=tc_key,
            tc_name_override=f"TC_{tc_key}",
        )
        if not any(u["tool_number"] == t_num and u.get("tc_key") == tc_key for u in tools_used):
            tools_used.append(
                {
                    "tool_number": t_num,
                    "tc_key": tc_key,
                    "id": t_spec["id"],
                    "diameter_mm": t_spec["diameter_mm"],
                    "type": ttype,
                    "rpm": int(t_spec["default_rpm"]),
                    "feed_mm_min": float(t_spec["default_feed_mm_min"]),
                }
            )
        return tc

    for sop_op in sop_ops:
        fc_type = str(sop_op.get("fc_op_type", ""))
        op_name = str(sop_op.get("op_name", f"SOP_{sop_op.get('op_index', 1)}"))
        props = sop_op.get("properties") or {}
        sub_phase = str(sop_op.get("sub_phase", ""))
        fids = [str(fid) for fid in (sop_op.get("feature_ids") or [])]

        # Shift SOP depths relative to actual STEP top_z (datum Z=0 -> top_z)
        z_start = top_z + float(sop_op.get("start_depth_mm", 0.0))
        z_final = top_z + float(sop_op.get("final_depth_mm", -5.0))
        step_down = max(0.2, float(sop_op.get("step_down_mm", 2.0)))

        if fc_type == "Path.Op.Custom":
            gcode_lines = [str(ln) for ln in (props.get("CustomGCodeLines") or [])]
            op_cust = PathCustom.Create(op_name, parentJob=job)
            op_cust.Label = op_name
            op_cust.ToolController = _tc_for_sop_op(sop_op)
            try:
                op_cust.Gcode = gcode_lines
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"Custom tap G-code voor {op_name} opgeslagen via side-channel ({exc}).")
            custom_raw_blocks[op_cust.Name] = gcode_lines
            continue

        tc = _tc_for_sop_op(sop_op)

        if fc_type == "Path.Op.MillFace":
            top_faces = _select_top_horizontal_faces(shape)
            op_face = PathMillFace.Create(op_name, parentJob=job)
            op_face.Label = op_name
            op_face.ToolController = tc
            if top_faces:
                op_face.Base = [(model_proxy, top_faces)]
            op_face.StartDepth = z_start
            op_face.FinalDepth = z_final
            op_face.StepDown = min(max(0.2, z_start - z_final), step_down)
            _set_if_exists(op_face, ("BoundaryShape",), str(props.get("BoundaryShape", "Boundbox")))
            _set_if_exists(op_face, ("CutMode",), str(props.get("CutMode", "Climb")))
            _set_if_exists(op_face, ("Pattern",), str(props.get("Pattern", "Line")))
            _set_if_exists(op_face, ("StepOver",), int(props.get("StepOver", 70)))
            _set_if_exists(op_face, ("PassExtension",), float(props.get("PassExtension", 5.0)))

        elif fc_type == "Path.Op.Profile":
            op_prof = PathProfile.Create(op_name, parentJob=job)
            op_prof.Label = op_name
            op_prof.ToolController = tc
            _set_if_exists(op_prof, ("Side",), str(props.get("Side", "Outside")))
            _set_if_exists(op_prof, ("Direction",), str(props.get("Direction", "CW")))
            _set_if_exists(op_prof, ("OffsetExtra", "ExtraOffset"), float(props.get("ExtraOffset", 0.0)))
            _set_if_exists(op_prof, ("UseComp",), bool(props.get("UseComp", False)))
            op_prof.StartDepth = z_start
            op_prof.FinalDepth = z_final
            op_prof.StepDown = step_down

        elif fc_type in ("Path.Op.Adaptive", "Path.Op.PocketShape"):
            floor_faces: list[str] = []
            for fid in fids:
                feat = feat_by_id.get(fid)
                if feat:
                    floor_faces.extend(_match_pocket_floor_faces(shape, feat, top_z=top_z))
            if not floor_faces:
                warnings.append(f"SOP {op_name}: geen kamerbodemvlak gematcht in STEP; overgeslagen.")
                continue
            if fc_type == "Path.Op.Adaptive":
                op_p = PathAdaptive.Create(op_name, parentJob=job)
                _set_if_exists(op_p, ("StockToLeave",), float(props.get("StockToLeave", 0.2)))
                _set_if_exists(op_p, ("StepOver",), int(props.get("StepOver", 22)))
            else:
                op_p = PathPocketShape.Create(op_name, parentJob=job)
                _set_if_exists(op_p, ("OffsetExtra", "ExtraOffset"), float(props.get("ExtraOffset", 0.0)))
                _set_if_exists(op_p, ("UseComp",), bool(props.get("UseComp", False)))
            op_p.Label = op_name
            op_p.ToolController = tc
            op_p.Base = [(model_proxy, sorted(set(floor_faces)))]
            op_p.StartDepth = z_start
            op_p.FinalDepth = z_final
            op_p.StepDown = step_down

        elif fc_type == "Path.Op.Drilling":
            cyl_faces: list[str] = []
            for fid in fids:
                feat = feat_by_id.get(fid)
                if feat:
                    cyl_faces.extend(_match_hole_cylinders(shape, feat, part_module))
            if not cyl_faces:
                warnings.append(f"SOP {op_name}: geen cilindrische gaten gematcht in STEP; overgeslagen.")
                continue
            op_dr = PathDrilling.Create(op_name, parentJob=job)
            op_dr.Label = op_name
            op_dr.ToolController = tc
            op_dr.Base = [(model_proxy, sorted(set(cyl_faces)))]
            op_dr.StartDepth = z_start
            op_dr.FinalDepth = z_final
            _set_if_exists(op_dr, ("AddTipLength",), bool(props.get("AddTipLength", False)))
            if bool(props.get("PeckEnabled", False)):
                _set_if_exists(op_dr, ("PeckEnabled",), True)
                _set_if_exists(op_dr, ("PeckDepth",), float(props.get("PeckDepth", step_down)))

        elif fc_type == "Path.Op.Deburr":
            edges = _select_top_chamfer_edges(
                shape,
                top_z,
                wall_clearance_mm=float(props.get("WallClearanceMm", 0.5)),
                skip_fillets=bool(props.get("SkipFillets", True)),
            )
            op_deb = PathDeburr.Create(op_name, parentJob=job)
            op_deb.Label = op_name
            op_deb.ToolController = tc
            if edges:
                op_deb.Base = [(model_proxy, edges)]
            _set_if_exists(op_deb, ("Width", "W"), float(props.get("Width", 0.4)))
            _set_if_exists(op_deb, ("ExtraDepth", "h"), float(props.get("ExtraDepth", 1.5)))
        else:
            warnings.append(f"SOP {op_name}: onbekend FreeCAD operatietype '{fc_type}' overgeslagen.")


def execute_job(manifest: dict[str, Any]) -> dict[str, Any]:
    """Execute a complete FreeCAD 1.1 headless CAM job from a parsed manifest dict."""
    import FreeCAD  # type: ignore
    import Part  # type: ignore
    from Path.Main import Job as PathJob  # type: ignore
    from Path.Main import Stock as PathStock  # type: ignore
    from Path.Op import Adaptive as PathAdaptive  # type: ignore
    from Path.Op import Drilling as PathDrilling  # type: ignore
    from Path.Op import MillFace as PathMillFace  # type: ignore
    from Path.Op import PocketShape as PathPocketShape  # type: ignore
    from Path.Op import Profile as PathProfile  # type: ignore
    from Path.Post import Processor as PathPostProcessor  # type: ignore
    from PathScripts import PathUtils as _PathUtils  # type: ignore

    # Headless FreeCAD 1.1.4 safeguard: `PathUtils.findToolController` raises UnboundLocalError
    # when `len(controllers) > 1` and `UserInput is None` (no GUI). Fall back to first controller.
    if not getattr(_PathUtils.findToolController, "_pdf_to_step_patched", False):
        _orig_find_tc = _PathUtils.findToolController

        def _headless_find_tc(obj: Any, proxy: Any = None, name: Any = None) -> Any:
            try:
                return _orig_find_tc(obj, proxy, name)
            except UnboundLocalError:
                ctrls = _PathUtils.getToolControllers(obj, proxy)
                return ctrls[0] if ctrls else None

        _headless_find_tc._pdf_to_step_patched = True  # type: ignore[attr-defined]
        _PathUtils.findToolController = _headless_find_tc

    warnings: list[str] = list(manifest.get("warnings") or [])
    tools_used: list[dict[str, Any]] = []
    tc_cache: dict[Any, Any] = {}
    custom_raw_blocks: dict[str, list[str]] = {}

    step_path = Path(manifest["step_path"])
    if not step_path.exists():
        raise FileNotFoundError(f"STEP input not found: {step_path}")

    part_spec = manifest.get("part_spec", {})
    setup_plan = manifest.get("setup_plan", {})
    tools = manifest.get("tools", [])
    toolbits_dir = Path(manifest.get("toolbits_dir", "data/freecad_toolbits"))
    strategy_preset = manifest.get("strategy_preset", "standard")
    post_name = manifest.get("post_processor", "fanuc")
    out_fcstd = Path(manifest["out_fcstd_path"])
    out_nc = Path(manifest["out_nc_path"])
    out_fcstd.parent.mkdir(parents=True, exist_ok=True)
    out_nc.parent.mkdir(parents=True, exist_ok=True)

    doc = FreeCAD.newDocument("PdfToStepCam")
    try:
        Part.insert(str(step_path), doc.Name)
        doc.recompute()

        solid_objs = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Faces]
        if not solid_objs:
            raise RuntimeError("Geen geldige B-Rep solid gevonden in geimporteerde STEP.")
        model_obj = solid_objs[0]
        shape = model_obj.Shape
        top_z = float(shape.BoundBox.ZMax)

        # Create CAM Job
        job = PathJob.Create("CamJob", [model_obj], None)
        job.PostProcessor = post_name
        job.PostProcessorOutputFile = str(out_nc)
        if not (getattr(job, "PostProcessorArgs", None) or "").strip():
            job.PostProcessorArgs = "--no-show-editor --no-warns" if post_name == "heidenhain" else "--no-show-editor"

        # Configure Stock from SetupPlan over-allowances (defaults: +2mm XY, +1mm Z top)
        stock_cfg = setup_plan.get("stock_allowance_mm", {})
        ext_x = float(stock_cfg.get("x_each_side", 1.0))
        ext_y = float(stock_cfg.get("y_each_side", 1.0))
        ext_z_pos = float(stock_cfg.get("z_top", 1.0))
        ext_z_neg = float(stock_cfg.get("z_bottom", 2.0))
        job.Stock = PathStock.CreateFromBase(
            job,
            neg=FreeCAD.Vector(ext_x, ext_y, ext_z_neg),
            pos=FreeCAD.Vector(ext_x, ext_y, ext_z_pos),
        )

        model_proxy = job.Model.Group[0]
        doc.recompute()

        def register_tool(t: dict[str, Any]) -> Any:
            tc = _ensure_tool_controller(doc, job, t, toolbits_dir, tc_cache, warnings)
            if not any(u["tool_number"] == t["tool_number"] for u in tools_used):
                tools_used.append(
                    {
                        "tool_number": t["tool_number"],
                        "id": t.get("id"),
                        "diameter_mm": t.get("diameter_mm"),
                        "type": t.get("type"),
                    }
                )
            return tc

        # Branch: v5.5 Standardized 7-Step CAM SOP vs. v3.5 generic operation loop
        if manifest.get("mode") == "sop_7step" and isinstance(manifest.get("sop_operations"), list):
            _execute_sop_7step_operations(
                doc=doc,
                job=job,
                model_proxy=model_proxy,
                shape=shape,
                part_spec=part_spec,
                sop_ops=manifest["sop_operations"],
                toolbits_dir=toolbits_dir,
                tc_cache=tc_cache,
                tools_used=tools_used,
                warnings=warnings,
                custom_raw_blocks=custom_raw_blocks,
                part_module=Part,
            )
        else:
            # 1. Face milling if top Z allowance > 0
            if ext_z_pos > 0.01:
                face_tool = _pick_tool_for_kind(tools, "facemill") or _pick_tool_for_kind(tools, "endmill")
                top_faces = _select_top_horizontal_faces(shape)
                if face_tool and top_faces:
                    op_face = PathMillFace.Create("Op_MillFace", parentJob=job)
                    op_face.ToolController = register_tool(face_tool)
                    op_face.Base = [(model_proxy, top_faces)]
                    op_face.StartDepth = top_z + ext_z_pos
                    op_face.FinalDepth = top_z
                    op_face.StepDown = min(ext_z_pos, 1.5)
                    op_face.BoundaryShape = "Boundbox"
                    op_face.CutMode = "Climb"
                elif not face_tool:
                    warnings.append("Geen vlakfrees of vingerfrees in tools.json voor vlakfrezen.")

            # 2. Pockets (Adaptive roughing or PocketShape + finish profile)
            features = part_spec.get("features", [])
            for feat in features:
                ftype = str(feat.get("type", ""))
                if ftype in ("pocket_rect", "pocket_circle", "pocket_polygon"):
                    floor_faces = _match_pocket_floor_faces(shape, feat, top_z=top_z)
                    if not floor_faces:
                        warnings.append(f"Geen bodemvlak gematcht in STEP voor pocket '{feat.get('id')}'.")
                        continue
                    corner_r = float(feat.get("corner_radius") or 5.0)
                    max_d = max(2.0, corner_r * 1.8)
                    mill_tool = _pick_tool_for_kind(tools, "endmill", max_diameter=max_d)
                    if not mill_tool:
                        warnings.append(
                            f"Geen passende frees (D <= {max_d:.1f} mm) voor pocket '{feat.get('id')}'."
                        )
                        continue
                    tc = register_tool(mill_tool)
                    depth = abs(float(feat.get("depth", 5.0)))

                    if strategy_preset == "adaptive_rough_finish":
                        op_rough = PathAdaptive.Create(f"Op_Adaptive_{feat.get('id')}", parentJob=job)
                        op_rough.ToolController = tc
                        op_rough.Base = [(model_proxy, floor_faces)]
                        op_rough.StartDepth = top_z
                        op_rough.FinalDepth = top_z - depth
                        op_rough.StepDown = min(depth, float(mill_tool.get("diameter_mm", 8.0)) * 0.5)
                        op_rough.StockToLeave = 0.2

                        op_fin = PathPocketShape.Create(f"Op_Finish_{feat.get('id')}", parentJob=job)
                        op_fin.ToolController = tc
                        op_fin.Base = [(model_proxy, floor_faces)]
                        op_fin.StartDepth = top_z
                        op_fin.FinalDepth = top_z - depth
                        op_fin.StepDown = depth
                    else:
                        op_pkt = PathPocketShape.Create(f"Op_Pocket_{feat.get('id')}", parentJob=job)
                        op_pkt.ToolController = tc
                        op_pkt.Base = [(model_proxy, floor_faces)]
                        op_pkt.StartDepth = top_z
                        op_pkt.FinalDepth = top_z - depth
                        op_pkt.StepDown = min(depth, float(mill_tool.get("diameter_mm", 8.0)) * 0.4)

            # 3. Outer Contour Profile
            contour_tool = _pick_tool_for_kind(tools, "endmill", max_diameter=16.0)
            if contour_tool:
                op_prof = PathProfile.Create("Op_OuterProfile", parentJob=job)
                op_prof.ToolController = register_tool(contour_tool)
                op_prof.Side = "Outside"
                op_prof.Direction = "CW"
                op_prof.StartDepth = top_z
                op_prof.FinalDepth = float(shape.BoundBox.ZMin)
                op_prof.StepDown = min(5.0, float(contour_tool.get("diameter_mm", 10.0)) * 0.5)

            # 4. Holes (group by diameter)
            holes_by_diam: dict[float, list[tuple[dict[str, Any], list[str]]]] = {}
            for feat in features:
                if str(feat.get("type", "")) != "hole":
                    continue
                cyl_faces = _match_hole_cylinders(shape, feat, Part)
                if not cyl_faces:
                    warnings.append(f"Geen cilindrisch vlak gematcht in STEP voor gat '{feat.get('id')}'.")
                    continue
                diam = round(float(feat.get("diameter", 0.0)), 3)
                holes_by_diam.setdefault(diam, []).append((feat, cyl_faces))

            for diam, entries in holes_by_diam.items():
                drill_tool = _pick_tool_for_kind(tools, "drill", exact_diameter=diam)
                if not drill_tool:
                    warnings.append(f"Geen exacte boor Ø{diam:g} mm gevonden in tools.json.")
                    continue
                all_faces = [f for _, faces in entries for f in faces]
                max_depth = max(
                    abs(float(feat.get("depth") or (top_z - float(shape.BoundBox.ZMin))))
                    for feat, _ in entries
                )
                op_drill = PathDrilling.Create(f"Op_Drill_D{str(diam).replace('.', '_')}", parentJob=job)
                op_drill.ToolController = register_tool(drill_tool)
                op_drill.Base = [(model_proxy, all_faces)]
                op_drill.StartDepth = top_z
                op_drill.FinalDepth = top_z - max_depth
                if max_depth > 3.0 * diam:
                    op_drill.PeckEnabled = True
                    op_drill.PeckDepth = max(1.5, diam * 1.5)

            # 5. Optional 3D Surface (OpenCAMLib)
            if part_spec.get("requires_complex_3d_fallback") or strategy_preset == "surface_3d":
                if _check_ocl_available():
                    from Path.Op import Surface as PathSurface  # type: ignore

                    ball_tool = _pick_tool_for_kind(tools, "ballend") or _pick_tool_for_kind(tools, "endmill")
                    if ball_tool:
                        op_surf = PathSurface.Create("Op_Surface3D", parentJob=job)
                        op_surf.ToolController = register_tool(ball_tool)
                    else:
                        warnings.append("Geen bolkop- of vingerfrees beschikbaar voor 3D Surface.")
                else:
                    warnings.append(
                        "OpenCAMLib (ocl) niet beschikbaar in deze FreeCAD-installatie; "
                        "3D Surface overgeslagen. Gebruik Tier 3 (Fusion Bridge) voor 3D-oppervlakken."
                    )

        doc.recompute()

        # Save editable .FCStd project
        doc.saveAs(str(out_fcstd))

        # FreeCAD 1.1 compatibility shim: upstream `heidenhain_post.py` still references `Path.Op.ProfileEdges` & `Path.Op.Helix`
        import Path.Op as _PathOp  # type: ignore

        if not hasattr(_PathOp, "ProfileEdges"):
            _PathOp.ProfileEdges = PathProfile
        if not hasattr(_PathOp, "Helix"):
            try:
                from Path.Op import Helix as _PathHelix  # type: ignore

                _PathOp.Helix = _PathHelix
            except Exception:  # noqa: BLE001
                pass

        # Post-process job operations to NC file (supports both FreeCAD 1.1+ PostProcessorFactory & legacy API)
        postlist: list[Any] = []
        last_tc = None
        for op in job.Operations.Group:
            if not getattr(op, "Active", True):
                continue
            tc_obj = getattr(op, "ToolController", None)
            if tc_obj is not None and tc_obj is not last_tc:
                postlist.append(tc_obj)
                last_tc = tc_obj
            postlist.append(op)

        if hasattr(PathPostProcessor, "PostProcessorFactory"):
            processor = PathPostProcessor.PostProcessorFactory.get_post_processor(job, post_name)
            if processor is None:
                raise RuntimeError(f"FreeCAD post-processor '{post_name}' niet gevonden.")
            # Legacy script post-processors wrapped in WrapperPost (e.g. heidenhain_post.py) write directly
            # to `filename` and return None; calling `script_module.export` directly writes cleanly to `out_nc`.
            if hasattr(processor, "script_module") and hasattr(processor.script_module, "export"):
                gcode = processor.script_module.export(postlist, str(out_nc), job.PostProcessorArgs or "--no-show-editor")
                if not out_nc.exists() and isinstance(gcode, str) and gcode.strip():
                    out_nc.write_text(gcode, encoding="utf-8")
            else:
                exported = processor.export()
                if not out_nc.exists() and exported:
                    chunks = [str(gc) for _sec, gc in exported if gc]
                    if chunks:
                        out_nc.write_text("\n".join(chunks), encoding="utf-8")
        else:
            processor = PathPostProcessor.PostProcessor.load(post_name)
            gcode = processor.export(postlist, str(out_nc), job.PostProcessorArgs or "--no-show-editor")
            if not out_nc.exists() and isinstance(gcode, str) and gcode.strip():
                out_nc.write_text(gcode, encoding="utf-8")

        # Safeguard for upstream FreeCAD 1.1 `heidenhain_post.py` bug that outputs 0 motion blocks,
        # and ensure verbatim v5.5 custom rigid-tapping cycles (`CYCL DEF 207` / `M29 + G84`) appear in NC output.
        if post_name == "heidenhain":
            existing_nc = out_nc.read_text(encoding="utf-8", errors="replace") if out_nc.exists() else ""
            if not _has_motion_blocks(existing_nc) or (
                custom_raw_blocks and "CYCL DEF 207" not in existing_nc
            ):
                out_nc.write_text(
                    _export_heidenhain_klartext_from_job(
                        job,
                        postlist,
                        str(part_spec.get("part_name") or "FC_CAM"),
                        custom_raw_blocks=custom_raw_blocks,
                    ),
                    encoding="utf-8",
                )
        elif custom_raw_blocks and out_nc.exists():
            existing_nc = out_nc.read_text(encoding="utf-8", errors="replace")
            if "G84" not in existing_nc:
                # Inject custom ISO tap blocks cleanly before M30 / %
                tap_block = "\n".join(ln for lines in custom_raw_blocks.values() for ln in lines)
                if "M30" in existing_nc:
                    idx_m30 = existing_nc.rfind("M30")
                    existing_nc = existing_nc[:idx_m30] + tap_block + "\n" + existing_nc[idx_m30:]
                else:
                    existing_nc = existing_nc.rstrip() + "\n" + tap_block + "\nM30\n"
                out_nc.write_text(existing_nc, encoding="utf-8")

        cycle_sec = None
        if hasattr(job, "CycleTime") and job.CycleTime:
            try:
                parts = [int(p) for p in str(job.CycleTime).split(":")]
                if len(parts) == 3:
                    cycle_sec = float(parts[0] * 3600 + parts[1] * 60 + parts[2])
            except Exception:
                cycle_sec = None

        return {
            "status": "ok",
            "task_id": manifest.get("task_id"),
            "freecad_version": ".".join(FreeCAD.Version()[:3]),
            "ocl_available": _check_ocl_available(),
            "out_fcstd_path": str(out_fcstd),
            "out_nc_path": str(out_nc) if out_nc.exists() else None,
            "estimated_cycle_sec": cycle_sec,
            "tools_used": tools_used,
            "warnings": warnings,
        }
    finally:
        FreeCAD.closeDocument(doc.Name)


def run_from_env() -> None:
    """Entry point called via `FreeCADCmd -c '...; freecad_cam_worker.run_from_env()'`."""
    manifest_in = os.environ.get("FC_CAM_JOB_JSON")
    if not manifest_in:
        raise SystemExit("Missing required environment variable FC_CAM_JOB_JSON")

    manifest_path = Path(manifest_in)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    out_manifest_path = manifest["out_manifest_path"]

    try:
        result = execute_job(manifest)
        _write_manifest(out_manifest_path, result)
    except Exception as exc:
        _write_manifest(
            out_manifest_path,
            {
                "status": "error",
                "task_id": manifest.get("task_id"),
                "error_message": str(exc),
                "traceback": traceback.format_exc(),
            },
        )
        raise SystemExit(1)
