# SPDX-License-Identifier: LGPL-2.1-or-later
"""Changes of faces, ribs, lips, splits, flanges and free-form surfaces."""
import math

import FreeCAD
import Part

from . import geom as g
from . import shapes2d as s2
from .errors import PartdownError, Unsupported
from .evalr import Word, as_deg, as_int, as_len, as_num, direction, is_point, point, points
from .geom import Body, Tag, V
from .lang import ListLit, Range
from partdown.i18n import tr


def _solids(shape):
    return [s for s in shape.Solids if s.Volume > 1e-9]


# ---------------------------------------------------------------- faces of the solid
def offset(b, name, n):
    d = b.kw(n, "by", None, as_len)
    if d is None:
        d = b.arg(n, 1, "by", as_len)
    sel = b.ev(n.args[0]).sel()
    old = b.body
    if "within" in n.kwargs:
        _offset_patch(b, name, n, sel, d)
        return
    s = old.shape.offsetFaces([old.faces[i] for i in sel.faces], d) if len(sel.faces) > 1 else \
        old.shape.offsetFaces((old.faces[sel.faces[0]],), d)
    b.body = _after_move(b, name, old, g.clean(s), sel.faces, d)
    b.records[name].copyable = False


def _after_move(b, name, old, shape, moved, d):
    """Faces that moved keep their names: match each by its kind, its direction and where it went."""
    new = g.carry(shape, [old])
    tags = [set(t) for t in new.tags]
    for i in moved:
        f = old.faces[i]
        p = g.inner_point(f)
        nrm = f.normalAt(*f.Surface.parameter(p))
        q = Part.Vertex(p + nrm * d if not isinstance(d, V) else p + d)
        best = min(range(len(new.faces)), key=lambda k: new.faces[k].distToShape(q)[0] + (0 if not tags[k] else 1e-6))
        if new.faces[best].distToShape(q)[0] < 1e-3:
            tags[best] |= old.tags[i]
    tags = [t or {Tag(name, "face")} for t in tags]
    return Body(shape, tags)


def _offset_patch(b, name, n, sel, d):
    sk = b.ev(n.kwargs["within"])
    old = b.body
    r = b._reach()
    down, both = bool(b.kw(n, "down", False)), bool(b.kw(n, "both", False)) or sk.face is not None
    s = -1 if down else 1
    col = b.prism(name, sk, -r if both else 0, s * r, cut=d < 0)
    faces = [old.faces[i] for i in sel.faces]
    skin = Part.makeShell(faces) if len(faces) > 1 else faces[0]
    layer = skin.makeOffsetShape(d, 1e-3, fill=True)
    if not layer.Solids:
        raise PartdownError(tr("offsetting this face failed"))
    piece = layer.common(col.shape)
    if not _solids(piece):
        raise PartdownError(tr("'within:' doesn't cover the face"))
    side = "wall" if d < 0 else "side"
    origin = set()
    for i in sel.faces:
        origin |= old.tags[i]
    solid = g.clean(piece)
    base = Part.makeCompound(faces)
    tags = []
    for f in solid.Faces:
        p = g.inner_point(f)
        far = abs(base.distToShape(Part.Vertex(p))[0] - abs(d)) < 1e-3
        tags.append(origin if far and not _on_walls(col, p) else {Tag(name, side)})
    tool = Body(solid, tags)
    if d < 0:
        b.remove(name, [tool])
    else:
        b.add(name, tool)
    b.records[name].copyable = False


def _on_walls(col, p):
    v = Part.Vertex(p)
    return any(f.distToShape(v)[0] < 1e-5 for f in col.faces)


