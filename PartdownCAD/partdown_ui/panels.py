# SPDX-License-Identifier: LGPL-2.1-or-later
"""The docks: project, tree, parameters and joints, properties, text, messages."""
import math
import os
import re

import FreeCADGui as Gui
from PySide6 import QtCore, QtGui, QtWidgets

from partdown import edit
from partdown.errors import PartdownError
from partdown.export import is_assembly
from partdown.lang import Document
from partdown.units import LENGTH, ZERO, Q, fmt, show

from . import specs
from .forms import StatementForm
from .icons import icon
from .session import guarded, session
from .view3d import views
from partdown.i18n import tr

KIND_ICON = {"assembly": "newasm", "part": "part", "test": "test", "stress": "stress", "tab": "tab", "json": "note", "step": "step",
             "stl": "stl", "drawing": "drawing", "text": "note"}
KIND_TITLE = {"assembly": tr("Assemblies"), "part": tr("Parts"), "test": tr("Tests"), "stress": tr("Test results"), "tab": tr("Tabs"),
              "json": tr("Data"), "step": tr("STEP files"), "stl": tr("Meshes"), "drawing": tr("Drawings"), "text": tr("Texts")}


# ---------------------------------------------------------------- project
class ProjectPanel(QtWidgets.QWidget):
    openTest = QtCore.Signal(str)
    openText = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.welcome = QtWidgets.QWidget()
        w = QtWidgets.QVBoxLayout(self.welcome)
        t = QtWidgets.QLabel(tr("<b>Partdown CAD</b><br>Open the folder that holds the .part and .asm files."))
        t.setWordWrap(True)
        w.addWidget(t)
        b = QtWidgets.QPushButton(icon("folder"), tr("Open a folder…"))
        b.clicked.connect(lambda: Gui.runCommand("Partdown_OpenFolder"))
        w.addWidget(b)
        b = QtWidgets.QPushButton(icon("newpart"), tr("New project…"))
        b.clicked.connect(lambda: Gui.runCommand("Partdown_NewProject"))
        w.addWidget(b)
        self.recent = QtWidgets.QVBoxLayout()
        w.addLayout(self.recent)
        w.addStretch(1)
        lay.addWidget(self.welcome)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.tree.itemActivated.connect(self.open_item)
        self.tree.itemDoubleClicked.connect(self.open_item)
        self.tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.menu)
        lay.addWidget(self.tree)
        self._last_open = (None, 0)
        self.stale = {}
        session.projectChanged.connect(self.fill)
        session.filesChanged.connect(self.decorate)
        session.activeChanged.connect(self.decorate)
        self.fill()

    def fill(self):
        p = session.project
        self.welcome.setVisible(p is None)
        self.tree.setVisible(p is not None)
        while self.recent.count():
            it = self.recent.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if p is None:
            for r in session.recents():
                b = QtWidgets.QToolButton(text=os.path.basename(r) or r, autoRaise=True)
                b.setIcon(icon("folder"))
                b.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
                b.setToolTip(r)
                b.clicked.connect(guarded(lambda _=0, r=r: session.open_folder(r)))
                self.recent.addWidget(b)
            return
        self.tree.clear()
        groups = {}
        for name, kind, path in p.files():
            if kind not in groups:
                g = QtWidgets.QTreeWidgetItem(self.tree, [KIND_TITLE[kind]])
                g.setFlags(QtCore.Qt.ItemIsEnabled)
                f = g.font(0)
                f.setBold(True)
                g.setFont(0, f)
                groups[kind] = g
            it = QtWidgets.QTreeWidgetItem(groups[kind], [name])
            it.setIcon(0, icon(KIND_ICON[kind]))
            it.setData(0, QtCore.Qt.UserRole, name)
            it.setData(0, QtCore.Qt.UserRole + 1, kind)
            it.setToolTip(0, path)
        for kind, g in groups.items():
            g.setExpanded(kind in ("assembly", "part", "test", "tab", "step"))
            g.setText(0, f"{KIND_TITLE[kind]} ({g.childCount()})")
        self.decorate()

    def items(self):
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for k in range(g.childCount()):
                yield g.child(k)

    def decorate(self):
        if session.project is None:
            return
        for it in self.items():
            n = it.data(0, QtCore.Qt.UserRole)
            t = n + (" *" if session.project.modified(n) else "")
            s = self.stale.get(n)
            if s:
                t += tr("   out of date")
            it.setText(0, t)
            it.setToolTip(0, s or session.project.path(n))
            it.setForeground(0, QtGui.QBrush(QtGui.QColor("#c0392b")) if s else QtGui.QBrush())
            f = it.font(0)
            f.setBold(n == session.active)
            it.setFont(0, f)

    def open_item(self, it, _=0):
        n, k = it.data(0, QtCore.Qt.UserRole), it.data(0, QtCore.Qt.UserRole + 1)
        now = QtCore.QDateTime.currentMSecsSinceEpoch()
        if not n or self._last_open[0] == n and now - self._last_open[1] < 500:
            return
        self._last_open = (n, now)
        self.open_name(n, k)

    @guarded
    def open_name(self, n, k):
        if k in ("part", "assembly"):
            session.open_file(n)
        elif k == "test":
            self.openTest.emit(n)
        elif k in ("step", "stl"):
            show_solid(n)
        else:
            self.openText.emit(n)

    def menu(self, pos):
        it = self.tree.itemAt(pos)
        n = it.data(0, QtCore.Qt.UserRole) if it else None
        if not n:
            return
        k = it.data(0, QtCore.Qt.UserRole + 1)
        m = QtWidgets.QMenu(self)
        m.addAction(tr("Open"), lambda: self.open_name(n, k))
        if k == "part" and session.active and session.is_asm() and n != session.active:
            m.addAction(icon("insert"), tr("Insert into {0}", session.active), lambda: insert_part(n))
        if k in ("part", "assembly"):
            m.addAction(tr("View the text"), lambda: (session.open_file(n), dock("Text").show(), dock("Text").raise_()))
        m.exec(self.tree.viewport().mapToGlobal(pos))


