# SPDX-License-Identifier: LGPL-2.1-or-later
"""Collisions, `check` lines, stress tests, and the pages of the .tab files."""
import json
import math

import FreeCAD
import FreeCADGui as Gui
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from partdown import checks, tabtext
from partdown.errors import PartdownError
from partdown.lang import Document
from partdown.stresstest import StressTest, all_status

from .icons import icon
from .panels import panels, show_form
from .session import guarded, session
from .view3d import views
from partdown.i18n import tr

RAMP = [(0.0, (0.16, 0.25, 0.65)), (0.25, (0.15, 0.62, 0.85)), (0.5, (0.45, 0.80, 0.45)), (0.75, (0.98, 0.83, 0.25)),
        (1.0, (0.80, 0.12, 0.12))]
VERDICTS = {"pass": tr("Pass"), "fail": tr("Fail"), "breaks": tr("The part gives way"), "holds": tr("The part holds"),
            "measured": tr("Limit measured")}
GOOD, BAD, DOUBT = "#2e8b57", "#c0392b", "#b8860b"


def _num(x, digits=3):
    return f"{x:.{digits}g}".replace(".", tr(".")) if abs(x) < 1000 else f"{x:.0f}"


def _title(text):
    t = QtWidgets.QLabel(f"<b>{text}</b>")
    t.setWordWrap(True)
    return t


def _note(text, color=None):
    t = QtWidgets.QLabel(text)
    t.setWordWrap(True)
    t.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    if color:
        t.setStyleSheet(f"color: {color}")
    return t


class Runner(QtWidgets.QProgressDialog):
    """A long calculation: the window stays alive, nothing else can be changed, and it can be stopped."""

    def __init__(self, title):
        super().__init__(title, tr("Stop"), 0, 0, Gui.getMainWindow())
        self.setWindowTitle("Partdown CAD")
        self.setWindowModality(QtCore.Qt.ApplicationModal)
        self.setMinimumDuration(0)
        self.setMinimumWidth(420)
        self.show()
        QtWidgets.QApplication.processEvents()

    def alive(self):
        QtWidgets.QApplication.processEvents()
        return not self.wasCanceled()

    def say(self, text):
        self.setLabelText(text)
        QtWidgets.QApplication.processEvents()


# ---------------------------------------------------------------- drawn over the 3D view
class Overlay:
    """A Coin node in one file's view."""

    def __init__(self):
        self.root = self.node = None
        self.hidden = []

    def show(self, file, node, hide=False):
        self.clear()
        d = Gui.getDocument(views.docs[file])
        self.root = d.ActiveView.getSceneGraph()
        self.node = node
        self.root.addChild(node)
        if hide:
            for o in FreeCAD.getDocument(views.docs[file]).Objects:
                if o.ViewObject.Visibility:
                    o.ViewObject.Visibility = False
                    self.hidden.append((o.Document.Name, o.Name))

    def clear(self):
        if self.node is not None:
            try:
                self.root.removeChild(self.node)
            except Exception:       # its view was closed
                pass
        for d, n in self.hidden:
            if d in FreeCAD.listDocuments():
                o = FreeCAD.getDocument(d).getObject(n)
                if o is not None:
                    o.ViewObject.Visibility = True
        self.root = self.node = None
        self.hidden = []


overlay = Overlay()


def _shape_node(shape, color):
    from pivy import coin
    pts, tris = shape.tessellate(0.1)
    sep = coin.SoSeparator()
    st = coin.SoDepthBuffer()
    st.test = False
    sep.addChild(st)
    m = coin.SoMaterial()
    m.diffuseColor = color
    m.emissiveColor = tuple(c * 0.5 for c in color)
    sep.addChild(m)
    c = coin.SoCoordinate3()
    c.point.setValues(0, len(pts), [tuple(p) for p in pts])
    sep.addChild(c)
    f = coin.SoIndexedFaceSet()
    idx = [i for t in tris for i in (*t, -1)]
    f.coordIndex.setValues(0, len(idx), idx)
    sep.addChild(f)
    return sep


