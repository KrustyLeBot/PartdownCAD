# SPDX-License-Identifier: LGPL-2.1-or-later
"""Solids from STEP files and from other parts."""
import os

import FreeCAD
import Part

from . import geom as g
from .errors import PartdownError, Unsupported
from .evalr import as_int, as_len, as_num, point
from .geom import Body, Tag, V
from .lang import Str
from partdown.i18n import tr


def read(b, n, node):
    """The file's shape, in the part's axes."""
    v = b.ev(node)
    if hasattr(v, "result"):
        body = v.result.body
        if body is None:
            raise PartdownError(tr("'{0}' gives no solid", v.file))
        shape = body.shape
    else:
        path = os.path.join(b.folder, v)
        if v.lower().endswith((".part", ".part.txt")):
            r = b.loader(v, {})
            if r.body is None:
                raise PartdownError(tr("'{0}' gives no solid", v))
            shape = r.body.shape
        else:
            if not os.path.exists(path):
                raise PartdownError(tr("file not found: {0}", v))
            low = v.lower()
            if low.endswith(".stl"):
                raise Unsupported(tr("STL import in a part: not supported yet; the line is kept"))
            if not low.endswith((".step", ".stp")):
                raise PartdownError(tr("format not read; a STEP file is expected"))
            if hasattr(b, "note"):
                b.note(v)
            shape = Part.read(path)
    if "named" in n.kwargs:
        raise Unsupported(tr("import with 'named:': use 'solid: 0' to choose the solid"))
    solids = shape.Solids
    if "stitch" in n.kwargs and not solids:
        sh = Part.makeShell(shape.Faces)
        sh.sewShape()
        solids = [Part.makeSolid(x) for x in sh.Shells if x.isClosed()]
    if not solids:
        raise PartdownError(tr("this file only holds surfaces; try 'stitch: 0.01 mm'"))
    if "solid" in n.kwargs:
        i = b.kw(n, "solid", None, as_int)
        if not 0 <= i < len(solids):
            raise PartdownError(tr("solid {0}: the file has {1}", i, len(solids)))
        solids = [solids[i]]
    s = solids[0] if len(solids) == 1 else Part.makeCompound(solids)
    if "origin" in n.kwargs:
        o = b.ev(n.kwargs["origin"])
        pl = FreeCAD.Placement(point(o), FreeCAD.Rotation()) if isinstance(o, list) and not hasattr(o, "get_index") else o[0]
        s = s.transformed(pl.inverse().toMatrix(), copy=True)
    if "scale" in n.kwargs:
        k = b.ev(n.kwargs["scale"])
        if isinstance(k, list):
            m = FreeCAD.Matrix()
            m.scale(*[as_num(x) for x in k])
            s = s.transformGeometry(m)
        else:
            s = s.scaled(as_num(k), V())
    return s


def import_(b, name, n):
    s = read(b, n, n.args[0])
    tool = Body.named(s, lambda f: {Tag(name, "face")})
    if b.body is None:
        b.body = tool
        b.records[name].ops.append(("add", [tool]))
    else:
        b.add(name, tool)


def cut_import(b, name, n):
    s = read(b, n, n.kwargs["import"])
    gap = b.kw(n, "gap", 0.0, as_len)
    if gap:
        s = g.clean(s.makeOffsetShape(gap, 1e-3, join=2, fill=False))
    return Body.named(s, lambda f: {Tag(name, "wall")})


def step_parts(path):
    """[(name, copy number, copies, shape in place, color)] of a STEP assembly."""
    import re
    from .asm import slug
    doc = FreeCAD.newDocument("PartdownStep", hidden=True, temp=True)
    try:
        import Import
        Import.insert(path, doc.Name)
        found = []

        def visit(o, m):
            if o.isDerivedFrom("App::Link"):
                target = o.LinkedObject
                if target is None:
                    return
                visit_target(target, m.multiply(o.LinkPlacement.toMatrix()), o.Label)
            elif hasattr(o, "Group") and not o.isDerivedFrom("Part::Feature"):
                p = m.multiply(o.Placement.toMatrix()) if hasattr(o, "Placement") else m
                for c in o.Group:
                    visit(c, p)
            elif hasattr(o, "Shape") and not o.Shape.isNull():
                take(o, m, o.Label)

        def visit_target(t, m, label):
            if hasattr(t, "Group") and not t.isDerivedFrom("Part::Feature"):
                for c in t.Group:
                    visit(c, m)
            elif hasattr(t, "Shape") and not t.Shape.isNull():
                s = t.Shape.copy()
                s.Placement = FreeCAD.Placement()
                add(t, s.transformed(m, copy=True), t.Label)

        def take(o, m, label):
            add(o, o.Shape.copy().transformed(m, copy=True), label)

        def add(o, s, label):
            color = ""
            sc = getattr(o, "ShapeColor", None) or getattr(getattr(o, "ViewObject", None), "ShapeColor", None)
            if sc:
                color = "#%02x%02x%02x" % tuple(round(c * 255) for c in sc[:3])
            name = slug(re.sub(r"\d{3}$", "", label) or label)
            for x in s.Solids or [s]:
                found.append((name, x, color))
        for o in doc.RootObjects:
            visit(o, FreeCAD.Matrix())
    finally:
        FreeCAD.closeDocument(doc.Name)
    count, seen, out = {}, {}, []
    for n, _, _ in found:
        count[n] = count.get(n, 0) + 1
    for n, s, c in found:
        out.append((n, seen.get(n, 0), count[n], s, c))
        seen[n] = seen.get(n, 0) + 1
    if not out:
        raise PartdownError(tr("this STEP file holds no solid"))
    return out
