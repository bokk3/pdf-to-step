"""Deterministic geometry reader for vector PDF drawings (v6.1 "vector first" extraction).

A CAD-exported PDF already contains the exact geometry of every view: visible edges are the *wide* ISO 128 line
(typically 0.5 mm / 1.44 pt here), arcs are cubic beziers, circles are 4 beziers. Instead of letting a vision
model guess coordinates from pixels, this module reads them:

1. stroke-width classes -> visible edges (wide) vs. thin (dimensions, centre / hidden lines, hatching)
2. beziers -> exact arcs (centre, radius, sweep), tessellated runs stay lines
3. wide edges -> connected components -> views (isometric pictorials and the sheet frame are dropped)
4. drawing scale from the numeric text layer (ISO 5455 scales), datum = lower-left corner of the plan view
5. planar faces of each view (half-edge walk) -> closed loops, classified as circle / slot / rounded rectangle /
   free contour, plus the zones a split outline is divided into
6. front / side view profiles (heights of the zones, hidden-line depth candidates) and text placed in part coordinates

Everything here is pure geometry: no LLM, no guessing. The result (:class:`VectorReading`) is handed to the
semantic step, which only decides *what* each loop is (hole, thread, pocket, island, depth, tolerance).
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

PT_TO_MM = 25.4 / 72.0
ISO_SCALES = (1.0, 2.0, 0.5, 5.0, 0.2, 10.0, 0.1, 20.0, 0.05)  # ISO 5455 (paper mm per part mm)
MIN_THIN = 0.6  # thin segments shorter than this (paper mm) are cosmetic hatching / thread texture
TAU = 2 * math.pi

XY = tuple[float, float]


# --------------------------------------------------------------------------- #
# Primitive segments (paper millimetres, Y up)
# --------------------------------------------------------------------------- #


@dataclass
class Seg:
    kind: str  # "line" | "arc"
    p0: XY
    p1: XY
    c: XY | None = None
    r: float = 0.0
    a0: float = 0.0  # arc start angle (rad)
    sweep: float = 0.0  # signed, + = counter-clockwise
    width: float = 0.0

    # -- geometry ---------------------------------------------------------- #
    def point(self, t: float) -> XY:
        if self.kind == "line":
            return (self.p0[0] + (self.p1[0] - self.p0[0]) * t, self.p0[1] + (self.p1[1] - self.p0[1]) * t)
        a = self.a0 + self.sweep * t
        return (self.c[0] + self.r * math.cos(a), self.c[1] + self.r * math.sin(a))

    @property
    def length(self) -> float:
        if self.kind == "line":
            return math.dist(self.p0, self.p1)
        return abs(self.sweep) * self.r

    def reversed(self) -> "Seg":
        if self.kind == "line":
            return Seg("line", self.p1, self.p0, width=self.width)
        return Seg("arc", self.p1, self.p0, self.c, self.r, self.a0 + self.sweep, -self.sweep, self.width)

    def samples(self, step: float = 0.5) -> list[XY]:
        """Points from p0 to p1 inclusive (arcs every ``step`` mm)."""
        if self.kind == "line":
            return [self.p0, self.p1]
        n = max(2, int(math.ceil(self.length / step)) + 1)
        return [self.point(i / (n - 1)) for i in range(n)]

    def direction_from_start(self) -> float:
        """Direction of a point a little way along the segment (resolves tangent ties between line and arc)."""
        d = min(self.length * 0.08, 0.3)
        t = d / self.length if self.length > 0 else 0.5
        q = self.point(t)
        return math.atan2(q[1] - self.p0[1], q[0] - self.p0[0])

    def dist_to(self, p: XY) -> tuple[float, float]:
        """(distance, parameter t) of the closest point on the segment."""
        if self.kind == "line":
            dx, dy = self.p1[0] - self.p0[0], self.p1[1] - self.p0[1]
            L2 = dx * dx + dy * dy
            if L2 == 0:
                return math.dist(p, self.p0), 0.0
            t = max(0.0, min(1.0, ((p[0] - self.p0[0]) * dx + (p[1] - self.p0[1]) * dy) / L2))
            return math.dist(p, self.point(t)), t
        ang = math.atan2(p[1] - self.c[1], p[0] - self.c[0])
        rel = (ang - self.a0) % TAU if self.sweep > 0 else (self.a0 - ang) % TAU
        span = abs(self.sweep)
        if rel <= span:
            t = rel / span
            return abs(math.dist(p, self.c) - self.r), t
        d0, d1 = math.dist(p, self.p0), math.dist(p, self.p1)
        return (d0, 0.0) if d0 < d1 else (d1, 1.0)

    def split(self, t: float) -> tuple["Seg", "Seg"]:
        m = self.point(t)
        if self.kind == "line":
            return Seg("line", self.p0, m, width=self.width), Seg("line", m, self.p1, width=self.width)
        s1 = self.sweep * t
        return (Seg("arc", self.p0, m, self.c, self.r, self.a0, s1, self.width),
                Seg("arc", m, self.p1, self.c, self.r, self.a0 + s1, self.sweep - s1, self.width))

    def bbox(self) -> tuple[float, float, float, float]:
        pts = self.samples(0.25)
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)

    def axis_aligned(self, tol_deg: float = 0.5) -> bool:
        if self.kind != "line":
            return False
        a = math.degrees(math.atan2(self.p1[1] - self.p0[1], self.p1[0] - self.p0[0])) % 90
        return a < tol_deg or a > 90 - tol_deg


def _circumcenter(a: XY, b: XY, c: XY) -> XY | None:
    d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(d) < 1e-9:
        return None
    ux = ((a[0] ** 2 + a[1] ** 2) * (b[1] - c[1]) + (b[0] ** 2 + b[1] ** 2) * (c[1] - a[1])
          + (c[0] ** 2 + c[1] ** 2) * (a[1] - b[1])) / d
    uy = ((a[0] ** 2 + a[1] ** 2) * (c[0] - b[0]) + (b[0] ** 2 + b[1] ** 2) * (a[0] - c[0])
          + (c[0] ** 2 + c[1] ** 2) * (b[0] - a[0])) / d
    return (ux, uy)


def _bezier(p: list[XY], t: float) -> XY:
    u = 1 - t
    w = (u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3)
    return (sum(wi * q[0] for wi, q in zip(w, p)), sum(wi * q[1] for wi, q in zip(w, p)))


def bezier_to_segs(p: list[XY], width: float) -> list[Seg]:
    """A cubic bezier as one exact arc when it is circular (CAD arcs always are), else a short polyline."""
    a, b = p[0], p[3]
    m = _bezier(p, 0.5)
    chord = math.dist(a, b)
    if chord < 1e-6 and math.dist(a, m) < 1e-6:
        return []
    c = _circumcenter(a, m, b)
    if c is not None:
        r = math.dist(c, a)
        tol = max(0.01, 0.004 * r)
        if r < 1e5 and all(abs(math.dist(_bezier(p, t), c) - r) <= tol for t in (0.25, 0.75)):
            a0 = math.atan2(a[1] - c[1], a[0] - c[0])
            am = math.atan2(m[1] - c[1], m[0] - c[0])
            a1 = math.atan2(b[1] - c[1], b[0] - c[0])
            ccw = (a1 - a0) % TAU
            sweep = ccw if (am - a0) % TAU <= ccw + 1e-9 else ccw - TAU
            return [Seg("arc", a, b, c, r, a0, sweep, width)]
    pts = [_bezier(p, i / 8) for i in range(9)]
    return [Seg("line", pts[i], pts[i + 1], width=width) for i in range(8) if math.dist(pts[i], pts[i + 1]) > 1e-6]


# --------------------------------------------------------------------------- #
# Reading the page
# --------------------------------------------------------------------------- #


@dataclass
class Text:
    text: str
    x: float  # centre, paper mm, Y up
    y: float
    angle: float
    h: float  # text height mm


def _page_segments(page: pymupdf.Page) -> tuple[list[Seg], list[Seg], float, float]:
    """(wide segments, thin segments, wide width, thin width) in paper mm, Y up."""
    H = page.rect.height
    paths = page.get_drawings()
    weight: Counter = Counter()
    for p in paths:
        if "s" in (p.get("type") or "") and p.get("width"):
            weight[round(p["width"], 2)] += len(p["items"])
    if not weight:
        return [], [], 0.0, 0.0
    thin_w = weight.most_common(1)[0][0]
    wide_cands = [w for w, n in weight.items() if n >= 12 and w >= 1.3 * thin_w]
    wide_w = max(wide_cands) if wide_cands else thin_w
    wide: list[Seg] = []
    thin: list[Seg] = []
    min_thin = MIN_THIN / PT_TO_MM

    def P(q) -> XY:
        return (q.x * PT_TO_MM, (H - q.y) * PT_TO_MM)

    for p in paths:
        if "s" not in (p.get("type") or ""):
            continue  # filled arrow heads / solid areas
        w = float(p.get("width") or 0.0)
        if wide_w > thin_w and w >= 0.85 * wide_w:
            bucket = wide
        elif abs(w - thin_w) <= 0.15 * thin_w:
            bucket = thin
        else:
            continue  # title block / frame classes
        chain: list[XY] = []  # consecutive wide line items: tessellated arcs are re-fitted below

        def flush() -> None:
            if len(chain) >= 2:
                wide.extend(_polyline_to_segs(chain, w))
            chain.clear()

        for it in p["items"]:
            if it[0] == "l":
                if bucket is thin and abs(it[2] - it[1]) < min_thin:
                    continue
                a, b = P(it[1]), P(it[2])
                if math.dist(a, b) <= 1e-4:
                    continue
                if bucket is wide:
                    if chain and math.dist(chain[-1], a) > 1e-3:
                        flush()
                    if not chain:
                        chain.append(a)
                    chain.append(b)
                    continue
                bucket.append(Seg("line", a, b, width=w))
                continue
            if bucket is wide:
                flush()
            if it[0] == "c":
                bucket.extend(bezier_to_segs([P(it[1]), P(it[2]), P(it[3]), P(it[4])], w))
            elif it[0] == "re":
                r = it[1]
                q = [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
                qq = [(x * PT_TO_MM, (H - y) * PT_TO_MM) for x, y in q]
                bucket.extend(Seg("line", qq[i], qq[(i + 1) % 4], width=w) for i in range(4))
            elif it[0] == "qu":
                q = it[1]
                qq = [P(q.ul), P(q.ur), P(q.lr), P(q.ll)]
                bucket.extend(Seg("line", qq[i], qq[(i + 1) % 4], width=w) for i in range(4))
        if bucket is wide:
            flush()
    return wide, thin, wide_w * PT_TO_MM, thin_w * PT_TO_MM


def _arc_through(pts: list[XY], width: float, tol: float) -> Seg | None:
    """One arc through a run of polyline vertices, or None when they are not on a common circle."""
    c, r, res = _circle_fit(pts)
    if res > tol or r > 2000 or r < 0.05:
        return None
    a0 = math.atan2(pts[0][1] - c[1], pts[0][0] - c[0])
    sweep = 0.0
    prev = a0
    for p in pts[1:]:
        a = math.atan2(p[1] - c[1], p[0] - c[0])
        d = (a - prev + math.pi) % TAU - math.pi
        if sweep and (d > 0) != (sweep > 0):
            return None  # direction reverses: not a single arc
        sweep += d
        prev = a
    if abs(sweep) < math.radians(8):
        return None
    return Seg("arc", pts[0], pts[-1], c, r, a0, sweep, width)


def _polyline_to_segs(pts: list[XY], width: float, tol: float = 0.012) -> list[Seg]:
    """Re-fit tessellated arcs: greedy longest runs of >= 5 short chords on one circle become an exact arc."""
    out: list[Seg] = []
    i, n = 0, len(pts)
    while i < n - 1:
        best_j, best = i + 1, None
        if math.dist(pts[i], pts[i + 1]) < 2.0:
            j = i + 5
            while j < n:
                if math.dist(pts[j - 1], pts[j]) >= 2.0:
                    break
                arc = _arc_through(pts[i:j + 1], width, tol)
                if arc is None:
                    break
                best_j, best = j, arc
                j += 1
        if best is not None:
            out.append(best)
            i = best_j
        else:
            out.append(Seg("line", pts[i], pts[i + 1], width=width))
            i += 1
    return out


def _page_texts(page: pymupdf.Page) -> list[Text]:
    H = page.rect.height
    out: list[Text] = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            dx, dy = line.get("dir", (1.0, 0.0))
            ang = math.degrees(math.atan2(-dy, dx))
            txt = " ".join(s.get("text", "").strip() for s in line.get("spans", []) if s.get("text", "").strip())
            if not txt:
                continue
            x0, y0, x1, y1 = line["bbox"]
            size = max((s.get("size", 0) for s in line.get("spans", [])), default=0)
            out.append(Text(txt, (x0 + x1) / 2 * PT_TO_MM, (H - (y0 + y1) / 2) * PT_TO_MM, ang, size * PT_TO_MM))
    return out


# --------------------------------------------------------------------------- #
# Components and views
# --------------------------------------------------------------------------- #


class _UF:
    def __init__(self, n: int) -> None:
        self.p = list(range(n))

    def find(self, a: int) -> int:
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a: int, b: int) -> None:
        self.p[self.find(a)] = self.find(b)


def _bb_union(bbs) -> tuple[float, float, float, float]:
    bbs = list(bbs)
    return (min(b[0] for b in bbs), min(b[1] for b in bbs), max(b[2] for b in bbs), max(b[3] for b in bbs))


def _seg_grid(segs: list[Seg], cell: float, pad: float) -> dict[tuple[int, int], list[int]]:
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, s in enumerate(segs):
        b = s.bbox() if s.kind == "arc" else (min(s.p0[0], s.p1[0]), min(s.p0[1], s.p1[1]),
                                               max(s.p0[0], s.p1[0]), max(s.p0[1], s.p1[1]))
        for gx in range(int((b[0] - pad) // cell), int((b[2] + pad) // cell) + 1):
            for gy in range(int((b[1] - pad) // cell), int((b[3] + pad) // cell) + 1):
                grid[(gx, gy)].append(i)
    return grid


def _components(segs: list[Seg], tol: float) -> list[list[int]]:
    """Connected groups of segments: shared end points (hashed), then T-junctions for the remaining free ends."""
    n = len(segs)
    uf = _UF(n)
    ends: dict[tuple[int, int], list[tuple[int, XY]]] = defaultdict(list)
    for i, s in enumerate(segs):
        for p in (s.p0, s.p1):
            ends[(round(p[0] / tol), round(p[1] / tol))].append((i, p))
    free: list[tuple[int, XY]] = []
    for (kx, ky), lst in ends.items():
        mates = [m for dx in (-1, 0, 1) for dy in (-1, 0, 1) for m in ends.get((kx + dx, ky + dy), ())]
        joined = False
        for i, p in lst:
            for j, q in mates:
                if j != i and math.dist(p, q) <= tol:
                    uf.union(i, j)
                    joined = True
        if not joined or len(mates) == 1:
            free.extend(lst)
    cell = 5.0
    grid = _seg_grid(segs, cell, tol)
    for i, p in free:
        for j in grid.get((int(p[0] // cell), int(p[1] // cell)), ()):
            if j != i and uf.find(i) != uf.find(j) and segs[j].dist_to(p)[0] <= tol:
                uf.union(i, j)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        groups[uf.find(i)].append(i)
    return list(groups.values())


@dataclass
class View:
    bbox: tuple[float, float, float, float]
    segs: list[Seg]
    outer: list[Seg]  # the component that spans the view bbox

    @property
    def w(self) -> float:
        return self.bbox[2] - self.bbox[0]

    @property
    def h(self) -> float:
        return self.bbox[3] - self.bbox[1]


def _views(wide: list[Seg], page_w: float, page_h: float, tol: float) -> list[View]:
    comps = _components(wide, tol)
    info = []
    for c in comps:
        bb = _bb_union(wide[i].bbox() for i in c)
        info.append((c, bb, (bb[2] - bb[0]) * (bb[3] - bb[1])))
    info.sort(key=lambda t: -t[2])
    views: list[dict] = []
    for c, bb, area in info:
        if (bb[2] - bb[0]) > 0.8 * page_w and (bb[3] - bb[1]) > 0.8 * page_h:
            continue  # thick sheet frame
        host = next((v for v in views if bb[0] >= v["bb"][0] - tol and bb[1] >= v["bb"][1] - tol
                     and bb[2] <= v["bb"][2] + tol and bb[3] <= v["bb"][3] + tol), None)
        if host:
            host["segs"].extend(wide[i] for i in c)
        else:
            views.append({"bb": bb, "segs": [wide[i] for i in c], "outer": [wide[i] for i in c]})
    out = []
    for v in views:
        lines = [s for s in v["outer"] if s.kind == "line"]
        tot = sum(s.length for s in lines) or 1.0
        aligned = sum(s.length for s in lines if s.axis_aligned()) / tot
        if aligned < 0.6:
            continue  # isometric / pictorial view
        if (v["bb"][2] - v["bb"][0]) < 4 or (v["bb"][3] - v["bb"][1]) < 2:
            continue
        out.append(View(v["bb"], v["segs"], v["outer"]))
    return out


# --------------------------------------------------------------------------- #
# Planar faces
# --------------------------------------------------------------------------- #


@dataclass
class Loop:
    segs: list[Seg]  # oriented counter-clockwise, consecutive (p1 of one == p0 of the next)
    area: float

    def polyline(self, step: float = 0.5) -> list[XY]:
        pts: list[XY] = []
        for s in self.segs:
            sp = s.samples(step)
            pts.extend(sp if not pts else sp[1:])
        return pts

    def bbox(self) -> tuple[float, float, float, float]:
        return _bb_union(s.bbox() for s in self.segs)

    def contains(self, p: XY) -> bool:
        return _point_in_poly(p, self.polyline())


def _signed_area(pts: list[XY]) -> float:
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
                     for i in range(len(pts)))


def _point_in_poly(p: XY, poly: list[XY]) -> bool:
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xi > x:
                inside = not inside
    return inside


def _dedupe(segs: list[Seg], tol: float) -> list[Seg]:
    out: list[Seg] = []
    seen: set = set()
    for s in segs:
        m = s.point(0.5)
        k = tuple(sorted([(round(s.p0[0] / tol), round(s.p0[1] / tol)), (round(s.p1[0] / tol), round(s.p1[1] / tol))])) + (
            (round(m[0] / tol), round(m[1] / tol)),)
        if k in seen or s.length < tol:
            continue
        seen.add(k)
        out.append(s)
    return out


def _split_at_junctions(segs: list[Seg], tol: float) -> list[Seg]:
    cell = 5.0
    pgrid: dict[tuple[int, int], list[XY]] = defaultdict(list)
    for s in segs:
        for p in (s.p0, s.p1):
            pgrid[(int(p[0] // cell), int(p[1] // cell))].append(p)
    out: list[Seg] = []
    for s in segs:
        b = s.bbox()
        pts = [p for gx in range(int((b[0] - tol) // cell), int((b[2] + tol) // cell) + 1)
               for gy in range(int((b[1] - tol) // cell), int((b[3] + tol) // cell) + 1) for p in pgrid.get((gx, gy), ())]
        ts = sorted({round(t, 9) for p in pts for d, t in [s.dist_to(p)] if d <= tol and tol < t * s.length < s.length - tol})
        if not ts:
            out.append(s)
            continue
        rest, done = s, 0.0
        for t in ts:
            local = (t - done) / (1 - done)
            a, rest = rest.split(local)
            out.append(a)
            done = t
        out.append(rest)
    return out


def planar_loops(segs: list[Seg], tol: float = 0.05) -> list[Loop]:
    """All bounded faces of the segment arrangement (counter-clockwise), via a half-edge walk."""
    segs = _dedupe(_split_at_junctions(segs, tol), tol)
    keys: dict[tuple[int, int], int] = {}
    verts: list[XY] = []

    def vid(p: XY) -> int:
        k = (round(p[0] / tol), round(p[1] / tol))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                j = keys.get((k[0] + dx, k[1] + dy))
                if j is not None and math.dist(verts[j], p) <= tol * 1.5:
                    return j
        keys[k] = len(verts)
        verts.append(p)
        return len(verts) - 1

    edges = []  # (u, v, seg oriented u->v)
    for s in segs:
        u, v = vid(s.p0), vid(s.p1)
        if u == v:
            continue
        edges.append((u, v, s))
    # prune dangling edges
    alive = [True] * len(edges)
    changed = True
    while changed:
        changed = False
        deg: Counter = Counter()
        for i, (u, v, _) in enumerate(edges):
            if alive[i]:
                deg[u] += 1
                deg[v] += 1
        for i, (u, v, _) in enumerate(edges):
            if alive[i] and (deg[u] < 2 or deg[v] < 2):
                alive[i] = False
                changed = True
    half: list[tuple[int, int, Seg]] = []
    for i, (u, v, s) in enumerate(edges):
        if alive[i]:
            half.append((u, v, s))
            half.append((v, u, s.reversed()))
    out_by_v: dict[int, list[int]] = defaultdict(list)
    for h, (u, v, s) in enumerate(half):
        out_by_v[u].append(h)
    for u in out_by_v:
        out_by_v[u].sort(key=lambda h: half[h][2].direction_from_start())
    twin = {h: h ^ 1 for h in range(len(half))}
    used = [False] * len(half)
    loops: list[Loop] = []
    for h0 in range(len(half)):
        if used[h0]:
            continue
        cyc, h, guard = [], h0, 0
        while not used[h] and guard < 100000:
            used[h] = True
            cyc.append(half[h][2])
            v = half[h][1]
            lst = out_by_v[v]
            i = lst.index(twin[h])
            h = lst[(i - 1) % len(lst)]
            guard += 1
        if h != h0 or len(cyc) < 1:
            continue
        lp = Loop(cyc, 0.0)
        lp.area = _signed_area(lp.polyline(0.2))
        if lp.area > tol * tol * 4:
            loops.append(lp)
    return loops


def merge_segments(segs: list[Seg], tol: float = 0.02) -> list[Seg]:
    """Join consecutive collinear lines and co-circular arcs of a closed loop."""
    out: list[Seg] = []
    for s in segs:
        if out:
            p = out[-1]
            if p.kind == s.kind == "line":
                d1 = (p.p1[0] - p.p0[0], p.p1[1] - p.p0[1])
                d2 = (s.p1[0] - s.p0[0], s.p1[1] - s.p0[1])
                cross = d1[0] * d2[1] - d1[1] * d2[0]
                if abs(cross) <= tol * max(math.hypot(*d1), math.hypot(*d2)) and d1[0] * d2[0] + d1[1] * d2[1] > 0:
                    out[-1] = Seg("line", p.p0, s.p1, width=p.width)
                    continue
            if (p.kind == s.kind == "arc" and math.dist(p.c, s.c) <= tol and abs(p.r - s.r) <= tol
                    and (p.sweep > 0) == (s.sweep > 0)):
                out[-1] = Seg("arc", p.p0, s.p1, p.c, p.r, p.a0, p.sweep + s.sweep, p.width)
                continue
        out.append(s)
    # wrap-around merge (first and last)
    if len(out) > 1:
        a, b = out[-1], out[0]
        if a.kind == b.kind == "arc" and math.dist(a.c, b.c) <= tol and abs(a.r - b.r) <= tol and (a.sweep > 0) == (b.sweep > 0):
            out = [Seg("arc", a.p0, b.p1, a.c, a.r, a.a0, a.sweep + b.sweep, a.width)] + out[1:-1]
        elif a.kind == b.kind == "line":
            d1 = (a.p1[0] - a.p0[0], a.p1[1] - a.p0[1])
            d2 = (b.p1[0] - b.p0[0], b.p1[1] - b.p0[1])
            if abs(d1[0] * d2[1] - d1[1] * d2[0]) <= tol * max(math.hypot(*d1), math.hypot(*d2)) and d1[0] * d2[0] + d1[1] * d2[1] > 0:
                out = [Seg("line", a.p0, b.p1, width=a.width)] + out[1:-1]
    return out


# --------------------------------------------------------------------------- #
# Shape classification (part millimetres, raw values - snapping happens later)
# --------------------------------------------------------------------------- #


def classify(segs: list[Seg], tol: float = 0.02) -> dict:
    """Shape descriptor of a closed counter-clockwise loop."""
    segs = merge_segments(segs, tol)
    arcs = [s for s in segs if s.kind == "arc"]
    lines = [s for s in segs if s.kind == "line"]
    ctol = tol + 0.01 * (arcs[0].r if arcs else 0.0)
    if not lines and arcs and all(math.dist(a.c, arcs[0].c) <= ctol and abs(a.r - arcs[0].r) <= ctol for a in arcs):
        n = len(arcs)
        return {"shape": "circle", "center": [sum(a.c[0] for a in arcs) / n, sum(a.c[1] for a in arcs) / n],
                "diameter": 2 * sum(a.r for a in arcs) / n}
    alt = len(segs) % 2 == 0 and all((segs[i].kind == "arc") != (segs[(i + 1) % len(segs)].kind == "arc")
                                      for i in range(len(segs)))
    if len(segs) == 4 and alt and len(arcs) == 2 and abs(arcs[0].r - arcs[1].r) <= tol \
            and all(abs(abs(a.sweep) - math.pi) <= 0.01 for a in arcs):
        c0, c1 = arcs[0].c, arcs[1].c
        return {"shape": "slot", "start": list(c0), "end": list(c1), "width": 2 * arcs[0].r}
    if (len(segs) == 8 and alt and len({round(a.r / tol) for a in arcs}) == 1
            and all(abs(abs(a.sweep) - math.pi / 2) <= 0.01 for a in arcs)) or (len(segs) == 4 and not arcs):
        d0 = math.atan2(lines[0].p1[1] - lines[0].p0[1], lines[0].p1[0] - lines[0].p0[0])
        ok = True
        for ln in lines:
            d = math.atan2(ln.p1[1] - ln.p0[1], ln.p1[0] - ln.p0[0]) - d0
            ok &= abs(math.sin(2 * d)) < 0.01
        if ok:
            r = arcs[0].r if arcs else 0.0
            pts = [p for ln in lines for p in (ln.p0, ln.p1)]
            cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
            ux, uy = math.cos(d0), math.sin(d0)
            along = [((p[0] - cx) * ux + (p[1] - cy) * uy) for p in pts]
            across = [(-(p[0] - cx) * uy + (p[1] - cy) * ux) for p in pts]
            L, W = max(along) - min(along), max(across) - min(across)
            rot = math.degrees(d0) % 180
            if rot >= 135:
                rot -= 180
            elif rot >= 45:
                rot, L, W = rot - 90, W, L
            return {"shape": "rect", "center": [cx, cy], "length_x": L, "width_y": W, "corner_radius": r,
                    "rotation_deg": 0.0 if abs(rot) < 0.01 else rot}
    return {"shape": "contour", "segments": contour_segments(segs)}


def contour_segments(segs: list[Seg]) -> list[dict]:
    """Loop as start point + line / arc moves (PartSpec ``contour`` format)."""
    out = [{"type": "start", "x": segs[0].p0[0], "y": segs[0].p0[1]}]
    for s in segs:
        if s.kind == "line":
            out.append({"type": "line", "x": s.p1[0], "y": s.p1[1]})
        else:
            out.append({"type": "arc", "x": s.p1[0], "y": s.p1[1], "cx": s.c[0], "cy": s.c[1],
                        "dir": "ccw" if s.sweep > 0 else "cw"})
    return out


def _extract_circles(segs: list[Seg], tol: float) -> tuple[list[dict], list[Seg]]:
    """Full circles (arcs of one centre + radius adding up to 360 deg) leave the face graph as their own loops.

    A ~3/4 arc concentric with a smaller full circle is the ISO 6410 thread major-diameter mark of a tapped hole.
    """
    groups: list[list[int]] = []
    for i, s in enumerate(segs):
        if s.kind != "arc":
            continue
        for g in groups:
            a = segs[g[0]]
            if math.dist(a.c, s.c) <= 3 * tol and abs(a.r - s.r) <= 3 * tol:
                g.append(i)
                break
        else:
            groups.append([i])
    used: set[int] = set()
    circles: list[dict] = []
    for g in groups:
        tot = sum(abs(segs[i].sweep) for i in g)
        if abs(tot - TAU) <= 0.06:
            n = len(g)
            c = (sum(segs[i].c[0] for i in g) / n, sum(segs[i].c[1] for i in g) / n)
            circles.append({"center": c, "r": sum(segs[i].r for i in g) / n})
            used.update(g)
    for g in groups:
        if used.intersection(g):
            continue
        tot = math.degrees(sum(abs(segs[i].sweep) for i in g))
        a = segs[g[0]]
        host = [c for c in circles if math.dist(c["center"], a.c) <= tol and c["r"] < a.r]
        if 220 <= tot <= 320 and host:
            max(host, key=lambda c: c["r"])["thread_major"] = 2 * a.r
            used.update(g)
    return circles, [s for i, s in enumerate(segs) if i not in used]


# --------------------------------------------------------------------------- #
# Scale + snapping
# --------------------------------------------------------------------------- #

NUM_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)(?![\w])")


def _numbers(texts: list[Text]) -> list[float]:
    out = []
    for t in texts:
        for m in NUM_RE.finditer(t.text.replace("Ø", " ").replace("R", " ").replace("M", " ")):
            try:
                out.append(float(m.group(1).replace(",", ".")))
            except ValueError:
                pass
    return out


def choose_scale(w_paper: float, h_paper: float, texts: list[Text], extra_sizes: list[float] = ()) -> tuple[float, str]:
    """Drawing scale (paper mm per part mm) whose part sizes match dimension numbers on the sheet."""
    nums = _numbers(texts)
    best = (-1e9, 1.0, "")
    for s in ISO_SCALES:
        W, H = w_paper / s, h_paper / s
        score = 0.0
        why = []
        for v, name in ((W, "width"), (H, "height"), *((e / s, "view") for e in extra_sizes)):
            if any(abs(v - n) <= 0.03 + 0.0005 * v for n in nums):
                score += 3
                why.append(f"{name} {v:.2f} matches a dimension")
            elif abs(v - round(v)) < 0.03:
                score += 0.5
        score -= 0.05 * abs(math.log(s))  # prefer 1:1 on ties
        if score > best[0]:
            best = (score, s, "; ".join(why) or "no matching dimension text")
    return best[1], best[2]


class Snapper:
    """Paper drawings carry ~0.03 mm of export jitter: snap to the values the designer actually typed."""

    def __init__(self, k: float, numbers: list[float]) -> None:
        self.tol = max(0.015, 0.045 / k)
        self.nums = sorted({n for n in numbers if 0 < n < 5000})

    def size(self, v: float) -> float:
        """Lengths / diameters / radii: dimension numbers first, then a 0.05 grid."""
        for n in self.nums:
            if abs(n - v) <= self.tol:
                return n
        return self.grid(v, 0.05)

    def grid(self, v: float, step: float) -> float:
        """Coarse grids first (1, 0.5, 0.1 ...): jitter can sit half-way between two 0.05 steps."""
        for st in (1.0, 0.5, 0.1, step):
            if st < step:
                continue
            g = round(round(v / st) * st, 4)
            if abs(g - v) <= self.tol:
                return g
        return round(v, 3)

    def residual(self, v: float, step: float) -> float:
        return abs(round(v / step) * step - v)


def _snap_point(p: XY, poles: list[XY], sn: Snapper) -> tuple[XY, str]:
    """Cartesian (0.5 mm grid) or polar (r on a 0.25 grid, angle on 0.5 deg) around an already fixed centre -
    whichever explains the measured point best. Falls back to the 0.05 grid ("grid": no clean interpretation)."""
    xy_res = math.hypot(sn.residual(p[0], 0.5), sn.residual(p[1], 0.5))
    xy = (round(round(p[0] * 2) / 2, 3), round(round(p[1] * 2) / 2, 3))
    pol: tuple[float, XY, str] | None = None
    for c in poles:
        r = math.dist(p, c)
        if r < 2.0:
            continue
        a = math.degrees(math.atan2(p[1] - c[1], p[0] - c[0]))
        rr, aa = round(r * 2) / 2, round(a * 2) / 2
        q = (c[0] + rr * math.cos(math.radians(aa)), c[1] + rr * math.sin(math.radians(aa)))
        d = math.dist(p, q)
        if pol is None or d < pol[0]:
            pol = (d, (round(q[0], 4), round(q[1], 4)), f"polar r={rr:g} a={aa:g} around ({c[0]:g},{c[1]:g})")
    # cartesian first; polar only when it explains the point clearly better (it has more freedom)
    if pol and xy_res > 0.5 * sn.tol and pol[0] < 0.6 * xy_res and pol[0] <= sn.tol * 1.5:
        return pol[1], pol[2]
    if xy_res <= sn.tol:
        return xy, "xy"
    if pol and pol[0] <= sn.tol * 1.5:
        return pol[1], pol[2]
    return (sn.grid(p[0], 0.05), sn.grid(p[1], 0.05)), "grid"


def _snap_slot(s: dict, poles: list[XY], sn: Snapper) -> dict:
    """A slot is dimensioned either by its two arc centres or by mid point + centre distance + angle."""
    a0, b0 = tuple(s["start"]), tuple(s["end"])
    a, wa = _snap_point(a0, poles, sn)
    b, wb = _snap_point(b0, poles, sn)
    res_ends = math.dist(a, a0) + math.dist(b, b0) + (0.5 if "grid" in (wa, wb) else 0.0)
    mid0 = ((a0[0] + b0[0]) / 2, (a0[1] + b0[1]) / 2)
    m, wm = _snap_point(mid0, poles, sn)
    L = sn.size(math.dist(a0, b0))
    ang0 = math.degrees(math.atan2(b0[1] - a0[1], b0[0] - a0[0]))
    ang = round(ang0 * 2) / 2
    ux, uy = math.cos(math.radians(ang)), math.sin(math.radians(ang))
    a2 = (round(m[0] - ux * L / 2, 4), round(m[1] - uy * L / 2, 4))
    b2 = (round(m[0] + ux * L / 2, 4), round(m[1] + uy * L / 2, 4))
    res_mid = math.dist(a2, a0) + math.dist(b2, b0) + (0.5 if wm == "grid" else 0.0)
    out = dict(s)
    if res_mid < res_ends:
        out["start"], out["end"], why = list(a2), list(b2), f"mid {wm}, cc {L:g}, angle {ang:g}"
    else:
        out["start"], out["end"], why = list(a), list(b), f"{wa} / {wb}"
    out["width"] = sn.size(s["width"])
    out["length_cc"] = round(math.dist(out["start"], out["end"]), 3)
    out["angle_deg"] = round(math.degrees(math.atan2(out["end"][1] - out["start"][1], out["end"][0] - out["start"][0])) % 180, 3)
    out["_snap"] = why
    return out


# --------------------------------------------------------------------------- #
# The reading
# --------------------------------------------------------------------------- #


@dataclass
class LoopInfo:
    id: str
    shape: dict
    bbox: tuple[float, float, float, float]
    area: float
    group: str | None = None  # concentric circle stack id
    inside: str | None = None  # id of the enclosing loop (nested features)
    texts: list[str] = field(default_factory=list)
    depth_hints: list[dict] = field(default_factory=list)
    face_level: dict | None = None  # island / pocket evidence from the side views
    snap: str = ""


@dataclass
class VectorReading:
    ok: bool
    reason: str = ""
    scale: float = 1.0
    scale_reason: str = ""
    stock: tuple[float, float] | None = None  # plan view size L x W (part mm)
    thickness: float | None = None  # from the front / side view
    projection: str = "first_angle"
    outline: dict | None = None
    zones: list[dict] = field(default_factory=list)  # plan outline split into regions (step zones)
    loops: list[LoopInfo] = field(default_factory=list)
    patterns: list[dict] = field(default_factory=list)
    views: dict[str, list[float]] = field(default_factory=dict)  # name -> paper bbox
    face_profile: dict = field(default_factory=dict)  # view -> [{from, to, drop_face, drop_back}]
    texts: list[dict] = field(default_factory=list)
    plan_origin_paper: XY = (0.0, 0.0)
    page_size: XY = (0.0, 0.0)
    notes: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        from dataclasses import asdict

        return asdict(self)

    def loop(self, lid: str) -> LoopInfo | None:
        return next((li for li in self.loops if li.id == lid), None)


def _to_part(s: Seg, o: XY, k: float) -> Seg:
    f = lambda p: ((p[0] - o[0]) / k, (p[1] - o[1]) / k)  # noqa: E731
    if s.kind == "line":
        return Seg("line", f(s.p0), f(s.p1), width=s.width)
    return Seg("arc", f(s.p0), f(s.p1), f(s.c), s.r / k, s.a0, s.sweep, s.width)


def _cross_extent(segs: list[Seg], at: float, vertical: bool) -> tuple[float, float] | None:
    """Min / max of a view's edges crossed by the line x=at (vertical) or y=at."""
    hits: list[float] = []
    for s in segs:
        pts = s.samples(0.2)
        for a, b in zip(pts, pts[1:]):
            u0, u1 = (a[0], b[0]) if vertical else (a[1], b[1])
            if min(u0, u1) - 1e-6 <= at <= max(u0, u1) + 1e-6:
                if abs(u1 - u0) < 1e-9:
                    hits.extend([a[1], b[1]] if vertical else [a[0], b[0]])
                else:
                    t = (at - u0) / (u1 - u0)
                    hits.append(a[1] + (b[1] - a[1]) * t if vertical else a[0] + (b[0] - a[0]) * t)
    return (min(hits), max(hits)) if hits else None