def move(b, name, n):
    old = b._need_body()
    b.records[name].copyable = False
    if "between" in n.kwargs:
        by = point(b.kw(n, "by"))
        box = {}
        for k, v in n.kwargs["between"].pairs:
            lo, hi = b.ev(v)
            box[k.id] = (lo.v, hi.v)
        moved = []
        for i, f in enumerate(old.faces):
            bb = f.BoundBox
            r = {"x": (bb.XMin, bb.XMax), "y": (bb.YMin, bb.YMax), "z": (bb.ZMin, bb.ZMax)}
            if all(r[k][0] >= lo - 1e-6 and r[k][1] <= hi + 1e-6 for k, (lo, hi) in box.items()):
                moved.append(i)
    else:
        sel = b.ev(n.args[0]).sel()
        moved = sel.faces
        if "to" in n.kwargs:
            _move_to(b, name, n, sel)
            return
        by = point(b.kw(n, "by"))
    if not moved:
        raise PartdownError(tr("no face to move"))
    flats = {}
    groups = [i for i in moved if g.face_normal(old.faces[i]) is not None]
    curved = [i for i in moved if i not in groups]
    for i in groups:
        flats[i] = g.face_normal(old.faces[i]).dot(by)
    if curved:
        # a hole or a boss: take its shape out, and put it back at its new place
        _move_feature(b, name, moved, by)
        return
    faces = {old.faces[i]: d for i, d in flats.items() if abs(d) > 1e-9}
    if not faces:
        return
    s = old.shape.offsetFaces(faces)
    b.body = _after_move(b, name, old, g.clean(s), moved, by)


def _move_feature(b, name, moved, by):
    old = b.body
    bare = g.clean(old.shape.defeaturing([old.faces[i] for i in moved]))
    added = old.shape.cut(bare)
    taken = bare.cut(old.shape)
    new = bare
    if _solids(taken):
        t = taken.copy()
        t.translate(by)
        new = new.cut(t)
    if _solids(added):
        t = added.copy()
        t.translate(by)
        new = new.fuse(t).removeSplitter()
    b.body = _after_move(b, name, old, g.clean(new), moved, by)


def _move_to(b, name, n, sel):
    """Faces take the shape of a plane, a flat face or a surface: extend, then trim."""
    old = b.body
    v = b.ev(n.kwargs["to"])
    if isinstance(v, list):
        surf = _patch(v)
        faces = [old.faces[i] for i in sel.faces]
        nrm = g.face_normal(faces[0])
        if nrm is None:
            raise Unsupported(tr("move(…, to: surface) starts from a flat face"))
        r = b._reach()
        ext = Part.makeCompound(faces).extrude(nrm * r)
        tool = _above(surf, nrm, r)
        s = old.shape.fuse(ext).cut(tool)
        new = g.carry(g.clean(s), [old, Body.named(tool, lambda f: {t for i in sel.faces for t in old.tags[i]})])
        b.body = new
        return
    pl = b.plane_of(v)
    z = pl.Rotation.multVec(V(0, 0, 1))
    faces = {}
    for i in sel.faces:
        nrm = g.face_normal(old.faces[i])
        if nrm is None or abs(abs(nrm.dot(z)) - 1) > 1e-9:
            raise Unsupported(tr("move(…, to: …) needs faces parallel to the target plane"))
        faces[old.faces[i]] = (pl.Base - old.faces[i].Surface.Position).dot(nrm)
    s = old.shape.offsetFaces(faces)
    b.body = _after_move(b, name, old, g.clean(s), sel.faces, z * 0 + (pl.Base - old.faces[sel.faces[0]].Surface.Position).dot(z) * z)


def delete(b, name, n):
    old = b._need_body()
    sel = b.ev(n.args[0]).sel()
    s = old.shape.defeaturing([old.faces[i] for i in sel.faces])
    if not s.Solids or abs(s.Volume - old.volume) < 1e-9:
        raise PartdownError(tr("these faces can't be removed; name all those of the hole or boss"))
    b.body = g.carry(g.clean(s), [old], Tag(name, "face"))
    b.records[name].copyable = False


