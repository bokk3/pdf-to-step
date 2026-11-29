"""Local Headless FEM Pre-Check Runner (Gmsh + CalculiX ccx + Analytical Fallback, SPEC_V5_0 §5).

HARD CONSTRAINTS:
1. MANDATORY DISCLAIMER: Every `FemPrecheckReport` (both CalculiX and analytical fallback)
   MUST carry `FEM_MANDATORY_DISCLAIMER` verbatim.
2. GRACEFUL DEGRADATION: When `gmsh` or `ccx` (CalculiX) are absent on the host machine,
   the runner transparently falls back to `run_analytical_stress_precheck` (`method="analytical_precheck"`)
   in < 10 ms without raising a server error.
3. HEATMAP EXPORT: When CalculiX runs (or in mocked/unit tests), maps nodal Von Mises stress
   onto a Y-up vertex-colored `fem_stress.glb` (Blue -> Green -> Yellow -> Red at >= 80% Rp0.2).
"""

from __future__ import annotations

import importlib.util
import logging
import math
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from app.config import Settings
from app.schemas.product_families import (
    FEM_MANDATORY_DISCLAIMER,
    FamilyId,
    FemLoadCase,
    FemPrecheckReport,
    FlangeHubParams,
    MonoblockWheelParams,
    OpenImpellerParams,
)
from app.services.families.fem_inp_builder import (
    build_calculix_deck,
    parse_calculix_frd_summary,
)
from app.services.families.invariants import (
    DEFAULT_ETRTO_PATH,
    FamilyParamsUnion,
    load_etrto_data,
    lookup_fem_material,
    run_analytical_stress_precheck,
)
from app.services.shop_config import DEFAULTS_DIR

log = logging.getLogger(__name__)


def _load_etrto(settings: Settings | None = None) -> dict[str, Any]:
    if settings is not None:
        p = settings.data_dir / "etrto_rim_profiles.json"
        if p.is_file():
            return load_etrto_data(p)
    if DEFAULT_ETRTO_PATH.is_file():
        return load_etrto_data(DEFAULT_ETRTO_PATH)
    return load_etrto_data(DEFAULTS_DIR / "etrto_rim_profiles.json")


def probe_fem_engines(settings: Settings | None = None) -> dict[str, Any]:
    """Detect local `gmsh` (Python API or CLI) and `ccx` (CalculiX) availability."""
    has_gmsh_py = importlib.util.find_spec("gmsh") is not None
    gmsh_cfg = (settings.gmsh_cmd.strip() if settings and settings.gmsh_cmd else "")
    gmsh_cli = gmsh_cfg if (gmsh_cfg and Path(gmsh_cfg).is_file()) else shutil.which("gmsh")

    ccx_cfg = (settings.ccx_cmd.strip() if settings and settings.ccx_cmd else "")
    ccx_path = (
        ccx_cfg
        if (ccx_cfg and Path(ccx_cfg).is_file())
        else (shutil.which("ccx") or shutil.which("ccx_static"))
    )

    gmsh_available = bool(has_gmsh_py or gmsh_cli)
    ccx_available = bool(ccx_path)
    calculix_ready = gmsh_available and ccx_available

    return {
        "gmsh_available": gmsh_available,
        "gmsh_mode": "python" if has_gmsh_py else ("cli" if gmsh_cli else None),
        "gmsh_path": gmsh_cli,
        "ccx_available": ccx_available,
        "ccx_path": ccx_path,
        "calculix_ready": calculix_ready,
        "active_method": "calculix_fem" if calculix_ready else "analytical_precheck",
    }


