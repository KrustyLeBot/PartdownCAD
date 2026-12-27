# SPDX-License-Identifier: LGPL-2.1-or-later
"""Physical quantities. Internal base units: mm, kg, s, A, K, rad."""
import math
import re
from partdown.i18n import tr

ZERO = (0, 0, 0, 0, 0, 0)
LENGTH = (1, 0, 0, 0, 0, 0)
MASS = (0, 1, 0, 0, 0, 0)
ANGLE = (0, 0, 0, 0, 0, 1)
FORCE = (1, 1, -2, 0, 0, 0)
STRESS = (-1, 1, -2, 0, 0, 0)
DENSITY = (-3, 1, 0, 0, 0, 0)
TEMPERATURE = (0, 0, 0, 0, 1, 0)


class UnitError(ValueError):
    pass


class Q:
    """A number with a physical dimension."""

    __slots__ = ("v", "d")

    def __init__(self, v, d=ZERO):
        self.v = float(v)
        self.d = tuple(d)

    def __repr__(self):
        return f"Q({self.v:g}, {self.d})"

    @staticmethod
    def of(x):
        if isinstance(x, Q):
            return x
        if isinstance(x, (int, float)):
            return Q(x)
        raise UnitError(tr("a number is expected here"))

    def _same(self, o, op):
        # a plain 0 fits any unit
        if self.d == o.d:
            return self.d
        if o.d == ZERO and o.v == 0:
            return self.d
        if self.d == ZERO and self.v == 0:
            return o.d
        raise UnitError(tr("incompatible units: {0} {1} {2}", dim_name(self.d), op, dim_name(o.d)))

    def __add__(self, o):
        o = Q.of(o)
        return Q(self.v + o.v, self._same(o, "+"))

    def __sub__(self, o):
        o = Q.of(o)
        return Q(self.v - o.v, self._same(o, "-"))

    def __mul__(self, o):
        o = Q.of(o)
        return Q(self.v * o.v, [a + b for a, b in zip(self.d, o.d)])

    def __truediv__(self, o):
        o = Q.of(o)
        if o.v == 0:
            raise UnitError(tr("division by zero"))
        return Q(self.v / o.v, [a - b for a, b in zip(self.d, o.d)])

    def __neg__(self):
        return Q(-self.v, self.d)

    def __pow__(self, n):
        return Q(self.v ** n, [a * n for a in self.d])

    def cmp_key(self, o, op="<"):
        o = Q.of(o)
        self._same(o, op)
        return self.v, o.v

    def to(self, dim, what=tr("value")):
        """Plain float in base units, checking the dimension. 0 fits any dimension."""
        if self.d == tuple(dim) or (self.d == ZERO and self.v == 0):
            return self.v
        raise UnitError(tr("{0}: {1} expected, got {2}", what, dim_name(dim), dim_name(self.d)))


_NAMES = {
    ZERO: tr("number without a unit"), LENGTH: tr("length (mm)"), ANGLE: tr("angle (deg)"), MASS: tr("mass (g)"),
    FORCE: tr("force (N)"), STRESS: tr("stress (MPa)"), DENSITY: tr("density (kg/m3)"),
    (2, 0, 0, 0, 0, 0): tr("area (mm2)"), (3, 0, 0, 0, 0, 0): tr("volume (mm3)"), TEMPERATURE: tr("temperature (K)"),
    (2, 1, -2, 0, 0, 0): tr("torque or energy (N m)"),
}


def dim_name(d):
    d = tuple(d)
    if d in _NAMES:
        return _NAMES[d]
    return tr("quantity ") + " ".join(f"{n}^{p}" for n, p in zip(("mm", "kg", "s", "A", "K", "rad"), d) if p)


def _q(v, *d):
    return Q(v, d)


_N = _q(1000, 1, 1, -2, 0, 0, 0)
_PA = _q(1e-3, -1, 1, -2, 0, 0, 0)
_M = _q(1000, 1, 0, 0, 0, 0, 0)
_J = _N * _M
_S = _q(1, 0, 0, 1, 0, 0, 0)
_W = _J / _S
_A = _q(1, 0, 0, 0, 1, 0, 0)
_V = _W / _A
_G = _q(1e-3, 0, 1, 0, 0, 0, 0)
_L = _q(1e6, 3, 0, 0, 0, 0, 0)
_LB = _q(0.45359237, 0, 1, 0, 0, 0, 0)
_IN = _q(25.4, 1, 0, 0, 0, 0, 0)
GRAVITY = Q(9806.65, (1, 0, -2, 0, 0, 0))

# units that accept SI prefixes
_PREFIXABLE = {
    "m": _M, "g": _G, "s": _S, "A": _A, "K": _q(1, 0, 0, 0, 0, 1, 0), "N": _N, "Pa": _PA, "W": _W, "V": _V,
    "J": _J, "Hz": Q(1) / _S, "Ah": _A * _S * 3600, "Wh": _W * _S * 3600, "L": _L, "l": _L, "F": _A * _S / _V,
    "H": _V * _S / _A, "ohm": _V / _A, "Ω": _V / _A, "T": _V * _S / (_M * _M), "C": _A * _S, "bar": _PA * 1e5,
    "Nm": _J, "Nms": _J * _S, "Ns": _N * _S,
}
_PREFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "c": 1e-2, "d": 1e-1, "k": 1e3,
           "M": 1e6, "G": 1e9}
