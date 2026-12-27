# SPDX-License-Identifier: LGPL-2.1-or-later
"""Lofts, tubes, sweeps, helices and screw threads."""
import math

import FreeCAD
import Part

from . import geom as g
from . import shapes2d as s2
from .errors import PartdownError, Unsupported
from .evalr import Word, as_deg, as_int, as_len, as_num, direction, is_point, point, points
from .geom import AXES, Body, Tag, V
from .lang import Call
from partdown.i18n import tr


# ---------------------------------------------------------------- threads
def thread(b, name, n):
    sel = b.ev(n.args[0]).sel()
    faces = [b.body.faces[i] for i in sel.faces]
    cyl = [f for f in faces if isinstance(f.Surface, Part.Cylinder)]
    if not cyl:
        raise PartdownError(tr("a thread is cut on a cylindrical face"))
    sf = cyl[0].Surface
    axis, center, r = V(sf.Axis), V(sf.Center), sf.Radius
    p = b.kw(n, "pitch", None, as_len)
    if p is None:
        raise PartdownError(tr("thread: 'pitch:' is needed"))
    depth = b.kw(n, "depth", 0.6134 * p, as_len)
    ang = b.kw(n, "angle", 60.0, as_deg)
    outer = _is_rod(cyl[0])
    # range along the axis
    zs = []
    for f in cyl:
        for v in f.Vertexes:
            zs.append((v.Point - center).dot(axis))
        for e in f.Edges:
            zs += [(e.valueAt(t) - center).dot(axis) for t in e.ParameterRange]
    z0, z1 = min(zs), max(zs)
    length = b.kw(n, "length", None, as_len)
    up = True
    if "from" in n.kwargs:
        _, f, _ = b.ev(n.kwargs["from"]).sel().single_flat("from")
        z = (f.Surface.Position - center).dot(axis)
        up = abs(z - z0) < abs(z - z1)
    if length is not None:
        if up:
            z1 = min(z1, z0 + length)
        else:
            z0 = max(z0, z1 - length)
    full = length is None
    # the groove: a V with a flat root of a sixth of the pitch
    root = b.kw(n, "root", None, as_len)
    half = math.tan(math.radians(ang / 2)) * depth
    if root is None:
        root = max(0.0, min(p / 6, 0.94 * p - 2 * half))
    w = root / 2 + half
    if 2 * w > p:
        raise PartdownError(tr("the threads overlap: reduce 'depth:' or 'angle:'"))
    over = depth * 0.05 + 0.02
    s = 1 if outer else -1
    slope = half / depth
    h0 = z0 - (p if full else 0)
    h1 = z1 + (p if full else 0)
    if not full:
        # run out past the starting end only
        if up:
            h0 = z0 - p
        else:
            h1 = z1 + p
    height = h1 - h0
    # start away from the seam of the cylinder: coincident seams trouble the kernel
    x, _ = g.frame_axes(axis)
    left = b.kw(n, "hand") == "left"
    pl = g.placement(center + axis * h0, axis, x)
    ro = r + s * over
    prof = [V(ro, 0, -(w + over * slope)), V(r - s * depth, 0, -root / 2), V(r - s * depth, 0, root / 2),
            V(ro, 0, w + over * slope)]
    if root < 1e-6:
        prof = [prof[0], prof[1], prof[3]]
    wire = Part.makePolygon(prof + [prof[0]])
    # one face per turn: the kernel cuts wrongly with a single long one
    helix = Part.makeLongHelix(p, height, r, 0, left)
    pipe = Part.BRepOffsetAPI.MakePipeShell(Part.Wire(helix.Edges))
    pipe.setFrenetMode(True)
    pipe.add(wire)
    pipe.build()
    pipe.makeSolid()
    tool = pipe.shape()
    if tool.Volume < 0:
        tool.reverse()
    tool = tool.transformed(pl.toMatrix(), copy=True)
    b.remove(name, [Body.named(tool, lambda f: {Tag(name, "wall")})])


def _is_rod(face):
    u0, u1, v0, v1 = face.ParameterRange
    u, v = (u0 + u1) / 2, (v0 + v1) / 2
    p, nrm = face.valueAt(u, v), face.normalAt(u, v)
    sf = face.Surface
    d = p - sf.Center
    d = d - sf.Axis * d.dot(sf.Axis)
    return d.dot(nrm) > 0