def show_solid(name):
    """A STEP or STL file, just to look at."""
    import FreeCAD
    path = session.project.path(name)
    d = FreeCAD.newDocument(tr("File"), label=name, temp=True)
    if name.lower().endswith(".stl"):
        import Mesh
        Mesh.insert(path, d.Name)
    else:
        import ImportGui
        ImportGui.insert(path, d.Name)
    v = Gui.getDocument(d.Name).ActiveView
    v.viewIsometric()
    v.fitAll()


@guarded
def insert_part(name):
    from .commands import insert_component
    insert_component(name)


# ---------------------------------------------------------------- tree
class TreePanel(QtWidgets.QTreeWidget):
    """The statements of the active file, in order."""

    def __init__(self):
        super().__init__()
        self.setHeaderHidden(True)
        self.setIndentation(14)
        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)
        self.itemDoubleClicked.connect(lambda it, _: self.edit_item(it))
        self.itemClicked.connect(self.click)
        self.setObjectName("PartdownTree")
        session.rebuilt.connect(lambda n: n == session.active and self.fill())
        session.activeChanged.connect(self.fill)
        views.picked.connect(self.follow)

    def fill(self):
        keep = self.current_name()
        opened = {it.data(0, QtCore.Qt.UserRole) for it in self.all_items() if it.isExpanded()}
        self.clear()
        if not session.active or session.project is None:
            return
        try:
            d = session.doc()
        except PartdownError:
            return
        r = session.result()
        bad = {}
        for m in r.messages if r else []:
            if m.level != "info" and (m.name not in bad or m.level == "error"):
                bad[m.name] = m
        lines = {m.line: m for m in (r.messages if r else []) if m.level != "info"}
        stop = session.rollback.get(session.active)
        after = False
        groups = {}
        offs = {id(s): t for s, t in edit.off_groups(d)}
        for s in d.stmts:
            if s.kind == "off":
                if id(s) not in offs:
                    continue
                t = offs[id(s)].split("\n")[0]
                it = QtWidgets.QTreeWidgetItem(self, [t if len(t) < 50 else t[:48] + "…"])
                it.setIcon(0, icon("off"))
                it.setForeground(0, QtGui.QBrush(QtGui.QColor("#8a8f98")))
                it.setData(0, QtCore.Qt.UserRole + 1, s.span)
                it.setToolTip(0, tr("Suspended line: right-click to restore it"))
                continue
            key = {"param": tr("Parameters"), "let": tr("Parameters"), "fit": tr("Threads and fits"), "pose": tr("Positions"),
                   "joint": tr("Joints"), "close": tr("Joints"), "use": tr("Parts"), "check": tr("Requirements")}.get(s.kind)
            if s.kind == "frame" and is_assembly(r) if r else False:
                key = tr("Frames")
            parent = self
            if key:
                if key not in groups:
                    groups[key] = QtWidgets.QTreeWidgetItem(self, [key])
                    groups[key].setData(0, QtCore.Qt.UserRole, "#" + key)
                    groups[key].setExpanded("#" + key in opened or key == tr("Parts") or not keep and key == tr("Parameters"))
                parent = groups[key]
            it = QtWidgets.QTreeWidgetItem(parent, [self.label(s, r)])
            it.setIcon(0, icon(specs.icon_of(s)))
            it.setData(0, QtCore.Qt.UserRole, s.name or f"@{s.line}")
            it.setData(0, QtCore.Qt.UserRole + 1, s.span)
            m = bad.get(s.name) if s.name else None
            m = m or lines.get(s.line)
            if m or s.kind == "bad":
                it.setIcon(0, icon("error"))
                it.setForeground(0, QtGui.QBrush(QtGui.QColor("#c0392b" if not m or m.level == "error" else "#b7791f")))
                it.setToolTip(0, m.text if m else s.error)
                if parent is not self:
                    parent.setExpanded(True)
            if after:
                it.setForeground(0, QtGui.QBrush(QtGui.QColor("#a0a6ad")))
                f = it.font(0)
                f.setItalic(True)
                it.setFont(0, f)
            for i in s.items:
                sub = QtWidgets.QTreeWidgetItem(it, [i.name or i.kind])
                c = getattr(i.expr, "name", "") if i.kind == "shape" else ""
                sub.setIcon(0, icon(specs.SHAPES[c][1] if c in specs.SHAPES else "error" if i.kind == "bad" else "outline"))
                sub.setData(0, QtCore.Qt.UserRole, f"{s.name}/{i.name}")
            if s.name and f"{s.name}" in opened:
                it.setExpanded(True)
            if stop and s.name == stop:
                after = True
                bar = QtWidgets.QTreeWidgetItem(self, [tr("──  stopped here: the lines below are waiting  ──")])
                bar.setForeground(0, QtGui.QBrush(QtGui.QColor("#1f8a9e")))
                bar.setToolTip(0, tr("Double-click to go back to the end"))
                bar.setData(0, QtCore.Qt.UserRole, "#stop")
        for k, g in groups.items():
            g.setText(0, f"{k} ({g.childCount()})")
        if keep:
            self.select_name(keep, quiet=True)

    @staticmethod
    def label(s, r):
        if s.kind in ("param", "let"):
            q = r.values.get(s.name) if r else None
            return f"{s.name} = {show(q)}" if isinstance(q, Q) else s.name
        if s.kind in ("material", "designation", "color"):
            return f"{specs.KIND_NAMES[s.kind]}{tr(': ')}{s.data.get('name') or s.data.get('text') or s.data.get('color') or ''}"
        if s.kind == "use":
            f = s.expr.args[0].value if s.expr and s.expr.args and hasattr(s.expr.args[0], "value") else ""
            return f"{s.name}  ({f})"
        if s.kind == "sketch":
            return tr("{0}  — Sketch", s.name)
        if s.name:
            return f"{s.name}  — {specs.title_of(s)}"
        return specs.title_of(s)

    def all_items(self):
        it = QtWidgets.QTreeWidgetItemIterator(self)
        while it.value():
            yield it.value()
            it += 1

    def current_name(self):
        it = self.currentItem()
        return it.data(0, QtCore.Qt.UserRole) if it else None

    def select_name(self, name, quiet=False):
        for it in self.all_items():
            if it.data(0, QtCore.Qt.UserRole) == name:
                self.setCurrentItem(it)
                if not quiet:
                    self.scrollToItem(it)
                return True
        return False

    def follow(self):
        n = views.feature_at()
        if n:
            self.select_name(n)

    def stmt_of(self, it):
        n = it.data(0, QtCore.Qt.UserRole) if it else None
        if not n or n.startswith("#"):
            return None
        d = session.doc()
        span = it.data(0, QtCore.Qt.UserRole + 1)
        if "/" in n:
            return d.find(n.split("/")[0])
        for s in d.stmts:
            if span and tuple(s.span) == tuple(span):
                return s
        return d.find(n)

    def click(self, it, _=0):
        s = self.stmt_of(it)
        if s is None:
            return
        session.selected.emit(session.active, s.name or f"@{s.line}")
        if s.kind in ("feature", "use"):
            views.highlight(s.name)

    @guarded
    def edit_item(self, it):
        n = it.data(0, QtCore.Qt.UserRole)
        if n == "#stop":
            session.set_rollback(session.active, None)
            return
        s = self.stmt_of(it)
        if s is None and it.data(0, QtCore.Qt.UserRole + 1):
            return
        if s is not None:
            edit_statement(s)

    def menu(self, pos):
        it = self.itemAt(pos)
        if it is None:
            return
        m = QtWidgets.QMenu(self)
        name = session.active
        span = it.data(0, QtCore.Qt.UserRole + 1)
        if it.data(0, QtCore.Qt.UserRole) is None and span:
            s = next(s for s in session.doc().stmts if tuple(s.span) == tuple(span))
            m.addAction(tr("Redo"), guarded(lambda: session.apply(edit.restore(session.text(), s), tr("Restore a line"), name)))
            m.addAction(icon("delete"), tr("Delete"), guarded(lambda: session.apply(edit.delete(session.text(), s), tr("Delete"), name)))
            m.exec(self.viewport().mapToGlobal(pos))
            return
        s = self.stmt_of(it)
        if s is None:
            return
        a = m.addAction(tr("Edit…"), guarded(lambda: edit_statement(s)))
        m.setDefaultAction(a)
        if s.kind == "use":
            m.addAction(icon("part"), tr("Open the part"), guarded(lambda: session.open_file(s.expr.args[0].value)))
            m.addAction(icon("move"), tr("Move…"), guarded(lambda: Gui.runCommand("Partdown_MovePart")))
        if s.name:
            m.addAction(tr("Rename…"), guarded(lambda: rename(s)))
        m.addSeparator()
        m.addAction(tr("Move up"), guarded(lambda: session.apply(edit.move(session.text(), s, True), tr("Move {0} up", s.name), name)))
        m.addAction(tr("Move down"), guarded(lambda: session.apply(edit.move(session.text(), s, False), tr("Move {0} down", s.name), name)))
        if s.kind in ("feature", "sketch", "frame") and s.name and not session.is_asm():
            m.addAction(tr("Go back to this step"), lambda: session.set_rollback(name, s.name))
        m.addAction(icon("off"), tr("Suspend"), guarded(lambda: suppress(s)))
        m.addAction(icon("delete"), tr("Delete"), guarded(lambda: delete(s)))
        m.addSeparator()
        m.addAction(tr("See in the text"), lambda: (dock("Text").show(), dock("Text").raise_(),
                                                   session.selected.emit(name, s.name or f"@{s.line}")))
        m.exec(self.viewport().mapToGlobal(pos))

    def keyPressEvent(self, e):
        if e.key() == QtCore.Qt.Key_Delete:
            s = self.stmt_of(self.currentItem())
            if s:
                guarded(delete)(s)
            return
        if e.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and self.currentItem():
            self.edit_item(self.currentItem())
            return
        super().keyPressEvent(e)


