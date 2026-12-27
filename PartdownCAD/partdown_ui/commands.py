# SPDX-License-Identifier: LGPL-2.1-or-later
"""The buttons."""
import os

import FreeCAD
import FreeCADGui as Gui
from PySide6 import QtCore, QtWidgets

from partdown import edit, export
from partdown import geom as g
from partdown.errors import PartdownError
from partdown.lang import Document
from partdown.project import split_name, write_text

from . import control, icons, specs
from .forms import StatementForm
from .panels import dock, edit_statement, panels, show_form
from .session import guarded, session
from .view3d import views
from partdown.i18n import tr

EMPTY_PART = 'partdown 3\npart "{title}" {{\n  material "6061-T6"\n}}\n'
EMPTY_ASM = 'partdown 3\nassembly "{title}" {{\n}}\n'


def mw():
    return Gui.getMainWindow()


class Command:
    def __init__(self, title, tip, icon, run, active=None, key=""):
        self.title, self.tip, self.icon, self.run, self.active, self.key = title, tip, icon, guarded(run), active, key

    def GetResources(self):
        r = {"MenuText": self.title, "ToolTip": self.tip, "Pixmap": icons.path(self.icon)}
        if self.key:
            r["Accel"] = self.key
        return r

    def Activated(self, *_):
        self.run()

    def IsActive(self):
        return True if self.active is None else bool(self.active())


def has_project():
    return session.project is not None


def in_part():
    return bool(session.active) and session.active.endswith(".part")


def in_asm():
    return bool(session.active) and session.active.endswith(".asm")


def in_model():
    return bool(session.active)


# ---------------------------------------------------------------- project and files
def open_folder():
    d = QtWidgets.QFileDialog.getExistingDirectory(mw(), tr("Open a folder of Partdown files"),
                                                   (session.recents() or [os.path.expanduser("~")])[0])
    if d:
        load_folder(d)


def load_folder(d):
    if not session.open_folder(d):
        return
    files = session.project.files()
    if not any(k in ("part", "assembly") for _, k, _ in files):
        session.status.emit(tr("This folder doesn't hold any .part or .asm file yet"))
        return
    main = next((n for n, k, _ in files if n == "main.asm"), None) or next((n for n, k, _ in files if k == "assembly"), None) \
        or next(n for n, k, _ in files if k == "part")
    session.open_file(main)


def new_project():
    d = QtWidgets.QFileDialog.getExistingDirectory(mw(), tr("Choose or create the project's folder"), os.path.expanduser("~"))
    if d:
        if session.open_folder(d) and not session.project.files():
            new_part()


def _new_file(kind, ext, template):
    if session.project is None:
        raise PartdownError(tr("open a project folder first"))
    title, ok = QtWidgets.QInputDialog.getText(mw(), tr("New item: {0}", kind), tr("Name:"))
    if not ok or not title.strip():
        return None
    return create_file(title.strip(), ext, template)


def create_file(title, ext, template):
    from partdown.asm import slug
    base = title[:-len(ext)] if title.endswith(ext) else title
    name = slug(base) + ext
    if session.project.exists(name):
        raise PartdownError(tr("'{0}' already exists", name))
    write_text(session.project.path(name), template.format(title=base.replace('"', "'")))
    session.projectChanged.disconnect(views.reset)
    try:
        session.projectChanged.emit()
    finally:
        session.projectChanged.connect(views.reset)
    session.open_file(name)
    return name


def new_part():
    return _new_file(tr("part"), ".part", EMPTY_PART)


def new_asm():
    return _new_file(tr("assembly"), ".asm", EMPTY_ASM)


def save():
    if session.active:
        session.save([session.active])


def save_all():
    session.save(session.modified())


# ---------------------------------------------------------------- features
def feature_form(function, preset=None, kind="feature"):
    show_form(StatementForm(kind, function, preset=preset or {}))


def _try_ref(kind):
    try:
        return views.reference(kind)
    except PartdownError as e:
        session.status.emit(str(e)[:1].upper() + str(e)[1:])
        return ""


