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
UNSUPPORTED = ("PLANE SPATIAL", "PLANE RESET STAY", "CYCL DEF 7", "CYCL DEF 10", "CYCL DEF 19",
               "TRANS DATUM", "M128", "FUNCTION TCPM", "CYCL DEF 247")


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
    path: list[tuple[float, float, float]]  # tool tip centre points


@dataclass
class Program:
    stock_min: tuple[float, float, float] | None = None
    stock_max: tuple[float, float, float] | None = None
    tools: dict[int, Tool] = field(default_factory=dict)
    moves: list[Move] = field(default_factory=list)
    taps: list[dict[str, Any]] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    ops: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------------------------------- parsing
_NUM = r"[+-]?\d+(?:\.\d*)?|[+-]?\.\d+"
_WORD = re.compile(r"\b(I?[XYZ]|IPA|PA|R|F|Q\d+)\s*=?\s*(" + _NUM + r")")


def _words(text: str) -> dict[str, float]:
    return {k: float(v) for k, v in _WORD.findall(text)}


def _tool_header(line: str) -> Tool | None:
    m = re.match(r";\s*T(\d+)\s+D=([+-]?[\d.]+)(?:\s+CR=([+-]?[\d.]+))?(?:\s+TAPER=([\d.]+)deg)?.*-\s*([a-z ]+?)\s*$",
                 line.strip(), re.I)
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

    def emit(line_no: int, pts: list[tuple[float, float, float]], rapid: bool) -> None:
        if comp == "R0":
            prog.moves.append(Move(line_no, op, tool, rapid, [tuple(pos)] + pts))  # type: ignore[list-item]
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
        prog.moves.append(Move(run[0][0], op, tool, all(rp for _, _, rp in run), full))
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
            want = "RL" if re.search(r"\bRL\b", s) else "RR" if re.search(r"\bRR\b", s) else \
                "R0" if re.search(r"\bR0\b", s) else comp
            if want != comp:
                if comp == "R0":  # activation: the run starts at the compensated end point
                    run_entry = tuple(pos)  # type: ignore[assignment]
                    run_side = want
                    comp = want
                    emit(line_no, [tuple(new)], rapid)  # type: ignore[list-item]
                    pos[:] = new
                    continue
                flush_run(tuple(new), line_no)  # type: ignore[arg-type]
                comp = want
                pos[:] = new
                if want != "R0":
                    run_entry, run_side = tuple(pos), want  # type: ignore[assignment]
                if call and cycle:
                    _do_cycle(prog, cycle, pos, tool, op, line_no)
                continue
            if new != pos:
                emit(line_no, [tuple(new)], rapid)  # type: ignore[list-item]
                pos[:] = new
            if call and cycle:
                _do_cycle(prog, cycle, pos, tool, op, line_no)
            continue
        if s.startswith("CYCL CALL"):
            if cycle:
                _do_cycle(prog, cycle, pos, tool, op, line_no)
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


def _cr_centre(p0: list[float], p1: list[float], r: float, ccw: bool) -> tuple[float, float]:
    mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    q = math.hypot(dx, dy)
    h = math.sqrt(max(r * r - (q / 2) ** 2, 0.0))
    nx, ny = -dy / (q or 1), dx / (q or 1)
    # R+ = arc <= 180 deg: centre on the left for a CCW arc, on the right for CW
    sign = (1 if ccw else -1) * (1 if r >= 0 else -1)
    return (mx + sign * h * nx, my + sign * h * ny)


def _do_cycle(prog: Program, cyc: dict[str, Any], pos: list[float], tool: int, op: str, line_no: int) -> None:
    surf = float(cyc.get("Q203", 0.0))
    depth = float(cyc.get("Q201", 0.0))
    clear = float(cyc.get("Q200", 2.0))
    no = int(cyc.get("no", 0))
    top = surf + clear
    bottom = surf + (depth if depth < 0 else -depth)
    if no in (207, 209, 206, 17, 18):  # tapping: no material model change, but it must not bottom out
        prog.taps.append({"line": line_no, "op": op, "tool": tool, "x": pos[0], "y": pos[1], "z": bottom})
        pos[2] = surf + max(clear, float(cyc.get("Q204", clear)))
        return
    if no == 240 and cyc.get("Q343", 0) == 1 and "Q344" in cyc:  # centring to a diameter
        t = prog.tools.get(tool)
        half = math.radians(((t.taper_deg if t else 90.0) or 90.0) / 2)
        bottom = surf - abs(float(cyc["Q344"])) / 2 / math.tan(half)
    prog.moves.append(Move(line_no, op, tool, False, [(pos[0], pos[1], top), (pos[0], pos[1], bottom)]))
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


def verify_nc(nc_text: str, step_path: Path, *, res: float | None = None,
              image_path: Path | None = None) -> dict[str, Any]:
    prog = parse_heidenhain(nc_text)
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

    problems = len(g) + len(rapids) + len(taps)
    report = {
        "status": "FOUT" if problems else ("restmateriaal" if left_in else "OK"),
        "resolution_mm": round(res, 3),
        "operations": prog.ops,
        "gouges": g[:20],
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
    parts = []
    if rep.get("gouges"):
        w = rep["gouges"][0]
        parts.append(f"{len(rep['gouges'])} insnijding(en) in het werkstuk, max {rep['max_gouge_mm']:.2f} mm "
                     f"bij X{w['x']:g} Y{w['y']:g}" + (f" door {w['op']}" if w.get("op") else ""))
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
        parts.append("bevat niet-ondersteunde blokken (PLANE / nulpuntverschuiving), deels niet gecontroleerd")
    if not parts:
        return "NC-controle (Z-map tegen het CAD-model): geen insnijdingen, ijlgangen door materiaal of restmateriaal."
    return "NC-controle (Z-map tegen het CAD-model): " + "; ".join(parts) + "."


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
    """The program as a playable tool path for the UI (TNC-style graphics): per move the block number, operation,
    tool, rapid / feed, modal F and S, and its tool-tip points. Long programs are thinned evenly (never below 2
    points per move)."""
    prog = parse_heidenhain(nc_text)
    feed: dict[int, str] = {}
    speed: dict[int, int] = {}
    f_cur, s_cur = "", 0
    for i, raw in enumerate(nc_text.splitlines(), 1):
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
    moves = []
    for mv in prog.moves:
        pts = mv.path if step == 1 or len(mv.path) <= 2 else (mv.path[::step] + [mv.path[-1]])
        moves.append({"l": mv.line, "o": ops.index(mv.op), "t": mv.tool, "r": mv.rapid,
                      "f": feed.get(mv.line, ""), "s": speed.get(mv.line, 0),
                      "p": [[round(c, 3) for c in p] for p in pts]})
    return {
        "stock": {"min": list(prog.stock_min) if prog.stock_min else None,
                  "max": list(prog.stock_max) if prog.stock_max else None},
        "tools": {str(n): {"d": t.diameter, "kind": t.kind, "taper_deg": t.taper_deg, "cr": t.corner_radius}
                  for n, t in prog.tools.items()},
        "ops": ops,
        "moves": moves,
        "unsupported": prog.unsupported[:10],
    }
