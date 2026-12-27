# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assemblies: parts in use, joints, closed loops and named poses.

Reading the file builds the parts once. ``AsmResult.solve`` then only places them, so that
moving a joint stays quick.
"""
import math
from collections import OrderedDict
from dataclasses import dataclass, field

import FreeCAD
import numpy as np

from . import geom as g
from .build import Builder, FrameValue, Message, PartResult, Track, UsedPart, Word
from .errors import PartdownError, Unsupported
from .evalr import as_int, as_len, as_num
from .geom import V
from .lang import Attr, Call, Index, ListLit, MapLit, Name, Num
from .units import ANGLE, LENGTH, Q, ZERO
from partdown.i18n import tr

FLIP = FreeCAD.Placement(V(), FreeCAD.Rotation(V(1, 0, 0), 180))
KINDS = {"fixed", "revolute", "prismatic", "ball", "cylindrical", "pin_slot", "planar", "parallel"}
# freedoms of each joint: suffix, what it does, along or about which axis of the first frame
FREEDOMS = {
    "fixed": [], "revolute": [("", "r", 2)], "prismatic": [("", "t", 2)],
    "ball": [("rx", "r", 0), ("ry", "r", 1), ("", "r", 2)],
    "cylindrical": [("", "r", 2), ("z", "t", 2)], "pin_slot": [("", "r", 2), ("x", "t", 0)],
    "planar": [("", "r", 2), ("x", "t", 0), ("y", "t", 1)],
    "parallel": [("", "r", 2), ("x", "t", 0), ("y", "t", 1), ("z", "t", 2)],
}
_AX = [V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)]


@dataclass
class Item:
    """One body of the assembly."""
    label: str
    use: str
    index: int
    count: int
    file: str
    result: object
    mirror: str = ""
    material: dict = None
    unit: object = None          # the group that moves as one
    local: object = None         # its place in that group


@dataclass
class Freedom:
    name: str
    kind: str                    # r or t
    axis: int
    at: float = 0.0
    low: float = None
    high: float = None
    follows: str = ""
    ratio: float = 0.0
    free: bool = False
    joint: object = None
    dims: tuple = ZERO

    @property
    def driven(self):
        return bool(self.follows)


@dataclass
class Joint:
    name: str
    kind: str
    a: list
    b: list
    same_way: bool
    offsets_a: dict
    offsets_b: dict
    freedoms: list
    line: int = 0
    pitch: float = None
    radius: float = 0.0
    motor: str = ""
    limit_cone: float = None

    def offset(self, side, i):
        o = self.offsets_a if side == "a" else self.offsets_b
        return o.get(i, o.get(None))


class Unit:
    """A part, or a whole subassembly, that moves as one body."""

    def __init__(self, name):
        self.name = name
        self.base = FreeCAD.Placement()


@dataclass
class End:
    """A frame of a joint: on a unit, or on the world when the unit is None."""
    unit: object
    frame: object                # callable(values) -> Placement, or a Placement
    outline: object = None


class UsedUnits:
    """What a ``use`` line's name stands for: its copies, and their frames."""

    def __init__(self, asm, name, units, result, file, frames, scan=None):
        self.asm, self.name, self.units, self.result, self.file = asm, name, units, result, file
        self.frames = frames
        self.children = scan or {}
        self.key = file

    def get_index(self, i):
        if not 0 <= i < len(self.units):
            raise PartdownError(tr("'{0}' has {1} copies, no number {2}", self.name, len(self.units), i))
        return UsedUnits(self.asm, self.name, [self.units[i]], self.result, self.file, self.frames, self.children)

    def get_attr(self, word):
        if word in self.children:
            return self.children[word]
        if word in self.frames:
            fs = self.frames[word]
            if isinstance(fs, Track):
                return Ends([End(u, FreeCAD.Placement(fs.sketch.placement), fs) for u in self.units])
            return Ends([End(u, f) for u in self.units for f in fs])
        if word in self.result.values:
            return self.result.values[word]
        raise PartdownError(tr("'{0}' doesn't exist in {1} (frames: {2})", word, self.file, ', '.join(self.frames) or tr("none")))