# ---------------------------------------------------------------- collisions and checks
class CheckForm(QtWidgets.QWidget):
    done = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.file = session.active
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(_title(tr("Check of {0}", self.file)))
        asm = session.is_asm(self.file)
        self.sweep = QtWidgets.QCheckBox(tr("Also along each joint's travel (takes longer)"))
        self.sweep.setObjectName("check_sweep")
        self.sweep.setVisible(asm and any(not f.driven for f in session.result().freedoms.values()))
        lay.addWidget(self.sweep)
        self.list = QtWidgets.QTreeWidget()
        self.list.setHeaderHidden(True)
        self.list.setRootIsDecorated(False)
        self.list.setWordWrap(True)
        self.list.setMinimumHeight(260)
        self.list.itemClicked.connect(guarded(self.pick))
        lay.addWidget(self.list, 1)
        row = QtWidgets.QHBoxLayout()
        self.go = QtWidgets.QPushButton(icon("check"), tr("Check"))
        self.go.clicked.connect(guarded(self.run))
        b = QtWidgets.QPushButton(tr("Close"))
        b.clicked.connect(self.cancel)
        row.addWidget(self.go)
        row.addWidget(b)
        lay.addLayout(row)
        session.rebuilt.connect(self.outdated)

    def add(self, name, text, data=None, color=None):
        it = QtWidgets.QTreeWidgetItem([text])
        it.setIcon(0, icon(name))
        it.setData(0, QtCore.Qt.UserRole, data)
        if color:
            it.setForeground(0, QtGui.QBrush(QtGui.QColor(color)))
        self.list.addTopLevelItem(it)

    def run(self):
        r = session.result(self.file)
        self.list.clear()
        overlay.clear()
        lines = [s for s in session.doc(self.file).stmts if s.kind == "check"]
        clashes = []
        w = Runner(tr("Looking for collisions…"))
        try:
            if session.is_asm(self.file):
                clashes = checks.collisions(r, 5 if self.sweep.isChecked() else 0, w.alive, w.say)
            verdicts = checks.check_lines(r, lines, session.text(self.file), [c for c in clashes if not c.pose])
        finally:
            w.close()
            w.deleteLater()
        self.clashes = clashes
        if session.is_asm(self.file):
            for k, c in enumerate(clashes):
                self.add("clash", tr("{0} and {1} overlap by {2} mm ({3} mm³)", c.a, c.b, _num(c.depth, 2), _num(c.volume))
                         + (f", {c.pose}" if c.pose else ""), k, BAD)
            if not clashes:
                self.add("check", tr("No collision") + (tr(" along the joints' travel") if self.sweep.isChecked() else tr(" in the position shown")),
                         color=GOOD)
        for v in verdicts:
            self.add("check" if v.ok else "error" if v.ok is False else "note", f"{v.text}\n{v.detail}", None,
                     GOOD if v.ok else BAD if v.ok is False else DOUBT)
        if not session.is_asm(self.file) and not verdicts:
            s = r.shape
            ok = s is not None and s.isValid() and len(s.Solids) == 1
            self.add("check" if ok else "error", tr("A single, valid solid") if ok else tr("The part is not a single, valid solid"),
                     color=GOOD if ok else BAD)
            self.add("note", tr("This file has no 'check' line."))
        for m in [m for m in r.messages if m.level == "error"]:
            self.add("error", m.text, color=BAD)

    def pick(self, it, _=0):
        k = it.data(0, QtCore.Qt.UserRole)
        overlay.clear()
        if k is None:
            return
        c = self.clashes[k]
        d = views.docs[self.file]
        Gui.Selection.clearSelection(d)
        for (dn, on), lb in views.labels.items():
            if dn == d and lb in (c.a, c.b):
                Gui.Selection.addSelection(d, on)
        Gui.SendMsgToActiveView("ViewSelection")
        if not c.pose:
            Gui.Selection.clearSelection(d)
            overlay.show(self.file, _shape_node(c.shape, (0.9, 0.1, 0.1)))

    def outdated(self, name):
        if name == self.file and self.list.topLevelItemCount():
            self.list.clear()
            overlay.clear()
            self.add("note", tr("The model has changed since the check."), color=DOUBT)

    def cancel(self):
        overlay.clear()
        try:
            session.rebuilt.disconnect(self.outdated)
        except (RuntimeError, TypeError):
            pass
        self.done.emit()