def stress_to_rgba(vm_mpa: float, yield_strength_mpa: float) -> tuple[int, int, int, int]:
    """Map Von Mises stress (MPa) to intuitive Blue -> Cyan -> Green -> Yellow -> Red (>= 80% Rp0.2)."""
    red_cap = max(1.0, 0.80 * yield_strength_mpa)
    t = max(0.0, min(1.0, vm_mpa / red_cap))

    stops: list[tuple[float, tuple[int, int, int]]] = [
        (0.00, (32, 92, 232)),   # Blue (low stress)
        (0.25, (20, 198, 222)),  # Cyan
        (0.50, (42, 204, 88)),   # Green
        (0.75, (246, 202, 28)),  # Yellow / Amber
        (1.00, (236, 36, 36)),   # Red (>= 80% Rp0.2)
    ]
    for i in range(1, len(stops)):
        t0, c0 = stops[i - 1]
        t1, c1 = stops[i]
        if t <= t1:
            u = 0.0 if t1 <= t0 else (t - t0) / (t1 - t0)
            r = int(round(c0[0] + u * (c1[0] - c0[0])))
            g = int(round(c0[1] + u * (c1[1] - c0[1])))
            b = int(round(c0[2] + u * (c1[2] - c0[2])))
            return (r, g, b, 255)
    return (236, 36, 36, 255)


def export_stress_heatmap_glb(
    nodes: dict[int, tuple[float, float, float]],
    surface_tris: list[tuple[int, int, int]],
    node_vm_mpa: dict[int, float],
    yield_strength_mpa: float,
    out_glb: Path,
) -> Path:
    """Write a Three.js Y-up vertex-colored `fem_stress.glb` from nodal Von Mises stresses."""
    if not nodes or not surface_tris:
        raise ValueError("Cannot export fem_stress.glb without surface nodes and triangles.")

    used_ids = sorted({nid for tri in surface_tris for nid in tri if nid in nodes})
    id_to_idx = {nid: idx for idx, nid in enumerate(used_ids)}

    verts = np.array([nodes[nid] for nid in used_ids], dtype=np.float64)
    tris = np.array(
        [[id_to_idx[a], id_to_idx[b], id_to_idx[c]] for (a, b, c) in surface_tris if a in id_to_idx and b in id_to_idx and c in id_to_idx],
        dtype=np.int64,
    )
    colors = np.array(
        [stress_to_rgba(float(node_vm_mpa.get(nid, 0.0)), yield_strength_mpa) for nid in used_ids],
        dtype=np.uint8,
    )

    mesh = trimesh.Trimesh(vertices=verts, faces=tris, vertex_colors=colors, process=False)
    # Apply same Z-up -> Y-up transform as `Step3DViewer.tsx` / `export_face_indexed_glb`
    y_up_mat = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], dtype=float)
    mesh.apply_transform(y_up_mat)
    _ = mesh.vertex_normals

    scene = trimesh.Scene()
    scene.add_geometry(mesh, node_name="fem_stress", geom_name="fem_stress")

    out_glb.parent.mkdir(parents=True, exist_ok=True)
    glb_bytes = trimesh.exchange.gltf.export_glb(scene, include_normals=True)
    tmp = out_glb.with_suffix(".glb.tmp")
    tmp.write_bytes(glb_bytes)
    tmp.replace(out_glb)
    return out_glb


