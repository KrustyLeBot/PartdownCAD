# SPDX-License-Identifier: LGPL-2.1-or-later
"""Flat shapes of a sketch, in the sketch's own x and y (z = 0). Each edge keeps the name of its piece."""
import math
import os
from typing import NamedTuple

import FreeCAD
import Part

from .errors import PartdownError
from .geom import V
from partdown.i18n import tr

EPS = 1e-6
FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "fonts")
FONTS = {"sans": "DejaVuSans.ttf", "bold": "DejaVuSans-Bold.ttf", "serif": "DejaVuSerif.ttf", "mono": "DejaVuSansMono.ttf"}


class Piece(NamedTuple):
    edge: object
    name: str
    idx: object = None
    owners: frozenset = frozenset()


def mid(edge):
    a, b = edge.ParameterRange
    return edge.valueAt((a + b) / 2)


def face_of(edges):
    """An upward face inside a closed chain of edges."""
    edges = [e for e in edges if e.Length > 1e-7]
    w = Part.Wire(Part.__sortEdges__(edges))
    if not w.isClosed():
        w.fixWire(None, 1e-5)
        if not w.isClosed():
            raise PartdownError(tr("the outline is not closed"))
    return up(Part.Face(w))


def up(face):
    u0, u1, v0, v1 = face.ParameterRange
    if face.normalAt((u0 + u1) / 2, (v0 + v1) / 2).z < 0:
        wires = [w.copy() for w in face.Wires]
        flipped = Part.makeFace(wires, "Part::FaceMakerBullseye")
        u0, u1, v0, v1 = flipped.ParameterRange
        if flipped.normalAt((u0 + u1) / 2, (v0 + v1) / 2).z < 0:
            plane = Part.Plane(V(0, 0, 0), V(0, 0, 1))
            f = Part.Face(plane, face.OuterWire)
            holes = [w for w in face.Wires if not w.isSame(face.OuterWire)]
            if holes:
                f = f.cut([Part.Face(plane, h) for h in holes]).Faces[0]
            f.validate()
            return f
        return flipped
    return face


class Shape2D:
    def __init__(self, faces, pieces):
        self.faces = list(faces)
        self.pieces = list(pieces)

    @property
    def compound(self):
        return self.faces[0] if len(self.faces) == 1 else Part.makeCompound(self.faces)

    @property
    def area(self):
        return sum(f.Area for f in self.faces)

    def owned(self, name):
        return Shape2D(self.faces, [p._replace(owners=p.owners | {name}) for p in self.pieces])

    def moved(self, m):
        if m.determinant() < 0:
            fs = [up(_mirrored(f, m)) for f in self.faces]
            return Shape2D(fs, [p._replace(edge=_mirrored(p.edge, m)) for p in self.pieces])
        return Shape2D([f.transformed(m, copy=True) for f in self.faces],
                       [p._replace(edge=p.edge.transformed(m, copy=True)) for p in self.pieces])

    def _result(self, shape, others):
        if shape.isNull() or not shape.Faces:
            raise PartdownError(tr("the resulting outline is empty"))
        if len(shape.Faces) > 1 or any(others):
            shape = shape.removeSplitter()
        pieces = list(self.pieces)
        for o in others:
            pieces += o.pieces
        return Shape2D([up(f) for f in shape.Faces], pieces)

    def __add__(self, o):
        return union([self, o])

    def __sub__(self, o):
        return self._result(self.compound.cut(o.faces), [o])

    def __and__(self, o):
        return self._result(self.compound.common(o.compound), [o])

    def edge_names(self):
        """[(edge of the area, [pieces])]"""
        table = {}
        for p in self.pieces:
            table.setdefault(_key(mid(p.edge)), []).append(p)
        out = []
        for f in self.faces:
            for e in f.Edges:
                m = mid(e)
                hit = _lookup(table, m)
                if not hit:
                    v = Part.Vertex(m)
                    hit = [p for p in self.pieces if _near_box(p.edge, m) and p.edge.distToShape(v)[0] < 1e-4]
                out.append((e, hit))
        return out

    def find(self, name=None, idx=None, owner=None):
        return [p for p in self.pieces if (name is None or p.name == name) and (idx is None or p.idx == idx)
                and (owner is None or owner in p.owners)]


