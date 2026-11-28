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
    tc_cache: dict[int, Any],
    warnings: list[str],
) -> Any:
    """Create or reuse a FreeCAD Path ToolController bound to a synced ToolBit."""
    t_num = int(tool_spec.get("tool_number", 1))
    if t_num in tc_cache:
        return tc_cache[t_num]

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

    tc = PathToolController.Create(
        name=f"TC_T{t_num:02d}_{tool_spec.get('id', 'tool')}",
        tool=tool_bit,
        toolNumber=t_num,
        assignViewProvider=False,
    )
    tc.SpindleSpeed = float(tool_spec.get("default_rpm", 6000))
    tc.HorizFeed = f"{float(tool_spec.get('default_feed_mm_min', 800))} mm/min"
    tc.VertFeed = f"{float(tool_spec.get('default_plunge_mm_min', 250))} mm/min"
    job.Tools.addObject(tc)
    doc.recompute()
    tc_cache[t_num] = tc
    return tc


def _has_motion_blocks(nc_text: str) -> bool:
    """Return True if an exported NC file contains actual cutting/positioning blocks."""
    for raw in nc_text.splitlines():
        s = raw.strip().upper()
        if any(tok in s for tok in ("TOOL CALL", " L X", " L Y", " L Z", " C X", "G0 ", "G1 ", "G00 ", "G01 ")):
            return True
    return False


def _export_heidenhain_klartext_from_job(job: Any, postlist: list[Any], part_name: str) -> str:
    """Deterministic FreeCAD Path -> Heidenhain Klartext (.h) exporter.

    Used as an automatic safeguard when upstream FreeCAD 1.1 `heidenhain_post.py`
    emits 0 motion blocks due to its `SOLVE_COMPENSATION_ACTIVE` loop-skip bug.
    """
    from PathScripts import PathUtils  # type: ignore

    pgm = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in (part_name or "FC_CAM").upper())[:24] or "FC_CAM"
    raw_lines: list[str] = [f"BEGIN PGM {pgm} MM"]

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

    warnings: list[str] = []
    tools_used: list[dict[str, Any]] = []
    tc_cache: dict[int, Any] = {}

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

        # Safeguard for upstream FreeCAD 1.1 `heidenhain_post.py` bug that outputs 0 motion blocks
        if post_name == "heidenhain":
            existing_nc = out_nc.read_text(encoding="utf-8", errors="replace") if out_nc.exists() else ""
            if not _has_motion_blocks(existing_nc):
                out_nc.write_text(
                    _export_heidenhain_klartext_from_job(job, postlist, str(part_spec.get("part_name") or "FC_CAM")),
                    encoding="utf-8",
                )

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