class SubUnits:
    """A part named through a subassembly: hand.palm."""

    def __init__(self, outer, labels, frames, file):
        self.outer, self.labels, self.frames, self.file = outer, labels, frames, file

    def get_index(self, i):
        if not 0 <= i < len(self.labels):
            raise PartdownError(tr("no copy number {0}", i))
        return SubUnits(self.outer, [self.labels[i]], self.frames, self.file)

    def get_attr(self, word):
        if word not in self.frames:
            raise PartdownError(tr("'{0}' doesn't exist in {1}", word, self.file))
        out = []
        for u in self.outer.units:
            for lb in self.labels:
                for f in self.frames[word]:
                    out.append(End(u, SubFrame(u, lb, f)))
        return Ends(out)


class SubFrame:
    def __init__(self, unit, label, frame):
        self.unit, self.label, self.frame = unit, label, frame

    def __call__(self):
        return self.unit.inner[self.label].multiply(self.frame)


class Ends(list):
    def get_index(self, i):
        if not 0 <= i < len(self):
            raise PartdownError(tr("frame {0}: the set has {1}", i, len(self)))
        return Ends([self[i]])


class CamOutline:
    """The outer outline of a sketch, as a fine polygon, to roll a follower on."""

    def __init__(self, sketch):
        pts = []
        w = max((f.OuterWire for f in sketch.area.faces), key=lambda w: w.BoundBox.DiagonalLength)
        for p in w.discretize(Number=2000):
            pts.append((p.x, p.y))
        self.a = np.array(pts)
        self.b = np.roll(self.a, -1, axis=0)

    def distance(self, p):
        q = np.array([p.x, p.y])
        ab = self.b - self.a
        n = np.maximum((ab ** 2).sum(1), 1e-18)
        t = np.clip(((q - self.a) * ab).sum(1) / n, 0, 1)
        d = np.sqrt((((self.a + ab * t[:, None]) - q) ** 2).sum(1)).min()
        up = (self.a[:, 1] > q[1]) != (self.b[:, 1] > q[1])
        x = self.a[up, 0] + (q[1] - self.a[up, 1]) * ab[up, 0] / ab[up, 1]
        return -d if (x > q[0]).sum() % 2 else d


def mirrored_frame(f, axis):
    m = g.mirror_matrix(axis)
    o = m.multVec(f.Base)
    z = m.multVec(f.Rotation.multVec(_AX[2]))
    x = m.multVec(f.Rotation.multVec(_AX[0]))
    return g.placement(o, z, x)


