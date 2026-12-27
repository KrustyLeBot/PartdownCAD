# SPDX-License-Identifier: LGPL-2.1-or-later
"""Solids whose faces remember which line of the file made them."""
import math
from typing import NamedTuple

import FreeCAD
import Part

from .errors import PartdownError
from partdown.i18n import tr

V = FreeCAD.Vector
TOL = 1e-4


class Tag(NamedTuple):
    feat: str
    role: str = "face"            # start end side wall floor counterbore_wall ... or face
    piece: str = ""               # left, edge, corner, rim ...
    idx: object = None
    owners: frozenset = frozenset()   # sketch shapes that hold the piece
    inst: object = None           # number in a set of holes
    path: tuple = ()              # copies: ((name, index), ...)

    def label(self):
        s = ""
        for n, i in self.path:
            s += f"{n}[{i}]." if i is not None else f"{n}."
        s += self.feat + (f"[{self.inst}]" if self.inst is not None else "")
        if self.role in ("side", "wall") and self.piece:
            p = self.piece + (f"[{self.idx}]" if self.idx is not None else "")
            return f"{s}.{self.role}({p})"
        return s if self.role == "face" else f"{s}.{self.role}"


def inner_point(face):
    """A point well inside a face."""
    u0, u1, v0, v1 = face.ParameterRange
    if all(abs(x) < 1e50 for x in (u0, u1, v0, v1)):
        for a, b in ((.5, .5), (.27, .5), (.73, .5), (.5, .27), (.5, .73), (.27, .27), (.73, .73), (.27, .73), (.73, .27),
                     (.1, .5), (.9, .5), (.5, .1), (.5, .9), (.04, .5), (.96, .5), (.5, .04), (.5, .96)):
            u, v = u0 + a * (u1 - u0), v0 + b * (v1 - v0)
            if face.isPartOfDomain(u, v):
                p = face.valueAt(u, v)
                # stay off the rim, where two faces share the point
                if min((e.distToShape(Part.Vertex(p))[0] for e in face.Edges), default=1) > 10 * TOL:
                    return p
    pts, tris = face.tessellate(0.05)
    best, area = None, -1
    for a, b, c in tris:
        s = (pts[b] - pts[a]).cross(pts[c] - pts[a]).Length
        if s > area:
            best, area = (pts[a] + pts[b] + pts[c]) / 3, s
    if best is None:
        return face.CenterOfMass
    try:
        u, v = face.Surface.parameter(best)
        return face.valueAt(u, v)
    except Exception:
        return best


def _kind(face):
    return type(face.Surface).__name__


class _Finder:
    """Which of these faces holds a point."""

    def __init__(self, faces):
        self.items = []
        for i, f in enumerate(faces):
            bb = f.BoundBox
            self.items.append((bb.XMin - TOL, bb.XMax + TOL, bb.YMin - TOL, bb.YMax + TOL, bb.ZMin - TOL, bb.ZMax + TOL, i, f))

    def at(self, p, tol=TOL, normal=None):
        out = []
        x, y, z = p
        vert = None
        for x0, x1, y0, y1, z0, z1, i, f in self.items:
            if x < x0 or x > x1 or y < y0 or y > y1 or z < z0 or z > z1:
                continue
            s = f.Surface
            if isinstance(s, Part.Plane) and abs((p - s.Position).dot(s.Axis)) > tol:
                continue
            if isinstance(s, Part.Cylinder):
                r = p - s.Center
                if abs((r - s.Axis * r.dot(s.Axis)).Length - s.Radius) > tol:
                    continue
            vert = vert or Part.Vertex(p)
            if f.distToShape(vert)[0] <= tol:
                out.append(i)
        return out


class Body:
    """A shape and, for each face, the set of its tags."""

    def __init__(self, shape, tags):
        self.shape = shape
        self.faces = shape.Faces
        self.tags = [frozenset(t) for t in tags]
        self._edge_faces = None
        self._volume = None
        if len(self.tags) != len(self.faces):
            raise PartdownError(tr("inconsistent face names"))

    @property
    def volume(self):
        if self._volume is None:
            self._volume = self.shape.Volume
        return self._volume

    @staticmethod
    def named(shape, tagger):
        return Body(shape, [tagger(f) for f in shape.Faces])

    def transformed(self, m, prefix=None):
        shape = _apply(self.shape, m)
        tags = self.tags
        if prefix is not None:
            tags = [frozenset(t._replace(path=(prefix,) + t.path) for t in s) for s in tags]
        return Body(shape, tags)

    def edge_faces(self):
        """hash of an edge -> (edge, [face numbers])"""
        if self._edge_faces is None:
            d = {}
            for i, f in enumerate(self.faces):
                for e in f.Edges:
                    ent = d.setdefault(e.hashCode(), (e, []))
                    if i not in ent[1]:
                        ent[1].append(i)
            self._edge_faces = d
        return self._edge_faces


def _apply(shape, m):
    return _mirror(shape, m) if m.determinant() < 0 else shape.transformed(m, copy=True)


def _mirror(shape, m):
    # any rigid reflection is a mirror through YZ followed by a rotation
    flip = FreeCAD.Matrix()
    flip.A11 = -1
    rest = m.multiply(flip)
    s = shape.mirror(V(0, 0, 0), V(1, 0, 0))
    return s.transformed(rest, copy=True)