def _confirm(s, verb):
    deps = edit.dependents(session.doc(), s)
    if not deps:
        return True
    names = ", ".join(x.name or tr("line {0}", x.line) for x in deps[:10]) + ("…" if len(deps) > 10 else "")
    r = QtWidgets.QMessageBox.question(None, "Partdown CAD", tr("{0} line(s) depend on '{1}' and will fail:\n{2}\n\n{3} anyway?", len(deps), s.name, names, verb))
    return r == QtWidgets.QMessageBox.Yes


def delete(s):
    if _confirm(s, tr("Delete")):
        session.apply(edit.delete(session.text(), s), tr("Delete {0}", s.name))


def suppress(s):
    if _confirm(s, tr("Suspend")):
        session.apply(edit.suppress(session.text(), s), tr("Suspend {0}", s.name))


def rename(s, new=None):
    old = s.name
    if new is None:
        new, ok = QtWidgets.QInputDialog.getText(None, tr("Rename"), tr("New name:"), text=old)
        if not ok or not new.strip() or new.strip() == old:
            return
    new = new.strip()
    name = session.active
    text = edit.rename(session.text(), old, new)
    edit.validate(session.text(), text)
    # names of a part are also read by the files that use it
    base = os.path.basename(name)
    changes = []
    for u in session.project.users(name) if s.kind in ("param", "let", "frame", "feature") else []:
        if not u.endswith((".part", ".asm")):
            continue
        d = session.project.doc(u)
        uses = {x.name for x in d.stmts if x.kind == "use" and x.expr.args and getattr(x.expr.args[0], "value", "") == base}
        t = edit.rename(d.text, old, new, attr_of=uses)
        if s.kind == "param":
            for x in reversed(Document(t).stmts):
                if x.kind == "use" and x.name in uses and old in x.expr.kwargs:
                    a = t.rfind(old, 0, x.expr.kwargs[old].span[0])
                    t = t[:a] + new + t[a + len(old):]
        if t != d.text:
            changes.append((u, t))
    session.apply(text, tr("Rename {0}", old), name)
    for u, t in changes:
        session.apply(t, tr("Rename {0}", old), u)


