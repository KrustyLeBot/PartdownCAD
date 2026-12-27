# SPDX-License-Identifier: LGPL-2.1-or-later
"""The scenes of a .tab file, played: motors that follow the file's own formulas, and things that move, stretch or fade.

Nothing here is a physical simulation: no weight, contact or friction. What the file computes by its formulas (a force, an
elongation, a break) is what shows. What a scene asks for beyond that is listed in `Scene.missing`.
"""
import json
import math
import os
import re

import FreeCAD
import Part

from . import geom as g
from .errors import PartdownError
from .export import rgb
from .stresstest import _Part
from .units import ANGLE, GRAVITY, LENGTH, UNIT_RE, Q, UnitError, quantity, parse_unit
from partdown.i18n import tr

FORCE = (1, 1, -2, 0, 0, 0)
TIME = (0, 0, 1, 0, 0, 0)
STEP = 1 / 60           # s, the longest step of the formulas
V = FreeCAD.Vector

# ---------------------------------------------------------------- formulas
_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+)|([A-Za-z_]\w*(?:\[\d+\])?(?:\.[A-Za-z_]\w*)*)|(<=|>=|==|!=|[-+*/^(),<>]))")
_COMPARE = {"<": lambda a, b: a < b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b,
            "==": lambda a, b: a == b, "!=": lambda a, b: a != b}


def _tokens(text):
    out, pos = [], 0
    while text[pos:].strip():
        m = _TOKEN.match(text, pos)
        if not m:
            raise PartdownError(tr("the formula '{0}' can't be read", text))
        pos = m.end()
        if m.group(1):
            u = re.compile(r"\s*").match(text, pos).end()
            k = UNIT_RE.match(text, u)
            # "3 mm" has a unit, "3 * w" and "3 w" don't
            if k and parse_unit(k.group()) is not None:
                out.append(("n", quantity(float(m.group(1)), k.group())))
                pos = k.end()
            else:
                out.append(("n", Q(float(m.group(1)))))
        elif m.group(2):
            out.append(("w", m.group(2)))
        else:
            out.append(("o", m.group(3)))
    return out


