# SPDX-License-Identifier: LGPL-2.1-or-later
"""Values of expressions: numbers with units, points, lists, flat shapes, faces and frames."""
import math
import random

import FreeCAD

from . import shapes2d as s2
from .errors import PartdownError, Unsupported
from .geom import V
from .lang import (Attr, Bin, Call, Guess, Index, ListLit, MapLit, Name, Neg, Num, Range, Str)
from .units import ANGLE, GRAVITY, LENGTH, Q, UnitError, ZERO
from partdown.i18n import tr


class Word(str):
    """A bare word that is no name in the file: an option such as center, cw or sans."""


class Formula:
    def __init__(self, params, body, ev):
        self.params, self.body, self.scopes = params, body, list(ev.scopes)


class From:
    """from(face, distance, face, distance): a point on a face, by its distances to two others."""

    def __init__(self, args):
        self.args = args


class PathSeg(dict):
    pass


class Edges:
    def __init__(self, edges):
        self.edges = edges


def as_len(v, what=tr("length")):
    return Q.of(v).to(LENGTH, what)


def as_deg(v, what="angle"):
    return math.degrees(Q.of(v).to(ANGLE, what))


def as_num(v, what=tr("number")):
    return Q.of(v).to(ZERO, what)


def as_int(v, what=tr("whole number")):
    n = as_num(v, what)
    if abs(n - round(n)) > 1e-6:
        raise PartdownError(tr("{0}: a whole number is expected, got {1:g}", what, n))
    return int(round(n))


def is_point(v):
    return isinstance(v, list) and len(v) in (2, 3) and all(isinstance(x, Q) for x in v)


def point(v, what="point"):
    if not is_point(v):
        raise PartdownError(tr("{0}: a point [x, y] or [x, y, z] is expected", what))
    c = [as_len(x, what) for x in v]
    return V(*(c + [0] * (3 - len(c))))


def direction(v, what="direction"):
    if isinstance(v, Word) and v in ("x", "y", "z"):
        return V(*[1.0 if a == v else 0.0 for a in "xyz"])
    if not is_point(v):
        raise PartdownError(tr("{0}: a direction [x, y, z] is expected", what))
    c = [x.v for x in v]
    return V(*(c + [0] * (3 - len(c))))


def points(v, what="points"):
    """One point or a list of points."""
    if is_point(v):
        return [point(v, what)]
    if isinstance(v, list) and all(is_point(p) for p in v):
        return [point(p, what) for p in v]
    raise PartdownError(tr("{0}: a point or a list of points is expected", what))


_MATH1 = {"sin": math.sin, "cos": math.cos, "tan": math.tan}
_INV = {"asin": math.asin, "acos": math.acos, "atan": math.atan}


