# SPDX-License-Identifier: LGPL-2.1-or-later
"""Do bodies run into each other, and do the file's `check` lines hold?"""
import math
from dataclasses import dataclass

from .asm import body_mass, walk_name
from .errors import PartdownError
from .evalr import Evaluator
from .export import is_assembly, item_shape, placed_shapes
from .lang import Bin, Call, Name
from .units import Q, UnitError, show
from partdown.i18n import tr

DEPTH = 0.03     # mm: a smaller overlap is a press fit or a rounding
LENGTH = (1, 0, 0, 0, 0, 0)


@dataclass
class Clash:
    a: str
    b: str
    volume: float
    depth: float
    at: tuple
    shape: object = None     # what they share, in place
    pose: str = ""


@dataclass
class Verdict:
    text: str
    ok: bool                 # None: not checked
    detail: str = ""
    line: int = 0


def _key(p):
    return tuple(round(x, 6) for x in p.toMatrix().A)


def _matches(label, name):
    return label == name or label.startswith(name + "[") or label.startswith(name + ".")


def joined(result, a, b):
    """A `fit` line says that these two overlap on purpose."""
    for _, _, names, _ in result.fits:
        if len(names) >= 2:
            x, y = names[:2]
            if _matches(a, x) and _matches(b, y) or _matches(a, y) and _matches(b, x):
                return True
    return False


class Collider:
    """Looks at one pose after another. A pair that hasn't moved is not measured again."""

    def __init__(self, result):
        self.r = result
        self.shapes = {}
        for i in result.items:
            s = item_shape(i)
            if s is not None and s.Solids:
                self.shapes[i.label] = (s, s.optimalBoundingBox(False, False), i)
        self.known = {}

    def pose(self, alive=None, say=None, pose=""):
        r = self.r
        labels = list(self.shapes)
        boxes = {lb: self.shapes[lb][1].transformed(r.placements[lb].toMatrix()) for lb in labels}
        pairs = []
        for k, a in enumerate(labels):
            for b in labels[k + 1:]:
                ia, ib = self.shapes[a][2], self.shapes[b][2]
                if ia.use == ib.use and ia.file == ib.file and ia.file.lower().endswith((".step", ".stp")):
                    continue
                x, y = boxes[a], boxes[b]
                if min(x.XMax, y.XMax) - max(x.XMin, y.XMin) < DEPTH or min(x.YMax, y.YMax) - max(x.YMin, y.YMin) < DEPTH or \
                        min(x.ZMax, y.ZMax) - max(x.ZMin, y.ZMin) < DEPTH or joined(r, a, b):
                    continue
                pairs.append((a, b))
        out = []
        for n, (a, b) in enumerate(pairs):
            if alive and not alive():
                raise PartdownError(tr("check stopped"))
            if say and n % 10 == 0:
                say(tr("Collisions{0}: {1} pairs of {2}", ' (' + pose + ')' if pose else '', n, len(pairs)))
            rel = r.placements[a].inverse().multiply(r.placements[b])
            key = (a, b) + _key(rel)
            if key not in self.known:
                self.known[key] = self._pair(a, b, rel)
            hit = self.known[key]
            if hit:
                vol, depth, shape = hit
                s = shape.copy()
                s.Placement = r.placements[a].multiply(s.Placement)
                c = s.BoundBox.Center
                out.append(Clash(a, b, vol, depth, (c.x, c.y, c.z), s, pose))
        return out

    def _pair(self, a, b, rel):
        sa = self.shapes[a][0]
        sb = self.shapes[b][0].copy()
        sb.Placement = rel.multiply(sb.Placement)
        c = sa.common(sb)
        vol = c.Volume if c.Solids else 0.0
        if vol < 1e-4:
            return None
        # A thin shell of thickness t has twice its area: 2 V / A is that thickness.
        depth = max(2 * s.Volume / s.Area for s in c.Solids if s.Area > 0)
        return (vol, depth, c) if depth > DEPTH else None