def edit_statement(s):
    """Open the right editor for a statement."""
    if s.kind == "sketch":
        from .sketcher import open_sketch
        open_sketch(session.active, s.name)
        return
    if s.kind in ("feature", "joint", "close", "frame") and specs.spec_of(getattr(s.expr, "name", ""), s.kind):
        show_form(StatementForm(s.kind, s.expr.name, s))
        return
    if s.kind == "use" and s.expr.args and hasattr(s.expr.args[0], "value"):
        f = s.expr.args[0].value
        if session.project.exists(f) and f.endswith((".part", ".asm")):
            session.open_file(f)
            return
    if s.kind in ("param", "let"):
        panels["Parameters"].focus(s.name)
        return
    # the rest: the line itself
    text = session.base_text()
    old = text[s.span[0]:s.span[1]]
    new, ok = QtWidgets.QInputDialog.getMultiLineText(None, specs.title_of(s), tr("Text of the line:"), old)
    if ok and new.strip() != old:
        t = edit.splice(text, s.span, new.strip())
        edit.validate(text, t)
        session.apply(t, tr("Edit ") + specs.title_of(s))


# ---------------------------------------------------------------- parameters and joints
class ParamPanel(QtWidgets.QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.rows = {}
        self.joints = {}
        self.shape = None
        session.rebuilt.connect(lambda n: n == session.active and self.fill())
        session.activeChanged.connect(self.fill)
        self.play = QtCore.QTimer(self, interval=40)
        self.play.timeout.connect(self.tick)

    def fill(self):
        r = session.result() if session.active else None
        if r is None:
            self.setWidget(QtWidgets.QWidget())
            self.shape = None
            return
        lets = [s for s in session.doc().stmts if s.kind == "let" and isinstance(r.values.get(s.name), Q)]
        free = [f for f in getattr(r, "freedoms", {}).values() if not f.driven and not f.free]
        key = (session.active, tuple(r.params), tuple(s.name for s in lets), tuple(f.name for f in free),
               tuple(getattr(r, "poses", {})))
        if key != self.shape:
            self.shape = key
            self.build(r, lets, free)
        for n, p in r.params.items():
            self.rows[n].show_value(p)
        text = session.doc().text
        for s in lets:
            w = self.rows[s.name]
            if not w.hasFocus():
                w.setText(text[s.expr.span[0]:s.expr.span[1]])
            w.setToolTip("= " + show(r.values[s.name]))
        for n, w in self.joints.items():
            w.show_value(r.current.get(n, 0))
        if hasattr(self, "info"):
            self.info.setText(self.summary(r))

    @staticmethod
    def summary(r):
        out = []
        if is_assembly(r):
            m, missing = r.total_mass()
            out.append(tr("{0} bodies · mass {1:.1f} g", len(r.items), m * 1000) + (tr(" (without {0} part(s) that have no material)", len(missing)) if missing else ""))
        elif r.body:
            b = r.shape.BoundBox
            out.append(f"{fmt(b.XLength, 2)} × {fmt(b.YLength, 2)} × {fmt(b.ZLength, 2)} mm · volume {r.body.volume / 1000:.3f} cm³")
            if r.mass_kg is not None:
                out.append(tr("mass {0:.2f} g", r.mass_kg * 1000) + (tr(" (stated)") if r.mass_stated else f" · {(r.material or {}).get('name', '')}"))
        return "<br>".join(out)

    def build(self, r, lets, free):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        self.rows, self.joints = {}, {}
        self.info = QtWidgets.QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        if r.params:
            g = QtWidgets.QGridLayout()
            g.setColumnStretch(1, 1)
            for k, (n, p) in enumerate(r.params.items()):
                lb = QtWidgets.QLabel(p.label or n)
                lb.setToolTip(n)
                lb.setWordWrap(True)
                g.addWidget(lb, 2 * k, 0, 1, 2)
                row = ParamRow(n, p)
                g.addWidget(row, 2 * k + 1, 0, 1, 2)
                self.rows[n] = row
            lay.addLayout(g)
        if lets:
            box = QtWidgets.QGroupBox(tr("Computed values"))
            f = QtWidgets.QFormLayout(box)
            f.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
            for s in lets:
                e = QtWidgets.QLineEdit()
                e.setObjectName("let_" + s.name)
                e.editingFinished.connect(guarded(lambda n=s.name, e=e: self.set_let(n, e)))
                f.addRow(s.name, e)
                self.rows[s.name] = e
            lay.addWidget(box)
        if free:
            box = QtWidgets.QGroupBox(tr("Joints"))
            f = QtWidgets.QVBoxLayout(box)
            for fr in free:
                j = JointRow(fr, r)
                j.moved.connect(self.move_joint)
                f.addWidget(j)
                self.joints[fr.name] = j
            row = QtWidgets.QGridLayout()
            b = QtWidgets.QPushButton(tr("File's position"))
            b.clicked.connect(lambda: self.pose({}))
            row.addWidget(b, 0, 0)
            for k, (n, vals) in enumerate(r.poses.items(), 1):
                b = QtWidgets.QPushButton(n)
                b.setIcon(icon("pose"))
                b.clicked.connect(lambda _=0, vals=vals: self.pose(vals))
                row.addWidget(b, k // 2, k % 2)
            f.addLayout(row)
            row = QtWidgets.QHBoxLayout()
            self.anim = QtWidgets.QPushButton(tr("Animate"), checkable=True)
            self.anim.toggled.connect(lambda on: self.play.start() if on else self.play.stop())
            row.addWidget(self.anim)
            b = QtWidgets.QPushButton(tr("Keep this position"))
            b.setToolTip(tr("Writes the joints' position into the file ('at:')"))
            b.clicked.connect(guarded(self.keep_position))
            row.addWidget(b)
            row.addStretch(1)
            f.addLayout(row)
            lay.addWidget(box)
        lay.addStretch(1)
        self.setWidget(w)

    @staticmethod
    def set_let(n, e):
        d = session.doc()
        s = d.find(n)
        if s and e.text().strip() != d.text[s.expr.span[0]:s.expr.span[1]]:
            session.apply(edit.set_param(session.text(), n, e.text()), tr("Edit {0}", n))

    def focus(self, name):
        dock("Parameters").show()
        dock("Parameters").raise_()
        w = self.rows.get(name)
        if w is not None:
            self.ensureWidgetVisible(w)
            (w.box if hasattr(w, "box") else w).setFocus()

    def pose(self, vals):
        session.joint_values[session.active] = dict(vals)
        r = session.result()
        r.solve(vals)
        views.place(session.active)
        for n, w in self.joints.items():
            w.show_value(r.current.get(n, 0))

    def move_joint(self, name, value):
        r = session.result()
        vals = session.joint_values.setdefault(session.active, {})
        vals[name] = value
        r.solve(vals)
        views.place(session.active)
        if r.loop_error > 0.01:
            session.status.emit(tr("The loop doesn't close in this position (gap {0:.2g} mm)", r.loop_error))
        else:
            session.status.emit("")

    def tick(self):
        r = session.result()
        name = next((n for n, w in self.joints.items() if w.slider is not None), None)
        if name is None or r is None or not is_assembly(r):
            self.play.stop()
            return
        w = self.joints[name]
        self.phase = getattr(self, "phase", 0.0) + 0.05
        v = w.low + (w.high - w.low) * (0.5 - 0.5 * math.cos(self.phase))
        w.show_value(v)
        self.move_joint(name, v)

    def keep_position(self):
        r = session.result()
        text = session.text()
        for n, v in session.joint_values.get(session.active, {}).items():
            f = r.freedoms.get(n)
            if f is None or f.driven or abs(v - f.at) < 1e-9:
                continue
            base, _, sub = n.partition(".")
            s = Document(text).find(base, ("joint",))
            if s is None:
                raise PartdownError(tr("'{0}' belongs to a subassembly: set its position in its own file", n))
            text = edit.set_kwarg(text, s.expr, "at_" + sub if sub else "at", edit.default_text(Q(v, f.dims)))
        session.joint_values.pop(session.active, None)
        session.apply(text, tr("Keep the joints' position"))


class ParamRow(QtWidgets.QWidget):
    """A box, and a slider when the param has a range."""

    def __init__(self, name, p):
        super().__init__()
        self.name, self.p = name, p
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 4)
        self.slider = None
        if p.low is not None and p.high is not None and p.high.v > p.low.v:
            self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
            self.whole = tuple(p.value.d) == ZERO and all(float(x.v).is_integer() for x in (p.low, p.high, p.default))
            self.slider.setRange(0, int(p.high.v - p.low.v) if self.whole and p.high.v - p.low.v < 1000 else 200)
            self.slider.setToolTip(tr("{0} at {1}", show(p.low), show(p.high)))
            self.slider.valueChanged.connect(self.slid)
            self.slider.sliderReleased.connect(self.release)
            lay.addWidget(self.slider, 1)
        self.box = QtWidgets.QLineEdit()
        self.box.setObjectName("param_" + name)
        self.box.setMaximumWidth(130 if self.slider else 10000)
        self.box.setToolTip(tr("A value with its unit, or a formula"))
        self.box.returnPressed.connect(self.typed)
        self.box.editingFinished.connect(self.typed)
        lay.addWidget(self.box, 0 if self.slider else 1)
        self.wait = QtCore.QTimer(self, singleShot=True, interval=120)
        self.wait.timeout.connect(self.preview)

    def show_value(self, p):
        self.p = p
        d = session.doc()
        s = d.find(self.name, ("param",))
        if s and not self.box.isModified():
            self.box.setText(d.text[s.expr.span[0]:s.expr.span[1]])
        if self.slider and not self.slider.isSliderDown():
            self.slider.blockSignals(True)
            self.slider.setValue(round((p.value.v - p.low.v) / (p.high.v - p.low.v) * self.slider.maximum()))
            self.slider.blockSignals(False)

    def value(self):
        k = self.slider.value() / self.slider.maximum()
        v = self.p.low.v + k * (self.p.high.v - self.p.low.v)
        if self.whole:
            v = round(v)
        elif tuple(self.p.value.d) == LENGTH:
            step = 0.5 if self.p.high.v - self.p.low.v > 20 else 0.1
            v = min(max(round(v / step) * step, self.p.low.v), self.p.high.v)
        return Q(v, self.p.value.d)

    def slid(self):
        s = session.doc().find(self.name, ("param",))
        self.box.setText(edit.same_unit(s.expr, session.text(), self.value()))
        self.wait.start()
        if not self.slider.isSliderDown():
            self.release()

    @guarded
    def preview(self):
        if self.slider.isSliderDown():
            session.preview(edit.set_param(session.base_text(), self.name, self.value()))

    @guarded
    def release(self):
        self.wait.stop()
        session.apply(edit.set_param(session.base_text(), self.name, self.value()), tr("Edit {0}", self.name), merge=True)

    @guarded
    def typed(self):
        if not self.box.isModified():
            return
        self.box.setModified(False)
        d = session.doc()
        s = d.find(self.name, ("param",))
        t = self.box.text().strip().replace(",", ".")
        if re.fullmatch(r"-?\d+(\.\d+)?", t) and tuple(self.p.value.d) != ZERO:
            m = re.search(r"[^\d.\s-].*$", d.text[s.expr.span[0]:s.expr.span[1]])
            t += " " + (m.group() if m and edit.literal(s.expr) else "deg" if tuple(self.p.value.d) != LENGTH else "mm")
        try:
            if t != d.text[s.expr.span[0]:s.expr.span[1]]:
                new = edit.set_param(session.base_text(), self.name, t)
                session.apply(new, tr("Edit {0}", self.name))
        finally:
            self.show_value(self.p)


class JointRow(QtWidgets.QWidget):
    moved = QtCore.Signal(str, float)

    def __init__(self, f, r):
        super().__init__()
        self.f = f
        self.unit = "°" if f.kind == "r" else "mm"
        self.k = math.degrees(1) if f.kind == "r" else 1.0
        self.low, self.high = f.low, f.high
        if self.low is None:
            self.low, self.high = (-math.pi, math.pi) if f.kind == "r" else (-50.0, 50.0)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(QtWidgets.QLabel(f.name))
        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, minimum=0, maximum=1000)
        self.slider.setObjectName("joint_" + f.name)
        self.slider.valueChanged.connect(lambda v: self.set(self.low + v / 1000 * (self.high - self.low)))
        lay.addWidget(self.slider, 1)
        self.box = QtWidgets.QDoubleSpinBox(decimals=3, minimum=self.low * self.k, maximum=self.high * self.k)
        self.box.setSuffix(" " + self.unit)
        self.box.setKeyboardTracking(False)
        self.box.valueChanged.connect(lambda v: self.set(v / self.k))
        lay.addWidget(self.box)

    def show_value(self, v):
        for w in (self.slider, self.box):
            w.blockSignals(True)
        self.slider.setValue(round((v - self.low) / ((self.high - self.low) or 1) * 1000))
        self.box.setValue(v * self.k)
        for w in (self.slider, self.box):
            w.blockSignals(False)

    def set(self, v):
        self.show_value(v)
        self.moved.emit(self.f.name, v)