# ---------------------------------------------------------------- lofts
def _section_wires(sk):
    area = sk.area
    if len(area.faces) != 1:
        raise PartdownError(tr("the outline '{0}' of a loft is in several pieces", sk.name))
    f = area.faces[0]
    m = sk.placement.toMatrix()
    outer = f.OuterWire
    holes = [w for w in f.Wires if not w.isSame(outer)]
    return outer.transformed(m, copy=True), [w.transformed(m, copy=True) for w in holes], area


def _solid(shape):
    s = shape if shape.ShapeType == "Solid" else (shape.Solids[0] if shape.Solids else Part.makeSolid(shape))
    if s.Volume < 0:
        s.reverse()
    return s


def loft_body(b, name, sketches, n, cut=False):
    from .build import EdgeTable, SketchValue
    for sk in sketches:
        if not isinstance(sk, SketchValue):
            raise PartdownError(tr("a loft connects sketches: loft([bottom, top])"))
    for k in ("leave", "arrive", "guides"):
        if k in n.kwargs:
            return _guided(b, name, sketches, n, cut)
    ends = {}
    for k in ("from", "to"):
        if k in n.kwargs:
            ends[k] = point(b.ev(n.kwargs[k]))
    if len(sketches) + len(ends) < 2:
        raise PartdownError(tr("a loft needs at least two outlines"))
    secs = [_section_wires(sk) for sk in sketches]
    ruled = len(secs) + len(ends) == 2
    profiles = [w for w, _, _ in secs]
    if "from" in ends:
        profiles.insert(0, Part.Vertex(ends["from"]))
    if "to" in ends:
        profiles.append(Part.Vertex(ends["to"]))
    solid = _solid(Part.makeLoft(profiles, True, ruled))
    wall = b.kw(n, "wall", None, as_len) if n is not None else None
    inner = []
    holes = [h for _, h, _ in secs]
    if any(holes):
        if ends or len({len(h) for h in holes}) != 1:
            raise PartdownError(tr("the outlines of a loft must have the same number of holes"))
        todo = [list(h) for h in holes]
        for h0 in todo[0]:
            chain, last = [h0], h0
            for level in todo[1:]:
                c = last.BoundBox.Center
                best = min(level, key=lambda w: (w.BoundBox.Center - c).Length)
                level.remove(best)
                chain.append(best)
                last = best
            inner.append(_solid(Part.makeLoft(chain, True, ruled)))
    if wall is not None:
        small = []
        for sk in sketches:
            r = s2.offset(sk.area, -wall)
            small.append(r.faces[0].OuterWire.transformed(sk.placement.toMatrix(), copy=True))
        inner.append(_solid(Part.makeLoft(small, True, ruled)))
    side = "wall" if cut else "side"
    first, last = sketches[0], sketches[-1]
    names = EdgeTable(secs[0][2])
    inv = first.placement.inverse().toMatrix()

    def tagger(f):
        nrm = g.face_normal(f)
        c = f.CenterOfMass
        for sk, role in ((first, "start"), (last, "end")):
            z = sk.placement.Rotation.multVec(V(0, 0, 1))
            if nrm is not None and nrm.cross(z).Length < 1e-6 and abs((c - sk.placement.Base).dot(z)) < 1e-6:
                return {Tag(name, role)}
        out = set()
        for e in f.Edges:
            m = inv.multVec(s2.mid(e))
            if abs(m.z) < 1e-6:
                out |= {Tag(name, side, p.name, p.idx, p.owners) for p in names.at(m)}
        return out or {Tag(name, side)}
    body = Body.named(solid, tagger)
    if inner:
        body = g.cut(body, [Body.named(i, lambda f: {Tag(name, "wall", "inner")}) for i in inner])
    return body


