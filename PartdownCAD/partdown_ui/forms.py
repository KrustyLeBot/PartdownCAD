# SPDX-License-Identifier: LGPL-2.1-or-later
"""A form for one statement: a new one or one that is in the file. The 3D view follows while it is filled in."""
import re

from PySide6 import QtCore, QtGui, QtWidgets

from partdown import edit
from partdown.errors import PartdownError
from partdown.lang import Document, Num, SyntaxProblem, parse_expression
from partdown.units import fmt, parse_unit

from . import specs
from .icons import icon
from .session import guarded, session
from .view3d import views
from partdown.i18n import tr

PICK = {"face", "faces", "edges", "features", "plane"}


class Field(QtWidgets.QWidget):
    changed = QtCore.Signal()

    def __init__(self, kind, value="", name="", parent=None):
        super().__init__(parent)
        self.kind = kind
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.combo = None
        if kind == "bool":
            self.w = QtWidgets.QCheckBox()
            self.w.toggled.connect(self.changed)
        elif isinstance(kind, tuple) or kind in ("sketch", "plane", "file", "frame", "joint", "thread", "features"):
            self.w = QtWidgets.QComboBox()
            self.w.setEditable(True)
            self.w.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
            self.w.addItem("")
            self.w.addItems(self.choices(kind))
            self.w.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            self.w.setMinimumContentsLength(8)
            self.w.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.w.editTextChanged.connect(self.changed)
        else:
            self.w = QtWidgets.QLineEdit()
            self.w.textChanged.connect(self.changed)
        lay.addWidget(self.w, 1)
        edit_ = self.w.lineEdit() if isinstance(self.w, QtWidgets.QComboBox) else self.w
        if isinstance(edit_, QtWidgets.QLineEdit) and not isinstance(kind, tuple):
            names = [s.name for s in session.doc().stmts if s.kind in ("param", "let")]
            c = QtWidgets.QCompleter(names, self)
            c.setCaseSensitivity(QtCore.Qt.CaseInsensitive)
            if not isinstance(self.w, QtWidgets.QComboBox):
                edit_.setCompleter(c)
        if kind in ("len", "ang", "num", "int"):
            for sym, k in (("−", -1), ("+", 1)):
                b = QtWidgets.QToolButton(text=sym, autoRepeat=True)
                b.setToolTip(tr("Decrease") if k < 0 else tr("Increase"))
                b.clicked.connect(lambda _=0, k=k: self.step(k))
                lay.addWidget(b)
            edit_.installEventFilter(self)
        if kind in PICK:
            b = QtWidgets.QToolButton()
            b.setIcon(icon("pick"))
            b.setToolTip(tr("Take what is selected in the 3D view"))
            b.clicked.connect(guarded(self.take))
            b.setObjectName("pick_" + name)
            lay.addWidget(b)
        self.set(value)

    @staticmethod
    def choices(kind):
        if isinstance(kind, tuple):
            return list(kind)
        d = session.doc()
        if kind == "sketch":
            return [s.name for s in reversed(d.stmts) if s.kind == "sketch"]
        if kind == "features":
            return [s.name for s in reversed(d.stmts) if s.kind == "feature"]
        if kind == "plane":
            r = session.result()
            return ["xy", "xz", "yz"] + ([n for n in r.frames] if r else [])
        if kind == "thread":
            return [f'"{t}"' for t in ("M2", "M2.5", "M3", "M4", "M5", "M6", "M8", "M10", "M12", "M16")]
        if kind == "file":
            return [f'"{n}"' for n, k, _ in session.project.files() if k in ("step", "part", "drawing", "assembly")]
        if kind == "joint":
            return list(getattr(session.result(), "freedoms", {}))
        if kind == "frame":
            return frame_names(session.result())
        return []

    def eventFilter(self, o, e):
        if e.type() == QtCore.QEvent.KeyPress and e.key() in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down):
            self.step(1 if e.key() == QtCore.Qt.Key_Up else -1)
            return True
        return False

    def step(self, k):
        try:
            t = self.get() or "0"
            n = parse_expression(t)
            lit = edit.literal(n)
        except (SyntaxProblem, ValueError):
            return
        if lit is None or not isinstance(lit[0], Num):
            return
        num, sign = lit
        unit = num.unit or {"len": "mm", "ang": "deg"}.get(self.kind, "")
        v = (num.q.v / parse_unit(unit).v if num.unit else num.q.v) * sign
        big = QtWidgets.QApplication.keyboardModifiers()
        inc = 0.1 if big & QtCore.Qt.ShiftModifier else 10 if big & QtCore.Qt.ControlModifier else 1
        if self.kind == "int":
            inc = max(1, inc)
        v = round(v + k * inc, 6)
        self.set(fmt(v) + (f" {unit}" if unit else ""))

    def take(self):
        self.set(views.reference("face" if self.kind == "plane" else self.kind))

    def get(self):
        if self.kind == "bool":
            return "true" if self.w.isChecked() else ""
        return (self.w.currentText() if isinstance(self.w, QtWidgets.QComboBox) else self.w.text()).strip()

    def set(self, t):
        if self.kind == "bool":
            self.w.setChecked(t == "true")
        elif isinstance(self.w, QtWidgets.QComboBox):
            self.w.setEditText(t)
        else:
            self.w.setText(t)

    def mark(self, bad):
        self.w.setStyleSheet("border: 1px solid #d9534f;" if bad else "")