# ---------------------------------------------------------------- properties
class FormPanel(QtWidgets.QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.form = None
        self.hint()
        session.activeChanged.connect(self.leave)

    def hint(self):
        t = QtWidgets.QLabel(tr("Choose a feature in the toolbar, or double-click a line of the tree to edit it."))
        t.setWordWrap(True)
        t.setAlignment(QtCore.Qt.AlignTop)
        t.setMargin(8)
        self.setWidget(t)

    def show_form(self, form):
        if self.form is not None:
            self.form.cancel()
        self.form = form
        form.done.connect(self.finish)
        self.setWidget(form)

    def finish(self):
        self.form = None
        QtCore.QTimer.singleShot(0, self.hint_if_empty)

    def hint_if_empty(self):
        if self.form is None:
            self.hint()

    def leave(self):
        if self.form is not None and getattr(self.form, "file", session.active) != session.active:
            self.form.cancel()


def show_form(form):
    d = dock("Properties")
    d.show()
    d.raise_()
    panels["Properties"].show_form(form)


# ---------------------------------------------------------------- text
class Highlighter(QtGui.QSyntaxHighlighter):
    def __init__(self, doc, dark):
        super().__init__(doc)

        def fmt_(color, bold=False, italic=False):
            f = QtGui.QTextCharFormat()
            f.setForeground(QtGui.QColor(color))
            f.setFontWeight(QtGui.QFont.Bold if bold else QtGui.QFont.Normal)
            f.setFontItalic(italic)
            return f
        a, b, c, d, e = ("#7cc7d8", "#f0b26b", "#a6d189", "#8d99a6", "#c9a6e8") if dark else \
            ("#12728a", "#b45309", "#2f7d32", "#7a8591", "#6d3fa0")
        words = "partdown part assembly param let sketch on frame use joint close pose fit physics arm check material color mass com " \
                "bought made by designation datum tolerance keep in at or then as".split()
        self.rules = [
            (re.compile(r"\b\d+(?:\.\d+)?(?:/\d+)?(?:\s?(?:mm|cm|m|deg|inch|g|kg|N|MPa|Nm)\b)?"), fmt_(b)),
            (re.compile(r"\b(?:" + "|".join(words) + r")\b(?!\s*:)"), fmt_(a, True)),
            (re.compile(r"\b[a-z_]+(?=\()"), fmt_(e)),
            (re.compile(r'"[^"\n]*"'), fmt_(c)),
            (re.compile(r"//.*$"), fmt_(d, italic=True)),
        ]

    def highlightBlock(self, text):
        for rx, f in self.rules:
            for m in rx.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), f)