def _guided(b, name, sketches, n, cut):
    """Loft with end directions or guide curves: sections in between are scaled along the guides."""
    secs = [_section_wires(sk) for sk in sketches]
    if any(h for _, h, _ in secs):
        raise PartdownError(tr("with 'guides:', 'leave:' or 'arrive:', the outlines have no holes"))
    count = 48
    rings = []
    for w, _, _ in secs:
        pts = w.discretize(Number=count + 1)[:-1]
        rings.append(pts)
    tips = [point(b.ev(n.kwargs[k])) if k in n.kwargs else None for k in ("from", "to")]
    if len(rings) + sum(x is not None for x in tips) < 2:
        raise PartdownError(tr("a loft needs at least two outlines, or an outline and a tip"))
    # same start and same way round
    for k in range(1, len(rings)):
        a, c = rings[k - 1], rings[k]
        ca, cc = _mean(a), _mean(c)
        best = None
        for cand in (c, list(reversed(c))):
            for s in range(count):
                d = sum(((a[i] - ca) - (cand[(i + s) % count] - cc)).Length for i in range(0, count, 6))
                if best is None or d < best[0]:
                    best = (d, cand, s)
        rings[k] = [best[1][(i + best[2]) % count] for i in range(count)]
    if tips[0] is not None:
        rings.insert(0, [tips[0]] * count)
    if tips[1] is not None:
        rings.append([tips[1]] * count)
    levels = []
    if "guides" in n.kwargs:
        guides = [_curve(points(x)) for x in b.ev(n.kwargs["guides"])]
        steps = 12
        for k in range(len(rings) - 1):
            for j in range(steps + (k == len(rings) - 2)):
                t = j / steps
                u = (k + t) / (len(rings) - 1)
                base = [p * (1 - t) + q * t for p, q in zip(rings[k], rings[k + 1])]
                levels.append(_bend(base, guides, u))
    else:
        z0 = _end_dir(b, n, "leave", sketches[0], sketches[-1])
        z1 = _end_dir(b, n, "arrive", sketches[-1], sketches[0], -1)
        steps = 10
        for k in range(len(rings) - 1):
            a, c = rings[k], rings[k + 1]
            span = (_mean(c) - _mean(a)).Length
            m0 = z0 * span if k == 0 and z0 is not None else (_mean(c) - _mean(a))
            m1 = z1 * span if k == len(rings) - 2 and z1 is not None else (_mean(c) - _mean(a))
            for j in range(steps + (k == len(rings) - 2)):
                t = j / steps
                if t == 1:
                    levels.append(c)
                    continue
                h = (2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t, -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2)
                levels.append([p * h[0] + (_dome(p, q, z0) * -1 if k == 0 and tips[0] is not None and z0 is not None else m0) * h[1]
                               + q * h[2] + (_dome(q, p, z1) if k == len(rings) - 2 and tips[1] is not None
                                             and z1 is not None else m1) * h[3] for p, q in zip(a, c)])
    from .surfaces import closed_surface
    solid = closed_surface(levels)
    b.warn(tr("guided loft: approximate surface"))
    side = "wall" if cut else "side"
    return Body.named(solid, lambda f: {Tag(name, _end_role(f, sketches, side))})


def _end_role(f, sketches, side):
    nrm = g.face_normal(f)
    if nrm is not None:
        for sk, role in ((sketches[0], "start"), (sketches[-1], "end")):
            z = sk.placement.Rotation.multVec(V(0, 0, 1))
            if abs((f.CenterOfMass - sk.placement.Base).dot(z)) < 1e-3 and nrm.cross(z).Length < 1e-3:
                return role
    return side


def _end_dir(b, n, key, sk, other, sign=1):
    if key not in n.kwargs:
        return None
    v = b.ev(n.kwargs[key])
    if isinstance(v, Word):     # tangent, curvature: square to the end's face
        z = sk.placement.Rotation.multVec(V(0, 0, 1))
        return z if z.dot((other.placement.Base - sk.placement.Base) * sign) > 0 else z * -1
    return direction(v).normalize()


def _dome(tip, p, z):
    """End tangent that rounds a tip: square to its direction, from the outline inward."""
    d = tip - p
    return (d - z * d.dot(z)) * 1.6


def _mean(pts):
    s = V()
    for p in pts:
        s = s + p
    return s / len(pts)


def _curve(pts):
    c = Part.BSplineCurve()
    c.interpolate(Points=pts)
    a, z = c.FirstParameter, c.LastParameter
    return lambda u: c.value(a + (z - a) * u)


