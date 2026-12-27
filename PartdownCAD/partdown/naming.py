# SPDX-License-Identifier: LGPL-2.1-or-later
"""From a face or an edge picked on the screen to the text that names it, such as `block.top`."""

from . import geom as g
from . import shapes2d as s2
from .errors import PartdownError
from .geom import DIRECTIONS
from .lang import SyntaxProblem, parse_expression
from .units import UnitError, fmt
from partdown.i18n import tr


def point_text(p, digits=3):
    out = []
    for c in p:
        s = fmt(round(c, digits), digits)
        out.append("0" if s == "0" else s + " mm")
    return "[" + ", ".join(out) + "]"


def evaluate(b, text):
    """Face numbers that a reference stands for, on the finished body."""
    try:
        v = b.ev(parse_expression(text))
        return v.sel().faces if hasattr(v, "sel") else []
    except (PartdownError, UnitError, SyntaxProblem, AttributeError, IndexError, ValueError):
        return []


def _candidates(b, i):
    body = b.body
    f = body.faces[i]
    n = g.face_normal(f)
    words = [w for w, d in DIRECTIONS.items() if n is not None and n.dot(d) > 1 - 1e-6]
    tags = sorted(body.tags[i], key=lambda t: (len(t.path), t.piece, str(t.idx)))
    for t in tags:
        head = "".join(f"{n}[{k}]." if k is not None else f"{n}." for n, k in t.path) + t.feat
        inst = head + (f"[{t.inst}]" if t.inst is not None else "")
        for w in words:
            yield f"{inst}.{w}"
        if t.role in ("side", "wall") and t.piece:
            piece = t.piece + (f"[{t.idx}]" if t.idx is not None else "")
            yield f"{inst}.{t.role}({piece})"
            for o in sorted(t.owners):
                yield f"{inst}.{t.role}({o}.{piece})"
                yield f"{inst}.{t.role}({o})"
        role = {"side": "sides", "wall": "wall"}.get(t.role, t.role)
        if role != "face":
            yield f"{inst}.{role}"
            yield f"{inst}.{role}s"
        yield inst
    p = point_text(g.inner_point(f))
    for t in tags:
        head = "".join(f"{n}[{k}]." if k is not None else f"{n}." for n, k in t.path) + t.feat
        inst = head + (f"[{t.inst}]" if t.inst is not None else "")
        for w in words:
            yield f"{inst}.{w}.near({p})"
        role = {"side": "sides", "wall": "walls"}.get(t.role, t.role)
        if role != "face":
            yield f"{inst}.{role}.near({p})"
        yield f"{inst}.near({p})"


def face_ref(b, i):
    """The shortest sure name of one face; '' if there is none."""
    seen = set()
    for c in _candidates(b, i):
        if c in seen:
            continue
        seen.add(c)
        if evaluate(b, c) == [i]:
            return c
    return ""


def faces_ref(b, idx):
    """Text for several faces."""
    idx = list(dict.fromkeys(idx))
    if len(idx) > 1:
        for t in {t.feat for i in idx for t in b.body.tags[i] if not t.path}:
            for r in ("sides", "walls", "wall", "top"):
                if sorted(evaluate(b, f"{t}.{r}")) == sorted(idx):
                    return f"{t}.{r}"
    names = [face_ref(b, i) for i in idx]
    if not all(names):
        raise PartdownError(tr("one of the chosen faces has no sure name; choose it another way"))
    return " + ".join(names)


def _edges_of(b, text):
    try:
        return b.ev(parse_expression(text)).edges
    except (PartdownError, UnitError, SyntaxProblem, AttributeError, IndexError, ValueError):
        return []


def edge_ref(b, edge):
    """Text for one edge: `edges(block.top, block.side(left))`."""
    for e, fs in b.body.edge_faces().values():
        if e.isSame(edge):
            break
    else:
        m = s2.mid(edge)
        found = [(e, fs) for e, fs in b.body.edge_faces().values() if (s2.mid(e) - m).Length < 1e-5]
        if not found:
            raise PartdownError(tr("this edge doesn't belong to the part"))
        e, fs = found[0]
    p = point_text(s2.mid(e), 4)
    names = [face_ref(b, i) for i in fs]
    tries = []
    if len(fs) == 2 and all(names):
        tries.append(f"edges({names[0]}, {names[1]})")
        tries.append(f"edges({names[0]}, {names[1]}, near: {p})")
    tries.append(f"edges(near: {p})")
    for t in tries:
        got = _edges_of(b, t)
        if len(got) == 1 and got[0].isSame(e):
            return t
    raise PartdownError(tr("this edge has no sure name; choose another, or two neighbouring faces"))


def edges_ref(b, edges):
    """One text for a set of edges: whole faces' outlines and pairs of features when they fit."""
    if len(edges) == 1:
        return edge_ref(b, edges[0])
    table = {e.hashCode(): (e, fs) for e, fs in b.body.edge_faces().values()}
    want = []
    for e in edges:
        k = next((k for k, (o, _) in table.items() if o.isSame(e)), None)
        if k is None:                # an edge from the 3D view is a copy
            m = s2.mid(e)
            k = next((k for k, (o, _) in table.items() if (s2.mid(o) - m).Length < 1e-5), None)
        if k is None:
            return None
        if k not in want:
            want.append(k)
    feats = sorted({t.feat for k in want for i in table[k][1] for t in b.body.tags[i] if not t.path})
    faces = {i for k in want for i in table[k][1]}
    tries = []
    for i in faces:
        r = face_ref(b, i)
        tries.append(f"edges({r})")
        for f in feats:
            for w in ("sides", "walls", "wall", "top", "bottom"):
                tries.append(f"edges({r}, {f}.{w})")
            tries.append(f"edges({r}, {f})")
    for f in feats:
        tries += [f"edges({f}, {w})" for w in ("vertical", "convex", "concave", "circular", "horizontal")]
        tries += [f"edges({f}.{w})" for w in ("top", "bottom")]

    def same(t):
        got = _edges_of(b, t)
        return len(got) == len(want) and all(any(e.isSame(table[k][0]) for k in want) for e in got)
    for t in tries:
        if same(t):
            return t
    if len(want) <= 24:
        # the outline of one face, with only some of its neighbours
        for i in sorted(faces):
            if all(i in table[k][1] and len(table[k][1]) == 2 for k in want):
                others = [next(j for j in table[k][1] if j != i) for k in want]
                a, bs = face_ref(b, i), [face_ref(b, j) for j in dict.fromkeys(others)]
                if a and all(bs):
                    t = f"edges({a}, {' + '.join(bs)})"
                    if same(t):
                        return t
    return None