def last_sketch():
    """The sketch picked in the tree, or else the last one that nothing uses."""
    d = session.doc()
    n = panels["Tree"].current_name() or ""
    s = d.find(n.split("/")[0]) if n and not n.startswith(("#", "@")) else None
    if s and s.kind == "sketch":
        return s.name
    used = set()
    for x in d.stmts:
        if x.kind == "feature":
            used |= edit.reads(x)
    free = [x.name for x in d.stmts if x.kind == "sketch" and x.name not in used]
    return free[-1] if free else ""


def new_feature(function):
    """Start a feature from what is picked in the 3D view."""
    fields = specs.FEATURES[function][2]
    preset = {slot: default for slot, _, _, default, _ in fields if default}
    faces, edges, _ = views.picks()
    first = fields[0]
    if first[2] == "sketch":
        preset[0] = last_sketch()
    elif first[2] == "sketches":
        free = [s.name for s in session.doc().stmts if s.kind == "sketch"]
        used = set()
        for x in session.doc().stmts:
            if x.kind == "feature":
                used |= edit.reads(x)
        preset[0] = "[" + ", ".join(n for n in free if n not in used) + "]"
    elif first[2] in ("face", "faces") and faces:
        preset[first[0]] = _try_ref(first[2])
        if function == "hole":
            preset["at"] = face_middle(faces[0])
    elif first[2] == "edges" and (edges or faces):
        preset[0] = _try_ref("edges")
    elif first[2] == "features":
        n = panels["Tree"].current_name() or ""
        s = session.doc().find(n) if n and not n.startswith(("#", "@")) and "/" not in n else None
        preset[0] = s.name if s and s.kind == "feature" else _try_ref("features") if faces else ""
    if function == "cut" and preset.get(0):
        preset["depth"] = ""
    feature_form(function, preset)


def face_middle(i):
    """A face's middle in its own x and y, as a point's text."""
    r = session.result()
    b = r.builder
    from partdown import naming
    from partdown.lang import parse_expression
    try:
        ref = naming.face_ref(b, i)
        pl, _ = b.face_frame(b.ev(parse_expression(ref)))
    except (PartdownError, ValueError):
        return "[0, 0]"
    f = r.body.faces[i]
    p = pl.inverse().multVec(f.CenterOfMass)
    if not f.isInside(pl.multVec(p), 1e-4, True):
        p = pl.inverse().multVec(g.inner_point(f))
    return edit.point_text(round(p.x, 2), round(p.y, 2))


def new_sketch():
    """On the picked face, or on a plane."""
    faces, _, _ = views.picks()
    on = ""
    if faces:
        r = session.result()
        if g.face_normal(r.body.faces[faces[0]]) is None:
            raise PartdownError(tr("this face is not flat: choose a flat face, or a plane"))
        on = views.reference("face")
    else:
        choices = [tr("xy: top view"), tr("xz: front view"), tr("yz: right view")]
        r = session.result()
        choices += [n for n, f in r.frames.items() if isinstance(f, list)]
        v, ok = QtWidgets.QInputDialog.getItem(mw(), tr("New sketch"),
                                               tr("No flat face is selected.\nDraw on the plane:"), choices, 0, False)
        if not ok:
            return None
        on = v.split(":")[0].strip()
        d, ok = QtWidgets.QInputDialog.getText(mw(), tr("New sketch"), tr("Offset of the plane (0: none):"), text="0") \
            if on in ("xy", "xz", "yz") else ("0", True)
        if not ok:
            return None
        if d.strip() not in ("", "0"):
            on = f"{on}({edit.check_expression(d)})"
    return create_sketch(on)


def create_sketch(on):
    from .sketcher import open_sketch
    name = session.free_name(tr("sketch"))
    session.insert(f"sketch {name} on {on} {{\n}}", tr("New sketch {0}", name))
    return open_sketch(session.active, name)


