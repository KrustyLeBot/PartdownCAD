# SPDX-License-Identifier: LGPL-2.1-or-later
"""File > Open, and files dropped on the window: open the folder that holds the file."""
import os

import FreeCAD


def open(filename):  # noqa: A001  (the name that FreeCAD calls)
    folder = os.path.dirname(os.path.abspath(filename))
    if not FreeCAD.GuiUp:
        import Part
        from partdown.export import placed_shapes
        from partdown.project import Project
        p = Project(folder)
        doc = FreeCAD.newDocument(os.path.splitext(os.path.basename(filename))[0])
        for label, _, shape in placed_shapes(p.build(p.name_of(filename))):
            o = doc.addObject("Part::Feature", "Solid")
            o.Label, o.Shape = label, Part.Shape(shape)
        return doc
    import FreeCADGui
    from partdown_ui.session import session
    FreeCADGui.activateWorkbench("PartdownWorkbench")
    if session.project is None or session.project.folder != folder:
        if not session.open_folder(folder):
            return None
    session.open_file(session.project.name_of(filename))


def insert(filename, docname):
    open(filename)