def frame_names(r):
    out = ["world"]
    if r is None:
        return out
    out += list(getattr(r, "world", {}))
    seen = set()
    for it in getattr(r, "items", []):
        if it.unit is None or hasattr(it.unit, "sub"):
            head = it.label
        else:
            head = it.use
        if head in seen:
            continue
        seen.add(head)
        for f in it.result.frames:
            out.append(f"{head}.{f}")
            if head == it.use and it.count > 1:
                out += [f"{it.use}[{k}].{f}" for k in range(it.count)]
    return out


class StatementForm(QtWidgets.QWidget):
    """Shown in the Properties panel."""
    done = QtCore.Signal()

    def __init__(self, kind, function, stmt=None, preset=None, sketch=None, parent=None):
        super().__init__(parent)
        self.kind, self.function, self.stmt, self.sketch = kind, function, stmt, sketch
        self.file = session.active
        self.title, ic, fields = specs.spec_of(function, kind)
        self.fields = {}
        self.original = {}
        self.name = stmt.name if stmt else session.free_name(preset.pop("name", None) if preset and "name" in preset
                                                             else default_name(kind, function))
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        head = QtWidgets.QHBoxLayout()
        pic = QtWidgets.QLabel()
        pic.setPixmap(icon(ic).pixmap(24, 24))
        head.addWidget(pic)
        t = QtWidgets.QLabel(f"<b>{self.title}</b>")
        head.addWidget(t, 1)
        lay.addLayout(head)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.ExpandingFieldsGrow)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        self.name_edit = QtWidgets.QLineEdit(self.name)
        self.name_edit.setObjectName("field_name")
        self.name_edit.textChanged.connect(self._later)
        form.addRow(tr("Name"), self.name_edit)
        self.more = QtWidgets.QWidget()
        more = QtWidgets.QFormLayout(self.more)
        more.setContentsMargins(0, 0, 0, 0)
        more.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        values = self._values() if stmt else {}
        extra = False
        for slot, label, fk, default, must in fields:
            v = values.get(slot, "") if stmt else (preset or {}).get(slot, default)
            f = Field(fk, v, str(slot))
            f.setObjectName(f"field_{slot}")
            f.changed.connect(self._later)
            self.fields[slot] = f
            self.original[slot] = v if stmt else None
            if must or default or v or len(self.fields) <= 3:
                form.addRow(label, f)
            else:
                more.addRow(label, f)
                extra = True
        lay.addLayout(form)
        if extra:
            b = QtWidgets.QToolButton(text=tr("More options"), checkable=True, autoRaise=True)
            b.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            b.setArrowType(QtCore.Qt.RightArrow)
            b.toggled.connect(lambda on: (self.more.setVisible(on), b.setArrowType(QtCore.Qt.DownArrow if on else
                                                                                  QtCore.Qt.RightArrow)))
            lay.addWidget(b)
            lay.addWidget(self.more)
            self.more.hide()
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        lay.addWidget(self.message)
        self.line = QtWidgets.QLabel()
        self.line.setWordWrap(True)
        self.line.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.line.setStyleSheet("font-family: monospace; color: palette(mid);")
        lay.addWidget(self.line)
        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        box.button(QtWidgets.QDialogButtonBox.Ok).setText(tr("OK"))
        box.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr("Cancel"))
        box.accepted.connect(guarded(self.accept))
        box.rejected.connect(self.cancel)
        lay.addWidget(box)
        lay.addStretch(1)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=300)
        self.timer.timeout.connect(self.refresh)
        QtGui.QShortcut(QtGui.QKeySequence("Escape"), self, self.cancel, context=QtCore.Qt.WidgetWithChildrenShortcut)
        self.timer.start()

    # ------------------------------------------------------------ text
    def _values(self):
        c, text = self.stmt.expr, session.base_text()
        out = {i: text[a.span[0]:a.span[1]] for i, a in enumerate(c.args)}
        out.update({k: text[v.span[0]:v.span[1]] for k, v in c.kwargs.items()})
        return out

    def _later(self):
        self.timer.start()

    def new_line(self):
        args, holes = [], False
        for slot, _, _, _, must in specs.spec_of(self.function, self.kind)[2]:
            v = self.fields[slot].get()
            if not v:
                if isinstance(slot, int):
                    holes = True
                continue
            if isinstance(slot, int):
                if holes:
                    raise PartdownError(tr("choose the items in the 3D view first, then click the arrow to the right of the first field"))
                args.append(edit.check_expression(v))
            else:
                args.append(f"{slot}: {edit.check_expression(v)}")
        call = f"{self.function}({', '.join(args)})"
        name = self.name_edit.text().strip()
        if self.kind == "shape":
            return f"{name} = {call}"
        return {"joint": f"joint {name} = {call}", "close": f"close {name} = {call}", "frame": f"frame {name} = {call}",
                "feature": f"{name} = {call}"}[self.kind]

    def changed_text(self):
        """The file's text with this form's values."""
        base = session.base_text(self.file)
        name = self.name_edit.text().strip()
        if self.stmt is None:
            d = Document(base)
            edit.check_name(d, name)
            ln = self.new_line()
            if self.sketch:
                return edit.add_to_sketch(base, d.find(self.sketch), ln)
            text, _ = session.inserted(base, ln, self.file)
            return text
        text = base
        for slot, f in self.fields.items():
            new, old = f.get(), self.original[slot]
            if new == old:
                continue
            c = self._find(text).expr
            if isinstance(slot, int):
                if slot < len(c.args):
                    if new:
                        text = edit.set_expr(text, c.args[slot], new)
                    else:
                        text = remove_arg(text, c, slot)
                elif new:
                    if slot > len(c.args):
                        raise PartdownError(tr("choose the items in the 3D view first, then click the arrow to the right of the first field"))
                    text = add_arg(text, c, new)
            else:
                text = edit.set_kwarg(text, c, slot, new or None)
        if name != self.stmt.name:
            text = edit.rename(text, self.stmt.name, name)
        return text

    def _find(self, text):
        d = Document(text)
        if self.sketch:
            return next(i for i in d.find(self.sketch).items if i.name == self.stmt.name)
        return d.find(self.stmt.name)

    # ------------------------------------------------------------ life
    def refresh(self):
        missing = [lb for slot, lb, _, _, must in specs.spec_of(self.function, self.kind)[2]
                   if must and not self.fields[slot].get()]
        for slot, _, _, _, must in specs.spec_of(self.function, self.kind)[2]:
            self.fields[slot].mark(must and not self.fields[slot].get())
        if missing:
            self.say(tr("To fill in: ") + ", ".join(missing), "#b7791f")
            return False
        try:
            text = self.changed_text()
            edit.validate(session.base_text(self.file), text)
        except PartdownError as e:
            self.say(str(e), "#c0392b")
            return False
        r = session.preview(text, self.file)
        name = self.name_edit.text().strip()
        mine = [m for m in r.messages if m.name in (name, self.sketch) and m.level != "info"]
        others = [m for m in r.messages if m.level == "error" and m not in mine]
        s = self._line_text(text, name)
        self.line.setText(s)
        if mine:
            self.say("\n".join(m.text for m in mine), "#c0392b" if any(m.level == "error" for m in mine) else "#b7791f")
        elif others and self.stmt:
            self.say(tr("Further down in the file: ") + others[0].text, "#b7791f")
        else:
            self.say("", "")
        return not any(m.level == "error" for m in mine)

    def _line_text(self, text, name):
        d = Document(text)
        s = d.find(name)
        if self.sketch:
            s = next((i for i in d.find(self.sketch).items if i.name == name), None)
        return text[s.span[0]:s.span[1]] if s else ""

    def say(self, t, color):
        self.message.setText(t[:1].upper() + t[1:])
        self.message.setStyleSheet(f"color: {color};" if color else "")

    def accept(self):
        self.timer.stop()
        if not self.refresh():
            if self.message.text().startswith(tr("To fill in")):
                return
            r = QtWidgets.QMessageBox.question(self, "Partdown CAD", self.message.text() + tr("\n\nKeep this line anyway?"))
            if r != QtWidgets.QMessageBox.Yes:
                return
        text = session.text(self.file)
        verb = tr("Edit ") if self.stmt else tr("Add ")
        if self.stmt is None and not self.sketch and self.file in session.rollback:
            session.rollback[self.file] = self.name_edit.text().strip()
        session.apply(text, verb + self.name_edit.text().strip(), self.file)
        self.done.emit()

    def cancel(self):
        self.timer.stop()
        session.cancel_preview()
        self.done.emit()