def carry(shape, sources, new_tag=None):
    """Tags of the faces of a result, read from the bodies that it was made from.

    Every face of a boolean result lies on a face of one of its operands; a face that lies on none is new.
    """
    faces = shape.Faces
    out = [None] * len(faces)
    by_hash = {}
    for b in sources:
        for f, t in zip(b.faces, b.tags):
            by_hash.setdefault(f.hashCode(), set()).update(t)
    missing = []
    for i, f in enumerate(faces):
        t = by_hash.get(f.hashCode())
        if t is not None:
            out[i] = set(t)
        else:
            missing.append(i)
    if missing:
        all_faces = [f for b in sources for f in b.faces]
        all_tags = [t for b in sources for t in b.tags]
        finder = _Finder(all_faces)
        kinds = [None] * len(all_faces)
        for i in missing:
            f = faces[i]
            p = inner_point(f)
            hits = finder.at(p)
            k = _kind(f)
            same = []
            for h in hits:
                if kinds[h] is None:
                    kinds[h] = _kind(all_faces[h])
                if kinds[h] == k or "BSpline" in kinds[h] or "BSpline" in k:
                    if _parallel(f, all_faces[h], p):
                        same.append(h)
            s = set()
            for h in same:
                s |= all_tags[h]
            out[i] = s if same else ({new_tag} if new_tag else set())
    return Body(shape, out)


def _parallel(a, b, p):
    try:
        na = a.normalAt(*a.Surface.parameter(p))
        nb = b.normalAt(*b.Surface.parameter(p))
        return na.cross(nb).Length < 2e-2
    except Exception:
        return True


def refine(body):
    """Join faces that lie on the same surface."""
    try:
        s = body.shape.removeSplitter()
    except Exception:
        return body
    faces = s.Faces
    if len(faces) == len(body.faces):
        return body
    if not s.isValid() or abs(s.Volume - body.volume) > 1e-6 * max(1, abs(body.volume)):
        return body
    known = {f.hashCode(): i for i, f in enumerate(faces)}
    tags = [set() for _ in faces]
    finder = _Finder(faces)
    for f, t in zip(body.faces, body.tags):
        i = known.get(f.hashCode())
        if i is not None:
            tags[i] |= t
            continue
        for i in finder.at(inner_point(f)):
            tags[i] |= t
    return Body(s, tags)


def clean(shape):
    """A solid, or a compound of solids, without loose pieces."""
    sol = shape.Solids
    if not sol:
        raise PartdownError(tr("no material is left"))
    return sol[0] if len(sol) == 1 else Part.makeCompound(sol)


def fuse(body, tool):
    if body is None:
        return refine(tool)
    s = body.shape.fuse(tool.shape)
    if s.isNull() or not s.Solids:
        raise PartdownError(tr("the added material doesn't join the solid"))
    return refine(carry(clean(s), [body, tool]))


def cut(body, tools):
    s = body.shape.cut([t.shape for t in tools])
    return carry(clean(s), [body] + list(tools))


def common(body, tool):
    s = body.shape.common(tool.shape)
    return carry(clean(s), [body, tool])


# ---------------------------------------------------------------- frames
def frame_axes(n):
    """x and y of a face that looks along n, as the language defines them."""
    n = V(n).normalize()
    if abs(n.z) > 1 - 1e-9:
        x = V(1, 0, 0)
    else:
        x = V(0, 0, 1).cross(n).normalize()
    return x, n.cross(x)


def placement(origin, z, x=None):
    z = V(z)
    if z.Length < 1e-12:
        raise PartdownError(tr("the z direction of a frame is zero"))
    z = z.normalize()
    if x is None:
        x, y = frame_axes(z)
    else:
        x = V(x)
        x = x - z * x.dot(z)
        if x.Length < 1e-9:
            raise PartdownError(tr("the x and z directions of a frame are parallel"))
        x.normalize()
        y = z.cross(x)
    m = FreeCAD.Matrix(x.x, y.x, z.x, origin.x, x.y, y.y, z.y, origin.y, x.z, y.z, z.z, origin.z, 0, 0, 0, 1)
    return FreeCAD.Placement(m)


def face_normal(face):
    """Outward normal of a flat face."""
    if not isinstance(face.Surface, Part.Plane):
        return None
    u0, u1, v0, v1 = face.ParameterRange
    return face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)


def rotation_about(axis, angle_deg, origin=V(0, 0, 0)):
    return FreeCAD.Placement(V(0, 0, 0), FreeCAD.Rotation(axis, angle_deg), origin).toMatrix()


def translation(v):
    m = FreeCAD.Matrix()
    m.move(v)
    return m


def mirror_matrix(axis, at=0.0):
    m = FreeCAD.Matrix()
    if axis == "x":
        m.A11 = -1
        m.A14 = 2 * at
    elif axis == "y":
        m.A22 = -1
        m.A24 = 2 * at
    else:
        m.A33 = -1
        m.A34 = 2 * at
    return m


AXES = {"x": V(1, 0, 0), "y": V(0, 1, 0), "z": V(0, 0, 1)}
DIRECTIONS = {"top": V(0, 0, 1), "bottom": V(0, 0, -1), "left": V(-1, 0, 0), "right": V(1, 0, 0),
              "front": V(0, -1, 0), "back": V(0, 1, 0)}


def deg(rad):
    return rad * 180 / math.pi
