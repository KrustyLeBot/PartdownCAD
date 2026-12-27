# SPDX-License-Identifier: LGPL-2.1-or-later
"""The .test files: reading, telling whether the part has changed since, and solving again.

What we compute is kept beside the project, in `.partdown-cad/tests.json`. The .test file keeps its own `madeFor`
record, which only the tool that wrote it can renew.
"""
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field



from . import fem
from . import geom as g
from .errors import PartdownError
from .evalr import Evaluator
from .lang import SyntaxProblem, parse_expression
from .materials import lookup
from .project import write_text
from .units import Q, UnitError
from partdown.i18n import tr

STORE = os.path.join(".partdown-cad", "tests.json")
SOLVER = 1           # raise it when the method changes: older answers are then out of date
FORCE = (1, 1, -2, 0, 0, 0)
TORQUE = (2, 1, -2, 0, 0, 0)
STRESS = (-1, 1, -2, 0, 0, 0)
ZERO = (0, 0, 0, 0, 0, 0)


class _Part:
    """`tube.wall`, `arm.mass`, `arm.xmin` in a test's formulas."""

    def __init__(self, test, name):
        self.test, self.name = test, name

    def get_index(self, i):
        return _Part(self.test, f"{self.name}[{i}]")

    def get_attr(self, word):
        a = self.test.asm
        items = [i for i in a.items if i.label == self.name or i.use == self.name] if a else []
        if not items and self.test.item is None and self.name == self.test.data.get("body") and word in self.test.result.values:
            return self.test.result.values[word]       # a part tested on its own, without an assembly
        if not items:
            if self.name in ("main", os.path.splitext(os.path.basename(getattr(a, "file", "") or ""))[0]) and word in a.values:
                return a.values[word]
            inner = [i for i in a.items if i.label.startswith(self.name + ".")] if a else []
            if inner:
                return _Part(self.test, f"{self.name}.{word}")
            raise PartdownError(tr("'{0}' is no longer in the assembly", self.name))
        r = items[0].result
        if word in r.values:
            return r.values[word]
        from .asm import body_mass
        if word == "mass":
            ms = [body_mass(i) for i in items]
            if None in ms:
                raise PartdownError(tr("the mass of '{0}' is unknown", self.name))
            return Q(sum(ms), (0, 1, 0, 0, 0, 0))
        if word == "volume":
            return Q(sum(i.result.body.volume for i in items), (3, 0, 0, 0, 0, 0))
        if word == "count":
            return Q(len(items))
        m = re.fullmatch(r"([xyz])(min|max|size)?", word)
        if m:
            boxes = []
            for i in items:
                s = i.result.shape.copy()
                s.Placement = a.placements[i.label]
                boxes.append((s.BoundBox, s.CenterOfGravity if s.Solids else s.BoundBox.Center))
            ax = m.group(1).upper()
            lo, hi = min(getattr(b, ax + "Min") for b, _ in boxes), max(getattr(b, ax + "Max") for b, _ in boxes)
            v = {"min": lo, "max": hi, "size": hi - lo, None: sum(getattr(c, ax.lower()) for _, c in boxes) / len(boxes)}[m.group(2)]
            return Q(v, (1, 0, 0, 0, 0, 0))
        raise PartdownError(tr("'{0}.{1}' doesn't exist", self.name, word))


@dataclass
class Answer:
    factor: float
    target: float
    peak: float
    peak_at: tuple
    rim: float
    deflection: float
    max_deflection: float
    strength: float
    verdict: str
    notes: list = field(default_factory=list)
    solution: object = None


