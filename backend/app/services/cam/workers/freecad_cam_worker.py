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
    if fctb_path.exists():
        tool_bit = PathToolBit.Factory.CreateFrom(str(fctb_path), name=f"ToolBit_T{t_num:02d}")
    else:
        warnings.append(
            f"ToolBit {fctb_path.name} ontbreekt; fallback op standaard FreeCAD ToolBit voor T{t_num}."
        )
        tool_bit = PathToolBit.Factory.Create(name=f"ToolBit_T{t_num:02d}")
        if hasattr(tool_bit, "Diameter"):
            tool_bit.Diameter = f"{float(tool_spec.get('diameter_mm', 10.0))} mm"

    tc = PathToolController.Create(
        name=f"TC_T{t_num:02d}_{tool_spec.get('id', 'tool')}",
        tool=tool_bit,
        toolNumber=t_num,
    )
    tc.SpindleSpeed = float(tool_spec.get("default_rpm", 6000))
    tc.HorizFeed = f"{float(tool_spec.get('default_feed_mm_min', 800))} mm/min"
    tc.VertFeed = f"{float(tool_spec.get('default_plunge_mm_min', 250))} mm/min"
    job.Tools.addObject(tc)
    doc.recompute()
    tc_cache[t_num] = tc
    return tc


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

        # Post-process job operations to NC file
        processor = PathPostProcessor.PostProcessor.load(post_name)
        postlist = [op for op in job.Operations.Group if getattr(op, "Active", True)]
        gcode = processor.export(postlist, str(out_nc), job.PostProcessorArgs or "")
        if not out_nc.exists() and isinstance(gcode, str) and gcode.strip():
            out_nc.write_text(gcode, encoding="utf-8")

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
