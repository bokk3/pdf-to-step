"""Single-source-of-truth tool library exporters from ``tools.json`` (SPEC_V3_5 §6).

Deterministic exporters (zero LLM):
- ``sync_to_freecad_toolbits``: writes ``T{nn}.fctb`` ToolBits + ``shop_library.fctl``
  into ``data/freecad_toolbits/`` matching ``freecad_cam_worker.py``.
- ``export_fusion_tool_library``: builds a Fusion 360 ``.json`` Tool Library
  (``{"data": [...]}``) directly importable in Fusion 360 Manufacture.
- ``tools_for_freecad_worker``: produces the normalized tool payload consumed by
  ``freecad_cam_worker.py`` with cutting speeds from ``cutting_data.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import Settings
from app.schemas.machine_profile import MachineProfile
from app.schemas.tooling import ToolLibrary, ToolSpec
from app.services.cutting_data import compute_cutting_params, tool_number_from_id
from app.services.tool_library import load_tools

# FreeCAD ToolBit shape mapping (SPEC_V3_5 §6)
_FREECAD_SHAPE: dict[str, str] = {
    "flat_endmill": "endmill.fcstd",
    "bull_endmill": "bullnose.fcstd",
    "ball_endmill": "ballend.fcstd",
    "slot_mill": "endmill.fcstd",
    "face_mill": "endmill.fcstd",
    "chamfer_mill": "chamfer.fcstd",
    "corner_rounding": "endmill.fcstd",
    "spot_drill": "drill.fcstd",
    "center_drill": "drill.fcstd",
    "drill": "drill.fcstd",
    "tap": "tap.fcstd",
    "thread_mill": "endmill.fcstd",
    "reamer": "drill.fcstd",
    "boring_bar": "endmill.fcstd",
    "counterbore": "endmill.fcstd",
    "countersink": "chamfer.fcstd",
    "other": "endmill.fcstd",
}

# Worker normalized type names expected by freecad_cam_worker.py
_WORKER_TOOL_TYPE: dict[str, str] = {
    "flat_endmill": "endmill",
    "bull_endmill": "endmill",
    "slot_mill": "endmill",
    "ball_endmill": "ballend",
    "face_mill": "facemill",
    "chamfer_mill": "chamfer",
    "countersink": "chamfer",
    "drill": "drill",
    "spot_drill": "spot_drill",  # never a drilling tool for a Ø-hole (a Ø6 spot drill is no Ø6 drill)
    "center_drill": "spot_drill",
    "reamer": "reamer",
    "tap": "tap",
}

# Fusion 360 Tool Library type strings
_FUSION_TOOL_TYPE: dict[str, str] = {
    "flat_endmill": "flat end mill",
    "bull_endmill": "bull nose end mill",
    "ball_endmill": "ball end mill",
    "slot_mill": "slot mill",
    "face_mill": "face mill",
    "chamfer_mill": "chamfer mill",
    "corner_rounding": "radius mill",
    "spot_drill": "spot drill",
    "center_drill": "center drill",
    "drill": "drill",
    "tap": "tap right hand",
    "thread_mill": "thread mill",
    "reamer": "reamer",
    "boring_bar": "boring bar",
    "counterbore": "counter bore",
    "countersink": "counter sink",
    "other": "flat end mill",
}


def freecad_toolbits_dir(settings: Settings) -> Path:
    return settings.data_dir / "freecad_toolbits"


def _tool_to_fctb(tool: ToolSpec) -> dict[str, Any]:
    shape = _FREECAD_SHAPE.get(tool.tool_type, "endmill.fcstd")
    oal = float(tool.overall_length_mm or max(tool.flute_length_mm * 2.2, 50.0))
    shank = max(3.0, float(tool.diameter_mm))
    params: dict[str, Any] = {
        "Diameter": f"{tool.diameter_mm:g} mm",
        "CuttingEdgeHeight": f"{tool.flute_length_mm:g} mm",
        "Length": f"{oal:g} mm",
        "ShankDiameter": f"{shank:g} mm",
        "Flutes": int(tool.flutes or 2),
        "Material": "Carbide",
    }
    cr = float(tool.corner_radius_mm or 0.0)
    if tool.tool_type == "ball_endmill" and cr <= 0.0:
        cr = float(tool.diameter_mm) / 2.0
    if cr > 0:
        params["CornerRadius"] = f"{cr:g} mm"
    if shape == "drill.fcstd":
        params["TipAngle"] = "118.0 deg"
    elif shape == "chamfer.fcstd":
        params["TipAngle"] = "90.0 deg"
    return {
        "version": 2,
        "name": tool.name or tool.id,
        "shape": shape,
        "parameter": params,
        "attribute": {
            "source": "chamfer/tools.json",
            "tool_id": tool.id,
            "tool_type": tool.tool_type,
        },
    }


def sync_to_freecad_toolbits(
    settings: Settings,
    lib: ToolLibrary | None = None,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate FreeCAD ToolBits (``T{nn}.fctb``) and ``shop_library.fctl`` from ``tools.json``."""
    lib = lib or load_tools(settings)
    target_dir = out_dir or freecad_toolbits_dir(settings)
    target_dir.mkdir(parents=True, exist_ok=True)

    library_entries: list[dict[str, Any]] = []
    written_files: list[str] = []

    for tool in lib.tools:
        t_num = tool_number_from_id(tool.id)
        fname = f"T{t_num:02d}.fctb"
        fpath = target_dir / fname
        payload = _tool_to_fctb(tool)
        fpath.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written_files.append(fname)
        library_entries.append({"nr": t_num, "path": fname})

    library_entries.sort(key=lambda e: e["nr"])
    fctl_path = target_dir / "shop_library.fctl"
    fctl_payload = {"version": 1, "tools": library_entries}
    fctl_path.write_text(json.dumps(fctl_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {
        "toolbits_dir": str(target_dir),
        "library_file": str(fctl_path),
        "tool_count": len(library_entries),
        "files": written_files,
    }


def _cutting_kind(tool_type: str) -> str:
    if tool_type == "face_mill":
        return "face_mill"
    if tool_type in ("spot_drill", "center_drill"):
        return "spot_drill"
    if tool_type == "drill":
        return "drill"
    if tool_type == "reamer":
        return "ream"
    if tool_type == "tap":
        return "tap"
    return "pocket_rect"


def export_fusion_tool_library(
    settings: Settings,
    lib: ToolLibrary | None = None,
    profile: MachineProfile | None = None,
) -> dict[str, Any]:
    """Export ``tools.json`` as a valid Fusion 360 Tool Library ``.json`` document."""
    from app.services.nc_planner import load_machine_profiles

    lib = lib or load_tools(settings)
    if profile is None:
        profiles = load_machine_profiles(settings).profiles
        profile = profiles[0]

    entries: list[dict[str, Any]] = []
    for tool in lib.tools:
        t_num = tool_number_from_id(tool.id)
        oal = float(tool.overall_length_mm or max(tool.flute_length_mm * 2.2, 50.0))
        mat_grp = tool.materials[0] if tool.materials else "aluminum"
        cp = compute_cutting_params(
            kind=_cutting_kind(tool.tool_type),
            material_group=mat_grp,
            diameter_mm=tool.diameter_mm,
            flutes=tool.flutes,
            profile=profile,
        )
        re_val = float(tool.corner_radius_mm or 0.0)
        if tool.tool_type == "ball_endmill" and re_val <= 0.0:
            re_val = float(tool.diameter_mm) / 2.0
        geom: dict[str, Any] = {
            "DC": round(float(tool.diameter_mm), 4),
            "LCF": round(float(tool.flute_length_mm), 3),
            "OAL": round(oal, 3),
            "SFDM": round(float(tool.shaft_diameter_mm or tool.diameter_mm), 4),
            "NOF": int(tool.flutes or 2),
            "RE": round(re_val, 4),
            "CSP": False,
        }
        if tool.body_length_mm:  # length below holder: the real stick-out for Fusion's holder / shaft checks
            geom["LB"] = round(float(tool.body_length_mm), 3)
        if tool.shoulder_length_mm:
            geom["shoulder-length"] = round(float(tool.shoulder_length_mm), 3)
        if tool.tool_type == "drill":
            geom["SIG"] = float(tool.point_angle_deg or 118.0)
        elif tool.tool_type in ("chamfer_mill", "countersink", "spot_drill", "center_drill"):
            geom["SIG"] = float(tool.point_angle_deg or 90.0)
            if tool.tool_type == "chamfer_mill":
                geom["TA"] = round(geom["SIG"] / 2.0, 3)  # taper angle of a chamfer mill = half the included angle

        entries.append({
            "type": _FUSION_TOOL_TYPE.get(tool.tool_type, "flat end mill"),
            "description": tool.name or tool.id,
            "unit": "millimeters",
            "vendor": "Chamfer shop library",
            "product-id": tool.id,
            "geometry": geom,
            "post-process": {
                "number": t_num,
                "diameter-offset": t_num,
                "length-offset": t_num,
                "live": True,
                "turret": 0,
                "comment": tool.notes or "",
            },
            "start-values": {
                "presets": [
                    {
                        "name": f"Default ({mat_grp})",
                        "n": cp.rpm,
                        "v_f": cp.feed,
                        "v_f_plunge": cp.plunge_feed,
                        "v_f_ramp": cp.plunge_feed,
                        "v_f_leadIn": cp.finish_feed,
                        "v_f_leadOut": cp.finish_feed,
                        "tool-coolant": "flood",
                    }
                ]
            },
        })

    return {"data": entries, "version": 35}


def tools_for_freecad_worker(
    settings: Settings,
    material_group: str,
    profile: MachineProfile,
    lib: ToolLibrary | None = None,
) -> list[dict[str, Any]]:
    """Produce normalized tool dicts expected by ``freecad_cam_worker.py``."""
    lib = lib or load_tools(settings)
    out: list[dict[str, Any]] = []
    for tool in lib.tools:
        if not tool.in_magazine or not tool.cuts(material_group):
            continue
        t_num = tool_number_from_id(tool.id)
        cp = compute_cutting_params(
            kind=_cutting_kind(tool.tool_type),
            material_group=material_group,
            diameter_mm=tool.diameter_mm,
            flutes=tool.flutes,
            profile=profile,
        )
        out.append({
            "id": tool.id,
            "name": tool.name,
            "tool_number": t_num,
            "type": _WORKER_TOOL_TYPE.get(tool.tool_type, "endmill"),
            "diameter_mm": tool.diameter_mm,
            "flute_length_mm": tool.flute_length_mm,
            "flutes": tool.flutes,
            "thread_spec": tool.thread_spec or "",  # taps are matched on the thread (M8 must not pick M10)
            "tolerance_class": tool.tolerance_class or "",
            "default_rpm": cp.rpm,
            "default_feed_mm_min": cp.feed,
            "default_plunge_mm_min": cp.plunge_feed,
        })
    return out
