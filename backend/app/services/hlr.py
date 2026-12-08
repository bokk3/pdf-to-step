"""Hidden-line projection for the ortho check, the ISO drawing and the setup sheet.

build123d's ``project_to_viewport`` runs OCCT's exact HLR (HLRBRep_Algo). On prismatic parts that is fast and
gives true arcs; on a free-form part (an air-cooled engine block: 468 faces, 51 B-spline fins) one view ran for
many minutes and blocked the CAD worker. Heavy shapes therefore use the polygonal HLR on a mesh
(HLRBRep_PolyAlgo): seconds per view, lines made of short segments, visible sharp edges and silhouettes only -
fine for checking and documenting.
"""

from __future__ import annotations

from build123d import Edge, ShapeList, Vector

# exact HLR above this many faces / free-form faces takes minutes per view
HEAVY_FACES = 300
HEAVY_FREEFORM = 20


def is_heavy(shape) -> bool:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_BezierSurface, GeomAbs_BSplineSurface, GeomAbs_OffsetSurface, GeomAbs_OtherSurface

    faces = shape.faces()
    if len(faces) > HEAVY_FACES:
        return True
    free = (GeomAbs_BSplineSurface, GeomAbs_BezierSurface, GeomAbs_OffsetSurface, GeomAbs_OtherSurface)
    n = sum(1 for f in faces if BRepAdaptor_Surface(f.wrapped).GetType() in free)
    return n > HEAVY_FREEFORM


def project_to_viewport(shape, viewport_origin, viewport_up=(0, 0, 1), look_at=None,
                        heavy: bool | None = None) -> tuple[ShapeList[Edge], ShapeList[Edge]]:
    """Visible and hidden edges in viewport coordinates, like build123d's project_to_viewport."""
    if heavy is None:
        heavy = is_heavy(shape)
    if not heavy:
        return shape.project_to_viewport(viewport_origin, viewport_up, look_at)
    return _poly_projection(shape, viewport_origin, viewport_up, look_at)


def _poly_projection(shape, viewport_origin, viewport_up, look_at):
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.gp import gp_Ax1, gp_Ax2
    from OCP.HLRAlgo import HLRAlgo_Projector
    from OCP.HLRBRep import HLRBRep_PolyAlgo, HLRBRep_PolyHLRToShape
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    bb = shape.bounding_box()
    deflection = max(0.02, bb.diagonal / 800)  # ~0.15 mm on a 125 mm part: below line width at drawing scale
    BRepMesh_IncrementalMesh(shape.wrapped, deflection, False, 0.25, True)

    origin = Vector(viewport_origin)
    target = Vector(look_at) if look_at is not None else shape.center()
    direction = (origin - target).normalized()
    ax = gp_Ax2()
    ax.SetAxis(gp_Ax1(origin.to_pnt(), direction.to_dir()))
    ax.SetYDirection(Vector(viewport_up).normalized().to_dir())

    algo = HLRBRep_PolyAlgo()
    algo.Load(shape.wrapped)
    algo.Projector(HLRAlgo_Projector(ax))
    algo.Update()
    out = HLRBRep_PolyHLRToShape()
    out.Update(algo)

    to_edge = getattr(TopoDS, "Edge_s", None) or TopoDS.Edge  # OCP < 7.8 / >= 7.8

    def edges(compounds) -> ShapeList[Edge]:
        res: list[Edge] = []
        for comp in compounds:
            if comp.IsNull():
                continue
            ex = TopExp_Explorer(comp, TopAbs_EDGE)
            while ex.More():
                res.append(Edge(to_edge(ex.Current())))
                ex.Next()
        return ShapeList(res)

    # sharp edges + silhouettes only: tangent (Rg1) lines and hidden lines of a finned part are tens of thousands of
    # segments that make the view unreadable (ISO 128 lets hidden lines be left out where they do not help)
    visible = edges([out.VCompound(), out.OutLineVCompound()])
    return visible, ShapeList([])
