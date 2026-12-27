# SPDX-License-Identifier: LGPL-2.1-or-later
"""One FreeCAD document per open file, its shapes, and what is picked in it."""
import FreeCAD
import FreeCADGui as Gui
import Part
from PySide6 import QtCore, QtWidgets

from partdown import naming
from partdown.errors import PartdownError
from partdown.export import is_assembly, item_shape, rgb

from .session import guarded, session
from partdown.i18n import tr

STEEL = (0.66, 0.69, 0.73)


class Views(QtCore.QObject):
    picked = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.docs = {}          # file -> document's name
        self.labels = {}        # (document, object) -> item's label
        self.show_frames = False
        self.count = 0
        self._shapes = {}       # (document, object) -> result that it shows
        self._quiet = False
        session.rebuilt.connect(self.update)
        session.activeChanged.connect(self.front)
        session.projectChanged.connect(self.reset)

    # ------------------------------------------------------------ documents
    def reset(self):
        for n in list(self.docs):
            self.close(n)

    def close(self, name):
        d = self.docs.pop(name, None)
        if d and d in FreeCAD.listDocuments():
            FreeCAD.closeDocument(d)

    def file_of(self, docname):
        return next((n for n, d in self.docs.items() if d == docname), "")

    def front(self):
        d = self.docs.get(session.active)
        if d and d in FreeCAD.listDocuments() and (FreeCAD.ActiveDocument is None or FreeCAD.ActiveDocument.Name != d):
            Gui.setActiveDocument(d)
            sub = self._sub_window(d)
            if sub:
                sub.mdiArea().setActiveSubWindow(sub)

    @staticmethod
    def _sub_window(docname):
        label = FreeCAD.getDocument(docname).Label
        area = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
        for s in area.subWindowList():
            if s.windowTitle().split(" : ")[0].replace("[*]", "").strip() == label:
                return s
        return None

    def update(self, name):
        r = session.result(name)
        if r is None:
            return
        new = name not in self.docs or self.docs[name] not in FreeCAD.listDocuments()
        if new:
            self.count += 1          # a temporary document with a known name would be given back, not made
            self._quiet = True       # FreeCAD brings the previous one to the front on the way
            d = FreeCAD.newDocument(f"Partdown{self.count}", label=name, temp=True)
            self.docs[name] = d.Name
        d = FreeCAD.getDocument(self.docs[name])
        d.UndoMode = 0
        sel = [] if new else self._selection_state(d)
        empty = not any(getattr(o, "Shape", None) and not o.Shape.isNull() for o in d.Objects)
        self._quiet = True
        try:
            if is_assembly(r):
                self._assembly(d, r)
            else:
                self._part(d, r)
            self._helpers(d, r)
            d.recompute()
            for obj, subs in sel:
                o = d.getObject(obj)
                if o is not None and hasattr(o, "Shape"):
                    for s in subs:
                        try:
                            o.Shape.getElement(s)
                            Gui.Selection.addSelection(d.Name, obj, s)
                        except Exception:
                            pass
        finally:
            self._quiet = False
        Gui.getDocument(d.Name).Modified = False
        if new or empty:
            gd = Gui.getDocument(d.Name)
            v = gd.ActiveView
            if v and hasattr(v, "viewIsometric"):
                v.viewIsometric()
                v.fitAll()

    @staticmethod
    def _selection_state(d):
        out = [(s.ObjectName, s.SubElementNames) for s in Gui.Selection.getSelectionEx(d.Name)]
        Gui.Selection.clearSelection(d.Name)
        return out

    def _part(self, d, r):
        o = d.getObject("Part")
        if r.shape is None:
            if o:
                d.removeObject("Part")
            return
        if o is None:
            o = d.addObject("Part::Feature", "Part")
        o.Label = r.title or tr("Part")
        o.Shape = r.shape
        o.ViewObject.LineWidth = 1.5
        self._color(o, r)

    @staticmethod
    def _color(o, r):
        base = rgb(r.color, STEEL)
        o.ViewObject.ShapeColor = base
        if r.face_colors and r.body:
            cols = [base] * len(r.body.faces)
            for c, tags in r.face_colors:
                want = {t for s in tags or [] for t in s}
                for i, ts in enumerate(r.body.tags):
                    if ts & want:
                        cols[i] = rgb(c, STEEL)
            o.ViewObject.DiffuseColor = [c + (1.0,) for c in cols]      # 1: opaque

    def _assembly(self, d, r):
        keep = {}
        have = {self.labels.get((d.Name, o.Name)): o for o in d.Objects if (d.Name, o.Name) in self.labels}
        for it in r.items:
            s = item_shape(it)
            if s is None:
                continue
            o = have.get(it.label)
            if o is None:
                o = d.addObject("Part::Feature", "Solid")
                self.labels[(d.Name, o.Name)] = it.label
                o.Label = it.label
            key = (d.Name, o.Name)
            if self._shapes.get(key) is not it.result or it.mirror:
                o.Shape = s
                o.ViewObject.LineWidth = 1.0
                self._color(o, it.result)
                self._shapes[key] = it.result
            o.Placement = r.placements[it.label]
            keep[it.label] = o
        for lb, o in have.items():
            if lb not in keep:
                self._shapes.pop((d.Name, o.Name), None)
                self.labels.pop((d.Name, o.Name), None)
                d.removeObject(o.Name)

    def _helpers(self, d, r):
        """Sketches that no feature uses yet, and frames."""
        edges = []
        if not is_assembly(r):
            used = set()
            for s in session.doc(self.file_of(d.Name)).stmts:
                if s.kind == "feature":
                    from partdown.edit import reads
                    used |= reads(s)
            for n, sk in r.sketches.items():
                if n in used:
                    continue
                m = sk.placement.toMatrix()
                for sh in sk.shapes.values():
                    for f in sh.faces:
                        edges += [e.transformed(m, copy=True) for e in f.Edges]
        self._lines(d, "Sketches", edges, (0.95, 0.45, 0.05), 3)
        lines = []
        if self.show_frames:
            size = max(2.0, (r.shape.BoundBox.DiagonalLength if r.shape else 200) * 0.05)
            src = [(FreeCAD.Placement(), r.frames)]
            if is_assembly(r):
                src += [(r.placements[i.label], i.result.frames) for i in r.items]
            for p, frames in src:
                for fs in frames.values():
                    for f in fs if isinstance(fs, list) else []:
                        q = p.multiply(f)
                        for k, ln in ((0, .5), (1, .5), (2, 1)):
                            v = [0, 0, 0]
                            v[k] = size * ln
                            lines.append(Part.makeLine(q.Base, q.multVec(FreeCAD.Vector(*v))))
        self._lines(d, "Frames", lines, (0.1, 0.5, 0.95), 2)

    @staticmethod
    def _lines(d, name, edges, color, width):
        o = d.getObject(name)
        if not edges:
            if o:
                d.removeObject(name)
            return
        if o is None:
            o = d.addObject("Part::Feature", name)
            o.ViewObject.LineColor = color
            o.ViewObject.PointColor = color
            o.ViewObject.LineWidth = width
            o.ViewObject.PointSize = 1
        o.Shape = Part.makeCompound(edges)

    def place(self, name):
        """Only move the bodies of an assembly."""
        r, d = session.result(name), FreeCAD.getDocument(self.docs[name])
        for o in d.Objects:
            lb = self.labels.get((d.Name, o.Name))
            if lb in r.placements:
                o.Placement = r.placements[lb]

    # ------------------------------------------------------------ picks
    def picks(self):
        """(face numbers, edges, item labels) picked in the active file. Of an assembly: {label: [face names]}."""
        name = session.active
        d = self.docs.get(name)
        if not d:
            return [], [], {}
        faces, edges, items = [], [], {}
        for s in Gui.Selection.getSelectionEx(d):
            lb = self.labels.get((d, s.ObjectName))
            if lb:
                items.setdefault(lb, []).extend(s.SubElementNames)
                continue
            if s.ObjectName != "Part":
                continue
            for sub, o in zip(s.SubElementNames, s.SubObjects):
                if sub.startswith("Face"):
                    faces.append(int(sub[4:]) - 1)
                elif sub.startswith("Edge"):
                    edges.append(o)
        return faces, edges, items

    def reference(self, kind):
        """The text for a field, from what is picked: kind is face, faces, edges or features."""
        r = session.result()
        if r is None or r.body is None:
            raise PartdownError(tr("there is no part to choose from yet"))
        faces, edges, _ = self.picks()
        b = r.builder
        if kind == "edges":
            if edges:
                t = naming.edges_ref(b, edges)
                if t is None:
                    raise PartdownError(tr("these edges have no common name: choose two neighbouring faces, or make one feature per edge"))
                return t
            if len(faces) == 1:
                return f"edges({naming.face_ref(b, faces[0])})"
            if len(faces) >= 2:
                return f"edges({naming.face_ref(b, faces[0])}, {naming.faces_ref(b, faces[1:])})"
            raise PartdownError(tr("choose one or more edges in the 3D view first"))
        if not faces:
            raise PartdownError(tr("choose a face in the 3D view first"))
        if kind == "features":
            names = []
            for i in faces:
                for t in b.body.tags[i]:
                    n = t.path[0][0] if t.path else t.feat
                    if n not in names:
                        names.append(n)
                    break
            return " + ".join(names)
        if kind == "face":
            t = naming.face_ref(b, faces[0])
            if not t:
                raise PartdownError(tr("this face has no sure name"))
            return t
        return naming.faces_ref(b, faces)

    def highlight(self, stmt):
        """Pick the faces that a feature made, or an assembly's part."""
        d = self.docs.get(session.active)
        r = session.result()
        if not d or r is None:
            return
        self._quiet = True
        try:
            Gui.Selection.clearSelection(d)
            if is_assembly(r):
                for (dn, on), lb in self.labels.items():
                    if dn == d and lb.split("[")[0].split(".")[0] == stmt:
                        Gui.Selection.addSelection(d, on)
            elif r.body:
                subs = [f"Face{i + 1}" for i, ts in enumerate(r.body.tags)
                        if any(t.feat == stmt or any(p[0] == stmt for p in t.path) for t in ts)]
                if subs and len(subs) < 400:
                    Gui.Selection.addSelection(d, "Part", subs)
        finally:
            self._quiet = False

    def feature_at(self):
        """Name of the statement that made the picked face, or of the picked part."""
        faces, _, items = self.picks()
        r = session.result()
        if items:
            return next(iter(items)).split("[")[0].split(".")[0]
        if faces and r and r.body and faces[0] < len(r.body.tags):
            for t in r.body.tags[faces[0]]:
                return t.path[0][0] if t.path else t.feat
        return ""


class Picks:
    """FreeCAD tells us when the selection changes."""

    def __init__(self, views):
        self.views = views

    def _tell(self):
        if not self.views._quiet:
            QtCore.QTimer.singleShot(0, self.views.picked.emit)

    def addSelection(self, *a):
        self._tell()

    def removeSelection(self, *a):
        self._tell()

    def setSelection(self, *a):
        self._tell()

    def clearSelection(self, *a):
        self._tell()


class Documents:
    """The user closes a tab, or brings another one to the front."""

    def __init__(self, views):
        self.views = views

    def slotActivateDocument(self, doc):
        n = self.views.file_of(doc.Document.Name)
        if n and not self.views._quiet:
            session.activate(n)

    def slotDeletedDocument(self, doc):
        n = self.views.file_of(doc.Document.Name)
        if n:
            self.views.docs.pop(n, None)
            for k in [k for k in self.views.labels if k[0] == doc.Document.Name]:
                del self.views.labels[k]
            QtCore.QTimer.singleShot(0, lambda: session.close_file(n))


views = Views()
fit = guarded(lambda: Gui.SendMsgToActiveView("ViewFit"))


def install():
    Gui.Selection.addObserver(Picks(views))
    Gui.addDocumentObserver(Documents(views))