@dataclass
class AsmResult(PartResult):
    items: list = field(default_factory=list)
    joints: list = field(default_factory=list)
    closes: list = field(default_factory=list)
    units: list = field(default_factory=list)
    poses: OrderedDict = field(default_factory=OrderedDict)
    fits: list = field(default_factory=list)
    world: dict = field(default_factory=dict)
    freedoms: OrderedDict = field(default_factory=OrderedDict)
    placements: dict = field(default_factory=dict)
    root: object = None
    loop_error: float = 0.0

    def defaults(self):
        return {n: f.at for n, f in self.freedoms.items()}

    def values_for(self, values=None):
        """Every freedom's value: the ones given, the rest at their ``at:``, followers after their leaders."""
        out = self.defaults()
        for k, v in (values or {}).items():
            if k in out and not self.freedoms[k].driven:
                out[k] = v
        for _ in range(len(self.freedoms)):
            moved = False
            for n, f in self.freedoms.items():
                if f.follows in self.freedoms:
                    lead = self.freedoms[f.follows]
                    v = f.at + f.ratio * (out[f.follows] - lead.at)
                    if abs(v - out[n]) > 1e-12:
                        out[n] = v
                        moved = True
            if not moved:
                break
        return out

    def _motion(self, j, vals):
        p = FreeCAD.Placement()
        t = V()
        rot = FreeCAD.Rotation()
        for f in j.freedoms:
            v = vals[f.name]
            if f.kind == "t":
                t = t + _AX[f.axis] * v
        for f in sorted((f for f in j.freedoms if f.kind == "r"), key=lambda f: f.axis):
            rot = rot.multiply(FreeCAD.Rotation(_AX[f.axis], math.degrees(vals[f.name])))
        p.Base, p.Rotation = t, rot
        return p

    def _ends(self, j, side, i, where):
        e = (j.a if side == "a" else j.b)[i if len(j.a if side == "a" else j.b) > 1 else 0]
        f = e.frame() if callable(e.frame) else e.frame
        o = j.offset(side, i)
        if o is not None:
            f = f.multiply(o)
        return e, f

    def place(self, vals):
        """unit -> Placement."""
        where = {None: FreeCAD.Placement()}
        for u in self.units:
            if hasattr(u, "sub"):
                pre = u.name + "."
                u.inner = u.sub.solve({k[len(pre):]: v for k, v in vals.items() if k.startswith(pre)})
        if self.root is not None:
            where[self.root] = FreeCAD.Placement()
        todo = [(j, i) for j in self.joints for i in range(max(len(j.a), len(j.b)))]
        while todo:
            left = []
            for j, i in todo:
                ea, fa = self._ends(j, "a", i, where)
                eb, fb = self._ends(j, "b", i, where)
                if ea.unit in where and eb.unit in where:
                    continue
                if ea.unit not in where and eb.unit not in where:
                    left.append((j, i))
                    continue
                m = self._motion(j, vals)
                if not j.same_way:
                    m = m.multiply(FLIP)
                if ea.unit in where:
                    where[eb.unit] = where[ea.unit].multiply(fa).multiply(m).multiply(fb.inverse())
                else:
                    where[ea.unit] = where[eb.unit].multiply(fb).multiply(m.inverse()).multiply(fa.inverse())
            if len(left) == len(todo):
                # nothing holds these: the first one's part stands at the origin
                u = self._ends(left[0][0], "a", left[0][1], where)[0].unit
                where[u] = FreeCAD.Placement()
            todo = left
        for u in self.units:
            where.setdefault(u, FreeCAD.Placement())
        return where

    def _residual(self, where):
        out = []
        for c in self.closes:
            for i in range(max(len(c.a), len(c.b))):
                ea, fa = self._ends(c, "a", i, where)
                eb, fb = self._ends(c, "b", i, where)
                pa, pb = where[ea.unit].multiply(fa), where[eb.unit].multiply(fb)
                if c.kind == "rides":
                    out.append(eb.outline.distance(pb.inverse().multVec(pa.Base)) - c.radius)
                    continue
                d = pa.inverse().multiply(pb)
                b = d.Base
                z = d.Rotation.multVec(_AX[2]) * (1 if c.same_way else -1)
                x = d.Rotation.multVec(_AX[0])
                slides = {f.axis for f in c.freedoms if f.kind == "t"}
                out += [b[k] for k in range(3) if k not in slides]
                if c.kind != "ball":
                    out += [z.x * 20, z.y * 20]
                    if z.z < 0:
                        out.append(-z.z * 20)
                if c.kind in ("fixed", "prismatic"):
                    out.append(x.y * 20)
        return np.array(out, float)

    def solve(self, values=None):
        """label -> Placement of every body."""
        vals = self.values_for(values)
        self.loop_error = 0.0
        if self.closes:
            vals = self._close(vals)
        where = self.place(vals)
        self.current = vals
        self.where = where
        out = {}
        for it in self.items:
            u = where[it.unit]
            loc = it.local
            if isinstance(loc, str):
                loc = it.unit.inner[loc]
            out[it.label] = u.multiply(loc) if loc is not None else u
        self.placements = out
        return out

    def _close(self, vals):
        free = [n for n, f in self.freedoms.items() if f.free and not f.driven]
        if not free:
            return vals
        scale = np.array([1.0 if self.freedoms[n].kind == "t" else 0.05 for n in free])
        start = getattr(self, "current", None) or vals
        best = None
        for guess in ([start.get(n, vals[n]) for n in free], [vals[n] for n in free]):
            x = np.array(guess, float) / scale

            def res(x):
                v = dict(vals)
                v.update(zip(free, x * scale))
                v = self._follow(v)
                return self._residual(self.place(v)), v
            r, v = res(x)
            lam = 1e-3
            for _ in range(60):
                if np.abs(r).max() < 1e-9:
                    break
                jac = np.empty((len(r), len(x)))
                for k in range(len(x)):
                    h = np.zeros(len(x))
                    h[k] = 1e-4
                    r1, r0 = res(x + h)[0], res(x - h)[0]
                    if len(r1) != len(r) or len(r0) != len(r):
                        jac[:, k] = 0
                    else:
                        jac[:, k] = (r1 - r0) / 2e-4
                a = jac.T @ jac
                while lam < 1e8:
                    dx = np.linalg.solve(a + lam * np.eye(len(x)), -jac.T @ r)
                    r2, v2 = res(x + dx)
                    if (r2 @ r2) < (r @ r):
                        x, r, v = x + dx, r2, v2
                        lam = max(lam / 10, 1e-12)
                        break
                    lam *= 5
                else:
                    break
            err = float(np.abs(r).max())
            if best is None or err < best[0]:
                best = (err, v)
            if err < 1e-5:
                break
        self.loop_error = best[0]
        return best[1]

    def _follow(self, v):
        for _ in range(3):
            for n, f in self.freedoms.items():
                if f.follows in self.freedoms:
                    v[n] = f.at + f.ratio * (v[f.follows] - self.freedoms[f.follows].at)
        return v

    def total_mass(self):
        ms = [body_mass(i) for i in self.items]
        return sum(m for m in ms if m is not None), [i.label for i, m in zip(self.items, ms) if m is None]

    def axis_of(self, name):
        """(point, direction) of a freedom, in the world, where the design stands now."""
        f = self.freedoms[name]
        j = f.joint
        ea, fa = self._ends(j, "a", 0, self.where)
        p = self.where[ea.unit].multiply(fa)
        return p.Base, p.Rotation.multVec(_AX[f.axis])