def check():
    f = CheckForm()
    show_form(f)
    f.run()


# ---------------------------------------------------------------- stress tests
class Legend(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.top = 1.0
        self.setFixedHeight(38)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        w = self.width() - 40
        g = QtGui.QLinearGradient(20, 0, 20 + w, 0)
        for t, c in RAMP:
            g.setColorAt(t, QtGui.QColor.fromRgbF(*c))
        p.fillRect(20, 2, w, 14, g)
        p.setPen(self.palette().color(QtGui.QPalette.WindowText))
        for t in (0, 0.5, 1):
            p.drawText(QtCore.QRectF((20 + w * t - 50) if t < 1 else self.width() - 100, 18, 100, 18),
                       QtCore.Qt.AlignCenter if t < 1 else QtCore.Qt.AlignRight, _num(self.top * t) + (" MPa" if t == 1 else ""))


def ramp(v):
    v = np.clip(v, 0, 1)
    ts = [t for t, _ in RAMP]
    return np.stack([np.interp(v, ts, [c[k] for _, c in RAMP]) for k in range(3)], 1)


def stress_node(sol, values, top, scale, peak_at, text):
    """The solved mesh's skin, coloured, drawn with ``scale`` times its real deformation."""
    from pivy import coin
    used, inv = np.unique(sol.skin.ravel(), return_inverse=True)
    pts = (sol.points[used] + scale * sol.shift[used]).astype(float)
    cols = ramp(values[used] / max(top, 1e-12))
    sep = coin.SoSeparator()
    h = coin.SoShapeHints()
    h.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
    h.creaseAngle = 0.6
    sep.addChild(h)
    m = coin.SoMaterial()
    m.diffuseColor.setValues(0, len(cols), cols.tolist())
    sep.addChild(m)
    b = coin.SoMaterialBinding()
    b.value = coin.SoMaterialBinding.PER_VERTEX_INDEXED
    sep.addChild(b)
    c = coin.SoCoordinate3()
    c.point.setValues(0, len(pts), pts.tolist())
    sep.addChild(c)
    f = coin.SoIndexedFaceSet()
    t = inv.reshape(-1, 3)
    idx = np.concatenate([t, np.full((len(t), 1), -1)], 1).ravel().astype(int).tolist()
    f.coordIndex.setValues(0, len(idx), idx)
    sep.addChild(f)
    if peak_at is not None:
        k = int(np.argmin(((sol.points - np.asarray(peak_at)) ** 2).sum(1)))
        a = coin.SoAnnotation()
        spot = coin.SoTranslation()
        spot.translation = tuple(float(x) for x in sol.points[k] + scale * sol.shift[k])
        a.addChild(spot)
        mm = coin.SoBaseColor()
        mm.rgb = (0.05, 0.05, 0.05)
        a.addChild(mm)
        c2 = coin.SoCoordinate3()
        c2.point.setValues(0, 1, [(0, 0, 0)])
        a.addChild(c2)
        mk = coin.SoMarkerSet()
        mk.markerIndex = coin.SoMarkerSet.CIRCLE_FILLED_9_9
        a.addChild(mk)
        ft = coin.SoFont()
        ft.size = 16
        a.addChild(ft)
        tx = coin.SoText2()
        tx.string = "  " + text
        a.addChild(tx)
        sep.addChild(a)
    return sep


class TestForm(QtWidgets.QWidget):
    done = QtCore.Signal()

    def __init__(self, name):
        super().__init__()
        self.name = name
        self.answer = None
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)     # the assembly may have to be built
        try:
            self.test = StressTest(session.project, name)
            self.state, self.why = self.test.status()
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        it = self.test.item
        self.part = self.test.result_file
        self.lay = QtWidgets.QVBoxLayout(self)
        self.lay.addWidget(_title(self.test.title))
        self.banner = _note("")
        self.lay.addWidget(self.banner)
        d = self.test.data
        m = self.test.material() or {}
        self.lay.addWidget(_note(tr("Part: {0} ({1})<br>Material: {2}", it.use if it else self.part, self.part, m.get('name', tr("unknown")))
                                 + (tr(", yield strength {0} MPa", _num(m['yield'])) if m.get("yield") else
                                    tr(", ultimate strength {0} MPa", _num(m['ultimate'])) if m.get("ultimate") else "")))
        form = QtWidgets.QFormLayout()
        self.fields = []
        for i, f in enumerate(d.get("forces", [])):
            for k in ("force", "pressure", "torque"):
                if k in f:
                    v = f[k]
                    self.field(form, f.get("name", tr("Load")), ("forces", i, k), "; ".join(map(str, v)) if isinstance(v, list) else str(v),
                               isinstance(v, list))
        for c in d.get("clamps", []):
            form.addRow(tr("Support"), _note(c.get("name", "") + (tr(" (rests on it)") if c.get("rests") else "")))
        self.field(form, tr("Target factor"), ("target",), str(d.get("target", 1)).replace(".", tr(".")), False)
        if "maxDeflection" in d:
            self.field(form, tr("Allowed movement"), ("maxDeflection",), str(d["maxDeflection"]), False)
        for a in d.get("allowances", []) or []:
            form.addRow(tr("Allowance"), _note(tr("{0}: strength × {1}", a.get('name', ''), _num(float(a.get('strength', 1))))
                                         + (tr(", stiffness × {0}", _num(float(a['stiffness']))) if a.get("stiffness") else "")))
        self.lay.addLayout(form)
        self.go = QtWidgets.QPushButton(icon("stress"), tr("Solve"))
        self.go.setObjectName("test_run")
        self.go.clicked.connect(guarded(self.run))
        self.lay.addWidget(self.go)
        self.result = _note("")
        self.lay.addWidget(self.result)
        self.colors = QtWidgets.QWidget()
        c = QtWidgets.QVBoxLayout(self.colors)
        c.setContentsMargins(0, 0, 0, 0)
        self.legend = Legend()
        c.addWidget(self.legend)
        self.swell = QtWidgets.QCheckBox(tr("Magnified deformation"))
        self.swell.setChecked(True)
        self.swell.toggled.connect(lambda _: self.paint())
        c.addWidget(self.swell)
        self.colors.hide()
        self.lay.addWidget(self.colors)
        b = QtWidgets.QPushButton(tr("Close"))
        b.clicked.connect(self.cancel)
        self.lay.addWidget(b)
        self.lay.addStretch(1)
        self.show_state()
        self.show_record()
        session.rebuilt.connect(self.changed)

    @property
    def file(self):              # the form stays whichever file is in front
        return session.active

    def field(self, form, label, path, text, many):
        e = QtWidgets.QLineEdit(text)
        e.setObjectName("test_" + "_".join(map(str, path)))
        e.setCursorPosition(0)
        if many:
            e.setToolTip(tr("X ; Y ; Z along the part's axes"))
        e.editingFinished.connect(guarded(lambda: self.typed(e, path, many)))
        form.addRow(label, e)
        self.fields.append(e)

    def typed(self, e, path, many):
        d = json.loads(session.project.text(self.name))
        o = d
        for p in path[:-1]:
            o = o[p]
        old = o.get(path[-1])
        t = e.text().strip()
        if many:
            v = [x.strip() for x in t.split(";")]
            if len(v) != 3:
                raise PartdownError(tr("three values separated by ';' are needed"))
            v = [int(x) if x in ("0", "-0") else x for x in v]
        elif path == ("target",):
            try:
                v = float(t.replace(",", "."))
            except ValueError:
                raise PartdownError(tr("'{0}' is not a number", t)) from None
            v = int(v) if v == int(v) else v
        else:
            v = t
        if str(v) == str(old):
            return
        o[path[-1]] = v
        before = session.project.text(self.name)
        lines = before.split("\n")
        ind = len(lines[1]) - len(lines[1].lstrip()) if len(lines) > 1 else 0
        new = json.dumps(d, ensure_ascii=False, indent=ind or None) + ("\n" if before.endswith("\n") else "")
        session.project.set_text(self.name, new)
        try:
            t2 = StressTest(session.project, self.name)
            t2.setup()
            if d.get("maxDeflection"):
                t2.number(d["maxDeflection"], (1, 0, 0, 0, 0, 0), tr("movement"))
        except PartdownError:
            session.project.set_text(self.name, before)
            raise
        session.filesChanged.emit()
        self.changed()

    def changed(self, _=""):
        """The part, or the test itself, is not what was solved any more."""
        if self.answer is not None:
            self.answer = None
            overlay.clear()
            self.colors.hide()
        try:
            self.test = StressTest(session.project, self.name)
            self.state, self.why = self.test.status()
        except PartdownError as e:
            self.state, self.why = "stale", [str(e)]
        self.show_state()
        self.show_record()
        watcher.later()

    def show_state(self):
        t, c = {"ok": (tr("Result up to date"), GOOD), "made": (tr("The test's original result, not solved here yet"), None),
                "new": (tr("Never solved here"), None), "stale": (tr("Out of date: ") + "; ".join(self.why), BAD)}[self.state]
        self.banner.setText(t)
        self.banner.setStyleSheet(f"color: {c}; font-weight: bold" if c else "")

    def show_record(self):
        rec = self.test.record() if hasattr(self, "test") else None
        if not rec:
            self.result.setText("")
            return
        f = rec["factor"]
        good = rec["verdict"] in ("pass", "holds", "measured")
        color = GOOD if good else BAD
        old = self.state == "stale"
        head = tr("<p style='font-size: 15pt; color: {0}'>Safety factor {1}</p>", DOUBT if old else color, _num(f) if f else tr("very large"))
        t = head + (tr("<p>Last calculation, before the change.</p>") if old else "")
        why = []
        if rec["verdict"] == "fail":
            why = ([tr("factor too low")] if f and f < rec["target"] else []) + \
                ([tr("movement too large")] if rec.get("limit_mm") and rec["deflection_mm"] > rec["limit_mm"] else [])
        t += tr("<p>{0}{1}. Target factor: {2}<br>", VERDICTS.get(rec["verdict"], ""), tr(": ") + ", ".join(why) if why else "", _num(rec["target"]))
        t += tr("Highest stress: {0} MPa, for {1} MPa allowed<br>", _num(rec["peak_MPa"]), _num(rec["strength_MPa"]))
        t += tr("Largest movement: {0} mm", _num(rec["deflection_mm"])) + (tr(" (allowed: {0} mm)", _num(rec["limit_mm"])) if rec.get("limit_mm") else "")
        t += "</p>" + "".join(f"<p><i>{n[:1].upper() + n[1:]}.</i></p>" for n in rec.get("notes", []))
        t += tr("<p><small>Linear static calculation: no fatigue, no impact, no plasticity.</small></p>")
        self.result.setText(t)

    def run(self):
        session.commit_preview()
        self.test = StressTest(session.project, self.name)
        w = Runner(tr("Solving the test…"))
        self.go.setEnabled(False)
        try:
            self.answer = self.test.solve(w.alive, w.say)
        finally:
            self.go.setEnabled(True)
            w.close()
            w.deleteLater()
        self.state, self.why = self.test.status()
        self.show_state()
        self.show_record()
        if session.active != self.part or self.part not in views.docs:
            a = self.answer
            session.open_file(self.part)        # `changed` forgets the answer: the same part is shown
            self.answer = a
        self.paint()
        watcher.later()

    def paint(self):
        a = self.answer
        if a is None:
            return
        s = a.solution
        brittle = not (self.test.material() or {}).get("yield")
        top = max(a.peak, 1e-6)
        size = float(np.ptp(s.points, axis=0).max())
        scale = 0.05 * size / s.deflection if self.swell.isChecked() and s.deflection > 1e-12 else 0.0
        if scale:
            m = 10 ** math.floor(math.log10(scale))
            scale = max(1.0, math.floor(scale / m) * m)
        self.swell.setText(tr("Magnified deformation{0}", f' × {scale:.0f}' if scale else ''))
        self.legend.top = top
        self.legend.update()
        self.colors.show()
        node = stress_node(s, s.tension if brittle else s.stress, top, scale, a.peak_at, f"{_num(a.peak)} MPa")
        overlay.show(self.part, node, hide=True)

    def cancel(self):
        overlay.clear()
        try:
            session.rebuilt.disconnect(self.changed)
        except (RuntimeError, TypeError):
            pass
        self.done.emit()


