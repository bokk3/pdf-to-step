"""Deterministic build123d compiler (Layer 1): PartSpec -> native B-Rep solid.

Every standard 2.5D prismatic feature is built here with fixed Python code,
no LLM involved. ``complex_3d`` features are delegated to the sandbox runner
(Layer 2) and only when ``requires_complex_3d_fallback`` is true and the
feature already carries code.

Deterministic build order:
  1. stock + outer profile (rectangle / rounded rectangle / polygon)
  2. edge treatments on the stock (fillets first, then chamfers)
  3. bosses (union)
  4. cuts in spec order: step_cut, pockets, slots, holes
  5. complex_3d bodies (cut / union)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from build123d import (
    Align,
    Axis,
    Box,
    Circle,
    Compound,
    Cone,
    Cylinder,
    Edge,
    Face as BFace,
    Location,
    Plane,
    Pos,
    Rectangle,
    RectangleRounded,
    Rot,
    Shape,
    SlotCenterToCenter,
    Solid,
    Vector,
    Wire,
    export_step,
    extrude,
    revolve,
    sweep,
)

from app.schemas.part_spec import (
    CUT_TYPES,
    BossCircle,
    BossRect,
    Complex3D,
    Contour,
    EdgeTreatment,
    FeatureBuildStatus,
    Hole,
    PartSpec,
    PocketCircle,
    PocketPolygon,
    PocketRect,
    ProfileGroove,
    Slot,
    StepCut,
    AngledFaceCut,
)

EPS = 0.05  # tool overshoot (mm) so tools never share a face with the stock
C_C_MAX = (Align.CENTER, Align.CENTER, Align.MAX)


class CompileError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Face frames
# --------------------------------------------------------------------------- #

X, Y, Z = Vector(1, 0, 0), Vector(0, 1, 0), Vector(0, 0, 1)


@dataclass
class FaceFrame:
    origin: Vector  # point with face coords (0, 0)
    u_dir: Vector
    v_dir: Vector
    normal: Vector  # outward
    u_range: tuple[float, float]
    v_range: tuple[float, float]
    thickness: float  # material depth behind this face (stock only)

    def location(self, u: float, v: float) -> Location:
        p = self.origin + self.u_dir * u + self.v_dir * v
        return Plane(origin=p, x_dir=self.u_dir, z_dir=self.normal).location

    @property
    def v_sign(self) -> float:
        """+1 if the local plane Y equals +v on this face, -1 if mirrored (handled internally)."""
        return 1.0 if self.normal.cross(self.u_dir).dot(self.v_dir) > 0 else -1.0


def _vec(a) -> Vector:
    return Vector(float(a[0]), float(a[1]), float(a[2]))


def face_frames(spec: PartSpec) -> dict[str, FaceFrame]:
    """build123d view of ``app.schemas.frames.frames``: 6 stock faces (v1 or v2.0 convention by schema_version)
    + one frame per tilted plane (key ``plane:<id>``)."""
    from app.schemas.frames import frames

    return {k: FaceFrame(_vec(fr.origin), _vec(fr.u), _vec(fr.v), _vec(fr.n), fr.u_range, fr.v_range, fr.thickness)
            for k, fr in frames(spec).items()}

# --------------------------------------------------------------------------- #
# Stock
# --------------------------------------------------------------------------- #


def _polygon_face(points: list[tuple[float, float]], corner_radius: float = 0.0) -> BFace:
    pts = [Vector(x, y, 0) for x, y in points]
    face = BFace(Wire.make_polygon(pts, close=True))
    if face.normal_at().Z < 0:
        face = BFace(Wire.make_polygon(list(reversed(pts)), close=True))
    if corner_radius > 0:
        face = face.fillet_2d(corner_radius, face.vertices())
    return face


def build_stock(spec: PartSpec) -> Shape:
    (x0, y0, z0), (x1, y1, z1) = spec.stock_bbox()
    L, W, T = x1 - x0, y1 - y0, z1 - z0
    prof = spec.outer_profile
    if prof.type == "polygon":
        face = _polygon_face(list(prof.points_2d or []), prof.corner_radius)
        return extrude(Pos(0, 0, z0) * face, amount=T)
    if prof.type == "rounded_rectangle":
        if 2 * prof.corner_radius >= min(L, W) - 1e-9:
            raise CompileError("outer_profile corner_radius too large for the stock")
        sk = Pos((x0 + x1) / 2, (y0 + y1) / 2, z0) * RectangleRounded(L, W, prof.corner_radius)
        return extrude(sk, amount=T)
    return Pos(x0, y0, z0) * Box(L, W, T, align=(Align.MIN, Align.MIN, Align.MIN))


def _select_edges(shape: Shape, target: str):
    edges = shape.edges()
    if target == "all_outer_edges":
        return edges
    if target == "vertical_outer_edges":
        return edges.filter_by(Axis.Z)
    groups = edges.group_by(Axis.Z)
    return groups[-1] if target == "top_outer_edges" else groups[0]


def apply_edge_treatment(shape: Shape, et: EdgeTreatment) -> Shape:
    edges = _select_edges(shape, et.target)
    if not edges:
        raise CompileError(f"{et.id}: no edges matched '{et.target}'")
    solid = _single_solid(shape)
    if et.type == "fillet":
        return solid.fillet(et.size, edges)
    return solid.chamfer(et.size, None, edges)


def _top_edge_loops(shape: Shape) -> list[list]:
    """Convex edges of every up-facing planar face, grouped per wire: rims of the top face (outline, pockets, slots,
    holes, island tops) and the outer edges of lowered floors (island ring, step zones). Concave edges - pocket
    floors, island / wall feet - are left sharp (a cutter cannot break them anyway)."""
    faces = list(shape.faces())
    edge_faces: dict[int, list] = {}
    for f in faces:
        for e in f.edges():
            edge_faces.setdefault(hash(e), []).append(f)
    loops = []
    for face in faces:
        bb = face.bounding_box()
        if bb.max.Z - bb.min.Z > 1e-4:
            continue
        try:
            if face.normal_at().Z < 0.999:
                continue
        except Exception:  # noqa: BLE001
            continue
        z = bb.max.Z
        for wire in face.wires():
            convex = []
            for e in wire.edges():
                others = [g for g in edge_faces.get(hash(e), []) if not g.is_same(face)]
                if others and all(g.bounding_box().max.Z <= z + 1e-4 for g in others):
                    convex.append(e)  # the neighbouring wall runs DOWN from this edge
            if convex:
                loops.append(convex)
    return loops


def apply_top_edge_treatment(shape: Shape, et: EdgeTreatment, spec: PartSpec) -> tuple[Shape, int]:
    """Chamfer / fillet all sharp edges of the top plane after the features are cut.

    All at once first (one clean OCCT operation); if the kernel refuses, loop by loop so that one awkward rim (a tiny
    radius, a tangent island) only skips itself. Returns (shape, number of loops skipped)."""
    loops = _top_edge_loops(shape)
    if not loops:
        raise CompileError(f"{et.id}: geen randen op het bovenvlak gevonden")
    solid = _single_solid(shape)

    def treat(s: Solid, edges: list) -> Solid:
        return s.fillet(et.size, edges) if et.type == "fillet" else s.chamfer(et.size, None, edges)

    try:
        return treat(solid, [e for lp in loops for e in lp]), 0
    except Exception:  # noqa: BLE001 - fall back to loop by loop
        pass
    skipped = 0
    for lp in sorted(loops, key=lambda lp: -sum(e.length for e in lp)):
        # re-find the loop on the current solid (edges change identity after every operation)
        mids = [e.center() for e in lp]
        cur = [e for e in solid.edges() if any((e.center() - m).length < 1e-4 for m in mids)]
        if not cur:
            skipped += 1
            continue
        try:
            solid = treat(solid, cur)
        except Exception:  # noqa: BLE001
            skipped += 1
    if skipped == len(loops):
        raise CompileError(f"{et.id}: geen enkele rand op het bovenvlak kon behandeld worden")
    return solid, skipped


def _apply_feature_top_edge(shape: Shape, feature, frame: FaceFrame, eb) -> Shape:
    """v6.0a: apply chamfer or fillet to the rim edges of a single feature on its entry face (best-effort)."""
    solid = _single_solid(shape)
    n = frame.normal
    origin = frame.origin
    tol = 0.08

    # Compute local 2D footprint bounds (u_min, v_min, u_max, v_max) of this feature on its face
    u_pts: list[float] = []
    v_pts: list[float] = []
    if isinstance(feature, Hole):
        r = (
            feature.counterbore.diameter / 2
            if feature.counterbore
            else feature.countersink.diameter / 2
            if feature.countersink
            else feature.drill_diameter() / 2
        )
        for cx, cy in feature.positions():
            u_pts.extend([cx - r, cx + r])
            v_pts.extend([cy - r, cy + r])
    elif isinstance(feature, PocketCircle):
        r = feature.diameter / 2
        for cx, cy in feature.positions():
            u_pts.extend([cx - r, cx + r])
            v_pts.extend([cy - r, cy + r])
    elif isinstance(feature, BossCircle):
        r = feature.diameter / 2
        for cx, cy in feature.positions():
            u_pts.extend([cx - r, cx + r])
            v_pts.extend([cy - r, cy + r])
    elif isinstance(feature, (PocketRect, BossRect)):
        h = math.hypot(feature.length_x, feature.width_y) / 2
        for cx, cy in feature.positions():
            u_pts.extend([cx - h, cx + h])
            v_pts.extend([cy - h, cy + h])
    elif isinstance(feature, PocketPolygon):
        for px, py in feature.points_2d:
            u_pts.append(px)
            v_pts.append(py)
    elif isinstance(feature, Contour):
        x0, y0, x1, y1 = feature.bbox()
        u_pts.extend([x0, x1])
        v_pts.extend([y0, y1])
    elif isinstance(feature, Slot):
        r = feature.width / 2
        u_pts.extend([min(feature.start_x, feature.end_x) - r, max(feature.start_x, feature.end_x) + r])
        v_pts.extend([min(feature.start_y, feature.end_y) - r, max(feature.start_y, feature.end_y) + r])
    elif isinstance(feature, StepCut):
        u_pts.extend([feature.x_min, feature.x_max])
        v_pts.extend([feature.y_min, feature.y_max])
    else:
        raise CompileError("feature-type ondersteunt geen bovenrand-bewerking")

    if not u_pts:
        raise CompileError("geen footprint gevonden")
    u_lo, u_hi = min(u_pts) - tol, max(u_pts) + tol
    v_lo, v_hi = min(v_pts) - tol, max(v_pts) + tol
    is_boss = isinstance(feature, (BossRect, BossCircle))
    target_w = float(feature.height) if is_boss else 0.0

    matched_edges = []
    for e in solid.edges():
        c = e.center()
        rel = c - origin
        w = rel.X * n.X + rel.Y * n.Y + rel.Z * n.Z
        if abs(w - target_w) > tol:
            continue
        # Ensure edge lies in the plane (both endpoints near target_w)
        vtx = list(e.vertices())
        if len(vtx) >= 2:
            if any(abs(((vt.center() - origin).dot(n)) - target_w) > tol for vt in vtx):
                continue
        u_val = rel.dot(frame.u_dir)
        v_val = rel.dot(frame.v_dir)
        if u_lo <= u_val <= u_hi and v_lo <= v_val <= v_hi:
            matched_edges.append(e)

    if not matched_edges:
        raise CompileError("geen bovenranden gevonden binnen feature-omtrek")

    if eb.type == "fillet":
        out = solid.fillet(eb.size, matched_edges)
    else:
        out = solid.chamfer(eb.size, None, matched_edges)
    return _single_solid(out)


# --------------------------------------------------------------------------- #
# Tools (built in a local frame: XY = face plane, +Z = outward normal)
# --------------------------------------------------------------------------- #


def _rect_profile(length: float, width: float, corner_radius: float):
    if corner_radius <= 1e-9:
        return Rectangle(length, width)
    if abs(2 * corner_radius - min(length, width)) < 1e-6:  # full-round ends
        if length >= width:
            return SlotCenterToCenter(max(length - width, 1e-3), width)
        return SlotCenterToCenter(max(width - length, 1e-3), length, rotation=90)
    return RectangleRounded(length, width, corner_radius)


def _prism(profile, depth: float, frame: FaceFrame, u: float, v: float, rot_deg: float = 0.0) -> Shape:
    """Extrude a local profile from +EPS down to -depth, then place it at (u, v) on the face."""
    sk = Rot(0, 0, frame.v_sign * rot_deg) * profile
    tool = extrude(Pos(0, 0, EPS) * sk, amount=depth + EPS, dir=(0, 0, -1))
    return tool.moved(frame.location(u, v))


def _depth(feature, frame: FaceFrame, current: Shape) -> float:
    if getattr(feature, "through_all", False) or getattr(feature, "depth", None) is None:
        return current.bounding_box().diagonal + 2 * EPS
    return float(feature.depth)


def hole_tools(h: Hole, frame: FaceFrame, current: Shape) -> list[Shape]:
    r = h.drill_diameter() / 2
    depth = _depth(h, frame, current)
    local: list[Shape] = [Pos(0, 0, EPS) * Cylinder(r, depth + EPS, align=C_C_MAX)]
    if not h.through_all and h.tip_angle_deg:
        tip = r / math.tan(math.radians(h.tip_angle_deg) / 2)
        local.append(Pos(0, 0, -depth) * Cone(0, r, tip, align=C_C_MAX))
    if h.counterbore:
        local.append(Pos(0, 0, EPS) * Cylinder(h.counterbore.diameter / 2, h.counterbore.depth + EPS, align=C_C_MAX))
    if h.countersink:
        cr = h.countersink.diameter / 2
        cone_h = (cr - r) / math.tan(math.radians(h.countersink.angle_deg) / 2)
        local.append(Cone(r, cr, cone_h, align=C_C_MAX))
        local.append(Pos(0, 0, EPS) * Cylinder(cr, EPS, align=C_C_MAX))
    tool = local[0] if len(local) == 1 else local[0].fuse(*local[1:])
    return [tool.moved(frame.location(x, y)) for x, y in h.positions()]


def pocket_rect_tools(p: PocketRect, frame: FaceFrame, current: Shape) -> list[Shape]:
    prof = _rect_profile(p.length_x, p.width_y, p.corner_radius)
    d = _depth(p, frame, current)
    return [_prism(prof, d, frame, x, y, p.rotation_deg) for x, y in p.positions()]


def pocket_circle_tools(p: PocketCircle, frame: FaceFrame, current: Shape) -> list[Shape]:
    d = _depth(p, frame, current)
    return [_prism(Circle(p.diameter / 2), d, frame, x, y) for x, y in p.positions()]


def pocket_polygon_tools(p: PocketPolygon, frame: FaceFrame, current: Shape) -> list[Shape]:
    s = frame.v_sign
    face = _polygon_face([(x, s * y) for x, y in p.points_2d], p.corner_radius)
    return [_prism(face, _depth(p, frame, current), frame, 0.0, 0.0)]


def contour_face(c: Contour, v_sign: float = 1.0) -> BFace:
    """Planar face of a closed line / arc contour in local (u, v_sign * v) coordinates.

    Arcs are built through their computed mid point, so consecutive edges share exactly the given end points and
    the wire always closes.
    """
    def P(x: float, y: float) -> Vector:
        return Vector(x, v_sign * y, 0)

    edges = []
    px, py = c.start_x, c.start_y
    for s in c.segments:
        if s.type == "line":
            if math.hypot(s.x - px, s.y - py) > 1e-6:
                edges.append(Edge.make_line(P(px, py), P(s.x, s.y)))
        else:
            r = (math.hypot(px - s.cx, py - s.cy) + math.hypot(s.x - s.cx, s.y - s.cy)) / 2
            a0 = math.atan2(py - s.cy, px - s.cx)
            a1 = math.atan2(s.y - s.cy, s.x - s.cx)
            sweep = (a1 - a0) % (2 * math.pi) if s.dir == "ccw" else -((a0 - a1) % (2 * math.pi))
            if abs(sweep) < 1e-9:  # full circle: two halves
                sweep = 2 * math.pi if s.dir == "ccw" else -2 * math.pi
            pts = [(s.cx + r * math.cos(a0 + sweep * t), s.cy + r * math.sin(a0 + sweep * t)) for t in (0.25, 0.5, 0.75)]
            if abs(sweep) > 1.5 * math.pi:
                edges.append(Edge.make_three_point_arc(P(px, py), P(*pts[0]), P(*pts[1])))
                edges.append(Edge.make_three_point_arc(P(*pts[1]), P(*pts[2]), P(s.x, s.y)))
            else:
                edges.append(Edge.make_three_point_arc(P(px, py), P(*pts[1]), P(s.x, s.y)))
        px, py = s.x, s.y
    if math.hypot(px - c.start_x, py - c.start_y) > 1e-6:  # close tiny export gaps exactly
        edges.append(Edge.make_line(P(px, py), P(c.start_x, c.start_y)))
    return BFace(Wire(edges))  # orientation is irrelevant: _prism extrudes along an explicit direction


def contour_tools(c: Contour, frame: FaceFrame, current: Shape) -> list[Shape]:
    face = contour_face(c, frame.v_sign)
    if c.mode == "pocket":
        return [_prism(face, _depth(c, frame, current), frame, 0.0, 0.0)]
    # island: a frame around the whole face minus the contour, lowered by `depth`
    (u0, u1), (v0, v1) = frame.u_range, frame.v_range
    m = 2.0
    outer = Pos((u0 + u1) / 2, frame.v_sign * (v0 + v1) / 2) * Rectangle(u1 - u0 + 2 * m, v1 - v0 + 2 * m)
    ring = _prism(outer, float(c.depth), frame, 0.0, 0.0)
    core = _prism(face, float(c.depth) + 2 * EPS, frame, 0.0, 0.0)
    return [ring.cut(core)]


def slot_tools(s: Slot, frame: FaceFrame, current: Shape) -> list[Shape]:
    cx, cy = (s.start_x + s.end_x) / 2, (s.start_y + s.end_y) / 2
    angle = math.degrees(math.atan2(s.end_y - s.start_y, s.end_x - s.start_x))
    prof = Circle(s.width / 2) if s.length < 1e-6 else SlotCenterToCenter(s.length, s.width)
    return [_prism(prof, _depth(s, frame, current), frame, cx, cy, angle)]


def _groove_section_face_in_plane(g: ProfileGroove, plane: Plane) -> BFace:
    """Build the 2D cross-section face of a ProfileGroove with +0.5 mm proud top extension (Principle 4)."""
    proud = 0.5  # mandatory +0.5 mm proud top extension to eliminate coplanar boolean errors
    w2 = g.width / 2.0
    d = float(g.depth)

    def pt(s: float, z: float) -> Vector:
        return plane.from_local_coords((s, z, 0.0))

    if g.section_type == "semicircle":
        e1 = Edge.make_line(pt(-w2, 0.0), pt(-w2, proud))
        e2 = Edge.make_line(pt(-w2, proud), pt(w2, proud))
        e3 = Edge.make_line(pt(w2, proud), pt(w2, 0.0))
        e4 = Edge.make_three_point_arc(pt(w2, 0.0), pt(0.0, -d), pt(-w2, 0.0))
        return BFace(Wire([e1, e2, e3, e4]))

    if g.section_type == "t_slot":
        bw2 = float(g.base_width or g.width * 1.75) / 2.0
        nd = float(g.neck_depth or d * 0.45)
        pts = [
            (-w2, proud), (w2, proud), (w2, -nd), (bw2, -nd),
            (bw2, -d), (-bw2, -d), (-bw2, -nd), (-w2, -nd),
        ]
    elif g.section_type == "dovetail":
        flare = d / math.tan(math.radians(g.dovetail_angle_deg))
        bw2 = w2 + flare
        pts = [(-w2, proud), (w2, proud), (w2, 0.0), (bw2, -d), (-bw2, -d), (-w2, 0.0)]
    elif g.section_type == "trapezoid":
        # v7.0: downward-narrowing seal / O-ring groove (e.g. 24° draft from vertical), zero undercut
        taper = d * math.tan(math.radians(g.wall_angle_deg))
        bw2 = max(0.15, w2 - taper)
        pts = [(-w2, proud), (w2, proud), (w2, 0.0), (bw2, -d), (-bw2, -d), (-w2, 0.0)]
    elif g.section_type == "v_groove":
        pts = [(-w2, proud), (w2, proud), (w2, 0.0), (0.0, -d), (-w2, 0.0)]
    else:  # rectangular (keyway / O-ring / retaining ring / undercut)
        pts = [(-w2, proud), (w2, proud), (w2, -d), (-w2, -d)]

    edges = [Edge.make_line(pt(*pts[i]), pt(*pts[(i + 1) % len(pts)])) for i in range(len(pts))]
    return BFace(Wire(edges))


def profile_groove_tools(g: ProfileGroove, frame: FaceFrame, current: Shape) -> list[Shape]:
    """v6.0b Layer-2 ProfileGroove compiler: revolve for closed circles, extrude/sweep (is_frenet=False) for paths."""
    s_sign = frame.v_sign
    (u0, u1), (v0, v1) = frame.u_range, frame.v_range

    if g.path_type == "circle":
        # Closed rotational groove: ALWAYS revolve() to avoid OCCT circular sweep seam crashes (Principle 4)
        rad = float(g.radius or 10.0)
        sec_plane = Plane(origin=Vector(rad, 0.0, 0.0), x_dir=Vector(1, 0, 0), z_dir=Vector(0, -1, 0))
        sec_face = _groove_section_face_in_plane(g, sec_plane)
        solid = revolve(sec_face, axis=Axis.Z)
        return [solid.moved(frame.location(float(g.center_x or 0.0), float(g.center_y or 0.0)))]

    def _on_boundary(x: float, y: float) -> bool:
        return x <= u0 + 0.05 or x >= u1 - 0.05 or y <= v0 + 0.05 or y >= v1 - 0.05

    def _line_segment_solid(ax: float, ay: float, bx: float, by: float, ext_start: float = 0.0, ext_end: float = 0.0) -> Shape:
        p0 = Vector(ax, s_sign * ay, 0.0)
        p1 = Vector(bx, s_sign * by, 0.0)
        vec = p1 - p0
        seg_len = vec.length
        if seg_len < 1e-6:
            raise CompileError(f"{g.id}: zero-length groove segment")
        t_dir = vec / seg_len
        lat_dir = Vector(-t_dir.Y, t_dir.X, 0.0)
        p0_e = p0 - t_dir * ext_start
        tot_len = seg_len + ext_start + ext_end
        sec_plane = Plane(origin=p0_e, x_dir=lat_dir, z_dir=t_dir)
        sec_face = _groove_section_face_in_plane(g, sec_plane)
        return extrude(sec_face, amount=tot_len, dir=t_dir)

    if g.path_type == "line":
        sx, sy = float(g.start_x or 0.0), float(g.start_y or 0.0)
        ex, ey = float(g.end_x or 0.0), float(g.end_y or 0.0)
        e0 = 1.5 if _on_boundary(sx, sy) else 0.0
        e1 = 1.5 if _on_boundary(ex, ey) else 0.0
        solid = _line_segment_solid(sx, sy, ex, ey, ext_start=e0, ext_end=e1)
        return [solid.moved(frame.location(0.0, 0.0))]

    # Polyline path: sweep with is_frenet=False first; fall back to fused segment extrusions if kinked
    pts = list(g.points_2d)
    if len(pts) == 2:
        (sx, sy), (ex, ey) = pts[0], pts[1]
        e0 = 1.5 if _on_boundary(sx, sy) else 0.0
        e1 = 1.5 if _on_boundary(ex, ey) else 0.0
        return [_line_segment_solid(sx, sy, ex, ey, ext_start=e0, ext_end=e1).moved(frame.location(0.0, 0.0))]

    try:
        path_edges = [
            Edge.make_line(Vector(pts[i][0], s_sign * pts[i][1], 0.0), Vector(pts[i + 1][0], s_sign * pts[i + 1][1], 0.0))
            for i in range(len(pts) - 1)
            if math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) > 1e-6
        ]
        path_wire = Wire(path_edges)
        v0_vec = Vector(pts[1][0] - pts[0][0], s_sign * (pts[1][1] - pts[0][1]), 0.0).normalized()
        lat0 = Vector(-v0_vec.Y, v0_vec.X, 0.0)
        sec_plane = Plane(origin=Vector(pts[0][0], s_sign * pts[0][1], 0.0), x_dir=lat0, z_dir=v0_vec)
        sec_face = _groove_section_face_in_plane(g, sec_plane)
        swept = sweep(sec_face, path=path_wire, is_frenet=False)
        return [swept.moved(frame.location(0.0, 0.0))]
    except Exception:  # noqa: BLE001
        segs = [
            _line_segment_solid(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]).moved(frame.location(0.0, 0.0))
            for i in range(len(pts) - 1)
            if math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) > 1e-6
        ]
        return segs


def step_cut_tools(sc: StepCut, frame: FaceFrame, current: Shape) -> list[Shape]:
    # Grow the box past every stock edge it touches so the cut is open there (no sliver walls).
    (u0, u1), (v0, v1) = frame.u_range, frame.v_range
    m = 1.0
    xa = sc.x_min - m if sc.x_min <= u0 + 1e-6 else sc.x_min
    xb = sc.x_max + m if sc.x_max >= u1 - 1e-6 else sc.x_max
    ya = sc.y_min - m if sc.y_min <= v0 + 1e-6 else sc.y_min
    yb = sc.y_max + m if sc.y_max >= v1 - 1e-6 else sc.y_max
    L, W = xb - xa, yb - ya
    r = min(sc.corner_radius, min(L, W) / 2 - 1e-3) if sc.corner_radius > 0 else 0.0
    return [_prism(_rect_profile(L, W, r), sc.depth, frame, (xa + xb) / 2, (ya + yb) / 2)]


def boss_tool(b: BossRect | BossCircle, frame: FaceFrame) -> list[Shape]:
    if isinstance(b, BossCircle):
        prof, rot = Circle(b.diameter / 2), 0.0
    else:
        prof, rot = _rect_profile(b.length_x, b.width_y, b.corner_radius), b.rotation_deg
    sk = Rot(0, 0, frame.v_sign * rot) * prof
    local = extrude(Pos(0, 0, -EPS) * sk, amount=b.height + EPS, dir=(0, 0, 1))
    return [local.moved(frame.location(x, y)) for x, y in b.positions()]


def angled_face_tools(a: AngledFaceCut, frame: FaceFrame, current: Shape) -> list[Shape]:
    """Half-space above the tilted plane (local +Z, shifted by ``offset``), bounded by the part's diagonal."""
    big = 2 * current.bounding_box().diagonal + 10
    local = Pos(0, 0, a.offset) * Box(big, big, big, align=(Align.CENTER, Align.CENTER, Align.MIN))
    return [local.moved(frame.location(0.0, 0.0))]