def _bend(base, guides, u):
    """Move and stretch a section so that it follows its guides."""
    g0 = [c(u) for c in guides]
    # straight-line place of each guide's contact point
    lines = []
    for c in guides:
        p0, p1 = c(0), c(1)
        lines.append(p0 * (1 - u) + p1 * u)
    if len(guides) == 1:
        d = g0[0] - lines[0]
        return [p + d for p in base]
    a, z = lines[0], lines[1]
    a2, z2 = g0[0], g0[1]
    old, new = z - a, z2 - a2
    if old.Length < 1e-9:
        return base
    k = new.Length / old.Length
    rot = FreeCAD.Rotation(old, new)
    return [a2 + rot.multVec(p - a) * k for p in base]


def loft(b, name, n):
    v = b.ev(n.args[0])
    b.add(name, loft_body(b, name, v if isinstance(v, list) else [v], n))


def cut_loft(b, name, n):
    v = b.ev(n.kwargs["loft"])
    return loft_body(b, name, v if isinstance(v, list) else [v], n, cut=True)


# ---------------------------------------------------------------- tubes and sweeps
def route(b, node, bend, default_bend, about=None, diameter=None):
    """Wire of a path: corners with bends, a spline or a helix. Returns (wire, closed, smooth)."""
    if isinstance(node, Call) and node.name == "spline":
        pts = points(b.ev(node.args[0]))
        closed = (pts[0] - pts[-1]).Length < 1e-7
        return Part.Wire([s2.spline_edge(pts, closed)]), closed, True
    if isinstance(node, Call) and node.name == "helix":
        return helix_wire(b, node), False, True
    pts = points(b.ev(node))
    clean = [pts[0]]
    for p in pts[1:]:
        if (p - clean[-1]).Length > 1e-7:
            clean.append(p)
    closed = len(clean) > 2 and (clean[0] - clean[-1]).Length < 1e-7
    r = default_bend if bend is None else bend
    if closed:
        clean.pop()
    if len(clean) < 2:
        raise PartdownError(tr("a path needs at least two points"))
    k = len(clean)
    ins, outs, arcs = list(clean), list(clean), [None] * k
    for i in range(k):
        if not closed and i in (0, k - 1):
            continue
        p, a, c = clean[i], clean[i - 1], clean[(i + 1) % k]
        u, w = a - p, c - p
        lu, lw = u.Length, w.Length
        u, w = u / lu, w / lw
        half = math.acos(max(-1, min(1, u.dot(w)))) / 2
        if r <= 1e-9 or half > math.pi / 2 - 1e-6:
            continue
        t = r / math.tan(half)
        if t > min(lu, lw) + 1e-6:
            raise PartdownError(tr("the bend radius of {0:g} mm is too large for this path", r))
        ins[i], outs[i] = p + u * t, p + w * t
        cen = p + (u + w).normalize() * (r / math.sin(half))
        arcs[i] = Part.Arc(ins[i], cen + (p - cen).normalize() * r, outs[i]).toShape()
    edges = []
    for i in range(k if closed else k - 1):
        j = (i + 1) % k
        if (ins[j] - outs[i]).Length > 1e-6:
            edges.append(Part.LineSegment(outs[i], ins[j]).toShape())
        if arcs[j] is not None:
            edges.append(arcs[j])
    return Part.Wire(edges), closed, r > 1e-9


def _about(b, node):
    v = b.ev(node.kwargs["about"]) if "about" in node.kwargs else Word("z")
    if isinstance(v, Word):
        z = AXES[v]
        x = {"z": V(1, 0, 0), "x": V(0, 1, 0), "y": V(-1, 0, 0)}[v]
        return g.placement(V(), z, x)
    return v[0]


def helix_wire(b, node, start=None):
    pl = _about(b, node)
    turns = b.kw(node, "turns")
    pitch = b.kw(node, "pitch")
    left = b.kw(node, "hand") == "left"
    d = b.kw(node, "d", None, as_len)
    r = d / 2 if d is not None else start
    if r is None:
        raise PartdownError(tr("helix: 'd:' is needed"))
    if isinstance(turns, list):
        ts = [as_num(t) for t in turns]
        ps = [as_len(p) for p in pitch] if isinstance(pitch, list) else [as_len(pitch)] * (len(ts) + 1)
        if len(ps) != len(ts) + 1:
            raise PartdownError(tr("helix: 'pitch:' gives one value more than 'turns:'"))
        pts = []
        z, a = 0.0, 0.0
        for t, p0, p1 in zip(ts, ps, ps[1:]):
            k = max(4, int(math.ceil(t * 16)))
            for i in range(k):
                f = i / k
                pts.append((a + t * f, z + t * (p0 * f + (p1 - p0) * f * f / 2)))
            a, z = a + t, z + t * (p0 + p1) / 2
        pts.append((a, z))
        s = -1 if left else 1
        vs = [V(r * math.cos(2 * math.pi * u), s * r * math.sin(2 * math.pi * u), h) for u, h in pts]
        w = Part.Wire([s2.spline_edge(vs)])
    else:
        k = as_num(turns)
        w = Part.makeLongHelix(as_len(pitch), as_len(pitch) * k, r, 0, left)
    return Part.Wire(w.transformed(pl.toMatrix(), copy=True).Edges)