def _face_profile(view: View, plan: View, k: float, horizontal: bool, plan_face_low: bool) -> list[dict]:
    """Drop of the plan face (and of the back face) along the view: [{from, to, drop_face, drop_back}] in part mm.

    ``horizontal``: front view (runs along plan X); otherwise side view (runs along plan Y).
    """
    segs = view.outer
    lo_all, hi_all = (view.bbox[1], view.bbox[3]) if horizontal else (view.bbox[0], view.bbox[2])
    a0, a1 = (view.bbox[0], view.bbox[2]) if horizontal else (view.bbox[1], view.bbox[3])
    o = plan.bbox[0] if horizontal else plan.bbox[1]
    step = 0.25 * k
    out: list[dict] = []
    v = a0 + step / 2
    while v < a1:
        ext = _cross_extent(segs, v, vertical=horizontal)
        if ext:
            lo, hi = ext
            face, back = (lo - lo_all, hi_all - hi) if plan_face_low else (hi_all - hi, lo - lo_all)
            d = (round(face / k / 0.05) * 0.05, round(back / k / 0.05) * 0.05)
            pos = (v - o) / k
            if out and (out[-1]["drop_face"], out[-1]["drop_back"]) == d:
                out[-1]["to"] = round(pos + 0.125, 2)
            else:
                out.append({"from": round(max(0.0, pos - 0.125), 2), "to": round(pos + 0.125, 2),
                            "drop_face": round(d[0], 2), "drop_back": round(d[1], 2)})
        v += step
    return out