def _mirrored(shape, m):
    flip = FreeCAD.Matrix()
    flip.A11 = -1
    return shape.mirror(V(0, 0, 0), V(1, 0, 0)).transformed(m.multiply(flip), copy=True)


def _near_box(edge, p):
    b = edge.BoundBox
    return b.XMin - 1e-3 <= p.x <= b.XMax + 1e-3 and b.YMin - 1e-3 <= p.y <= b.YMax + 1e-3


def _key(p):
    return round(p.x * 1e4), round(p.y * 1e4)


def _lookup(table, p):
    kx, ky = _key(p)
    for dx in (0, -1, 1):
        for dy in (0, -1, 1):
            hit = table.get((kx + dx, ky + dy))
            if hit:
                return hit
    return []


def union(shapes):
    if len(shapes) == 1:
        return shapes[0]
    first, rest = shapes[0], shapes[1:]
    # shapes that lie apart need no boolean
    boxes = [s.compound.BoundBox for s in shapes]
    apart = True
    order = sorted(range(len(boxes)), key=lambda i: boxes[i].XMin)
    for a in range(len(order)):
        for b in range(a + 1, len(order)):
            i, j = order[a], order[b]
            if boxes[j].XMin > boxes[i].XMax + EPS:
                break
            if boxes[i].YMin <= boxes[j].YMax + EPS and boxes[j].YMin <= boxes[i].YMax + EPS:
                apart = False
                break
        if not apart:
            break
    if apart:
        return Shape2D([f for s in shapes for f in s.faces], [p for s in shapes for p in s.pieces])
    faces = [f for s in rest for f in s.faces]
    return first._result(first.compound.fuse(faces), rest)


# ---------------------------------------------------------------- primitives
def _line(a, b):
    return Part.LineSegment(a, b).toShape()


def polygon(pts, radii=None, names=None, corner_names=True):
    """Closed polygon with optional corner radii. names: one per side, side i from point i to point i+1."""
    pts = [V(p.x, p.y, 0) for p in pts]
    clean = []
    keep_idx = []
    for i, p in enumerate(pts):
        if clean and (p - clean[-1]).Length < 1e-7:
            continue
        clean.append(p)
        keep_idx.append(i)
    if len(clean) > 1 and (clean[0] - clean[-1]).Length < 1e-7:
        clean.pop()
        keep_idx.pop()
    if len(clean) < 3:
        raise PartdownError(tr("a polygon needs at least three distinct points"))
    n = len(clean)
    if radii is None:
        radii = [0.0] * n
    elif isinstance(radii, (int, float)):
        radii = [float(radii)] * n
    else:
        if len(radii) != len(pts):
            raise PartdownError(tr("'corner:' gives {0} radii for {1} corners", len(radii), len(pts)))
        radii = [float(radii[i]) for i in keep_idx]
    ins, outs, arcs = [None] * n, [None] * n, [None] * n
    for i in range(n):
        p, a, b = clean[i], clean[i - 1], clean[(i + 1) % n]
        r = radii[i]
        u, w = (a - p), (b - p)
        lu, lw = u.Length, w.Length
        u, w = u / lu, w / lw
        cosang = max(-1, min(1, u.dot(w)))
        half = math.acos(cosang) / 2
        if r <= 1e-9 or half > math.pi / 2 - 1e-6 or half < 1e-6:
            ins[i] = outs[i] = p
            continue
        t = r / math.tan(half)
        if t > min(lu, lw) + 1e-6:
            raise PartdownError(tr("the corner radius of {0:g} mm is too large", r))
        ins[i], outs[i] = p + u * t, p + w * t
        c = p + (u + w).normalize() * (r / math.sin(half))
        arcs[i] = Part.Arc(ins[i], c + (p - c).normalize() * r, outs[i]).toShape()
    pieces = []
    for i in range(n):
        j = (i + 1) % n
        if (ins[j] - outs[i]).dot(clean[j] - clean[i]) < -1e-6:
            raise PartdownError(tr("the radii of two neighbouring corners overlap"))
        if (ins[j] - outs[i]).Length > 1e-6:
            nm = names[keep_idx[i]] if names else ("edge", keep_idx[i])
            pieces.append(Piece(_line(outs[i], ins[j]), *nm))
        if arcs[j] is not None:
            pieces.append(Piece(arcs[j], "corner", keep_idx[j]))
    return Shape2D([face_of([p.edge for p in pieces])], pieces)


