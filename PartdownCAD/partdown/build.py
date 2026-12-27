# SPDX-License-Identifier: LGPL-2.1-or-later
"""Builds a part from its lines, one after the other. A line that fails is left out with a message."""
import math
import os
from collections import OrderedDict
from dataclasses import dataclass, field

import FreeCAD
import Part

from . import geom as g
from . import shapes2d as s2
from .errors import PartdownError, Unsupported
from .evalr import (Edges, Evaluator, Formula, From, Word, as_deg, as_int, as_len, as_num, direction, is_point, point,
                    points)
from .geom import AXES, DIRECTIONS, Body, Tag, V
from .lang import Attr, Bin, Call, Index, ListLit, Name, Range, walk
from .materials import lookup as material_lookup
from .threads import tap_drill
from .units import DENSITY, LENGTH, MASS, Q, UnitError, ZERO, show
from partdown.i18n import tr

ROLES = {"start", "end", "sides", "side", "floor", "walls", "wall", "counterbore_wall", "counterbore_floor",
         "countersink", "rim"}
BIG = 1.0e4


@dataclass
class Message:
    line: int
    level: str      # error | warning | info
    text: str
    name: str = ""


@dataclass
class SketchValue:
    name: str
    placement: object              # sketch plane -> part
    shapes: dict = field(default_factory=dict)
    used: set = field(default_factory=set)
    face: int = None               # number of the face that it lies on
    normal_only: bool = False
    line: int = 0
    guesses: dict = field(default_factory=dict)

    @property
    def area(self):
        free = [s for n, s in self.shapes.items() if n not in self.used]
        if not free:
            raise PartdownError(tr("sketch '{0}' is empty", self.name))
        return s2.union(free)


@dataclass
class Record:
    """What a feature did, so that repeat, spin and mirror can do it again elsewhere."""
    name: str
    ops: list = field(default_factory=list)       # ("add"|"cut", [Body]) | ("fillet"|"chamfer", args, [points])
    axes: list = field(default_factory=list)      # hole axes: (point, direction out of the part)
    copies: list = field(default_factory=list)    # matrices of its copies
    copyable: bool = True
    done: list = field(default_factory=list)      # for copies: what was really added, in place


class FrameValue(list):
    """One or several placements."""

    def get_index(self, i):
        if not 0 <= i < len(self):
            raise PartdownError(tr("frame {0}: the set has {1}", i, len(self)))
        return FrameValue([self[i]])


class Plane:
    def __init__(self, placement, both=False):
        self.placement = placement


class Ref:
    """A feature, a copy of it, or one of a set."""

    def __init__(self, b, chain):
        self.b, self.chain = b, chain

    def get_index(self, i):
        n, old = self.chain[-1]
        return Ref(self.b, self.chain[:-1] + [(n, i)])

    def get_attr(self, word):
        if word in ROLES or word in DIRECTIONS or word in ("inner", "outer"):
            return self.b.pick(self, word)
        if self.b.records.get(word) or word in self.b.records:
            return Ref(self.b, self.chain + [(word, None)])
        raise PartdownError(tr("'.{0}' is not a face of '{1}'", word, self.chain[0][0]))

    def call_method(self, word, call, ev):
        if word in ("side", "wall"):
            return self.b.pick_piece(self, word, call.args[0])
        if word == "near":
            return self.sel().near(point(ev.ev(call.args[0])))
        raise PartdownError(tr("'.{0}(…)' doesn't exist", word))

    def sel(self):
        f = self.b.faces_of(self)
        if not f:
            raise PartdownError(tr("'{0}' has no face left on the part", self.label()))
        return Sel(self.b, [(f, f)])

    def label(self):
        return ".".join(n if i is None else f"{n}[{i}]" for n, i in self.chain)

    def joined(self, o):
        return RefSum(self.refs() + o.refs()) if hasattr(o, "refs") else self.sel().joined(o)

    def refs(self):
        return [self]


class RefSum:
    def __init__(self, refs):
        self._refs = refs

    def refs(self):
        return self._refs

    def sel(self):
        s = self._refs[0].sel()
        for r in self._refs[1:]:
            s = s.joined(r.sel())
        return s

    def joined(self, o):
        return RefSum(self._refs + o.refs()) if hasattr(o, "refs") else self.sel().joined(o)


class Sel:
    """Faces of the solid as it is now. Each term keeps the pool that ``near`` picks from."""

    def __init__(self, b, terms, local=None):
        self.b, self.terms, self.local = b, terms, local

    @property
    def faces(self):
        out = []
        for f, _ in self.terms:
            out += [i for i in f if i not in out]
        return out

    def sel(self):
        return self

    def near(self, p):
        v = Part.Vertex(p)
        out = []
        for _, pool in self.terms:
            best = min(pool, key=lambda i: self.b.body.faces[i].distToShape(v)[0])
            out.append(([best], [best]))
        return Sel(self.b, out)

    def call_method(self, word, call, ev):
        if word == "near":
            return self.near(point(ev.ev(call.args[0])))
        raise PartdownError(tr("'.{0}(…)' doesn't exist on faces", word))

    def get_attr(self, word):
        if word in DIRECTIONS:
            return self.b.by_direction(self.faces, word)
        raise PartdownError(tr("'.{0}' doesn't exist on faces", word))

    def joined(self, o):
        return Sel(self.b, self.terms + o.sel().terms)

    def single_flat(self, what=tr("this line")):
        """The one flat face (or several that share a plane)."""
        faces = [self.b.body.faces[i] for i in self.faces]
        flats = [(i, f, g.face_normal(f)) for i, f in zip(self.faces, faces)]
        if any(n is None for _, _, n in flats):
            raise PartdownError(tr("{0} needs a flat face", what))
        i, f, n = flats[0]
        for _, f2, n2 in flats[1:]:
            if n.dot(n2) < 1 - 1e-6 or abs((f2.Surface.Position - f.Surface.Position).dot(n)) > 1e-4:
                raise PartdownError(tr("{0} needs a single flat face; choose one with .near([x, y, z])", what))
        return i, f, n


@dataclass
class Param:
    name: str
    value: Q
    default: Q
    low: object = None
    high: object = None
    label: str = ""
    type: str = ""
    line: int = 0
    formula: str = ""


@dataclass
class PartResult:
    title: str = ""
    body: Body = None
    params: OrderedDict = field(default_factory=OrderedDict)
    values: dict = field(default_factory=dict)
    frames: dict = field(default_factory=dict)
    sketches: dict = field(default_factory=dict)
    messages: list = field(default_factory=list)
    steps: list = field(default_factory=list)     # (statement name, Body after it)
    records: dict = field(default_factory=dict)
    material: dict = None
    color: str = ""
    face_colors: list = field(default_factory=list)
    mass_kg: float = None
    mass_stated: bool = False
    com: object = None
    designation: str = ""
    bought: bool = False
    made: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    holes: list = field(default_factory=list)

    @property
    def shape(self):
        return self.body.shape if self.body else None

    @property
    def errors(self):
        return [m for m in self.messages if m.level == "error"]