def new_param():
    d = QtWidgets.QDialog(mw())
    d.setWindowTitle(tr("New parameter"))
    f = QtWidgets.QFormLayout(d)
    w = {}
    for key, label, tip in (("name", tr("Name"), tr("width")), ("value", tr("Value"), "20 mm"), ("low", tr("Minimum (optional)"), "10 mm"),
                            ("high", tr("Maximum (optional)"), "40 mm"), ("label", tr("Description"), tr("Useful width"))):
        w[key] = QtWidgets.QLineEdit(placeholderText=tip)
        f.addRow(label, w[key])
    b = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    b.accepted.connect(d.accept)
    b.rejected.connect(d.reject)
    f.addRow(b)
    if d.exec():
        v = {k: x.text().strip() for k, x in w.items()}
        session.apply(edit.add_param(session.text(), v["name"], v["value"], v["low"] or None, v["high"] or None, v["label"]),
                      tr("Add {0}", v['name']))


def set_material():
    from partdown.materials import MATERIALS
    d = session.doc()
    s = next((s for s in d.stmts if s.kind == "material"), None)
    names = sorted(MATERIALS)
    now = s.data["name"] if s else "6061-T6"
    if now not in names:
        names.insert(0, now)
    v, ok = QtWidgets.QInputDialog.getItem(mw(), tr("Material"), tr("Material of the part:"), names, names.index(now), True)
    if not ok or not v.strip():
        return
    line = f'material "{v.strip()}"'
    if v.strip() not in MATERIALS:
        rho, ok = QtWidgets.QInputDialog.getDouble(mw(), tr("Material"), tr("Density of '{0}' (kg/m³):", v), 1000, 1, 30000, 1)
        if not ok:
            return
        line += f" (density: {edit.fmt(rho)} kg/m3)"
    t = edit.splice(d.text, s.span, line) if s else edit.insert_kind(d.text, "material", line)
    edit.validate(d.text, t)
    session.apply(t, tr("Change the material"))


def set_color():
    c = QtWidgets.QColorDialog.getColor(parent=mw())
    if not c.isValid():
        return
    faces, _, _ = views.picks()
    if faces:
        session.insert(f'color {views.reference("faces")} "{c.name()}"', tr("Color faces"))
        return
    d = session.doc()
    s = next((s for s in d.stmts if s.kind == "color" and "faces" not in s.data), None)
    line = f'color "{c.name()}"'
    session.apply(edit.splice(d.text, s.span, line) if s else edit.insert_kind(d.text, "color", line), tr("Change the color"))


def new_frame():
    faces, _, _ = views.picks()
    preset = {}
    if faces:
        b = session.result().builder
        if g.face_normal(b.body.faces[faces[0]]) is not None:
            preset = {0: views.reference("face"), "at": face_middle(faces[0])}
        else:
            flat = [i for i in faces[1:] if g.face_normal(b.body.faces[i]) is not None]
            preset = {0: views.reference("features")}
            if flat:
                from partdown import naming
                preset["at"] = naming.face_ref(b, flat[0])
            feature_form("axis", preset, "frame")
            return
    else:
        preset = {"origin": "[0, 0, 0]", "z": "[0, 0, 1]"}
    feature_form("place", preset, "frame")


# ---------------------------------------------------------------- assembly
def pick_component():
    files = [n for n, k, _ in session.project.files() if k in ("part", "assembly", "step") and n != session.active]
    if not files:
        raise PartdownError(tr("the project holds no other part"))
    v, ok = QtWidgets.QInputDialog.getItem(mw(), tr("Insert a part"), tr("File:"), files, 0, False)
    if ok:
        insert_component(v)


def insert_component(file):
    if not in_asm():
        raise PartdownError(tr("open an assembly first"))
    from partdown.asm import slug
    base = slug(os.path.splitext(os.path.basename(file))[0])
    name = session.free_name(base)
    fn = "part" if file.endswith(".part") else "assembly"
    session.insert(f'use {name} = {fn}("{file}")', tr("Insert {0}", file))
    session.status.emit(tr("{0} is at the origin: add a joint to put it in place", name))
    panels["Tree"].select_name(name)