def parse_abaqus_mesh_inp(
    inp_text: str,
) -> tuple[dict[int, tuple[float, float, float]], list[tuple[int, ...]], list[tuple[int, int, int]]]:
    """Parse `*NODE` and tetrahedral `*ELEMENT` (C3D4 / C3D10) from a Gmsh Abaqus `.inp` file.

    Also extracts boundary surface triangles (tet faces appearing exactly once) for 3D heatmap export.
    """
    nodes: dict[int, tuple[float, float, float]] = {}
    tets: list[tuple[int, ...]] = []
    mode: str | None = None
    is_tet_block = False

    for raw in inp_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("**"):
            continue
        if line.startswith("*"):
            up = line.upper()
            if up.startswith("*NODE"):
                mode = "NODE"
                is_tet_block = False
            elif up.startswith("*ELEMENT"):
                mode = "ELEM"
                is_tet_block = ("C3D4" in up) or ("C3D10" in up)
            else:
                mode = None
                is_tet_block = False
            continue

        parts = [p.strip() for p in line.split(",") if p.strip()]
        if mode == "NODE" and len(parts) >= 4:
            try:
                nid = int(parts[0])
                nodes[nid] = (float(parts[1]), float(parts[2]), float(parts[3]))
            except ValueError:
                continue
        elif mode == "ELEM" and is_tet_block and len(parts) >= 5:
            try:
                e_nodes = tuple(int(p) for p in parts[1:])
                tets.append(e_nodes)
            except ValueError:
                continue

    # Extract exterior boundary faces (4 corner faces per tetrahedron; exterior faces occur once)
    face_counts: Counter[tuple[int, int, int]] = Counter()
    face_oriented: dict[tuple[int, int, int], tuple[int, int, int]] = {}
    for tet in tets:
        n1, n2, n3, n4 = tet[0], tet[1], tet[2], tet[3]
        for tri in ((n1, n3, n2), (n1, n2, n4), (n2, n3, n4), (n3, n1, n4)):
            key = tuple(sorted(tri))
            face_counts[key] += 1  # type: ignore[index]
            face_oriented[key] = tri  # type: ignore[index]

    surface_tris = [face_oriented[k] for k, cnt in face_counts.items() if cnt == 1]
    return nodes, tets, surface_tris