def _pipe(wire, profile, miter=False, frenet=False, aux=None):
    p = Part.BRepOffsetAPI.MakePipeShell(wire)
    if miter:
        p.setTransitionMode(1)
    if frenet:
        p.setFrenetMode(True)
    if aux is not None:
        p.setBiNormalMode(aux)
    p.add(profile)
    p.build()
    p.makeSolid()
    return _solid(p.shape())


def _start(wire):
    e = wire.OrderedEdges[0]
    a, z = e.ParameterRange
    if e.Orientation == "Reversed":
        return e.valueAt(z), e.tangentAt(z) * -1
    return e.valueAt(a), e.tangentAt(a)


def _end(wire):
    e = wire.OrderedEdges[-1]
    a, z = e.ParameterRange
    if e.Orientation == "Reversed":
        return e.valueAt(a), e.tangentAt(a) * -1
    return e.valueAt(z), e.tangentAt(z)


def _tag_pipe(name, wire, closed, cut, sidetag=None):
    side = "wall" if cut else "side"
    p0, t0 = _start(wire)
    p1, t1 = _end(wire)

    def tagger(f):
        nrm = g.face_normal(f)
        if nrm is not None and not closed:
            c = f.Surface.Position
            if nrm.cross(t0).Length < 1e-4 and abs((c - p0).dot(t0)) < 1e-4 and nrm.dot(t0) < 0:
                return {Tag(name, "start")}
            if nrm.cross(t1).Length < 1e-4 and abs((c - p1).dot(t1)) < 1e-4 and nrm.dot(t1) > 0:
                return {Tag(name, "end")}
        return sidetag(f) if sidetag else {Tag(name, side)}
    return tagger


def tube_body(b, name, n, cut=False):
    d = b._diameter(n)
    node = n.kwargs["along"]
    wire, closed, smooth = route(b, node, b.kw(n, "bend", None, as_len), d)
    p0, t0 = _start(wire)
    wall = b.kw(n, "wall", None, as_len)
    helix = isinstance(node, Call) and node.name == "helix"

    def solid(r):
        c = Part.Wire([Part.Circle(p0, t0, r).toShape()])
        return _pipe(wire, c, miter=not smooth, frenet=helix)
    outer = Body.named(solid(d / 2), _tag_pipe(name, wire, closed, cut, lambda f: {Tag(name, "wall" if cut else "side", "outer")}))
    if wall is not None:
        if wall * 2 >= d:
            raise PartdownError(tr("the tube's wall is too thick"))
        inner = Body.named(solid(d / 2 - wall), lambda f: {Tag(name, "wall", "inner")})
        return g.cut(outer, [inner])
    return outer


def tube(b, name, n):
    if "along" not in n.kwargs:
        raise PartdownError(tr("tube: 'along:' is needed"))
    b.add(name, tube_body(b, name, n))