def ensure_frame(item, sub):
    """A frame of the item's part at the picked face, written into its file if there is none there. `use.frame`."""
    r = item.result
    if getattr(r, "builder", None) is None or not item.file.endswith(".part"):
        raise PartdownError(tr("'{0}': this file has no frame at this place, and none can be added to it", item.label))
    if "." in item.label:
        raise PartdownError(tr("choose a part of this assembly, not of a subassembly"))
    b = r.builder
    if not sub.startswith("Face"):
        raise PartdownError(tr("choose faces: a flat one or a cylinder on each part"))
    i = int(sub[4:]) - 1
    f = r.body.faces[i]
    from partdown import naming
    n = g.face_normal(f)
    if n is not None:
        ref = naming.face_ref(b, i)
        pl, _ = b.face_frame(b.ev(edit.parse_expression(ref)))
        c = f.CenterOfMass
        rims = [e.Curve.Center for e in f.OuterWire.Edges if type(e.Curve).__name__ == "Circle"]
        if len(f.OuterWire.Edges) == 1 and rims:
            c = rims[0]
        p = pl.inverse().multVec(c)
        want = g.placement(pl.multVec(p), n, pl.Rotation.multVec(g.V(1, 0, 0)))
        line = f"place({ref}, at: {edit.point_text(p.x, p.y, 4)})"
    elif hasattr(f.Surface, "Axis"):
        ax, ce = f.Surface.Axis, f.Surface.Center if hasattr(f.Surface, "Center") else f.Surface.Apex
        ends = [q for q in r.body.faces if g.face_normal(q) is not None and abs(abs(g.face_normal(q).dot(ax)) - 1) < 1e-6
                and q.distToShape(f)[0] < 1e-6]
        end = max(ends, key=lambda q: q.Area) if ends else None
        z = g.face_normal(end) if end else ax
        t = (end.CenterOfMass - ce).dot(ax) if end else 0
        want = g.placement(ce + ax * t, z)
        line = edit.placement_text(want)
    else:
        raise PartdownError(tr("this face is neither flat nor cylindrical"))
    for name, fs in r.frames.items():
        for k, q in enumerate(fs if isinstance(fs, list) else []):
            if (q.Base - want.Base).Length < 1e-6 and (q.Rotation.multVec(g.V(0, 0, 1)) -
                                                       want.Rotation.multVec(g.V(0, 0, 1))).Length < 1e-6:
                return f"{item.label}.{name}" + (f"[{k}]" if len(fs) > 1 else "")
    text = session.project.text(item.file)
    name = edit.free_name(Document(text), tr("seat"))
    new = edit.append(text, f"frame {name} = {line}")
    edit.validate(text, new)
    session.apply(new, tr("Add frame {0}", name), item.file)
    return f"{item.label}.{name}"


def mate():
    """Join two parts by the two picked faces."""
    _, _, items = views.picks()
    r = session.result()
    picked = [(lb, s) for lb, subs in items.items() for s in subs]
    if len(picked) != 2 or picked[0][0] == picked[1][0]:
        raise PartdownError(tr("select one face on each of the two parts (Ctrl + click), then click this button"))
    by = {i.label: i for i in r.items}
    # the part that is already held stays first
    held = {e.unit for j in r.joints for e in j.b}
    picked.sort(key=lambda p: by[p[0]].unit in held or by[p[0]].unit is r.root, reverse=True)
    a, b = ensure_frame(by[picked[0][0]], picked[0][1]), ensure_frame(by[picked[1][0]], picked[1][1])
    cyl = any("Cylinder" in type(by[lb].result.body.faces[int(s[4:]) - 1].Surface).__name__ for lb, s in picked)
    session.rebuild()
    feature_form("revolute" if cyl else "fixed", {0: a, 1: b}, "joint")


def new_joint():
    kinds = [v[0] for v in specs.JOINTS.values()]
    v, ok = QtWidgets.QInputDialog.getItem(mw(), tr("New joint"), tr("Type:"), kinds, 0, False)
    if ok:
        feature_form(list(specs.JOINTS)[kinds.index(v)], {}, "joint")