class Builder(Evaluator):
    """One run over a part's file."""

    cache = OrderedDict()
    CACHE_SIZE = 400

    def __init__(self, doc, overrides=None, loader=None, folder="", stop_after=None):
        super().__init__(self._lookup)
        self.doc = doc
        self.overrides = dict(overrides or {})
        self.loader = loader          # callable(file, overrides) -> PartResult, for ``use``
        self.folder = folder
        self.stop_after = stop_after
        self.res = PartResult(title=doc.title)
        self.vars = {}
        self.records = {}
        self.body = None
        self.sketches = {}
        self.current = None
        self.sigs = {}
        self.sig = "0"
        self.warn = lambda text: self._msg("warning", text)
        self.load_outline = self._load_outline

    # ------------------------------------------------------------ run
    def _msg(self, level, text):
        s = self.current
        m = Message(s.line if s else 0, level, text, s.name if s else "")
        self.res.messages.append(m)

    def _unread(self, node):
        """Tell about the options that nothing looked at: a misspelt key would otherwise go unnoticed."""
        for x in walk(node):
            if isinstance(x, Call):
                for k in x.kwargs:
                    if k not in x.kwargs.read:
                        self._msg("warning", tr("'{0}:' is not an option of {1}: it has no effect here", k, x.name))

    def _lookup(self, name):
        if name in self.vars:
            return self.vars[name]
        if name in self.records:
            return Ref(self, [(name, None)])
        if name in self.sketches:
            return self.sketches[name]
        if name in ("volume", "area", "mass") and self.body:
            s = self.body.shape
            if name == "volume":
                return Q(self.body.volume, (3, 0, 0, 0, 0, 0))
            if name == "area":
                return Q(s.Area, (2, 0, 0, 0, 0, 0))
            m = self._mass()
            return Q(m, MASS) if m is not None else None
        return None

    def run(self):
        if self.doc.error:
            self.res.messages.append(Message(0, "error", self.doc.error))
        for s in self.doc.stmts:
            self.current = s
            if s.kind == "off":
                continue
            if s.kind == "bad":
                self._msg("error", s.error)
                continue
            try:
                getattr(self, "do_" + s.kind)(s)
            except (PartdownError, UnitError) as e:
                self._msg("error", str(e))
            except Exception as e:   # the kernel refused the shape
                if isinstance(e, AttributeError) and isinstance(getattr(e, "obj", None), Word):
                    self._msg("error", tr("'{0}' is not defined anywhere above this line", e.obj))
                    continue
                text = str(e).strip().split("\n")[0]
                self._msg("error", tr("the geometry kernel refused this line ({0}", type(e).__name__)
                          + (f": {text}" if text and text != "None" else "") + ")")
            if self.stop_after is not None and s.name == self.stop_after:
                break
        self.current = None
        r = self.res
        r.builder = self
        r.body = self.body
        r.records = self.records
        r.sketches = self.sketches
        r.values = {k: v for k, v in self.vars.items() if isinstance(v, (Q, list)) and not isinstance(v, FrameValue)}
        if self.body:
            if not r.mass_stated:
                r.mass_kg = self._mass()
            for name in self.overrides:
                if name not in r.params:
                    r.messages.append(Message(0, "error", tr("parameter '{0}' doesn't exist in '{1}'", name, r.title)))
        return r

    def _mass(self):
        if self.res.mass_stated:
            return self.res.mass_kg
        m = self.res.material
        if m and m.get("density") and self.body:
            return m["density"] * 1e-9 * self.body.volume
        return None

    # ------------------------------------------------------------ statements without shape
    def do_param(self, s):
        q = self.ev(s.expr)
        if not isinstance(q, Q):
            raise PartdownError(tr("a parameter is a number"))
        lo = hi = None
        if "range" in s.data:
            r = self.ev(s.data["range"])
            if not isinstance(r, tuple):
                raise PartdownError(tr("the range is written: 2..8 mm"))
            lo, hi = r
        p = Param(s.name, q, q, lo, hi, s.data.get("label", ""), s.data.get("type", ""), s.line)
        if s.name in self.overrides:
            v = self.overrides[s.name]
            if q.d != v.d and not (v.v == 0 and v.d == ZERO):
                raise PartdownError(tr("'{0}': its unit differs from the parameter's", s.name))
            p.value = Q(v.v, q.d)
        for b, side in ((lo, -1), (hi, 1)):
            if b is not None and (p.value.v - b.v) * side > 1e-9 * max(1, abs(b.v)):
                self._msg("warning", tr("{0} = {1} is outside the planned range ({2} to {3})", s.name, show(p.value), show(lo), show(hi)))
        self.res.params[s.name] = p
        self.vars[s.name] = p.value

    def do_let(self, s):
        v = self.ev(s.expr)
        if isinstance(v, Word):
            raise PartdownError(tr("'{0}' is not defined anywhere above this line", v))
        self.vars[s.name] = v

    def do_material(self, s):
        props = {k: self.ev(v) for k, v in s.data["props"].items()}
        m = material_lookup(s.data["name"], props)
        self.res.material = m
        if not m.get("density"):
            self._msg("warning", tr("material '{0}': density unknown, give it with 'density:'", m['name']))

    def do_color(self, s):
        if "faces" in s.data:
            self.res.face_colors.append((s, None))
            sel = self.ev(s.data["faces"]).sel()
            tags = [self.body.tags[i] for i in sel.faces]
            self.res.face_colors[-1] = (s.data["color"], tags)
        else:
            self.res.color = s.data["color"]

    def do_mass(self, s):
        self.res.mass_kg = Q.of(self.ev(s.expr)).to(MASS, "mass")
        self.res.mass_stated = True

    def do_com(self, s):
        self.res.com = point(self.ev(s.expr))

    def do_bought(self, s):
        self.res.bought = True

    def do_made(self, s):
        self.res.made.append(s.data)

    def do_or_made(self, s):
        self.res.made.append(s.data)

    def do_designation(self, s):
        self.res.designation = self.fill_text(s.data["text"])

    def fill_text(self, text):
        import re
        from .units import fmt, parse_unit

        def sub(m):
            q = self.vars.get(m.group(1))
            if not isinstance(q, Q):
                return m.group(0)
            u = parse_unit(m.group(2)) if m.group(2) else None
            return fmt(q.v / u.v if u else q.v, 4)
        return re.sub(r"\{(\w+)(?::(\w+))?\}", sub, text)

    def do_datum(self, s):
        self._msg("info", tr("datum: kept in the file, no effect on the shape"))

    def do_tolerance(self, s):
        self._msg("info", tr("tolerance: kept in the file, no effect on the shape"))

    def do_check(self, s):
        self.res.checks.append(s)

    def do_use(self, s):
        c = s.expr
        if not isinstance(c, Call) or c.name != "part":
            raise PartdownError(tr("in a part, 'use' is written: use name = part(\"file.part\")"))
        self.vars[s.name] = self._load(c)

    def _load(self, c):
        if self.loader is None:
            raise PartdownError(tr("the project's other files can't be reached"))
        file = self.ev(c.args[0])
        over = {k: self.ev(v) for k, v in c.kwargs.items() if k not in ("copies", "mirror")}
        return UsedPart(self.loader(file, over), file)

    def _no_assembly(self, s):
        raise PartdownError(tr("this line only makes sense in an assembly (.asm)"))

    do_joint = do_close = do_pose = do_fit = do_physics = do_arm = _no_assembly

    # ------------------------------------------------------------ planes and frames
    def plane_of(self, v):
        """Placement of xy, xz(10 mm), a face, a frame, mid(...)."""
        if isinstance(v, Word):
            v = self._word_plane(v, 0.0)
        if isinstance(v, Plane):
            return v.placement
        if isinstance(v, FrameValue):
            if len(v) != 1:
                raise PartdownError(tr("a single frame is expected here"))
            return v[0]
        if hasattr(v, "sel"):
            return self.face_frame(v)[0]
        raise PartdownError(tr("a plane (xy, xz, yz), a flat face or a frame is expected"))

    def _word_plane(self, w, d):
        n = {"xy": V(0, 0, 1), "xz": V(0, -1, 0), "yz": V(1, 0, 0)}.get(w)
        if n is None:
            raise PartdownError(tr("'{0}' is not defined anywhere above this line", w))
        return Plane(g.placement(n * d, n))

    def _plane_call(self, n):
        return self._word_plane(n.name, self.arg(n, 0, "offset", as_len, 0.0))

    fn_xy = fn_xz = fn_yz = _plane_call

    def fn_mid(self, n):
        a, b = self.arg(n, 0).sel().single_flat("mid"), self.arg(n, 1).sel().single_flat("mid")
        pa, pb = a[1].Surface.Position, b[1].Surface.Position
        z = b[2]
        off = (pa.dot(z) + pb.dot(z)) / 2
        return Plane(g.placement(z * off, z))

    def face_frame(self, v):
        """(placement, face number) of a flat face. Its origin is the part's, moved straight onto it."""
        s = v.sel()
        i, f, n = s.single_flat(tr("a sketch or a hole"))
        o = n * f.Surface.Position.dot(n)
        pl = g.placement(o, n)
        if s.local is not None:
            # the frame of the original, moved with its copy
            m = s.local
            inv = m.inverse()
            nn = V(n)
            z0 = _dir(inv, nn)
            p0 = inv.multVec(f.Surface.Position)
            base = g.placement(z0 * p0.dot(z0), z0)
            x = _dir(m, base.Rotation.multVec(V(1, 0, 0)))
            pl = g.placement(m.multVec(base.Base), nn, x)
        return pl, i

    def fn_local(self, n):
        node = n.args[0]
        s = self.ev(node).sel()
        # find the copy in the reference
        chain = []
        x = node
        while isinstance(x, (Attr, Index, Call)):
            if isinstance(x, Call):
                x = x.func
                continue
            chain.append(x)
            x = x.obj
        name = x.id if isinstance(x, Name) else ""
        rec = self.records.get(name)
        idx = 0
        for c in chain:
            if isinstance(c, Index) and isinstance(c.obj, Name) and c.obj.id == name:
                idx = as_int(self.ev(c.index))
        if rec is None or not rec.copies:
            raise PartdownError(tr("local(…) takes the face of a copy made by repeat, spin or mirror"))
        return Sel(self, s.terms, rec.copies[idx])

    def fn_place(self, n):
        if n.args:
            v = self.ev(n.args[0])
            if isinstance(v, FrameValue):
                pl = v[0]
            else:
                pl, _ = self.face_frame(v) if hasattr(v, "sel") else (self.plane_of(v), None)
            at = self.kw(n, "at")
            p = self.on_plane(at, pl) if at is not None else V()
            z = pl.Rotation.multVec(V(0, 0, 1))
            x = direction(self.kw(n, "x")) if "x" in n.kwargs else pl.Rotation.multVec(V(1, 0, 0))
            return FrameValue([g.placement(pl.multVec(p), z, x)])
        o = point(self.kw(n, "origin", [Q(0), Q(0), Q(0)]))
        z = direction(self.kw(n, "z", [Q(0), Q(0), Q(1)]), "z")
        x = direction(self.kw(n, "x"), "x") if "x" in n.kwargs else None
        return FrameValue([g.placement(o, z, x)])

    def on_plane(self, v, pl):
        """A point in the plane's own x and y, from two numbers, three numbers of the part, or from(...)."""
        if isinstance(v, From):
            a = v.args
            if len(a) != 4:
                raise PartdownError("from(face, distance, face, distance)")
            rows = []
            for f, d in ((a[0], a[1]), (a[2], a[3])):
                _, face, n = f.sel().single_flat("from")
                # the point lies this far inside the face
                target = face.Surface.Position.dot(n) - as_len(d)
                nx, ny = n.dot(pl.Rotation.multVec(V(1, 0, 0))), n.dot(pl.Rotation.multVec(V(0, 1, 0)))
                rows.append((nx, ny, target - pl.Base.dot(n)))
            (a1, b1, c1), (a2, b2, c2) = rows
            det = a1 * b2 - a2 * b1
            if abs(det) < 1e-9:
                raise PartdownError(tr("from: the two faces are parallel"))
            return V((c1 * b2 - c2 * b1) / det, (a1 * c2 - a2 * c1) / det, 0)
        p = point(v, "at")
        if len(v) == 3:
            q = pl.inverse().multVec(p)
            return V(q.x, q.y, 0)
        return p

    def many_on_plane(self, v, pl):
        if isinstance(v, From) or is_point(v):
            return [self.on_plane(v, pl)]
        if isinstance(v, list):
            return [self.on_plane(p, pl) for p in v]
        raise PartdownError(tr("'at:' takes a point or a list of points"))

    def fn_axis(self, n):
        v = self.ev(n.args[0])
        face = self.kw(n, "at")
        if face is None:
            raise PartdownError(tr("axis: 'at:' is needed"))
        _, f, nrm = face.sel().single_flat("axis")
        pos = f.Surface.Position
        x = direction(self.kw(n, "x")) if "x" in n.kwargs else None
        axes = []
        for r in v.refs() if hasattr(v, "refs") else []:
            axes += self.axes_of(r)
        if not axes:
            seen = []
            for i in v.sel().faces:
                sf = self.body.faces[i].Surface
                if isinstance(sf, (Part.Cylinder, Part.Cone)):
                    c = sf.Center if isinstance(sf, Part.Cylinder) else sf.Apex
                    if not any((c - c2).cross(sf.Axis).Length < 1e-5 for c2, _ in seen):
                        seen.append((V(c), V(sf.Axis)))
            axes = seen
        if not axes:
            raise PartdownError(tr("axis: no axis found"))
        out = []
        for p, d in axes:
            k = d.dot(nrm)
            if abs(k) < 1e-9:
                raise PartdownError(tr("axis: the axis is parallel to the face"))
            q = p + d * ((pos - p).dot(nrm) / k)
            out.append(g.placement(q, d if k > 0 else d * -1, x))
        return FrameValue(out)

    def axes_of(self, ref):
        chain = ref.chain
        rec = self.records.get(chain[0][0])
        if rec is None:
            return []
        i = chain[0][1]
        if rec.copies:
            out = []
            for k, m in enumerate(rec.copies):
                if i is None or i == k:
                    out += [(m.multVec(p), _dir(m, d)) for p, d in rec.axes]
            return out
        return rec.axes if i is None else rec.axes[i:i + 1]

    def do_frame(self, s):
        v = self.ev(s.expr)
        if not isinstance(v, FrameValue):
            if isinstance(v, Track):
                self.res.frames[s.name] = v
                self.vars[s.name] = v
                return
            raise PartdownError(tr("a frame is written: place(…), axis(…) or spin(place(…), …)"))
        self.vars[s.name] = v
        self.res.frames[s.name] = v

    def fn_track(self, n):
        sk = self.ev(n.args[0])
        if not isinstance(sk, SketchValue):
            raise PartdownError(tr("track takes a sketch"))
        return Track(sk)

    # ------------------------------------------------------------ sketches
    def do_sketch(self, s):
        on = self.ev(s.data["on"])
        face = None
        if hasattr(on, "sel"):
            pl, face = self.face_frame(on)
            if "at" in s.data:
                p = self.on_plane(self.ev(s.data["at"]), pl)
                pl = pl.multiply(FreeCAD.Placement(p, FreeCAD.Rotation()))
        else:
            if "at" in s.data:
                raise PartdownError(tr("'at' is only for a sketch placed on a face"))
            pl = self.plane_of(on)
        sk = SketchValue(s.name, pl, face=face, line=s.line)
        body = self.body

        def outline():
            if face is None:
                raise PartdownError(tr("outline() needs a sketch placed on a face"))
            f = body.faces[face].transformed(pl.inverse().toMatrix(), copy=True)
            f = s2.up(f)
            return s2.Shape2D([f], [s2.Piece(e, "rim") for e in f.Edges])
        self.outline = outline
        keeps = [i for i in s.items if i.kind == "keep"]
        if keeps:
            from .constraints import solve
            self.guesses = solve(self, s, keeps)
        try:
            self.sketch_shapes(s, sk)
        finally:
            sk.guesses = self.guesses or {}
            self.guesses = None
            self.outline = None
        self.sketches[s.name] = sk

    def sketch_shapes(self, s, sk, quiet=False):
        saved_line = self.current
        scope = {}
        self.scopes.append(scope)
        try:
            names = {i.name for i in s.items if i.kind == "shape"}
            for it in s.items:
                if it.kind == "keep" or it.kind == "off":
                    continue
                if not quiet:
                    self.current = it
                try:
                    if it.kind == "bad":
                        raise PartdownError(it.error)
                    v = self.ev(it.expr)
                    if isinstance(v, Word):
                        raise PartdownError(tr("'{0}' is not defined anywhere above this line", v))
                    if not isinstance(v, s2.Shape2D):
                        raise PartdownError(tr("a sketch only holds flat shapes"))
                except (PartdownError, UnitError) as e:
                    if quiet:
                        raise
                    self._msg("error", str(e))
                    continue
                if not quiet:
                    self._unread(it.expr)
                v = v.owned(it.name)
                scope[it.name] = v
                sk.shapes[it.name] = v
                for node in walk(it.expr):
                    if isinstance(node, Name) and node.id in names and node.id != it.name:
                        sk.used.add(node.id)
        finally:
            self.scopes.pop()
            self.current = saved_line

    def _load_outline(self, ev, n):
        from .imports2d import load
        file = self.ev(n.args[0])
        path = os.path.join(self.folder, file)
        if not os.path.exists(path):
            raise PartdownError(tr("file not found: {0}", file))
        return load(self, path, n)

    # ------------------------------------------------------------ names of faces
    def faces_of(self, ref):
        if self.body is None:
            return []
        out = []
        for i, tags in enumerate(self.body.tags):
            for t in tags:
                if _chain_match(ref.chain, t):
                    out.append(i)
                    break
        return out

    def tags_of(self, ref, i):
        return [t for t in self.body.tags[i] if _chain_match(ref.chain, t)]

    def pick(self, ref, word):
        faces = self.faces_of(ref)
        if word in DIRECTIONS:
            return self.by_direction(faces, word, ref.label())
        roles = {"sides": ("side",), "walls": ("wall", "counterbore_wall"), "side": ("side",), "wall": ("wall",)}.get(word, (word,))
        got = [i for i in faces if any(t.role in roles for t in self.tags_of(ref, i))]
        if word == "wall" or word == "walls":
            got = got or [i for i in faces if any(t.role in ("side", "wall") for t in self.tags_of(ref, i))]
        if word == "sides" and not got:
            got = [i for i in faces if any(t.role == "wall" for t in self.tags_of(ref, i))]
        if not got:
            raise PartdownError(tr("face '{0}.{1}' doesn't exist or has gone", ref.label(), word))
        return Sel(self, [(got, got)])

    def by_direction(self, faces, word, label=tr("the selection")):
        d = DIRECTIONS[word]
        pool = []
        for i in faces:
            n = g.face_normal(self.body.faces[i])
            if n is not None and n.dot(d) > 1 - 1e-6:
                pool.append((self.body.faces[i].Surface.Position.dot(d), i))
        if not pool:
            raise PartdownError(tr("'{0}' has no flat face '{1}'", label, word))
        far = max(h for h, _ in pool)
        got = [i for h, i in pool if h > far - 1e-4]
        return Sel(self, [(got, [i for _, i in pool])])

    def pick_piece(self, ref, word, node):
        want, idx, owner = _piece_query(node, self)
        got = []
        for i in self.faces_of(ref):
            for t in self.tags_of(ref, i):
                if t.role in ("side", "wall") and (want is None or t.piece == want) and (idx is None or t.idx == idx) \
                        and (owner is None or owner in t.owners):
                    got.append(i)
                    break
        if not got:
            raise PartdownError(tr("face '{0}.{1}({2})' doesn't exist or has gone", ref.label(), word, self.doc.src(node)))
        return Sel(self, [(got, got)])

    # ------------------------------------------------------------ edges
    def fn_edges(self, n):
        ef = self._need_body().edge_faces()
        filters, sels = [], []
        for a in n.args:
            if isinstance(a, Name) and a.id in ("vertical", "horizontal", "straight", "circular", "convex", "concave"):
                filters.append(a.id)
            else:
                v = self.ev(a)
                if not hasattr(v, "sel"):
                    raise PartdownError(tr("edges takes faces"))
                sels.append(v.sel())
        near = point(self.ev(n.kwargs["near"])) if "near" in n.kwargs else None
        if near is not None:
            sels = [Sel(self, [(p, p) for _, p in s.terms]) for s in sels]
        out = []
        for e, fs in ef.values():
            if e.Length < 1e-7 or (len(fs) == 1 and _is_seam(e, self.body.faces[fs[0]])):
                continue
            if len(sels) >= 2:
                a, b = sels[0].faces, [i for s in sels[1:] for i in s.faces]
                if not any(x in a and y in b and x != y for x in fs for y in fs):
                    continue
            elif sels:
                if not any(x in sels[0].faces for x in fs):
                    continue
            if all(self._edge_is(e, fs, w) for w in filters):
                out.append(e)
        if near is not None and out:
            v = Part.Vertex(near)
            on = [e for e in out if e.distToShape(v)[0] < 1e-3]
            out = on[:1] or [min(out, key=lambda e: (s2.mid(e) - near).Length)]
        if not out:
            raise PartdownError(tr("no edge matches"))
        return Edges(out)

    def _edge_is(self, e, fs, w):
        if w == "circular":
            return isinstance(e.Curve, Part.Circle)
        if w in ("straight", "vertical", "horizontal"):
            if not isinstance(e.Curve, (Part.Line, Part.LineSegment)):
                return False if w != "horizontal" else \
                    isinstance(e.Curve, Part.Circle) and abs(abs(e.Curve.Axis.z) - 1) < 1e-6
            t = e.tangentAt(e.ParameterRange[0])
            return w == "straight" or (abs(t.z) > 1 - 1e-6 if w == "vertical" else abs(t.z) < 1e-6)
        if len(fs) < 2:
            return False
        c = self.convexity(e, fs)
        return c > 0 if w == "convex" else c < 0

    def convexity(self, e, fs):
        """1 for an outside corner, -1 for an inside one, 0 for a smooth edge."""
        m = s2.mid(e)
        fa, fb = self.body.faces[fs[0]], self.body.faces[fs[1]]
        try:
            na = fa.normalAt(*fa.Surface.parameter(m))
            nb = fb.normalAt(*fb.Surface.parameter(m))
        except Exception:
            return 0
        if na.cross(nb).Length < 1e-3:
            return 0
        step = min(0.01, e.Length / 100)
        return -1 if self.body.shape.isInside(m + (nb - na) * step, 1e-7, False) else 1

    def _need_body(self):
        if self.body is None:
            raise PartdownError(tr("there is no material yet at this point of the file"))
        return self.body

    # ------------------------------------------------------------ features
    def do_feature(self, s):
        c = s.expr
        name = c.func.id if isinstance(c.func, Name) else ""
        fn = getattr(self, "ft_" + name, None)
        if fn is None:
            raise Unsupported(tr("the '{0}' function is not supported yet", name))
        key = self._signature(s)
        hit = self.cache.get(key) if key else None
        if hit is not None:
            self.cache.move_to_end(key)
            self.body, rec, msgs = hit
            self.records[s.name] = rec
            for level, text in msgs:
                self._msg(level, text)
        else:
            before = len(self.res.messages)
            self.records[s.name] = Record(s.name)
            old = self.body
            try:
                fn(s.name, c)
                self._verify(old)
                self._unread(s.expr)
            except Exception:
                self.body = old
                del self.records[s.name]
                raise
            if key:
                msgs = [(m.level, m.text) for m in self.res.messages[before:]]
                self.cache[key] = (self.body, self.records[s.name], msgs)
                while len(self.cache) > self.CACHE_SIZE:
                    self.cache.popitem(last=False)
        self.sig = key or f"{self.sig}|{id(self)}{s.name}"
        self.res.steps.append((s.name, self.body))

    def _signature(self, s):
        """Text and values that this feature depends on, chained with what is before it."""
        import hashlib
        h = hashlib.sha1()
        h.update(self.sig.encode())
        seen = set()

        def add(node):
            h.update(self.doc.src(node).encode())
            for x in walk(node):
                if isinstance(x, Name) and x.id not in seen:
                    seen.add(x.id)
                    if x.id in self.sketches:
                        st = self.doc.find(x.id, ("sketch",))
                        sk = self.sketches[x.id]
                        h.update(repr((sk.placement.toMatrix().A, sk.face)).encode())
                        h.update(repr(sorted(sk.guesses.values())).encode())
                        for it in st.items:
                            if it.expr is not None:
                                h.update(it.name.encode())
                                add(it.expr)
                    else:
                        v = self.vars.get(x.id)
                        if isinstance(v, (Q, list)):
                            h.update(repr(v).encode())
                        elif isinstance(v, Formula):
                            h.update(self.doc.src(v.body).encode())
                            add(v.body)
                        elif isinstance(v, UsedPart):
                            h.update(v.key.encode())
                if isinstance(x, Call) and x.name == "import":
                    for a in list(x.args) + list(x.kwargs.values()):
                        h.update(_file_stamp(self.folder, a).encode())
                for k in ("import",):
                    if isinstance(x, Call) and k in x.kwargs:
                        h.update(_file_stamp(self.folder, x.kwargs[k]).encode())
        h.update(s.name.encode())
        add(s.expr)
        return h.hexdigest()

    def _verify(self, old):
        b = self.body
        if b is None or b is old:
            return
        if len(b.faces) < 400 and not b.shape.isValid():      # the check is slow on gears
            fixed = b.shape.copy()
            fixed.fix(1e-6, 1e-6, 1e-3)
            if fixed.isValid() and len(fixed.Faces) == len(b.faces):
                self.body = Body(fixed, b.tags)
            else:
                self._msg("warning", tr("the solid may be faulty after this line; check the shape"))

    def add(self, name, tool, record=True):
        old = self.body
        new = g.fuse(old, tool)
        if old is not None and new.volume < old.volume + 1e-7:
            raise PartdownError(tr("the added material is entirely inside the solid"))
        self.body = new
        if record:
            self.records[name].ops.append(("add", [tool]))

    def remove(self, name, tools, record=True, check=True):
        old = self._need_body()
        new = g.cut(old, tools)
        if check and new.volume > old.volume - 1e-7:
            raise PartdownError(tr("the cut doesn't meet any material"))
        self.body = new
        if record:
            self.records[name].ops.append(("cut", list(tools)))

    def _sketch(self, n, i=0):
        v = self.ev(n.args[i]) if len(n.args) > i else None
        if not isinstance(v, SketchValue):
            if isinstance(v, Word):
                raise PartdownError(tr("sketch '{0}' doesn't exist above this line", v))
            raise PartdownError(tr("a sketch is expected"))
        return v

    def prism(self, name, sk, z0, z1, cut=False, draft=0.0, upright=()):
        """Solid between two heights over a sketch, in the part's axes."""
        lo, hi = min(z0, z1), max(z0, z1)
        if hi - lo < 1e-9:
            raise PartdownError(tr("the height is zero"))
        area = sk.area
        m = sk.placement.toMatrix()
        flip = z1 < z0
        role0, role1 = ("start", "end")
        solids, tags = [], []
        side = "wall" if cut else "side"
        names = EdgeTable(area)
        h = hi - lo
        for f in area.faces:
            if draft:
                solid = _drafted(f, h, draft, flip, upright, names)
            else:
                solid = f.extrude(V(0, 0, h))
            solids.append(solid)
        out = []
        for solid in solids:
            solid.translate(V(0, 0, lo))
            for fc in solid.Faces:
                nrm = g.face_normal(fc)
                b = fc.BoundBox
                if nrm is not None and abs(nrm.z) > 1 - 1e-9 and b.ZLength < 1e-6:
                    at_far = abs(b.ZMin - z1) < 1e-6
                    role = role1 if at_far else role0
                    if cut:
                        role = "floor" if at_far else "start"
                    out.append({Tag(name, role)})
                else:
                    near_z = lo if not (draft and flip) else hi
                    out.append(_side_tags(name, side, fc, names, near_z))
        shape = solids[0] if len(solids) == 1 else Part.makeCompound(solids)
        shape = shape.transformed(m, copy=True)
        return Body(shape, out)

    def _reach(self):
        b = self.body.shape.BoundBox if self.body else None
        return (b.DiagonalLength + max(abs(x) for x in (b.XMin, b.XMax, b.YMin, b.YMax, b.ZMin, b.ZMax)) * 2 + 10) if b else 1000

    def _to_height(self, n, sk, down):
        """Distance along the sketch's normal to the plane named by ``to:``. Second value: a face to stop on."""
        v = self.ev(n.kwargs["to"])
        z = sk.placement.Rotation.multVec(V(0, 0, 1)) * (-1 if down else 1)
        if isinstance(v, (Word, Plane)):
            p = self.plane_of(v)
            nn = p.Rotation.multVec(V(0, 0, 1))
            if abs(nn.dot(z)) > 1 - 1e-9:
                return (p.Base - sk.placement.Base).dot(z), None
            return None, [Part.makePlane(1, 1)]
        faces = [self.body.faces[i] for i in v.sel().faces]
        if len(faces) == 1:
            nn = g.face_normal(faces[0])
            if nn is not None and abs(nn.dot(z)) > 1 - 1e-9:
                return (faces[0].Surface.Position - sk.placement.Base).dot(z), None
        return None, faces

    def ft_extrude(self, name, n):
        sk = self._sketch(n)
        down = bool(self.kw(n, "down", False))
        both = bool(self.kw(n, "both", False))
        start = self.kw(n, "from", 0.0, as_len)
        s = -1 if down else 1
        if "wrap" in n.kwargs:
            from .wrap import wrapped
            self.add(name, wrapped(self, name, sk, self.arg(n, 1, "height", as_len), n, cut=False))
            return
        draft = self.kw(n, "draft", 0.0, as_deg)
        upright = self._upright(n)
        if "to" in n.kwargs:
            h, faces = self._to_height(n, sk, down)
            if h is not None:
                if h <= 1e-9:
                    raise PartdownError(tr("'to:' names a face that is behind the sketch"))
                self.add(name, self.prism(name, sk, 0, s * h, draft=draft, upright=upright))
                return
            tool = self.prism(name, sk, 0, s * self._reach())
            # keep the piece that starts on the sketch and stops at the solid
            rest = tool.shape.cut(self.body.shape)
            base = sk.placement.multVec(s2.up(sk.area.faces[0]).CenterOfMass)
            inner = g.inner_point(sk.area.faces[0])
            base = sk.placement.multVec(V(inner.x, inner.y, s * 1e-3))
            v = Part.Vertex(base)
            keep = [x for x in rest.Solids if x.distToShape(v)[0] < 1e-3]
            if not keep:
                raise PartdownError(tr("'to:': the extrusion doesn't meet these faces"))
            shape = keep[0]
            self.add(name, g.carry(shape, [tool, self.body]))
            return
        h = self.arg(n, 1, "height", as_len)
        if h < 0:
            raise PartdownError(tr("the height is negative; write 'down: true' to go the other way"))
        if both:
            self.add(name, self.prism(name, sk, -h / 2, h / 2))
        else:
            self.add(name, self.prism(name, sk, s * start, s * (start + h), draft=draft, upright=upright))

    def _upright(self, n):
        if "upright" not in n.kwargs:
            return ()
        node = n.kwargs["upright"]
        items = node.items if isinstance(node, ListLit) else [node]
        return [_piece_query(x, self) for x in items]

    def ft_cut(self, name, n):
        out = bool(self.kw(n, "outside", False))
        if "above" in n.kwargs or "below" in n.kwargs:
            above = "above" in n.kwargs
            pl = self.plane_of(self.ev(n.kwargs["above" if above else "below"]))
            r = self._reach() * 2
            box = Part.makeBox(2 * r, 2 * r, r, V(-r, -r, 0 if above else -r))
            c = pl.inverse().multVec(self.body.shape.BoundBox.Center)
            box.translate(V(c.x, c.y, 0))
            box = box.transformed(pl.toMatrix(), copy=True)
            self.remove(name, [Body.named(box, lambda f: {Tag(name, "floor")})])
            return
        if "where" in n.kwargs:
            raise Unsupported(tr("lattices and textures from a formula ('where:') are not supported"))
        if "surface" in n.kwargs:
            from .surfaces import half_space
            self.remove(name, [half_space(self, name, n)])
            return
        for key in ("axis", "loft", "along", "skin", "sew", "import"):
            if key in n.kwargs:
                tool = getattr(self, "_cut_" + key)(name, n)
                break
        else:
            tool = None
        if tool is not None:
            if out:
                self.body = g.carry(g.clean(self._need_body().shape.common(tool.shape)), [self.body, tool])
                self.records[name].copyable = False
            else:
                self.remove(name, [tool])
            return
        sk = self._sketch(n)
        if "wrap" in n.kwargs:
            from .wrap import wrapped
            self.remove(name, [wrapped(self, name, sk, self.kw(n, "depth", None, as_len), n, cut=True)])
            self.records[name].copyable = False
            return
        depth = self.kw(n, "depth", None, as_len)
        start = self.kw(n, "from", 0.0, as_len)
        s = -1
        draft = self.kw(n, "draft", 0.0, as_deg)
        up = self._upright(n)
        self._need_body()
        if "to" in n.kwargs:
            h, _ = self._to_height(n, sk, True)
            if h is None or h <= 0:
                raise PartdownError(tr("'to:' must name a flat, parallel face in front of the cut"))
            tool = self.prism(name, sk, 0, s * h, cut=True, draft=draft, upright=up)
        elif self.kw(n, "both", False):
            if depth is None:
                raise PartdownError(tr("'both:' needs 'depth:'"))
            tool = self.prism(name, sk, -depth / 2, depth / 2, cut=True)
        elif depth is not None:
            if depth <= 0:
                raise PartdownError(tr("the depth must be positive"))
            tool = self.prism(name, sk, s * start, s * (start + depth), cut=True, draft=draft, upright=up)
        else:
            r = self._reach()
            tool = self.prism(name, sk, 0 if sk.face is not None else r, -r, cut=True, draft=draft, upright=up)
        if out:
            r = self._reach()
            hs = self.body.shape.common(tool.shape)
            if depth is not None:
                rest = self.body.shape.cut(self._slab(sk, s * start, s * (start + depth)))
                hs = hs.fuse(rest)
            self.body = g.carry(g.clean(hs), [self.body, tool])
            return
        self.remove(name, [tool])

    def _slab(self, sk, z0, z1):
        r = self._reach()
        lo, hi = min(z0, z1), max(z0, z1)
        b = Part.makeBox(4 * r, 4 * r, hi - lo, V(-2 * r, -2 * r, lo))
        return b.transformed(sk.placement.toMatrix(), copy=True)

    # -- revolve
    def turned(self, name, sk, n, cut=False):
        ax = self.kw(n, "axis")
        if ax not in ("x", "y"):
            raise PartdownError(tr("'axis:' is x or y"))
        at = self.kw(n, "at", 0.0, as_len)
        ang = self.kw(n, "angle", 360.0, as_deg)
        area = sk.area
        base = V(at, 0, 0) if ax == "y" else V(0, at, 0)
        d = AXES[ax]
        b = area.compound.BoundBox
        lo, hi = (b.XMin - at, b.XMax - at) if ax == "y" else (b.YMin - at, b.YMax - at)
        if lo < -1e-5 and hi > 1e-5:
            raise PartdownError(tr("the profile crosses the axis of revolution"))
        full = abs(abs(ang) - 360) < 1e-9
        solids, tags = [], []
        side = "wall" if cut else "side"
        names = EdgeTable(area).items
        for f in area.faces:
            sol = f.revolve(base, d, ang)
            if sol.ShapeType != "Solid":
                sol = sol.Solids[0]
            if sol.Volume < 0:
                sol.reverse()
            for fc in sol.Faces:
                nrm = g.face_normal(fc)
                role = None
                if not full:
                    if nrm is not None and fc.CenterOfMass.sub(f.CenterOfMass).Length < 1e-6:
                        role = "start"
                    else:
                        fe = f.rotated(base, d, ang) if hasattr(f, "rotated") else f
                        if nrm is not None and fc.CenterOfMass.sub(fe.CenterOfMass).Length < 1e-6:
                            role = "end"
                if role:
                    tags.append({Tag(name, role)})
                    continue
                t = set()
                bb = fc.BoundBox
                for m, pcs in names:
                    if bb.XMin - 1e-3 <= m.x <= bb.XMax + 1e-3 and bb.YMin - 1e-3 <= m.y <= bb.YMax + 1e-3 \
                            and bb.ZMin - 1e-3 <= 0 <= bb.ZMax + 1e-3 and fc.distToShape(Part.Vertex(m))[0] < 1e-5:
                        t |= {Tag(name, side, p.name, p.idx, p.owners) for p in pcs}
                tags.append(t or {Tag(name, side)})
            solids.append(sol)
        shape = solids[0] if len(solids) == 1 else Part.makeCompound(solids)
        return Body(shape.transformed(sk.placement.toMatrix(), copy=True), tags)

    def ft_revolve(self, name, n):
        self.add(name, self.turned(name, self._sketch(n), n))

    def _cut_axis(self, name, n):
        return self.turned(name, self._sketch(n), n, cut=True)

    # -- holes
    def ft_hole(self, name, n):
        self._need_body()
        v = self.ev(n.args[0])
        on_face = hasattr(v, "sel")
        pl = self.face_frame(v)[0] if on_face else self.plane_of(v)
        at = self.kw(n, "at")
        if at is None:
            raise PartdownError(tr("hole: 'at:' is needed"))
        pts = self.many_on_plane(at, pl)
        thread = self.kw(n, "thread")
        if thread:
            d, info = tap_drill(thread)
            if d is None:
                raise PartdownError(tr("unknown thread '{0}'; give the drill diameter with 'd:'", thread))
        elif "d" in n.kwargs or "r" in n.kwargs:
            d, info = self._diameter(n), None
        else:
            raise PartdownError(tr("hole: 'd:' or 'thread:' is needed"))
        depth = self.kw(n, "depth", None, as_len)
        reach = self._reach()
        top = 0.0 if on_face else reach
        h = depth if depth is not None else reach
        if h <= 0:
            raise PartdownError(tr("the depth must be positive"))
        draft = self.kw(n, "draft", 0.0, as_deg)
        cb_d = self.kw(n, "counterbore_d", None, as_len)
        cb_h = self.kw(n, "counterbore_depth", None, as_len)
        cs_d = self.kw(n, "countersink_d", None, as_len)
        cs_a = self.kw(n, "countersink_angle", 90.0, as_deg)
        tip = self.kw(n, "point", None, as_deg)
        r = d / 2
        # half section in (radius, depth), then a full turn
        prof = [(0, top)]
        roles = []

        def to(pt, role):
            if abs(pt[0] - prof[-1][0]) + abs(pt[1] - prof[-1][1]) > 1e-9:
                prof.append(pt)
                roles.append(role)
        if cb_d is not None:
            if cb_h is None:
                raise PartdownError(tr("'counterbore_depth:' is missing"))
            to((cb_d / 2, top), "start")
            to((cb_d / 2, -cb_h), "counterbore_wall")
            to((r, -cb_h), "counterbore_floor")
        elif cs_d is not None:
            k = (cs_d / 2 - r) / math.tan(math.radians(cs_a / 2))
            if top > 0:
                to((cs_d / 2, top), "start")
            to((cs_d / 2, 0), "counterbore_wall" if top > 0 else "start")
            to((r, -k), "countersink")
        else:
            to((r + (h * math.tan(math.radians(draft)) if draft else 0), top if not draft else 0), "start")
        to((r, -h), "wall")
        if tip is not None and depth is not None:
            to((0, -h - r / math.tan(math.radians(tip / 2))), "floor")
        else:
            to((0, -h), "floor")
        vs = [V(x, 0, z) for x, z in prof] + [V(0, 0, top)]
        face = Part.Face(Part.makePolygon(vs))
        proto = face.revolve(V(0, 0, 0), V(0, 0, 1), 360)
        proto = proto if proto.ShapeType == "Solid" else proto.Solids[0]
        if proto.Volume < 0:
            proto.reverse()
        role_of = []
        mids = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, ro) for a, b, ro in zip(prof, prof[1:], roles)]
        for f in proto.Faces:
            best = min(mids, key=lambda m: f.distToShape(Part.Vertex(V(m[0], 0, m[1])))[0])
            role_of.append(best[2])
        tools = []
        z = pl.Rotation.multVec(V(0, 0, 1))
        rec = self.records[name]
        for i, p in enumerate(pts):
            m = pl.multiply(FreeCAD.Placement(V(p.x, p.y, 0), FreeCAD.Rotation())).toMatrix()
            sh = proto.transformed(m, copy=True)
            tools.append(Body(sh, [{Tag(name, ro, inst=i)} for ro in role_of]))
            rec.axes.append((pl.multVec(p), z))
        self.remove(name, tools)
        self.res.holes.append({"name": name, "thread": thread, "d": d, "count": len(pts), "depth": depth})

    # -- fillet, chamfer, shell
    def _edge_list(self, v):
        if isinstance(v, Edges):
            return v.edges
        if hasattr(v, "sel"):
            raise PartdownError(tr("edges are expected: edges(face, face)"))
        raise PartdownError(tr("edges are expected"))

    def ft_fillet(self, name, n):
        if "between" in n.kwargs:
            from .surfaces import fillet_between
            fillet_between(self, name, n)
            return
        edges = self._edge_list(self.ev(n.args[0]))
        r = self.arg(n, 1, "r")
        if isinstance(r, list):
            if len(r) != 2 or len(edges) != 1:
                raise Unsupported(tr("variable fillet: only two radii on one edge are supported"))
            r1, r2 = [as_len(x) for x in r]
            ps = points(self.kw(n, "at")) if "at" in n.kwargs else None
            e = edges[0]
            if ps and (e.valueAt(e.FirstParameter) - ps[0]).Length > (e.valueAt(e.LastParameter) - ps[0]).Length:
                r1, r2 = r2, r1
            args = (r1, r2)
        else:
            args = (as_len(r, tr("radius")),)
        self.rounded(name, "fillet", args, edges)

    def ft_chamfer(self, name, n):
        edges = self._edge_list(self.ev(n.args[0]))
        c = self.arg(n, 1, "size")
        along = None
        if isinstance(c, list):
            args = tuple(as_len(x) for x in c)
        else:
            args = (as_len(c, tr("chamfer")),)
            if "angle" in n.kwargs:
                args = (args[0], args[0] * math.tan(self.kw(n, "angle", conv=lambda v, w: math.radians(as_deg(v, w)))))
        if len(args) == 2 and "along" in n.kwargs:
            along = self.ev(n.kwargs["along"]).sel().faces
            # the kernel measures the first size on the first face of each edge
            first = self.body.edge_faces()
            wrong = [e for e in edges if first[e.hashCode()][1][0] not in along]
            if wrong and len(wrong) == len(edges):
                args = args[::-1]
            elif wrong:
                raise Unsupported(tr("uneven chamfer: put these edges on two separate lines"))
        self.rounded(name, "chamfer", args, edges)

    def rounded(self, name, kind, args, edges, record=True, path=()):
        if any(a <= 0 for a in args):
            raise PartdownError(tr("the size must be positive"))
        old = self._need_body()
        known = old.edge_faces()
        edges = [known[e.hashCode()][0] if e.hashCode() in known else e for e in edges]
        mids = [s2.mid(e) for e in edges]
        try:
            f = old.shape.makeFillet if kind == "fillet" else old.shape.makeChamfer
            s = f(*args, edges)
        except Exception:
            s = None
        word = tr("fillet") if kind == "fillet" else tr("chamfer")
        if s is None or s.isNull() or not s.Solids or not s.isValid():
            hint = self._largest(kind, args, edges)
            raise PartdownError(tr("the {0} of {1:g} mm doesn't fit here", word, args[0]) +
                                (tr("; {0:g} mm would", hint) if hint else ""))
        self.body = g.carry(g.clean(s), [old], Tag(name, "face", path=path))
        if record:
            self.records[name].ops.append((kind, args, mids))

    def _largest(self, kind, args, edges):
        f = getattr(self.body.shape, "makeFillet" if kind == "fillet" else "makeChamfer")
        for k in (0.75, 0.5, 0.25, 0.1):
            try:
                s = f(*[a * k for a in args], edges)
                if s.Solids and s.isValid():
                    return round(args[0] * k, 3)
            except Exception:
                pass
        return None

    def ft_shell(self, name, n):
        old = self._need_body()
        wall = self.kw(n, "wall", None, as_len)
        if wall is None:
            wall = self.arg(n, 0, None, as_len)
        open_ = self.ev(n.kwargs["open"]).sel().faces if "open" in n.kwargs else []
        side = 0 if self.kw(n, "inside") == "round" else 2
        if not open_:
            inner = old.shape.makeOffsetShape(-wall, 1e-3, join=2)
            shape = old.shape.cut(inner.Solids or Part.makeSolid(inner))
        else:
            try:
                shape = old.shape.makeThickness([old.faces[i] for i in open_], -wall, 1e-3, False, False, 0, side)
                ok = shape.isValid() and 0 < shape.Volume < old.volume
            except Exception:
                ok = False
            if not ok and side == 2:
                shape = old.shape.makeThickness([old.faces[i] for i in open_], -wall, 1e-3, False, False, 0, 0)
        normals = [g.face_normal(old.faces[i]) for i in open_]
        new = g.carry(g.clean(shape), [old], Tag(name, "wall"))
        tags = []
        for f, t in zip(new.faces, new.tags):
            if any(x.feat == name for x in t):
                nn = g.face_normal(f)
                if nn is not None and any(k is not None and k.dot(nn) > 1 - 1e-6 for k in normals):
                    t = {Tag(name, "floor")}
            tags.append(t)
        self.body = Body(new.shape, tags)
        self.records[name].copyable = False
        if "except" in n.kwargs:
            node = n.kwargs["except"]
            pairs = node.items if isinstance(node, ListLit) else []
            if len(pairs) == 2 and not isinstance(pairs[0], ListLit):
                pairs = [node]
            for p in pairs:
                self._thicken_wall(name, old, self.ev(p.items[0]), self.ev(p.items[1]), wall)

    def _thicken_wall(self, name, old, outer, size, wall):
        # inner faces that look at the outer ones, one wall away
        move = {}
        d = as_len(size) - wall
        for i in outer.sel().faces:
            fo = self.body.faces[i]
            for j, t in enumerate(self.body.tags):
                if any(x.feat == name for x in t):
                    fi = self.body.faces[j]
                    if fi.distToShape(fo)[0] > wall * 0.999 and _facing(fo, fi, wall):
                        move[fi] = d
        if not move:
            raise PartdownError(tr("'except:': no inner wall behind these faces"))
        s = self.body.shape.offsetFaces(move)
        self.body = g.carry(g.clean(s), [self.body], Tag(name, "wall"))

    # -- copies
    def ft_repeat(self, name, n):
        v = self.ev(n.args[0])
        if "at" in n.kwargs:
            ps = points(self.kw(n, "at"))
            ms = [g.translation(p - ps[0]) for p in ps[1:]]
        else:
            by = point(self.kw(n, "by"))
            k = self.kw(n, "count", None, as_int)
            if k is None:
                raise PartdownError(tr("repeat: 'count:' is needed"))
            ms = [g.translation(by * i) for i in range(1, k)]
        self.copies(name, v, ms)

    def fn_repeat(self, n):
        v = self.ev(n.args[0])
        if isinstance(v, FrameValue):
            ms = self._frame_steps(n)
            return FrameValue([FreeCAD.Placement(m.multiply(p.toMatrix())) for m in ms for p in v])
        return super().fn_repeat(n)

    def _frame_steps(self, n):
        if "at" in n.kwargs:
            ps = points(self.kw(n, "at"))
            return [g.translation(p - ps[0]) for p in ps]
        by = point(self.kw(n, "by"))
        return [g.translation(by * i) for i in range(self.kw(n, "count", None, as_int))]

    def _spins(self, n):
        k = self.kw(n, "count", None, as_int)
        step = self.kw(n, "step", 360 / k, as_deg)
        about = self.kw(n, "about", Word("z"))
        if about not in AXES:
            raise PartdownError(tr("spin: 'about:' is x, y or z"))
        return [g.rotation_about(AXES[about], i * step) for i in range(k)]

    def fn_spin(self, n):
        v = self.ev(n.args[0])
        if isinstance(v, FrameValue):
            return FrameValue([FreeCAD.Placement(m.multiply(p.toMatrix())) for m in self._spins(n) for p in v])
        return super().fn_spin(n)

    def ft_spin(self, name, n):
        self.copies(name, self.ev(n.args[0]), self._spins(n)[1:])

    def ft_mirror(self, name, n):
        pl = self.plane_of(self.ev(n.kwargs["across"])) if "across" in n.kwargs else None
        if pl is None:
            raise PartdownError(tr("mirror: 'across:' is needed"))
        m = pl.toMatrix().multiply(g.mirror_matrix("z")).multiply(pl.inverse().toMatrix())
        self.copies(name, self.ev(n.args[0]), [m], numbered=False)

    def copies(self, name, v, ms, numbered=True):
        if not hasattr(v, "refs"):
            raise PartdownError(tr("lines already built are expected, such as groove + hole"))
        rec = self.records[name]
        rec.copies = ms
        for r in v.refs():
            src = self.records.get(r.chain[0][0])
            if src is None or not src.copyable:
                raise PartdownError(tr("'{0}' can't be copied", r.label()))
            rec.ops += src.done or src.ops
            rec.axes += self.axes_of(r)
        ops = rec.ops
        rec.ops = []
        done = []
        for kind in ops:
            if kind[0] in ("add", "cut"):
                tools = [t.transformed(m, (name, i if numbered else None)) for i, m in enumerate(ms) for t in kind[1]]
                if kind[0] == "add":
                    for t in tools:
                        self.body = g.fuse(self.body, t)
                else:
                    self.remove(name, tools, record=False)
                done.append((kind[0], tools))
            else:
                pts = [m.multVec(p) for m in ms for p in kind[2]]
                edges = self._edges_at(pts)
                self.rounded(name, kind[0], kind[1], edges, record=False)
                done.append((kind[0], kind[1], pts))
        # its own copies may be copied again: keep what was really added
        rec.done = done


    def _edges_at(self, pts):
        out = []
        for p in pts:
            v = Part.Vertex(p)
            for e, _ in self.body.edge_faces().values():
                b = e.BoundBox
                if b.XMin - .01 <= p.x <= b.XMax + .01 and b.YMin - .01 <= p.y <= b.YMax + .01 and \
                        b.ZMin - .01 <= p.z <= b.ZMax + .01 and e.distToShape(v)[0] < 1e-3:
                    if not any(e.isSame(x) for x in out):
                        out.append(e)
                    break
        if not out:
            raise PartdownError(tr("the edges of the copies could not be found"))
        return out

    # -- the rest of the language, in its own modules
    def _more(module, fn):
        def run(self, name, n):
            import importlib
            m = importlib.import_module(f".{module}", __package__)
            return getattr(m, fn)(self, name, n)
        return run

    ft_thread = _more("sweeps", "thread")
    ft_loft = _more("sweeps", "loft")
    ft_tube = _more("sweeps", "tube")
    ft_sweep = _more("sweeps", "sweep")
    _cut_loft = _more("sweeps", "cut_loft")
    _cut_along = _more("sweeps", "cut_along")
    ft_rib = _more("surfaces", "rib")
    ft_lip = _more("surfaces", "lip")
    ft_split = _more("surfaces", "split")
    ft_offset = _more("surfaces", "offset")
    ft_move = _more("surfaces", "move")
    ft_delete = _more("surfaces", "delete")
    ft_draft = _more("surfaces", "draft")
    ft_fill = _more("surfaces", "fill")
    ft_thicken = _more("surfaces", "thicken")
    ft_flange = _more("surfaces", "flange")
    ft_skin = _more("surfaces", "skin")
    ft_sew = _more("surfaces", "sew")
    _cut_skin = _more("surfaces", "cut_skin")
    _cut_sew = _more("surfaces", "cut_sew")
    ft_import = _more("imports3d", "import_")
    _cut_import = _more("imports3d", "cut_import")

    def ft_sculpt(self, name, n):
        raise Unsupported(tr("'sculpt' (organic shapes) is not supported; the line is kept as it is"))