def collisions(result, sweep=0, alive=None, say=None):
    """At the current pose. ``sweep``: also at that many places along each joint's travel."""
    if not is_assembly(result):
        return []
    c = Collider(result)
    now = dict(result.current)
    out = c.pose(alive, say)
    seen = {(x.a, x.b) for x in out}
    if sweep > 1:
        try:
            for n, f in result.freedoms.items():
                if f.driven:
                    continue
                lo, hi = f.low, f.high
                if lo is None or hi is None:
                    if f.kind != "r":
                        continue
                    lo, hi = -math.pi, math.pi
                for k in range(sweep):
                    v = lo + (hi - lo) * k / (sweep - 1)
                    result.solve({**now, n: v})
                    for x in c.pose(alive, say, tr("{0} at {1}", n, show(Q(v, f.dims)))):
                        if (x.a, x.b) not in seen:
                            seen.add((x.a, x.b))
                            out.append(x)
        finally:
            result.solve(now)
    return sorted(out, key=lambda x: -x.volume)


def gap(result, a, b):
    """The least distance between two parts, at the current pose."""

    def shapes(name):
        got = [s for lb, _, s in placed_shapes(result) if _matches(lb, name)]
        if not got:
            raise PartdownError(tr("'{0}' is not a part of this assembly", name))
        return got
    return min(x.distToShape(y)[0] for x in shapes(a) for y in shapes(b))


class _Sized:
    def __init__(self, box):
        self.box = box

    def get_attr(self, n):
        return Q({"x": self.box.XLength, "y": self.box.YLength, "z": self.box.ZLength}[n], LENGTH)


def check_lines(result, stmts, source, clashes=None):
    """One verdict for each `check` line. Joints stay where they are."""
    out = []
    asm = is_assembly(result)
    for s in stmts:
        text = source[s.span[0]:s.span[1]]
        try:
            out.append(_one(result, s, text, clashes, asm))
        except (PartdownError, UnitError, KeyError, AttributeError) as e:
            out.append(Verdict(text, None, str(e), s.line))
    return out


def _one(result, s, text, clashes, asm):
    e = s.data["expr"]
    here = tr(" (in the current position)") if asm and result.freedoms else ""
    if isinstance(e, Call) and e.name == "no_collisions":
        if clashes is None:
            clashes = collisions(result)
        return Verdict(text, not clashes, (tr("{0} collision(s)", len(clashes)) if clashes else tr("no collision")) + here, s.line)
    if not isinstance(e, Bin) or e.op not in ("<", "<=", ">", ">=", "=="):
        return Verdict(text, None, tr("this check is not recognised here"), s.line)

    def find(name):
        if name in result.values:
            return result.values[name]
        if name == "size":
            import Part
            return _Sized(Part.makeCompound([x for _, _, x in placed_shapes(result)]).optimalBoundingBox(False, False))
        if name == "mass":
            ms = [body_mass(i) for i in result.items] if asm else [result.mass_kg]
            if None in ms or not ms:
                raise PartdownError(tr("a part's material is missing, so the mass is unknown"))
            return Q(sum(ms), (0, 1, 0, 0, 0, 0))
        if name == "volume":
            return Q(sum(x.Volume for _, _, x in placed_shapes(result)), (3, 0, 0, 0, 0, 0))
        return None

    def side(n):
        if isinstance(n, Call):
            if n.name == "clearance" and len(n.args) == 2:
                return Q(gap(result, *(_part_name(result, a) for a in n.args)), LENGTH)
            raise PartdownError(tr("'{0}' is not checked here", n.name))
        if isinstance(n, Name) and n.id in ("min_wall", "overhang"):
            raise PartdownError(tr("'{0}' is not checked here", n.id))
        return Evaluator(find).ev(n)
    a, b = side(e.a), side(e.b)
    if a.d != b.d:
        raise PartdownError(tr("the two sides don't have the same unit"))
    eps = 1e-6 * max(1.0, abs(b.v))
    ok = {"<": a.v < b.v, "<=": a.v <= b.v + eps, ">": a.v > b.v, ">=": a.v >= b.v - eps, "==": abs(a.v - b.v) <= eps}[e.op]
    return Verdict(text, ok, tr("measured: {0}{1}", show(a), here), s.line)


def _part_name(result, node):
    n = walk_name(node)
    while n and not any(_matches(i.label, n) for i in result.items):
        if "." not in n:
            break
        n = n.rsplit(".", 1)[0]
    return n


