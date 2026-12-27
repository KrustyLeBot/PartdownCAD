# SPDX-License-Identifier: LGPL-2.1-or-later
"""Extrudes and cuts bent around a cylinder, cone or sphere."""
import math

import Part

from . import geom as g
from . import shapes2d as s2
from .errors import PartdownError, Unsupported
from .geom import Body, Tag, V
from partdown.i18n import tr


def wrapped(b, name, sk, depth, n, cut):
    if depth is None or depth <= 0:
        raise PartdownError(tr("'wrap:' needs a height or a depth"))
    sel = b.ev(n.kwargs["wrap"]).sel()
    faces = [b.body.faces[i] for i in sel.faces if not isinstance(b.body.faces[i].Surface, Part.Plane)]
    if not faces:
        raise PartdownError(tr("'wrap:' needs a round face"))
    f = faces[0]
    sf = f.Surface
    pl = sk.placement
    zn = pl.Rotation.multVec(V(0, 0, 1))
    xs, ys = pl.Rotation.multVec(V(1, 0, 0)), pl.Rotation.multVec(V(0, 1, 0))
    if not isinstance(sf, (Part.Cylinder, Part.Cone, Part.Sphere)):
        raise Unsupported(tr("'wrap:' on a torus is not supported yet"))
    if isinstance(sf, Part.Sphere):
        axis = V(ys) if abs(ys.z) > 0.5 else V(0, 0, 1)
        center = V(sf.Center)
    else:
        axis = V(sf.Axis)
        center = V(sf.Center)
    if abs(axis.dot(zn)) > 1e-6 or abs((center - pl.Base).dot(zn)) > 1e-4:
        raise PartdownError(tr("'wrap:': the sketch must be in a plane that passes through the axis"))
    # is the wall seen from outside?
    u0, u1, v0, v1 = f.ParameterRange
    q, nrm = f.valueAt((u0 + u1) / 2, (v0 + v1) / 2), f.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
    rad = q - center
    rad = rad - axis * rad.dot(axis) if not isinstance(sf, Part.Sphere) else rad
    outside = rad.dot(nrm) > 0
    along_y = abs(ys.dot(axis)) > 0.5
    ax = ys if along_y else xs                 # sketch direction along the axis
    around = xs if along_y else ys             # and around it
    c2 = V(center - pl.Base)
    ca, cr = c2.dot(ax), c2.dot(around)
    front = zn if outside else zn * -1         # inside, it lands on the far wall
    turn = 1

    def radius(h):
        """Radius and slope of the wall at a height on the axis."""
        if isinstance(sf, Part.Cylinder):
            return sf.Radius
        if isinstance(sf, Part.Cone):
            k = 1 if ax.dot(sf.Axis) > 0 else -1
            return sf.Radius + (h * k) * math.tan(sf.SemiAngle)
        return math.sqrt(max(1e-9, sf.Radius ** 2 - h * h))

    outward = (1 if cut else -1) * (1 if outside else -1)
    eps = 0.02
    # from a little outside the solid to the depth in it
    lo = eps if cut else -eps
    a, z = (lo, -depth) if cut else (-eps, depth)
    sgn = 1 if outside else -1

    def place(p, off):
        h = (p.y if along_y else p.x) - ca
        w = ((p.x if along_y else p.y) - cr) * turn
        r = radius(h)
        ang = w / r
        if isinstance(sf, Part.Sphere):
            ang_h = h / sf.Radius
            r1 = sf.Radius + sgn * off
            rr = r1 * math.cos(ang_h)
            ang = w / max(1e-6, sf.Radius * math.cos(ang_h))
            return center + ax * (r1 * math.sin(ang_h)) + (front * math.cos(ang) + around * math.sin(ang)) * rr
        rr = r + sgn * off
        return center + ax * h + (front * math.cos(ang) + around * math.sin(ang)) * rr

    solids = [_glyph(face, place, a, z, radius(0)) for face in sk.area.faces]
    shape = Part.makeCompound([x for s in solids for x in s.Solids])

    def tagger(fc):
        c = g.inner_point(fc) - center
        c = c - axis * c.dot(axis) if not isinstance(sf, Part.Sphere) else c
        k = g.inner_point(fc) - center
        r = radius(k.dot(ax)) if not isinstance(sf, Part.Sphere) else sf.Radius
        off = (c.Length - r) * sgn
        if abs(off - z) < 0.02 + abs(z) * 0.05:
            return {Tag(name, "floor" if cut else "end")}
        return {Tag(name, "wall" if cut else "side")}
    return Body.named(shape, tagger)


def _glyph(face, place, a, z, r):
    """Solid between two offsets of a flat face laid on the wall."""
    walls, rims = [], {a: [], z: []}
    for w in face.Wires:
        loop = {a: [], z: []}
        for e in w.OrderedEdges:
            p0, p1 = e.ParameterRange
            straight = isinstance(e.Curve, (Part.Line, Part.LineSegment))
            k = max(3, min(24, int(e.Length / (r * 0.08)) + 3)) if straight else 7
            pts = [e.valueAt(p0 + (p1 - p0) * i / (k - 1)) for i in range(k)]
            if e.Orientation == "Reversed":
                pts.reverse()
            pair = [_through([place(p, off) for p in pts]) for off in (a, z)]
            walls.append(Part.makeRuledSurface(*pair))
            loop[a].append(pair[0])
            loop[z].append(pair[1])
        for off in (a, z):
            rims[off].append(Part.Wire(loop[off]))
    caps = []
    for off in (a, z):
        surf = _wall_surface(face, place, off)
        f = Part.Face(surf, rims[off][0])
        f.validate()
        if len(rims[off]) > 1:
            f = f.cutHoles(rims[off][1:]) or f
            f.validate()
        caps.append(f)
    sh = Part.makeShell(walls + caps)
    sh.sewShape()
    s = Part.makeSolid(sh if sh.ShapeType == "Shell" else sh.Shells[0])
    if not s.isValid():
        s.fix(1e-4, 1e-4, 1e-3)
    if s.Volume < 0:
        s.reverse()
    return s


def _through(pts):
    if len(pts) == 2 or all((p - pts[0]).cross(pts[-1] - pts[0]).Length < 1e-9 for p in pts):
        return Part.LineSegment(pts[0], pts[-1]).toShape()
    c = Part.BSplineCurve()
    c.interpolate(Points=pts)
    return c.toShape()


def _wall_surface(face, place, off):
    """Smooth surface under the face, a little larger than it."""
    b = face.BoundBox
    mx, my = b.XLength * 0.08 + 0.1, b.YLength * 0.08 + 0.1
    nu, nv = 13, 9
    grid = [[place(V(b.XMin - mx + (b.XLength + 2 * mx) * i / (nu - 1), b.YMin - my + (b.YLength + 2 * my) * j / (nv - 1)), off)
             for j in range(nv)] for i in range(nu)]
    s = Part.BSplineSurface()
    s.interpolate(grid)
    return s