def _drop_at(profile: list[dict], pos: float) -> tuple[float, float] | None:
    for r in profile:
        if r["from"] - 1e-6 <= pos <= r["to"] + 1e-6:
            return r["drop_face"], r["drop_back"]
    return None


def read_vector_drawing(pdf_path: Path, page_index: int = 0) -> VectorReading:
    doc = pymupdf.open(pdf_path)
    try:
        page = doc[page_index]
        pw, ph = page.rect.width * PT_TO_MM, page.rect.height * PT_TO_MM
        wide, thin, wide_w, thin_w = _page_segments(page)
        texts = _page_texts(page)
    finally:
        doc.close()
    rd = VectorReading(ok=False, page_size=(pw, ph))
    if len(wide) < 4 or wide_w <= thin_w:
        rd.reason = "no distinct wide (visible-edge) line class: not a CAD vector drawing"
        return rd
    tol = 0.05
    views = _views(wide, pw, ph, tol=0.1)
    if not views:
        rd.reason = "no orthographic view found"
        return rd
    # plan view = the view with the most closed inner shapes (holes, pockets, contours)
    scored = []
    for v in views:
        inner = [s for s in v.segs if all(s is not o for o in v.outer)]
        scored.append((len(_components(inner, tol)) if inner else 0, v.w * v.h, v))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    plan = scored[0][2]
    front = side = None
    for v in views:
        if v is plan:
            continue
        if abs(v.bbox[0] - plan.bbox[0]) < 0.5 and abs(v.bbox[2] - plan.bbox[2]) < 0.5 and v.h < plan.h:
            front = front or v
        elif abs(v.bbox[1] - plan.bbox[1]) < 0.5 and abs(v.bbox[3] - plan.bbox[3]) < 0.5 and v.w < plan.w:
            side = side or v
    extra = [front.h] if front else ([side.w] if side else [])
    k, why = choose_scale(plan.w, plan.h, texts, extra)
    nums = _numbers(texts)
    sn = Snapper(k, nums)
    rd.scale, rd.scale_reason = k, why
    o = (plan.bbox[0], plan.bbox[1])
    rd.plan_origin_paper = o
    def stock_size(v: float) -> float:  # overall sizes are always dimensioned: snap generously to the text
        near = [n for n in nums if abs(n - v) <= 0.12 + 0.001 * v]
        return min(near, key=lambda n: abs(n - v)) if near else sn.size(v)

    rd.stock = (stock_size(plan.w / k), stock_size(plan.h / k))
    rd.views = {"plan": [round(v, 2) for v in plan.bbox]}
    # first-angle projection (ISO E): the face turned to the plan viewer is on the far side of a neighbouring view
    if front:
        rd.views["front"] = [round(v, 2) for v in front.bbox]
        front_low = front.bbox[3] <= plan.bbox[1] + 0.5  # front view below the plan -> plan face at its bottom
        rd.face_profile["front"] = _face_profile(front, plan, k, True, front_low)
        rd.thickness = sn.size(front.h / k)
    if side:
        rd.views["side"] = [round(v, 2) for v in side.bbox]
        side_right = side.bbox[0] >= plan.bbox[2] - 0.5  # side view right of the plan -> plan face at its right
        rd.face_profile["side"] = _face_profile(side, plan, k, False, not side_right)
        rd.thickness = rd.thickness or sn.size(side.w / k)

    # --- outline + zones -------------------------------------------------- #
    part = [_to_part(s, o, k) for s in plan.segs]
    outer_ids = {id(s) for s in plan.outer}
    outer_part = [p for p, s in zip(part, plan.segs) if id(s) in outer_ids]
    inner_part = [p for p, s in zip(part, plan.segs) if id(s) not in outer_ids]
    zone_loops = planar_loops(outer_part, tol / k)
    L, W = rd.stock
    rd.outline = {"shape": "rect", "center": [L / 2, W / 2], "length_x": L, "width_y": W, "corner_radius": 0.0,
                  "rotation_deg": 0.0}
    if len(zone_loops) == 1:
        sh = classify(zone_loops[0].segs)
        if sh["shape"] == "rect":
            rd.outline["corner_radius"] = sn.size(sh["corner_radius"]) if sh["corner_radius"] > 0.05 else 0.0
        elif sh["shape"] == "contour":
            rd.outline = _snap_shape(sh, sn, [])
    elif len(zone_loops) > 1:
        for i, lp in enumerate(sorted(zone_loops, key=lambda lp: (lp.bbox()[0], lp.bbox()[1]))):
            bb = [sn.grid(v, 0.05) for v in lp.bbox()]
            z = {"id": f"Z{i + 1}", "bbox": bb}
            cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
            for name, pos in (("front", cx), ("side", cy)):
                d = _drop_at(rd.face_profile.get(name, []), pos)
                if d:
                    z[f"{name}_drop_face"], z[f"{name}_drop_back"] = d
            rd.zones.append(z)

    # --- inner loops ------------------------------------------------------ #
    raw: list[tuple[dict, list[XY], float]] = []  # (shape, polyline, area)
    for c in (_components(inner_part, tol / k) if inner_part else []):
        circles, rest = _extract_circles([inner_part[i] for i in c], tol / k)
        for ci in circles:
            sh = {"shape": "circle", "center": list(ci["center"]), "diameter": 2 * ci["r"]}
            if "thread_major" in ci:
                sh["thread_major"] = ci["thread_major"]
            poly = [(ci["center"][0] + ci["r"] * math.cos(a * TAU / 72), ci["center"][1] + ci["r"] * math.sin(a * TAU / 72))
                    for a in range(72)]
            raw.append((sh, poly, math.pi * ci["r"] ** 2))
        if rest:
            loops_c = planar_loops(rest, tol / k)
            if loops_c:
                outer_lp = max(loops_c, key=lambda lp: lp.area)  # sub-faces of one component = internal edges
                sh = classify(outer_lp.segs)
                poly = outer_lp.polyline(0.3)
                if sh["shape"] == "contour":  # hand-tessellated / merged hole rings are still holes
                    c, r, res = _circle_fit(poly)
                    if r < 25 and res <= max(0.1, 0.08 * r):
                        sh = {"shape": "circle", "center": list(c), "diameter": 2 * r, "approx": True}
                raw.append((sh, poly, outer_lp.area))
    # chamfer / round edge lines just inside the outline are edge breaks, not features
    kept = []
    for sh, poly, area in raw:
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        if area > 0.8 * L * W and min(xs) < 1.2 and min(ys) < 1.2 and max(xs) > L - 1.2 and max(ys) > W - 1.2:
            rd.outline["edge_break_line_mm"] = round(min(min(xs), min(ys), L - max(xs), W - max(ys)), 2)
            continue
        kept.append((sh, poly, area))
    kept.sort(key=lambda t: -t[2])
    loops: list[LoopInfo] = []
    polys: list[list[XY]] = []
    for sh, poly, area in kept:
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        loops.append(LoopInfo(id="", shape=sh, bbox=(min(xs), min(ys), max(xs), max(ys)), area=round(area, 3)))
        polys.append(poly)
    for i, li in enumerate(loops):  # nesting
        c = ((li.bbox[0] + li.bbox[2]) / 2 + 1.3e-3, (li.bbox[1] + li.bbox[3]) / 2 + 0.7e-3)
        for j in range(i - 1, -1, -1):
            if loops[j].area > li.area * 1.01 and _point_in_poly(polys[i][0], polys[j]) and _point_in_poly(c, polys[j]):
                li.inside = j  # type: ignore[assignment]
                break
    order = sorted(range(len(loops)), key=lambda i: (-round((loops[i].bbox[1] + loops[i].bbox[3]) / 2, 0),
                                                       (loops[i].bbox[0] + loops[i].bbox[2]) / 2))
    new_id = {i: f"L{n + 1}" for n, i in enumerate(order)}
    for i, li in enumerate(loops):
        li.id = new_id[i]
        if li.inside is not None:
            li.inside = new_id[li.inside]  # type: ignore[index]
    loop_polys = {li.id: polys[i] for i, li in enumerate(loops)}
    loops.sort(key=lambda li: int(li.id[1:]))
    rd.loops = loops
    _snap_all(rd, sn)
    for li in rd.loops:
        li.bbox = tuple(round(v, 3) for v in li.bbox)  # type: ignore[assignment]

    # --- island / pocket evidence from the face profiles ----------------- #
    for li in rd.loops:
        ev = {}
        for name, lo, hi, out_lo, out_hi in (("front", li.bbox[0], li.bbox[2], 0.0, L), ("side", li.bbox[1], li.bbox[3], 0.0, W)):
            prof = rd.face_profile.get(name)
            if not prof:
                continue
            mid = _drop_at(prof, (lo + hi) / 2)
            outside = [d for d in (_drop_at(prof, lo - 1.0), _drop_at(prof, hi + 1.0)) if d]
            if mid is not None and outside:
                ev[name] = {"drop_inside": mid[0], "drop_outside": max(d[0] for d in outside)}
        if ev:
            li.face_level = ev

    # --- texts in part coordinates + association --------------------------- #
    pb = plan.bbox
    margin = 0.25 * max(plan.w, plan.h)
    for t in texts:
        inside_plan = pb[0] - margin <= t.x <= pb[2] + margin and pb[1] - margin <= t.y <= pb[3] + margin
        entry = {"text": t.text, "x": round((t.x - o[0]) / k, 2), "y": round((t.y - o[1]) / k, 2),
                 "angle": round(t.angle, 1), "where": "plan" if inside_plan else "sheet"}
        if inside_plan:
            p = (entry["x"], entry["y"])
            for li in sorted(rd.loops, key=lambda li: li.area):
                if _point_in_poly(p, loop_polys[li.id]):
                    entry["in_loop"] = li.id
                    li.texts.append(t.text)
                    break
        rd.texts.append(entry)
    _leader_links(rd, thin, texts, o, k, loop_polys)
    if front:
        _depth_hints(rd, thin, front, True, front.bbox[3] <= plan.bbox[1] + 0.5, o, k, sn)
    if side:
        _depth_hints(rd, thin, side, False, not (side.bbox[0] >= plan.bbox[2] - 0.5), o, k, sn)
    rd.ok = True
    return rd