def open_test(name):
    show_form(TestForm(name))


def tests():
    """Choose among the project's tests."""
    names = [n for n, k, _ in session.project.files() if k == "test"]
    if not names:
        raise PartdownError(tr("this project has no .test file"))
    if len(names) == 1:
        return open_test(names[0])
    m = QtWidgets.QMenu(Gui.getMainWindow())
    for n in names:
        why = panels["Project"].stale.get(n)
        m.addAction(icon("test"), n + (tr("   out of date") if why else ""), guarded(lambda n=n: open_test(n)))
    m.exec(QtGui.QCursor.pos())


class Watcher(QtCore.QObject):
    """Shortly after each change, says which tests are out of date."""

    def __init__(self):
        super().__init__()
        self.t = QtCore.QTimer(self, singleShot=True, interval=700)
        self.t.timeout.connect(self.look)
        self.first = {}

    def later(self, *_):
        self.t.start()

    def reset(self):
        self.first = {}
        panels["Project"].stale = {}
        self.t.start()

    def look(self):
        p = session.project
        if p is None or session._preview or QtWidgets.QApplication.mouseButtons() != QtCore.Qt.NoButton:
            if p is not None:
                self.t.start()
            return
        names = [n for n, k, _ in p.files() if k == "test"]
        out = {}
        if names:
            if any(session.is_asm(n) for n in session.results):
                out = {n: "; ".join(why) for n, (st, why) in all_status(p).items() if st == "stale"}
            else:
                out = self.quick(p, names)
        panels["Project"].stale = out
        panels["Project"].decorate()

    def quick(self, p, names):
        """Building the whole assembly takes seconds: before it is opened, a changed text is enough to say so."""
        uses = {}
        for n, k, _ in p.files():
            if k == "assembly":
                for s in Document(p.text(n)).stmts:
                    e = s.data.get("expr")
                    if s.kind == "use" and getattr(e, "args", None) and hasattr(e.args[0], "value"):
                        uses.setdefault(s.name, e.args[0].value)
        out = {}
        for n in names:
            try:
                body = json.loads(p.text(n)).get("body") or ""
            except (ValueError, AttributeError):
                out[n] = tr("the file can't be read")
                continue
            f = uses.get(body.split("[")[0].split(".")[0], body + ".part")
            if f in session.results:
                now = p.text(f)
                if self.first.setdefault(f, now) != now:
                    out[n] = tr("{0} was changed", f)
        return out