_PLAIN = {
    "inch": _IN, "inches": _IN, "ft": _IN * 12, "foot": _IN * 12, "feet": _IN * 12, "yd": _IN * 36, "mil": _IN / 1000,
    "thou": _IN / 1000,
    "deg": Q(math.pi / 180, ANGLE), "°": Q(math.pi / 180, ANGLE), "rad": Q(1, ANGLE), "rev": Q(2 * math.pi, ANGLE),
    "turn": Q(2 * math.pi, ANGLE),
    "rpm": Q(2 * math.pi / 60, (0, 0, -1, 0, 0, 1)),
    "min": _S * 60, "h": _S * 3600, "hour": _S * 3600, "hours": _S * 3600, "day": _S * 86400, "days": _S * 86400,
    "week": _S * 604800, "weeks": _S * 604800, "month": _S * 2629800, "months": _S * 2629800,
    "year": _S * 31557600, "years": _S * 31557600,
    "lb": _LB, "lbs": _LB, "oz": _LB / 16, "t": _q(1000, 0, 1, 0, 0, 0, 0),
    "lbf": _LB * GRAVITY, "ozf": _LB * GRAVITY / 16, "kgf": _q(1, 0, 1, 0, 0, 0, 0) * GRAVITY,
    "gf": _G * GRAVITY, "psi": _LB * GRAVITY / (_IN * _IN), "ksi": _LB * GRAVITY / (_IN * _IN) * 1000,
    "atm": _PA * 101325, "mmHg": _PA * 133.322, "hp": _W * 745.699872, "cal": _J * 4.184, "kcal": _J * 4184,
    "gal": _L * 3.785411784, "qt": _L * 0.946352946, "pt": _L * 0.473176473, "cup": _L * 0.2365882365,
    "%": Q(0.01), "mAh": _A * _S * 3.6, "floz": _L * 0.0295735295625,
}
# affine temperature scales, value -> kelvin
_OFFSET = {"degC": (1.0, 273.15), "°C": (1.0, 273.15), "degF": (5 / 9, 459.67 * 5 / 9), "°F": (5 / 9, 459.67 * 5 / 9)}


def _atom(name):
    if name in _PLAIN:
        return _PLAIN[name]
    if name in _PREFIXABLE:
        return _PREFIXABLE[name]
    if name and name[0] in _PREFIX and name[1:] in _PREFIXABLE:
        return _PREFIXABLE[name[1:]] * _PREFIX[name[0]]
    if name in _OFFSET:
        return Q(_OFFSET[name][0], TEMPERATURE)
    return None


_ATOM_RE = re.compile(r"(°[CF]?|%|[A-Za-zµμΩ]+)(\d*)")
UNIT_RE = re.compile(r"(?:fl oz|(?:°[CF]?|%|[A-Za-zµμΩ]+)\d*(?:[/·-](?:°[CF]?|[A-Za-zµμΩ]+)\d*)*)")


def parse_unit(text):
    """Return the Q of one unit, or None when the text is not a unit."""
    if text == "fl oz":
        return _PLAIN["floz"]
    total = Q(1)
    sign = 1
    for part in re.split(r"([/·-])", text):
        if part == "/":
            sign = -1
            continue
        if part in ("·", "-"):
            sign = 1 if sign == 1 else -1
            continue
        m = _ATOM_RE.fullmatch(part)
        base = _atom(m.group(1)) if m else None
        if base is None:
            return None
        total = total * base ** (sign * int(m.group(2) or 1))
    return total


def quantity(value, unit):
    if unit in _OFFSET:
        k, off = _OFFSET[unit]
        return Q(value * k + off, TEMPERATURE)
    u = parse_unit(unit)
    if u is None:
        raise UnitError(tr("unknown unit: {0}", unit))
    return u * value


def fmt(x, digits=6):
    """Shortest usual decimal form of a float."""
    x = float(x)
    if abs(x) < 10 ** -digits:
        return "0"
    s = f"{x:.{digits}f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def length_text(mm, digits=4):
    s = fmt(mm, digits)
    return "0" if s == "0" else s + " mm"


def show(q):
    """Readable text of a quantity."""
    q = Q.of(q)
    table = {ZERO: (1, ""), LENGTH: (1, " mm"), ANGLE: (math.pi / 180, " deg"), MASS: (1e-3, " g"),
             FORCE: (1000, " N"), STRESS: (1e3, " MPa"), DENSITY: (1e-9, " kg/m3"),
             (2, 0, 0, 0, 0, 0): (1, " mm2"), (3, 0, 0, 0, 0, 0): (1, " mm3"), (2, 1, -2, 0, 0, 0): (1e6, " Nm"),
             TEMPERATURE: (1, " K")}
    if q.d in table:
        k, u = table[q.d]
        return fmt(q.v / k, 4) + u
    return fmt(q.v, 4) + " (" + dim_name(q.d) + ")"