def rect(w, h, center=V(), corner=None, turn=0.0):
    if w <= 0 or h <= 0:
        raise PartdownError(tr("a rectangle has a zero width or height"))
    x, y = w / 2, h / 2
    s = polygon([V(-x, -y), V(x, -y), V(x, y), V(-x, y)], corner,
                [("bottom", None), ("right", None), ("top", None), ("left", None)])
    m = FreeCAD.Placement(center, FreeCAD.Rotation(V(0, 0, 1), turn)).toMatrix()
    return s.moved(m)


def circle(r, center=V()):
    if r <= 0:
        raise PartdownError(tr("a circle has a zero or negative diameter"))
    e = Part.Circle(V(center.x, center.y, 0), V(0, 0, 1), r).toShape()
    return Shape2D([up(Part.Face(Part.Wire([e])))], [Piece(e, "rim")])


def ellipse(w, h, center=V(), turn=0.0):
    a, b = w / 2, h / 2
    if a >= b:
        c = Part.Ellipse(V(0, 0, 0), a, b)
    else:
        c = Part.Ellipse(V(0, b, 0), V(-a, 0, 0), V(0, 0, 0))
    e = c.toShape()
    s = Shape2D([up(Part.Face(Part.Wire([e])))], [Piece(e, "rim")])
    return s.moved(FreeCAD.Placement(center, FreeCAD.Rotation(V(0, 0, 1), turn)).toMatrix())


def slot(a, b, width, end_width=None):
    r0 = width / 2
    r1 = r0 if end_width is None else end_width / 2
    d = b - a
    n = d.Length
    if n < 1e-9:
        return circle(max(r0, r1), a)
    u = d / n
    if abs(r0 - r1) >= n:
        raise PartdownError(tr("the slot is too short for these two widths"))
    s = (r0 - r1) / n
    c = math.sqrt(1 - s * s)
    nrm = V(-u.y, u.x, 0)
    left0, left1 = a + (nrm * c + u * s) * r0, b + (nrm * c + u * s) * r1
    right0, right1 = a + (nrm * -c + u * s) * r0, b + (nrm * -c + u * s) * r1
    pieces = [Piece(_line(left0, left1), "left"), Piece(_line(right0, right1), "right"),
              Piece(Part.Arc(left0, a - u * r0, right0).toShape(), "start_cap"),
              Piece(Part.Arc(left1, b + u * r1, right1).toShape(), "end_cap")]
    return Shape2D([face_of([p.edge for p in pieces])], pieces)


def ngon(n, across, center=V(), turn=0.0):
    if n < 3:
        raise PartdownError(tr("a regular polygon has at least three sides"))
    # flats: the first one faces -y, so the shape stands on it
    r = across / 2 / math.cos(math.pi / n)
    a0 = -math.pi / 2 - math.pi / n
    pts = [V(r * math.cos(a0 + 2 * math.pi * i / n), r * math.sin(a0 + 2 * math.pi * i / n)) for i in range(n)]
    return polygon(pts).moved(FreeCAD.Placement(center, FreeCAD.Rotation(V(0, 0, 1), turn)).toMatrix())


