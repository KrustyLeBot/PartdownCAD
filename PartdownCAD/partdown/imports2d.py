# SPDX-License-Identifier: LGPL-2.1-or-later
"""Outlines of SVG and DXF files, for sketches."""
import math
import re
import xml.etree.ElementTree as ET

import FreeCAD
import Part

from . import shapes2d as s2
from .errors import PartdownError
from .evalr import as_len, as_num, point
from .geom import V
from partdown.i18n import tr


def load(b, path, n):
    low = path.lower()
    if low.endswith(".svg"):
        wires = _svg(path)
    elif low.endswith(".dxf"):
        wires = _dxf(path, b.kw(n, "layer"))
    else:
        raise PartdownError(tr("import in a sketch: an SVG or DXF file is expected"))
    if "color" in n.kwargs or (low.endswith(".svg") and "layer" in n.kwargs):
        b.warn(tr("import: an SVG's 'layer:' and 'color:' have no effect here, the whole drawing is used"))
    wires = [w for w in wires if w.isClosed()]
    if not wires:
        raise PartdownError(tr("no closed outline in this file"))
    shape = Part.makeFace(wires, "Part::FaceMakerBullseye")
    k = 25.4 if b.kw(n, "unit") == "inch" else 1.0
    bb = shape.BoundBox
    if "width" in n.kwargs:
        k = b.kw(n, "width", None, as_len) / bb.XLength
    elif "height" in n.kwargs:
        k = b.kw(n, "height", None, as_len) / bb.YLength
    elif "scale" in n.kwargs:
        k *= b.kw(n, "scale", None, as_num)
    m = FreeCAD.Matrix()
    if "at" in n.kwargs:
        c = bb.Center
        m.move(V(-c.x, -c.y, 0))
    m.scale(k, k, 1)
    if "at" in n.kwargs:
        m.move(point(b.kw(n, "at")))
    out = []
    for f in shape.Faces:
        f = f.scaled(k, V()) if k != 1 else f
        out.append(f)
    shift = V()
    if "at" in n.kwargs:
        shift = point(b.kw(n, "at")) - V(bb.Center.x * k, bb.Center.y * k, 0)
    faces = []
    for f in out:
        f = f.copy()
        f.translate(shift)
        faces.append(s2.up(f))
    es = [e for f in faces for e in f.Edges]
    return s2.Shape2D(faces, [s2.Piece(e, "edge", i) for i, e in enumerate(es)])


# ---------------------------------------------------------------- SVG
_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_UNIT = {"mm": 1, "cm": 10, "in": 25.4, "px": 25.4 / 96, "pt": 25.4 / 72, "pc": 25.4 / 6, "": 25.4 / 96}


def _size(t):
    m = re.fullmatch(r"\s*([\d.eE+-]+)\s*([a-z%]*)\s*", t or "")
    return float(m.group(1)) * _UNIT[m.group(2)] if m and m.group(2) in _UNIT else None


def _mat(t):
    m = (1, 0, 0, 1, 0, 0)
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", t or ""):
        a = [float(x) for x in _NUM.findall(args)]
        if name == "matrix":
            k = tuple(a)
        elif name == "translate":
            k = (1, 0, 0, 1, a[0], a[1] if len(a) > 1 else 0)
        elif name == "scale":
            k = (a[0], 0, 0, a[1] if len(a) > 1 else a[0], 0, 0)
        elif name == "rotate":
            r = math.radians(a[0])
            c, s = math.cos(r), math.sin(r)
            k = (c, s, -s, c, 0, 0)
            if len(a) > 2:
                k = _mul(_mul((1, 0, 0, 1, a[1], a[2]), k), (1, 0, 0, 1, -a[1], -a[2]))
        else:
            continue
        m = _mul(m, k)
    return m


def _mul(p, q):
    a, b, c, d, e, f = p
    g, h, i, j, k, l_ = q
    return (a * g + c * h, b * g + d * h, a * i + c * j, b * i + d * j, a * k + c * l_ + e, b * k + d * l_ + f)