class UsedPart:
    """Another part's sizes: post.pin_d."""

    def __init__(self, result, file):
        self.result, self.file = result, file
        self.key = file + repr([(k, p.value.v) for k, p in result.params.items()])

    def get_attr(self, word):
        if word in self.result.values:
            return self.result.values[word]
        if word in self.result.frames:
            return self.result.frames[word]
        raise PartdownError(tr("'{0}' doesn't exist in {1}", word, self.file))


class Track:
    def __init__(self, sketch):
        self.sketch = sketch


# ---------------------------------------------------------------- helpers
def _chain_match(chain, t):
    full = t.path + ((t.feat, t.inst),)
    if len(chain) > len(full):
        return False
    for (n, i), (tn, ti) in zip(chain, full):
        if n != tn or (i is not None and i != ti):
            return False
    # a feature alone does not mean the faces of its copies, whose chain starts with the copy's name
    return True


def _piece_query(node, ev):
    """left | edge[2] | outline.left | outline.edge[2] -> (piece, index, shape)"""
    idx = None
    if isinstance(node, Index):
        idx = as_int(ev.ev(node.index))
        node = node.obj
    if isinstance(node, Attr):
        o = node.obj
        while isinstance(o, (Attr, Index)):
            o = o.obj
        return node.id, idx, o.id if isinstance(o, Name) else None
    if isinstance(node, Name):
        known = {"left", "right", "top", "bottom", "corner", "rim", "edge", "seg", "start_cap", "end_cap", "inner",
                 "outer"}
        if node.id in known:
            return node.id, idx, None
        return None, idx, node.id
    raise PartdownError(tr("side name not understood"))


