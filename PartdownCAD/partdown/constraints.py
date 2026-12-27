# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sketch constraints: finds the values written with ~ so that every ``keep`` line holds."""
import math

import Part

from .errors import PartdownError, Unsupported
from .evalr import Word, as_deg, as_len, is_point, point
from .geom import V
from .lang import Attr, Bin, Call, Guess, Index, Name, walk
from .units import ANGLE, LENGTH, Q
from partdown.i18n import tr


def _pieces(b, sk, node, scope):
    idx = None
    n = node
    if isinstance(n, Index):
        idx = int(b.ev(n.index).v)
        n = n.obj
    if isinstance(n, Attr) and isinstance(n.obj, Name) and n.obj.id in sk.shapes:
        got = sk.shapes[n.obj.id].find(n.id, idx)
        if not got:
            raise PartdownError(tr("'{0}' doesn't exist in the sketch", b.doc.src(node)))
        return got[0].edge
    if isinstance(n, Name) and n.id in sk.shapes:
        return sk.shapes[n.id].pieces[0].edge
    v = b.ev(node)
    if is_point(v):
        return point(v)
    raise PartdownError(tr("'{0}' is neither a side nor a point", b.doc.src(node)))


def _ends(e):
    if isinstance(e, V):
        return e, e
    a, z = e.ParameterRange
    return e.valueAt(a), e.valueAt(z)


def _dir(e):
    a, z = _ends(e)
    d = z - a
    return d / (d.Length or 1)


def _center(e):
    if isinstance(e, V):
        return e
    return V(e.Curve.Center) if isinstance(e.Curve, Part.Circle) else None


def _dist(a, b):
    ca, cb = _center(a), _center(b)
    if ca is not None and cb is not None:
        return (ca - cb).Length
    if ca is None and cb is None:
        ca = _ends(a)[0]
    p, e = (ca, b) if ca is not None else (cb, a)
    q, _ = _ends(e)
    d = _dir(e)
    return abs(d.x * (p.y - q.y) - d.y * (p.x - q.x))


def _residuals(b, sk, keep):
    e = keep.expr
    if isinstance(e, Bin) and e.op == "==" and isinstance(e.a, Call):
        c, want = e.a, b.ev(e.b)
        ps = [_pieces(b, sk, x, None) for x in c.args]
        if c.name == "length":
            return [ps[0].Length - as_len(want)]
        if c.name == "radius":
            return [ps[0].Curve.Radius - as_len(want)]
        if c.name == "distance":
            return [_dist(*ps) - as_len(want)]
        if c.name == "angle":
            u, w = _dir(ps[0]), _dir(ps[1])
            a = math.degrees(math.acos(min(1, abs(u.dot(w)))))
            t = as_deg(want)
            return [(a - (180 - t if t > 90 else t)) * 0.2]
    if isinstance(e, Call):
        ps = [_pieces(b, sk, x, None) for x in e.args]
        k = e.name
        if k in ("horizontal", "vertical"):
            a, z = _ends(ps[0]) if len(ps) == 1 else (_center(ps[0]), _center(ps[1]))
            return [(z.y - a.y) if k == "horizontal" else (z.x - a.x)]
        if k in ("parallel", "perpendicular"):
            u, w = _dir(ps[0]), _dir(ps[1])
            return [10 * (u.x * w.y - u.y * w.x if k == "parallel" else u.dot(w))]
        if k == "tangent":
            c = [x for x in ps if _center(x) is not None]
            if len(c) == 2:
                d = (_center(ps[0]) - _center(ps[1])).Length
                r = [x.Curve.Radius for x in ps]
                return [min(d - sum(r), d - abs(r[0] - r[1]), key=abs)]
            other = ps[0] if c[0] is ps[1] else ps[1]
            return [_dist(other, _center(c[0])) - c[0].Curve.Radius]
        if k == "equal":
            if all(_center(x) is not None for x in ps):
                return [ps[0].Curve.Radius - ps[1].Curve.Radius]
            return [ps[0].Length - ps[1].Length]
        if k == "on":
            p = _center(ps[0]) or _ends(ps[0])[0]
            c = _center(ps[1])
            return [(p - c).Length - ps[1].Curve.Radius if c is not None else _dist(p, ps[1])]
        if k == "midpoint":
            p = _center(ps[0]) or _ends(ps[0])[0]
            a, z = _ends(ps[1])
            m = (a + z) / 2
            return [p.x - m.x, p.y - m.y]
        if k == "symmetric":
            p, q = (_center(x) or _ends(x)[0] for x in ps[:2])
            a, z = _ends(ps[2]) if len(ps) > 2 else (V(), V(0, 1, 0))
            d = (z - a) / ((z - a).Length or 1)
            m = (p + q) / 2 - a
            return [d.x * m.y - d.y * m.x, (q - p).dot(d)]
    raise Unsupported(tr("constraint not supported: keep {0}", b.doc.src(e)))


def solve(b, stmt, keeps):
    """Values of the guesses, by node id."""
    import numpy as np

    from .build import SketchValue
    nodes = [x for it in stmt.items if it.expr is not None for x in walk(it.expr) if isinstance(x, Guess)]
    if not nodes:
        raise PartdownError(tr("'keep' needs at least one approximate value, written with ~"))
    b.guesses = {}
    start = SketchValue(stmt.name, None)
    b.sketch_shapes(stmt, start, quiet=True)
    ids = list(b.guesses)
    x = np.array([b.guesses[i] for i in ids], float)
    scale = np.array([1.0 if abs(v) > 0.2 else 0.05 for v in x])

    def f(v):
        b.guesses = dict(zip(ids, v))
        sk = SketchValue(stmt.name, None)
        b.sketch_shapes(stmt, sk, quiet=True)
        b.scopes.append(sk.shapes)
        try:
            return np.array([r for k in keeps for r in _residuals(b, sk, k)])
        finally:
            b.scopes.pop()
    r = f(x)
    lam = 1e-3
    for _ in range(80):
        if np.abs(r).max() < 1e-9:
            break
        j = np.empty((len(r), len(x)))
        for i in range(len(x)):
            h = 1e-5 * scale[i]
            y = x.copy()
            y[i] += h
            j[:, i] = (f(y) - r) / h
        while lam < 1e9:
            step = np.linalg.solve(j.T @ j + lam * np.eye(len(x)), -j.T @ r)
            try:
                rn = f(x + step)
            except Exception:
                rn = None
            if rn is not None and np.linalg.norm(rn) < np.linalg.norm(r):
                x, r, lam = x + step, rn, max(lam / 10, 1e-12)
                break
            lam *= 10
        else:
            break
    if np.abs(r).max() > 1e-5:
        raise PartdownError(tr("the 'keep' constraints can't all hold together; review the ~ values"))
    b.guesses = None
    return dict(zip(ids, map(float, x)))