def _svg(path):
    root = ET.parse(path).getroot()
    vb = [float(x) for x in _NUM.findall(root.get("viewBox", ""))]
    w, h = _size(root.get("width")), _size(root.get("height"))
    if not vb:
        vb = [0, 0, (w or 100) / _UNIT[""], (h or 100) / _UNIT[""]]
    k = (w / vb[2]) if w else ((h / vb[3]) if h else _UNIT[""])
    page = (k, 0, 0, -k, -vb[0] * k, (vb[1] + vb[3]) * k)
    out = []

    def go(el, m):
        tag = el.tag.split("}")[-1]
        if tag in ("defs", "clipPath", "mask", "symbol") or el.get("display") == "none":
            return
        m = _mul(m, _mat(el.get("transform")))

        def num(name, d=0.0):
            v = _NUM.findall(el.get(name, ""))
            return float(v[0]) if v else d
        loops = []
        if tag == "path":
            loops = _path(el.get("d", ""))
        elif tag == "rect":
            x, y, ww, hh = num("x"), num("y"), num("width"), num("height")
            loops = [[(x, y), (x + ww, y), (x + ww, y + hh), (x, y + hh)]]
        elif tag in ("circle", "ellipse"):
            rx, ry = (num("r"),) * 2 if tag == "circle" else (num("rx"), num("ry"))
            loops = [[(num("cx") + rx * math.cos(2 * math.pi * i / 72), num("cy") + ry * math.sin(2 * math.pi * i / 72))
                      for i in range(72)]]
        elif tag == "polygon":
            v = [float(x) for x in _NUM.findall(el.get("points", ""))]
            loops = [list(zip(v[::2], v[1::2]))]
        for lp in loops:
            pts = [V(m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5], 0) for x, y in lp]
            keep = [p for i, p in enumerate(pts) if i == 0 or (p - pts[i - 1]).Length > 1e-5]
            if len(keep) > 2 and (keep[0] - keep[-1]).Length < 1e-5:
                keep.pop()
            if len(keep) > 2:
                out.append(Part.makePolygon(keep + [keep[0]]))
        for c in el:
            go(c, m)
    go(root, page)
    return out


def _path(d):
    toks = re.findall(r"[MmLlHhVvCcSsQqTtAaZz]|" + _NUM.pattern, d)
    i, cur, start, loops, pts = 0, (0, 0), (0, 0), [], []
    cmd, last = "", None

    def take(k):
        nonlocal i
        v = [float(x) for x in toks[i:i + k]]
        i += k
        return v
    while i < len(toks):
        if re.match(r"[A-Za-z]", toks[i]) and toks[i] not in ("e", "E"):
            cmd = toks[i]
            i += 1
        rel = cmd.islower()
        c = cmd.upper()
        x0, y0 = cur

        def ab(v):
            return [(v[j] + (x0 if rel else 0), v[j + 1] + (y0 if rel else 0)) for j in range(0, len(v), 2)]
        if c == "M":
            if len(pts) > 1:
                loops.append(pts)
            cur = ab(take(2))[0]
            start, pts = cur, [cur]
            cmd = "l" if rel else "L"
        elif c == "Z":
            if len(pts) > 1:
                loops.append(pts)
            cur, pts = start, [start]
        elif c in "LHV":
            if c == "L":
                cur = ab(take(2))[0]
            elif c == "H":
                v = take(1)[0]
                cur = (v + (x0 if rel else 0), y0)
            else:
                v = take(1)[0]
                cur = (x0, v + (y0 if rel else 0))
            pts.append(cur)
        elif c in "CSQT":
            if c == "C":
                a, b, e = ab(take(6))
            elif c == "S":
                b, e = ab(take(4))
                a = (2 * x0 - last[0], 2 * y0 - last[1]) if last else cur
            else:
                if c == "Q":
                    q, e = ab(take(4))
                else:
                    e = ab(take(2))[0]
                    q = (2 * x0 - last[0], 2 * y0 - last[1]) if last else cur
                a = (x0 + 2 / 3 * (q[0] - x0), y0 + 2 / 3 * (q[1] - y0))
                b = (e[0] + 2 / 3 * (q[0] - e[0]), e[1] + 2 / 3 * (q[1] - e[1]))
            for j in range(1, 13):
                t = j / 12
                u = 1 - t
                pts.append(tuple(u ** 3 * p0 + 3 * u * u * t * p1 + 3 * u * t * t * p2 + t ** 3 * p3
                                 for p0, p1, p2, p3 in zip(cur, a, b, e)))
            last = q if c in "QT" else b
            cur = e
            continue
        elif c == "A":
            rx, ry, rot, big, sweep, x, y = take(7)
            e = (x + (x0 if rel else 0), y + (y0 if rel else 0))
            pts += _arc(cur, e, abs(rx), abs(ry), math.radians(rot), big, sweep)
            cur = e
        else:
            break
        last = None
    if len(pts) > 2:
        loops.append(pts)
    return loops