CUT_BUILDERS: dict[type, Callable] = {
    AngledFaceCut: angled_face_tools,
    StepCut: step_cut_tools,
    PocketRect: pocket_rect_tools,
    PocketCircle: pocket_circle_tools,
    PocketPolygon: pocket_polygon_tools,
    Contour: contour_tools,
    Slot: slot_tools,
    ProfileGroove: profile_groove_tools,
    Hole: hole_tools,
}


# --------------------------------------------------------------------------- #
# Booleans
# --------------------------------------------------------------------------- #


def _single_solid(shape: Shape) -> Solid:
    if isinstance(shape, Solid):
        return shape
    solids = shape.solids()
    if len(solids) != 1:
        raise CompileError(f"expected exactly one solid, found {len(solids)}")
    return solids[0]


def _cut(current: Shape, tools: list[Shape], fid: str) -> Shape:
    before = float(current.volume)
    result = current.cut(*tools)
    after = float(result.volume)
    if after >= before - 1e-9:
        raise CompileError(f"{fid}: cut removed no material (feature outside the part?)")
    if after <= 1e-9:
        raise CompileError(f"{fid}: cut removed the entire part")
    return result


def _union(current: Shape, tools: list[Shape], fid: str) -> Shape:
    result = current.fuse(*tools)
    if len(result.solids()) != 1:
        raise CompileError(f"{fid}: union produced a disconnected body (boss not touching the part?)")
    return result


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