def sweep_body(b, name, n, cut=False):
    from .build import EdgeTable
    sk = b._sketch(n)
    node = n.kwargs.get("along")
    if node is None:
        raise PartdownError(tr("sweep: 'along:' is needed"))
    area = sk.area
    m = sk.placement.toMatrix()
    helix = isinstance(node, Call) and node.name == "helix"
    if "guide" in n.kwargs:
        raise Unsupported(tr("sweep with 'guide:' is not supported yet"))
    if helix:
        pl = _about(b, node)
        c = pl.inverse().multVec(m.multVec(area.faces[0].CenterOfMass))
        r = math.hypot(c.x, c.y)
        if r < 1e-6:
            raise PartdownError(tr("sweep: the profile is on the helix's axis"))
        w = helix_wire(b, node, r)
        ang = math.degrees(math.atan2(c.y, c.x))
        turn = pl.multiply(FreeCAD.Placement(V(0, 0, c.z), FreeCAD.Rotation(V(0, 0, 1), ang))).multiply(pl.inverse())
        wire = Part.Wire(w.transformed(turn.toMatrix(), copy=True).Edges)
        closed, smooth = False, True
    else:
        bend = b.kw(n, "bend", None, as_len)
        box = area.compound.BoundBox
        wire, closed, smooth = route(b, node, bend, max(box.XLength, box.YLength))
    if "to" in n.kwargs:
        return _morph(b, name, n, sk, wire, cut)
    names = EdgeTable(area)
    inv = sk.placement.inverse().toMatrix()
    side = "wall" if cut else "side"

    def tag_side(f):
        for e in f.Edges:
            q = inv.multVec(s2.mid(e))
            if abs(q.z) < 1e-5:
                pcs = names.at(q)
                if pcs:
                    return {Tag(name, side, p.name, p.idx, p.owners) for p in pcs}
        return {Tag(name, side)}
    result = None
    for f in area.faces:
        outer = f.OuterWire
        body = Body.named(_pipe(wire, outer.transformed(m, copy=True), not smooth, helix),
                          _tag_pipe(name, wire, closed, cut, tag_side))
        holes = [w for w in f.Wires if not w.isSame(outer)]
        if holes:
            body = g.cut(body, [Body.named(_pipe(wire, h.transformed(m, copy=True), not smooth, helix), tag_side)
                                for h in holes])
        result = body if result is None else g.fuse(result, body)
    return result


def _morph(b, name, n, sk, wire, cut):
    """A sweep that changes into another outline at the end of its path."""
    other = b.ev(n.kwargs["to"])
    wall = b.kw(n, "wall", None, as_len)
    open_ = b.kw(n, "open")

    def make(d):
        rings = []
        src = sk.area if not d else s2.offset(sk.area, -d)
        dst = other.area if not d else s2.offset(other.area, -d)
        p0, t0 = _start(wire)
        p1, t1 = _end(wire)
        count = 48
        a = [sk.placement.multVec(p) - p0 for p in src.faces[0].OuterWire.discretize(Number=count + 1)[:-1]]
        z = [other.placement.multVec(p) - p1 for p in dst.faces[0].OuterWire.discretize(Number=count + 1)[:-1]]
        steps = 24
        pts = wire.discretize(Number=steps + 1)
        rot = FreeCAD.Rotation()
        frames, prev = [], t0
        for i, p in enumerate(pts):
            t = (pts[min(i + 1, steps)] - pts[max(i - 1, 0)]).normalize()
            if i == 0:
                t = t0
            elif i == steps:
                t = t1
            rot = FreeCAD.Rotation(prev, t).multiply(rot)
            prev = t
            frames.append(FreeCAD.Rotation(rot))
        back = frames[-1].inverted()
        z = [back.multVec(p) for p in z]
        best = min(((sum((a[i] - c[(i + s) % count]).Length for i in range(0, count, 4)), k, s)
                    for k, c in enumerate((z, z[::-1])) for s in range(count)))
        c = (z, z[::-1])[best[1]]
        z = [c[(i + best[2]) % count] for i in range(count)]
        for i, p in enumerate(pts):
            f = i / steps
            f = f * f * (3 - 2 * f)
            rings.append([p + frames[i].multVec(u * (1 - f) + w * f) for u, w in zip(a, z)])
        from .surfaces import closed_surface
        return closed_surface(rings)
    tagger = _tag_pipe(name, wire, False, cut)
    body = Body.named(make(0), tagger)
    if wall is not None:
        body = g.cut(body, [Body.named(make(wall), lambda f: {Tag(name, "wall", "inner")})])
        if open_ is None:
            b.warn(tr("hollow sweep: both ends are open"))
    b.warn(tr("sweep to another outline: approximate surface"))
    return body


def sweep(b, name, n):
    b.add(name, sweep_body(b, name, n))


def cut_along(b, name, n):
    return sweep_body(b, name, n, True) if n.args else tube_body(b, name, n, True)