class MoveForm(QtWidgets.QWidget):
    """Shift a part from where its joint puts it: writes `offset_a`."""
    done = QtCore.Signal()

    def __init__(self, use, index):
        super().__init__()
        self.file, self.use, self.index = session.active, use, index
        r = session.result()
        self.joint = next((j for j in r.joints for k, e in enumerate(j.b)
                           if e.unit.name == (use if index is None else f"{use}[{index}]")), None)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel(tr("<b>Move {0}{1}</b>", use, '' if index is None else f'[{index}]')))
        t = QtWidgets.QLabel(tr("Along the axes of its joint's first frame.") if self.joint else
                             tr("This part has no joint: a fixed joint will be created."))
        t.setWordWrap(True)
        lay.addWidget(t)
        f = QtWidgets.QFormLayout()
        self.boxes = []
        self.k = 0
        now = [0.0] * 6
        if self.joint:
            self.k = next(k for k, e in enumerate(self.joint.b) if e.unit.name == (use if index is None else f"{use}[{index}]"))
            o = self.joint.offset("a", self.k)
            if o is not None:
                now = list(o.Base) + list(reversed(o.Rotation.toEuler()))
        for n, v in zip(("X", "Y", "Z", tr("Rotation X"), tr("Rotation Y"), tr("Rotation Z")), now):
            b = QtWidgets.QDoubleSpinBox(decimals=3, minimum=-1e5, maximum=1e5, suffix="°" if "R" in n else " mm")
            b.setObjectName("move_" + n)
            b.setValue(v)
            b.valueChanged.connect(guarded(self.preview))
            f.addRow(n, b)
            self.boxes.append(b)
        lay.addLayout(f)
        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        box.button(QtWidgets.QDialogButtonBox.Ok).setText(tr("OK"))
        box.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr("Cancel"))
        box.accepted.connect(guarded(self.accept))
        box.rejected.connect(self.cancel)
        lay.addWidget(box)
        lay.addStretch(1)

    def text(self):
        base = session.base_text(self.file)
        x, y, z, rx, ry, rz = (b.value() for b in self.boxes)
        p = FreeCAD.Placement(FreeCAD.Vector(x, y, z), FreeCAD.Rotation(rz, ry, rx))
        zero = p.isIdentity(1e-9)
        val = edit.placement_text(p)
        if self.joint is None:
            r = session.result(self.file)
            it = next(i for i in r.items if i.use == self.use)
            frames = [n for n, f in it.result.frames.items() if isinstance(f, list)]
            if not frames:
                raise PartdownError(tr("'{0}' has no frame: add one to it, or mate two faces", it.file))
            who = self.use if self.index is None else f"{self.use}[{self.index}]"
            name = edit.free_name(Document(base), tr("joint1"))
            return edit.append(base, f"joint {name} = fixed(world, {who}.{frames[0]}, same_way: true, offset_a: {val})")
        s = Document(base).find(self.joint.name, ("joint",))
        if len(self.joint.b) == 1:
            return edit.set_kwarg(base, s.expr, "offset_a", None if zero else val)
        pairs = dict(self.joint.offsets_a)
        if None in pairs:
            pairs = {k: pairs[None] for k in range(len(self.joint.b))}
        pairs[self.k] = p
        items = [f"[{k}, {edit.placement_text(q)}]" for k, q in sorted(pairs.items()) if not q.isIdentity(1e-9)]
        return edit.set_kwarg(base, s.expr, "offset_a", "[" + ", ".join(items) + "]" if items else None)

    def preview(self):
        session.preview(self.text(), self.file)

    def accept(self):
        session.apply(self.text(), tr("Move {0}", self.use), self.file)
        self.done.emit()

    def cancel(self):
        session.cancel_preview()
        self.done.emit()


def move_part():
    _, _, items = views.picks()
    if items:
        lb = next(iter(items))
    else:
        n = panels["Tree"].current_name()
        r = session.result()
        lb = next((i.label for i in r.items if i.use == n), None)
        if lb is None:
            raise PartdownError(tr("select the part to move first"))
    it = next(i for i in session.result().items if i.label == lb)
    use = it.unit.name.split("[")[0]
    show_form(MoveForm(use, it.index if it.count > 1 else None))


