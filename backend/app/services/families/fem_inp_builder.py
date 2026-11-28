"""Pure-Python CalculiX (`ccx`) input deck generator & `.frd` stress parser (v5.0).

Builds clean linear-static CalculiX `.inp` decks referencing a Gmsh-exported
`mesh.inp` (with `FIX_NODES` and `LOAD_NODES` node sets), and parses Von Mises
stress & displacement extrema from CalculiX ASCII `.frd` output.
"""

from __future__ import annotations

import math
from typing import Optional


def build_calculix_deck(
    mesh_include_filename: str,
    material_name: str,
    youngs_modulus_mpa: float,
    poisson_nu: float,
    density_tonne_mm3: float,
    load_node_count: int,
    total_force_n: Optional[float] = None,
    force_direction: tuple[float, float, float] = (0.0, 0.0, -1.0),
    rotational_rpm: Optional[float] = None,
) -> str:
    """Generate a deterministic linear-static CalculiX `.inp` solver deck (mm, N, MPa, tonne)."""
    safe_mat = "".join(ch if ch.isalnum() else "_" for ch in material_name.upper())[:24] or "MAT_DEFAULT"
    lines: list[str] = [
        "** ======================================================================",
        "** PDF-to-STEP v5.0 — INDICATIEVE FEM PRE-CHECK (CalculiX Linear Static)",
        "** GEEN FORMELE CERTIFICERING (TUV / JWL / CE / ASME)",
        "** Units: mm, N, MPa, tonne (1 kg/m^3 = 1e-12 tonne/mm^3)",
        "** ======================================================================",
        f"*INCLUDE, INPUT={mesh_include_filename}",
        f"*MATERIAL, NAME={safe_mat}",
        "*ELASTIC",
        f"{youngs_modulus_mpa:.1f}, {poisson_nu:.3f}",
        "*DENSITY",
        f"{density_tonne_mm3:.6e}",
        f"*SOLID SECTION, ELSET=EALL, MATERIAL={safe_mat}",
        "*STEP",
        "*STATIC",
        "*BOUNDARY",
        "FIX_NODES, 1, 3",
    ]

    if total_force_n is not None and total_force_n > 0.0 and load_node_count > 0:
        mag = math.sqrt(sum(c * c for c in force_direction)) or 1.0
        dx, dy, dz = (c / mag for c in force_direction)
        f_per_node = total_force_n / float(load_node_count)
        lines.append("*CLOAD")
        for dof, comp in ((1, dx), (2, dy), (3, dz)):
            if abs(comp) > 1e-6:
                lines.append(f"LOAD_NODES, {dof}, {f_per_node * comp:.4f}")

    if rotational_rpm is not None and rotational_rpm > 0.0:
        omega = (2.0 * math.pi * rotational_rpm) / 60.0
        omega_sq = omega * omega
        lines.append("*DLOAD")
        # Centrifugal body load around Z axis: CENTRIF, omega^2, P1(0,0,0), Axis(0,0,1)
        lines.append(f"EALL, CENTRIF, {omega_sq:.4f}, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0")

    lines.extend(
        [
            "*NODE FILE",
            "U",
            "*EL FILE",
            "S",
            "*END STEP",
        ]
    )
    return "\n".join(lines) + "\n"


def compute_von_mises(sxx: float, syy: float, szz: float, sxy: float, syz: float, szx: float) -> float:
    """Compute scalar Von Mises equivalent stress from the 6 Cauchy stress components."""
    term = (
        0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
        + 3.0 * (sxy ** 2 + syz ** 2 + szx ** 2)
    )
    return math.sqrt(max(0.0, term))


def parse_calculix_frd_summary(frd_text: str) -> dict[str, object]:
    """Parse per-node displacement magnitude (mm) and Von Mises stress (MPa) from ASCII `.frd`."""
    node_disp_mm: dict[int, float] = {}
    node_vm_mpa: dict[int, float] = {}
    active_block: Optional[str] = None

    for raw in frd_text.splitlines():
        if raw.startswith(" -4  DISP"):
            active_block = "DISP"
            continue
        if raw.startswith(" -4  STRESS"):
            active_block = "STRESS"
            continue
        if raw.startswith(" -3"):
            active_block = None
            continue
        if active_block is None or not raw.startswith(" -1"):
            continue

        # CalculiX ASCII .frd fixed-width format: ' -1' + 10-char node_id + 12-char floats
        try:
            node_id = int(raw[3:13].strip())
            vals: list[float] = []
            pos = 13
            while pos + 12 <= len(raw):
                chunk = raw[pos : pos + 12].strip()
                if chunk:
                    vals.append(float(chunk))
                pos += 12
        except ValueError:
            continue

        if active_block == "DISP" and len(vals) >= 3:
            node_disp_mm[node_id] = math.sqrt(vals[0] ** 2 + vals[1] ** 2 + vals[2] ** 2)
        elif active_block == "STRESS" and len(vals) >= 6:
            node_vm_mpa[node_id] = compute_von_mises(*vals[:6])

    max_vm = round(max(node_vm_mpa.values(), default=0.0), 3)
    max_disp = round(max(node_disp_mm.values(), default=0.0), 5)
    return {
        "max_von_mises_mpa": max_vm,
        "max_displacement_mm": max_disp,
        "node_von_mises_mpa": node_vm_mpa,
        "node_displacement_mm": node_disp_mm,
    }