# --------------------------------------------------------------------------- #
# Snapping, patterns
# --------------------------------------------------------------------------- #


def _snap_shape(sh: dict, sn: Snapper, poles: list[XY]) -> dict:
    s = dict(sh)
    if s["shape"] == "circle":
        (x, y), why = _snap_point(tuple(s["center"]), poles, sn)
        s["center"], s["diameter"], s["_snap"] = [x, y], sn.size(s["diameter"]), why
        if "thread_major" in s:
            s["thread_major"] = sn.size(s["thread_major"])
    elif s["shape"] == "slot":
        s = _snap_slot(s, poles, sn)
    elif s["shape"] == "rect":
        s["length_x"], s["width_y"] = sn.size(s["length_x"]), sn.size(s["width_y"])
        c0 = tuple(s["center"])
        offs = [(0.0, 0.0)]
        if abs(s["rotation_deg"]) < 0.01:  # pockets are dimensioned by their centre or by a corner
            hx, hy = s["length_x"] / 2, s["width_y"] / 2
            offs += [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]
        best = None
        for ox, oy in offs:
            q, w = _snap_point((c0[0] + ox, c0[1] + oy), poles, sn)
            cc = (round(q[0] - ox, 4), round(q[1] - oy, 4))
            res = math.dist(cc, c0) + (1.0 if w == "grid" else 0.0) + (0.001 if (ox, oy) != (0.0, 0.0) else 0.0)
            if best is None or res < best[0]:
                best = (res, cc, w if (ox, oy) == (0.0, 0.0) else f"corner {w}")
        c, why = best[1], best[2]
        s["center"] = list(c)
        s["corner_radius"] = sn.size(s["corner_radius"]) if s["corner_radius"] > 0.05 else 0.0
        s["rotation_deg"] = round(s["rotation_deg"] * 2) / 2 if abs(s["rotation_deg"] * 2 - round(s["rotation_deg"] * 2)) < 0.1 \
            else round(s["rotation_deg"], 3)
        s["_snap"] = why
    elif s["shape"] == "contour":
        raw = [dict(g) for g in s["segments"]]
        segs = []
        for g in raw:
            g = dict(g)
            g["x"], g["y"] = sn.grid(g["x"], 0.05), sn.grid(g["y"], 0.05)
            if g["type"] == "arc":
                g["cx"], g["cy"] = sn.grid(g["cx"], 0.05), sn.grid(g["cy"], 0.05)
            segs.append(g)
        # snapping end points and centres independently may break an arc (start/end no longer equidistant from the
        # centre): such arcs, and the end points they share, keep their measured values
        for _ in range(4):
            bad = False
            segs[-1]["x"], segs[-1]["y"] = segs[0]["x"], segs[0]["y"]  # closed: last end point == start
            for i in range(1, len(segs)):
                g = segs[i]
                if g["type"] != "arc":
                    continue
                p = segs[i - 1]
                r0 = math.hypot(p["x"] - g["cx"], p["y"] - g["cy"])
                r1 = math.hypot(g["x"] - g["cx"], g["y"] - g["cy"])
                if abs(r0 - r1) > 0.004 + 0.001 * r0:
                    bad = True
                    for j in (i - 1, i):
                        segs[j]["x"], segs[j]["y"] = round(raw[j]["x"], 4), round(raw[j]["y"], 4)
                    g["cx"], g["cy"] = round(raw[i]["cx"], 4), round(raw[i]["cy"], 4)
            if not bad:
                break
        # a closed contour: the last end point is the start point
        segs[-1]["x"], segs[-1]["y"] = segs[0]["x"], segs[0]["y"]
        s["segments"] = segs
    return s