def add_pose():
    r = session.result()
    free = {n: v for n, v in r.current.items() if not r.freedoms[n].driven and not r.freedoms[n].free}
    if not free:
        raise PartdownError(tr("no joint moves in this assembly"))
    v, ok = QtWidgets.QInputDialog.getText(mw(), tr("New position"), tr("Name of the current position:"))
    if not ok or not v.strip():
        return
    edit.check_name(session.doc(), v.strip())
    vals = ", ".join(f"{n}: {edit.default_text(edit.Q(round(x, 8), r.freedoms[n].dims))}" for n, x in free.items())
    session.insert(f"pose {v.strip()} = [{vals}]", tr("Add position {0}", v))


def parts_list():
    """Bill of materials."""
    r = session.result()
    rows = {}
    from partdown.asm import body_mass
    for i in r.items:
        key = (i.file, i.result.designation or i.result.title, (i.material or i.result.material or {}).get("name", ""))
        n, m = rows.get(key, (0, body_mass(i)))
        rows[key] = (n + 1, m)
    d = QtWidgets.QDialog(mw())
    d.setWindowTitle(tr("Parts list of {0}", session.active))
    d.resize(760, 520)
    lay = QtWidgets.QVBoxLayout(d)
    head = [tr("Quantity"), tr("Designation"), tr("Material"), tr("Unit mass (g)"), tr("File")]
    t = QtWidgets.QTableWidget(len(rows), len(head))
    t.setHorizontalHeaderLabels(head)
    data = [[str(n), title, mat, f"{m * 1000:.2f}" if m is not None else "", f] for (f, title, mat), (n, m) in rows.items()]
    for y, row in enumerate(data):
        for x, v in enumerate(row):
            t.setItem(y, x, QtWidgets.QTableWidgetItem(v))
    t.resizeColumnsToContents()
    lay.addWidget(t)
    b = QtWidgets.QPushButton(tr("Export as CSV…"))

    def save_csv():
        f, _ = QtWidgets.QFileDialog.getSaveFileName(d, tr("Parts list"), session.project.folder, "CSV (*.csv)")
        if f:
            write_text(f, "\ufeff" + "\r\n".join(";".join('"' + c.replace('"', '""') + '"' for c in row) for row in [head] + data) + "\r\n")
    b.clicked.connect(guarded(save_csv))
    lay.addWidget(b)
    d.exec()


# ---------------------------------------------------------------- output
def _target(ext, title):
    r = session.result()
    if r is None:
        raise PartdownError(tr("open a part or an assembly first"))
    if session._preview:
        raise PartdownError(tr("accept or cancel the current feature first"))
    stop = session.rollback.get(session.active)
    if stop:
        raise PartdownError(tr("the build is stopped at a step: go back to the end first (double-click the blue line)"))
    errs = [m for m in r.messages if m.level == "error"]
    if errs and QtWidgets.QMessageBox.question(mw(), "Partdown CAD", tr("The file has {0} error(s): {1}\n\nExport what is built anyway?", len(errs), errs[0].text)) != QtWidgets.QMessageBox.Yes:
        return None, None
    base = os.path.splitext(split_name(os.path.basename(session.active))[0])[0]
    f, _ = QtWidgets.QFileDialog.getSaveFileName(mw(), title, os.path.join(session.project.folder, base + ext), f"*{ext}")
    if f and not f.lower().endswith(ext):
        f += ext
    return r, f


def _busy(fn):
    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
    try:
        return fn()
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()


def export_step():
    r, f = _target(".step", tr("Export as STEP"))
    if f:
        s = _busy(lambda: export.step(r, f))
        session.status.emit(tr("STEP written and read back: {0} solid(s), {1:.2f} cm³", len(s.Solids), s.Volume / 1000))


