"""v6.1 NC verification: replay a Heidenhain Klartext program on a Z-map and compare it with the CAD model.

Not a replacement for the machine simulator, but it catches what must never reach the machine:
  * gouges   - the tool cut below the finished part surface,
  * leftover - material the program leaves standing (missed operations, unreached corners, missing chamfers),
  * rapids   - FMAX moves that run through material,
  * taps     - a tap that goes deeper than the drilled hole.

Scope: 3-axis programs as Fusion's heidenhain.cps posts them (L / CC / C / CR / CP, RL/RR contour
programming, cycles 200/201/203/205/240 drilling, 207/209 tapping, M99 / CYCL CALL, M140, BLK FORM).
Anything outside that scope (tilted planes, datum shift / rotation cycles) is reported as "niet gecontroleerd".
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

SAFE_Z = 100.0
GOUGE_TOL = 0.03      # mm below the finished surface before it counts as a gouge
LEFTOVER_TOL = 0.06   # mm above the finished surface before it counts as leftover
RAPID_TOL = 0.05      # mm of material an FMAX move may touch before it counts as a crash
UNSUPPORTED = ("CYCL DEF 7", "CYCL DEF 10", "CYCL DEF 19",
               "TRANS DATUM", "M128", "FUNCTION TCPM", "CYCL DEF 247")
_PLANE_SPATIAL_RE = re.compile(
    r"\bPLANE\s+SPATIAL\b.*?\bSPA\s*([+-]?\d+(?:\.\d*)?)\s+SPB\s*([+-]?\d+(?:\.\d*)?)\s+SPC\s*([+-]?\d+(?:\.\d*)?)",
    re.I,
)


@dataclass
class Tool:
    number: int
    diameter: float
    corner_radius: float = 0.0
    kind: str = "flat end mill"
    taper_deg: float = 0.0  # chamfer mill: half angle; drills / spot drills: full point angle

    @property
    def radius(self) -> float:
        return self.diameter / 2.0

    def profile(self, d: np.ndarray) -> np.ndarray:
        """Height of the cutting envelope above the tool tip at radial distance d (d <= radius)."""
        k = self.kind
        if "drill" in k or "spot" in k or "center" in k or "countersink" in k:
            half = math.radians((self.taper_deg or 118.0) / 2.0)
            return d / math.tan(half)
        if "chamfer" in k:
            half = math.radians(self.taper_deg or 45.0)
            return d / math.tan(half)
        cr = min(self.corner_radius, self.radius)
        if "ball" in k and cr <= 1e-6:
            cr = self.radius
        if cr > 1e-6:
            r0 = self.radius - cr
            out = np.zeros_like(d)
            m = d > r0
            out[m] = cr - np.sqrt(np.clip(cr * cr - (d[m] - r0) ** 2, 0.0, None))
            return out
        return np.zeros_like(d)


@dataclass
class Move:
    line: int
    op: str
    tool: int
    rapid: bool
    path: list[tuple[float, float, float]]  # tool tip centre points (in active plane frame, or workpiece frame in TCPM)
    plane: tuple[float, float, float] = (0.0, 0.0, 0.0)  # active PLANE SPATIAL / G68.2 (SPA, SPB, SPC) deg
    plane_origin: tuple[float, float, float] = (0.0, 0.0, 0.0)  # optional G68.2 origin shift (X, Y, Z)
    rot_start: tuple[float, float, float] | None = None  # simultaneous 5-axis TCPM start (A, B, C) deg
    rot_end: tuple[float, float, float] | None = None    # simultaneous 5-axis TCPM end (A, B, C) deg


@dataclass
class Program:
    stock_min: tuple[float, float, float] | None = None
    stock_max: tuple[float, float, float] | None = None
    tools: dict[int, Tool] = field(default_factory=dict)
    moves: list[Move] = field(default_factory=list)
    taps: list[dict[str, Any]] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    ops: list[str] = field(default_factory=list)
    has_tilted_planes: bool = False
    has_simultaneous_5ax: bool = False
    planes_used: list[tuple[float, float, float]] = field(default_factory=list)


# ----------------------------------------------------------------------------------------------- parsing
_NUM = r"[+-]?\d+(?:\.\d*)?|[+-]?\.\d+"
_WORD = re.compile(r"\b(I?[XYZABC]|IPA|PA|R|F|Q\d+)\s*=?\s*(" + _NUM + r")")


def _words(text: str) -> dict[str, float]:
    return {k: float(v) for k, v in _WORD.findall(text)}


def _tool_header(line: str) -> Tool | None:
    cleaned = line.strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = ";" + cleaned[1:-1].strip()
    m = re.match(r";\s*T(\d+)\s+D=([+-]?[\d.]+)(?:\s+CR=([+-]?[\d.]+))?(?:\s+TAPER=([\d.]+)deg)?.*-\s*([a-z ]+?)\s*$",
                 cleaned, re.I)
    if not m:
        return None
    return Tool(number=int(m.group(1)), diameter=abs(float(m.group(2))), corner_radius=float(m.group(3) or 0),
                taper_deg=float(m.group(4) or 0), kind=m.group(5).strip().lower())


def _arc_points(start: tuple[float, float, float], centre: tuple[float, float], plane: str, sweep: float,
                end_third: float | None) -> list[tuple[float, float, float]]:
    """Points along an arc (sweep in radians, + = counter-clockwise) around centre in plane XY / XZ / YZ."""
    ax = {"XY": (0, 1, 2), "XZ": (0, 2, 1), "YZ": (1, 2, 0)}[plane]
    p = list(start)
    u0, v0 = p[ax[0]] - centre[0], p[ax[1]] - centre[1]
    r = math.hypot(u0, v0)
    a0 = math.atan2(v0, u0)
    step = 2 * math.acos(max(-1.0, 1 - 0.004 / r)) if r > 0.004 else math.pi / 8
    n = max(2, int(math.ceil(abs(sweep) / max(min(step, math.radians(6)), 1e-3))))
    w0 = p[ax[2]]
    w1 = w0 if end_third is None else end_third
    out = []
    for i in range(1, n + 1):
        t = i / n
        a = a0 + sweep * t
        q = [0.0, 0.0, 0.0]
        q[ax[0]] = centre[0] + r * math.cos(a)
        q[ax[1]] = centre[1] + r * math.sin(a)
        q[ax[2]] = w0 + (w1 - w0) * t
        out.append((q[0], q[1], q[2]))
    return out


def parse_heidenhain(text: str) -> Program:
    prog = Program()
    pos = [0.0, 0.0, SAFE_Z]
    tool = 0
    op = ""
    comp = "R0"
    pole: tuple[float, float] = (0.0, 0.0)
    plane = "XY"
    active_spatial: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rot_abc = [0.0, 0.0, 0.0]
    tcpm_active = False
    cycle: dict[str, Any] | None = None
    run: list[tuple[int, list[tuple[float, float, float]], bool]] = []  # contour run under RL/RR
    run_side = ""
    run_entry: tuple[float, float, float] | None = None

    raw = text.splitlines()
    blocks: list[tuple[int, str]] = []
    i = 0
    while i < len(raw):  # join "~" continued blocks (cycle definitions)
        ln = raw[i].rstrip()
        m_no = re.match(r"^\s*(\d+)\s", ln)
        no = int(m_no.group(1)) if m_no else i + 1  # the TNC block number the operator sees
        while ln.endswith("~") and i + 1 < len(raw):
            i += 1
            ln = ln[:-1] + " " + raw[i].strip()
        blocks.append((no, ln))
        i += 1

    def emit(
        line_no: int,
        pts: list[tuple[float, float, float]],
        rapid: bool,
        r_start: tuple[float, float, float] | None = None,
        r_end: tuple[float, float, float] | None = None,
    ) -> None:
        if comp == "R0":
            prog.moves.append(
                Move(
                    line_no,
                    op,
                    tool,
                    rapid,
                    [tuple(pos)] + pts,  # type: ignore[list-item]
                    plane=active_spatial,
                    rot_start=r_start,
                    rot_end=r_end,
                )
            )
        else:
            run.append((line_no, pts, rapid))

    def flush_run(exit_pt: tuple[float, float, float] | None, line_no: int) -> None:
        nonlocal run, run_entry
        if not run:
            return
        t = prog.tools.get(tool)
        r = t.radius if t else 0.0
        pts = [p for _, seg, _ in run for p in seg]
        centre = offset_path(pts, r, +1 if run_side == "RL" else -1)
        full = ([run_entry] if run_entry else []) + centre + ([exit_pt] if exit_pt else [])
        prog.moves.append(Move(run[0][0], op, tool, all(rp for _, _, rp in run), full, plane=active_spatial))
        run = []
        run_entry = None

    for line_no, ln in blocks:
        body = re.sub(r"^\s*\d+\s+", "", ln)
        s = body.strip()
        if not s:
            continue
        if s.startswith(";"):
            th = _tool_header(s)
            if th:
                prog.tools[th.number] = th
            continue
        if s.startswith("*"):
            op = s.lstrip("* -").strip()
            prog.ops.append(op)
            continue
        s_up = s.upper()
        if s_up.startswith("PLANE RESET"):
            if comp != "R0":
                flush_run(None, line_no)
                comp = "R0"
            active_spatial = (0.0, 0.0, 0.0)
            rot_abc = [0.0, 0.0, 0.0]
            pos[2] = SAFE_Z
            continue
        if "FUNCTION RESET TCPM" in s_up or re.search(r"\bM129\b", s_up):
            tcpm_active = False
            continue
        if "FUNCTION TCPM" in s_up or re.search(r"\bM128\b", s_up):
            tcpm_active = True
            prog.has_simultaneous_5ax = True
            prog.unsupported.append(f"regel {line_no}: {s[:60]}")
            # Allow L blocks with M128 on the same line to still be parsed for 5-axis backplot
            if not (s.startswith("L ") or s == "L" or s.startswith("L\t")):
                continue
        m_pl = _PLANE_SPATIAL_RE.search(s)
        if m_pl:
            if comp != "R0":
                flush_run(None, line_no)
                comp = "R0"
            active_spatial = (float(m_pl.group(1)), float(m_pl.group(2)), float(m_pl.group(3)))
            rot_abc = [active_spatial[0], active_spatial[1], active_spatial[2]]
            if any(abs(a) > 1e-4 for a in active_spatial):
                prog.has_tilted_planes = True
                if active_spatial not in prog.planes_used:
                    prog.planes_used.append(active_spatial)
            pos[2] = SAFE_Z
            continue
        if any(u in s for u in UNSUPPORTED):
            prog.unsupported.append(f"regel {line_no}: {s[:60]}")
            continue
        if s.startswith("BLK FORM 0.1"):
            w = _words(s)
            prog.stock_min = (w.get("X", 0.0), w.get("Y", 0.0), w.get("Z", 0.0))
            continue
        if s.startswith("BLK FORM 0.2"):
            w = _words(s)
            prog.stock_max = (w.get("X", 0.0), w.get("Y", 0.0), w.get("Z", 0.0))
            continue
        if s.startswith("TOOL CALL"):
            m = re.match(r"TOOL CALL\s+(\d+)", s)
            if m:
                tool = int(m.group(1))
                pos[2] = SAFE_Z
            continue
        if s.startswith("CYCL DEF"):
            m = re.match(r"CYCL DEF\s+(\d+)", s)
            q = {k: v for k, v in _words(s).items() if k.startswith("Q")}
            cycle = {"no": int(m.group(1)) if m else 0, **q}
            continue
        rapid = "FMAX" in s
        call = " M99" in f" {s}" or s.startswith("CYCL CALL")
        if s.startswith("L ") or s == "L" or s.startswith("L\t"):
            if "M140" in s:
                if comp != "R0":
                    flush_run(None, line_no)
                    comp = "R0"
                pos[2] = SAFE_Z
                continue
            w = _words(s)
            new = list(pos)
            for k, idx in (("X", 0), ("Y", 1), ("Z", 2)):
                if k in w:
                    new[idx] = w[k]
                if "I" + k in w:
                    new[idx] = pos[idx] + w["I" + k]
            old_rot = tuple(rot_abc)
            new_rot = list(rot_abc)
            has_rot_word = False
            for k, idx in (("A", 0), ("B", 1), ("C", 2)):
                if k in w:
                    new_rot[idx] = w[k]
                    has_rot_word = True
                if "I" + k in w:
                    new_rot[idx] = rot_abc[idx] + w["I" + k]
                    has_rot_word = True
            if has_rot_word and any(abs(a) > 1e-4 for a in new_rot):
                prog.has_simultaneous_5ax = True
            r_start = old_rot if (tcpm_active or has_rot_word) else None
            r_end = tuple(new_rot) if (tcpm_active or has_rot_word) else None
            want = "RL" if re.search(r"\bRL\b", s) else "RR" if re.search(r"\bRR\b", s) else \
                "R0" if re.search(r"\bR0\b", s) else comp
            if want != comp:
                if comp == "R0":  # activation: the run starts at the compensated end point
                    run_entry = tuple(pos)  # type: ignore[assignment]
                    run_side = want
                    comp = want
                    emit(line_no, [tuple(new)], rapid, r_start, r_end)  # type: ignore[list-item]
                    pos[:] = new
                    rot_abc[:] = new_rot
                    continue
                flush_run(tuple(new), line_no)  # type: ignore[arg-type]
                comp = want
                pos[:] = new
                rot_abc[:] = new_rot
                if want != "R0":
                    run_entry, run_side = tuple(pos), want  # type: ignore[assignment]
                if call and cycle:
                    _do_cycle(prog, cycle, pos, tool, op, line_no, active_spatial)
                continue
            if new != pos or (has_rot_word and new_rot != list(old_rot)):
                emit(line_no, [tuple(new)], rapid, r_start, r_end)  # type: ignore[list-item]
                pos[:] = new
                rot_abc[:] = new_rot
            if call and cycle:
                _do_cycle(prog, cycle, pos, tool, op, line_no, active_spatial)
            continue
        if s.startswith("CYCL CALL"):
            if cycle:
                _do_cycle(prog, cycle, pos, tool, op, line_no, active_spatial)
            continue
        if s.startswith("CC"):
            w = _words(s)
            keys = [k for k in ("X", "Y", "Z") if k in w]
            if keys == ["X", "Z"]:
                plane, pole = "XZ", (w["X"], w["Z"])
            elif keys == ["Y", "Z"]:
                plane, pole = "YZ", (w["Y"], w["Z"])
            else:
                plane, pole = "XY", (w.get("X", pos[0]), w.get("Y", pos[1]))
            continue
        if s.startswith("CP"):
            w = _words(s)
            sweep = math.radians(w.get("IPA", 0.0))
            third_key = {"XY": "Z", "XZ": "Y", "YZ": "X"}[plane]
            third_idx = {"X": 0, "Y": 1, "Z": 2}[third_key]
            end3 = w.get(third_key)
            if end3 is None and "I" + third_key in w:
                end3 = pos[third_idx] + w["I" + third_key]
            pts = _arc_points(tuple(pos), pole, plane, sweep, end3)  # type: ignore[arg-type]
            emit(line_no, pts, rapid)
            pos[:] = list(pts[-1])
            continue
        if s.startswith("CR") or (s.startswith("C ") and "DR" in s):
            w = _words(s)
            ccw = "DR+" in s.replace(" ", "")
            end = [w.get("X", pos[0]), w.get("Y", pos[1]), w.get("Z", pos[2])]
            if s.startswith("CR"):
                rad = w.get("R", 0.0)
                centre = _cr_centre(pos, end, rad, ccw)
            else:
                centre = pole
            a0 = math.atan2(pos[1] - centre[1], pos[0] - centre[0])
            a1 = math.atan2(end[1] - centre[1], end[0] - centre[0])
            sweep = a1 - a0
            if ccw and sweep <= 1e-9:
                sweep += 2 * math.pi
            if not ccw and sweep >= -1e-9:
                sweep -= 2 * math.pi
            pts = _arc_points(tuple(pos), centre, "XY", sweep, end[2])  # type: ignore[arg-type]
            pts[-1] = (end[0], end[1], end[2])
            emit(line_no, pts, rapid)
            pos[:] = end
            continue
    if comp != "R0":
        flush_run(None, len(blocks))
    return prog


def _is_iso_gcode(text: str) -> bool:
    """Detect ISO G-code (Fanuc / Haas / LinuxCNC / Generic ISO) vs Heidenhain Klartext."""
    head = text[:8000]
    if re.search(r"\b(BEGIN\s+PGM|BLK\s+FORM|TOOL\s+CALL|PLANE\s+SPATIAL|CYCL\s+DEF)\b", head, re.I):
        return False
    return bool(re.search(r"(^|\s)(G0?[0123]|G68\.2|G8[1234]|M0?6)\b", head, re.I | re.M))


_ISO_WORD_RE = re.compile(r"([GMXYZABCIJKRFSTPQ])\s*([+-]?\d+(?:\.\d*)?|[+-]?\.\d+)", re.I)
_ISO_STOCK_RE = re.compile(
    r"STOCK/BLOCK,\s*([+-]?[\d.]+),\s*([+-]?[\d.]+),\s*([+-]?[\d.]+),\s*([+-]?[\d.]+),\s*([+-]?[\d.]+),\s*([+-]?[\d.]+)",
    re.I,
)
_ISO_BLK_MINMAX_RE = re.compile(
    r"MIN\s+X([+-]?[\d.]+)\s+Y([+-]?[\d.]+)\s+Z([+-]?[\d.]+).*?MAX\s+X([+-]?[\d.]+)\s+Y([+-]?[\d.]+)\s+Z([+-]?[\d.]+)",
    re.I,
)


def parse_iso_gcode(text: str) -> Program:
    """Parse Fanuc / Haas / Generic ISO G-code (3-axis, G68.2/G69 3+2, and G43.4 5-axis TCPM)."""
    prog = Program()
    pos = [0.0, 0.0, SAFE_Z]
    rot_abc = [0.0, 0.0, 0.0]
    tool = 0
    op = ""
    motion = 0  # 0=G0, 1=G1, 2=G2, 3=G3
    plane = "XY"
    abs_mode = True
    unit_scale = 1.0
    comp = "R0"
    active_spatial: tuple[float, float, float] = (0.0, 0.0, 0.0)
    plane_origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    tcpm_active = False
    canned: dict[str, float] | None = None  # {"code": 81|82|83|84, "r": float, "z": float}
    run: list[tuple[int, list[tuple[float, float, float]], bool]] = []
    run_side = ""
    run_entry: tuple[float, float, float] | None = None

    def emit(
        line_no: int,
        pts: list[tuple[float, float, float]],
        rapid: bool,
        r_start: tuple[float, float, float] | None = None,
        r_end: tuple[float, float, float] | None = None,
    ) -> None:
        if comp == "R0":
            prog.moves.append(
                Move(
                    line_no,
                    op,
                    tool,
                    rapid,
                    [tuple(pos)] + pts,  # type: ignore[list-item]
                    plane=active_spatial,
                    plane_origin=plane_origin,
                    rot_start=r_start,
                    rot_end=r_end,
                )
            )
        else:
            run.append((line_no, pts, rapid))

    def flush_run(exit_pt: tuple[float, float, float] | None) -> None:
        nonlocal run, run_entry
        if not run:
            return
        t = prog.tools.get(tool)
        r = t.radius if t else 0.0
        pts = [p for _, seg, _ in run for p in seg]
        centre = offset_path(pts, r, +1 if run_side == "RL" else -1)
        full = ([run_entry] if run_entry else []) + centre + ([exit_pt] if exit_pt else [])
        prog.moves.append(
            Move(
                run[0][0],
                op,
                tool,
                all(rp for _, _, rp in run),
                full,
                plane=active_spatial,
                plane_origin=plane_origin,
            )
        )
        run = []
        run_entry = None

    for idx_line, raw in enumerate(text.splitlines(), 1):
        line_s = raw.strip()
        if not line_s or line_s == "%":
            continue
        m_n = re.match(r"^N(\d+)\s*", line_s, re.I)
        line_no = int(m_n.group(1)) if m_n else idx_line
        body = line_s[m_n.end():] if m_n else line_s

        # Extract parenthesized / semicolon comments for tool headers, stock box, and operation names
        comments: list[str] = []
        for mc in re.finditer(r"\(([^)]*)\)", body):
            comments.append(mc.group(1).strip())
        body_nc = re.sub(r"\([^)]*\)", " ", body)
        if ";" in body_nc:
            semi_idx = body_nc.index(";")
            comments.append(body_nc[semi_idx + 1:].strip())
            body_nc = body_nc[:semi_idx]

        for c in comments:
            if not c:
                continue
            th = _tool_header(f";{c}")
            if th:
                prog.tools[th.number] = th
                continue
            m_sb = _ISO_STOCK_RE.search(c)
            if m_sb:
                lx, ly, lz, ox, oy, oz = (float(m_sb.group(i)) for i in range(1, 7))
                prog.stock_min = (-ox, -oy, -oz)
                prog.stock_max = (lx - ox, ly - oy, lz - oz)
                continue
            m_mm = _ISO_BLK_MINMAX_RE.search(c)
            if m_mm:
                prog.stock_min = (float(m_mm.group(1)), float(m_mm.group(2)), float(m_mm.group(3)))
                prog.stock_max = (float(m_mm.group(4)), float(m_mm.group(5)), float(m_mm.group(6)))
                continue
            if not body_nc.strip() and not c.upper().startswith(("GEGENEREERD", "NC-CONTROLE", "WAARSCHUWING", "T")):
                op = c
                if op not in prog.ops:
                    prog.ops.append(op)

        code = body_nc.strip()
        if not code:
            continue

        words_list = [(k.upper(), float(v)) for k, v in _ISO_WORD_RE.findall(code)]
        if not words_list:
            continue
        g_codes = [round(v, 2) for k, v in words_list if k == "G"]
        m_codes = [int(round(v)) for k, v in words_list if k == "M"]
        w: dict[str, float] = {}
        for k, v in words_list:
            if k not in ("G", "M"):
                w[k] = v

        # Units / positioning / plane
        if 20.0 in g_codes:
            unit_scale = 25.4
        elif 21.0 in g_codes:
            unit_scale = 1.0
        if 90.0 in g_codes:
            abs_mode = True
        elif 91.0 in g_codes:
            abs_mode = False
        if 17.0 in g_codes:
            plane = "XY"
        elif 18.0 in g_codes:
            plane = "XZ"
        elif 19.0 in g_codes:
            plane = "YZ"

        # Tool change
        if "T" in w and (6 in m_codes or len(g_codes) == 0):
            if comp != "R0":
                flush_run(None)
                comp = "R0"
            tool = int(round(w["T"]))
            pos[2] = SAFE_Z
            continue

        # Machine home / reference retract (G28 / G53)
        if 28.0 in g_codes or 53.0 in g_codes:
            if comp != "R0":
                flush_run(None)
                comp = "R0"
            if "Z" in w:
                pos[2] = SAFE_Z
            continue

        # 3+2 Tilted Working Plane: G68.2 X.. Y.. Z.. I.. J.. K.. / G69 cancel
        if 68.2 in g_codes:
            if comp != "R0":
                flush_run(None)
                comp = "R0"
            active_spatial = (w.get("I", 0.0), w.get("J", 0.0), w.get("K", 0.0))
            plane_origin = (
                w.get("X", 0.0) * unit_scale,
                w.get("Y", 0.0) * unit_scale,
                w.get("Z", 0.0) * unit_scale,
            )
            rot_abc = [active_spatial[0], active_spatial[1], active_spatial[2]]
            if any(abs(a) > 1e-4 for a in active_spatial):
                prog.has_tilted_planes = True
                if active_spatial not in prog.planes_used:
                    prog.planes_used.append(active_spatial)
            pos[2] = SAFE_Z
            continue
        if 69.0 in g_codes:
            if comp != "R0":
                flush_run(None)
                comp = "R0"
            active_spatial = (0.0, 0.0, 0.0)
            plane_origin = (0.0, 0.0, 0.0)
            rot_abc = [0.0, 0.0, 0.0]
            pos[2] = SAFE_Z
            continue

        # Simultaneous 5-axis TCPM (G43.4 / G43.5) / cancel (G49)
        if 43.4 in g_codes or 43.5 in g_codes:
            tcpm_active = True
            prog.has_simultaneous_5ax = True
            prog.unsupported.append(f"regel {line_no}: {code[:60]}")
        elif 49.0 in g_codes:
            tcpm_active = False

        # Canned cycles (G80 cancel; G81/G82/G83 drilling; G84 tapping)
        if 80.0 in g_codes:
            canned = None
            continue
        for cyc_code in (81.0, 82.0, 83.0, 84.0):
            if cyc_code in g_codes:
                canned = {
                    "code": cyc_code,
                    "r": w.get("R", 2.0) * unit_scale,
                    "z": w.get("Z", pos[2] / unit_scale) * unit_scale,
                }
                break

        if 0.0 in g_codes:
            motion = 0
        elif 1.0 in g_codes:
            motion = 1
        elif 2.0 in g_codes:
            motion = 2
        elif 3.0 in g_codes:
            motion = 3

        # Cutter compensation (G41=RL, G42=RR, G40=R0)
        want = "RL" if 41.0 in g_codes else "RR" if 42.0 in g_codes else "R0" if 40.0 in g_codes else comp

        has_xyz = any(k in w for k in ("X", "Y", "Z"))
        has_rot = any(k in w for k in ("A", "B", "C"))
        if not has_xyz and not has_rot and canned is None:
            continue

        new = list(pos)
        for k, idx_ax in (("X", 0), ("Y", 1), ("Z", 2)):
            if k in w:
                val = w[k] * unit_scale
                new[idx_ax] = val if abs_mode else pos[idx_ax] + val

        old_rot = tuple(rot_abc)
        new_rot = list(rot_abc)
        for k, idx_ax in (("A", 0), ("B", 1), ("C", 2)):
            if k in w:
                new_rot[idx_ax] = w[k] if abs_mode else rot_abc[idx_ax] + w[k]
        if has_rot and any(abs(a) > 1e-4 for a in new_rot):
            prog.has_simultaneous_5ax = True
        r_start = old_rot if (tcpm_active or has_rot) else None
        r_end = tuple(new_rot) if (tcpm_active or has_rot) else None

        # Active canned cycle execution at (X, Y)
        if canned is not None and has_xyz:
            cx, cy = new[0], new[1]
            r_z = w["R"] * unit_scale if "R" in w else canned["r"]
            bot_z = w["Z"] * unit_scale if "Z" in w else canned["z"]
            canned["r"], canned["z"] = r_z, bot_z
            if canned["code"] == 84.0:
                prog.taps.append({"line": line_no, "op": op, "tool": tool, "x": cx, "y": cy, "z": bot_z,
                                  "plane": active_spatial})
            else:
                prog.moves.append(
                    Move(
                        line_no,
                        op,
                        tool,
                        False,
                        [(cx, cy, r_z), (cx, cy, bot_z)],
                        plane=active_spatial,
                        plane_origin=plane_origin,
                    )
                )
            pos[0], pos[1], pos[2] = cx, cy, max(pos[2], r_z)
            continue

        if want != comp:
            if comp == "R0":
                run_entry = tuple(pos)  # type: ignore[assignment]
                run_side = want
                comp = want
                emit(line_no, [tuple(new)], motion == 0, r_start, r_end)  # type: ignore[list-item]
                pos[:] = new
                rot_abc[:] = new_rot
                continue
            flush_run(tuple(new))  # type: ignore[arg-type]
            comp = want
            pos[:] = new
            rot_abc[:] = new_rot
            if want != "R0":
                run_entry, run_side = tuple(pos), want  # type: ignore[assignment]
            continue

        if motion in (2, 3) and has_xyz:
            ccw = motion == 3
            if "R" in w:
                centre = _cr_centre(pos, new, w["R"] * unit_scale, ccw)
                arc_plane = "XY"
            else:
                if plane == "XZ":
                    centre = (pos[0] + w.get("I", 0.0) * unit_scale, pos[2] + w.get("K", 0.0) * unit_scale)
                    arc_plane = "XZ"
                elif plane == "YZ":
                    centre = (pos[1] + w.get("J", 0.0) * unit_scale, pos[2] + w.get("K", 0.0) * unit_scale)
                    arc_plane = "YZ"
                else:
                    centre = (pos[0] + w.get("I", 0.0) * unit_scale, pos[1] + w.get("J", 0.0) * unit_scale)
                    arc_plane = "XY"
            ax_p = {"XY": (0, 1, 2), "XZ": (0, 2, 1), "YZ": (1, 2, 0)}[arc_plane]
            a0 = math.atan2(pos[ax_p[1]] - centre[1], pos[ax_p[0]] - centre[0])
            a1 = math.atan2(new[ax_p[1]] - centre[1], new[ax_p[0]] - centre[0])
            sweep = a1 - a0
            if ccw and sweep <= 1e-9:
                sweep += 2 * math.pi
            if not ccw and sweep >= -1e-9:
                sweep -= 2 * math.pi
            pts = _arc_points(tuple(pos), centre, arc_plane, sweep, new[ax_p[2]])  # type: ignore[arg-type]
            pts[-1] = (new[0], new[1], new[2])
            emit(line_no, pts, False, r_start, r_end)
            pos[:] = new
            rot_abc[:] = new_rot
            continue

        if new != pos or (has_rot and new_rot != list(old_rot)):
            emit(line_no, [tuple(new)], motion == 0, r_start, r_end)  # type: ignore[list-item]
            pos[:] = new
            rot_abc[:] = new_rot

    if comp != "R0":
        flush_run(None)
    return prog


def parse_nc_program(text: str) -> Program:
    """Auto-detect dialect (Heidenhain Klartext vs Fanuc/Haas/Generic ISO G-code) and parse."""
    return parse_iso_gcode(text) if _is_iso_gcode(text) else parse_heidenhain(text)


def _cr_centre(p0: list[float], p1: list[float], r: float, ccw: bool) -> tuple[float, float]:
    mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    q = math.hypot(dx, dy)
    h = math.sqrt(max(r * r - (q / 2) ** 2, 0.0))
    nx, ny = -dy / (q or 1), dx / (q or 1)
    # R+ = arc <= 180 deg: centre on the left for a CCW arc, on the right for CW
    sign = (1 if ccw else -1) * (1 if r >= 0 else -1)
    return (mx + sign * h * nx, my + sign * h * ny)


def _do_cycle(
    prog: Program,
    cyc: dict[str, Any],
    pos: list[float],
    tool: int,
    op: str,
    line_no: int,
    active_spatial: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> None:
    surf = float(cyc.get("Q203", 0.0))
    depth = float(cyc.get("Q201", 0.0))
    clear = float(cyc.get("Q200", 2.0))
    no = int(cyc.get("no", 0))
    top = surf + clear
    bottom = surf + (depth if depth < 0 else -depth)
    if no in (207, 209, 206, 17, 18):  # tapping: no material model change, but it must not bottom out
        prog.taps.append({"line": line_no, "op": op, "tool": tool, "x": pos[0], "y": pos[1], "z": bottom,
                          "plane": active_spatial})
        pos[2] = surf + max(clear, float(cyc.get("Q204", clear)))
        return
    if no == 240 and cyc.get("Q343", 0) == 1 and "Q344" in cyc:  # centring to a diameter
        t = prog.tools.get(tool)
        half = math.radians(((t.taper_deg if t else 90.0) or 90.0) / 2)
        bottom = surf - abs(float(cyc["Q344"])) / 2 / math.tan(half)
    prog.moves.append(
        Move(line_no, op, tool, False, [(pos[0], pos[1], top), (pos[0], pos[1], bottom)], plane=active_spatial)
    )
    pos[2] = surf + max(clear, float(cyc.get("Q204", clear)))  # the cycle ends at the 2nd set-up clearance


# ------------------------------------------------------------------------------------- radius compensation
def offset_path(pts: list[tuple[float, float, float]], r: float, side: int) -> list[tuple[float, float, float]]:
    """Tool-centre path of a contour programmed with RL (side=+1) / RR (side=-1): offset by r to that side,
    miter at inside corners, arc at outside corners, loops (concave radii smaller than r) cut out - as a
    TNC does."""
    q: list[tuple[float, float, float]] = []
    for p in pts:
        if not q or math.hypot(p[0] - q[-1][0], p[1] - q[-1][1]) > 1e-6:
            q.append(p)
    if len(q) < 2 or r <= 0:
        return list(q)
    dirs, norms = [], []
    for a, b in zip(q, q[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        d = (dx / L, dy / L)
        dirs.append(d)
        norms.append((-d[1] * side, d[0] * side))
    out: list[tuple[float, float, float]] = [(q[0][0] + r * norms[0][0], q[0][1] + r * norms[0][1], q[0][2])]
    for k in range(1, len(q) - 1):
        d0, d1, n0, n1 = dirs[k - 1], dirs[k], norms[k - 1], norms[k]
        cross = d0[0] * d1[1] - d0[1] * d1[0]
        dot = d0[0] * d1[0] + d0[1] * d1[1]
        p = q[k]
        if abs(cross) < 1e-9 and dot > 0:
            out.append((p[0] + r * n1[0], p[1] + r * n1[1], p[2]))
            continue
        inside = cross * side > 0
        if inside:
            a = (p[0] + r * n0[0], p[1] + r * n0[1])
            b = (p[0] + r * n1[0], p[1] + r * n1[1])
            den = d0[0] * d1[1] - d0[1] * d1[0]
            t = ((b[0] - a[0]) * d1[1] - (b[1] - a[1]) * d1[0]) / den
            out.append((a[0] + t * d0[0], a[1] + t * d0[1], p[2]))
        else:
            a0 = math.atan2(n0[1], n0[0])
            a1 = math.atan2(n1[1], n1[0])
            sw = a1 - a0
            while sw > math.pi:
                sw -= 2 * math.pi
            while sw < -math.pi:
                sw += 2 * math.pi
            n = max(1, int(abs(sw) / math.radians(6)))
            for j in range(n + 1):
                a = a0 + sw * j / n
                out.append((p[0] + r * math.cos(a), p[1] + r * math.sin(a), p[2]))
    out.append((q[-1][0] + r * norms[-1][0], q[-1][1] + r * norms[-1][1], q[-1][2]))
    return _remove_loops(out)


def _seg_x(p1, p2, p3, p4):  # noqa: ANN001 - 2D segment intersection -> (t, point) or None
    d1 = (p2[0] - p1[0], p2[1] - p1[1])
    d2 = (p4[0] - p3[0], p4[1] - p3[1])
    den = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(den) < 1e-12:
        return None
    t = ((p3[0] - p1[0]) * d2[1] - (p3[1] - p1[1]) * d2[0]) / den
    u = ((p3[0] - p1[0]) * d1[1] - (p3[1] - p1[1]) * d1[0]) / den
    if 1e-9 < t < 1 - 1e-9 and 1e-9 < u < 1 - 1e-9:
        return (p1[0] + t * d1[0], p1[1] + t * d1[1], p1[2])
    return None


def _remove_loops(pts: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    """Cut out self-intersection loops (the swallow tails of an offset): keep the outermost crossing."""
    out = list(pts)
    i = 0
    while i < len(out) - 3:
        a, b = out[i], out[i + 1]
        minx, maxx = min(a[0], b[0]), max(a[0], b[0])
        miny, maxy = min(a[1], b[1]), max(a[1], b[1])
        hit = None
        for j in range(len(out) - 2, i + 1, -1):
            c, d = out[j], out[j + 1]
            if max(c[0], d[0]) < minx or min(c[0], d[0]) > maxx or max(c[1], d[1]) < miny or min(c[1], d[1]) > maxy:
                continue
            x = _seg_x(a, b, c, d)
            if x:
                hit = (j, x)
                break
        if hit:
            j, x = hit
            out = out[: i + 1] + [x] + out[j + 1:]
        i += 1
    return out


# ------------------------------------------------------------------------------------------ Z-map
@dataclass
class Grid:
    x0: float
    y0: float
    res: float
    nx: int
    ny: int

    def coords(self) -> tuple[np.ndarray, np.ndarray]:
        return (self.x0 + (np.arange(self.nx) + 0.5) * self.res, self.y0 + (np.arange(self.ny) + 0.5) * self.res)


def _sweep(z: np.ndarray, owner: np.ndarray, grid: Grid, tool: Tool, a: tuple[float, float, float],
           b: tuple[float, float, float], tag: int) -> float:
    """Lower the Z-map along one straight tool move; returns the deepest material removal (mm)."""
    r = tool.radius
    lo_x, hi_x = min(a[0], b[0]) - r, max(a[0], b[0]) + r
    lo_y, hi_y = min(a[1], b[1]) - r, max(a[1], b[1]) + r
    i0 = max(0, int((lo_x - grid.x0) / grid.res))
    i1 = min(grid.nx, int(math.ceil((hi_x - grid.x0) / grid.res)) + 1)
    j0 = max(0, int((lo_y - grid.y0) / grid.res))
    j1 = min(grid.ny, int(math.ceil((hi_y - grid.y0) / grid.res)) + 1)
    if i0 >= i1 or j0 >= j1:
        return 0.0
    xs = grid.x0 + (np.arange(i0, i1) + 0.5) * grid.res
    ys = grid.y0 + (np.arange(j0, j1) + 0.5) * grid.res
    X, Y = np.meshgrid(xs, ys)
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:  # vertical move: the tool reaches the lower end
        D = np.hypot(X - a[0], Y - a[1])
        zt = np.full_like(X, min(a[2], b[2]))
    else:
        tc = ((X - a[0]) * dx + (Y - a[1]) * dy) / L2
        t = np.clip(tc, 0.0, 1.0)
        D = np.hypot(X - (a[0] + t * dx), Y - (a[1] + t * dy))
        if abs(b[2] - a[2]) > 1e-9:
            # ramp: the tool covers this cell for t in [tc-w, tc+w]; z is linear, so its lowest point there
            # is at one end of that interval
            dperp = np.abs((X - a[0]) * dy - (Y - a[1]) * dx) / math.sqrt(L2)
            w = np.sqrt(np.clip(r * r - dperp * dperp, 0.0, None)) / math.sqrt(L2)
            lo, hi = np.clip(tc - w, 0.0, 1.0), np.clip(tc + w, 0.0, 1.0)
            zt = np.minimum(a[2] + lo * (b[2] - a[2]), a[2] + hi * (b[2] - a[2]))
        else:
            zt = np.full_like(X, a[2])
    inside = D <= r + 1e-9
    if not inside.any():
        return 0.0
    h = zt + tool.profile(np.minimum(D, r))
    sub = z[j0:j1, i0:i1]
    cut = inside & (h < sub)
    if not cut.any():
        return 0.0
    depth = float(np.max(np.where(cut, sub - h, 0.0)))
    sub[cut] = h[cut]
    owner[j0:j1, i0:i1][cut] = tag
    return depth


def part_heightmap(step_path: Path, grid: Grid) -> tuple[np.ndarray, float]:
    """Top-down height of the finished part per cell (-inf where there is no material) and its bottom Z."""
    from build123d import import_step

    shape = import_step(str(step_path))
    verts, tris = shape.tessellate(0.01, 0.2)
    V = np.array([(v.X, v.Y, v.Z) for v in verts], dtype=float)
    T = np.array(tris, dtype=int)
    zmap = np.full((grid.ny, grid.nx), -np.inf)
    bottom = float(V[:, 2].min()) if len(V) else 0.0
    xs, ys = grid.coords()
    for tri in T:
        p = V[tri]
        nz = np.cross(p[1] - p[0], p[2] - p[0])[2]
        if abs(nz) < 1e-12:
            continue  # vertical
        i0 = max(0, int((p[:, 0].min() - grid.x0) / grid.res - 0.5))
        i1 = min(grid.nx, int(math.ceil((p[:, 0].max() - grid.x0) / grid.res + 0.5)) + 1)
        j0 = max(0, int((p[:, 1].min() - grid.y0) / grid.res - 0.5))
        j1 = min(grid.ny, int(math.ceil((p[:, 1].max() - grid.y0) / grid.res + 0.5)) + 1)
        if i0 >= i1 or j0 >= j1:
            continue
        X, Y = np.meshgrid(xs[i0:i1], ys[j0:j1])
        (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = p
        det = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
        if abs(det) < 1e-14:
            continue
        l1 = ((y2 - y3) * (X - x3) + (x3 - x2) * (Y - y3)) / det
        l2 = ((y3 - y1) * (X - x3) + (x1 - x3) * (Y - y3)) / det
        l3 = 1 - l1 - l2
        m = (l1 >= -1e-9) & (l2 >= -1e-9) & (l3 >= -1e-9)
        if not m.any():
            continue
        zz = l1 * z1 + l2 * z2 + l3 * z3
        sub = zmap[j0:j1, i0:i1]
        sub[m] = np.maximum(sub[m], zz[m])
    return zmap, bottom


# ------------------------------------------------------------------------------------------ verify
def _components(mask: np.ndarray, dev: np.ndarray, grid: Grid, owner: np.ndarray | None, tags: list[str],
                min_cells: int) -> list[dict[str, Any]]:
    from scipy import ndimage

    lab, n = ndimage.label(mask)
    out = []
    for k in range(1, n + 1):
        sel = lab == k
        cells = int(sel.sum())
        if cells < min_cells:
            continue
        jj, ii = np.nonzero(sel)
        worst = int(np.argmax(np.abs(dev[sel])))
        wj, wi = jj[worst], ii[worst]
        item = {"x": round(grid.x0 + (wi + 0.5) * grid.res, 2), "y": round(grid.y0 + (wj + 0.5) * grid.res, 2),
                "max_mm": round(float(abs(dev[wj, wi])), 3), "area_mm2": round(cells * grid.res ** 2, 2),
                "bbox": [round(grid.x0 + ii.min() * grid.res, 1), round(grid.y0 + jj.min() * grid.res, 1),
                         round(grid.x0 + (ii.max() + 1) * grid.res, 1), round(grid.y0 + (jj.max() + 1) * grid.res, 1)]}
        if owner is not None and owner[wj, wi] >= 0:
            item["op"] = tags[int(owner[wj, wi])]
        out.append(item)
    out.sort(key=lambda c: (-c["max_mm"] * math.sqrt(c["area_mm2"])))
    return out


def _voxelize_step(
    step_path: Path,
    x0: float,
    y0: float,
    z0: float,
    res: float,
    nx: int,
    ny: int,
    nz: int,
) -> tuple[np.ndarray, tuple[np.ndarray, np.ndarray]]:
    """Exact 3D voxelization of a STEP model (single or multi-solid) via vectorized Z-parity sweep."""
    from build123d import import_step

    shape = import_step(str(step_path))
    solids = list(shape.solids()) or [shape]
    vox = np.zeros((nz, ny, nx), dtype=bool)
    # Deterministic irrational sub-micron XY jitter prevents rays from grazing axis-aligned mesh edges/vertices
    xs = x0 + (np.arange(nx) + 0.5) * res + 1.37e-5
    ys = y0 + (np.arange(ny) + 0.5) * res + 2.91e-5
    vmin = np.array([np.inf, np.inf, np.inf], dtype=float)
    vmax = np.array([-np.inf, -np.inf, -np.inf], dtype=float)
    tol = max(0.02, res * 0.25)

    for solid in solids:
        verts, tris = solid.tessellate(tol, 0.3)
        if not verts or not tris:
            continue
        V = np.array([(v.X, v.Y, v.Z) for v in verts], dtype=float)
        T = np.array(tris, dtype=int)
        vmin = np.minimum(vmin, V.min(axis=0))
        vmax = np.maximum(vmax, V.max(axis=0))

        parity = np.zeros((nz, ny, nx), dtype=np.uint8)
        for tri in T:
            p = V[tri]
            nz_tri = np.cross(p[1] - p[0], p[2] - p[0])[2]
            if abs(nz_tri) < 1e-12:
                continue  # vertical triangle cannot be crossed by a Z ray
            i0 = max(0, int((p[:, 0].min() - x0) / res - 0.5))
            i1 = min(nx, int(math.ceil((p[:, 0].max() - x0) / res + 0.5)) + 1)
            j0 = max(0, int((p[:, 1].min() - y0) / res - 0.5))
            j1 = min(ny, int(math.ceil((p[:, 1].max() - y0) / res + 0.5)) + 1)
            if i0 >= i1 or j0 >= j1:
                continue
            X, Y = np.meshgrid(xs[i0:i1], ys[j0:j1])
            (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = p
            det = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
            if abs(det) < 1e-14:
                continue
            l1 = ((y2 - y3) * (X - x3) + (x3 - x2) * (Y - y3)) / det
            l2 = ((y3 - y1) * (X - x3) + (x1 - x3) * (Y - y3)) / det
            l3 = 1.0 - l1 - l2
            m = (l1 >= 0.0) & (l2 >= 0.0) & (l3 >= 0.0)
            if not m.any():
                continue
            zz = l1[m] * z1 + l2[m] * z2 + l3[m] * z3
            k_hi = np.floor((zz - z0) / res - 0.5).astype(np.int32)
            valid = k_hi >= 0
            if not valid.any():
                continue
            jj_m, ii_m = np.nonzero(m)
            jj_hits = j0 + jj_m[valid]
            ii_hits = i0 + ii_m[valid]
            k_clamped = np.minimum(k_hi[valid], nz - 1)
            np.bitwise_xor.at(parity, (k_clamped, jj_hits, ii_hits), 1)

        inside = (np.bitwise_xor.accumulate(parity[::-1], axis=0)[::-1] & 1).astype(bool)
        vox |= inside

    if not np.isfinite(vmin).all():
        vmin = np.zeros(3, dtype=float)
        vmax = np.zeros(3, dtype=float)
    return vox, (vmin, vmax)


def _components_3d(
    mask: np.ndarray,
    dev: np.ndarray,
    x0: float,
    y0: float,
    z0: float,
    res: float,
    owner: np.ndarray | None,
    tags: list[str],
    min_voxels: int,
) -> list[dict[str, Any]]:
    from scipy import ndimage

    lab, n = ndimage.label(mask)
    out = []
    for k in range(1, n + 1):
        sel = lab == k
        cnt = int(sel.sum())
        if cnt < min_voxels:
            continue
        kk, jj, ii = np.nonzero(sel)
        worst = int(np.argmax(np.abs(dev[sel])))
        wk, wj, wi = int(kk[worst]), int(jj[worst]), int(ii[worst])
        item: dict[str, Any] = {
            "x": round(x0 + (wi + 0.5) * res, 2),
            "y": round(y0 + (wj + 0.5) * res, 2),
            "z": round(z0 + (wk + 0.5) * res, 2),
            "max_mm": round(float(abs(dev[wk, wj, wi])), 3),
            "volume_mm3": round(cnt * (res ** 3), 2),
            "area_mm2": round((cnt ** (2.0 / 3.0)) * (res ** 2), 2),
            "bbox": [
                round(x0 + int(ii.min()) * res, 1),
                round(y0 + int(jj.min()) * res, 1),
                round(z0 + int(kk.min()) * res, 1),
                round(x0 + (int(ii.max()) + 1) * res, 1),
                round(y0 + (int(jj.max()) + 1) * res, 1),
                round(z0 + (int(kk.max()) + 1) * res, 1),
            ],
        }
        if owner is not None and owner[wk, wj, wi] >= 0:
            item["op"] = tags[int(owner[wk, wj, wi])]
        out.append(item)
    out.sort(key=lambda c: (-c["max_mm"] * (c["volume_mm3"] ** (1.0 / 3.0))))
    return out


def verify_nc_3plus2_voxel(
    nc_text: str,
    step_path: Path,
    *,
    prog: Program | None = None,
    fixture_step: Path | None = None,
    res: float | None = None,
    image_path: Path | None = None,
) -> dict[str, Any]:
    """3D Voxel NC verification for 3+2 indexed Heidenhain programs (PLANE SPATIAL / PLANE RESET).

    Replays every tilted toolpath segment in its rotated working plane frame against the exact 3D
    CAD solid (and optional 3D vise/softjaw fixture STEP) to catch gouges, fixture collisions,
    rapid crashes through uncut stock, and leftover material.
    """
    from build123d import import_step
    from scipy import ndimage

    from app.schemas.frames import rotation_spatial_xyz

    prog = prog or parse_nc_program(nc_text)
    if not prog.stock_min or not prog.stock_max:
        # Derive fallback stock bbox from CAD model when BLK FORM is absent
        bb = import_step(str(step_path)).bounding_box()
        smin = (float(bb.min.X) - 1.0, float(bb.min.Y) - 1.0, float(bb.min.Z) - 1.0)
        smax = (float(bb.max.X) + 1.0, float(bb.max.Y) + 1.0, float(bb.max.Z) + 1.0)
    else:
        smin, smax = prog.stock_min, prog.stock_max

    sx0, sy0, sz0 = smin
    sx1, sy1, sz1 = smax

    # Keep the voxel domain tight around stock (+ small fixture margin when fixture_step is supplied)
    pad = 15.0 if fixture_step and fixture_step.is_file() else 2.0
    x0, y0, z0 = sx0 - pad, sy0 - pad, sz0 - pad
    x1, y1, z1 = sx1 + pad, sy1 + pad, sz1 + (4.0 if pad > 2.0 else pad)

    span = max(x1 - x0, y1 - y0, z1 - z0, 1.0)
    res = float(res) if res is not None else float(min(1.2, max(0.35, span / 120.0)))
    nx = max(4, int(math.ceil((x1 - x0) / res)))
    ny = max(4, int(math.ceil((y1 - y0) / res)))
    nz = max(4, int(math.ceil((z1 - z0) / res)))

    part_vox, (pmin, pmax) = _voxelize_step(step_path, x0, y0, z0, res, nx, ny, nz)
    fixture_vox: np.ndarray | None = None
    fixture_depth: np.ndarray | None = None
    if fixture_step is not None and fixture_step.is_file():
        fixture_vox, _ = _voxelize_step(fixture_step, x0, y0, z0, res, nx, ny, nz)
        fixture_depth = ndimage.distance_transform_edt(fixture_vox) * res

    # Initial 3D stock occupancy (BLK FORM box union CAD solid)
    xs = x0 + (np.arange(nx) + 0.5) * res
    ys = y0 + (np.arange(ny) + 0.5) * res
    zs = z0 + (np.arange(nz) + 0.5) * res
    mx_s = (xs >= sx0 - 1e-6) & (xs <= sx1 + 1e-6)
    my_s = (ys >= sy0 - 1e-6) & (ys <= sy1 + 1e-6)
    mz_s = (zs >= sz0 - 1e-6) & (zs <= sz1 + 1e-6)
    stock_vox = (mz_s[:, None, None] & my_s[None, :, None] & mx_s[None, None, :]) | part_vox

    # Exact inward depth from the finished CAD surface for gouge measurement
    part_depth = ndimage.distance_transform_edt(part_vox) * res
    owner = np.full((nz, ny, nx), -1, dtype=np.int32)
    tags: list[str] = []
    rapids: list[dict[str, Any]] = []
    fixture_collisions: list[dict[str, Any]] = []
    missing_tools: set[int] = set()
    rot_cache: dict[tuple[float, float, float], np.ndarray] = {}

    for mv in prog.moves:
        t = prog.tools.get(mv.tool)
        if t is None:
            missing_tools.add(mv.tool)
            continue
        pl = mv.plane
        R = rot_cache.get(pl)
        if R is None:
            R = rotation_spatial_xyz(pl[0], pl[1], pl[2])
            rot_cache[pl] = R
        axis = R[:, 2]
        r = t.radius
        h_cut = max(t.diameter * 4.0, 35.0)
        pl_str = f"SPA{pl[0]:g} SPB{pl[1]:g} SPC{pl[2]:g}" if any(abs(a) > 1e-4 for a in pl) else "TOP"
        tags.append(f"{mv.op or '?'} (T{mv.tool}, regel {mv.line}, {pl_str})")
        tag = len(tags) - 1

        rapid_hit_vox = 0
        fix_hit_mm = 0.0
        fix_hit_pt: tuple[float, float, float] | None = None

        orig_arr = np.array(mv.plane_origin, dtype=float)
        for a_loc, b_loc in zip(mv.path, mv.path[1:]):
            a_arr = np.array(a_loc, dtype=float)
            b_arr = np.array(b_loc, dtype=float)
            p0 = orig_arr + R @ a_arr
            p1 = orig_arr + R @ b_arr
            # Tight world bounding box of the swept tool cylinder
            corners = np.vstack([p0, p1, p0 + h_cut * axis, p1 + h_cut * axis])
            cmin = corners.min(axis=0) - (r + res)
            cmax = corners.max(axis=0) + (r + res)
            i0 = max(0, int(math.floor((cmin[0] - x0) / res)))
            i1 = min(nx, int(math.ceil((cmax[0] - x0) / res)) + 1)
            j0 = max(0, int(math.floor((cmin[1] - y0) / res)))
            j1 = min(ny, int(math.ceil((cmax[1] - y0) / res)) + 1)
            k0 = max(0, int(math.floor((cmin[2] - z0) / res)))
            k1 = min(nz, int(math.ceil((cmax[2] - z0) / res)) + 1)
            if i0 >= i1 or j0 >= j1 or k0 >= k1:
                continue

            sub_stock = stock_vox[k0:k1, j0:j1, i0:i1]
            sub_fix = fixture_vox[k0:k1, j0:j1, i0:i1] if fixture_vox is not None else None
            if not sub_stock.any() and (sub_fix is None or not sub_fix.any()):
                continue

            dx_w = xs[i0:i1][None, None, :] - p0[0]
            dy_w = ys[j0:j1][None, :, None] - p0[1]
            dz_w = zs[k0:k1][:, None, None] - p0[2]
            Qx = dx_w * R[0, 0] + dy_w * R[1, 0] + dz_w * R[2, 0]
            Qy = dx_w * R[0, 1] + dy_w * R[1, 1] + dz_w * R[2, 1]
            Qz = dx_w * R[0, 2] + dy_w * R[1, 2] + dz_w * R[2, 2]

            dl = b_arr - a_arr
            ldx, ldy, ldz = float(dl[0]), float(dl[1]), float(dl[2])
            l2 = ldx * ldx + ldy * ldy
            if l2 > 1e-12:
                u = np.clip((Qx * ldx + Qy * ldy) / l2, 0.0, 1.0)
                rad = np.hypot(Qx - u * ldx, Qy - u * ldy)
                sz = u * ldz
                z_top_lim = sz + h_cut
            else:
                rad = np.hypot(Qx, Qy)
                sz = np.full_like(rad, min(0.0, ldz))
                z_top_lim = np.full_like(rad, max(0.0, ldz) + h_cut)

            z_tip = sz + t.profile(np.minimum(rad, r))
            swept = (rad <= r + 1e-6) & (Qz >= z_tip - 1e-6) & (Qz <= z_top_lim)
            if not swept.any():
                continue

            if sub_fix is not None:
                hit_f = sub_fix & swept
                if hit_f.any() and fixture_depth is not None:
                    sub_fdepth = fixture_depth[k0:k1, j0:j1, i0:i1]
                    dmax = float(sub_fdepth[hit_f].max())
                    if dmax > fix_hit_mm:
                        fix_hit_mm = dmax
                        fk, fj, fi = np.nonzero(hit_f)
                        idx_m = int(np.argmax(sub_fdepth[hit_f]))
                        fix_hit_pt = (
                            round(float(xs[i0 + int(fi[idx_m])]), 2),
                            round(float(ys[j0 + int(fj[idx_m])]), 2),
                            round(float(zs[k0 + int(fk[idx_m])]), 2),
                        )

            cut = sub_stock & swept
            if cut.any():
                if mv.rapid:
                    rapid_hit_vox += int(cut.sum())
                sub_stock[cut] = False
                owner[k0:k1, j0:j1, i0:i1][cut] = tag

        if mv.rapid and rapid_hit_vox >= 2:
            rapids.append({
                "line": mv.line,
                "op": mv.op,
                "tool": mv.tool,
                "plane": pl_str,
                "depth_mm": round(max(res, (rapid_hit_vox ** (1.0 / 3.0)) * res), 3),
            })
        if fix_hit_pt is not None and fix_hit_mm > max(GOUGE_TOL, res * 0.5):
            fixture_collisions.append({
                "line": mv.line,
                "op": mv.op,
                "tool": mv.tool,
                "plane": pl_str,
                "x": fix_hit_pt[0],
                "y": fix_hit_pt[1],
                "z": fix_hit_pt[2],
                "max_mm": round(fix_hit_mm, 3),
            })

    # Gouge = finished CAD solid voxels that were removed deeper than tolerance
    gouge_tol = max(GOUGE_TOL, res * 0.8)
    gouge_mask = part_vox & (~stock_vox) & (part_depth > gouge_tol)
    gouge_mask = ndimage.binary_opening(gouge_mask, structure=np.ones((2, 2, 2), bool))

    # Leftover = uncut stock outside part within the part's 3D bounding box
    dist_outside = ndimage.distance_transform_edt(~part_vox) * res
    leftover_tol = max(LEFTOVER_TOL, res * 1.1)
    in_part_bb = (
        ((zs >= pmin[2] - res) & (zs <= pmax[2] + res))[:, None, None]
        & ((ys >= pmin[1] - res) & (ys <= pmax[1] + res))[None, :, None]
        & ((xs >= pmin[0] - res) & (xs <= pmax[0] + res))[None, None, :]
    )
    leftover_mask = stock_vox & (~part_vox) & (dist_outside > leftover_tol) & in_part_bb
    leftover_mask = ndimage.binary_opening(leftover_mask, structure=np.ones((2, 2, 2), bool))

    min_vox = max(4, int(round(0.25 / max(res ** 3, 1e-6))))
    g = _components_3d(gouge_mask, part_depth, x0, y0, z0, res, owner, tags, min_vox)
    left_in = _components_3d(leftover_mask, dist_outside, x0, y0, z0, res, None, tags, min_vox)

    problems = len(g) + len(rapids) + len(fixture_collisions)
    report: dict[str, Any] = {
        "engine": "voxel_3plus2",
        "status": "FOUT" if problems else ("restmateriaal" if left_in else "OK"),
        "resolution_mm": round(res, 3),
        "voxel_grid": [nx, ny, nz],
        "planes_verified": [list(p) for p in prog.planes_used],
        "operations": prog.ops,
        "gouges": g[:20],
        "fixture_collisions": fixture_collisions[:20],
        "rapids_in_material": rapids[:20],
        "taps_deeper_than_hole": [],
        "leftover_in_part": left_in[:30],
        "leftover_outside": [],
        "chamfer_deviation": [],
        "unsupported": prog.unsupported[:10],
        "missing_tool_definitions": sorted(missing_tools),
        "max_gouge_mm": max((c["max_mm"] for c in g), default=0.0),
        "max_leftover_mm": max((c["max_mm"] for c in left_in), default=0.0),
    }
    if prog.unsupported:
        report["status"] = "niet volledig gecontroleerd"
    if image_path is not None:
        try:
            _render_voxel(image_path, part_vox, stock_vox, gouge_mask, leftover_mask, fixture_vox, report)
        except Exception as exc:  # noqa: BLE001
            report["image_error"] = str(exc)
    return report


def _render_voxel(
    path: Path,
    part_vox: np.ndarray,
    stock_vox: np.ndarray,
    gouge_mask: np.ndarray,
    leftover_mask: np.ndarray,
    fixture_vox: np.ndarray | None,
    rep: dict[str, Any],
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    fig, axes = plt.subplots(1, 3, figsize=(14, 4.5), dpi=110)
    cmap = ListedColormap(["#f2f2f2", "#9aa5b1", "#2f6fdf", "#e0262b", "#f59e0b"])

    def _proj(axis_idx: int) -> np.ndarray:
        cls = np.zeros(part_vox.any(axis=axis_idx).shape, dtype=int)
        if fixture_vox is not None:
            cls[fixture_vox.any(axis=axis_idx)] = 4
        cls[part_vox.any(axis=axis_idx)] = 1
        cls[leftover_mask.any(axis=axis_idx)] = 2
        cls[gouge_mask.any(axis=axis_idx)] = 3
        return cls

    views = [
        (0, "XY (Bovenaanzicht)", "X", "Y"),
        (1, "XZ (Vooraanzicht)", "X", "Z"),
        (2, "YZ (Zijaanzicht)", "Y", "Z"),
    ]
    for ax, (axis_idx, title, xl, yl) in zip(axes, views):
        ax.imshow(_proj(axis_idx), origin="lower", interpolation="nearest", cmap=cmap, vmin=0, vmax=4)
        ax.set_title(title)
        ax.set_xlabel(xl)
        ax.set_ylabel(yl)
        ax.set_aspect("equal")
    fig.suptitle(f"3+2 Voxel NC-controle [{rep['status']}]  (rood=insnijding, blauw=rest, geel=klem)")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def verify_nc(
    nc_text: str,
    step_path: Path,
    *,
    res: float | None = None,
    image_path: Path | None = None,
    fixture_step: Path | None = None,
) -> dict[str, Any]:
    prog = parse_nc_program(nc_text)
    if prog.has_tilted_planes:
        return verify_nc_3plus2_voxel(
            nc_text,
            step_path,
            prog=prog,
            fixture_step=fixture_step,
            res=res,
            image_path=image_path,
        )
    if not prog.stock_min or not prog.stock_max:
        return {"status": "niet gecontroleerd", "reason": "geen BLK FORM (ruwdeel) in het programma"}
    (sx0, sy0, _), (sx1, sy1, sz1) = prog.stock_min, prog.stock_max
    area = (sx1 - sx0) * (sy1 - sy0)
    res = res or max(0.1, math.sqrt(area / 2.5e6))
    grid = Grid(sx0, sy0, res, int(math.ceil((sx1 - sx0) / res)), int(math.ceil((sy1 - sy0) / res)))
    z = np.full((grid.ny, grid.nx), sz1, dtype=float)
    owner = np.full(z.shape, -1, dtype=np.int32)
    tags: list[str] = []
    rapids: list[dict[str, Any]] = []
    missing_tools: set[int] = set()
    for mv in prog.moves:
        t = prog.tools.get(mv.tool)
        if t is None:
            missing_tools.add(mv.tool)
            continue
        tags.append(f"{mv.op or '?'} (T{mv.tool}, regel {mv.line})")
        tag = len(tags) - 1
        worst = 0.0
        for a, b in zip(mv.path, mv.path[1:]):
            worst = max(worst, _sweep(z, owner, grid, t, a, b, tag))
        if mv.rapid and worst > RAPID_TOL:
            rapids.append({"line": mv.line, "op": mv.op, "tool": mv.tool, "depth_mm": round(worst, 3)})

    part, bottom = part_heightmap(step_path, grid)
    from scipy import ndimage

    material = np.isfinite(part)
    target = np.where(material, part, bottom)
    # a cell next to a wall / hole may be cut down to the lowest surface in its neighbourhood (grid aliasing)
    part_lo = ndimage.minimum_filter(target, size=3)
    target_hi = ndimage.maximum_filter(target, size=3)
    gouge = material & (z < part_lo - GOUGE_TOL)
    leftover = z > target_hi + LEFTOVER_TOL
    # one-cell lines along walls are grid aliasing, not defects (real ones are >= 2 cells = 0.2 mm wide)
    gouge = ndimage.binary_opening(gouge, structure=np.ones((2, 2), bool))
    leftover = ndimage.binary_opening(leftover, structure=np.ones((2, 2), bool))
    # inside the part's outline (holes included); outside it is the clamping stock the perimeter leaves
    # on purpose above the vise jaws
    footprint = ndimage.binary_fill_holes(material)
    min_cells = max(3, int(0.05 / res ** 2))
    # depth against the same neighbourhood minimum as the mask: a cell on a hole wall (tool diameter = hole
    # diameter) is "material at the rim height" on the grid, which would report the whole hole depth (v6.2)
    g_all = _components(gouge, z - part_lo, grid, owner, tags, min_cells)
    # a chamfer pass that goes a little beyond the MODEL (a rim the model left sharp, a rounded corner of a
    # mitred chamfer) is a model deviation, not a machining error
    chamfer_dev = [c for c in g_all if c.get("op", "").startswith("07_") and c["max_mm"] <= 1.0]
    g = [c for c in g_all if c not in chamfer_dev]
    left_in = _components(leftover & footprint, z - target, grid, None, tags, min_cells)
    left_out = _components(leftover & ~footprint, z - target, grid, None, tags, min_cells)

    # Optional 3D fixture heightmap check (e.g. Op 1 vise jaws / Op 2 softjaws)
    fixture_collisions: list[dict[str, Any]] = []
    if fixture_step is not None and fixture_step.is_file():
        fix_top, _ = part_heightmap(fixture_step, grid)
        fix_mask = np.isfinite(fix_top) & (z < fix_top - GOUGE_TOL) & (owner >= 0)
        fix_mask = ndimage.binary_opening(fix_mask, structure=np.ones((2, 2), bool))
        fixture_collisions = _components(fix_mask, fix_top - z, grid, owner, tags, min_cells)

    taps = []
    for tp in prog.taps:
        t = prog.tools.get(tp["tool"])
        r = (t.diameter if t else 6.0) * 0.35  # well inside the tap drill (~0.85 D)
        xs_, ys_ = grid.coords()
        near = (np.abs(xs_ - tp["x"]) <= r)[None, :] & (np.abs(ys_ - tp["y"]) <= r)[:, None]
        X_, Y_ = np.meshgrid(xs_, ys_)
        disk = near & (np.hypot(X_ - tp["x"], Y_ - tp["y"]) <= r)
        hole_bottom = float(np.max(z[disk])) if disk.any() else sz1
        if hole_bottom > tp["z"] + 0.05:
            taps.append({**tp, "drilled_to": round(hole_bottom, 3), "short_mm": round(hole_bottom - tp["z"], 3)})

    problems = len(g) + len(rapids) + len(taps) + len(fixture_collisions)
    report = {
        "engine": "zmap_2_5d",
        "status": "FOUT" if problems else ("restmateriaal" if left_in else "OK"),
        "resolution_mm": round(res, 3),
        "operations": prog.ops,
        "gouges": g[:20],
        "fixture_collisions": fixture_collisions[:20],
        "rapids_in_material": rapids[:20],
        "taps_deeper_than_hole": taps[:20],
        "leftover_in_part": left_in[:30],
        "leftover_outside": left_out[:10],
        "chamfer_deviation": chamfer_dev[:20],
        "unsupported": prog.unsupported[:10],
        "missing_tool_definitions": sorted(missing_tools),
        "max_gouge_mm": max((c["max_mm"] for c in g), default=0.0),
        "max_leftover_mm": max((c["max_mm"] for c in left_in), default=0.0),
    }
    if prog.unsupported:
        report["status"] = "niet volledig gecontroleerd"
    if image_path is not None:
        try:
            _render(image_path, grid, z, part, target, gouge, leftover, report)
        except Exception as exc:  # noqa: BLE001 - the picture is a bonus
            report["image_error"] = str(exc)
    return report


def summary_line(rep: dict[str, Any]) -> str:
    """One warning line for the CAM task / NC header."""
    st = rep.get("status")
    if st == "niet gecontroleerd":
        return f"NC-controle: niet uitgevoerd ({rep.get('reason')})."
    engine_label = (
        "3+2 voxel tegen het CAD-model"
        if rep.get("engine") == "voxel_3plus2"
        else "Z-map tegen het CAD-model"
    )
    parts = []
    if rep.get("gouges"):
        w = rep["gouges"][0]
        parts.append(f"{len(rep['gouges'])} insnijding(en) in het werkstuk, max {rep['max_gouge_mm']:.2f} mm "
                     f"bij X{w['x']:g} Y{w['y']:g}" + (f" door {w['op']}" if w.get("op") else ""))
    if rep.get("fixture_collisions"):
        fc = rep["fixture_collisions"][0]
        parts.append(f"{len(rep['fixture_collisions'])} opspanning-botsing(en) met klem/fixture, max {fc['max_mm']:.2f} mm "
                     f"bij X{fc['x']:g} Y{fc['y']:g}")
    if rep.get("rapids_in_material"):
        r = rep["rapids_in_material"][0]
        parts.append(f"{len(rep['rapids_in_material'])} ijlgang(en) door materiaal (eerste regel {r['line']}, "
                     f"{r['op']})")
    if rep.get("taps_deeper_than_hole"):
        parts.append(f"{len(rep['taps_deeper_than_hole'])} tap(pen) dieper dan het boorgat")
    if rep.get("leftover_in_part"):
        w = rep["leftover_in_part"][0]
        parts.append(f"{len(rep['leftover_in_part'])} plaats(en) restmateriaal, max {rep['max_leftover_mm']:.2f} mm "
                     f"bij X{w['x']:g} Y{w['y']:g}")
    if rep.get("chamfer_deviation"):
        mx = max(c["max_mm"] for c in rep["chamfer_deviation"])
        parts.append(f"afschuining wijkt tot {mx:.2f} mm af van het 3D-model op {len(rep['chamfer_deviation'])} "
                     "plaats(en) (rand in het model niet afgeschuind of hoek afgerond) - ter info")
    if rep.get("unsupported"):
        parts.append("bevat niet-ondersteunde blokken (nulpuntverschuiving / TCPM), deels niet gecontroleerd")
    if not parts:
        return f"NC-controle ({engine_label}): geen insnijdingen, ijlgangen door materiaal of restmateriaal."
    return f"NC-controle ({engine_label}): " + "; ".join(parts) + "."


def _render(path: Path, grid: Grid, z: np.ndarray, part: np.ndarray, target: np.ndarray, gouge: np.ndarray,
            leftover: np.ndarray, rep: dict[str, Any]) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    ext = [grid.x0, grid.x0 + grid.nx * grid.res, grid.y0, grid.y0 + grid.ny * grid.res]
    fig, ax = plt.subplots(1, 2, figsize=(12, 6), dpi=110)
    ax[0].imshow(z, origin="lower", extent=ext, cmap="viridis")
    ax[0].set_title("Gesimuleerd (hoogte)")
    cls = np.zeros(z.shape, dtype=int)
    cls[np.isfinite(part)] = 1
    cls[leftover] = 2
    cls[gouge] = 3
    ax[1].imshow(cls, origin="lower", extent=ext, interpolation="nearest",
                 cmap=ListedColormap(["#f2f2f2", "#9aa5b1", "#2f6fdf", "#e0262b"]), vmin=0, vmax=3)
    ax[1].set_title(f"Afwijking: rood = insnijding, blauw = restmateriaal  [{rep['status']}]")
    for a in ax:
        a.set_xlabel("X")
        a.set_ylabel("Y")
        a.set_aspect("equal")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


# ------------------------------------------------------------------------------------------ backplot
def backplot(nc_text: str, max_points: int = 120_000) -> dict[str, Any]:
    """The program as a playable tool path for the UI (Heidenhain Klartext & ISO G-code): per move the block
    number, operation, tool, rapid / feed, modal F and S, tool-tip points, and 3+2 / 5-axis tool orientation."""
    is_iso = _is_iso_gcode(nc_text)
    prog = parse_iso_gcode(nc_text) if is_iso else parse_heidenhain(nc_text)
    feed: dict[int, str] = {}
    speed: dict[int, int] = {}
    f_cur, s_cur = "", 0
    for i, raw in enumerate(nc_text.splitlines(), 1):
        if is_iso:
            m_n = re.match(r"^\s*N(\d+)\b", raw, re.I)
            no = int(m_n.group(1)) if m_n else i
            body = re.sub(r"\([^)]*\)", " ", raw)
            body = body.split(";", 1)[0]
            m_s = re.search(r"\bS(\d+)\b", body, re.I)
            if m_s:
                s_cur = int(m_s.group(1))
            if re.search(r"\bG0?0\b", body, re.I):
                feed[no] = "FMAX"
            else:
                m_f = re.search(r"\bF(\d+(?:\.\d+)?)\b", body, re.I)
                if m_f:
                    f_cur = m_f.group(1)
                feed[no] = f_cur
        else:
            m_no = re.match(r"^\s*(\d+)\s", raw)
            no = int(m_no.group(1)) if m_no else i
            body = re.sub(r"^\s*\d+\s+", "", raw)
            m_s = re.search(r"\bTOOL CALL\s+\d+\s+\w*\s*S(\d+)", body)
            if m_s:
                s_cur = int(m_s.group(1))
            if "FMAX" in body:
                feed[no] = "FMAX"
            else:
                m_f = re.search(r"\bF(\d+(?:\.\d+)?)\b", body)
                if m_f:
                    f_cur = m_f.group(1)
                feed[no] = f_cur
        speed[no] = s_cur
    total = sum(len(m.path) for m in prog.moves) or 1
    step = max(1, int(math.ceil(total / max_points)))
    ops = list(dict.fromkeys(m.op for m in prog.moves))
    from app.schemas.frames import rotation_spatial_xyz

    rot_cache: dict[tuple[float, float, float], np.ndarray] = {}

    def _rot(angles: tuple[float, float, float]) -> np.ndarray:
        R = rot_cache.get(angles)
        if R is None:
            R = rotation_spatial_xyz(angles[0], angles[1], angles[2])
            rot_cache[angles] = R
        return R

    moves = []
    for mv in prog.moves:
        pts = mv.path if step == 1 or len(mv.path) <= 2 else (mv.path[::step] + [mv.path[-1]])
        entry: dict[str, Any] = {
            "l": mv.line,
            "o": ops.index(mv.op),
            "t": mv.tool,
            "r": mv.rapid,
            "f": feed.get(mv.line, ""),
            "s": speed.get(mv.line, 0),
        }
        if mv.rot_start is not None and mv.rot_end is not None:
            # Simultaneous 5-axis TCPM: XYZ are already in workpiece coordinates, tool axis interpolates A/B/C
            ax0 = _rot(mv.rot_start)[:, 2]
            ax1 = _rot(mv.rot_end)[:, 2]
            entry["ax"] = [round(float(c), 5) for c in ax0]
            if any(abs(a - b) > 1e-4 for a, b in zip(ax0, ax1)):
                entry["ax1"] = [round(float(c), 5) for c in ax1]
            entry["pl"] = [round(float(c), 2) for c in mv.rot_end]
            entry["m5"] = True
        elif any(abs(a) > 1e-4 for a in mv.plane) or any(abs(c) > 1e-4 for c in mv.plane_origin):
            R = _rot(mv.plane)
            orig = np.array(mv.plane_origin, dtype=float)
            pts = [tuple((orig + R @ np.array(p, dtype=float)).tolist()) for p in pts]
            ax = R[:, 2]
            entry["ax"] = [round(float(c), 5) for c in ax]
            entry["pl"] = [round(float(c), 2) for c in mv.plane]
        entry["p"] = [[round(c, 3) for c in p] for p in pts]
        moves.append(entry)
    return {
        "stock": {"min": list(prog.stock_min) if prog.stock_min else None,
                  "max": list(prog.stock_max) if prog.stock_max else None},
        "tools": {str(n): {"d": t.diameter, "kind": t.kind, "taper_deg": t.taper_deg, "cr": t.corner_radius}
                  for n, t in prog.tools.items()},
        "ops": ops,
        "moves": moves,
        "is_multiaxis": bool(prog.has_tilted_planes or prog.has_simultaneous_5ax),
        "has_simultaneous_5ax": bool(prog.has_simultaneous_5ax),
        "planes": [list(p) for p in prog.planes_used],
        "unsupported": prog.unsupported[:10],
    }