def body_mass(item):
    if item.material and item.material.get("density") and item.result.body:
        return item.material["density"] * 1e-9 * item.result.body.volume
    return item.result.mass_kg


def slug(text):
    import re
    import unicodedata
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", "_", t).strip("_") or "part"
    return "p" + t if t[0].isdigit() else t


class Assembler(Builder):
    def __init__(self, doc, overrides=None, loader=None, folder="", stop_after=None):
        super().__init__(doc, overrides, loader, folder, stop_after)
        self.res = AsmResult(title=doc.title)
        self.step_frames = []        # frames written here are also frames of the STEP files in use
        self.vars["world"] = Ends([End(None, FreeCAD.Placement())])

    def run(self):
        super().run()
        r = self.res
        r.body = None
        placed = set()
        for j in r.joints:
            for e in j.b:
                placed.add(e.unit)
        if r.units:
            first = r.units[0]
            r.root = None if first in placed and any(
                e.unit is None for j in r.joints for e in j.a if any(b.unit is first for b in j.b)) else first
        held = placed | {r.root} | {e.unit for j in r.joints for e in j.a}
        for u in r.units:
            if u not in held:
                r.messages.append(Message(u.line, "warning", tr("'{0}' is not held by any joint: placed at the origin", u.name),
                                          u.name.split("[")[0]))
        if not r.closes:
            for f in r.freedoms.values():
                f.free = False
        else:
            for f in r.freedoms.values():
                if f.joint.kind == "ball" or (f.kind == "t" and f.joint.kind not in ("prismatic",) and not f.joint.pitch):
                    f.free = f.free or not f.driven
        for f in r.freedoms.values():
            if f.follows and f.follows not in r.freedoms:
                r.messages.append(Message(f.joint.line, "error", tr("'{0}' is not a joint that moves", f.follows),
                                          f.joint.name))
                f.follows = ""
        try:
            r.solve()
            if r.loop_error > 0.01:
                r.messages.append(Message(r.closes[0].line, "warning",
                                          tr("the loop doesn't close in this position (gap {0:.3g} mm)", r.loop_error),
                                          r.closes[0].name))
        except PartdownError as e:
            r.messages.append(Message(0, "error", str(e)))
        r.mass_kg = r.total_mass()[0]
        return r

    # ------------------------------------------------------------ parts
    def do_use(self, s):
        c = s.expr
        if not isinstance(c, Call) or c.name not in ("part", "assembly") or not c.args:
            raise PartdownError(tr("'use' is written: use name = part(\"file.part\") or assembly(\"file.asm\")"))
        file = self.ev(c.args[0])
        if not isinstance(file, str):
            raise PartdownError(tr("the file name goes between quotes"))
        copies = as_int(self.ev(c.kwargs["copies"]), "copies") if "copies" in c.kwargs else 1
        if not 0 <= copies <= 2000:
            raise PartdownError(tr("'copies:' is a number from 0 to 2000"))
        mirror = self.ev(c.kwargs["mirror"]) if "mirror" in c.kwargs else ""
        axis = {"yz": "x", "xz": "y", "xy": "z", "none": "", "": ""}.get(mirror)
        if axis is None:
            raise PartdownError(tr("'mirror:' is yz, xz, xy or none"))
        if c.name == "part":
            special = ("copies", "mirror")
            if not file.lower().endswith((".part", ".part.txt")):
                raise PartdownError(tr("part(…) takes a .part file"))
        else:
            special = ("copies", "mirror", "replace", "without", "only", "material")
        if file.lower().endswith((".step", ".stp")):
            return self._use_step(s, c, file, copies, axis)
        if file.lower().endswith(".stl"):
            raise Unsupported(tr("assembly(\"….stl\"): a mesh is not supported here yet; the line is kept"))
        over = {k: self.ev(v) for k, v in c.kwargs.items() if k not in special}
        result = self.loader(file, over)
        errs = [m for m in result.messages if m.level == "error"]
        if errs:
            self._msg("warning", tr("{0}: {1} error(s), for example line {2}: {3}", file, len(errs), errs[0].line, errs[0].text))
        units = [Unit(s.name if copies == 1 else f"{s.name}[{k}]") for k in range(copies)]
        for k, u in enumerate(units):
            u.line = s.line
            if isinstance(result, AsmResult):
                self._place_sub(s, u, k, copies, result, axis)
            else:
                self.res.items.append(Item(u.name, s.name, k, copies, file, result, axis, unit=u))
        self.res.units += units
        if isinstance(result, AsmResult):
            children = self._sub_children(units, result)
            frames = {n: f for n, f in result.frames.items()}
        else:
            children = {}
            frames = result.frames if not axis else {
                n: f if isinstance(f, Track) else FrameValue([mirrored_frame(x, axis) for x in f])
                for n, f in result.frames.items()}
        outer = UsedUnits(self, s.name, units, result, file, frames)
        for ch in children.values():
            ch.outer = outer
        outer.children = children
        self.vars[s.name] = outer

    def _place_sub(self, s, u, k, copies, result, axis):
        if axis:
            raise Unsupported(tr("the mirror image of a subassembly is not supported"))
        import copy
        u.sub = copy.copy(result)
        u.sub.current = None
        u.inner = u.sub.solve()
        for it in result.items:
            self.res.items.append(Item(f"{u.name}.{it.label}", s.name, k, copies, it.file, it.result, it.mirror,
                                       it.material, u, it.label))
        for n, f in result.freedoms.items():
            nf = Freedom(f"{u.name}.{n}", f.kind, f.axis, f.at, f.low, f.high, f"{u.name}.{f.follows}" if f.follows else "",
                         f.ratio, f.free, SubJoint(f.joint, u, n), f.dims)
            self.res.freedoms[nf.name] = nf

    @staticmethod
    def _sub_children(units, result):
        out = {}
        for it in result.items:
            head = it.label.split("[")[0] if it.unit is None or not hasattr(it.unit, "sub") else None
            if head is None:
                continue
            frames = {n: f for n, f in it.result.frames.items() if not isinstance(f, Track)}
            if it.mirror:
                frames = {n: [mirrored_frame(x, it.mirror) for x in f] for n, f in frames.items()}
            c = out.setdefault(head, SubUnits(None, [], frames, it.file))
            c.labels.append(it.label)
        return out

    def _use_step(self, s, c, file, copies, axis):
        import os
        from .imports3d import step_parts
        from .materials import lookup
        if axis:
            raise Unsupported(tr("the mirror image of a STEP assembly is not supported"))
        path = os.path.join(self.folder, file)
        if not os.path.exists(path):
            raise PartdownError(tr("file not found: {0}", file))
        if hasattr(self, "note"):
            self.note(file)
        parts = step_parts(path)            # [(name, n, count, shape, color)]

        def picks(node):
            out = []
            for e in node.items if isinstance(node, ListLit) else [node]:
                if isinstance(e, Index):
                    out.append((e.obj.id, as_int(self.ev(e.index))))
                elif isinstance(e, Name):
                    out.append((e.id, None))
                else:
                    raise PartdownError(tr("a list of part names from the STEP file is expected"))
            known = {p[0] for p in parts}
            for n, _ in out:
                if n not in known:
                    raise PartdownError(tr("'{0}' is not in {1} (parts: {2})", n, file, ', '.join(sorted(known)[:12])))
            return out

        def chosen(name, i, lst):
            return any(n == name and (k is None or k == i) for n, k in lst)
        without = picks(c.kwargs["without"]) if "without" in c.kwargs else []
        only = picks(c.kwargs["only"]) if "only" in c.kwargs else None
        replace = {}
        if "replace" in c.kwargs:
            for key, v in _pairs(c.kwargs["replace"]):
                r = self.ev(v)
                replace[key] = r
        mats = {}
        if "material" in c.kwargs:
            m = c.kwargs["material"]
            for key, v in _pairs(m) if isinstance(m, (MapLit, ListLit)) else [(None, m)]:
                val = self.ev(v)
                if isinstance(val, list):
                    mats[key] = lookup(val[0], {"density": val[1]})
                else:
                    mats[key] = lookup(val, {})
        units = []
        children = {}
        for k in range(copies):
            u = Unit(s.name if copies == 1 else f"{s.name}[{k}]")
            u.line = s.line
            units.append(u)
            for name, i, count, shape, color in parts:
                if chosen(name, i, without) or (only is not None and not chosen(name, i, only)):
                    continue
                rep = replace.get((name, i), replace.get((name, None)))
                res = PartResult(title=name, body=g.Body(shape, [set() for _ in shape.Faces]), color=color)
                local = FreeCAD.Placement()
                fname = file
                if rep is not None:
                    res, fname = rep.result, rep.file
                mat = mats.get((name, i), mats.get((name, None), mats.get(None))) if rep is None else None
                lb = name if count == 1 else f"{name}[{i}]"
                self.res.items.append(Item(f"{u.name}.{lb}", s.name, k, copies, fname, res, "", mat, u, local))
        self.res.units += units
        frames = {"world": [FreeCAD.Placement()]}
        self.step_frames.append(frames)
        frames.update({n: f for n, f in self.res.frames.items()})
        self.vars[s.name] = UsedUnits(self, s.name, units, PartResult(title=file), file, frames, children)

    def fn_part(self, n):
        return UsedPart(self.loader(self.ev(n.args[0]), {k: self.ev(v) for k, v in n.kwargs.items()}), self.ev(n.args[0]))

    def do_frame(self, s):
        v = self.ev(s.expr)
        if isinstance(v, Ends):
            raise PartdownError(tr("a frame of an assembly is written: place(origin: …, z: …)"))
        if not isinstance(v, FrameValue):
            raise PartdownError(tr("a frame is written: place(…) or spin(place(…), …)"))
        self.res.frames[s.name] = v
        self.res.world[s.name] = v
        self.vars[s.name] = v
        for f in self.step_frames:
            f.setdefault(s.name, v)

    # ------------------------------------------------------------ joints
    def _end(self, node, line):
        v = self.ev(node)
        if isinstance(v, Ends):
            return list(v)
        if isinstance(v, FrameValue):
            return [End(None, f) for f in v]
        if isinstance(v, Word):
            raise PartdownError(tr("'{0}' is not defined anywhere above this line", v))
        raise PartdownError(tr("a frame is expected, such as base.top"))

    def _offsets(self, n, key):
        if key not in n.kwargs:
            return {}
        v = self.ev(n.kwargs[key])
        if isinstance(v, FrameValue):
            return {None: v[0]}
        out = {}
        for pair in v if isinstance(v, list) else []:
            if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[1], FrameValue):
                raise PartdownError(tr("'{0}:' is written: place(…) or [[2, place(…)]]", key))
            out[as_int(pair[0])] = pair[1][0]
        return out

    def _value(self, n, key, f, default=0.0):
        if key not in n.kwargs:
            return default
        q = self.ev(n.kwargs[key])
        if isinstance(q, list):
            raise PartdownError(tr("'{0}:' takes a single value", key))
        return q.to(ANGLE if f.kind == "r" else LENGTH, key)

    def _limits(self, n, key, f):
        if key not in n.kwargs:
            return
        r = self.ev(n.kwargs[key])
        dims = ANGLE if f.kind == "r" else LENGTH
        if isinstance(r, tuple):
            f.low, f.high = r[0].to(dims, key), r[1].to(dims, key)
        else:
            f.low, f.high = -r.to(dims, key), r.to(dims, key)

    def do_joint(self, s, close=False):
        n = s.expr
        if not isinstance(n, Call) or n.name not in KINDS | ({"rides"} if close else set()):
            raise PartdownError(tr("unknown joint; choose from: ") + ", ".join(sorted(KINDS)))
        if len(n.args) != 2:
            raise PartdownError(tr("a joint connects two frames"))
        a, b = self._end(n.args[0], s.line), self._end(n.args[1], s.line)
        if len(a) != len(b) and len(b) != 1 and len(a) != 1 or (len(a) > 1 and len(b) == 1 and not close):
            raise PartdownError(tr("the two sides don't have the same number of frames ({0} and {1})", len(a), len(b)))
        if n.name == "rides":
            rd = self.kw(n, "radius", 0.0, as_len)
            if b[0].outline is None:
                raise PartdownError(tr("rides: the second frame is written track(sketch), in the cam's part"))
            for e in b:
                e.outline = CamOutline(e.outline.sketch)
            j = Joint(s.name, "rides", a, b, True, {}, {}, [], s.line, radius=rd)
            self.res.closes.append(j)
            return
        j = Joint(s.name, n.name, a, b, bool(self.kw(n, "same_way", False)), self._offsets(n, "offset_a"),
                  self._offsets(n, "offset_b"), [], s.line)
        for suffix, kind, ax in FREEDOMS[n.name]:
            f = Freedom(s.name + ("." + suffix if suffix else ""), kind, ax, joint=j, dims=ANGLE if kind == "r" else LENGTH)
            f.free = bool(self.kw(n, "free", False)) or close
            if suffix in ("x", "y", "z"):
                f.at = self._value(n, "at_" + suffix, f)
                self._limits(n, "limit_" + suffix, f)
            elif not suffix:
                if n.name != "ball" or not isinstance(self.kw(n, "at"), list):
                    f.at = self._value(n, "at", f)
                if n.name == "ball":
                    if self.kw(n, "twist", True) is False:
                        f.low = f.high = 0.0
                else:
                    self._limits(n, "limit", f)
            j.freedoms.append(f)
        if n.name == "ball" and "limit" in n.kwargs:
            j.limit_cone = self.ev(n.kwargs["limit"]).to(ANGLE, "limit")
            for f in j.freedoms[:2]:
                f.low, f.high = -j.limit_cone, j.limit_cone
        if "pitch" in n.kwargs and n.name == "cylindrical":
            j.pitch = self.kw(n, "pitch", None, as_len)
            turn, slide = j.freedoms
            if "limit_z" in n.kwargs:
                turn.follows, turn.ratio = slide.name, 2 * math.pi / j.pitch
            else:
                slide.follows, slide.ratio = turn.name, j.pitch / (2 * math.pi)
        if "follows" in n.kwargs:
            if n.name not in ("revolute", "prismatic", "cylindrical", "pin_slot", "planar"):
                raise PartdownError(tr("'follows:' needs a joint that turns or slides"))
            f = j.freedoms[0]
            f.follows = self._joint_name(n.kwargs["follows"])
            lead = self.res.freedoms.get(f.follows)
            if lead is None:
                raise PartdownError(tr("'{0}' is not a joint that moves, defined above", f.follows))
            if "per_turn" in n.kwargs:
                t = self.kw(n, "per_turn", None, as_len)
                f.ratio = t / (2 * math.pi) if f.kind == "t" else 2 * math.pi / t
            else:
                r = self.kw(n, "ratio", Q(1))
                want = tuple(x - y for x, y in zip(f.dims, lead.dims))
                if tuple(r.d) != want:
                    unit = {(ANGLE, LENGTH): "deg/mm", (LENGTH, ANGLE): "mm/deg"}.get((f.dims, lead.dims))
                    raise PartdownError(tr("'ratio:' is given in {0}", unit) if unit else tr("'ratio:' is a number without a unit"))
                f.ratio = r.v
        if "motor" in n.kwargs:
            m = self.ev(n.kwargs["motor"])
            j.motor = getattr(m, "name", "")
            vals = getattr(getattr(m, "result", None), "values", {})
            j.torque_limit, j.speed_limit = vals.get("torque_limit") or vals.get("force_limit"), vals.get("speed_limit")
        if close:
            self.res.closes.append(j)
        else:
            self.res.joints.append(j)
            for f in j.freedoms:
                self.res.freedoms[f.name] = f

    def do_close(self, s):
        self.do_joint(s, close=True)

    @staticmethod
    def _joint_name(node):
        if isinstance(node, Name):
            return node.id
        if isinstance(node, Attr):
            return Assembler._joint_name(node.obj) + "." + node.id
        if isinstance(node, Index):
            if isinstance(node.index, Num):
                return f"{Assembler._joint_name(node.obj)}[{int(node.index.q.v)}]"
        raise PartdownError(tr("a joint's name is expected"))

    def do_pose(self, s):
        vals = {}
        for key, node in _joint_pairs(s.expr):
            f = self.res.freedoms.get(key)
            if f is None:
                raise PartdownError(tr("'{0}' is not a joint that moves", key))
            vals[key] = self.ev(node).to(f.dims, key)
        self.res.poses[s.name] = vals

    def do_fit(self, s):
        n = s.expr
        names = [walk_name(a) for a in n.args]
        self.res.fits.append((s.name, n.name, names, {k: self.ev(v) for k, v in n.kwargs.items()}))

    def do_physics(self, s):
        self._msg("info", tr("'physics' line: kept in the file, no effect here (no dynamic simulation)"))

    def do_arm(self, s):
        self._msg("info", tr("'arm' line: kept in the file, no effect here"))


