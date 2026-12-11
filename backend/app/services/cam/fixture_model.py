"""Deterministic 3D workholding fixture STEP generator for Op 1 CNC vise collision checking.

Builds a clean, lightweight multi-solid AP214 STEP assembly (fixed jaw, movable jaw, vise base,
and optional support parallels with a clear center drill gap) positioned around the exact stock
bounding box of the job's STEP model.

Consumed by:
- ``tier3_fusion_adapter.py`` -> ``cam_executor.py`` (imported into ``Fixture_OP1`` component and
  attached to ``setup_input.fixtures`` so Fusion performs real tool/holder-vs-vise collision checks)
- ``nc_verify.py`` (optional ``fixture_step`` input for 3+2 voxel fixture-collision verification)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from app.schemas.softjaw import ViseSpec

DEFAULT_VISE = ViseSpec(
    id="vise_125_std",
    name="Standard 125mm CNC Vise (M10)",
    jaw_width_mm=125.0,
    jaw_height_mm=40.0,
    jaw_depth_mm=25.0,
    max_opening_mm=150.0,
    bolt_spacing_mm=80.0,
    bolt_height_from_bottom_mm=18.0,
    bolt_clearance_dia_mm=11.0,
    bolt_cbore_dia_mm=18.0,
    bolt_cbore_depth_mm=12.0,
    default_jaw_gap_mm=6.0,
)

# Tiny clearance between stock face and jaw face so CAM kernels never flag flush contact as a crash
JAW_CLEARANCE_MM = 0.05
VISE_BASE_HEIGHT_MM = 35.0
PARALLEL_WIDTH_MM = 8.0


def choose_vise_for_stock(
    vises: list[ViseSpec],
    stock_x_mm: float,
    stock_y_mm: float,
) -> tuple[ViseSpec, Literal["Y", "X"]]:
    """Select the smallest vise from ``vises.json`` that fits the stock, and the clamping axis.

    Prefers clamping along Y (standard CNC vise orientation where jaws run along X). Falls back to
    clamping along X if Y exceeds ``max_opening_mm`` and X fits.
    """
    pool = sorted(vises, key=lambda v: (v.max_opening_mm, v.jaw_width_mm)) if vises else [DEFAULT_VISE]

    # 1. Prefer Y clamping where stock_y fits max_opening and vise width covers most of stock_x
    for v in pool:
        if stock_y_mm <= v.max_opening_mm and v.jaw_width_mm >= stock_x_mm * 0.5:
            return v, "Y"
    for v in pool:
        if stock_y_mm <= v.max_opening_mm:
            return v, "Y"
    # 2. Fallback: clamp along X if stock_x fits
    for v in pool:
        if stock_x_mm <= v.max_opening_mm:
            return v, "X"
    # 3. Oversized stock: use largest available vise along the shorter axis
    return pool[-1], ("Y" if stock_y_mm <= stock_x_mm else "X")


def build_vise_fixture_step(
    step_path: Path,
    out_path: Path,
    *,
    vise: ViseSpec | None = None,
    vises: list[ViseSpec] | None = None,
    stock_allowance: dict[str, float] | None = None,
    clamp_bite_mm: float | None = None,
) -> dict[str, Any]:
    """Generate a positioned 3D CNC vise STEP fixture for Op 1 around ``step_path``'s stock.

    Args:
        step_path: Job STEP model (``model_cam.step`` or ``model.step``).
        out_path: Target path for the generated AP214 ``fixture_vise.step``.
        vise: Explicit ``ViseSpec`` to use; if omitted, auto-selected from ``vises`` or ``DEFAULT_VISE``.
        vises: Optional catalog from ``vises.json`` for automatic selection.
        stock_allowance: Dict with ``x_each_side``, ``y_each_side``, ``z_top``, ``z_bottom`` (mm).
        clamp_bite_mm: How far up from the bottom of the stock the vise jaws grip (mm).
            When omitted, defaults to gripping the bottom clamping allowance (``z_bottom``)
            up to the bottom of the finished part so side-milling down to ``pz0`` stays clear.

    Returns:
        Metadata dictionary describing the generated fixture geometry.
    """
    from build123d import Align, Box, Compound, Pos, export_step, import_step

    shape = import_step(str(step_path))
    bb = shape.bounding_box()
    px0, py0, pz0 = float(bb.min.X), float(bb.min.Y), float(bb.min.Z)
    px1, py1, pz1 = float(bb.max.X), float(bb.max.Y), float(bb.max.Z)

    allow = stock_allowance or {}
    dx = max(0.0, float(allow.get("x_each_side", allow.get("sides_mm", 1.0))))
    dy = max(0.0, float(allow.get("y_each_side", allow.get("sides_mm", 1.0))))
    dz_bot = max(0.0, float(allow.get("z_bottom", allow.get("bottom_mm", 4.0))))

    sx0, sx1 = px0 - dx, px1 + dx
    sy0, sy1 = py0 - dy, py1 + dy
    sz0 = pz0 - dz_bot
    sw, sd = sx1 - sx0, sy1 - sy0
    cx, cy = 0.5 * (sx0 + sx1), 0.5 * (sy0 + sy1)

    if vise is None:
        selected_vise, clamp_axis = choose_vise_for_stock(vises or [], sw, sd)
    else:
        selected_vise = vise
        clamp_axis = "Y" if sd <= vise.max_opening_mm or sd <= sw else "X"

    part_h = max(1.0, pz1 - pz0)
    total_h = max(1.0, pz1 - sz0)
    if clamp_bite_mm is not None:
        bite = max(2.0, float(clamp_bite_mm))
        jaw_top_z = min(sz0 + bite, pz1 - min(2.0, part_h * 0.25))
    elif dz_bot >= 2.5:
        # Grip strictly the extra bottom clamping margin so outer walls down to pz0 remain accessible
        jaw_top_z = min(pz0 - 0.1, sz0 + max(2.5, dz_bot - 0.1))
    else:
        # Minimal bottom allowance: grip the lower 30% of the stock (capped at 5 mm)
        jaw_top_z = sz0 + min(5.0, max(2.0, total_h * 0.3))

    jaw_w = float(selected_vise.jaw_width_mm)
    jaw_h = float(selected_vise.jaw_height_mm)
    jaw_d = float(selected_vise.jaw_depth_mm)
    jaw_bot_z = jaw_top_z - jaw_h

    solids = []
    if clamp_axis == "Y":
        # Jaws span along X, clamping along Y at sy0 - clearance and sy1 + clearance
        fixed_y = sy0 - JAW_CLEARANCE_MM - 0.5 * jaw_d
        move_y = sy1 + JAW_CLEARANCE_MM + 0.5 * jaw_d
        fixed_jaw = Pos(cx, fixed_y, jaw_bot_z) * Box(
            jaw_w, jaw_d, jaw_h, align=(Align.CENTER, Align.CENTER, Align.MIN)
        )
        move_jaw = Pos(cx, move_y, jaw_bot_z) * Box(
            jaw_w, jaw_d, jaw_h, align=(Align.CENTER, Align.CENTER, Align.MIN)
        )
        base_len_y = sd + 2.0 * (jaw_d + JAW_CLEARANCE_MM) + 40.0
        base_top_z = min(jaw_bot_z, sz0 - 0.5)
        vise_base = Pos(cx, cy, base_top_z - VISE_BASE_HEIGHT_MM) * Box(
            jaw_w, base_len_y, VISE_BASE_HEIGHT_MM, align=(Align.CENTER, Align.CENTER, Align.MIN)
        )
        solids.extend([fixed_jaw, move_jaw, vise_base])

        # Support parallels under the stock edges (leaving center open for through-holes)
        par_h = (sz0 - JAW_CLEARANCE_MM) - base_top_z
        if par_h >= 1.0 and sd > 2.5 * PARALLEL_WIDTH_MM:
            par_w = min(PARALLEL_WIDTH_MM, sd * 0.22)
            p1_y = sy0 + 0.5 * par_w
            p2_y = sy1 - 0.5 * par_w
            par_len_x = min(jaw_w, sw + 10.0)
            solids.append(
                Pos(cx, p1_y, base_top_z)
                * Box(par_len_x, par_w, par_h, align=(Align.CENTER, Align.CENTER, Align.MIN))
            )
            solids.append(
                Pos(cx, p2_y, base_top_z)
                * Box(par_len_x, par_w, par_h, align=(Align.CENTER, Align.CENTER, Align.MIN))
            )
    else:
        # Clamping along X, jaws span along Y
        fixed_x = sx0 - JAW_CLEARANCE_MM - 0.5 * jaw_d
        move_x = sx1 + JAW_CLEARANCE_MM + 0.5 * jaw_d
        fixed_jaw = Pos(fixed_x, cy, jaw_bot_z) * Box(
            jaw_d, jaw_w, jaw_h, align=(Align.CENTER, Align.CENTER, Align.MIN)
        )
        move_jaw = Pos(move_x, cy, jaw_bot_z) * Box(
            jaw_d, jaw_w, jaw_h, align=(Align.CENTER, Align.CENTER, Align.MIN)
        )
        base_len_x = sw + 2.0 * (jaw_d + JAW_CLEARANCE_MM) + 40.0
        base_top_z = min(jaw_bot_z, sz0 - 0.5)
        vise_base = Pos(cx, cy, base_top_z - VISE_BASE_HEIGHT_MM) * Box(
            base_len_x, jaw_w, VISE_BASE_HEIGHT_MM, align=(Align.CENTER, Align.CENTER, Align.MIN)
        )
        solids.extend([fixed_jaw, move_jaw, vise_base])

        par_h = (sz0 - JAW_CLEARANCE_MM) - base_top_z
        if par_h >= 1.0 and sw > 2.5 * PARALLEL_WIDTH_MM:
            par_w = min(PARALLEL_WIDTH_MM, sw * 0.22)
            p1_x = sx0 + 0.5 * par_w
            p2_x = sx1 - 0.5 * par_w
            par_len_y = min(jaw_w, sd + 10.0)
            solids.append(
                Pos(p1_x, cy, base_top_z)
                * Box(par_w, par_len_y, par_h, align=(Align.CENTER, Align.CENTER, Align.MIN))
            )
            solids.append(
                Pos(p2_x, cy, base_top_z)
                * Box(par_w, par_len_y, par_h, align=(Align.CENTER, Align.CENTER, Align.MIN))
            )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    comp = Compound(children=solids)
    export_step(comp, str(out_path))

    return {
        "path": str(out_path),
        "vise_id": selected_vise.id,
        "vise_name": selected_vise.name,
        "clamp_axis": clamp_axis,
        "jaw_top_z_mm": round(jaw_top_z, 3),
        "stock_z_min_mm": round(sz0, 3),
        "solid_count": len(solids),
    }