def arc_edge(a, b, through=None, center=None, radius=None, way=None):
    if through is not None:
        if (through - a).cross(b - a).Length < 1e-9:
            raise PartdownError(tr("the three points of an arc are in line"))
        return Part.Arc(a, through, b).toShape()
    ccw = way != "cw"
    if center is None:
        d = (b - a).Length
        if radius < d / 2 - 1e-6:
            raise PartdownError(tr("the radius of {0:g} mm is too small for this arc", radius))
        h = math.sqrt(max(0, radius * radius - d * d / 4))
        u = (b - a) / d
        nrm = V(-u.y, u.x, 0)
        center = (a + b) / 2 + nrm * (h if ccw else -h)
    r = (a - center).Length
    if abs((b - center).Length - r) > 1e-3 * max(1, r):
        raise PartdownError(tr("the two ends of the arc are not at the same distance from the center"))
    a0 = math.atan2(a.y - center.y, a.x - center.x)
    a1 = math.atan2(b.y - center.y, b.x - center.x)
    sweep = (a1 - a0) % (2 * math.pi)
    if not ccw:
        sweep -= 2 * math.pi
    if abs(sweep) < 1e-9:
        sweep = 2 * math.pi if ccw else -2 * math.pi
    m = a0 + sweep / 2
    return Part.Arc(a, center + V(math.cos(m), math.sin(m), 0) * r, b).toShape()


def spline_edge(pts, closed=False, t0=None, t1=None):
    c = Part.BSplineCurve()
    if closed:
        if (pts[0] - pts[-1]).Length < 1e-7:
            pts = pts[:-1]
        c.interpolate(Points=pts, PeriodicFlag=True)
    elif t0 is not None or t1 is not None:
        n = len(pts)
        tangents = [V()] * n
        flags = [False] * n
        if t0 is not None:
            tangents[0], flags[0] = t0, True
        if t1 is not None:
            tangents[-1], flags[-1] = t1, True
        c.interpolate(Points=pts, Tangents=tangents, TangentFlags=flags)
    else:
        c.interpolate(Points=pts)
    return c.toShape()


def segments(start, segs):
    """Edges of a path. segs: dicts of kind line | arc | spline."""
    out, p, t = [], start, None
    for k, s in enumerate(segs):
        if s["kind"] == "line":
            if (s["to"] - p).Length < 1e-9:
                raise PartdownError(tr("segment {0} of the path has zero length", k))
            e = _line(p, s["to"])
            q = s["to"]
        elif s["kind"] == "arc":
            q = s["to"]
            e = arc_edge(p, q, s.get("through"), s.get("center"), s.get("radius"), s.get("way"))
        else:
            pts = [p] + s["points"]
            q = pts[-1]
            t0 = t if s.get("smooth") in ("start", "both") else None
            t1 = None
            if s.get("smooth") in ("end", "both") and k + 1 < len(segs) and segs[k + 1]["kind"] == "line":
                t1 = (segs[k + 1]["to"] - q).normalize()
            elif s.get("smooth") in ("end", "both") and k + 1 == len(segs) and (start - q).Length > 1e-9:
                t1 = (start - q).normalize()
            e = spline_edge(pts, False, t0, t1)
        a, b = e.ParameterRange
        fwd = (e.valueAt(b) - q).Length < (e.valueAt(a) - q).Length
        t = e.tangentAt(b) if fwd else e.tangentAt(a) * -1
        out.append(e)
        p = q
    return out, p


def path(start, segs):
    edges, end = segments(start, segs)
    if (end - start).Length > 1e-6:
        edges.append(_line(end, start))
    pieces = [Piece(e, "seg", i) for i, e in enumerate(edges)]
    return Shape2D([face_of(edges)], pieces)


def spline(pts):
    e = spline_edge(pts, True)
    return Shape2D([up(Part.Face(Part.Wire([e])))], [Piece(e, "rim")])