class Formula:
    """A number, or a text such as ``if(x > 1 mm, 0 N, k * x)``, ready to be computed again and again."""

    def __init__(self, text):
        self.text = str(text)
        if isinstance(text, bool) or isinstance(text, (int, float)):
            q = Q(float(text))
            self.run = lambda env: q
            return
        if not isinstance(text, str):
            raise PartdownError(tr("the formula '{0}' can't be read", text))
        self.t, self.i = _tokens(text), 0
        self.run = self._compare()
        if self.i != len(self.t):
            raise PartdownError(tr("the formula '{0}' can't be read", text))

    def __call__(self, env):
        return self.run(env)

    def _accept(self, *ops):
        if self.i < len(self.t) and self.t[self.i][0] == "o" and self.t[self.i][1] in ops:
            self.i += 1
            return self.t[self.i - 1][1]
        return None

    def _need(self, op):
        if not self._accept(op):
            raise PartdownError(tr("the formula '{0}' can't be read", self.text))

    def _compare(self):
        a = self._sum()
        op = self._accept(*_COMPARE)
        if not op:
            return a
        b, f = self._sum(), _COMPARE[op]
        return lambda env: Q(float(f(*a(env).cmp_key(b(env), op))))

    def _sum(self):
        a = self._product()
        while op := self._accept("+", "-"):
            a = self._pair(op, a, self._product())
        return a

    def _product(self):
        a = self._sign()
        while op := self._accept("*", "/"):
            a = self._pair(op, a, self._sign())
        return a

    @staticmethod
    def _pair(op, a, b):
        if op == "+":
            return lambda env: a(env) + b(env)
        if op == "-":
            return lambda env: a(env) - b(env)
        if op == "*":
            return lambda env: a(env) * b(env)
        return lambda env: a(env) / b(env)

    def _sign(self):
        if self._accept("-"):
            a = self._sign()
            return lambda env: -a(env)
        self._accept("+")
        a = self._atom()
        if self._accept("^"):
            b = self._sign()
            return lambda env: a(env) ** b(env).to((0,) * 6, tr("exponent"))
        return a

    def _atom(self):
        if self._accept("("):
            a = self._compare()
            self._need(")")
            return a
        if self.i >= len(self.t) or self.t[self.i][0] == "o":
            raise PartdownError(tr("the formula '{0}' can't be read", self.text))
        kind, v = self.t[self.i]
        self.i += 1
        if kind == "n":
            return lambda env: v
        if self._accept("("):
            args = []
            if not self._accept(")"):
                args.append(self._compare())
                while self._accept(","):
                    args.append(self._compare())
                self._need(")")
            return self._function(v, args)
        return lambda env: env.get(v)

    def _function(self, name, args):
        n = {"if": 3, "clamp": 3, "abs": 1, "sqrt": 1, "sin": 1, "cos": 1, "tan": 1, "round": 1, "floor": 1, "ceil": 1, "exp": 1,
             "rose": 1, "fell": 1, "min": None, "max": None}.get(name, 0)
        if n == 0:
            raise PartdownError(tr("the function '{0}' is not known here", name))
        if n is not None and len(args) != n or not args:
            raise PartdownError(tr("the formula '{0}' can't be read", self.text))
        a = args[0]
        if name == "if":
            def choose(env):
                yes = a(env).v != 0
                other = args[2] if yes else args[1]
                try:
                    other(env)          # a `rose` in there must see its value too
                except (UnitError, PartdownError):
                    pass
                return args[1](env) if yes else args[2](env)
            return choose
        if name in ("min", "max"):
            best = min if name == "min" else max

            def extreme(env):
                qs = [f(env) for f in args]
                d = next((q for q in qs if q.v), qs[0])
                for q in qs:
                    q.cmp_key(d)
                return Q(best(q.v for q in qs), d.d)
            return extreme
        if name == "clamp":
            def clamp(env):
                x, lo, hi = (f(env) for f in args)
                x.cmp_key(lo)
                x.cmp_key(hi)
                return Q(min(max(x.v, lo.v), hi.v), x.d if x.v else hi.d if hi.v else lo.d)
            return clamp
        if name in ("rose", "fell"):
            key = object()

            def edge(env):
                now = a(env).v > 0
                before = env.edges.get(key, now)
                env.fresh[key] = now
                return Q(float(now and not before if name == "rose" else before and not now))
            return edge
        if name == "abs":
            return lambda env: Q(abs(a(env).v), a(env).d)
        if name == "sqrt":
            return lambda env: a(env) ** 0.5
        if name in ("sin", "cos", "tan"):
            f = getattr(math, name)
            return lambda env: Q(f(a(env).to(ANGLE, tr("angle"))))
        f = {"round": lambda x: math.floor(x + 0.5), "floor": math.floor, "ceil": math.ceil, "exp": math.exp}[name]
        return lambda env: Q(f(a(env).to((0,) * 6, name)))


# ---------------------------------------------------------------- texts with values in them
_KINDS = {"length": "mm", "distance": "m", "force": "N", "angle": "deg", "time": "s", "mass": "g", "torque": "Nm", "stress": "MPa",
          "pressure": "kPa", "speed": "mm/s", "spin": "rpm", "area": "mm2", "volume": "cm3", "power": "W", "voltage": "V", "current": "A"}


def shown_as(q, kind, digits=None):
    """A quantity as text; ``kind`` is such as "force (kN)"."""
    m = re.fullmatch(r"\s*(\w+)?\s*(?:\((.+)\))?\s*", kind or "")
    unit = m and (m.group(2) or _KINDS.get(m.group(1)))
    if not unit or parse_unit(unit) is None:
        return f"{q.v:.{3 if digits is None else digits}g}"
    v = q.v / parse_unit(unit).v
    if digits is None:
        digits = 0 if abs(v) >= 100 or v == 0 else 1 if abs(v) >= 10 else 2
    t = f"{v:.{digits}f}"
    if float(t) == 0:
        t = t.lstrip("-")
    return t.replace(".", tr(".")) + " " + unit


