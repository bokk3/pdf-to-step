"""Deterministic CNC operation planner (SPEC_V3_0 §2.3). Zero LLM usage.

Maps PartSpec v2.0 + SetupPlan + tools.json + MachineProfile into an ordered sequence
of ``MachiningOperation`` items, shared hole-pattern ``LBL`` subprograms, tool summary,
and safety check diagnostics.
"""

from __future__ import annotations

import math
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Settings
from app.schemas.frames import frames
from app.schemas.machine_profile import MachineProfile, MachineProfileLibrary
from app.schemas.nc_program import (
    HolePattern,
    HolePoint,
    MachiningOperation,
    SafetyCheckResult,
    TiltedPlaneSpec,
    UsedToolSummary,
)
from app.schemas.part_spec import (
    Complex3D,
    Contour,
    DFMReport,
    Hole,
    PartSpec,
    PocketCircle,
    PocketRect,
    Slot,
    parse_metric_thread,
)
from app.schemas.tooling import ENDMILLS, ToolLibrary, ToolSpec
from app.services.cutting_data import compute_cutting_params, tool_number_from_id
from app.services.setup_planner import FACE_NL, deck_off_from_stock, plan_setups
from app.services.shop_config import DEFAULTS_DIR
from app.services.tool_library import DIA_TOL, load_tools, material_group

MACHINE_PROFILES_FILE = "machine_profiles.json"

# Standard 3+2 SPATIAL angles for orthogonal side faces on a 5-axis trunnion
_ORTHO_TILTED_ANGLES: dict[str, tuple[float, float, float]] = {
    "front": (90.0, 0.0, 0.0),
    "back": (-90.0, 0.0, 0.0),
    "right": (0.0, 90.0, 0.0),
    "left": (0.0, -90.0, 0.0),
}


@dataclass
class BlkForm:
    x_min: float
    y_min: float
    z_min: float
    x_max: float
    y_max: float
    z_max: float


@dataclass
class NCPlan:
    setup_index: int
    setup_label: str
    material_group: str
    blk: BlkForm
    has_tilted_planes: bool
    operations: list[MachiningOperation] = field(default_factory=list)
    hole_patterns: list[HolePattern] = field(default_factory=list)
    contour_programs: list[dict] = field(default_factory=list)  # {lbl, description, comp: RL|RR, moves}
    used_tools: list[UsedToolSummary] = field(default_factory=list)
    safety: SafetyCheckResult = field(default_factory=lambda: SafetyCheckResult(passed=True))


def machine_profiles_path(settings: Settings) -> Path:
    direct = settings.data_dir / MACHINE_PROFILES_FILE
    if direct.exists():
        return direct
    cfg = settings.data_dir / "config" / MACHINE_PROFILES_FILE
    if cfg.exists():
        return cfg
    direct.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DEFAULTS_DIR / MACHINE_PROFILES_FILE, direct)
    return direct


def load_machine_profiles(settings: Settings) -> MachineProfileLibrary:
    path = machine_profiles_path(settings)
    return MachineProfileLibrary.model_validate_json(path.read_text(encoding="utf-8"))