class Evaluator:
    """Evaluates expression nodes. ``lookup`` gives the names of the file."""

    SHAPES = {"rect", "circle", "slot", "polygon", "ngon", "path", "ellipse", "spline", "stroke", "gear", "text",
              "outline", "import"}

    def __init__(self, lookup):
        self.lookup = lookup
        self.scopes = []
        self.guesses = None       # node id -> value, while constraints are solved
        self.outline = None       # callable giving the face under the sketch
        self.warn = lambda msg: None
        self.load_outline = None  # callable for SVG and DXF files

    # ------------------------------------------------------------ core
    def ev(self, n):
        if isinstance(n, Num):
            return n.q
        if isinstance(n, Str):
            return n.value
        if isinstance(n, Name):
            for sc in reversed(self.scopes):
                if n.id in sc:
                    return sc[n.id]
            v = self.lookup(n.id)
            if v is not None:
                return v
            if n.id == "pi":
                return Q(math.pi)
            if n.id == "gravity":
                return GRAVITY
            if n.id == "absolute_zero":
                return Q(0, (0, 0, 0, 0, 1, 0))
            if n.id == "true":
                return True
            if n.id == "false":
                return False
            return Word(n.id)
        if isinstance(n, Neg):
            v = self.ev(n.a)
            if isinstance(v, list):
                return [-Q.of(x) for x in v]
            return -self._num(v)
        if isinstance(n, Guess):
            if self.guesses is not None:
                v = self.ev(n.a)
                return Q(self.guesses.setdefault(id(n), v.v), v.d)
            return self.ev(n.a)
        if isinstance(n, Bin):
            return self.binary(n)
        if isinstance(n, ListLit):
            return [self.ev(x) for x in n.items]
        if isinstance(n, MapLit):
            return n
        if isinstance(n, Range):
            return self.range(n)
        if isinstance(n, Index):
            return self.index(self.ev(n.obj), n)
        if isinstance(n, Attr):
            return self.attr(self.ev(n.obj), n)
        if isinstance(n, Call):
            return self.call(n)
        raise PartdownError(tr("expression not understood"))

    def range(self, n):
        a, b = self._num(self.ev(n.a)), self._num(self.ev(n.b))
        if a.d == ZERO and b.d != ZERO and isinstance(n.b, (Num, Neg)):
            num = n.b if isinstance(n.b, Num) else n.b.a
            if isinstance(num, Num) and num.unit:
                from .units import quantity
                a = quantity(a.v, num.unit)
        return a, b

    @staticmethod
    def _num(v):
        if isinstance(v, Q):
            return v
        if isinstance(v, Word):
            raise PartdownError(tr("'{0}' is not defined anywhere above this line", v))
        raise PartdownError(tr("a number is expected here"))

    def binary(self, n):
        a, b = self.ev(n.a), self.ev(n.b)
        op = n.op
        if isinstance(a, Q) and isinstance(b, Q):
            if op == "+":
                return a + b
            if op == "-":
                return a - b
            if op == "*":
                return a * b
            if op == "/":
                return a / b
            x, y = a.cmp_key(b, op)
            return {"<": x < y, ">": x > y, "<=": x <= y + 1e-9, ">=": x >= y - 1e-9,
                    "==": abs(x - y) < 1e-6 * max(1, abs(x)), "!=": abs(x - y) >= 1e-6 * max(1, abs(x))}[op]
        if isinstance(a, s2.Shape2D) and isinstance(b, s2.Shape2D):
            if op == "+":
                return a + b
            if op == "-":
                return a - b
            if op == "&":
                return a & b
        if hasattr(a, "joined") and hasattr(b, "joined") and op == "+":
            return a.joined(b)
        if is_point(a) and is_point(b) and op in "+-":
            return [x + y if op == "+" else x - y for x, y in zip(a, b)]
        if isinstance(a, list) and isinstance(b, list) and op == "+":
            return a + b
        if is_point(a) and isinstance(b, Q) and op in "*/":
            return [x * b if op == "*" else x / b for x in a]
        if is_point(b) and isinstance(a, Q) and op == "*":
            return [a * x for x in b]
        for v in (a, b):
            if isinstance(v, Word):
                raise PartdownError(tr("'{0}' is not defined anywhere above this line", v))
        raise PartdownError(tr("'{0}' doesn't apply to these values", op))

    def index(self, obj, n):
        if isinstance(obj, list) and not hasattr(obj, "get_index"):
            i = as_int(self.ev(n.index), tr("index"))
            if not 0 <= i < len(obj):
                raise PartdownError(tr("index {0} is outside the list, which has {1} values", i, len(obj)))
            return obj[i]
        if hasattr(obj, "get_index"):
            return obj.get_index(as_int(self.ev(n.index), tr("index")))
        raise PartdownError(tr("this value has no index"))

    def attr(self, obj, n):
        if hasattr(obj, "get_attr"):
            return obj.get_attr(n.id)
        if isinstance(obj, Word):
            raise PartdownError(tr("'{0}' is not defined anywhere above this line", obj))
        raise PartdownError(tr("'.{0}' doesn't exist on this value", n.id))

    def scoped(self, values, node, scopes=None):
        saved = self.scopes
        self.scopes = (saved if scopes is None else scopes) + [values]
        try:
            return self.ev(node)
        finally:
            self.scopes = saved

    # ------------------------------------------------------------ calls
    def call(self, n):
        f = n.func
        if isinstance(f, Attr):
            obj = self.ev(f.obj)
            if hasattr(obj, "call_method"):
                return obj.call_method(f.id, n, self)
            raise PartdownError(tr("'.{0}(…)' doesn't exist on this value", f.id))
        name = f.id
        for sc in reversed(self.scopes):
            if isinstance(sc.get(name), Formula):
                return self.apply(sc[name], n)
        v = self.lookup(name)
        if isinstance(v, Formula):
            return self.apply(v, n)
        m = getattr(self, "fn_" + name, None)
        if m is None:
            raise Unsupported(tr("the '{0}' function is not supported", name))
        return m(n)

    def apply(self, fm, n):
        if len(n.args) != len(fm.params):
            raise PartdownError(tr("this formula takes {0} value(s)", len(fm.params)))
        return self.scoped(dict(zip(fm.params, [self.ev(a) for a in n.args])), fm.body, fm.scopes)

    def kw(self, n, name, default=None, conv=None):
        if name not in n.kwargs:
            return default
        v = self.ev(n.kwargs[name])
        return conv(v, name) if conv else v

    def arg(self, n, i, name=None, conv=None, default=...):
        if i < len(n.args):
            v = self.ev(n.args[i])
        elif name and name in n.kwargs:
            v = self.ev(n.kwargs[name])
        elif default is not ...:
            return default
        else:
            raise PartdownError(tr("'{0}': a value is missing", n.name) + (f" ({name})" if name else ""))
        return conv(v, name or tr("value")) if conv else v

    # -- numbers
    def fn_min(self, n):
        return self._extreme(n, min)

    def fn_max(self, n):
        return self._extreme(n, max)

    def _extreme(self, n, f):
        vals = [self._num(self.ev(a)) for a in n.args]
        best = vals[0]
        for v in vals[1:]:
            x, y = best.cmp_key(v)
            if f(x, y) != x:
                best = v
        return best

    def fn_abs(self, n):
        q = self._num(self.arg(n, 0))
        return Q(abs(q.v), q.d)

    def fn_sqrt(self, n):
        q = self._num(self.arg(n, 0))
        if q.v < 0:
            raise PartdownError(tr("square root of a negative number"))
        if any(p % 2 for p in q.d):
            raise UnitError(tr("this unit has no square root"))
        return Q(math.sqrt(q.v), [p // 2 for p in q.d])

    def _trig(self, n):
        return Q(_MATH1[n.name](Q.of(self.arg(n, 0)).to(ANGLE, n.name)))

    fn_sin = fn_cos = fn_tan = _trig

    def _arc(self, n):
        v = as_num(self.arg(n, 0), n.name)
        if n.name != "atan" and abs(v) > 1 + 1e-12:
            raise PartdownError(tr("{0}: the value must be between -1 and 1", n.name))
        return Q(_INV[n.name](v if n.name == "atan" else max(-1, min(1, v))), ANGLE)

    fn_asin = fn_acos = fn_atan = _arc

    def fn_atan2(self, n):
        a, b = self._num(self.arg(n, 0)), self._num(self.arg(n, 1))
        x, y = a.cmp_key(b, "atan2")
        return Q(math.atan2(x, y), ANGLE)

    def fn_floor(self, n):
        return Q(math.floor(as_num(self.arg(n, 0)) + 1e-9))

    def fn_ceil(self, n):
        return Q(math.ceil(as_num(self.arg(n, 0)) - 1e-9))

    def fn_round(self, n):
        v = self.arg(n, 0)
        if isinstance(v, s2.Shape2D):
            return s2.round_(v, self.arg(n, 1, "r", as_len))
        return Q(math.floor(as_num(v) + 0.5))

    def fn_formula(self, n):
        ps = []
        for a in n.args:
            if not isinstance(a, Name):
                raise PartdownError(tr("formula: the first values are names"))
            ps.append(a.id)
        if "is" not in n.kwargs:
            raise PartdownError(tr("formula: 'is:' is missing"))
        return Formula(ps, n.kwargs["is"], self)

    # -- lists of points
    def fn_row(self, n):
        a, b = self.kw(n, "from"), self.kw(n, "to")
        k = self.kw(n, "count", None, as_int)
        if a is None or b is None or k is None:
            raise PartdownError(tr("row: 'from:', 'to:' and 'count:' are needed"))
        if k == 1:
            return [a]
        return [[x + (y - x) * (i / (k - 1)) for x, y in zip(a, b)] for i in range(k)]

    def fn_grid(self, n):
        c = self.kw(n, "center", [Q(0), Q(0)])
        nx, ny = [as_int(v) for v in self._pair(self.kw(n, "count"), "count")]
        sx, sy = [as_len(v) for v in self._pair(self.kw(n, "step"), "step")]
        cx, cy = as_len(c[0]), as_len(c[1])
        return [[Q(cx + (i - (nx - 1) / 2) * sx, LENGTH), Q(cy + (j - (ny - 1) / 2) * sy, LENGTH)]
                for j in range(ny) for i in range(nx)]

    @staticmethod
    def _pair(v, what):
        if isinstance(v, Q):
            return [v, v]
        if isinstance(v, list) and len(v) == 2:
            return v
        raise PartdownError(tr("'{0}:' takes two values", what))

    def _diameter(self, n, required=True):
        if "d" in n.kwargs:
            return self.kw(n, "d", conv=as_len)
        if "r" in n.kwargs:
            return 2 * self.kw(n, "r", conv=as_len)
        if required:
            raise PartdownError(tr("{0}: 'd:' or 'r:' is needed", n.name))
        return None

    def fn_ring(self, n):
        c = point(self.kw(n, "center", [Q(0), Q(0)]))
        r = self._diameter(n) / 2
        k = self.kw(n, "count", None, as_int)
        a0 = self.kw(n, "start", 0.0, as_deg)
        step = self.kw(n, "step", None, as_deg)
        if k is None:
            raise PartdownError(tr("ring: 'count:' is needed"))
        step = 360 / k if step is None else step
        out = []
        for i in range(k):
            a = math.radians(a0 + i * step)
            out.append([Q(c.x + r * math.cos(a), LENGTH), Q(c.y + r * math.sin(a), LENGTH)])
        return out

    def fn_mirrored(self, n):
        pts = self.arg(n, 0)
        across = self.kw(n, "across", Word("y"))
        if is_point(pts):
            pts = [pts]
        flips = {"y": [(1, 1), (-1, 1)], "x": [(1, 1), (1, -1)], "both": [(1, 1), (-1, 1), (1, -1), (-1, -1)],
                 "yz": [(1, 1, 1), (-1, 1, 1)], "xz": [(1, 1, 1), (1, -1, 1)], "xy": [(1, 1, 1), (1, 1, -1)]}.get(across)
        if flips is None:
            raise PartdownError(tr("mirrored: 'across:' is x, y, both, xy, xz or yz"))
        if len(flips[0]) == 3 and pts and is_point(pts[0]):   # completes a curve that ends on the plane
            back = [[p[k] * flips[1][k] for k in range(3)] for p in reversed(pts)]
            first = back[1:] if back and all(abs((a - b).v) < 1e-9 for a, b in zip(back[0], pts[-1])) else back
            return pts + first
        out = []
        for f in flips:
            for p in pts:
                q = [p[0] * f[0], p[1] * f[1]] + p[2:]
                if not any(all(abs((a - b).v) < 1e-9 for a, b in zip(q, o)) for o in out):
                    out.append(q)
        return out

    def fn_plot(self, n):
        if not n.args or not isinstance(n.args[0], Name):
            raise PartdownError(tr("plot: the first value is the variable's name"))
        a, b = self._num(self.kw(n, "from")), self._num(self.kw(n, "to"))
        k = self.kw(n, "count", None, as_int)
        out = []
        for i in range(k):
            t = a + (b - a) * (i / (k - 1) if k > 1 else 0)
            out.append(self.scoped({n.args[0].id: t}, n.kwargs["at"]))
        return out

    def fn_spread(self, n):
        s = self.arg(n, 0)
        step = self.kw(n, "step")
        margin = self.kw(n, "margin", 0.0, as_len)
        single = isinstance(step, Q)
        sx, sy = [as_len(v) for v in self._pair(step, "step")]
        stagger = bool(self.kw(n, "stagger", False))
        if stagger and single:
            sy = sx * math.sqrt(3) / 2
        b = s.compound.BoundBox
        c = self.kw(n, "center")
        c = point(c) if c is not None else V((b.XMin + b.XMax) / 2, (b.YMin + b.YMax) / 2)
        jitter = self.kw(n, "jitter", 0.0, as_len)
        rnd = random.Random(1)
        out = []
        import Part
        edges = [e for f in s.faces for e in f.Edges]
        nx, ny = int(b.XLength / sx) + 2, int(b.YLength / sy) + 2
        for j in range(-ny, ny + 1):
            for i in range(-nx, nx + 1):
                x = c.x + (i + (0.5 if stagger and j % 2 else 0)) * sx
                y = c.y + j * sy
                if jitter:
                    a, r = rnd.random() * 2 * math.pi, rnd.random() * jitter
                    x, y = x + r * math.cos(a), y + r * math.sin(a)
                if not (b.XMin <= x <= b.XMax and b.YMin <= y <= b.YMax):
                    continue
                p = V(x, y, 0)
                if not any(f.isInside(p, 1e-6, True) for f in s.faces):
                    continue
                if margin > 0:
                    v = Part.Vertex(p)
                    if min(e.distToShape(v)[0] for e in edges) < margin - 1e-6:
                        continue
                out.append([Q(x, LENGTH), Q(y, LENGTH)])
        if not out:
            raise PartdownError(tr("spread: no point fits in the outline"))
        return out

    def _nested(self, v, f):
        return f(v) if is_point(v) else [self._nested(x, f) for x in v]

    def fn_scaled(self, n):
        by = self.kw(n, "by")
        k = by if isinstance(by, list) else [by] * 3
        return self._nested(self.arg(n, 0), lambda p: [x * k[i] for i, x in enumerate(p)])

    def fn_placed(self, n):
        pl = self.plane_of(self.ev(n.kwargs["on"])) if "on" in n.kwargs else None
        if pl is None:
            raise PartdownError(tr("placed: 'on:' is needed"))

        def go(p):
            w = pl.multVec(point(p))
            return [Q(w.x, LENGTH), Q(w.y, LENGTH), Q(w.z, LENGTH)]
        return self._nested(self.arg(n, 0), go)

    def plane_of(self, v):
        raise Unsupported(tr("plane not supported here"))

    # -- flat shapes
    def fn_rect(self, n):
        c = n.kwargs.get("corner")
        corner = None
        if c is not None:
            v = self.ev(c)
            corner = [as_len(x) for x in v] if isinstance(v, list) else as_len(v)
        return s2.rect(self.arg(n, 0, "width", as_len), self.arg(n, 1, "height", as_len), self._center(n), corner,
                       self.kw(n, "turn", 0.0, as_deg))

    def _center(self, n, key="center"):
        v = self.kw(n, key)
        return point(v, key) if v is not None else V()

    def fn_circle(self, n):
        return s2.circle(self._diameter(n) / 2, self._center(n))

    def fn_ellipse(self, n):
        return s2.ellipse(self.arg(n, 0, "width", as_len), self.arg(n, 1, "height", as_len), self._center(n),
                          self.kw(n, "turn", 0.0, as_deg))

    def fn_slot(self, n):
        return s2.slot(point(self.kw(n, "from")), point(self.kw(n, "to")), self.kw(n, "width", None, as_len),
                       self.kw(n, "end_width", None, as_len))

    def fn_polygon(self, n):
        c = self.kw(n, "corner")
        corner = None
        if c is not None:
            corner = [as_len(x) for x in c] if isinstance(c, list) else as_len(c)
        return s2.polygon(points(self.arg(n, 0)), corner)

    def fn_ngon(self, n):
        s = s2.ngon(self.arg(n, 0, "count", as_int), self.kw(n, "across", None, as_len), self._center(n),
                    self.kw(n, "turn", 0.0, as_deg))
        return s

    def _segs(self, args):
        out = []
        for a in args:
            if not isinstance(a, Call) or a.name not in ("line", "arc", "spline"):
                raise PartdownError(tr("a path is made of line(…), arc(…) and spline(…)"))
            v = self.ev(a.args[0]) if a.args else None
            if a.name == "line":
                out.append({"kind": "line", "to": point(v)})
            elif a.name == "arc":
                d = {"kind": "arc", "to": point(v)}
                for k in ("through", "center"):
                    if k in a.kwargs:
                        d[k] = point(self.ev(a.kwargs[k]))
                if "radius" in a.kwargs:
                    d["radius"] = as_len(self.ev(a.kwargs["radius"]))
                if "way" in a.kwargs:
                    d["way"] = str(self.ev(a.kwargs["way"]))
                if not ({"through", "center", "radius"} & set(d)):
                    raise PartdownError(tr("arc: 'through:', 'center:' or 'radius:' is needed"))
                out.append(d)
            else:
                out.append({"kind": "spline", "points": points(v), "smooth": self.kw(a, "smooth")})
        return out

    def fn_path(self, n):
        return s2.path(point(self.arg(n, 0)), self._segs(n.args[1:]))

    def fn_spline(self, n):
        return s2.spline(points(self.arg(n, 0)))

    def fn_stroke(self, n):
        w = self.kw(n, "width", None, as_len)
        if w is None:
            raise PartdownError(tr("stroke: 'width:' is needed"))
        first = self.arg(n, 0)
        if is_point(first):
            return s2.stroke(point(first), self._segs(n.args[1:]), w)
        pts = points(first)
        return s2.stroke(pts[0], [{"kind": "line", "to": p} for p in pts[1:]], w)

    def fn_gear(self, n):
        return s2.gear(self.arg(n, 0, "teeth", as_int), self.kw(n, "module", None, as_len),
                       self.kw(n, "pressure_angle", 20.0, as_deg), self.kw(n, "backlash", 0.0, as_len),
                       self.kw(n, "turn", 0.0, as_deg), self.kw(n, "shift", 0.0, as_num),
                       bool(self.kw(n, "inside", False)), bool(self.kw(n, "arcs", False)),
                       self.kw(n, "cone", 0.0, as_deg))

    def fn_text(self, n):
        font = self.kw(n, "font")
        if font is None:
            self.warn(tr("text without 'font:': drawn with the sans font instead of single-line letters"))
        return s2.text(self.arg(n, 0), self.kw(n, "height", None, as_len), str(font or "sans"), self._center(n, "at"),
                       str(self.kw(n, "align", "left")), bool(self.kw(n, "italic", False)))

    def fn_outline(self, n):
        if self.outline is None:
            raise PartdownError(tr("outline() only works in a sketch placed on a face"))
        return self.outline()

    def fn_import(self, n):
        if self.load_outline is None:
            raise PartdownError(tr("import is not possible here"))
        return self.load_outline(self, n)

    # -- changes of flat shapes
    def _flat(self, v, fn):
        if not isinstance(v, s2.Shape2D):
            if isinstance(v, Word):
                raise PartdownError(tr("'{0}' is not defined anywhere above this line", v))
            raise PartdownError(tr("{0}: a sketch shape is expected", fn))
        return v

    def fn_move(self, n):
        s = self._flat(self.arg(n, 0), "move")
        m = FreeCAD.Matrix()
        m.move(point(self.kw(n, "by")))
        return s.moved(m)

    def fn_turn(self, n):
        s = self._flat(self.arg(n, 0), "turn")
        return s.moved(FreeCAD.Placement(V(), FreeCAD.Rotation(V(0, 0, 1), self.arg(n, 1, "angle", as_deg))).toMatrix())

    def fn_mirror(self, n):
        s = self._flat(self.arg(n, 0), "mirror")
        across = self.kw(n, "across")
        at = self.kw(n, "at", 0.0, as_len)
        m = FreeCAD.Matrix()
        if across == "y":
            m.A11, m.A14 = -1, 2 * at
        elif across == "x":
            m.A22, m.A24 = -1, 2 * at
        else:
            raise PartdownError(tr("mirror: 'across:' is x or y in a sketch"))
        return s.moved(m)

    def fn_offset(self, n):
        return s2.offset(self._flat(self.arg(n, 0), "offset"), self.arg(n, 1, "by", as_len))

    def fn_repeat(self, n):
        s = self._flat(self.arg(n, 0), "repeat")
        out = []
        for p in points(self.kw(n, "at")):
            m = FreeCAD.Matrix()
            m.move(p)
            out.append(s.moved(m))
        return s2.union(out)

    def fn_spin(self, n):
        s = self._flat(self.arg(n, 0), "spin")
        k = self.kw(n, "count", None, as_int)
        step = self.kw(n, "step", 360 / k, as_deg)
        return s2.union([s.moved(FreeCAD.Placement(V(), FreeCAD.Rotation(V(0, 0, 1), i * step)).toMatrix())
                         for i in range(k)])

    # used by from: a reserved word, so called through getattr
    def fn_from(self, n):
        return From([self.ev(a) for a in n.args])