class Template:
    """``{F as force (kN):1}   {x as length (mm):2}``"""

    def __init__(self, text):
        self.parts = []
        for k, piece in enumerate(re.split(r"\{([^{}]*)\}", str(text))):
            if k % 2 == 0:
                self.parts.append(piece)
                continue
            m = re.fullmatch(r"(.*?)(?:\s+as\s+([^:]+))?(?::(\d+))?", piece.strip())
            self.parts.append((Formula(m.group(1)), m.group(2), int(m.group(3)) if m.group(3) else None))

    def __call__(self, env):
        return "".join(p if isinstance(p, str) else shown_as(p[0](env), p[1], p[2]) for p in self.parts)


# ---------------------------------------------------------------- the scene
def playable(text):
    """Whether a .tab file has scenes to play."""
    try:
        d = json.loads(text)
    except ValueError:
        return False
    return isinstance(d, dict) and isinstance(d.get("scenes"), list) and any(isinstance(s, dict) for s in d["scenes"])


class _Env:
    """The names that the formulas read."""

    def __init__(self, scene):
        self.scene = scene
        self.values = {}
        self.edges, self.fresh = {}, {}
        self.fixed = {}         # sizes of the design: they don't change while it plays
        self.busy = set()

    def get(self, name):
        if name in self.values:
            return self.values[name]
        s = self.scene
        if name in s.lets:
            if name in self.busy:
                raise PartdownError(tr("'{0}' depends on itself", name))
            self.busy.add(name)
            try:
                v = self.values[name] = s.lets[name](self)
            finally:
                self.busy.discard(name)
            return v
        if name in s.loop or name in s.names:
            return Q(0)                 # not computed yet: the first round starts from zero
        if name in s.asm.freedoms:
            return s.joint_value(name)
        if name == "gravity":
            return GRAVITY
        if name == "pi":
            return Q(math.pi)
        if name not in self.fixed:
            first, _, rest = name.partition(".")
            if not rest:
                raise PartdownError(tr("'{0}' is not defined", name))
            at = _Part(s, first)
            for w in rest.split("."):
                at = at.get_attr(w)
            self.fixed[name] = Q.of(at)
        return self.fixed[name]


class Prop:
    def __init__(self, name, data):
        self.name, self.on = name, data.get("on")
        self.at = FreeCAD.Placement()
        self.opacity = 1.0
        self.shapes = []        # (shape, colour, metal or not)
        self.ink = (0.1, 0.1, 0.1)
        self.panel = None       # (placement, width, height) of the face that a text goes on


class Mark:
    def __init__(self, name, at, toward, force, share):
        self.name, self.at, self.toward, self.force, self.share = name, at, toward, force, share


_KNOWN = {"title", "show", "format", "physics", "result", "place", "let", "design", "props", "camera", "ropes", "joints", "sliders",
          "electronics", "scenes", "about", "suggest", "duration", "expect", "inputs", "steps", "materials", "scaleProp", "floor"}