def _arc(a, b, rx, ry, phi, big, sweep):
    if rx == 0 or ry == 0 or a == b:
        return [b]
    c, s = math.cos(phi), math.sin(phi)
    dx, dy = (a[0] - b[0]) / 2, (a[1] - b[1]) / 2
    x, y = c * dx + s * dy, -s * dx + c * dy
    k = x * x / rx ** 2 + y * y / ry ** 2
    if k > 1:
        rx, ry = rx * math.sqrt(k), ry * math.sqrt(k)
    q = max(0, (rx * ry) ** 2 - (rx * y) ** 2 - (ry * x) ** 2) / ((rx * y) ** 2 + (ry * x) ** 2)
    q = math.sqrt(q) * (-1 if bool(big) == bool(sweep) else 1)
    cx, cy = q * rx * y / ry, -q * ry * x / rx
    t0 = math.atan2((y - cy) / ry, (x - cx) / rx)
    t1 = math.atan2((-y - cy) / ry, (-x - cx) / rx)
    d = t1 - t0
    if sweep and d < 0:
        d += 2 * math.pi
    if not sweep and d > 0:
        d -= 2 * math.pi
    ox, oy = c * cx - s * cy + (a[0] + b[0]) / 2, s * cx + c * cy + (a[1] + b[1]) / 2
    n = max(4, int(abs(d) / math.radians(5)))
    out = []
    for i in range(1, n + 1):
        t = t0 + d * i / n
        u, v = rx * math.cos(t), ry * math.sin(t)
        out.append((c * u - s * v + ox, s * u + c * v + oy))
    out[-1] = b
    return out


# ---------------------------------------------------------------- DXF
def _dxf(path, layer=None):
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = [x.rstrip("\r\n") for x in f]
    pairs = [(int(a), b.strip()) for a, b in zip(lines[::2], lines[1::2]) if a.strip().lstrip("-").isdigit()]
    edges, wires = [], []
    i, section = 0, ""
    ents, cur = [], None
    for code, val in pairs:
        if code == 0:
            cur = None
            if val == "SECTION":
                section = "?"
            elif val == "ENDSEC":
                section = ""
            elif section == "ENTITIES":
                cur = [val, []]
                ents.append(cur)
        elif code == 2 and section == "?":
            section = val
        elif cur is not None:
            cur[1].append((code, val))
    poly = None
    for kind, data in ents:
        d = {}
        for c, v in data:
            d.setdefault(c, []).append(v)
        if layer and d.get(8, [""])[0] != layer:
            continue

        def num(c, k=0, default=0.0):
            return float(d[c][k]) if c in d and len(d[c]) > k else default
        if kind == "LINE":
            a, z = V(num(10), num(20), 0), V(num(11), num(21), 0)
            if (a - z).Length > 1e-7:
                edges.append(Part.LineSegment(a, z).toShape())
        elif kind == "CIRCLE":
            wires.append(Part.Wire([Part.Circle(V(num(10), num(20), 0), V(0, 0, 1), num(40)).toShape()]))
        elif kind == "ARC":
            c, r = V(num(10), num(20), 0), num(40)
            a, z = num(50), num(51)
            if z <= a:
                z += 360
            edges.append(Part.ArcOfCircle(Part.Circle(c, V(0, 0, 1), r), math.radians(a), math.radians(z)).toShape())
        elif kind == "LWPOLYLINE":
            pts, k = [], None
            for c, v in data:
                if c == 10:
                    k = [float(v), 0.0, 0.0]
                    pts.append(k)
                elif c == 20 and k:
                    k[1] = float(v)
                elif c == 42 and k:
                    k[2] = float(v)
            edges += _poly(pts, int(num(70)) & 1)
        elif kind == "POLYLINE":
            poly = ([], int(num(70)) & 1)
        elif kind == "VERTEX" and poly:
            poly[0].append([num(10), num(20), num(42)])
        elif kind == "SEQEND" and poly:
            edges += _poly(*poly)
            poly = None
        elif kind == "SPLINE":
            ps = [V(float(x), float(y), 0) for x, y in zip(d.get(10, []), d.get(20, []))]
            knots = [float(x) for x in d.get(40, [])]
            deg = int(num(71, 0, 3))
            ks = sorted(set(knots))
            ms = [knots.count(x) for x in ks]
            c = Part.BSplineCurve()
            c.buildFromPolesMultsKnots(ps, ms, ks, False, deg)
            edges.append(c.toShape())
    if edges:
        wires += [Part.Wire(gp) for gp in Part.sortEdges(edges)]
    return wires


def _poly(pts, closed):
    out = []
    n = len(pts)
    for i in range(n if closed else n - 1):
        (x0, y0, k), (x1, y1, _) = pts[i], pts[(i + 1) % n]
        a, z = V(x0, y0, 0), V(x1, y1, 0)
        if (a - z).Length < 1e-7:
            continue
        if abs(k) < 1e-9:
            out.append(Part.LineSegment(a, z).toShape())
        else:
            m = (a + z) / 2
            u = (z - a)
            out.append(Part.Arc(a, m + V(u.y, -u.x, 0) * (k / 2), z).toShape())
    return out