watcher = Watcher()


# ---------------------------------------------------------------- pages
def open_text(name):
    """A .tab, .json, .md or .txt file to read, in its own tab."""
    area = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    for s in area.subWindowList():
        if s.property("partdown_page") == name:
            area.setActiveSubWindow(s)
            return
    b = QtWidgets.QTextBrowser()
    b.setOpenLinks(False)
    b.document().setDocumentMargin(18)
    b.document().setDefaultStyleSheet("td { padding: 3px 8px 3px 0 } h3 { margin-top: 16px }")
    b.setHtml(tabtext.page(name, session.project.text(name)))
    s = area.addSubWindow(b)
    s.setAttribute(QtCore.Qt.WA_DeleteOnClose)
    s.setProperty("partdown_page", name)
    s.setWindowTitle(name)
    s.setWindowIcon(icon("tab" if name.endswith(".tab") else "note"))
    s.showMaximized()


def close_pages():
    area = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    for s in area.subWindowList():
        if s.property("partdown_page"):
            s.close()


def install():
    p = panels["Project"]
    p.openTest.connect(guarded(open_test))
    from .play import open_tab
    p.openText.connect(guarded(open_tab))
    session.projectChanged.connect(close_pages)
    session.projectChanged.connect(watcher.reset)
    session.rebuilt.connect(watcher.later)
    session.filesChanged.connect(watcher.later)