def _dir(m, d):
    return m.multVec(d) - m.multVec(V(0, 0, 0))


class EdgeTable:
    """Finds the sketch piece whose edge has a given middle."""

    def __init__(self, area):
        self.items = [(s2.mid(e), pcs) for e, pcs in area.edge_names()]
        self.grid = {}
        for m, pcs in self.items:
            self.grid[(round(m.x * 1e4), round(m.y * 1e4))] = pcs

    def at(self, p):
        kx, ky = round(p.x * 1e4), round(p.y * 1e4)
        for dx in (0, -1, 1):
            for dy in (0, -1, 1):
                pcs = self.grid.get((kx + dx, ky + dy))
                if pcs:
                    return pcs
        return []


def _side_tags(name, role, face, names, z):
    """Tags of a wall, from the sketch edge that it stands on."""
    for e in face.Edges:
        m = s2.mid(e)
        if abs(m.z - z) > 1e-6 or e.BoundBox.ZLength > 1e-6:
            continue
        pcs = names.at(m)
        if pcs:
            return {Tag(name, role, p.name, p.idx, p.owners) for p in pcs}
    return {Tag(name, role)}


def _drafted(f, h, angle, flip, upright, names):
    """Extrusion of a face that narrows away from the sketch."""
    d = h * math.tan(math.radians(angle))
    if upright:
        if len(f.Wires) > 1:
            raise PartdownError(tr("'upright:' needs an outline without holes"))
        w1 = _offset_some(f, d, upright, names)
    else:
        small = f.makeOffset2D(-d, join=2)
        if not small.Faces:
            raise PartdownError(tr("the draft closes the outline before the requested height"))
        w1 = small.Faces[0]
    a, b = f, w1
    parts = []
    for wa in a.Wires:
        wb = min(b.Wires, key=lambda w: abs(w.BoundBox.DiagonalLength - wa.BoundBox.DiagonalLength) +
                 (w.BoundBox.Center - wa.BoundBox.Center).Length)
        wb = wb.copy()
        wa = wa.copy()
        if flip:
            wa.translate(V(0, 0, h))
        else:
            wb.translate(V(0, 0, h))
        parts.append(Part.makeLoft([wa, wb], True, True))
    parts.sort(key=lambda s: -abs(s.Volume))
    s = parts[0]
    for p in parts[1:]:
        s = s.cut(p)
    return s if s.ShapeType == "Solid" else s.Solids[0]