def draft(b, name, n):
    """Leaning faces, with the kernel's draft through a throwaway document."""
    old = b._need_body()
    sel = b.ev(n.args[0]).sel()
    ang = b.kw(n, "angle", None, as_deg)
    if ang is None:
        raise PartdownError(tr("draft: 'angle:' is needed"))
    if b.kw(n, "both", False):
        raise Unsupported(tr("draft with 'both:' is not supported yet"))
    pl = b.plane_of(b.ev(n.kwargs["from"])) if "from" in n.kwargs else FreeCAD.Placement()
    names = [f"Face{i + 1}" for i in sel.faces]
    active = FreeCAD.ActiveDocument.Name if FreeCAD.ActiveDocument else None
    doc = FreeCAD.newDocument("PartdownTmp", hidden=True, temp=True)
    try:
        body = doc.addObject("PartDesign::Body", "Body")
        src = doc.addObject("Part::Feature", "Src")
        src.Shape = old.shape
        body.BaseFeature = src
        plane = doc.addObject("PartDesign::Plane", "Plane")
        body.addObject(plane)
        plane.Placement = pl
        dr = doc.addObject("PartDesign::Draft", "Draft")
        body.addObject(dr)
        dr.Base = (body.Group[0], names)
        dr.NeutralPlane = (plane, [""])
        dr.Angle = abs(ang)
        dr.Reversed = ang < 0
        doc.recompute()
        s = dr.Shape.copy()
        bad = dr.isValid() is False or s.isNull()
    finally:
        FreeCAD.closeDocument(doc.Name)
        if active and active in FreeCAD.listDocuments():
            FreeCAD.setActiveDocument(active)
    if bad or not s.Solids:
        raise PartdownError(tr("these faces can't take this draft"))
    if len(s.Faces) == len(old.faces):
        # the kernel keeps the order of the faces
        b.body = Body(g.clean(s), old.tags)
    else:
        b.body = _after_move(b, name, old, g.clean(s), sel.faces, 0.0)
    b.records[name].copyable = False


def fillet_between(b, name, n):
    node = n.kwargs["between"]
    a, c = [b.ev(x).sel() for x in node.items]
    old = b.body
    if "full" in n.kwargs:
        top = b.ev(n.kwargs["full"]).sel()
        fa, fc, ft = (old.faces[x.faces[0]] for x in (a, c, top))
        w = fa.distToShape(fc)[0]
        shared = [e for e, fs in old.edge_faces().values() if top.faces[0] in fs and (a.faces[0] in fs or c.faces[0] in fs)]
        r = w / 2
        for k in (1.0, 1 - 1e-6, 1 - 1e-5, 1 - 1e-4):
            try:
                s = old.shape.makeFillet(r * k, shared)
                if s.isValid() and s.Solids:
                    b.body = g.carry(g.clean(s), [old], Tag(name, "face"))
                    b.records[name].copyable = False
                    return
            except Exception:
                pass
        raise PartdownError(tr("the full round could not be built"))
    r = b.kw(n, "r", None, as_len)
    edges = [e for e, fs in old.edge_faces().values() if any(i in fs for i in a.faces) and any(i in fs for i in c.faces)]
    if not edges:
        raise Unsupported(tr("fillet between two faces that don't touch: not supported yet"))
    b.rounded(name, "fillet", (r,), edges)
    b.records[name].copyable = False


# ---------------------------------------------------------------- split, rib, lip
def half_space(b, name, n):
    surf = _patch(b.ev(n.kwargs["surface"]))
    to = direction(b.kw(n, "toward")).normalize()
    tool = _above(surf, to, b._reach())
    return Body.named(tool, lambda f: {Tag(name, "floor")} if f.Surface.TypeId == "Part::GeomBSplineSurface" and
                      f.distToShape(Part.Vertex(g.inner_point(surf)))[0] < 1e-3 else {Tag(name, "wall")})


def _above(surf, to, reach):
    s = surf.extrude(to * reach)
    s = s if s.ShapeType == "Solid" else s.Solids[0]
    if s.Volume < 0:
        s.reverse()
    return s