class Numbers(QtWidgets.QWidget):
    def __init__(self, ed):
        super().__init__(ed)
        self.ed = ed

    def paintEvent(self, e):
        self.ed.paint_numbers(e)


class TextPanel(QtWidgets.QPlainTextEdit):
    """The file itself. What is typed is built after a short pause."""

    def __init__(self):
        super().__init__()
        f = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont)
        self.setFont(f)
        self.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self.setTabStopDistance(2 * QtGui.QFontMetricsF(f).horizontalAdvance(" "))
        self.hl = Highlighter(self.document(), self.palette().color(QtGui.QPalette.Base).lightness() < 128)
        self.nums = Numbers(self)
        self.blockCountChanged.connect(self.margins)
        self.updateRequest.connect(lambda r, dy: (self.nums.scroll(0, dy) if dy else self.nums.update()))
        self.margins()
        self.timer = QtCore.QTimer(self, singleShot=True, interval=700)
        self.timer.timeout.connect(self.push)
        self.textChanged.connect(self.typed)
        self.cursorPositionChanged.connect(self.moved)
        self._mine = False
        self._setting = False
        session.rebuilt.connect(self.refresh)
        session.activeChanged.connect(lambda: self.refresh(session.active))
        session.selected.connect(self.goto_name)

    def margins(self):
        self.setViewportMargins(self.fontMetrics().horizontalAdvance("0") * (len(str(self.blockCount())) + 2), 0, 0, 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        r = self.contentsRect()
        self.nums.setGeometry(r.left(), r.top(), self.viewportMargins().left(), r.height())

    def paint_numbers(self, e):
        p = QtGui.QPainter(self.nums)
        p.setPen(QtGui.QColor("#8d99a6"))
        b = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(b).translated(self.contentOffset()).top()
        while b.isValid() and top <= e.rect().bottom():
            h = self.blockBoundingRect(b).height()
            p.drawText(0, int(top), self.nums.width() - 6, int(h), QtCore.Qt.AlignRight, str(b.blockNumber() + 1))
            top += h
            b = b.next()

    def refresh(self, name):
        if name != session.active:
            return
        t = session.text().replace("\r\n", "\n") if name else ""
        self.setReadOnly(not name)
        if t != self.toPlainText() and not self._mine:
            self._setting = True
            c = self.textCursor().position()
            v = self.verticalScrollBar().value()
            self.setPlainText(t)
            cur = self.textCursor()
            cur.setPosition(min(c, len(t)))
            self.setTextCursor(cur)
            self.verticalScrollBar().setValue(v)
            self._setting = False
        self.marks()

    def marks(self):
        out = []
        r = session.result() if session.active else None
        for m in r.messages if r else []:
            if m.level == "info" or not m.line:
                continue
            b = self.document().findBlockByNumber(m.line - 1)
            s = QtWidgets.QTextEdit.ExtraSelection()
            s.cursor = QtGui.QTextCursor(b)
            s.cursor.movePosition(QtGui.QTextCursor.EndOfBlock, QtGui.QTextCursor.KeepAnchor)
            s.format.setUnderlineStyle(QtGui.QTextCharFormat.WaveUnderline)
            s.format.setUnderlineColor(QtGui.QColor("#d0453c" if m.level == "error" else "#e8892b"))
            s.format.setToolTip(m.text)
            out.append(s)
        self.setExtraSelections(out)

    def typed(self):
        if not self._setting:
            self.timer.start()

    def push(self):
        if not session.active or self.isReadOnly():
            return
        t = self.toPlainText()
        old = session.text()
        if "\r\n" in old:
            t = t.replace("\n", "\r\n")
        if t == old:
            return
        self._mine = True
        try:
            session.apply(t, tr("Edit the text"), merge=True)
        finally:
            self._mine = False

    def focusOutEvent(self, e):
        if self.timer.isActive():
            self.timer.stop()
            self.push()
        super().focusOutEvent(e)

    def moved(self):
        if not self.hasFocus() or self._setting or not session.active:
            return
        ln = self.textCursor().blockNumber() + 1
        for s in session.doc().stmts:
            if s.name and s.line <= ln <= s.line + session.text()[s.span[0]:s.span[1]].count("\n"):
                panels["Tree"].select_name(s.name)
                return

    def goto_line(self, line):
        c = QtGui.QTextCursor(self.document().findBlockByNumber(line - 1))
        self.setTextCursor(c)
        self.centerCursor()

    def goto_name(self, name, stmt):
        if name != session.active or self.hasFocus():
            return
        if stmt.startswith("@"):
            self.goto_line(int(stmt[1:]))
            return
        s = session.doc().find(stmt)
        if s:
            self.goto_line(s.line)


# ---------------------------------------------------------------- messages
class MessagePanel(QtWidgets.QListWidget):
    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.itemClicked.connect(self.go)
        session.rebuilt.connect(lambda n: n == session.active and self.fill())
        session.activeChanged.connect(self.fill)

    def fill(self):
        self.clear()
        r = session.result() if session.active else None
        n = 0
        for m in sorted(r.messages, key=lambda m: {"error": 0, "warning": 1}.get(m.level, 2)) if r else []:
            it = QtWidgets.QListWidgetItem((tr("Line {0}: ", m.line) if m.line else "") + (f"{m.name}: " if m.name else "") + m.text)
            it.setIcon(icon({"error": "error", "warning": "clash"}.get(m.level, "note")))
            it.setData(QtCore.Qt.UserRole, m.line)
            self.addItem(it)
            n += m.level != "info"
        d = dock("Messages")
        if d:
            d.setWindowTitle(tr("Messages ({0})", n) if n else "Messages")
        if not self.count():
            self.addItem(QtWidgets.QListWidgetItem(icon("check"), tr("No problem")) if r else QtWidgets.QListWidgetItem(""))

    def go(self, it):
        ln = it.data(QtCore.Qt.UserRole)
        if ln:
            dock("Text").show()
            dock("Text").raise_()
            panels["Text"].goto_line(ln)


# ---------------------------------------------------------------- docks
panels = {}
AREAS = [("Project", ProjectPanel, "Left"), ("Tree", TreePanel, "Left"), ("Parameters", ParamPanel, "Right"),
         ("Properties", FormPanel, "Right"), ("Text", TextPanel, "Right"), ("Messages", MessagePanel, "Bottom")]


def dock(name):
    return Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "Partdown_" + name)


def install():
    mw = Gui.getMainWindow()
    last = {}
    for name, cls, area in AREAS:
        d = QtWidgets.QDockWidget(tr(name), mw)
        d.setObjectName("Partdown_" + name)
        panels[name] = cls()
        d.setWidget(panels[name])
        a = getattr(QtCore.Qt, area + "DockWidgetArea")
        mw.addDockWidget(a, d)
        if name in ("Properties", "Text"):
            mw.tabifyDockWidget(last["Right"], d)
        last[area] = d


def arrange():
    mw = Gui.getMainWindow()
    dock("Parameters").raise_()
    mw.resizeDocks([dock("Project"), dock("Parameters")], [270, 360], QtCore.Qt.Horizontal)
    mw.resizeDocks([dock("Project"), dock("Tree")], [330, 420], QtCore.Qt.Vertical)
    mw.resizeDocks([dock("Messages")], [90], QtCore.Qt.Vertical)