def _circle_fit(pts: list[XY]) -> tuple[XY, float, float]:
    """Algebraic (Kasa) circle fit: centre, radius, max radial residual."""
    n = len(pts)
    mx, my = sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n
    u = [(p[0] - mx, p[1] - my) for p in pts]
    suu = sum(a * a for a, _ in u)
    svv = sum(b * b for _, b in u)
    suv = sum(a * b for a, b in u)
    suuu = sum(a ** 3 for a, _ in u)
    svvv = sum(b ** 3 for _, b in u)
    suvv = sum(a * b * b for a, b in u)
    svuu = sum(b * a * a for a, b in u)
    det = suu * svv - suv * suv
    if abs(det) < 1e-12:
        return (mx, my), 0.0, 1e9
    uc = (0.5 * (suuu + suvv) * svv - 0.5 * (svvv + svuu) * suv) / det
    vc = (0.5 * (svvv + svuu) * suu - 0.5 * (suuu + suvv) * suv) / det
    c = (uc + mx, vc + my)
    r = sum(math.dist(c, p) for p in pts) / n
    return c, r, max(abs(math.dist(c, p) - r) for p in pts)


def _snap_all(rd: VectorReading, sn: Snapper) -> None:
    """Snap every loop; hole patterns first (they fix jittered positions exactly), then polar chains."""
    circles = [li for li in rd.loops if li.shape["shape"] == "circle"]
    fixed: dict[str, XY] = {}
    # 1. concentric stacks
    gid = 0
    for a in circles:
        if a.group:
            continue
        mates = [b for b in circles if b is not a and math.dist(a.shape["center"], b.shape["center"]) <= sn.tol * 2]
        if mates:
            gid += 1
            stack = [a, *mates]
            avg = [sum(x.shape["center"][0] for x in stack) / len(stack), sum(x.shape["center"][1] for x in stack) / len(stack)]
            for x in stack:  # the members are drawn separately: averaging halves the export jitter
                x.group = f"G{gid}"
                x.shape = {**x.shape, "center": list(avg)}
    # 2. patterns of equal circles (one representative per concentric stack)
    reps: dict[str, LoopInfo] = {}
    for li in circles:  # the outer circle of a stack (countersink / thread / bore) is drawn most reliably
        key = li.group or li.id
        if key not in reps or li.shape["diameter"] > reps[key].shape["diameter"]:
            reps[key] = li
    by_d: list[tuple[float, list[LoopInfo]]] = []
    for li in sorted(reps.values(), key=lambda x: x.shape["diameter"]):
        d = li.shape["diameter"]
        if by_d and abs(by_d[-1][0] - d) <= max(0.1, 3 * sn.tol):
            by_d[-1][1].append(li)
        else:
            by_d.append((d, [li]))
    for d, group in by_d:
        rest = _find_grids(rd, group, sn, fixed)
        if len(rest) >= 3:
            _find_polar(rd, rest, sn, fixed)
    # 3. polar chains: fixed centres are poles for the others
    poles: list[XY] = []
    for li in rd.loops:
        if li.shape["shape"] == "circle" and li.id in fixed:
            li.snap = "pattern"
            poles.append(tuple(li.shape["center"]))  # type: ignore[arg-type]
    rep_ids = {r.id for r in reps.values()}
    todo = [li for li in sorted(rd.loops, key=lambda li: -li.area)
            if li.shape["shape"] == "circle" and li.id not in fixed and li.id in rep_ids]
    # round 0: clean cartesian positions; then polar rounds around everything fixed so far; finally the grid
    for rnd in range(8):
        progress = False
        for li in list(todo):
            sh = _snap_shape(li.shape, sn, poles if rnd else [])
            why = sh.get("_snap", "")
            c0 = li.shape["center"]
            clear = math.hypot(sn.residual(c0[0], 0.5), sn.residual(c0[1], 0.5)) <= 0.5 * sn.tol
            if why == "grid" or (rnd == 0 and not (why == "xy" and clear)):
                continue
            li.shape, li.snap = sh, sh.pop("_snap", "")
            fixed[li.id] = tuple(sh["center"])  # type: ignore[assignment]
            poles.append(tuple(sh["center"]))  # type: ignore[arg-type]
            todo.remove(li)
            progress = True
        if not progress and rnd > 0:
            break
    for li in todo:
        sh = _snap_shape(li.shape, sn, [])
        li.shape, li.snap = sh, sh.pop("_snap", "")
    for li in rd.loops:
        if li.shape["shape"] != "circle":
            sh = _snap_shape(li.shape, sn, poles)
            li.shape, li.snap = sh, sh.pop("_snap", "")
    # stacks share the representative's centre
    for li in circles:
        if li.group:
            rep = reps[li.group]
            li.shape["center"] = list(rep.shape["center"])
            if li is not rep:
                li.shape["diameter"] = sn.size(li.shape["diameter"])
                if "thread_major" in li.shape:
                    li.shape["thread_major"] = sn.size(li.shape["thread_major"])
                li.snap = li.snap or f"stack {li.group}"