def _offset_some(f, d, upright, names):
    """Inward offset of the straight sides, except the upright ones."""
    edges = f.OuterWire.OrderedEdges
    if not all(isinstance(e.Curve, (Part.Line, Part.LineSegment)) for e in edges):
        raise PartdownError(tr("'upright:' needs an outline with straight sides"))
    lines = []
    for e in edges:
        m = s2.mid(e)
        pcs = names.at(m)
        keep = any((q[0] is None or q[0] == p.name) and (q[1] is None or q[1] == p.idx) for q in upright for p in pcs)
        t = e.tangentAt(e.FirstParameter)
        if e.Orientation == "Reversed":
            t = t * -1
        nrm = V(-t.y, t.x, 0)
        if not f.isInside(m + nrm * 1e-3, 1e-7, True):
            nrm = nrm * -1
        lines.append((m + nrm * (0 if keep else d), t))
    pts = []
    for i in range(len(lines)):
        (p, t), (q, u) = lines[i - 1], lines[i]
        det = t.x * -u.y + t.y * u.x
        if abs(det) < 1e-9:
            pts.append(q)
            continue
        w = q - p
        k = (w.x * -u.y + w.y * u.x) / det
        pts.append(p + t * k)
    return s2.up(Part.Face(Part.makePolygon(pts + [pts[0]])))


def _facing(a, b, d):
    na, nb = g.face_normal(a), g.face_normal(b)
    if na is None or nb is None:
        return abs(a.distToShape(b)[0] - d) < 1e-3
    return na.dot(nb) < -1 + 1e-6 and abs(abs((a.Surface.Position - b.Surface.Position).dot(na)) - d) < 1e-3


def _is_seam(e, face):
    try:
        return e.isSeam(face)
    except Exception:
        return False


def _file_stamp(folder, node):
    from .lang import Str
    if isinstance(node, Str):
        p = os.path.join(folder, node.value)
        if os.path.exists(p):
            st = os.stat(p)
            return f"{p}{st.st_mtime_ns}{st.st_size}"
    return ""


def build_text(text, overrides=None, loader=None, folder=""):
    from .lang import Document
    return Builder(Document(text), overrides, loader, folder).run()