ComplexRunner = Callable[[Complex3D], Shape]


@dataclass
class CompileResult:
    shape: Shape
    feature_status: list[FeatureBuildStatus] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def failed(self) -> list[FeatureBuildStatus]:
        return [s for s in self.feature_status if not s.ok]


def compile_part(spec: PartSpec, complex_runner: ComplexRunner | None = None, strict: bool = False) -> CompileResult:
    """Compile a PartSpec into one B-Rep solid (mm, datum frame).

    Feature failures are recorded (not raised) so the pipeline can self-heal,
    unless ``strict`` is True. Stock/profile errors always raise.
    """
    current: Shape = build_stock(spec)
    frames = face_frames(spec)
    statuses: list[FeatureBuildStatus] = []
    warnings: list[str] = []

    def run(fid: str, method: str, fn: Callable[[], Shape]) -> None:
        nonlocal current
        try:
            current = fn()
            statuses.append(FeatureBuildStatus(feature_id=fid, ok=True, method=method))  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001 - every OCCT failure is captured for self-healing
            if strict:
                raise
            statuses.append(FeatureBuildStatus(feature_id=fid, ok=False, method=method,  # type: ignore[arg-type]
                                               error=f"{type(exc).__name__}: {exc}"))

    late_ets = [et for et in spec.edge_treatments if et.target == "all_top_edges"]
    for et in sorted((e for e in spec.edge_treatments if e.target != "all_top_edges"),
                     key=lambda e: 0 if e.type == "fillet" else 1):
        run(et.id, "deterministic", lambda et=et: apply_edge_treatment(current, et))

    for f in spec.features:
        if isinstance(f, (BossRect, BossCircle)):
            run(f.id, "deterministic", lambda f=f: _union(current, boss_tool(f, frames[f.face]), f.id))

    order = {AngledFaceCut: -1, StepCut: 0, PocketRect: 1, PocketCircle: 1, PocketPolygon: 1, Contour: 1, Slot: 2,
             ProfileGroove: 2, Hole: 3}

    def rank(f) -> float:
        if isinstance(f, Contour) and f.mode == "island":
            return 0.5  # the island level is cut before the pockets / holes that sit on it
        return order[type(f)]

    cuts = sorted((f for f in spec.features if isinstance(f, (*CUT_TYPES, AngledFaceCut))), key=rank)
    for f in cuts:
        builder = CUT_BUILDERS[type(f)]
        run(f.id, "deterministic", lambda f=f, b=builder: _cut(current, b(f, frames[f.face], current), f.id))

    for et in late_ets:  # v6.1: break every sharp edge of the top face once all features are cut
        def _late(et=et) -> Shape:
            out, skipped = apply_top_edge_treatment(current, et, spec)
            if skipped:
                warnings.append(f"{et.id}: {skipped} rand(en) op het bovenvlak niet af te schuinen (te klein / tangent)")
            return out

        run(et.id, "deterministic", _late)

    # v6.0a (Principle 7.4): per-feature top-rim chamfers/fillets as an isolated best-effort pass.
    # A failed per-feature edge break NEVER fails the solid or STEP export; it emits a warning.
    for f in spec.features:
        eb = getattr(f, "top_edge", None)
        if eb is None or f.face not in frames:
            continue
        try:
            current = _apply_feature_top_edge(current, f, frames[f.face], eb)
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"{f.id}: bovenrand-{eb.type} ({eb.size:g} mm) overgeslagen (best-effort): {exc}"
            )

    for f in spec.complex_features():
        if not spec.requires_complex_3d_fallback or not f.code or complex_runner is None:
            reason = ("complex_3d feature has no generated code" if not f.code
                      else "no sandbox runner available" if complex_runner is None
                      else "requires_complex_3d_fallback is false")
            statuses.append(FeatureBuildStatus(feature_id=f.id, ok=False, method="skipped", error=reason))
            continue

        def _complex(f=f) -> Shape:
            body = complex_runner(f)
            return _cut(current, [body], f.id) if f.operation == "cut" else _union(current, [body], f.id)

        run(f.id, "llm_sandbox", _complex)

    solids = current.solids()
    if len(solids) == 1:
        current = solids[0]
    else:
        warnings.append(f"result has {len(solids)} solids")
        current = Compound(solids)
    current.label = spec.part_name or "part"
    return CompileResult(shape=current, feature_status=statuses, warnings=warnings)