def _find_grids(rd: VectorReading, group: list[LoopInfo], sn: Snapper, fixed: dict) -> list[LoopInfo]:
    rest = _find_grids_dir(rd, group, sn, fixed, transpose=False)
    return _find_grids_dir(rd, rest, sn, fixed, transpose=True) if len(rest) >= 3 else rest


def _find_grids_dir(rd: VectorReading, group: list[LoopInfo], sn: Snapper, fixed: dict, transpose: bool) -> list[LoopInfo]:
    """Rows (transpose: columns) of equally spaced equal holes that share their X (Y) set form a grid."""
    def uv(p):
        return (p[1], p[0]) if transpose else (p[0], p[1])

    pts = {li.id: uv(tuple(li.shape["center"])) for li in group}
    rows: dict[float, list[str]] = defaultdict(list)
    for lid, p in pts.items():
        key = next((r for r in rows if abs(r - p[1]) <= sn.tol * 3), p[1])
        rows[key].append(lid)
    used: set[str] = set()
    # rows with >= 3 equally spaced holes that share their X set form a grid
    cand = []
    for y, ids in rows.items():
        xs = sorted(pts[i][0] for i in ids)
        if len(xs) < 2:
            continue
        pitch = (xs[-1] - xs[0]) / (len(xs) - 1)
        if all(abs((xs[j + 1] - xs[j]) - pitch) <= sn.tol * 3 for j in range(len(xs) - 1)):
            cand.append((y, sorted(ids, key=lambda i: pts[i][0]), xs[0], pitch, len(xs)))
    sig: dict[tuple, list] = defaultdict(list)
    for y, ids, x0, pitch, n in cand:
        sig[(round(x0 / (sn.tol * 6)), round(pitch / (sn.tol * 6)) if n > 1 else 0, n)].append((y, ids, x0, pitch, n))
    for rows_ in sig.values():
        rows_.sort(key=lambda r: r[0])
        n = rows_[0][4]
        ny = len(rows_)
        if n * ny < 3:
            continue
        pitch_x = sn.grid(sum(r[3] for r in rows_) / ny, 0.05)
        x0 = sn.grid(sum(r[2] for r in rows_) / ny, 0.05)
        if ny > 1:
            ys = [r[0] for r in rows_]
            py = (ys[-1] - ys[0]) / (ny - 1)
            if not all(abs((ys[j + 1] - ys[j]) - py) <= sn.tol * 3 for j in range(ny - 1)):
                continue
            pitch_y = sn.grid(py, 0.05)
        else:
            pitch_y = 0.0
        y0 = sn.grid(rows_[0][0], 0.05)
        clean = sn.residual(pitch_x, 0.5) < 1e-6 and sn.residual(pitch_y, 0.5) < 1e-6
        if not clean and n * ny < 6:
            continue  # a 2x2 "grid" with an odd pitch is more likely a bolt circle
        ids_all = []
        for j, r in enumerate(rows_):
            for i, lid in enumerate(r[1]):
                p = uv((round(x0 + i * pitch_x, 4), round(y0 + j * pitch_y, 4)))
                li = next(x for x in group if x.id == lid)
                li.shape = {**li.shape, "center": list(p), "diameter": sn.size(li.shape["diameter"])}
                fixed[lid] = p
                ids_all.append(lid)
        used.update(ids_all)
        rd.patterns.append({"kind": "grid", "loops": ids_all, "origin": list(uv((x0, y0))),
                            "pitch": list(uv((pitch_x, pitch_y))), "count": list(uv((n, ny)))})
    return [li for li in group if li.id not in used]