def save_machine_profiles(settings: Settings, lib: MachineProfileLibrary) -> Path:
    path = settings.data_dir / MACHINE_PROFILES_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(lib.model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def get_machine_profile(settings: Settings, profile_id: str) -> MachineProfile | None:
    lib = load_machine_profiles(settings)
    return next((p for p in lib.profiles if p.id == profile_id), None)


def _tilted_plane_for_face(spec: PartSpec, face: str, supports_tilted: bool) -> TiltedPlaneSpec | None:
    if face.startswith("plane:"):
        pid = face[6:]
        tp = next((p for p in spec.tilted_planes if p.id == pid), None)
        if tp is None:
            return None
        return TiltedPlaneSpec(
            id=tp.id,
            name=tp.name,
            origin_x=tp.origin_x,
            origin_y=tp.origin_y,
            origin_z=tp.origin_z,
            rot_a=tp.rot_a_deg,
            rot_b=tp.rot_b_deg,
            rot_c=tp.rot_c_deg,
        )
    if supports_tilted and face in _ORTHO_TILTED_ANGLES:
        ra, rb, rc = _ORTHO_TILTED_ANGLES[face]
        return TiltedPlaneSpec(id=face, name=FACE_NL.get(face, face), rot_a=ra, rot_b=rb, rot_c=rc)
    return None


def _is_tight_hole(tolerance: str | None) -> bool:
    from app.services.verifier import is_tight

    return is_tight(tolerance)


class _ToolResolver:
    def __init__(self, lib: ToolLibrary, mat_group: str, allow_placeholders: bool):
        self.avail = [t for t in lib.tools if t.in_magazine and t.cuts(mat_group)]
        self.allow_placeholders = allow_placeholders
        self.missing_errors: list[str] = []
        self.warnings: list[str] = []

    def _placeholder(self, label: str, diameter_mm: float, flutes: int = 2) -> tuple[ToolSpec, bool]:
        msg = f"Ontbrekend gereedschap in magazijn: {label}"
        if self.allow_placeholders:
            self.warnings.append(f"{msg} -> placeholder T99 gebruikt.")
        else:
            if msg not in self.missing_errors:
                self.missing_errors.append(msg)
        return (
            ToolSpec(
                id="T99",
                name=f"PLACEHOLDER {label}"[:120],
                tool_type="other",
                diameter_mm=max(0.5, diameter_mm),
                flute_length_mm=max(10.0, diameter_mm * 3.0),
                flutes=flutes,
            ),
            True,
        )

    def face_mill(self) -> tuple[ToolSpec, bool]:
        cands = [t for t in self.avail if t.tool_type == "face_mill"]
        if cands:
            return max(cands, key=lambda t: t.diameter_mm), False
        return self._placeholder("Vlakfrees", 50.0, flutes=5)

    def endmill(self, max_diameter: float, min_flute: float, label: str) -> tuple[ToolSpec, bool]:
        cands = [
            t for t in self.avail
            if t.tool_type in ENDMILLS
            and t.diameter_mm <= max_diameter + 1e-9
            and t.flute_length_mm >= min_flute - 1e-9
        ]
        if cands:
            return max(cands, key=lambda t: (t.diameter_mm, -t.flute_length_mm)), False
        return self._placeholder(f"{label} (<= Ø{max_diameter:g}, L>={min_flute:g})", min(max_diameter, 10.0), flutes=3)

    def spot_drill(self) -> tuple[ToolSpec, bool]:
        cands = [t for t in self.avail if t.tool_type in ("spot_drill", "center_drill")]
        if cands:
            return min(cands, key=lambda t: t.diameter_mm), False
        return self._placeholder("NC-centerboor", 6.0, flutes=2)

    def drill(self, diameter: float, min_flute: float, label: str) -> tuple[ToolSpec, bool]:
        cands = [
            t for t in self.avail
            if t.tool_type == "drill"
            and abs(t.diameter_mm - diameter) <= DIA_TOL
            and t.flute_length_mm >= min_flute - 1e-9
        ]
        if cands:
            return min(cands, key=lambda t: t.flute_length_mm), False
        return self._placeholder(f"{label} Ø{diameter:g} (L>={min_flute:g})", diameter, flutes=2)

    def pre_drill_for_reamer(self, nominal: float, min_flute: float) -> tuple[ToolSpec, bool]:
        cands = [
            t for t in self.avail
            if t.tool_type == "drill"
            and (nominal - 0.45) <= t.diameter_mm <= (nominal - 0.10)
            and t.flute_length_mm >= min_flute - 1e-9
        ]
        if cands:
            return max(cands, key=lambda t: t.diameter_mm), False
        return self._placeholder(f"Voorboor ruimer Ø{nominal - 0.2:g}", max(1.0, nominal - 0.2), flutes=2)

    def reamer(self, diameter: float, min_flute: float, tol_class: str | None) -> tuple[ToolSpec, bool]:
        norm_tol = (tol_class or "").replace(" ", "").upper()
        cands = [
            t for t in self.avail
            if t.tool_type == "reamer"
            and abs(t.diameter_mm - diameter) <= DIA_TOL
            and t.flute_length_mm >= min_flute - 1e-9
            and (not t.tolerance_class or not norm_tol or t.tolerance_class.replace(" ", "").upper() == norm_tol)
        ]
        if cands:
            return min(cands, key=lambda t: t.flute_length_mm), False
        return self._placeholder(f"Ruimer Ø{diameter:g} {norm_tol}".strip(), diameter, flutes=6)

    def tap(self, thread_str: str, min_flute: float) -> tuple[ToolSpec, bool]:
        parsed = parse_metric_thread(thread_str)
        if parsed:
            cands = [
                t for t in self.avail
                if t.tool_type == "tap"
                and parse_metric_thread(t.thread_spec) == parsed
                and t.flute_length_mm >= min_flute - 1e-9
            ]
            if cands:
                return min(cands, key=lambda t: t.flute_length_mm), False
            return self._placeholder(f"Tap {thread_str}", parsed[0], flutes=3)
        return self._placeholder(f"Tap {thread_str}", 8.0, flutes=3)


def plan_nc_operations(
    spec: PartSpec,
    profile: MachineProfile,
    *,
    setup_index: int = 1,
    tools: ToolLibrary | None = None,
    settings: Settings | None = None,
    report: DFMReport | None = None,
    allow_placeholder_tools: bool = False,
) -> NCPlan:
    """Build a deterministic NC operation plan + pre-export safety assessment."""
    if tools is None:
        if settings is None:
            raise ValueError("Either tools or settings must be provided")
        tools = load_tools(settings)

    mat_grp = material_group(spec.material)
    stock_rec = report.stock_recommendation if report else None
    setup_plan = (
        report.setup_plan
        if (report and report.setup_plan)
        else plan_setups(spec, deck_off_from_stock(spec, stock_rec))
    )

    blocking_errors: list[str] = []
    warnings: list[str] = []

    # 1. Pre-export safety: unresolved DFM ERRORs
    if report and report.errors:
        for err in report.errors:
            blocking_errors.append(f"Onopgeloste DFM-fout [{err.code}]: {err.message}")

    # 2. Pre-export safety: machine travel limits
    (x0, y0, z0), (x1, y1, z1) = spec.stock_bbox()
    L, W, T = x1 - x0, y1 - y0, z1 - z0
    lim = profile.travel_limits_mm
    if L > lim.x + 1e-6 or W > lim.y + 1e-6 or T > lim.z + 1e-6:
        blocking_errors.append(
            f"Werkstuk ({L:.1f} x {W:.1f} x {T:.1f} mm) overschrijdt machinebereik van "
            f"{profile.name} ({lim.x:.1f} x {lim.y:.1f} x {lim.z:.1f} mm)."
        )

    # 3. Pre-export safety: tilted planes on 3-axis profile
    has_spec_tilted = bool(spec.tilted_planes) or any(f.face.startswith("plane:") for f in spec.features)
    if has_spec_tilted and not profile.supports_tilted_planes:
        blocking_errors.append(
            f"Onderdeel bevat schuine vlakken (tilted_planes), maar machineprofiel '{profile.id}' "
            f"({profile.axes}-assig) ondersteunt geen 3+2 indexering (PLANE SPATIAL)."
        )

    # Select setup step
    setups = setup_plan.setups_5axis_3plus2 if profile.supports_tilted_planes else setup_plan.setups_3axis
    if setup_index < 1 or setup_index > len(setups):
        blocking_errors.append(
            f"Ongeldige setup_index={setup_index}: onderdeel heeft {len(setups)} opspanning(en) voor {profile.name}."
        )
        setup_step = setups[0]
    else:
        setup_step = setups[setup_index - 1]

    setup_faces = set(setup_step.faces)
    setup_label = ", ".join(FACE_NL.get(f, f.replace("plane:", "Vlak ")) for f in setup_step.faces) or f"Setup {setup_index}"

    top_allowance = stock_rec.allowances.z_top_face_mm if stock_rec else 1.0
    blk = BlkForm(
        x_min=round(x0, 3),
        y_min=round(y0, 3),
        z_min=round(z0, 3),
        x_max=round(x1, 3),
        y_max=round(y1, 3),
        z_max=round(z1 + (top_allowance if setup_index == 1 else 0.0), 3),
    )

    frs = frames(spec)
    resolver = _ToolResolver(tools, mat_grp, allow_placeholder_tools)
    operations: list[MachiningOperation] = []
    hole_patterns: list[HolePattern] = []
    used_tool_map: dict[tuple[int, str], UsedToolSummary] = {}

    def _register_tool(tool: ToolSpec, is_ph: bool, rpm: int, feed: float) -> int:
        tnum = 99 if is_ph else tool_number_from_id(tool.id)
        key = (tnum, tool.name)
        if key not in used_tool_map:
            used_tool_map[key] = UsedToolSummary(
                tool_number=tnum,
                tool_id="T99" if is_ph else tool.id,
                description=tool.name,
                diameter_mm=tool.diameter_mm,
                rpm=rpm,
                feed_mm_min=feed,
                is_placeholder=is_ph,
            )
        return tnum

    def _feature_depth(feat) -> tuple[float, bool]:
        thick = frs[feat.face].thickness
        through = bool(getattr(feat, "through_all", False))
        depth = thick if through else float(getattr(feat, "depth", None) or thick)
        return depth, through

    # --- 1. Face milling (Op 1 top face or Op 2 deck-off) ---
    if setup_index == 1 or setup_step.deck_off:
        fm_tool, fm_ph = resolver.face_mill()
        cp = compute_cutting_params(
            kind="face_mill", material_group=mat_grp, diameter_mm=fm_tool.diameter_mm,
            flutes=fm_tool.flutes, profile=profile,
        )
        tnum = _register_tool(fm_tool, fm_ph, cp.rpm, cp.feed)
        z_start = round(top_allowance if setup_index == 1 else max(1.0, top_allowance), 3)
        operations.append(
            MachiningOperation(
                kind="face_mill",
                title="VLAKFREZEN BOVENVLAK (Z0)" if setup_index == 1 else "VLAKFREZEN ONDERZIJDE (DECK-OFF)",
                comment=f"Start Z+{z_start:.2f} -> Z+0.000",
                feature_id="stock",
                face="top" if setup_index == 1 else "bottom",
                tool_id="T99" if fm_ph else fm_tool.id,
                tool_number=tnum,
                tool_description=fm_tool.name,
                tool_diameter_mm=fm_tool.diameter_mm,
                is_placeholder_tool=fm_ph,
                rpm=cp.rpm,
                feed=cp.feed,
                plunge_feed=cp.plunge_feed,
                finish_feed=cp.finish_feed,
                start_x=blk.x_min,
                start_y=blk.y_min,
                start_z=z_start,
                end_z=0.0,
                length_x=round(L, 3),
                width_y=round(W, 3),
                stepdown=min(cp.stepdown, z_start) if z_start > 0 else cp.stepdown,
                depth=z_start,
            )
        )

    # Filter features belonging to this setup (preserve datum/top first, then tilted/side planes)
    setup_features = [f for f in spec.features if (f.face in setup_faces or isinstance(f, Complex3D))]
    setup_features.sort(key=lambda f: (0 if f.face in ("top", "bottom") else 1, f.face, f.id))

    # --- 2a. v6.1 contour work: steps / islands set the levels first, then free contour pockets ---
    contour_programs: list[dict] = []
    next_contour_lbl = [1]

    def _contour_lbl(desc: str, comp: str, moves: list[dict]) -> int:
        lbl = next_contour_lbl[0]
        next_contour_lbl[0] = lbl + 1 if lbl + 1 < 10 else max(lbl + 1, 50)  # 1-9 (hole patterns start at 10), then 50+
        contour_programs.append({"lbl": lbl, "description": desc, "comp": comp, "moves": moves})
        return lbl

    def _ccw(moves: list[dict]) -> list[dict]:
        """Moves counter-clockwise (SL rule: CCW + RL = pocket, CCW + RR = island)."""
        pts: list[tuple[float, float]] = []
        for i, m in enumerate(moves):
            if m["type"] == "arc" and i > 0:  # sample arcs: a kidney has only 4 vertices
                p = moves[i - 1]
                a0 = math.atan2(p["y"] - m["cy"], p["x"] - m["cx"])
                a1 = math.atan2(m["y"] - m["cy"], m["x"] - m["cx"])
                r = math.hypot(m["x"] - m["cx"], m["y"] - m["cy"])
                sw = (a1 - a0) % (2 * math.pi) if m["dir"] == "ccw" else -((a0 - a1) % (2 * math.pi))
                pts += [(m["cx"] + r * math.cos(a0 + sw * k / 8), m["cy"] + r * math.sin(a0 + sw * k / 8)) for k in range(1, 8)]
            pts.append((m["x"], m["y"]))
        area = 0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                         for i in range(len(pts)))
        if area >= 0:
            return moves
        rev = [{"type": "start", "x": moves[-1]["x"], "y": moves[-1]["y"]}]
        for i in range(len(moves) - 1, 0, -1):
            m = moves[i]
            prev = moves[i - 1]
            if m["type"] == "arc":
                rev.append({"type": "arc", "x": prev["x"], "y": prev["y"], "cx": m["cx"], "cy": m["cy"],
                            "dir": "cw" if m["dir"] == "ccw" else "ccw"})
            else:
                rev.append({"type": "line", "x": prev["x"], "y": prev["y"]})
        return rev

    def _rect_moves(xa: float, ya: float, xb: float, yb: float) -> list[dict]:
        return [{"type": "start", "x": xa, "y": ya}, {"type": "line", "x": xb, "y": ya}, {"type": "line", "x": xb, "y": yb},
                {"type": "line", "x": xa, "y": yb}, {"type": "line", "x": xa, "y": ya}]

    def _contour_op(feat_id: str, face: str, title: str, comment: str, lbls: list[int], mode: str, path: list[dict],
                    depth: float, max_dia: float, desc: str) -> None:
        tool, is_ph = resolver.endmill(max_dia, depth, desc)
        cp = compute_cutting_params(kind="pocket_rect", material_group=mat_grp, diameter_mm=tool.diameter_mm,
                                    flutes=tool.flutes, profile=profile)
        tnum = _register_tool(tool, is_ph, cp.rpm, cp.feed)
        steps, z = [], 0.0
        while z > -depth + 1e-6:
            z = max(z - cp.stepdown, -depth)
            steps.append(round(z, 3))
        # ISO lead-in: approach the start point square to the first move, from the side the cutter works on
        p0, m1 = path[0], path[1]
        if m1["type"] == "arc":
            sgn = 1 if m1["dir"] == "ccw" else -1
            rx, ry = p0["x"] - m1["cx"], p0["y"] - m1["cy"]
            tx, ty = -sgn * ry, sgn * rx
        else:
            tx, ty = m1["x"] - p0["x"], m1["y"] - p0["y"]
        tl = math.hypot(tx, ty) or 1.0
        left = (-ty / tl, tx / tl)
        side = 1.0 if mode == "pocket" else -1.0  # CCW path: pocket material side is left (G41), island right (G42)
        off = tool.diameter_mm / 2 + 1.0
        path = [{**p0, "ax": round(p0["x"] + side * left[0] * off, 3), "ay": round(p0["y"] + side * left[1] * off, 3)}] + path[1:]
        operations.append(MachiningOperation(
            kind="contour", title=title, comment=comment, feature_id=feat_id, face=face,
            tool_id="T99" if is_ph else tool.id, tool_number=tnum, tool_description=tool.name,
            tool_diameter_mm=tool.diameter_mm, is_placeholder_tool=is_ph, rpm=cp.rpm, feed=cp.feed,
            plunge_feed=cp.plunge_feed, finish_feed=cp.finish_feed, depth=round(depth, 3), stepdown=cp.stepdown,
            surface_z=0.0, contour_lbls=lbls, contour_mode=mode, contour_path=path, depth_steps=steps,
            side_allowance_expr="+0.2", floor_allowance_expr="+0.2"))

    for feat in setup_features:
        if feat.face not in ("top", "bottom"):
            continue
        fr_ = frs[feat.face]
        (fu0, fu1), (fv0, fv1) = fr_.u_range, fr_.v_range
        if type(feat).__name__ == "StepCut":
            m = 12.0  # open edges: the boundary runs past the stock so the cutter clears them
            xa = feat.x_min - m if feat.x_min <= fu0 + 1e-6 else feat.x_min
            xb = feat.x_max + m if feat.x_max >= fu1 - 1e-6 else feat.x_max
            ya = feat.y_min - m if feat.y_min <= fv0 + 1e-6 else feat.y_min
            yb = feat.y_max + m if feat.y_max >= fv1 - 1e-6 else feat.y_max
            path = _rect_moves(xa, ya, xb, yb)
            lbl = _contour_lbl(f"STAP {feat.id} (open kamer)", "RL", path)
            max_dia = 2 * feat.corner_radius if feat.corner_radius > 0 else min(xb - xa, yb - ya)
            _contour_op(feat.id, feat.face, f"STAP {feat.id} UITRUIMEN (SL)", f"Open stap diepte {feat.depth:g} mm",
                        [lbl], "pocket", path, float(feat.depth), max_dia, f"Vingerfrees stap {feat.id}")
            if feat.corner_radius <= 0 and (xa > fu0 or xb < fu1) and (ya > fv0 or yb < fv1):
                warnings.append(f"Stap {feat.id}: scherpe binnenhoek (R0) - de frees laat een radius achter.")
        elif isinstance(feat, Contour) and feat.mode == "island":
            path = [{"type": "start", "x": feat.start_x, "y": feat.start_y}] + [g.model_dump(exclude_none=True)
                                                                                for g in feat.segments]
            r_lim, sharp = feat.tool_limit()
            max_dia = 2 * r_lim if (r_lim and not sharp) else 20.0
            frame_m = max(12.0, max_dia)
            outer = _rect_moves(fu0 - frame_m, fv0 - frame_m, fu1 + frame_m, fv1 + frame_m)
            l_out = _contour_lbl(f"EILAND {feat.id}: KADER (kamer rond het werkstuk)", "RL", outer)
            l_isl = _contour_lbl(f"EILAND {feat.id}: CONTOUR", "RR", _ccw(path))
            if sharp:
                warnings.append(f"Eiland {feat.id}: {sharp} scherpe binnenhoek(en) rond het eiland - frees laat radius achter.")
            _contour_op(feat.id, feat.face, f"EILAND {feat.id} VRIJFREZEN (SL)",
                        f"Omgeving {float(feat.depth):g} mm verlagen, eiland blijft staan", [l_out, l_isl], "island",
                        _ccw(path), float(feat.depth), max_dia, f"Vingerfrees eiland {feat.id}")
    for feat in setup_features:
        if isinstance(feat, Contour) and feat.mode == "pocket" and feat.face in ("top", "bottom"):
            depth_c, through_c = _feature_depth(feat)
            eff = depth_c + (0.5 if through_c else 0.0)
            path = _ccw([{"type": "start", "x": feat.start_x, "y": feat.start_y}] +
                        [g.model_dump(exclude_none=True) for g in feat.segments])
            r_lim, sharp = feat.tool_limit()
            x0c, y0c, x1c, y1c = feat.bbox()
            max_dia = 2 * r_lim if (r_lim and not sharp) else 0.4 * min(x1c - x0c, y1c - y0c)
            if sharp:
                warnings.append(f"Contourkamer {feat.id}: {sharp} scherpe binnenhoek(en) - frees laat radius achter.")
            lbl = _contour_lbl(f"CONTOURKAMER {feat.id}", "RL", path)
            _contour_op(feat.id, feat.face, f"CONTOURKAMER {feat.id} (SL)", f"Diepte {eff:g} mm", [lbl], "pocket",
                        path, eff, max_dia, f"Vingerfrees contourkamer {feat.id}")

    # --- 2. 2.5D Milling features (pockets & slots) ---
    for feat in setup_features:
        tp = _tilted_plane_for_face(spec, feat.face, profile.supports_tilted_planes)
        if isinstance(feat, PocketRect):
            depth, through = _feature_depth(feat)
            eff_depth = depth + (0.5 if through else 0.0)
            max_dia = 2.0 * feat.corner_radius if feat.corner_radius > 0 else min(feat.length_x, feat.width_y) * 0.4
            if feat.corner_radius <= 0:
                warnings.append(f"Pocket {feat.id} heeft scherpe binnenhoeken (R0): frees laat binnenradius achter.")
            tool, is_ph = resolver.endmill(max_dia, eff_depth, f"Vingerfrees kamer {feat.id}")
            cp = compute_cutting_params(
                kind="pocket_rect", material_group=mat_grp, diameter_mm=tool.diameter_mm,
                flutes=tool.flutes, profile=profile,
            )
            tnum = _register_tool(tool, is_ph, cp.rpm, cp.feed)
            for idx_pos, (cx, cy) in enumerate(feat.positions(), 1):
                suffix = f" #{idx_pos}" if len(feat.positions()) > 1 else ""
                # Roughing pass (Q215=+1, allowance +Q3)
                operations.append(
                    MachiningOperation(
                        kind="pocket_rect",
                        title=f"VOORFREZEN RECHTH. KAMER {feat.id}{suffix}",
                        comment=f"{feat.length_x:g}x{feat.width_y:g} R{feat.corner_radius:g} diepte {eff_depth:g} mm",
                        feature_id=feat.id,
                        face=feat.face,
                        tilted_plane=tp,
                        tool_id="T99" if is_ph else tool.id,
                        tool_number=tnum,
                        tool_description=tool.name,
                        tool_diameter_mm=tool.diameter_mm,
                        is_placeholder_tool=is_ph,
                        rpm=cp.rpm,
                        feed=cp.feed,
                        plunge_feed=cp.plunge_feed,
                        finish_feed=cp.finish_feed,
                        machining_op=1,
                        length_x=feat.length_x,
                        width_y=feat.width_y,
                        corner_radius=feat.corner_radius,
                        rotation_deg=feat.rotation_deg,
                        side_allowance_expr="+Q3",
                        floor_allowance_expr="+Q3",
                        depth=round(eff_depth, 3),
                        stepdown=cp.stepdown,
                        surface_z=0.0,
                        center_x=round(cx, 3),
                        center_y=round(cy, 3),
                    )
                )
                # Finishing pass (Q215=+2, allowance +0)
                operations.append(
                    MachiningOperation(
                        kind="pocket_rect",
                        title=f"NAFREZEN RECHTH. KAMER {feat.id}{suffix}",
                        comment="Nafrezen wand + bodem op eindmaat",
                        feature_id=feat.id,
                        face=feat.face,
                        tilted_plane=tp,
                        tool_id="T99" if is_ph else tool.id,
                        tool_number=tnum,
                        tool_description=tool.name,
                        tool_diameter_mm=tool.diameter_mm,
                        is_placeholder_tool=is_ph,
                        rpm=cp.rpm,
                        feed=cp.finish_feed,
                        plunge_feed=cp.plunge_feed,
                        finish_feed=cp.finish_feed,
                        machining_op=2,
                        length_x=feat.length_x,
                        width_y=feat.width_y,
                        corner_radius=feat.corner_radius,
                        rotation_deg=feat.rotation_deg,
                        side_allowance_expr="+0",
                        floor_allowance_expr="+0",
                        depth=round(eff_depth, 3),
                        stepdown=round(eff_depth, 3),
                        surface_z=0.0,
                        center_x=round(cx, 3),
                        center_y=round(cy, 3),
                    )
                )

        elif isinstance(feat, PocketCircle):
            depth, through = _feature_depth(feat)
            eff_depth = depth + (0.5 if through else 0.0)
            max_dia = feat.diameter * 0.85
            tool, is_ph = resolver.endmill(max_dia, eff_depth, f"Vingerfrees ronde kamer {feat.id}")
            cp = compute_cutting_params(
                kind="pocket_circle", material_group=mat_grp, diameter_mm=tool.diameter_mm,
                flutes=tool.flutes, profile=profile,
            )
            tnum = _register_tool(tool, is_ph, cp.rpm, cp.feed)
            for idx_pos, (cx, cy) in enumerate(feat.positions(), 1):
                suffix = f" #{idx_pos}" if len(feat.positions()) > 1 else ""
                operations.append(
                    MachiningOperation(
                        kind="pocket_circle",
                        title=f"VOORFREZEN RONDE KAMER {feat.id}{suffix}",
                        comment=f"Ø{feat.diameter:g} diepte {eff_depth:g} mm",
                        feature_id=feat.id,
                        face=feat.face,
                        tilted_plane=tp,
                        tool_id="T99" if is_ph else tool.id,
                        tool_number=tnum,
                        tool_description=tool.name,
                        tool_diameter_mm=tool.diameter_mm,
                        is_placeholder_tool=is_ph,
                        rpm=cp.rpm,
                        feed=cp.feed,
                        plunge_feed=cp.plunge_feed,
                        finish_feed=cp.finish_feed,
                        machining_op=1,
                        diameter=feat.diameter,
                        side_allowance_expr="+Q3",
                        floor_allowance_expr="+Q3",
                        depth=round(eff_depth, 3),
                        stepdown=cp.stepdown,
                        surface_z=0.0,
                        center_x=round(cx, 3),
                        center_y=round(cy, 3),
                    )
                )
                operations.append(
                    MachiningOperation(
                        kind="pocket_circle",
                        title=f"NAFREZEN RONDE KAMER {feat.id}{suffix}",
                        comment="Nafrezen op eindmaat",
                        feature_id=feat.id,
                        face=feat.face,
                        tilted_plane=tp,
                        tool_id="T99" if is_ph else tool.id,
                        tool_number=tnum,
                        tool_description=tool.name,
                        tool_diameter_mm=tool.diameter_mm,
                        is_placeholder_tool=is_ph,
                        rpm=cp.rpm,
                        feed=cp.finish_feed,
                        plunge_feed=cp.plunge_feed,
                        finish_feed=cp.finish_feed,
                        machining_op=2,
                        diameter=feat.diameter,
                        side_allowance_expr="+0",
                        floor_allowance_expr="+0",
                        depth=round(eff_depth, 3),
                        stepdown=round(eff_depth, 3),
                        surface_z=0.0,
                        center_x=round(cx, 3),
                        center_y=round(cy, 3),
                    )
                )

        elif isinstance(feat, Slot):
            depth, through = _feature_depth(feat)
            eff_depth = depth + (0.5 if through else 0.0)
            tool, is_ph = resolver.endmill(feat.width, eff_depth, f"Vingerfrees sleuf {feat.id}")
            cp = compute_cutting_params(
                kind="slot", material_group=mat_grp, diameter_mm=tool.diameter_mm,
                flutes=tool.flutes, profile=profile,
            )
            tnum = _register_tool(tool, is_ph, cp.rpm, cp.feed)
            cx = (feat.start_x + feat.end_x) / 2.0
            cy = (feat.start_y + feat.end_y) / 2.0
            rot = math.degrees(math.atan2(feat.end_y - feat.start_y, feat.end_x - feat.start_x))
            total_len = feat.length + feat.width  # Heidenhain CYCL 253 Q218 = overall slot length
            operations.append(
                MachiningOperation(
                    kind="slot",
                    title=f"SLEUF FREZEN {feat.id}",
                    comment=f"Breedte {feat.width:g} mm, lengte {total_len:.2f} mm, diepte {eff_depth:g} mm",
                    feature_id=feat.id,
                    face=feat.face,
                    tilted_plane=tp,
                    tool_id="T99" if is_ph else tool.id,
                    tool_number=tnum,
                    tool_description=tool.name,
                    tool_diameter_mm=tool.diameter_mm,
                    is_placeholder_tool=is_ph,
                    rpm=cp.rpm,
                    feed=cp.feed,
                    plunge_feed=cp.plunge_feed,
                    finish_feed=cp.finish_feed,
                    machining_op=0,
                    length=round(total_len, 3),
                    width=round(feat.width, 3),
                    rotation_deg=round(rot, 3),
                    side_allowance_expr="+0",
                    floor_allowance_expr="+0",
                    depth=round(eff_depth, 3),
                    stepdown=cp.stepdown,
                    surface_z=0.0,
                    center_x=round(cx, 3),
                    center_y=round(cy, 3),
                )
            )

    # --- 3. Hole operations (grouped into shared LBL subprograms: spot -> drill/peck -> ream -> tap) ---
    hole_groups: list[dict] = []
    group_index: dict[tuple, dict] = {}
    next_lbl = 10

    for feat in setup_features:
        if not isinstance(feat, Hole):
            continue
        depth, through = _feature_depth(feat)
        drill_d = feat.drill_diameter()
        tight = _is_tight_hole(feat.tolerance) and not feat.thread
        key = (
            feat.face,
            round(feat.diameter, 3),
            round(drill_d, 3),
            round(depth, 3),
            bool(through),
            feat.thread or "",
            round(feat.thread_depth or 0.0, 3),
            feat.tolerance or "",
            bool(tight),
        )
        if key not in group_index:
            lbl = next_lbl
            next_lbl += 10
            if feat.thread:
                desc = f"{feat.thread} TAPGATEN ({feat.face})"
            elif tight:
                desc = f"D{feat.diameter:g} {feat.tolerance} PASGATEN ({feat.face})"
            else:
                desc = f"D{feat.diameter:g} BORINGEN ({feat.face})"
            pat = HolePattern(lbl=lbl, description=desc, face=feat.face, points=[])
            hole_patterns.append(pat)
            grp_entry = {
                "pattern": pat,
                "face": feat.face,
                "tilted_plane": _tilted_plane_for_face(spec, feat.face, profile.supports_tilted_planes),
                "feature_ids": [],
                "diameter": feat.diameter,
                "drill_d": drill_d,
                "depth": depth,
                "through": through,
                "thread": feat.thread,
                "thread_depth": feat.thread_depth,
                "tolerance": feat.tolerance,
                "tight": tight,
                "tip_angle_deg": feat.tip_angle_deg,
            }
            group_index[key] = grp_entry
            hole_groups.append(grp_entry)

        grp_entry = group_index[key]
        grp_entry["feature_ids"].append(feat.id)
        for px, py in feat.positions():
            grp_entry["pattern"].points.append(HolePoint(x=round(px, 3), y=round(py, 3)))

    spot_ops: list[MachiningOperation] = []
    drill_ops: list[MachiningOperation] = []
    ream_ops: list[MachiningOperation] = []
    tap_ops: list[MachiningOperation] = []

    if hole_groups:
        spot_tool, spot_ph = resolver.spot_drill()
        spot_cp = compute_cutting_params(
            kind="spot_drill", material_group=mat_grp, diameter_mm=spot_tool.diameter_mm,
            flutes=spot_tool.flutes, profile=profile,
        )
        spot_tnum = _register_tool(spot_tool, spot_ph, spot_cp.rpm, spot_cp.feed)

        for g in hole_groups:
            pat: HolePattern = g["pattern"]
            fids = ",".join(g["feature_ids"])
            n_pts = len(pat.points)
            tp = g["tilted_plane"]
            depth = g["depth"]
            through = g["through"]
            drill_d = g["drill_d"]

            # 3a. Spot drill
            spot_depth = round(min(2.5, max(0.8, drill_d * 0.30)), 3)
            spot_ops.append(
                MachiningOperation(
                    kind="spot_drill",
                    title=f"CENTERBOREN {n_pts}x {pat.description}",
                    comment=f"Features: {fids} (LBL {pat.lbl})",
                    feature_id=fids,
                    face=g["face"],
                    tilted_plane=tp,
                    tool_id="T99" if spot_ph else spot_tool.id,
                    tool_number=spot_tnum,
                    tool_description=spot_tool.name,
                    tool_diameter_mm=spot_tool.diameter_mm,
                    is_placeholder_tool=spot_ph,
                    rpm=spot_cp.rpm,
                    feed=spot_cp.feed,
                    plunge_feed=spot_cp.plunge_feed,
                    finish_feed=spot_cp.finish_feed,
                    depth=spot_depth,
                    stepdown=spot_depth,
                    surface_z=0.0,
                    dwell_bottom=0.2,
                    pattern_lbl=pat.lbl,
                )
            )

            # 3b. Drill / peck drill (or pre-drill for reamer)
            tip_extra = round(0.3 * drill_d, 3) if (through or g["tip_angle_deg"]) else 0.0
            drill_depth = round(depth + (tip_extra + 1.0 if through else 0.0), 3)
            reach_need = depth + tip_extra + (0.5 if through else 0.0)

            if g["tight"]:
                d_tool, d_ph = resolver.pre_drill_for_reamer(g["diameter"], reach_need)
                d_label = f"VOORBOREN RUIMER Ø{g['diameter']:g}"
                actual_drill_d = d_tool.diameter_mm
            elif g["thread"]:
                d_tool, d_ph = resolver.drill(drill_d, reach_need, f"Kernboor {g['thread']}")
                d_label = f"KERNBOREN {g['thread']} (Ø{drill_d:g})"
                actual_drill_d = drill_d
            else:
                d_tool, d_ph = resolver.drill(drill_d, reach_need, f"Boor Ø{drill_d:g}")
                d_label = f"BOREN Ø{drill_d:g}"
                actual_drill_d = drill_d

            is_deep = drill_depth > 3.0 * actual_drill_d
            d_kind = "peck_drill" if is_deep else "drill"
            d_cp = compute_cutting_params(
                kind=d_kind, material_group=mat_grp, diameter_mm=d_tool.diameter_mm,
                flutes=d_tool.flutes, profile=profile,
            )
            d_tnum = _register_tool(d_tool, d_ph, d_cp.rpm, d_cp.feed)
            drill_ops.append(
                MachiningOperation(
                    kind=d_kind,
                    title=f"{d_label} {n_pts}x",
                    comment=f"Diepte {drill_depth:g} mm ({'doorgaand' if through else 'blind'}), LBL {pat.lbl}",
                    feature_id=fids,
                    face=g["face"],
                    tilted_plane=tp,
                    tool_id="T99" if d_ph else d_tool.id,
                    tool_number=d_tnum,
                    tool_description=d_tool.name,
                    tool_diameter_mm=d_tool.diameter_mm,
                    is_placeholder_tool=d_ph,
                    rpm=d_cp.rpm,
                    feed=d_cp.feed,
                    plunge_feed=d_cp.plunge_feed,
                    finish_feed=d_cp.finish_feed,
                    depth=drill_depth,
                    stepdown=d_cp.stepdown if is_deep else min(drill_depth, d_cp.stepdown),
                    min_stepdown=round(max(1.0, actual_drill_d * 0.5), 3),
                    chip_break_depth=round(max(1.0, d_cp.stepdown), 3),
                    surface_z=0.0,
                    dwell_bottom=0.0,
                    pattern_lbl=pat.lbl,
                )
            )

            # 3c. Ream (tight-fit bores)
            if g["tight"]:
                r_tool, r_ph = resolver.reamer(g["diameter"], depth, g["tolerance"])
                r_cp = compute_cutting_params(
                    kind="ream", material_group=mat_grp, diameter_mm=r_tool.diameter_mm,
                    flutes=r_tool.flutes, profile=profile,
                )
                r_tnum = _register_tool(r_tool, r_ph, r_cp.rpm, r_cp.feed)
                ream_depth = round(depth + (1.0 if through else 0.0), 3)
                ream_ops.append(
                    MachiningOperation(
                        kind="ream",
                        title=f"RUIMEN {n_pts}x Ø{g['diameter']:g} {g['tolerance']}",
                        comment=f"Features: {fids}, LBL {pat.lbl}",
                        feature_id=fids,
                        face=g["face"],
                        tilted_plane=tp,
                        tool_id="T99" if r_ph else r_tool.id,
                        tool_number=r_tnum,
                        tool_description=r_tool.name,
                        tool_diameter_mm=r_tool.diameter_mm,
                        is_placeholder_tool=r_ph,
                        rpm=r_cp.rpm,
                        feed=r_cp.feed,
                        plunge_feed=r_cp.plunge_feed,
                        finish_feed=r_cp.finish_feed,
                        depth=ream_depth,
                        stepdown=ream_depth,
                        surface_z=0.0,
                        dwell_bottom=0.0,
                        pattern_lbl=pat.lbl,
                    )
                )

            # 3d. Tap (threaded holes)
            if g["thread"]:
                parsed = parse_metric_thread(g["thread"])
                pitch = parsed[1] if parsed else 1.25
                tap_depth = round(float(g["thread_depth"] or depth), 3)
                t_tool, t_ph = resolver.tap(g["thread"], tap_depth)
                t_cp = compute_cutting_params(
                    kind="tap", material_group=mat_grp, diameter_mm=t_tool.diameter_mm,
                    flutes=t_tool.flutes, profile=profile, pitch=pitch,
                )
                t_tnum = _register_tool(t_tool, t_ph, t_cp.rpm, t_cp.feed)
                tap_ops.append(
                    MachiningOperation(
                        kind="tap",
                        title=f"DRAADSNIJDEN {n_pts}x {g['thread']}",
                        comment=f"Spoed {pitch:g} mm, draaddiepte {tap_depth:g} mm, LBL {pat.lbl}",
                        feature_id=fids,
                        face=g["face"],
                        tilted_plane=tp,
                        tool_id="T99" if t_ph else t_tool.id,
                        tool_number=t_tnum,
                        tool_description=t_tool.name,
                        tool_diameter_mm=t_tool.diameter_mm,
                        is_placeholder_tool=t_ph,
                        rpm=t_cp.rpm,
                        feed=t_cp.feed,
                        plunge_feed=t_cp.plunge_feed,
                        finish_feed=t_cp.finish_feed,
                        depth=tap_depth,
                        pitch=pitch,
                        surface_z=0.0,
                        pattern_lbl=pat.lbl,
                    )
                )

    operations.extend(spot_ops)
    operations.extend(drill_ops)
    operations.extend(ream_ops)
    operations.extend(tap_ops)

    # --- 4. Complex 3D features -> explicit TODO comment block ---
    for feat in setup_features:
        if isinstance(feat, Complex3D):
            warnings.append(f"Feature {feat.id} (complex_3d) vereist CAM-toolpath en is als TODO opgenomen.")
            operations.append(
                MachiningOperation(
                    kind="complex_3d_todo",
                    title=f"COMPLEX 3D {feat.id}",
                    comment=feat.description[:120],
                    feature_id=feat.id,
                    face=feat.face,
                    skipped_complex_3d=True,
                )
            )

    blocking_errors.extend(resolver.missing_errors)
    warnings.extend(resolver.warnings)

    has_tilted_ops = any(op.tilted_plane is not None for op in operations)
    used_tools = sorted(used_tool_map.values(), key=lambda u: (u.tool_number, u.tool_id))

    return NCPlan(
        setup_index=setup_index,
        setup_label=setup_label,
        material_group=mat_grp,
        blk=blk,
        has_tilted_planes=has_tilted_ops,
        operations=operations,
        hole_patterns=hole_patterns,
        contour_programs=contour_programs,
        used_tools=used_tools,
        safety=SafetyCheckResult(
            passed=len(blocking_errors) == 0,
            blocking_errors=blocking_errors,
            warnings=warnings,
        ),
    )