# --------------------------------------------------------------------------- #
# STEP export (optionally with XCAF face colours, §8.6)
# --------------------------------------------------------------------------- #

STEP_SCHEMAS = {"AP214": "AP214IS", "AP242": "AP242DIS", "AP203": "AP203"}


def set_step_schema(schema: str = "AP214") -> None:
    from OCP.Interface import Interface_Static
    from OCP.STEPCAFControl import STEPCAFControl_Controller
    from OCP.STEPControl import STEPControl_Controller

    STEPCAFControl_Controller.Init_s()  # registers the static parameters (idempotent)
    STEPControl_Controller.Init_s()
    Interface_Static.SetCVal_s("write.step.schema", STEP_SCHEMAS.get(schema.upper(), "AP214IS"))


def export_step_file(shape: Shape, path: Path, schema: str = "AP214",
                     face_colors: dict[tuple[float, float, float], list] | None = None) -> Path:
    """Write a STEP file. With ``face_colors`` ({rgb: [build123d Face, ...]}) faces are coloured via XCAF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    set_step_schema(schema)
    if face_colors:
        _export_step_xcaf(shape, path, face_colors)
    else:
        ok = export_step(shape, str(path))
        if ok is False:
            raise CompileError(f"STEP export failed: {path}")
    if not path.exists() or path.stat().st_size == 0:
        raise CompileError(f"STEP export failed: {path}")
    return path


def _export_step_xcaf(shape: Shape, path: Path, face_colors: dict) -> None:
    """XDE document with the solid + coloured sub-faces (mirrors build123d's own XDE setup)."""
    from OCP.IFSelect import IFSelect_ReturnStatus
    from OCP.Interface import Interface_Static
    from OCP.Quantity import Quantity_Color, Quantity_TypeOfColor
    from OCP.STEPCAFControl import STEPCAFControl_Controller, STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_Controller, STEPControl_StepModelType
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFApp import XCAFApp_Application
    from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool
    from OCP.XSControl import XSControl_WorkSession

    doc = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
    app = XCAFApp_Application.GetApplication_s()
    app.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), doc)
    app.InitDocument(doc)
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)  # millimetres
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    label = shape_tool.AddShape(shape.wrapped, False)
    TDataStd_Name.Set_s(label, TCollection_ExtendedString(shape.label or "part"))
    for (r, g, b), faces in face_colors.items():
        color = Quantity_Color(r, g, b, Quantity_TypeOfColor.Quantity_TOC_RGB)
        for face in faces:
            sub = shape_tool.AddSubShape(label, face.wrapped)
            if not sub.IsNull():
                color_tool.SetColor(sub, color, XCAFDoc_ColorType.XCAFDoc_ColorSurf)
    shape_tool.UpdateAssemblies()

    from OCP.Message import Message, Message_Gravity

    for printer in Message.DefaultMessenger_s().Printers():  # silence OCCT transfer statistics
        printer.SetTraceLevel(Message_Gravity.Message_Fail)
    STEPCAFControl_Controller.Init_s()
    STEPControl_Controller.Init_s()
    Interface_Static.SetIVal_s("write.surfacecurve.mode", 1)
    writer = STEPCAFControl_Writer(XSControl_WorkSession(), False)
    writer.SetColorMode(True)
    writer.SetNameMode(True)
    writer.Transfer(doc, STEPControl_StepModelType.STEPControl_AsIs)
    if writer.Write(str(path)) != IFSelect_ReturnStatus.IFSelect_RetDone:
        raise CompileError(f"STEP (XCAF) export failed: {path}")