def _find_polar(rd: VectorReading, group: list[LoopInfo], sn: Snapper, fixed: dict) -> None:
    pts = [tuple(li.shape["center"]) for li in group]
    c, r, res = _circle_fit(pts)
    size = max(rd.stock or (100.0, 100.0))
    if res > sn.tol * 3 or r < 2 or r > 0.75 * size:
        return  # (nearly collinear holes fit a huge circle: that is a row, not a bolt circle)
    (cx, cy), _ = _snap_point(c, [], sn)
    rr = sn.size(2 * r) / 2
    angs = sorted((math.degrees(math.atan2(p[1] - cy, p[0] - cx)) % 360, li) for p, li in zip(pts, group))
    for a, li in angs:
        aa = round(a * 2) / 2
        p = (round(cx + rr * math.cos(math.radians(aa)), 4), round(cy + rr * math.sin(math.radians(aa)), 4))
        li.shape = {**li.shape, "center": list(p), "diameter": sn.size(li.shape["diameter"])}
        fixed[li.id] = p
    steps = [round((angs[(i + 1) % len(angs)][0] - angs[i][0]) % 360 * 2) / 2 for i in range(len(angs))]
    rd.patterns.append({"kind": "polar", "loops": [li.id for _, li in angs], "center": [cx, cy], "radius": rr,
                        "count": len(angs), "start_deg": round(angs[0][0] * 2) / 2,
                        "even": len(set(steps)) == 1, "step_deg": steps[0] if len(set(steps)) == 1 else None})