class StressTest:
    def __init__(self, project, name):
        self.project, self.name = project, name
        text = project.text(name)
        try:
            self.data = json.loads(text)
        except ValueError as e:
            raise PartdownError(tr("{0} is not a readable test: {1}", name, e)) from None
        if not isinstance(self.data, dict):
            raise PartdownError(tr("{0} is not a readable test", name))
        self.title = self.data.get("title") or name
        self.asm = None
        self.item = None
        self.folder = os.path.dirname(name)
        self._locate()

    # ------------------------------------------------------------ the part
    def _locate(self):
        """The part under test: a body of an assembly, or a part's file."""
        body = self.data.get("body") or self.data.get("part")
        p = self.project
        asms = [n for n, k, _ in p.files() if k == "assembly"]
        asms.sort(key=lambda n: (os.path.basename(n) != "main.asm", n))
        for n in asms:
            r = p.build(n)
            hit = [i for i in r.items if body and (i.label == body or i.use == body)]
            if hit:
                self.asm, self.item, self.result = r, hit[0], hit[0].result
                self.result_file = os.path.normpath(os.path.join(os.path.dirname(n), hit[0].file)).replace(os.sep, "/")
                return
        files = [n for n, k, _ in p.files() if k == "part"]
        want = f"{body}.part" if body else os.path.basename(self.name).replace(".test", ".part")
        for n in files:
            if os.path.basename(n) == want or not body and len(files) == 1:
                self.result, self.result_file = p.build(n), n
                self.asm = p.build(asms[0]) if asms else None
                return
        raise PartdownError(tr("the part '{0}' of this test is no longer in the project", body))

    def number(self, v, dims, what=tr("value")):
        """'−24000 N', '-20 kg * gravity' or a plain number, in base units."""
        if isinstance(v, (int, float)):
            return float(v)
        try:
            q = Evaluator(lambda n: None).ev(parse_expression(str(v)))
            return q.to(dims, what)
        except (SyntaxProblem, UnitError, AttributeError) as e:
            raise PartdownError(tr("{0} '{1}': {2}", what, v, e)) from None

    def vector(self, v, dims, what=tr("vector")):
        if not isinstance(v, (list, tuple)) or len(v) != 3:
            raise PartdownError(tr("{0}: three values are expected", what))
        return tuple(self.number(x, dims, what) for x in v)

    # ------------------------------------------------------------ faces
    def faces(self, entry):
        """Numbers of the part's faces for one of the test's names or points."""
        body = self.result.body
        if isinstance(entry, (list, tuple)):
            p = g.V(*self.vector(entry, (1, 0, 0, 0, 0, 0), "point"))
            import Part
            v = Part.Vertex(p)
            d = [f.distToShape(v)[0] for f in body.faces]
            i = min(range(len(d)), key=d.__getitem__)
            if d[i] < 0.05:
                return self._bore(i)
            # inside a hole: the wall around it
            for k, f in enumerate(body.faces):
                s = f.Surface
                if type(s).__name__ == "Cylinder":
                    t = (p - s.Center).dot(s.Axis)
                    off = (p - s.Center - s.Axis * t).Length
                    b = [(q.Point - s.Center).dot(s.Axis) for q in f.Vertexes]
                    if off < s.Radius and b and min(b) - 1e-6 <= t <= max(b) + 1e-6:
                        return self._bore(k)
            if d[i] < 0.02 * self.result.shape.BoundBox.DiagonalLength:
                return self._bore(i)
            raise PartdownError(tr("no face of the part passes through the point {0}", entry))
        m = re.match(r"(?:(.*?) )?(flat|hole|round|cone|curved|face|\w+) \[([-\d.,e]+)\] from \[([-\d.,e]+)\] to \[([-\d.,e]+)\]", entry)
        if not m:
            m2 = re.match(r"(?:(.*?) )?(\w+) from \[([-\d.,e]+)\] to \[([-\d.,e]+)\]", entry)
            if not m2:
                raise PartdownError(tr("face not understood: {0}", entry[:60]))
            feat, kind, lo, hi = m2.groups()
            nrm = None
        else:
            feat, kind, nrm, lo, hi = m.groups()
        lo, hi = ([float(x) for x in t.split(",")] for t in (lo, hi))
        nrm = [float(x) for x in nrm.split(",")] if nrm else None
        names = set((feat or "").split("."))
        cands = []
        for i, f in enumerate(body.faces):
            mine = {t.feat for t in body.tags[i]} | {n for t in body.tags[i] for n, _ in t.path}
            if feat and not {re.sub(r"\[\d+\]", "", x) for x in names} & mine:
                continue
            n = g.face_normal(f)
            if kind == "flat":
                if n is None or nrm and g.V(*nrm).dot(n) < 0.99:
                    continue
            elif kind == "hole":
                s = f.Surface
                if n is not None or not hasattr(s, "Axis") or nrm and abs(g.V(*nrm).dot(s.Axis)) < 0.99:
                    continue
            b = f.optimalBoundingBox(False, False) if hasattr(f, "optimalBoundingBox") else f.BoundBox
            err = sum(abs(x - y) for x, y in zip(lo + hi, (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)))
            cands.append((err, i))
        if not cands:
            raise PartdownError(tr("the face '{0}' that the test uses no longer exists", feat))
        err, i = min(cands)
        if kind == "hole":
            return self._bore(i)
        return [i]

    def _bore(self, i):
        """A cylinder cut into several faces counts as one."""
        faces = self.result.body.faces
        s = faces[i].Surface
        if type(s).__name__ != "Cylinder":
            return [i]
        out = []
        for k, f in enumerate(faces):
            q = f.Surface
            if type(q).__name__ == "Cylinder" and abs(q.Radius - s.Radius) < 1e-6 and q.Axis.cross(s.Axis).Length < 1e-6 and \
                    (q.Center - s.Center).cross(s.Axis).Length < 1e-5 and (k == i or f.distToShape(faces[i])[0] < 1e-6):
                out.append(k)
        return out

    def setup(self):
        """(clamps, forces) with the part's face numbers."""
        d = self.data
        L = (1, 0, 0, 0, 0, 0)
        clamps, forces = [], []
        for c in d.get("clamps", []):
            fs = []
            for e in c.get("faces", []):
                fs += [i for i in self.faces(e) if i not in fs]
            between = {}
            for ax, r in (c.get("between") or {}).items():
                between[ax] = tuple(self.number(x, L, "between") for x in r)
            clamps.append(fem.Clamp(c.get("name", tr("Support")), fs, between, bool(c.get("rests"))))
        for f in d.get("forces", []):
            fs = []
            for e in f.get("faces", []):
                fs += [i for i in self.faces(e) if i not in fs]
            kw = {}
            if "force" in f:
                kw["force"] = tuple(v / (1000 if isinstance(o, str) else 1)
                                    for v, o in zip(self.vector(f["force"], FORCE, "force"), f["force"]))
            if "pressure" in f:
                v = self.number(f["pressure"], STRESS, tr("pressure"))
                kw["pressure"] = v / (1000 if isinstance(f["pressure"], str) else 1)
            if "torque" in f:
                kw["torque"] = tuple(v / (1000 if isinstance(o, str) else 1)
                                     for v, o in zip(self.vector(f["torque"], TORQUE, tr("torque")), f["torque"]))
            for k in ("through", "spot"):
                if k in f:
                    kw[k] = self.vector(f[k], L, k)
            forces.append(fem.Force(f.get("name", tr("Load")), fs, **kw))
        if not clamps:
            raise PartdownError(tr("this test doesn't hold the part anywhere"))
        return clamps, forces

    # ------------------------------------------------------------ is it up to date?
    def material(self):
        m = self.data.get("material")
        if isinstance(m, dict):
            props = {}
            for k in ("modulus", "poisson", "yield", "ultimate", "density"):
                if k in m and m[k] != "part":
                    v = m[k]
                    props[k] = Evaluator(lambda n: None).ev(parse_expression(str(v))) if isinstance(v, str) else Q(v)
            out = lookup(m.get("name", ""), props)
            if m.get("density") == "part":
                out["density"] = (self.result.material or {}).get("density")
            return out
        return self.item.material if self.item is not None and self.item.material else self.result.material

    def inputs(self):
        """[(formula, value or None, error)]"""
        out = []

        def find(name):
            if name in ("abs", "min", "max", "gravity", "pi"):
                return None
            return _Part(self, name)
        for t in self.data.get("inputs", []) or []:
            try:
                v = Evaluator(find).ev(parse_expression(str(t)))
                out.append((t, bool(v) if isinstance(v, bool) else v.v, ""))
            except (PartdownError, UnitError, SyntaxProblem, AttributeError) as e:
                out.append((t, None, str(e)))
        return out

    def fingerprint(self):
        """What the answer depends on: the shape, its material, the test's own lines and its inputs."""
        s = self.result.shape
        m = self.material() or {}
        if s is None:
            raise PartdownError(tr("the part of this test has no material"))
        solid = s.Solids[0] if s.Solids else s
        shape = [len(s.Faces), round(self.result.body.volume, 3), round(s.Area, 3)]
        shape += [round(c, 4) for c in solid.CenterOfMass]
        shape += [float(f"{v:.6g}") for v in (solid.MatrixOfInertia.A11, solid.MatrixOfInertia.A22, solid.MatrixOfInertia.A33)]
        own = {k: v for k, v in self.data.items() if k not in ("title", "madeFor", "format", "partBox", "partUp", "partMaterial")}
        parts = {
            "shape": shape,
            "material": [m.get(k) for k in ("name", "modulus", "poisson", "yield", "ultimate", "density")],
            "settings": own,
            "inputs": [(t, float(f"{v:.9g}") if isinstance(v, float) else v) for t, v, _ in self.inputs()],
            "solver": SOLVER,
        }
        return {k: hashlib.sha1(json.dumps(v, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16] for k, v in parts.items()}

    def store(self):
        try:
            with open(os.path.join(self.project.folder, STORE), encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def record(self):
        return self.store().get(self.name)

    def status(self):
        """(state, reasons): `ok`, `stale` or `new`."""
        bad = [tr("'{0}': {1}", t, e) for t, v, e in self.inputs() if e]
        rec = self.record()
        if rec:
            now = self.fingerprint()
            words = {"shape": tr("the part's shape has changed"), "material": tr("the material has changed"),
                     "settings": tr("the test's settings have changed"), "inputs": tr("a dimension or a load that it depends on has changed"),
                     "solver": tr("the method of calculation has changed")}
            why = [words[k] for k, v in now.items() if rec["fingerprint"].get(k) != v]
            return ("stale", why + bad) if why or bad else ("ok", [])
        why = list(bad)
        d = self.data
        if d.get("partMaterial") and self.result.material and d["partMaterial"] != self.result.material.get("name"):
            why.append(tr("the material was {0}, it is now {1}", d['partMaterial'], self.result.material.get('name')))
        if d.get("partBox"):
            b = self.result.shape.optimalBoundingBox(False, False)
            now = (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)
            old = [float(x) for r in d["partBox"] for x in r]
            if max(abs(x - y) for x, y in zip(now, old)) > 0.12:
                why.append(tr("the part no longer has the same size"))
        loads = (d.get("madeFor") or {}).get("loads", "")
        for t, v, _ in self.inputs():
            m = re.search(re.escape(str(t)) + r" @ [^@;]*@ " + r"[^=;]*=(-?[\d.]+(?:e-?\d+)?)", loads)
            if m and isinstance(v, float) and "." in str(t):
                was = float(m.group(1))
                if abs(v - was) > 1e-6 * max(1, abs(was)):
                    why.append(tr("{0} was {1:g}, it is now {2:g}", t, was, v))
        if why:
            return "stale", why
        return ("made" if d.get("madeFor") else "new"), []

    # ------------------------------------------------------------ solving
    def solve(self, alive=None, say=None):
        """Two meshes, the second finer where the first has its peak. Store the answer."""
        say = say or (lambda t: None)
        m = self.material()
        if not m or not m.get("modulus"):
            raise PartdownError(tr("the part's material has no elastic modulus: give it on its 'material' line, for example (modulus: 200 GPa, yield: 250 MPa, density: 7850 kg/m3)"))
        d = self.data
        strong = stiff = 1.0
        for a in d.get("allowances", []) or []:
            strong *= float(a.get("strength", 1))
            stiff *= float(a.get("stiffness", 1))
        brittle = not m.get("yield")
        limit = m.get("yield") or m.get("ultimate")
        if not limit:
            raise PartdownError(tr("the material has neither a yield nor an ultimate strength"))
        limit *= strong
        clamps, forces = self.setup()
        shape = self.result.shape
        down = self.data.get("down") or None
        kw = dict(modulus=m["modulus"] * stiff, poisson=m.get("poisson") or 0.33, density=m.get("density") or 0, down=down, alive=alive)
        size = fem.mesh_size(shape)
        say(tr("First mesh and calculation…"))
        slender = shape.BoundBox.DiagonalLength > 8 * (shape.Volume / shape.BoundBox.DiagonalLength) ** 0.5
        a = fem.solve(shape, clamps, forces, size=size, buckling=slender, **kw)
        say(tr("Second calculation, finer where the stress is highest…"))
        edge = max(size * 2.5, 0.03 * shape.BoundBox.DiagonalLength)
        b = fem.solve(shape, clamps, forces, size=size * 0.8, fine=(a.peak_at, edge, size / 3.2), **kw)
        pa, pb = (a.peak_tension, b.peak_tension) if brittle else (a.peak, b.peak)
        notes = []
        rough = abs(pb - pa) > 0.12 * max(pb, 1e-9)
        if rough:
            notes.append(tr("the peak still changes with the mesh ({0:.3g} then {1:.3g} MPa): approximate value", pa, pb))
        peak = max(pb, 0.0)
        factor = limit / peak if peak > 1e-9 else math.inf
        if a.buckling is not None and a.buckling < factor:
            notes.append(tr("elastic buckling is what limits it (factor {0:.3g})", a.buckling))
            factor = a.buckling
        if b.rim_peak > 1.05 * peak:
            notes.append(tr("right at the edge of a support or a load, the calculation reads {0:.3g} MPa; this value depends on the mesh and is not used", b.rim_peak))
        if brittle:
            notes.append(tr("material without a yield strength: the largest tension is compared with the ultimate strength"))
        if any(isinstance(f, dict) and f.get("supports") is True for f in d.get("forces", [])):
            notes.append(tr("a load of this test stands in for a support ('supports'): it is applied as written, not adjusted"))
        if b.reaction > 0.02:
            notes.append(tr("the supports balance the loads only to within {0:.1f} %", b.reaction * 100))
        target = float(d.get("target", 1) or 1)
        lim = self.number(d["maxDeflection"], (1, 0, 0, 0, 0, 0), "maxDeflection") if d.get("maxDeflection") else None
        ok = factor >= target and (lim is None or b.deflection <= lim)
        verdict = "pass" if ok else "fail"
        if d.get("purpose") == "break":
            verdict = "breaks" if factor < 1 else "holds"
        elif d.get("purpose") == "may-fail":
            verdict = "measured"
        ans = Answer(factor, target, peak, tuple(float(x) for x in b.peak_at), b.rim_peak, b.deflection, lim, limit, verdict, notes, b)
        self.keep(ans)
        return ans

    def keep(self, ans):
        d = self.store()
        d[self.name] = {
            "fingerprint": self.fingerprint(), "factor": ans.factor if math.isfinite(ans.factor) else None, "target": ans.target,
            "peak_MPa": ans.peak, "peak_at": ans.peak_at, "rim_MPa": ans.rim, "deflection_mm": ans.deflection,
            "limit_mm": ans.max_deflection, "strength_MPa": ans.strength, "verdict": ans.verdict, "notes": ans.notes,
        }
        p = os.path.join(self.project.folder, STORE)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        write_text(p, json.dumps(d, ensure_ascii=False, indent=1) + "\n")


def all_status(project):
    """{test: (state, reasons)} for every .test of the project."""
    out = {}
    for n, k, _ in project.files():
        if k == "test":
            try:
                out[n] = StressTest(project, n).status()
            except PartdownError as e:
                out[n] = ("stale", [str(e)])
    return out