class SubJoint:
    """A joint inside a subassembly, seen from outside."""

    def __init__(self, joint, unit, inner):
        self.joint, self.unit, self.inner = joint, unit, inner
        self.kind, self.name, self.line, self.pitch = joint.kind, unit.name + "." + joint.name, unit.line, joint.pitch


def walk_name(node):
    if isinstance(node, Name):
        return node.id
    if isinstance(node, Index):
        return walk_name(node.obj)
    if isinstance(node, Attr):
        return walk_name(node.obj) + "." + node.id
    return ""


def _joint_pairs(node):
    if isinstance(node, MapLit):
        for k, v in node.pairs:
            if k is None:
                raise PartdownError(tr("a pose is written: [joint: value]"))
            yield Assembler._joint_name(k), v
    elif isinstance(node, ListLit) and not node.items:
        return
    else:
        raise PartdownError(tr("a pose is written: [joint: value]"))


def _pairs(node):
    """((name, copy or None) or None, value) of a list with names."""
    for k, v in node.pairs if isinstance(node, MapLit) else [(None, x) for x in node.items]:
        if k is None:
            yield None, v
        elif isinstance(k, Index):
            yield (walk_name(k.obj), int(k.index.q.v) if isinstance(k.index, Num) else 0), v
        else:
            yield (walk_name(k), None), v