# --------------------------------------------------------------------------- #
# Leaders and hidden-line depth hints
# --------------------------------------------------------------------------- #


def _leader_links(rd: VectorReading, thin: list[Seg], texts: list[Text], o: XY, k: float,
                  loop_polys: dict[str, list[XY]]) -> None:
    """Thin line chains that start at a text and end on a loop edge: link the text to that loop."""
    lines = [s for s in thin if s.kind == "line" and s.length > 1.0]
    if not lines or not rd.loops:
        return
    comps = _components(lines, 0.15)

    def near_loop(p: XY) -> str | None:
        q = ((p[0] - o[0]) / k, (p[1] - o[1]) / k)
        best, bd = None, 0.6 / k + 0.05
        for lid, poly in loop_polys.items():
            for i in range(len(poly)):
                a, b = poly[i], poly[(i + 1) % len(poly)]
                dx, dy = b[0] - a[0], b[1] - a[1]
                L2 = dx * dx + dy * dy or 1e-12
                t = max(0, min(1, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / L2))
                d = math.dist(q, (a[0] + dx * t, a[1] + dy * t))
                if d < bd:
                    best, bd = lid, d
        return best

    for c in comps:
        chain = [lines[i] for i in c]
        if len(chain) > 4:
            continue
        ends = [p for s in chain for p in (s.p0, s.p1)]
        cnt = Counter((round(p[0], 1), round(p[1], 1)) for p in ends)
        free = [p for p in ends if cnt[(round(p[0], 1), round(p[1], 1))] == 1]
        if len(free) != 2:
            continue
        for a, b in ((free[0], free[1]), (free[1], free[0])):
            txt = [t for t in texts if math.dist((t.x, t.y), a) <= max(6.0, 4 * t.h) and len(t.text) >= 2]
            if not txt:
                continue
            lid = near_loop(b)
            if lid:
                t = min(txt, key=lambda t: math.dist((t.x, t.y), a))
                li = rd.loop(lid)
                stack = [s.text for s in texts if abs(s.x - t.x) < 25 and abs(s.y - t.y) < 3.5 * max(t.h, 1)]
                for s in stack or [t.text]:
                    if s not in li.texts:
                        li.texts.append(s)
                break


def _depth_hints(rd: VectorReading, thin: list[Seg], view: View, horizontal: bool, plan_face_low: bool, o: XY,
                 k: float, sn: Snapper) -> None:
    """Thin (hidden) lines parallel to the faces inside a front / side view at the X (Y) range of a loop: candidate
    floor depths, measured from the plan face."""
    bb = view.bbox
    segs = [s for s in thin if s.kind == "line" and bb[0] - 0.1 <= min(s.p0[0], s.p1[0])
            and max(s.p0[0], s.p1[0]) <= bb[2] + 0.1 and bb[1] - 0.1 <= min(s.p0[1], s.p1[1])
            and max(s.p0[1], s.p1[1]) <= bb[3] + 0.1]
    runs: dict[float, list[tuple[float, float]]] = defaultdict(list)
    for s in segs:
        if horizontal and abs(s.p0[1] - s.p1[1]) < 0.02:
            runs[round(s.p0[1], 1)].append(tuple(sorted(((s.p0[0] - o[0]) / k, (s.p1[0] - o[0]) / k))))
        elif not horizontal and abs(s.p0[0] - s.p1[0]) < 0.02:
            runs[round(s.p0[0], 1)].append(tuple(sorted(((s.p0[1] - o[1]) / k, (s.p1[1] - o[1]) / k))))
    merged = []
    for level, ivs in runs.items():
        ivs.sort()
        cur = list(ivs[0])
        for a, b in ivs[1:]:
            if a <= cur[1] + 4.0 / k:
                cur[1] = max(cur[1], b)
            else:
                merged.append((level, cur))
                cur = [a, b]
        merged.append((level, cur))
    lo_face, hi_face = (bb[1], bb[3]) if horizontal else (bb[0], bb[2])
    for li in rd.loops:
        a0, a1 = (li.bbox[0], li.bbox[2]) if horizontal else (li.bbox[1], li.bbox[3])
        for level, (a, b) in merged:
            if a >= a0 - 0.3 and b <= a1 + 0.3 and (b - a) >= 0.5 * (a1 - a0):
                d = (level - lo_face) if plan_face_low else (hi_face - level)
                depth = sn.size(d / k)
                hint = {"view": "front" if horizontal else "side", "depth": depth}
                if hint not in li.depth_hints and 0 < depth < (hi_face - lo_face) / k - 0.05:
                    li.depth_hints.append(hint)