def export_stl():
    r, f = _target(".stl", tr("Export as STL"))
    if f:
        v = _busy(lambda: export.stl(r, f))
        session.status.emit(tr("STL written, in mm: {0:.2f} cm³", v / 1000))


def export_all():
    """Every part of the project as STEP or STL in a folder."""
    d = QtWidgets.QFileDialog.getExistingDirectory(mw(), tr("Folder to write all the parts in"), session.project.folder)
    if not d:
        return
    kind, ok = QtWidgets.QInputDialog.getItem(mw(), tr("Export all the parts"), tr("Format:"), ["STEP", "STL"], 0, False)
    if not ok:
        return
    done, bad = export_parts(d, kind.lower())
    QtWidgets.QMessageBox.information(mw(), "Partdown CAD", tr("{0} part(s) written in {1}", done, d) + (tr("\n\nNot written:\n") + "\n".join(bad)
                                                                                                    if bad else ""))


def export_parts(folder, kind):
    done, bad = 0, []
    names = [n for n, k, _ in session.project.files() if k == "part"]
    for n in names:
        session.status.emit(tr("Exporting {0}…", n))
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ExcludeUserInputEvents)
        try:
            r = session.project.build(n)
            f = os.path.join(folder, os.path.splitext(os.path.basename(n))[0] + "." + kind)
            _busy(lambda r=r, f=f: export.step(r, f) if kind == "step" else export.stl(r, f))
            done += 1
        except (PartdownError, OSError) as e:
            bad.append(f"{n}: {e}")
    session.status.emit(tr("{0} part(s) exported", done))
    return done, bad


# ---------------------------------------------------------------- list
def edit_current():
    t = panels["Tree"]
    s = t.stmt_of(t.currentItem())
    if s is None:
        raise PartdownError(tr("choose a line in the tree first"))
    edit_statement(s)


def toggle_frames():
    views.show_frames = not views.show_frames
    if session.active:
        views.update(session.active)


def show_text():
    d = dock("Text")
    d.setVisible(True)
    d.raise_()


COMMANDS = {
    "OpenFolder": Command(tr("Open a folder…"), tr("Open a folder of Partdown files"), "folder", open_folder, key="Ctrl+O"),
    "NewProject": Command(tr("New project…"), tr("Choose an empty folder and create a part in it"), "new", new_project),
    "NewPart": Command(tr("New part…"), tr("Create a .part file in the project"), "newpart", new_part, has_project, "Ctrl+N"),
    "NewAsm": Command(tr("New assembly…"), tr("Create an .asm file in the project"), "newasm", new_asm, has_project),
    "Save": Command(tr("Save"), tr("Save the Partdown file shown"), "save", save,
                    lambda: session.active and session.project.modified(session.active), "Ctrl+S"),
    "SaveAll": Command(tr("Save all"), tr("Save all the changed files"), "saveall", save_all, session.modified,
                       "Ctrl+Shift+S"),
    "Undo": Command(tr("Undo"), tr("Undo the file's last change"), "undo", session.undo, session.can_undo, "Ctrl+Z"),
    "Redo": Command(tr("Redo"), tr("Redo what was undone"), "redo", lambda: session.undo(True), lambda: session.can_undo(True),
                    "Ctrl+Y"),
    "Edit": Command(tr("Edit the chosen line"), tr("Edit the feature or sketch chosen in the tree"), "sketch", edit_current,
                    in_model, "F2"),
    "Param": Command(tr("Parameter…"), tr("Add a parameter"), "param", new_param, in_model),
    "Material": Command(tr("Material…"), tr("Choose the part's material"), "material", set_material, in_part),
    "Color": Command(tr("Color…"), tr("Color of the part, or of the selected faces"), "stroke", set_color, in_part),
    "Sketch": Command(tr("Sketch"), tr("Draw on the selected face, or on a plane"), "sketch", new_sketch, in_part),
    "Frame": Command(tr("Frame"), tr("Anchor for assembling, on the selected face"), "frame", new_frame, in_part),
    "Insert": Command(tr("Insert a part…"), tr("Add a part or a subassembly"), "insert", pick_component, in_asm),
    "Mate": Command(tr("Mate two faces"), tr("Connect two parts by one face of each"), "mate", mate, in_asm),
    "Joint": Command(tr("Joint…"), tr("Connect two frames: fixed, revolute, prismatic, ball…"), "joint", new_joint, in_asm),
    "MovePart": Command(tr("Move the part"), tr("Shift or turn the selected part"), "move", move_part, in_asm),
    "Pose": Command(tr("Keep as a position…"), tr("Give a name to the joints' current position"), "pose", add_pose, in_asm),
    "PartsList": Command(tr("Parts list"), tr("List of parts, quantities and masses"), "table", parts_list, in_asm),
    "Check": Command(tr("Check"), tr("Look for collisions and run the 'check' lines"), "clash", control.check, in_model),
    "Tests": Command(tr("Stress tests…"), tr("View, edit and solve the .test files again"), "stress", control.tests, has_project),
    "ExportStep": Command(tr("Export as STEP…"), tr("The part or assembly shown"), "step", export_step, in_model),
    "ExportStl": Command(tr("Export as STL…"), tr("The part or assembly shown, in mm"), "stl", export_stl, in_model),
    "ExportAll": Command(tr("Export all the parts…"), tr("Each part of the project in its own file"), "saveall", export_all, has_project),
    "ShowFrames": Command(tr("Show the frames"), tr("Show or hide the frames in the 3D view"), "frame", toggle_frames, in_model),
    "ShowText": Command(tr("File's text"), tr("View and edit the Partdown text"), "note", show_text, in_model),
}
for _k, (_t, _i, _f) in specs.FEATURES.items():
    COMMANDS["F_" + _k] = Command(_t, _t, _i, lambda k=_k: new_feature(k), in_part)