def add_arg(text, c, new):
    last = c.args[-1].span[1] if c.args else text.index("(", c.func.span[1] - 1) + 1
    rest = bool(c.kwargs) and not c.args
    return text[:last] + (", " if c.args else "") + edit.check_expression(new) + (", " if rest else "") + text[last:]


def remove_arg(text, c, k):
    if k != len(c.args) - 1:
        raise PartdownError(tr("this field can't be empty"))
    a, b = c.args[k].span
    if k:
        return text[:c.args[k - 1].span[1]] + text[b:]
    m = re.match(r"\s*,\s*", text[b:])
    return text[:a] + text[b + (m.end() if m else 0):]


def default_name(kind, function):
    if kind == "joint":
        return tr("joint1")
    if kind == "frame":
        return tr("mount")
    return {
        "extrude": tr("extrusion"), "cut": tr("pocket"), "revolve": tr("revolution"), "hole": tr("bore"), "fillet": tr("rounding"),
        "chamfer": tr("chamfer"), "shell": tr("hollow"), "draft": tr("taper"), "rib": tr("stiffener"), "thread": tr("screwthread"),
        "repeat": "copies", "spin": "copies", "mirror": tr("mirrored_copy"), "loft": tr("lofted"), "sweep": tr("swept"), "offset": tr("offset_faces"),
        "move": tr("moved_faces"), "delete": tr("removed_faces"), "thicken": tr("thickened"), "fill": tr("dome"), "split": tr("half"), "lip": tr("rim"),
        "flange": tr("bend"), "import": tr("imported"), "rect": tr("rectangle"), "circle": tr("circle1"), "slot": tr("slot1"), "polygon": tr("polygon1"),
        "ngon": tr("hexagon"), "stroke": tr("stroke1"), "gear": tr("gear1"), "text": tr("text1"), "path": tr("outline1"),
    }.get(function, function)