def stroke(start, segs, width):
    """A line with a width: square ends, mitred corners."""
    edges, _ = segments(start, segs)
    h = width / 2
    parts = []
    ends = []
    for i, e in enumerate(edges):
        curve = e.Curve
        a, b = e.ParameterRange
        # walk along the path
        first = start if i == 0 else ends[-1][1]
        rev = (e.valueAt(a) - first).Length > (e.valueAt(b) - first).Length
        p0, p1 = (b, a) if rev else (a, b)
        s0, s1 = e.valueAt(p0), e.valueAt(p1)
        t0, t1 = e.tangentAt(p0), e.tangentAt(p1)
        if rev:
            t0, t1 = t0 * -1, t1 * -1
        n0, n1 = V(-t0.y, t0.x, 0), V(-t1.y, t1.x, 0)
        if isinstance(curve, (Part.Line, Part.LineSegment)):
            le, re = _line(s0 + n0 * h, s1 + n0 * h), _line(s0 - n0 * h, s1 - n0 * h)
        else:
            def side(sign, count=24):
                pts = []
                for k in range(count + 1):
                    u = p0 + (p1 - p0) * k / count
                    tt = e.tangentAt(u) * (-1 if rev else 1)
                    pts.append(e.valueAt(u) + V(-tt.y, tt.x, 0) * (h * sign))
                if isinstance(curve, Part.Circle):
                    return Part.Arc(pts[0], pts[count // 2], pts[-1]).toShape()
                return spline_edge(pts)
            le, re = side(1), side(-1)
        ps = [Piece(le, "left", i), Piece(re, "right", i)]
        c0, c1 = _line(s0 + n0 * h, s0 - n0 * h), _line(s1 + n1 * h, s1 - n1 * h)
        if i == 0:
            ps.append(Piece(c0, "start_cap"))
        if i == len(edges) - 1:
            ps.append(Piece(c1, "end_cap"))
        parts.append(Shape2D([face_of([le, re, c0, c1])], ps))
        if ends:
            q0t = ends[-1][2]
            turn = q0t.cross(t0).z
            if abs(turn) > 1e-9:
                out = -1 if turn > 0 else 1
                na, nb = V(-q0t.y, q0t.x, 0) * (h * out), n0 * (h * out)
                k = na + nb
                cosine = 1 + q0t.dot(t0)
                tip = s0 + k / cosine if cosine > 0.1 else s0 + (na + nb) / 2
                nm = "right" if out < 0 else "left"
                e1, e2 = _line(s0 + na, tip), _line(tip, s0 + nb)
                parts.append(Shape2D([face_of([_line(s0, s0 + na), e1, e2, _line(s0 + nb, s0)])],
                                     [Piece(e1, nm, i - 1), Piece(e2, nm, i)]))
        ends.append((s0, s1, t1))
    if len(parts) == 1:
        return parts[0]
    u = parts[0]
    for p in parts[1:]:
        u = union([u, p])
    return u


def gear(z, module, pressure=20.0, backlash=0.0, turn=0.0, shift=0.0, inside=False, arcs=False, cone=0.0):
    """Involute outline. Each flank is four flats; the root is sharp."""
    if z < 4:
        raise PartdownError(tr("a gear has at least four teeth"))
    al = math.radians(pressure)
    zv = z / math.cos(math.radians(cone)) if cone else z
    m = module
    rp = m * z / 2
    add, ded = (1.25, 1.0) if inside else (1.0, 1.25)
    ra, rf = rp + m * (add + shift), rp - m * (ded - shift)
    k = z / zv    # a bevel gear's teeth look like those of a larger gear
    rb = rp * math.cos(al)
    inv = math.tan(al) - al
    sign = -1 if inside else 1
    half = (math.pi / 2 + 2 * shift * math.tan(al)) / z - sign * backlash / (2 * rp)

    def flank(r):
        if r <= rb:
            return half + inv
        t = math.sqrt((r / rb) ** 2 - 1)
        return half + (inv - (t - math.atan(t))) * k

    r0 = max(rb, rf)
    steps = 4 if not arcs else 16
    # equal steps of the roll angle follow the curve evenly
    t0 = math.sqrt(max(0, (r0 / rb) ** 2 - 1))
    t1 = math.sqrt((ra / rb) ** 2 - 1)
    radii = [rb * math.sqrt(1 + (t0 + (t1 - t0) * i / steps) ** 2) for i in range(steps + 1)]
    side = [(r, max(0.0, flank(r))) for r in radii]
    if rf < rb - 1e-9:
        side.insert(0, (rf, flank(rb)))
    pts = []
    for i in range(z):
        c = 2 * math.pi * i / z + (math.pi / z if inside else 0)
        for r, a in side:
            pts.append(V(r * math.cos(c - a), r * math.sin(c - a)))
        for r, a in reversed(side):
            pts.append(V(r * math.cos(c + a), r * math.sin(c + a)))
    if inside:
        # the hole of a ring: a gap lies on +x
        rot = -math.pi / z
        pts = [V(p.x * math.cos(rot) - p.y * math.sin(rot), p.x * math.sin(rot) + p.y * math.cos(rot)) for p in pts]
    s = polygon(pts)
    return s.moved(FreeCAD.Placement(V(), FreeCAD.Rotation(V(0, 0, 1), turn)).toMatrix()) if turn else s


_cap = {}


def text(string, height, font="sans", at=V(), align="left", italic=False):
    path_ = os.path.join(FONT_DIR, FONTS.get(font, FONTS["sans"]))
    if not os.path.exists(path_):
        raise PartdownError(tr("font not found: {0}", path_))

    def chars(s, size):
        folder, name = os.path.split(path_)
        return Part.makeWireString(s, folder + "/", name, size, 0)

    if font not in _cap:
        w = [x for x in chars("H", 100) if x]
        b = Part.makeCompound(w[0]).BoundBox
        _cap[font] = b.YLength / 100
    size = height / _cap[font]
    faces = []
    xmin, xmax = 1e9, -1e9
    for wires in chars(string, size):
        if not wires:
            continue
        shape = Part.makeFace(wires, "Part::FaceMakerBullseye")
        for f in shape.Faces:
            faces.append(up(f))
        b = shape.BoundBox
        xmin, xmax = min(xmin, b.XMin), max(xmax, b.XMax)
    if not faces:
        raise PartdownError(tr("the text is empty"))
    dx = {"left": 0, "center": -(xmin + xmax) / 2, "right": -xmax}.get(align, 0)
    s = Shape2D(faces, [Piece(e, "edge", None) for f in faces for e in f.Edges])
    m = FreeCAD.Matrix()
    if italic:
        shear = FreeCAD.Matrix()
        shear.A12 = math.tan(math.radians(10))
        fs = [up(f.transformGeometry(shear)) for f in s.faces]
        s = Shape2D(fs, [Piece(e, "edge", None) for f in fs for e in f.Edges])
    m.move(V(at.x + dx, at.y, 0))
    return s.moved(m)


def offset(s, d):
    faces = []
    for f in s.faces:
        r = f.makeOffset2D(d, join=2)
        faces += r.Faces
    if not faces:
        raise PartdownError(tr("the offset makes the outline vanish"))
    out = Shape2D([up(faces[0])], [])
    if len(faces) > 1:
        out = union([Shape2D([up(f)], []) for f in faces])
    # a side keeps the name of the side it came from
    src = s.edge_names()
    pieces = []
    for f in out.faces:
        for e in f.Edges:
            m, t = mid(e), e.tangentAt(sum(e.ParameterRange) / 2)
            best, bd = None, abs(d) * 1.6 + 1e-3
            for se, names in src:
                g = se.distToShape(Part.Vertex(m))[0]
                if names and abs(g - abs(d)) < 1e-3 + abs(d) * 0.02 and g < bd:
                    st = se.tangentAt(sum(se.ParameterRange) / 2)
                    if type(se.Curve) is not type(e.Curve) or st.cross(t).Length > 0.05 and isinstance(e.Curve, Part.Line):
                        continue
                    best, bd = names, g
            for p in best or []:
                pieces.append(p._replace(edge=e))
    return Shape2D(out.faces, pieces)


def round_(s, r):
    """Round all corners, outside ones then inside ones."""
    def grow(shape, d):
        fs = []
        for f in shape.Faces:
            try:
                fs += f.makeOffset2D(d, join=0).Faces
            except Exception:
                pass
        return Part.makeCompound(fs) if len(fs) != 1 else fs[0]
    c = s.compound
    a = grow(grow(c, -r), r)
    if not a.Faces:
        raise PartdownError(tr("the radius of {0:g} mm is too large to round this outline", r))
    b = grow(grow(a, r), -r)
    if not b.Faces:
        b = a
    b = b.removeSplitter()
    return Shape2D([up(f) for f in b.Faces], s.pieces)