COMMANDS["F_extrude"].tip = tr("Add material from a sketch")
COMMANDS["F_cut"].tip = tr("Remove material from a sketch")
COMMANDS["F_hole"].tip = tr("Drill the selected face: plain, counterbored, countersunk or threaded")
COMMANDS["F_fillet"].tip = tr("Round the selected edges")

# Plain letters: FreeCAD garbles accents here. resources/translations puts them back.
TOOLBARS = [
    ("Partdown: file", ["OpenFolder", "NewPart", "NewAsm", "Save", "SaveAll", "", "Undo", "Redo", "", "ShowText"]),
    ("Partdown: part", ["Param", "Material", "", "Sketch", "F_extrude", "F_cut", "F_revolve", "F_hole", "", "F_fillet", "F_chamfer",
                          "F_shell", "F_rib", "", "F_repeat", "F_spin", "F_mirror", "", "Frame"]),
    ("Partdown: assembly", ["Insert", "Mate", "Joint", "MovePart", "Pose", "PartsList"]),
    ("Partdown: check", ["Check", "Tests"]),
    ("Partdown: export", ["ExportStep", "ExportStl"]),
]
MENUS = [
    ("Project", ["OpenFolder", "NewProject", "NewPart", "NewAsm", "", "Save", "SaveAll", "", "ExportStep", "ExportStl", "ExportAll"]),
    ("Part", ["Edit", "Param", "Material", "Color", "", "Sketch", "F_extrude", "F_cut", "F_revolve", "F_hole", "F_loft", "F_sweep",
               "F_tube", "F_import", "", "F_fillet", "F_chamfer", "F_shell", "F_draft", "F_rib", "F_lip", "F_split", "F_flange",
               "F_thread", "", "F_offset", "F_move", "F_delete", "F_fill", "F_thicken", "", "F_repeat", "F_spin", "F_mirror", "", "Frame"]),
    ("Assembly", ["Insert", "Mate", "Joint", "MovePart", "Pose", "PartsList", "", "ShowFrames"]),
    ("Check", ["Check", "Tests"]),
]


def names(keys):
    return ["Separator" if not k else "Partdown_" + k for k in keys if not k or k in COMMANDS]


def install():
    for k, c in COMMANDS.items():
        Gui.addCommand("Partdown_" + k, c)