def _select_bc_node_sets(
    nodes: dict[int, tuple[float, float, float]],
    params: FamilyParamsUnion | None,
) -> tuple[list[int], list[int]]:
    """Select `FIX_NODES` (inner bore / mounting hub) & `LOAD_NODES` (outer rim / flange / blades)."""
    if not nodes:
        return [], []
    radii = {nid: math.hypot(x, y) for nid, (x, y, _z) in nodes.items()}
    r_min = min(radii.values())
    r_max = max(radii.values())
    span = max(1.0, r_max - r_min)

    if isinstance(params, MonoblockWheelParams):
        r_fix_lim = (params.hub_od_mm / 2.0) * 0.95
        r_load_lim = r_max - max(6.0, span * 0.08)
        fix = [nid for nid, r in radii.items() if r <= r_fix_lim]
        load = [nid for nid, r in radii.items() if r >= r_load_lim]
    elif isinstance(params, FlangeHubParams):
        r_fix_lim = (params.bore_diameter_mm / 2.0) + max(2.0, span * 0.08)
        r_load_lim = (params.pcd_mm / 2.0) - params.bolt_hole_diam_mm * 0.6
        fix = [nid for nid, r in radii.items() if r <= r_fix_lim]
        load = [nid for nid, r in radii.items() if r >= r_load_lim]
    elif isinstance(params, OpenImpellerParams):
        r_fix_lim = (params.bore_diameter_mm / 2.0) + max(2.0, span * 0.08)
        r_load_lim = r_max - max(5.0, span * 0.12)
        fix = [nid for nid, r in radii.items() if r <= r_fix_lim]
        load = [nid for nid, r in radii.items() if r >= r_load_lim]
    else:
        fix = [nid for nid, r in radii.items() if r <= r_min + span * 0.15]
        load = [nid for nid, r in radii.items() if r >= r_max - span * 0.15]

    if not fix:
        fix = sorted(radii, key=lambda n: radii[n])[: max(4, len(nodes) // 20)]
    if not load:
        load = sorted(radii, key=lambda n: radii[n], reverse=True)[: max(4, len(nodes) // 20)]
    return sorted(fix), sorted(load)


def _write_clean_mesh_inp(
    nodes: dict[int, tuple[float, float, float]],
    tets: list[tuple[int, ...]],
    fix_nodes: list[int],
    load_nodes: list[int],
    out_mesh_inp: Path,
) -> None:
    """Write a CalculiX-ready `mesh.inp` with `ELSET=EALL`, `FIX_NODES`, and `LOAD_NODES`."""
    el_type = "C3D10" if (tets and len(tets[0]) >= 10) else "C3D4"
    lines: list[str] = ["*NODE, NSET=NALL"]
    for nid, (x, y, z) in sorted(nodes.items()):
        lines.append(f"{nid}, {x:.5f}, {y:.5f}, {z:.5f}")
    lines.append(f"*ELEMENT, TYPE={el_type}, ELSET=EALL")
    for eid, conn in enumerate(tets, 1):
        lines.append(f"{eid}, " + ", ".join(str(n) for n in conn))

    def _append_nset(name: str, ids: list[int]) -> None:
        lines.append(f"*NSET, NSET={name}")
        for i in range(0, len(ids), 10):
            lines.append(", ".join(str(n) for n in ids[i : i + 10]))

    _append_nset("FIX_NODES", fix_nodes)
    _append_nset("LOAD_NODES", load_nodes)
    out_mesh_inp.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _load_case_for_params(params: FamilyParamsUnion) -> tuple[FemLoadCase, float | None, tuple[float, float, float], float | None, float, bool]:
    """Return `(load_case, total_force_n, force_dir, rotational_rpm, req_sf, is_dynamic)`."""
    if isinstance(params, MonoblockWheelParams):
        f_design = round(params.max_wheel_load_kg * 9.81 * 2.0, 1)
        lc = FemLoadCase(
            name="wheel_radial_cornering_fem",
            description=f"Lineair-statische CalculiX FEM bij {params.max_wheel_load_kg:g} kg wiellast (dyn. 2.0x).",
            applied_force_n=f_design,
            dynamic_load_factor=2.0,
        )
        return lc, f_design, (0.7, 0.0, -0.7), None, 2.5, True
    if isinstance(params, FlangeHubParams):
        f_design = round(max(100.0, params.axial_load_n) * 1.5, 1)
        lc = FemLoadCase(
            name="flange_axial_clamping_fem",
            description=f"Lineair-statische CalculiX FEM bij {params.axial_load_n:g} N axiale belasting (1.5x).",
            applied_force_n=f_design,
            dynamic_load_factor=1.5,
        )
        return lc, f_design, (0.0, 0.0, -1.0), None, 2.0, False
    lc = FemLoadCase(
        name="impeller_centrifugal_rpm_fem",
        description=f"Lineair-statische CalculiX centrifugaal-FEM bij {params.operating_rpm:g} RPM.",
        rotational_rpm=params.operating_rpm,
        dynamic_load_factor=1.4,
    )
    return lc, None, (0.0, 0.0, -1.0), params.operating_rpm, 2.5, True


def _evaluate_verdict(
    sf: float,
    req_sf: float,
    is_dynamic: bool,
    params: FamilyParamsUnion | None,
) -> tuple[str, list[str]]:
    warn_floor = 1.8 if is_dynamic else 1.5
    recs: list[str] = []
    if sf >= req_sf:
        return "PASS", recs
    verdict = "WARN" if sf >= warn_floor else "FAIL"
    if isinstance(params, MonoblockWheelParams):
        target_t = max(params.spoke_thickness_mm + 4.0, 16.0)
        recs.append(
            f"Verhoog spoke_thickness_mm van {params.spoke_thickness_mm:g} mm naar minstens {target_t:g} mm "
            f"(of vergroot spoke_width_root_mm) om SF >= {req_sf} te halen."
        )
    elif isinstance(params, FlangeHubParams):
        recs.append(
            f"Verhoog flange_thickness_mm (nu {params.flange_thickness_mm:g} mm) of kies een sterker materiaal."
        )
    elif isinstance(params, OpenImpellerParams):
        recs.append(
            f"Verlaag operating_rpm (nu {params.operating_rpm:g} RPM), vergroot root_fillet_mm of kies 7075-T6 / Ti-6Al-4V."
        )
    else:
        recs.append(f"Verhoog wanddiktes of kies sterker materiaal om SF >= {req_sf} te halen.")
    return verdict, recs


def _mesh_step_with_gmsh(
    step_path: Path,
    raw_mesh_inp: Path,
    *,
    engine_info: dict[str, Any],
    timeout_s: int = 30,
    max_elem_size_mm: float = 12.0,
) -> None:
    """Mesh `step_path` into an Abaqus `.inp` tetrahedron mesh via Gmsh Python API or CLI."""
    if engine_info.get("gmsh_mode") == "python":
        import gmsh  # type: ignore

        gmsh.initialize()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setNumber("Mesh.CharacteristicLengthMax", max_elem_size_mm)
            gmsh.option.setNumber("Mesh.ElementOrder", 1)
            gmsh.model.occ.importShapes(str(step_path))
            gmsh.model.occ.synchronize()
            gmsh.model.mesh.generate(3)
            gmsh.write(str(raw_mesh_inp))
        finally:
            gmsh.finalize()
        return

    gmsh_cli = engine_info.get("gmsh_path")
    if not gmsh_cli:
        raise RuntimeError("Gmsh executable not found")
    cmd = [
        str(gmsh_cli),
        str(step_path),
        "-3",
        "-order",
        "1",
        "-clmax",
        str(max_elem_size_mm),
        "-format",
        "inp",
        "-o",
        str(raw_mesh_inp),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
    if res.returncode != 0 or not raw_mesh_inp.is_file():
        raise RuntimeError(f"Gmsh meshing failed (rc={res.returncode}): {res.stderr.strip()[:300]}")


def run_calculix_fem_pipeline(
    *,
    job_id: str,
    step_path: Path,
    work_dir: Path,
    stress_glb_out: Path,
    params: FamilyParamsUnion,
    engine_info: dict[str, Any],
    settings: Settings | None = None,
) -> FemPrecheckReport:
    """Execute full headless Gmsh -> `fem_inp_builder.py` -> CalculiX `ccx` -> vertex-colored `fem_stress.glb`."""
    work_dir.mkdir(parents=True, exist_ok=True)
    raw_mesh_inp = work_dir / "mesh_raw.inp"
    mesh_inp = work_dir / "mesh.inp"
    deck_inp = work_dir / "fem_job.inp"
    frd_path = work_dir / "fem_job.frd"

    gmsh_timeout = settings.fem_gmsh_timeout_s if settings else 30
    ccx_timeout = settings.fem_ccx_timeout_s if settings else 120

    # 1. Mesh STEP with Gmsh
    _mesh_step_with_gmsh(step_path, raw_mesh_inp, engine_info=engine_info, timeout_s=gmsh_timeout)

    # 2. Parse mesh, tag FIX_NODES / LOAD_NODES, write clean mesh.inp
    nodes, tets, surface_tris = parse_abaqus_mesh_inp(raw_mesh_inp.read_text(encoding="utf-8", errors="replace"))
    if not nodes or not tets:
        raise RuntimeError("Gmsh leverde geen geldige 3D tetraëder-mesh op.")
    fix_nodes, load_nodes = _select_bc_node_sets(nodes, params)
    _write_clean_mesh_inp(nodes, tets, fix_nodes, load_nodes, mesh_inp)

    # 3. Build CalculiX solver deck via starter `fem_inp_builder.py`
    etrto = _load_etrto(settings)
    mat = lookup_fem_material(params.material, data=etrto)
    e_mpa = float(mat["youngs_modulus_mpa"])
    nu = float(mat["poisson_nu"])
    yield_mpa = float(mat["yield_rp02_mpa"])
    dens_tonne_mm3 = float(mat["density_kg_m3"]) * 1e-12

    load_case, total_force_n, force_dir, rpm, req_sf, is_dynamic = _load_case_for_params(params)
    deck_str = build_calculix_deck(
        mesh_include_filename=mesh_inp.name,
        material_name=params.material,
        youngs_modulus_mpa=e_mpa,
        poisson_nu=nu,
        density_tonne_mm3=dens_tonne_mm3,
        load_node_count=len(load_nodes),
        total_force_n=total_force_n,
        force_direction=force_dir,
        rotational_rpm=rpm,
    )
    deck_inp.write_text(deck_str, encoding="utf-8")

    # 4. Run CalculiX `ccx`
    ccx_path = engine_info.get("ccx_path")
    if not ccx_path:
        raise RuntimeError("CalculiX ccx executable not found")
    res = subprocess.run(
        [str(ccx_path), "-i", "fem_job"],
        cwd=str(work_dir),
        capture_output=True,
        text=True,
        timeout=ccx_timeout,
        check=False,
    )
    if res.returncode != 0 or not frd_path.is_file():
        raise RuntimeError(f"CalculiX ccx failed (rc={res.returncode}): {(res.stderr or res.stdout).strip()[:300]}")

    # 5. Parse `.frd` results via starter `parse_calculix_frd_summary`
    parsed = parse_calculix_frd_summary(frd_path.read_text(encoding="utf-8", errors="replace"))
    max_vm = float(parsed["max_von_mises_mpa"])
    max_disp = float(parsed["max_displacement_mm"])
    node_vm: dict[int, float] = parsed["node_von_mises_mpa"]  # type: ignore[assignment]

    # 6. Export vertex-colored `fem_stress.glb`
    stress_glb_name: str | None = None
    if surface_tris and node_vm:
        export_stress_heatmap_glb(nodes, surface_tris, node_vm, yield_mpa, stress_glb_out)
        stress_glb_name = stress_glb_out.name

    sf = round(yield_mpa / max(0.01, max_vm), 2)
    verdict, recs = _evaluate_verdict(sf, req_sf, is_dynamic, params)

    family_id = (
        FamilyId.MONOBLOCK_WHEEL
        if isinstance(params, MonoblockWheelParams)
        else FamilyId.PRECISION_FLANGE_HUB
        if isinstance(params, FlangeHubParams)
        else FamilyId.OPEN_IMPELLER
    )

    return FemPrecheckReport(
        job_id=job_id,
        family_id=family_id,
        method="calculix_fem",
        material=params.material,
        load_case=load_case,
        max_von_mises_mpa=round(max_vm, 2),
        yield_strength_mpa=yield_mpa,
        min_safety_factor=sf,
        required_safety_factor=req_sf,
        max_displacement_mm=round(max_disp, 5),
        verdict=verdict,  # type: ignore[arg-type]
        stress_glb_filename=stress_glb_name,
        recommendations=recs,
        disclaimer=FEM_MANDATORY_DISCLAIMER,
    )


def run_fem_precheck(
    *,
    job_id: str,
    params: FamilyParamsUnion,
    step_path: Path | None = None,
    work_dir: Path | None = None,
    stress_glb_out: Path | None = None,
    settings: Settings | None = None,
    prefer_calculix: bool = True,
) -> FemPrecheckReport:
    """Run local CalculiX FEM when `gmsh`+`ccx` are available, else gracefully fall back to analytical pre-check."""
    etrto = _load_etrto(settings)
    engine = probe_fem_engines(settings)

    if prefer_calculix and engine["calculix_ready"] and step_path and step_path.is_file() and work_dir and stress_glb_out:
        try:
            return run_calculix_fem_pipeline(
                job_id=job_id,
                step_path=step_path,
                work_dir=work_dir,
                stress_glb_out=stress_glb_out,
                params=params,
                engine_info=engine,
                settings=settings,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("CalculiX FEM pipeline failed for job %s, falling back to analytical pre-check: %s", job_id, exc)
            report = run_analytical_stress_precheck(job_id, params, etrto_data=etrto)
            report.recommendations = [
                f"CalculiX fallback naar analytische pre-check ({exc}).",
                *report.recommendations,
            ]
            report.disclaimer = FEM_MANDATORY_DISCLAIMER
            return report

    # Transparent zero-dependency analytical fallback (< 10 ms)
    report = run_analytical_stress_precheck(job_id, params, etrto_data=etrto)
    report.disclaimer = FEM_MANDATORY_DISCLAIMER
    return report