class Scene:
    """One scene. `advance` moves the time on; `placements`, `changes`, `screens` and `marks` then say what to show."""

    def __init__(self, project, name, number=0):
        self.name, self.missing = name, []
        try:
            data = json.loads(project.text(name))
        except ValueError as e:
            raise PartdownError(tr("{0} is not a readable file: {1}", name, e)) from None
        scenes = [s for s in data.get("scenes") or [] if isinstance(s, dict)] if isinstance(data, dict) else []
        if not scenes:
            raise PartdownError(tr("{0} has no scene to play", name))
        self.titles = [str(s.get("title") or tr("Scene {0}", i + 1)) for i, s in enumerate(scenes)]
        self.title = str(data.get("title") or name)
        self.data = d = self._merge(data, scenes[number])
        # the design
        asms = [n for n, k, _ in project.files() if k == "assembly"]
        asms.sort(key=lambda n: (os.path.dirname(n) != os.path.dirname(name), os.path.basename(n) != "main.asm", n))
        if not asms:
            raise PartdownError(tr("a scene needs an assembly, and this project has none"))
        self.file = asms[0]
        self.asm = project.build(self.file)
        self.item, self.result = True, self.asm         # what `_Part` asks for
        self.asm.solve({})
        self.duration = self._const(d.get("duration", 0), TIME)
        for k in d:
            if k not in _KNOWN:
                self._miss(k)
        self.sliders = [s for s in d.get("sliders") or [] if isinstance(s, dict) and s.get("id")]
        e = d.get("electronics") or {}
        self.lets = {k: Formula(v) for k, v in (d.get("let") or {}).items()}
        self.loop = {k: Formula(v) for k, v in (e.get("loop") or {}).items()}
        self.sensors = {}
        for k, v in (e.get("sensors") or {}).items():
            if isinstance(v, dict) and v.get("joint") in self.asm.freedoms:
                self.sensors[k] = v["joint"]
            else:
                self._miss(tr("sensor '{0}'", k))
        for k in e:
            if k not in ("sensors", "loop", "outputs"):
                self._miss(k)
        self._steps(d.get("steps") or [])
        self.names = {"time", "dt"} | set(self.sensors) | {s["id"] for s in self.sliders} | {s["set"] for s in self.steps if "set" in s} | \
            {k for k in e.get("sensors") or {}}
        self.env = _Env(self)
        self.settings = {}
        for s in self.sliders:
            v, top = self._value(s.get("value", 0)), self._value((s.get("range") or [0, 1])[1])
            self.settings[s["id"]] = v if v.v else Q(0, top.d)
        self._outputs(e.get("outputs") or [])
        self.props = {}
        for k, v in (d.get("props") or {}).items():
            if isinstance(v, dict):
                self._prop(k, v)
        glass = (d.get("design") or {}).get("finish") or {}
        self.finish = {k: v for k, v in glass.items() if v in ("glass", "clear")} if isinstance(glass, dict) else {}
        self.ropes = [r for r in d.get("ropes") or [] if isinstance(r, dict) and len(r.get("path") or []) >= 2]
        self.restart()

    @staticmethod
    def _merge(data, scene):
        out = {k: v for k, v in data.items() if k != "scenes"}
        for k, v in scene.items():
            if k in ("props", "let", "joints", "materials") and isinstance(v, dict) and isinstance(out.get(k), dict):
                both = dict(out[k])
                for n, x in v.items():
                    if x is None:
                        both.pop(n, None)
                    elif isinstance(x, dict) and isinstance(both.get(n), dict):
                        both[n] = {a: b for a, b in {**both[n], **x}.items() if b is not None}
                    else:
                        both[n] = x
                out[k] = both
            elif k != "title":
                out[k] = v
        return out

    def _miss(self, what):
        if what not in self.missing:
            self.missing.append(what)

    # ------------------------------------------------------------ values
    def _const(self, x, dim):
        return Formula(x)(_NoNames()).to(dim)

    def _value(self, x):
        return Formula(x)(self.env)

    def _length(self, x):
        return self._value(x).to(LENGTH, tr("length"))

    def _vector(self, v):
        return V(*(self._length(x) for x in v))

    def _angles(self, v):
        return V(*(math.degrees(self._value(x).to(ANGLE, tr("angle"))) for x in v or (0, 0, 0)))

    def _turn(self, v):
        return self._rotation(self._angles(v))

    @staticmethod
    def _rotation(a):
        """Angles about x, then y, then z."""
        r = FreeCAD.Rotation()
        for ax, x in zip((V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)), a):
            r = FreeCAD.Rotation(ax, x).multiply(r)
        return r

    # ------------------------------------------------------------ props
    def _prop(self, name, data):
        p = Prop(name, data)
        try:
            p.at = FreeCAD.Placement(self._vector(data.get("at") or (0, 0, 0)), self._turn(data.get("turn")))
            p.opacity = self._value(data.get("opacity", 1)).v
            if "shapes" not in data:
                self._miss(tr("ready-made object '{0}'", data.get("model", name)))
            for s in data.get("shapes") or []:
                shape = self._shape(s)
                if shape is None:
                    continue
                color = rgb(s.get("color"), (0.7, 0.72, 0.75))
                where = FreeCAD.Placement(self._vector(s.get("at") or (0, 0, 0)), self._turn(s.get("turn")))
                shape.transformShape(where.toMatrix(), True)
                p.shapes.append((shape, color, s.get("finish") in ("metal", "gloss")))
                if "box" in s and (s.get("text") or s.get("ink")):
                    x, y, z = (self._length(v) for v in s["box"])
                    p.panel = (where.multiply(FreeCAD.Placement(V(0, 0, z / 2 + 0.2), FreeCAD.Rotation())), x, y)
                    p.ink = rgb(s.get("ink"), p.ink)
                    if s.get("text"):
                        t = text_shape(str(s["text"]), x, y)
                        if t is not None:
                            t.transformShape(p.panel[0].toMatrix(), True)
                            p.shapes.append((t, p.ink, False))
        except (UnitError, PartdownError, ValueError, TypeError, Part.OCCError) as e:
            self._miss(tr("object '{0}' ({1})", name, e))
        self.props[name] = p

    def _shape(self, s):
        if "box" in s:
            x, y, z = (self._length(v) for v in s["box"])
            b = Part.makeBox(x, y, z, V(-x / 2, -y / 2, -z / 2))
            r = min(self._length(s.get("round", 0)), 0.49 * min(x, y, z))
            if r > 0:
                try:
                    b = b.makeFillet(r, b.Edges)
                except Part.OCCError:
                    pass
            return b
        if "cylinder" in s:
            d, h = (self._length(v) for v in s["cylinder"][:2])
            return Part.makeCylinder(d / 2, h, V(0, 0, -h / 2))
        if "sphere" in s:
            d = s["sphere"]
            return Part.makeSphere(self._length(d[0] if isinstance(d, list) else d) / 2)
        if "lathe" in s:
            pts = [V(self._length(r), 0, self._length(z)) for r, z in s["lathe"]]
            if pts[0].x > 1e-6 or pts[-1].x > 1e-6:
                pts = [V(0, 0, pts[0].z), *pts, V(0, 0, pts[-1].z)]
            return self._polygon(pts).revolve(V(), V(0, 0, 1), 360)
        if "prism" in s:
            w = self._length(s.get("width", "1 mm"))
            return self._polygon([V(self._length(x), -w / 2, self._length(z)) for x, z in s["prism"]]).extrude(V(0, w, 0))
        self._miss(tr("shape {0}", ", ".join(k for k in s if k not in ("at", "turn", "color", "finish", "material", "ghost", "round"))))
        return None

    @staticmethod
    def _polygon(pts):
        pts = [p for i, p in enumerate(pts) if (p - pts[i - 1]).Length > 1e-7]
        return Part.Face(Part.makePolygon([*pts, pts[0]]))

    # ------------------------------------------------------------ what happens
    def _steps(self, steps):
        self.steps = []
        for s in steps:
            if not isinstance(s, dict):
                continue
            s = dict(s, t=self._const(s.get("t", 0), TIME), **{"for": self._const(s.get("for", 0), TIME)})
            if s.get("carry") == "design" or "set" in s:
                self.steps.append(s)
            else:
                self._miss(tr("step '{0}'", next((k for k in s if k not in ("t", "for", "button")), "?")))
        self.steps.sort(key=lambda s: s["t"])
        # a button plays its step, and those after it up to the next button
        self.buttons = []
        for i, s in enumerate(self.steps):
            if s.get("button"):
                end = next((j for j in range(i + 1, len(self.steps)) if self.steps[j].get("button")), len(self.steps))
                self.buttons.append((str(s["button"]), self.steps[i:end]))

    def _outputs(self, outputs):
        self.motors, self.moves, self.texts, self.arrows = [], [], [], []

        def f(o, k, default):
            v = o.get(k, default)
            return [Formula(x) for x in v] if isinstance(v, list) else Formula(v)
        for o in outputs:
            if not isinstance(o, dict):
                continue
            if o.get("motor") in self.asm.freedoms and ("to" in o or "speed" in o):
                self.motors.append((o["motor"], Formula(o["to"]) if "to" in o else None, Formula(o["speed"]) if "speed" in o else None))
            elif "change" in o:
                self.moves.append((o["change"], f(o, "opacity", 1) if "opacity" in o else None, f(o, "scale", [1, 1, 1]), f(o, "shift", [0, 0, 0])))
                for k in o:
                    if k not in ("change", "opacity", "scale", "shift"):
                        self._miss(tr("change of '{0}'", k))
            elif "screen" in o and "text" in o:
                self.texts.append((o["screen"], Template(o["text"])))
            elif "mark" in o and "force" in o:
                self.arrows.append((str(o["mark"]), o.get("at") or [0, 0, 0], Formula(o["force"]), f(o, "toward", [0, 0, 1]),
                                    Formula(o["most"]) if "most" in o else None, Formula(o.get("when", 1))))
            else:
                self._miss(tr("output '{0}'", next(iter(o), "?")))

    def restart(self):
        self.time = 0.0
        self.joints = {n: q for n, q in self.asm.defaults().items()}
        self.flags = {s["set"]: Q(0) for s in self.steps if "set" in s}
        self.pose = (V(), V())      # where the design is, and its angles
        self.queue = [(s["t"], s) for s in self.steps]
        self.doing = []             # (start, step, where the design was)
        self.touched = False
        self.env.edges, self.env.fresh, self.env.values = {}, {}, {}
        self.advance(0)

    def joint_value(self, n):
        return Q(self.joints[n], LENGTH if self.asm.freedoms[n].kind == "t" else ANGLE)

    def set(self, name, q):
        """The person moves a slider: from then on the scene waits for them."""
        self.settings[name] = q if q.v else Q(0, self.settings[name].d)
        self.touched = True
        self.queue = [(t, s) for t, s in self.queue if t <= self.time]

    def press(self, k):
        self.touched = True
        steps = self.buttons[k][1]
        self.queue = sorted(((self.time + s["t"] - steps[0]["t"], s) for s in steps), key=lambda x: x[0])

    def over(self):
        return self.time >= self.duration and not self.touched

    def advance(self, dt):
        n = max(1, math.ceil(dt / STEP - 1e-9))
        for _ in range(n):
            self._step(dt / n)
        self._show()

    def _step(self, dt):
        self.time += dt
        while self.queue and self.queue[0][0] <= self.time:
            t, s = self.queue.pop(0)
            if "set" in s:
                self.flags[s["set"]] = self._value(s.get("to", 1))
            else:
                self.doing = [(t, s, self.pose)]
        for start, s, before in self.doing:
            k = min(1.0, (self.time - start) / s["for"]) if s["for"] > 0 else 1.0
            k = k * k * (3 - 2 * k)
            to = s.get("to") or (0, 0, 0)
            goal = (self._vector(to if len(to) == 3 else to[1:]), self._angles(s.get("turn")))
            self.pose = tuple(a + (b - a) * k for a, b in zip(before, goal))
        e = self.env
        old = e.values
        e.values = {k: old[k] for k in self.loop if k in old}
        e.values.update(self.settings)
        e.values.update(self.flags)
        e.values["time"], e.values["dt"] = Q(self.time, TIME), Q(dt, TIME)
        for k, j in self.sensors.items():
            e.values[k] = self.joint_value(j)
        for k, f in self.loop.items():
            e.values[k] = f(e)
        for n, to, speed in self.motors:
            fr = self.asm.freedoms[n]
            dim = LENGTH if fr.kind == "t" else ANGLE
            v = self.joints[n]
            rate = speed(e).to(tuple(a - b for a, b in zip(dim, TIME)), tr("speed")) if speed else math.inf
            if to is None:
                v += rate * dt
            else:
                gap = to(e).to(dim, tr("position")) - v
                v += gap if abs(gap) <= abs(rate) * dt else math.copysign(abs(rate) * dt, gap)
            if fr.low is not None:
                v = min(max(v, fr.low), fr.high)
            self.joints[n] = v
        e.edges = {**e.edges, **e.fresh}

    # ------------------------------------------------------------ what to show
    def label(self, name):
        """The body that a name means: `tube`, `connectors[0]`, or the first of several copies."""
        return next((i.label for i in self.asm.items if i.label == name), None) or \
            next((i.label for i in self.asm.items if i.use == name), None)

    def where(self, name, seen=()):
        if name in (None, "world"):
            return FreeCAD.Placement()
        if name in ("design", "all"):
            return self.turn
        if name in self.props and name not in seen:
            p = self.props[name]
            return self.where(p.on, (*seen, name)).multiply(p.at)
        lb = self.label(name)
        if lb is None:
            raise PartdownError(tr("'{0}' is not in the scene", name))
        return self.placements[lb]

    def point(self, p):
        if isinstance(p[0], str) and len(p) == 4:
            return self.where(p[0]).multVec(self._vector(p[1:]))
        return self._vector(p)

    def _show(self):
        e = self.env
        self.turn = FreeCAD.Placement(self.pose[0], self._rotation(self.pose[1]))
        self.asm.solve(self.joints)
        self.placements = {k: self.turn.multiply(p) for k, p in self.asm.placements.items()}
        self.changes = {}
        for name, opacity, scale, shift in self.moves:
            o = min(1.0, max(0.0, opacity(e).v)) if opacity else None
            keys = [name] if name in self.props else [i.label for i in self.asm.items if name in (i.label, i.use)]
            for k in keys:
                self.changes[k] = (o, tuple(f(e).v for f in scale), tuple(f(e).to(LENGTH, tr("length")) for f in shift))
        self.screens = [(n, t(e)) for n, t in self.texts]
        self.marks = []
        for name, at, force, toward, most, when in self.arrows:
            if when(e).v:
                f = force(e)
                d = V(*(x(e).v for x in toward))
                top = most(e).v if most else 0
                self.marks.append(Mark(name, self.point(at), d.normalize() if d.Length else d, f, min(1.0, abs(f.v) / top) if top else 0.5))

    @staticmethod
    def _sag(across, up, long, count=24):
        """How low the middle of a parabola hangs under its chord, for this length."""
        def length(sag):
            zs = [up * i / count - 4 * sag * i / count * (1 - i / count) for i in range(count + 1)]
            return sum(math.hypot(across / count, b - a) for a, b in zip(zs, zs[1:]))
        low, high = 0.0, long
        for _ in range(20):
            mid = (low + high) / 2
            low, high = (mid, high) if length(mid) < long else (low, mid)
        return low

    def rope_points(self, r, count=24):
        """A hanging cable: a parabola of the right length, that lies on the floor where it would go through it."""
        out = []
        ends = [self.point(p) for p in r["path"]]
        radius = self._length(r.get("d", "4 mm")) / 2
        total = self._length(r["length"]) if "length" in r else 0
        straight = sum((b - a).Length for a, b in zip(ends, ends[1:])) or 1
        for a, b in zip(ends, ends[1:]):
            flat = (b - a).Length
            long = max(flat, total * flat / straight)
            sag = self._sag(math.hypot(b.x - a.x, b.y - a.y), b.z - a.z, long) if long > flat * 1.0001 else 0.0
            for i in range(count + 1):
                k = i / count
                p = a + (b - a) * k - V(0, 0, 4 * sag * k * (1 - k))
                p.z = max(p.z, min(radius, a.z, b.z))
                if i or not out:
                    out.append(p)
        return out, radius