def split(b, name, n):
    old = b._need_body()
    half = b.kw(n, "half", 0, as_int)
    b.records[name].copyable = False
    if "surface" in n.kwargs:
        tool = half_space(b, name, n)
        if half == 1:
            b.body = g.carry(g.clean(old.shape.common(tool.shape)), [old, tool])
        else:
            b.body = g.cut(old, [tool])
        return
    pl = b.plane_of(b.ev(n.kwargs["by"]))
    r = b._reach() * 2
    box = Part.makeBox(2 * r, 2 * r, r, V(-r, -r, 0 if half == 0 else -r))
    box = box.transformed(pl.toMatrix(), copy=True)
    tool = Body.named(box, lambda f: {Tag(name, "floor")})
    b.body = g.cut(old, [tool])


def rib(b, name, n):
    old = b._need_body()
    pl = b.plane_of(b.ev(n.kwargs["on"]))
    t = b.kw(n, "thickness", None, as_len)
    pts = points(b.ev(n.args[0]))
    chord = (pts[-1] - pts[0]).normalize()
    if "toward" in n.kwargs:
        d = direction(b.kw(n, "toward")).normalize()
        cands = [d]
    else:
        d = V(-chord.y, chord.x, 0)
        cands = [d, d * -1]
    r = b._reach()
    best = None
    for d in cands:
        # carry the ends on into the solid, and grow
        a, z = pts[0] - chord * 0.0, pts[-1] + chord * 0.0
        poly = [a] + pts[1:-1] + [z, z + d * r, a + d * r]
        f = s2.up(Part.Face(Part.makePolygon(poly + [poly[0]])))
        s = f.extrude(V(0, 0, t))
        s.translate(V(0, 0, -t / 2))
        s = s.transformed(pl.toMatrix(), copy=True)
        rest = s.cut(old.shape)
        mid = (pts[len(pts) // 2 - 1] + pts[len(pts) // 2]) / 2 + d * 1e-3
        v = pl.multVec(mid)
        keep = [x for x in rest.Solids if x.isInside(v, 1e-6, True)]
        if keep and keep[0].Volume < 0.98 * s.Volume and (best is None or keep[0].Volume < best.Volume):
            far = keep[0].BoundBox.DiagonalLength < r
            if far:
                best = keep[0]
    if best is None:
        raise PartdownError(tr("the rib doesn't meet the solid; give 'toward:' or extend the line"))
    b.add(name, Body.named(best, lambda f: {Tag(name, "face")}))


def lip(b, name, n):
    old = b._need_body()
    h = b.kw(n, "height", None, as_len)
    w = b.kw(n, "width", None, as_len)
    if h is None or w is None:
        raise PartdownError(tr("lip: 'width:' and 'height:' are needed"))
    b.records[name].copyable = False
    if abs(h) < 1e-9:
        return
    sel = b.ev(n.args[0]).sel()
    along = b.ev(n.kwargs["along"]).sel().faces
    pl, _ = b.face_frame(sel)
    inv = pl.inverse().toMatrix()
    face = None
    bands = []
    for i in sel.faces:
        f = s2.up(old.faces[i].transformed(inv, copy=True))
        face = f if face is None else face.fuse(f)
        for e, fs in old.edge_faces().values():
            if i in fs and any(k in along for k in fs if k != i):
                bands.append(_band(e.transformed(inv, copy=True), w))
    if not bands:
        raise PartdownError(tr("lip: no edge between this face and those of 'along:'"))
    strip = bands[0].fuse(bands[1:]) if len(bands) > 1 else bands[0]
    strip = strip.common(face).removeSplitter()
    solids = []
    for f in strip.Faces:
        s = s2.up(f).extrude(V(0, 0, h))
        s = s.transformed(pl.toMatrix(), copy=True)
        if s.Volume < 0:
            s.reverse()
        solids.append(s)
    shape = solids[0] if len(solids) == 1 else Part.makeCompound(solids)
    z = pl.Rotation.multVec(V(0, 0, 1))
    top = pl.Base.dot(z) + h

    def tagger(f):
        nn = g.face_normal(f)
        if nn is not None and abs(nn.dot(z)) > 1 - 1e-6 and abs(f.Surface.Position.dot(z) - top) < 1e-6:
            return {Tag(name, "end" if h > 0 else "floor")}
        return {Tag(name, "side" if h > 0 else "wall")}
    if h > 0:
        b.add(name, Body.named(shape, tagger))
    else:
        b.remove(name, [Body.named(shape, tagger)])
    b.records[name].copyable = False


def _band(e, w):
    """Everything within w of an edge, square at its ends (they are trimmed by the face)."""
    c = e.Curve
    a, z = e.ParameterRange
    if isinstance(c, (Part.Line, Part.LineSegment)):
        p, q = e.valueAt(a), e.valueAt(z)
        t = (q - p).normalize()
        nrm = V(-t.y, t.x, 0) * w
        p, q = p - t * w, q + t * w
        return s2.up(Part.Face(Part.makePolygon([p + nrm, p - nrm, q - nrm, q + nrm, p + nrm])))
    wire = Part.Wire([e])
    r = wire.makeOffset2D(w, join=0, openResult=not wire.isClosed(), fill=True)
    if wire.isClosed():
        inner = wire.makeOffset2D(-w, join=0, fill=True)
        r = r.fuse(inner)
    return r


# ---------------------------------------------------------------- flange
def flange(b, name, n):
    old = b._need_body()
    sel = b.ev(n.args[0]).sel()
    i, f, out = sel.single_flat("flange")
    for k in ("miter", "relief", "wider", "inset"):
        if k in n.kwargs:
            b.warn(tr("flange: '{0}:' is not supported yet and has no effect here", k))
    length = b.arg(n, 1, "length", as_len, 0.0)
    ang = b.kw(n, "angle", 90.0, as_deg)
    # the plate: its two large faces share the side's long edges
    long_ = sorted((e for e in f.Edges if isinstance(e.Curve, (Part.Line, Part.LineSegment))), key=lambda e: -e.Length)[:2]
    ax = long_[0].tangentAt(long_[0].FirstParameter)
    own = {t.feat for t in b.body.tags[i]} | {x for t in b.body.tags[i] for x in [t.feat.replace("_bend", "")]}
    ends = []
    for e, fs in old.edge_faces().values():
        if i in fs and abs(e.tangentAt(e.FirstParameter).dot(ax)) > 1 - 1e-6:
            for k in fs:
                if k != i:
                    ends.append((k, e))
    up = None
    for k, e in ends:
        if any(t.role == "end" and t.feat in own for t in old.tags[k]):
            up = g.face_normal(old.faces[k])
    if up is None:
        up = out.cross(ax)
    up = (up - out * up.dot(out)).normalize()
    m = f.CenterOfMass
    thick = f.distToShape(f)[0] or min(abs((s2.mid(a) - s2.mid(c)).dot(up)) for a in long_[:1] for c in long_[1:])
    r = b.kw(n, "radius", thick, as_len)
    sg = 1 if ang > 0 else -1
    a = math.radians(abs(ang))
    top = up * sg                       # bends toward this side
    inner_edge = m + top * (thick / 2)
    c = inner_edge + top * r            # center of the bend
    ro = r + thick
    flat = b.kw(n, "flat", None, as_len)
    if flat is None:
        flat = length - ro * math.tan(a / 2) if a < math.pi - 1e-6 else length
    if flat < -1e-9:
        raise PartdownError(tr("the flange is shorter than its bend"))
    e0 = long_[0]
    span = [(v.Point - m).dot(ax) for v in f.Vertexes]
    lo, hi = min(span), max(span)
    if "width" in n.kwargs:
        w = b.kw(n, "width", None, as_len)
        mid_ = (lo + hi) / 2
        if "at" in n.kwargs:
            mid_ = (point(b.kw(n, "at")) - m).dot(ax)
        lo, hi = max(lo, mid_ - w / 2), min(hi, mid_ + w / 2)
    shift = V()
    if b.kw(n, "flush", False):
        shift = out * -(ro * math.tan(a / 2) if a < math.pi / 2 + 1e-9 else ro)
        back = Part.makeBox(1, 1, 1)
        # take back the strip that the bend replaces
        p = [m + ax * lo - top * thick, m + ax * hi - top * thick]
        w = shift.Length
        q = [p[0], p[1], p[1] + shift, p[0] + shift]
        back = Part.Face(Part.makePolygon(q + [q[0]])).extrude(top * (2 * thick))
        b.body = old = g.carry(g.clean(old.shape.cut(back)), [old])

    def pt(rad, t):
        return c + shift + (top * -math.cos(t) + out * math.sin(t)) * rad
    di = top * math.sin(a) + out * math.cos(a)
    i0, o0, i1, o1 = pt(r, 0), pt(ro, 0), pt(r, a), pt(ro, a)
    bend = Part.Wire([Part.Arc(o0, pt(ro, a / 2), o1).toShape(), Part.LineSegment(o1, i1).toShape(),
                      Part.Arc(i1, pt(r, a / 2), i0).toShape(), Part.LineSegment(i0, o0).toShape()])
    f1 = Part.Face(bend)
    base = ax * lo
    s1 = f1.copy()
    s1.translate(base)
    s1 = s1.extrude(ax * (hi - lo))
    tool = [Body.named(s1, lambda fc: {Tag(name + "_bend", "side")})]
    if flat > 1e-9:
        f2 = Part.Face(Part.makePolygon([o1, o1 + di * flat, i1 + di * flat, i1, o1]))
        f2.translate(base)
        s2_ = f2.extrude(ax * (hi - lo))
        if "corner" in n.kwargs:
            far = [e for e in s2_.Edges if abs(e.tangentAt(e.FirstParameter).dot((i1 - o1).normalize())) > 0.999
                   and (s2.mid(e) - o1 - base).dot(di) > flat - 1e-6]
            s2_ = s2_.makeFillet(b.kw(n, "corner", None, as_len), far)
        inward = (i1 - o1).normalize()

        def tagger(fc):
            nn = g.face_normal(fc)
            if nn is None:
                return {Tag(name, "side")}
            if nn.dot(inward) > 0.999:
                return {Tag(name, "end")}
            if nn.dot(inward) < -0.999:
                return {Tag(name, "start")}
            if nn.dot(di) > 0.999:
                return {Tag(name, "side", "top")}
            if abs(nn.dot(ax)) > 0.999:
                right = (inward * -1).cross(di)
                return {Tag(name, "side", "right" if nn.dot(right) < 0 else "left")}
            return {Tag(name, "side", "bottom")}
        tool.append(Body.named(s2_, tagger))
    for t in tool:
        if t.shape.Volume < 0:
            t.shape.reverse()
        b.body = g.fuse(b.body, Body(t.shape, t.tags))
        b.records[name].ops.append(("add", [t]))


# ---------------------------------------------------------------- free-form
def _patch(grid):
    """Face through rows of points in space."""
    rows = [points(r) for r in grid]
    if len({len(r) for r in rows}) != 1:
        raise PartdownError(tr("the curves of a surface all have the same number of points"))
    return _surface(rows)


def _surface(rows):
    if len(rows) < 2 or len(rows[0]) < 2:
        raise PartdownError(tr("a surface needs at least two curves of two points"))
    s = Part.BSplineSurface()
    s.interpolate([list(r) for r in rows])
    return s.toShape()


def _split_creases(rows):
    """Cut the grid at doubled curves and doubled points."""
    def cuts(count, same):
        out, start = [], 0
        for i in range(1, count):
            if same(i - 1, i):
                out.append((start, i))
                start = i
        out.append((start, count))
        return [(a, z) for a, z in out if z - a >= 2]
    vr = cuts(len(rows), lambda a, c: all((p - q).Length < 1e-9 for p, q in zip(rows[a], rows[c])))
    ur = cuts(len(rows[0]), lambda a, c: all((r[a] - r[c]).Length < 1e-9 for r in rows))
    return [[r[a:z] for r in rows[c:d]] for c, d in vr for a, z in ur]


def closed_surface(rings):
    """Solid through closed rings of points. A ring of equal points is a tip."""
    wires = []
    for r in rings:
        if (r[0] - r[len(r) // 2]).Length < 1e-9:
            wires.append(Part.Vertex(r[0]))
            continue
        c = Part.BSplineCurve()
        c.interpolate(Points=list(r), PeriodicFlag=True)
        wires.append(Part.Wire([c.toShape()]))
    s = Part.makeLoft(wires, True, False)
    s = s if s.ShapeType == "Solid" else s.Solids[0]
    if s.Volume < 0:
        s.reverse()
    return s


def _skin_body(b, name, n, node, cut=False):
    rows = [points(r) for r in b.ev(node)]
    surf = _surface(rows)
    side = b.kw(n, "side", "outside")
    if "back" in n.kwargs:
        back = _surface([points(r) for r in b.ev(n.kwargs["back"])])
        es = []
        for a, c in zip(surf.Edges, back.Edges):
            es.append(Part.makeRuledSurface(a, c))
        sh = Part.makeShell([surf, back] + es)
        sh.sewShape()
        solid = Part.makeSolid(sh)
    else:
        t = b.kw(n, "thick", None, as_len)
        if t is None:
            raise PartdownError(tr("skin: 'thick:' or 'back:' is needed"))
        u = (rows[0][-1] - rows[0][0]).cross(rows[-1][0] - rows[0][0])
        p = g.inner_point(surf)
        nn = surf.normalAt(*surf.Surface.parameter(p))
        out = 1 if nn.dot(u) > 0 else -1
        d = {"outside": t * out, "inside": -t * out}.get(side)
        if d is None:
            half = surf.makeOffsetShape(-t / 2, 1e-3)
            solid = half.makeOffsetShape(t, 1e-3, fill=True)
        else:
            solid = surf.makeOffsetShape(d, 1e-3, fill=True)
    solid = g.clean(solid)
    if solid.Volume < 0:
        solid.reverse()
    first = Part.Vertex(g.inner_point(surf))
    inner, outer = ("outer", "inner") if side == "inside" or "back" in n.kwargs else ("inner", "outer")
    big = sorted(solid.Faces, key=lambda f: -f.Area)[:2]

    def tagger(f):
        if any(f.isSame(x) for x in big):
            return {Tag(name, "side", inner if f.distToShape(first)[0] < 1e-4 else outer)}
        return {Tag(name, "side")}
    return Body.named(solid, tagger)


def skin(b, name, n):
    b.add(name, _skin_body(b, name, n, n.args[0]))


def cut_skin(b, name, n):
    return _skin_body(b, name, n, n.kwargs["skin"], True)


def _sew_body(b, name, n, node):
    patches = b.ev(node)
    faces, tags = [], []
    for k, grid in enumerate(patches):
        rows = [points(r) for r in grid]
        if len({len(r) for r in rows}) != 1:
            raise PartdownError(tr("the curves of a surface all have the same number of points"))
        for part in _split_creases(rows):
            f = _surface(part)
            faces.append(f)
            tags.append(Tag(name, "side", "patch", k))
    sh = Part.makeShell(faces)
    sh.sewShape()
    # flat faces close the openings
    count = {}
    for f in sh.Faces:
        for e in f.Edges:
            if not e.isSeam(f):
                count.setdefault(e.hashCode(), []).append(e)
    loose = [es[0] for es in count.values() if len(es) == 1 and es[0].Length > 1e-6]
    # the two ends of a closed curve's surface lie on each other
    loose = [e for i, e in enumerate(loose) if not any(
        i != j and (s2.mid(e) - s2.mid(o)).Length < 1e-5 and abs(e.Length - o.Length) < 1e-5 for j, o in enumerate(loose))]
    caps = []
    if loose:
        first = points(patches[0][0])
        for group in Part.sortEdges(loose):
            w = Part.Wire(group)
            try:
                f = Part.Face(w)
            except Exception:
                raise PartdownError(tr("sew: an opening is not flat, the surface doesn't close"))
            role = "start" if f.distToShape(Part.Vertex(first[0]))[0] < 1e-4 else "end"
            caps.append((f, Tag(name, role)))
    all_ = faces + [c for c, _ in caps]
    sh = Part.makeShell(all_)
    sh.sewShape()
    sh = sh if sh.ShapeType == "Shell" else sh.Shells[0]
    solid = Part.makeSolid(sh)
    if not solid.isValid():
        solid.fix(1e-4, 1e-4, 1e-2)
    if solid.Volume < 0:
        solid.reverse()
    finder = [(f, t) for f, t in zip(faces, tags)] + caps

    def tagger(f):
        v = Part.Vertex(g.inner_point(f))
        return {min(finder, key=lambda x: x[0].distToShape(v)[0])[1]}
    return Body.named(solid, tagger)


def sew(b, name, n):
    b.add(name, _sew_body(b, name, n, n.args[0]))


def cut_sew(b, name, n):
    return _sew_body(b, name, n, n.kwargs["sew"])


def fill(b, name, n):
    """One smooth face, tangent to its neighbours, in place of some faces."""
    old = b._need_body()
    v = b.ev(n.args[0])
    sel = v.sel()
    gone = set(sel.faces)
    if "bulge" in n.kwargs or "match" in n.kwargs:
        b.warn(tr("fill: 'bulge:' and 'match:' have no effect here, the curvature is the default one"))
    rim = []
    for e, fs in old.edge_faces().values():
        inside = [i for i in fs if i in gone]
        outside = [i for i in fs if i not in gone]
        if inside and outside:
            rim.append((e, old.faces[outside[0]]))
    if not rim:
        raise PartdownError(tr("fill: these faces have no neighbours"))
    # order the rim into one loop
    order = Part.__sortEdges__([e for e, _ in rim])
    if len(order) != len(rim):
        raise Unsupported(tr("fill: only one outline at a time is supported"))
    mk = Part.BRepOffsetAPI.MakeFilling()
    for e in order:
        f = next(f for x, f in rim if x.isSame(e) or (s2.mid(x) - s2.mid(e)).Length < 1e-6)
        mk.add(Constraint=e, Support=f, Order=1)
    mk.build()
    patch = mk.shape()
    keep = [f for i, f in enumerate(old.faces) if i not in gone]
    sh = Part.makeShell(keep + patch.Faces)
    sh.sewShape()
    s = Part.makeSolid(sh if sh.ShapeType == "Shell" else sh.Shells[0])
    if s.Volume < 0:
        s.reverse()
    if not s.isValid():
        s.fix(1e-3, 1e-3, 1e-2)
    if not s.isValid():
        raise PartdownError(tr("fill: the smooth face doesn't join up"))
    b.body = g.carry(s, [Body(old.shape, old.tags)], Tag(name, "face"))
    b.records[name].copyable = False


def thicken(b, name, n):
    old = b._need_body()
    sel = b.ev(n.args[0]).sel()
    t = b.arg(n, 1, "thick", as_len)
    side = b.kw(n, "side", "outside")
    sh = Part.makeShell([old.faces[i] for i in sel.faces])
    if side == "both":
        s = sh.makeOffsetShape(-t / 2, 1e-3).makeOffsetShape(t, 1e-3, fill=True)
    else:
        s = sh.makeOffsetShape(t if side == "outside" else -t, 1e-3, fill=True)
    s = g.clean(s)
    if s.Volume < 0:
        s.reverse()
    b.body = Body.named(s, lambda f: {Tag(name, "face")})
    b.records[name].copyable = False
