# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP and STL files, of a part or of a whole assembly."""
import os

import FreeCAD
import Part

from .errors import PartdownError
from partdown.i18n import tr


def is_assembly(result):
    return hasattr(result, "items") and hasattr(result, "joints")


def rgb(text, default=(0.62, 0.65, 0.70)):
    t = (text or "").lstrip("#")
    if len(t) == 3:
        t = "".join(c * 2 for c in t)
    try:
        return tuple(int(t[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return default


def item_shape(item):
    """The item's solid in its own axes, mirrored if the assembly asks for it."""
    from . import geom as g
    s = item.result.shape
    if s is None:
        return None
    return s.transformed(g.mirror_matrix(item.mirror), copy=True) if item.mirror else s


def placed_shapes(result):
    """[(label, color, shape in place)]"""
    if not is_assembly(result):
        if result.shape is None:
            raise PartdownError(tr("this part has no material to export"))
        return [(result.title or "piece", result.color, result.shape)]
    out = []
    for it in result.items:
        s = item_shape(it)
        if s is None:
            continue
        s = s.copy()
        s.Placement = result.placements[it.label].multiply(s.Placement)
        out.append((it.label, it.result.color, s))
    if not out:
        raise PartdownError(tr("this assembly is empty"))
    return out


def step(result, path):
    """Write a STEP file, with each body's name and, when FreeCAD can, its color."""
    bodies = placed_shapes(result)
    doc = FreeCAD.newDocument("PartdownExport", hidden=True, temp=True)
    try:
        objs = []
        for label, color, shape in bodies:
            o = doc.addObject("Part::Feature", "Part")
            o.Label = label
            o.Shape = shape
            view = getattr(o, "ViewObject", None)
            if view is not None:
                view.ShapeColor = rgb(color)
            objs.append(o)
        tmp = path + ".tmp.step"
        if FreeCAD.GuiUp:
            import ImportGui
            ImportGui.export(objs, tmp)
        else:
            import Import
            Import.export(objs, tmp)
        os.replace(tmp, path)
    finally:
        FreeCAD.closeDocument(doc.Name)
    check = Part.read(path)
    want = sum(s.Volume for _, _, s in bodies)
    if abs(check.Volume - want) > 1e-3 * max(want, 1):
        raise PartdownError(tr("the STEP file read back doesn't have the model's volume"))
    return check


def stl(result, path, deviation=0.05, angle=0.35):
    """Write a binary STL in mm. Return its volume."""
    import Mesh
    import MeshPart
    total = Mesh.Mesh()
    for _, _, shape in placed_shapes(result):
        total.addMesh(MeshPart.meshFromShape(Shape=shape, LinearDeflection=deviation, AngularDeflection=angle, Relative=False))
    total.write(Filename=path, Format="STL")
    return total.Volume