class _NoNames:
    edges, fresh = {}, {}

    @staticmethod
    def get(name):
        raise PartdownError(tr("'{0}' is not defined", name))


# ---------------------------------------------------------------- texts on the props
_glyphs = {}


def glyph(ch):
    """(outline of one letter as a shape or None, width that it takes), for capitals 1 mm high."""
    if ch not in _glyphs:
        from .shapes2d import FONT_DIR, FONTS

        def wires(s):
            return Part.makeWireString(s, FONT_DIR + "/", FONTS["bold"], 1 / 0.729, 0)
        # the width: how far it pushes the next letter
        a, b = wires("HH"), wires("H" + ch + "H")
        w = Part.makeCompound(b[-1]).BoundBox.XMin - Part.makeCompound(a[-1]).BoundBox.XMin
        own = wires(ch)[0] if ch.strip() else []
        _glyphs[ch] = (Part.makeFace(own, "Part::FaceMakerBullseye") if own else None, w)
    return _glyphs[ch]


def layout(text, width, height):
    """[(letter, x)], size of the capitals, to write a line centred in a box of this size."""
    out, x = [], 0.0
    for ch in text:
        out.append((ch, x))
        x += glyph(ch)[1]
    size = min(0.5 * height, 0.9 * width / x) if x > 0 else 0
    return out, x, size


def text_shape(text, width, height):
    letters, total, size = layout(text, width, height)
    out = []
    for ch, x in letters:
        s = glyph(ch)[0]
        if s is None:
            continue
        s = s.copy()
        s.scale(size)
        s.translate(V((x - total / 2) * size, -size / 2, 0))
        out.append(s)
    return Part.makeCompound(out) if out else None
