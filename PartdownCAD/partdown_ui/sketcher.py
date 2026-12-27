# SPDX-License-Identifier: LGPL-2.1-or-later
"""The sketch editor: a flat view of the sketch's plane, where shapes are drawn and dragged.

Every gesture ends as a change to the sketch's lines of text.
"""
import math

import FreeCADGui as Gui
from PySide6 import QtCore, QtGui, QtWidgets

from partdown import edit
from partdown.errors import PartdownError
from partdown.evalr import is_point
from partdown.lang import Call, Document, ListLit, walk
from partdown.units import Q, UnitError, fmt

from . import specs
from .forms import StatementForm
from .icons import icon
from .session import guarded, session
from partdown.i18n import tr

QP = QtCore.QPointF
TOOLS = [
    ("select", tr("Select"), tr("Click a shape, drag its handles (Esc)"), "S"),
    ("rect", tr("Rectangle"), tr("Two opposite corners"), "R"),
    ("circle", tr("Circle"), tr("Center, then a point of the rim"), "C"),
    ("slot", tr("Slot"), tr("The two centers, then the width"), "O"),
    ("path", tr("Outline"), tr("Points one after the other; A switches between line and arc; click the start or press Enter to close"), "L"),
    ("ngon", tr("Hexagon"), tr("Center, then a flat"), "H"),
    ("ellipse", tr("Ellipse"), tr("Center, then a corner of its frame"), "E"),
    ("spline", tr("Closed curve"), tr("Points one after the other, Enter to close"), "B"),
    ("stroke", tr("Thick stroke"), tr("Points one after the other, Enter to finish"), "T"),
    ("gear", tr("Gear"), tr("Center"), "G"),
    ("text", "Text", tr("Starting point"), "X"),
    ("import", tr("SVG or DXF"), tr("A drawing of the project"), ""),
]
_editors = {}


def edge_points(e):
    c = type(e.Curve).__name__
    if c in ("Line", "LineSegment") or len(e.Vertexes) == 2 and e.Length < 1e-6:
        return [e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)]
    n = max(12, min(120, int(e.Length)))
    if c == "Circle":
        n = max(8, int(96 * abs(e.LastParameter - e.FirstParameter) / (2 * math.pi)))
    return [e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * k / n) for k in range(n + 1)]


def path_of(faces):
    p = QtGui.QPainterPath()
    p.setFillRule(QtCore.Qt.OddEvenFill)
    for f in faces:
        for w in f.Wires:
            first = True
            for e in w.OrderedEdges:
                pts = edge_points(e)
                if e.Orientation == "Reversed":
                    pts.reverse()
                for q in pts[0 if first else 1:]:
                    p.moveTo(q.x, q.y) if first else p.lineTo(q.x, q.y)
                    first = False
            p.closeSubpath()
    return p


class Handle(QtWidgets.QGraphicsRectItem):
    """A point to drag. ``move(x, y)`` gives the new text of the file."""

    def __init__(self, ed, x, y, move, tip, round_=False):
        super().__init__(-4.5, -4.5, 9, 9)
        self.ed, self.move, self.start = ed, move, (x, y)
        self.setPos(x, y)
        self.setFlag(self.GraphicsItemFlag.ItemIgnoresTransformations)
        self.setBrush(QtGui.QColor("#e8892b" if round_ else "#ffffff"))
        self.setPen(QtGui.QPen(QtGui.QColor("#1f8a9e"), 1.6))
        self.setZValue(50)
        self.setToolTip(tip)
        self.setCursor(QtCore.Qt.SizeAllCursor)


class Canvas(QtWidgets.QGraphicsView):
    def __init__(self, ed):
        super().__init__(ed)
        self.ed = ed
        self.setScene(QtWidgets.QGraphicsScene(self))
        self.scene().setSceneRect(-5000, -5000, 10000, 10000)
        self.setRenderHint(QtGui.QPainter.Antialiasing)
        self.scale(4, -4)
        self.setTransformationAnchor(self.ViewportAnchor.NoAnchor)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setBackgroundBrush(QtGui.QColor("#f7f9fb"))
        self._pan = None

    def zoom_to(self, r):
        r = r.adjusted(-r.width() * .15 - 2, -r.height() * .15 - 2, r.width() * .15 + 2, r.height() * .15 + 2)
        self.fitInView(r, QtCore.Qt.KeepAspectRatio)

    def drawBackground(self, p, r):
        super().drawBackground(p, r)
        px = 1 / max(1e-9, self.transform().m11())
        step = 1.0
        while step / px < 7:
            step *= 5 if str(step)[0] == "1" else 2
        for k, color in ((step, "#e6ebf0"), (step * 10, "#cfd8e0")):
            p.setPen(QtGui.QPen(QtGui.QColor(color), 0))
            x = math.floor(r.left() / k) * k
            while x < r.right():
                p.drawLine(QP(x, r.top()), QP(x, r.bottom()))
                x += k
            y = math.floor(r.top() / k) * k
            while y < r.bottom():
                p.drawLine(QP(r.left(), y), QP(r.right(), y))
                y += k
        p.setPen(QtGui.QPen(QtGui.QColor("#d0453c"), 0))
        p.drawLine(QP(r.left(), 0), QP(r.right(), 0))
        p.setPen(QtGui.QPen(QtGui.QColor("#3c9d57"), 0))
        p.drawLine(QP(0, r.top()), QP(0, r.bottom()))

    def wheelEvent(self, e):
        k = 1.2 if e.angleDelta().y() > 0 else 1 / 1.2
        a = self.mapToScene(e.position().toPoint())
        self.scale(k, k)
        b = self.mapToScene(e.position().toPoint())
        self.translate(b.x() - a.x(), b.y() - a.y())

    def mousePressEvent(self, e):
        if e.button() in (QtCore.Qt.MiddleButton, QtCore.Qt.RightButton):
            self._pan = e.position()
            return
        if e.button() == QtCore.Qt.LeftButton:
            self.ed.press(self.mapToScene(e.position().toPoint()), e)

    def mouseMoveEvent(self, e):
        if self._pan is not None:
            a, b = self.mapToScene(self._pan.toPoint()), self.mapToScene(e.position().toPoint())
            self.translate(b.x() - a.x(), b.y() - a.y())
            self._pan = e.position()
            return
        self.ed.hover(self.mapToScene(e.position().toPoint()), e)

    def mouseReleaseEvent(self, e):
        if self._pan is not None and e.button() != QtCore.Qt.LeftButton:
            self._pan = None
            return
        if e.button() == QtCore.Qt.LeftButton:
            self.ed.release(self.mapToScene(e.position().toPoint()), e)

    def mouseDoubleClickEvent(self, e):
        self.mousePressEvent(e)

    def contextMenuEvent(self, e):
        pass


class SketchEditor(QtWidgets.QWidget):
    def __init__(self, file, name):
        super().__init__()
        self.file, self.name = file, name
        self.setWindowTitle(tr("Sketch {0}", name))
        self.setWindowIcon(icon("sketch"))
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QtWidgets.QToolBar()
        bar.setIconSize(QtCore.QSize(22, 22))
        self.group = QtGui.QActionGroup(self)
        self.actions_ = {}
        for key, title, tip, short in TOOLS:
            a = bar.addAction(icon(key if key != "import" else "drawing"), title)
            a.setToolTip(f"<b>{title}</b>{' (' + short + ')' if short else ''}<br>{tip}")
            a.setCheckable(True)
            a.triggered.connect(lambda _=0, k=key: self.set_tool(k))
            self.group.addAction(a)
            self.actions_[key] = a
        bar.addSeparator()
        a = bar.addAction(icon("outline"), tr("Outline of the face"))
        a.setToolTip(tr("Reuse the outline of the face under the sketch"))
        a.triggered.connect(guarded(lambda: self.add(f"{self.fresh('face')} = outline()")))
        a = bar.addAction(icon("subtract"), tr("Subtract"))
        a.setToolTip(tr("Take one shape away from another: choose the first, click this button, then click the second"))
        a.triggered.connect(self.start_subtract)
        a = bar.addAction(icon("mirror"), tr("Mirror"))
        a.setToolTip(tr("Mirrored copy of the chosen shape"))
        a.triggered.connect(guarded(self.mirror))
        a = bar.addAction(icon("spin"), tr("Copies around the center"))
        a.triggered.connect(guarded(self.spin))
        a = bar.addAction(icon("delete"), tr("Delete the shape"))
        a.triggered.connect(guarded(self.delete))
        bar.addSeparator()
        self.snap = QtWidgets.QComboBox()
        self.snap.addItems([tr("0.1 mm grid"), tr("0.5 mm grid"), tr("1 mm grid"), tr("5 mm grid"), tr("No grid")])
        self.snap.setCurrentIndex(2)
        self.snap.setToolTip(tr("Step of the clicked points; existing points always attract the cursor"))
        bar.addWidget(self.snap)
        spacer = QtWidgets.QWidget()
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        bar.addWidget(spacer)
        done = QtWidgets.QToolButton(text=tr("Finish the sketch"))
        done.setIcon(icon("close"))
        done.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        done.clicked.connect(self.finish)
        done.setObjectName("sketch_done")
        bar.addWidget(done)
        lay.addWidget(bar)
        self.canvas = Canvas(self)
        lay.addWidget(self.canvas, 1)
        self.foot = QtWidgets.QLabel()
        self.foot.setMargin(4)
        self.foot.setWordWrap(True)
        lay.addWidget(self.foot)
        self.tool = "select"
        self.clicks = []
        self.arcs = []
        self.arc = False
        self.chosen = None
        self.subtract_from = None
        self.shapes = {}
        self.handles = []
        self.rubber = None
        self.drag = None
        self.targets = []
        self.first = True
        session.rebuilt.connect(self.on_rebuilt)
        self.set_tool("select")
        self.reload()

    # ------------------------------------------------------------ the sketch as it is
    def stmt(self, text=None):
        return Document(text if text is not None else session.text(self.file)).find(self.name, ("sketch",))

    def on_rebuilt(self, f):
        if f == self.file and not self.drag:
            self.reload()

    def value(self):
        r = session.result(self.file)
        return r.sketches.get(self.name) if r and hasattr(r, "sketches") else None

    def reload(self):
        sc = self.canvas.scene()
        sc.clear()
        self.rubber = None
        self.handles = []
        self.shapes = {}
        st = self.stmt()
        sk = self.value()
        if st is None:
            QtCore.QTimer.singleShot(0, self.close_window)
            return
        self.background(sk)
        box = QtCore.QRectF()
        for i in st.items:
            sh = sk.shapes.get(i.name) if sk else None
            if sh is None or not hasattr(sh, "faces"):
                continue
            it = QtWidgets.QGraphicsPathItem(path_of(sh.faces))
            used = i.name in sk.used
            pen = QtGui.QPen(QtGui.QColor("#9fb4c2" if used else "#12728a"), 2 if not used else 1.3)
            if used:
                pen.setStyle(QtCore.Qt.DashLine)
            pen.setCosmetic(True)
            it.setPen(pen)
            if not used:
                it.setBrush(QtGui.QColor(31, 138, 158, 40))
            it.setZValue(5 if used else 4)
            it.setToolTip(i.name)
            it.setData(0, i.name)
            sc.addItem(it)
            self.shapes[i.name] = it
            box = box.united(it.boundingRect())
        if self.chosen not in {i.name for i in st.items}:
            self.chosen = None
        if self.first:
            self.first = False
            b = box if not box.isEmpty() else self.back_box if not self.back_box.isEmpty() else QtCore.QRectF(-30, -20, 60, 40)
            if self.back_box.isValid() and not box.isEmpty() and self.back_box.width() < 6 * box.width():
                b = b.united(self.back_box)
            QtCore.QTimer.singleShot(0, lambda: self.canvas.zoom_to(b))
            self.canvas.zoom_to(b)
        self.choose(self.chosen, form=False)
        r = session.result(self.file)
        names = {i.name for i in st.items} | {self.name}
        bad = [m for m in r.messages if m.name in names and m.level == "error"] if r else []
        self.error = bad[0].text if bad else ""
        self.say()

    def background(self, sk):
        """Edges of the part, seen straight onto the plane."""
        self.targets = [(0.0, 0.0)]
        self.back_box = QtCore.QRectF()
        r = session.result(self.file)
        if sk is None or r is None:
            return
        body = None
        for n, b in r.steps:
            d = session.doc(self.file)
            s, me = d.find(n), d.find(self.name)
            if s and me and s.line < me.line:
                body = b
        if body is None:
            return
        inv = sk.placement.inverse()
        p, on = QtGui.QPainterPath(), QtGui.QPainterPath()
        edges = body.shape.Edges
        for e in edges[:3000]:
            if e.Length < 1e-6:
                continue
            pts = [inv.multVec(q) for q in edge_points(e)]
            flat = all(abs(q.z) < 1e-4 for q in pts)
            path = on if flat else p
            path.moveTo(pts[0].x, pts[0].y)
            for q in pts[1:]:
                path.lineTo(q.x, q.y)
            if len(self.targets) < 800:
                ends = [pts[0], pts[-1], pts[len(pts) // 2]] if len(pts) == 2 else [pts[0], pts[-1]]
                if type(e.Curve).__name__ == "Circle":
                    ends.append(inv.multVec(e.Curve.Center))
                if len(pts) == 2:
                    ends.append((pts[0] + pts[1]) / 2)
                self.targets += [(q.x, q.y) for q in ends]
        for path, color, w in ((p, "#c3ccd4", 1), (on, "#5f7180", 1.6)):
            pen = QtGui.QPen(QtGui.QColor(color), w)
            pen.setCosmetic(True)
            self.canvas.scene().addPath(path, pen).setZValue(1)
            self.back_box = self.back_box.united(path.boundingRect())

    # ------------------------------------------------------------ choosing and handles
    def item_at(self, p):
        px = 1 / max(1e-9, self.canvas.transform().m11())
        best = None
        for n, it in self.shapes.items():
            st = QtGui.QPainterPathStroker()
            st.setWidth(8 * px)
            if st.createStroke(it.path()).contains(p):
                area = it.boundingRect().width() * it.boundingRect().height()
                if best is None or area < best[0]:
                    best = (area, n)
        if best is None:
            for n, it in self.shapes.items():
                if it.path().contains(p) and it.pen().style() != QtCore.Qt.DashLine:
                    area = it.boundingRect().width() * it.boundingRect().height()
                    if best is None or area < best[0]:
                        best = (area, n)
        return best[1] if best else None

    def choose(self, name, form=True):
        self.chosen = name
        for h in self.handles:
            if h.scene():
                self.canvas.scene().removeItem(h)
        self.handles = []
        for n, it in self.shapes.items():
            pen = it.pen()
            pen.setColor(QtGui.QColor("#e8892b" if n == name else "#9fb4c2" if pen.style() == QtCore.Qt.DashLine else "#12728a"))
            it.setPen(pen)
        if not name:
            return
        st = self.stmt()
        i = next((i for i in st.items if i.name == name), None)
        if i is None:
            return
        try:
            self.make_handles(i.expr)
        except (PartdownError, UnitError):
            pass
        if form:
            self.show_shape_form(i)

    def show_shape_form(self, i):
        from .panels import show_form
        fn = getattr(i.expr, "name", "")
        s = specs.SHAPES.get(fn)
        if s and s[2]:
            show_form(StatementForm("shape", fn, i, sketch=self.name))
            self.canvas.setFocus()
        elif i.kind == "shape":
            show_form(LineForm(self, i))

    def ev(self, node):
        b = session.result(self.file).builder
        return b.ev(node)

    def num(self, node):
        v = self.ev(node)
        return v.v if isinstance(v, Q) else None

    def point(self, node):
        v = self.ev(node)
        return (v[0].v, v[1].v) if is_point(v) and len(v) == 2 else None

    def make_handles(self, expr):
        """Handles for every primitive written in this expression, except inside moves and copies."""
        hidden = set()
        for n in walk(expr):
            if isinstance(n, Call) and n.name in ("move", "turn", "repeat", "spin", "mirror", "offset", "round"):
                hidden |= {id(x) for a in n.args for x in walk(a)}
        for n in walk(expr):
            if isinstance(n, Call) and n.name in specs.SHAPES and id(n) not in hidden:
                self.call_handles(n)

    def add_handle(self, x, y, move, tip, round_=False):
        h = Handle(self, x, y, move, tip, round_)
        self.canvas.scene().addItem(h)
        self.handles.append(h)

    def move_point(self, node):
        """callable(x, y) -> text, for a point written as [x, y]."""
        now = self.point(node)
        if now is None:
            return None
        if not isinstance(node, ListLit) or len(node.items) != 2:
            return None

        def go(x, y):
            t = session.base_text(self.file)
            t = edit.move_value(t, node.items[1], (y, now[1]))
            return edit.move_value(t, node.items[0], (x, now[0]))
        return go

    def move_length(self, call, slot, now, scale=1.0):
        node = call.args[slot] if isinstance(slot, int) else call.kwargs[slot]
        return lambda v: edit.move_value(session.base_text(self.file), node, (max(v * scale, 0.01), now))

    def call_handles(self, c):
        k = c.kwargs
        center = (0.0, 0.0)
        ckey = "at" if c.name in ("text", "import") else "center"
        if c.name in ("rect", "circle", "ngon", "ellipse", "gear", "text", "import"):
            if ckey in k:
                center = self.point(k[ckey]) or center
                mv = self.move_point(k[ckey])
            else:
                def mv(x, y):
                    return edit.set_kwarg(session.base_text(self.file), c, ckey, edit.point_text(x, y))
            if mv:
                self.add_handle(*center, mv, tr("Move"), True)
        turn = self.num(k["turn"]) if "turn" in k else 0.0
        cs, sn = math.cos(turn), math.sin(turn)

        def local(x, y):
            dx, dy = x - center[0], y - center[1]
            return dx * cs + dy * sn, -dx * sn + dy * cs

        def world(x, y):
            return center[0] + x * cs - y * sn, center[1] + x * sn + y * cs
        if c.name in ("rect", "ellipse") and len(c.args) >= 2:
            w, h = self.num(c.args[0]), self.num(c.args[1])
            fw, fh = self.move_length(c, 0, w, 2), self.move_length(c, 1, h, 2)
            self.add_handle(*world(w / 2, 0), lambda x, y: fw(abs(local(x, y)[0])), tr("Width"))
            self.add_handle(*world(0, h / 2), lambda x, y: fh(abs(local(x, y)[1])), tr("Height"))

            def both(x, y):
                a, b = local(x, y)
                t = edit.move_value(session.base_text(self.file), c.args[1], (max(abs(b) * 2, .01), h))
                return edit.move_value(t, c.args[0], (max(abs(a) * 2, .01), w))
            if c.name == "rect":
                self.add_handle(*world(w / 2, h / 2), both, tr("Width and height"))
        elif c.name == "circle":
            slot = "d" if "d" in k else "r" if "r" in k else None
            if slot:
                v = self.num(k[slot])
                f = self.move_length(c, slot, v, 2 if slot == "d" else 1)
                self.add_handle(center[0] + v / (2 if slot == "d" else 1), center[1],
                                lambda x, y: f(math.hypot(x - center[0], y - center[1])), tr("Diameter"))
        elif c.name == "ngon" and "across" in k:
            v = self.num(k["across"])
            f = self.move_length(c, "across", v, 2)
            self.add_handle(*world(0, v / 2), lambda x, y: f(math.hypot(x - center[0], y - center[1])), tr("Across flats"))
        elif c.name == "slot":
            for key in ("from", "to"):
                p, mv = self.point(k[key]), self.move_point(k[key])
                if mv:
                    self.add_handle(*p, mv, tr("End"), True)
            a, b, w = self.point(k["from"]), self.point(k["to"]), self.num(k["width"])
            ln = math.hypot(b[0] - a[0], b[1] - a[1]) or 1
            nx, ny = -(b[1] - a[1]) / ln, (b[0] - a[0]) / ln
            f = self.move_length(c, "width", w, 2)
            self.add_handle((a[0] + b[0]) / 2 + nx * w / 2, (a[1] + b[1]) / 2 + ny * w / 2,
                            lambda x, y: f(abs((x - a[0]) * nx + (y - a[1]) * ny)), tr("Width"))
        elif c.name in ("polygon", "spline", "stroke", "path"):
            nodes = []
            for a in c.args:
                if isinstance(a, ListLit) and a.items and isinstance(a.items[0], ListLit):
                    nodes += a.items
                elif isinstance(a, ListLit):
                    nodes.append(a)
                elif isinstance(a, Call):
                    for b in list(a.args) + [a.kwargs[q] for q in ("through", "center") if q in a.kwargs]:
                        if isinstance(b, ListLit) and b.items and isinstance(b.items[0], ListLit):
                            nodes += b.items
                        else:
                            nodes.append(b)
            for n in nodes:
                mv = self.move_point(n)
                if mv:
                    self.add_handle(*self.point(n), mv, tr("Point"), True)

    # ------------------------------------------------------------ pointer
    def snapped(self, p, e=None):
        px = 1 / max(1e-9, self.canvas.transform().m11())
        x, y = p.x(), p.y()
        if e is not None and e.modifiers() & QtCore.Qt.ControlModifier:
            return x, y
        near = None
        extra = [(h.start[0], h.start[1]) for h in self.handles if not self.drag or h is not self.drag[0]] + self.clicks
        for a, b in self.targets + extra:
            d = math.hypot(a - x, b - y)
            if d < 9 * px and (near is None or d < near[0]):
                near = (d, a, b)
        if near:
            return near[1], near[2]
        step = [0.1, 0.5, 1, 5, 0][self.snap.currentIndex()]
        if step:
            gx, gy = round(x / step) * step, round(y / step) * step
            x, y = gx, gy
        last = self.clicks[-1] if self.clicks else None
        for a, b in ([last] if last else []):
            if abs(x - a) < 5 * px:
                x = a
            if abs(y - b) < 5 * px:
                y = b
        return round(x, 4), round(y, 4)

    def press(self, p, e):
        self.canvas.setFocus()
        if self.tool == "select":
            view = self.canvas
            for it in view.items(view.mapFromScene(p)):
                if isinstance(it, Handle):
                    self.drag = [it, False]
                    return
            n = self.item_at(p)
            if self.subtract_from and n and n != self.subtract_from:
                a, self.subtract_from = self.subtract_from, None
                guarded(lambda: self.add(f"{self.fresh(a + '_minus_' + n)} = {a} - {n}"))()
                return
            self.choose(n)
            self.say()
            return
        guarded(self.click)(*self.snapped(p, e))

    def hover(self, p, e):
        x, y = self.snapped(p, e)
        if self.drag:
            h = self.drag[0]
            self.drag[1] = True
            h.setPos(x, y)
            try:
                t = h.move(x, y)
                session.preview(t, self.file, rebuild=False)
                self.redraw_only()
            except (PartdownError, UnitError) as er:
                self.say(str(er))
                return
            self.say(self.line_of(self.chosen))
            return
        self.say(None, x, y)
        if self.clicks:
            self.show_rubber(x, y)

    def release(self, p, e):
        if not self.drag:
            return
        h, moved = self.drag
        self.drag = None
        if not moved:
            return
        t = session.text(self.file)
        from .panels import panels
        f = panels["Properties"].form
        if f is not None:
            f.timer.stop()
        guarded(lambda: session.apply(t, tr("Drag {0}", self.chosen), self.file))()
        self.choose(self.chosen)

    def redraw_only(self):
        """While dragging: rebuild this file up to the sketch, and show the outlines."""
        r = session.project.build(self.file, stop_after=self.name)
        sk = r.sketches.get(self.name)
        if sk is None:
            return
        for n, it in self.shapes.items():
            sh = sk.shapes.get(n)
            if sh is not None:
                it.setPath(path_of(sh.faces))

    # ------------------------------------------------------------ drawing
    def set_tool(self, key):
        self.tool = key
        self.clicks, self.arcs, self.arc = [], [], False
        self.clear_rubber()
        self.actions_[key].setChecked(True)
        self.canvas.setCursor(QtCore.Qt.ArrowCursor if key == "select" else QtCore.Qt.CrossCursor)
        if key == "import":
            from .panels import show_form
            show_form(StatementForm("shape", "import", preset={}, sketch=self.name))
            self.set_tool("select")
            return
        self.say()

    def clear_rubber(self):
        if self.rubber is not None:
            self.canvas.scene().removeItem(self.rubber)
            self.rubber = None

    def fresh(self, base):
        return session.free_name(tr(base), self.file)

    @staticmethod
    def mm(v):
        return edit.number_text(round(v, 3), "mm") if abs(v) > 1e-9 else "0"

    def click(self, x, y):
        t, c = self.tool, self.clicks
        pt, mm = edit.point_text, self.mm
        if t in ("path", "spline", "stroke"):
            px = 1 / self.canvas.transform().m11()
            if len(c) > 2 and math.hypot(x - c[0][0], y - c[0][1]) < 9 * px and t != "stroke":
                self.close_shape()
                return
            if c and math.hypot(x - c[-1][0], y - c[-1][1]) < 1e-6:
                if t == "stroke" and len(c) > 1:
                    self.close_shape()
                return
            c.append((x, y))
            self.arcs.append(self.arc)
            self.show_rubber(x, y)
            self.say()
            return
        c.append((x, y))
        if t == "text":
            v, ok = QtWidgets.QInputDialog.getText(self, "Text", tr("Text to engrave:"))
            self.clicks = []
            if ok and v:
                q = v.replace("\\", "\\\\").replace('"', '\\"')
                self.add(f'{self.fresh("text1")} = text("{q}", height: 6 mm, font: sans, at: {pt(x, y)})')
            return
        if t == "gear":
            self.clicks = []
            self.add(f"{self.fresh('gear1')} = gear(20, module: 2 mm, center: {pt(x, y)})")
            return
        if t == "slot" and len(c) < 3 or len(c) < 2:
            return
        (a, b), (u, v) = c[0], c[1]
        at0 = abs(a) < 1e-9 and abs(b) < 1e-9
        if t == "rect":
            if abs(u - a) < 1e-6 or abs(v - b) < 1e-6:
                c.pop()
                return
            mid = ((a + u) / 2, (b + v) / 2)
            where = "" if mid == (0, 0) else f", center: {pt(*mid)}"
            ln = f"{self.fresh('rectangle')} = rect({mm(abs(u - a))}, {mm(abs(v - b))}{where})"
        elif t == "slot":
            n = math.hypot(u - a, v - b)
            if n < 1e-6:
                c.pop()
                return
            w = 2 * abs((x - a) * (v - b) - (y - b) * (u - a)) / n
            if w < 1e-3:
                c.pop()
                return
            ln = f"{self.fresh('slot1')} = slot(from: {pt(a, b)}, to: {pt(u, v)}, width: {mm(w)})"
        else:
            r = math.hypot(u - a, v - b)
            if r < 1e-6:
                c.pop()
                return
            where = "" if at0 else f", center: {pt(a, b)}"
            if t == "circle":
                ln = f"{self.fresh('circle1')} = circle(d: {mm(2 * r)}{where})"
            elif t == "ngon":
                ln = f"{self.fresh('hexagon')} = ngon(6, across: {mm(2 * r)}{where})"
            else:
                if abs(u - a) < 1e-6 or abs(v - b) < 1e-6:
                    c.pop()
                    return
                ln = f"{self.fresh('ellipse')} = ellipse({mm(2 * abs(u - a))}, {mm(2 * abs(v - b))}{where})"
        self.clicks = []
        self.add(ln)

    def segments(self):
        """The clicked points of a contour as ('line', p) and ('arc', through, p)."""
        out, k = [], 1
        c = self.clicks
        while k < len(c):
            if self.arcs[k] and k + 1 < len(c):
                out.append(("arc", c[k], c[k + 1]))
                k += 2
            else:
                out.append(("line", c[k]))
                k += 1
        return out

    def close_shape(self):
        c, pt = self.clicks, edit.point_text
        need = 2 if self.tool == "stroke" else 3
        if len(c) < need:
            self.say(tr("At least {0} points are needed", need))
            return
        if self.tool == "spline":
            ln = f"{self.fresh('curve')} = spline([{', '.join(pt(*p) for p in c)}])"
        elif self.tool == "stroke":
            ln = f"{self.fresh('stroke1')} = stroke([{', '.join(pt(*p) for p in c)}], width: 2 mm)"
        else:
            segs = self.segments()
            if all(s[0] == "line" for s in segs):
                ln = f"{self.fresh('outline1')} = polygon([{', '.join(pt(*p) for p in c)}])"
            else:
                parts = [pt(*c[0])] + [f"line({pt(*s[1])})" if s[0] == "line" else f"arc({pt(*s[2])}, through: {pt(*s[1])})"
                                       for s in segs]
                ln = f"{self.fresh('outline1')} = path({', '.join(parts)})"
        self.clicks, self.arcs = [], []
        self.add(ln)

    def add(self, line):
        """Write a new shape's line, and choose it."""
        text = session.base_text(self.file)
        st = self.stmt(text)
        name = line.split(" = ")[0]
        new = edit.add_to_sketch(text, st, line)
        edit.validate(text, new)
        self.clear_rubber()
        self.chosen = name
        session.apply(new, tr("Draw {0}", name), self.file)
        self.set_tool("select")
        self.choose(name)

    def show_rubber(self, x, y):
        self.clear_rubber()
        p = QtGui.QPainterPath()
        c = self.clicks
        a, b = c[0]
        t = self.tool
        info = ""
        if t == "rect":
            p.addRect(QtCore.QRectF(QP(a, b), QP(x, y)).normalized())
            info = f"{fmt(abs(x - a), 3)} × {fmt(abs(y - b), 3)} mm"
        elif t in ("circle", "ngon", "ellipse"):
            r = math.hypot(x - a, y - b)
            p.addEllipse(QP(a, b), r if t != "ellipse" else abs(x - a), r if t != "ellipse" else abs(y - b))
            info = f"Ø {fmt(2 * r, 3)} mm" if t != "ellipse" else f"{fmt(2 * abs(x - a), 3)} × {fmt(2 * abs(y - b), 3)} mm"
        elif t == "slot":
            p.moveTo(a, b)
            if len(c) == 1:
                p.lineTo(x, y)
                info = tr("length {0} mm", fmt(math.hypot(x - a, y - b), 3))
            else:
                u, v = c[1]
                p.lineTo(u, v)
                n = math.hypot(u - a, v - b)
                w = 2 * abs((x - a) * (v - b) - (y - b) * (u - a)) / n
                st = QtGui.QPainterPathStroker()
                st.setCapStyle(QtCore.Qt.RoundCap)
                st.setWidth(max(w, 1e-3))
                p = st.createStroke(p)
                info = tr("width {0} mm", fmt(w, 3))
        else:
            p.moveTo(a, b)
            pts = c + [(x, y)]
            k = 1
            flags = self.arcs + [self.arc]
            while k < len(pts):
                if t == "path" and flags[k] and k + 1 < len(pts):
                    for q in _arc(pts[k - 1], pts[k], pts[k + 1]):
                        p.lineTo(*q)
                    k += 2
                else:
                    p.lineTo(*pts[k])
                    k += 1
            u, v = c[-1]
            info = f"{fmt(math.hypot(x - u, y - v), 3)} mm · {fmt(math.degrees(math.atan2(y - v, x - u)), 1)}°"
            for q in c:
                p.addEllipse(QP(*q), .3, .3)
        pen = QtGui.QPen(QtGui.QColor("#e8892b"), 1.8)
        pen.setCosmetic(True)
        self.rubber = self.canvas.scene().addPath(p, pen)
        self.rubber.setZValue(60)
        self.say(info, x, y)

    # ------------------------------------------------------------ actions
    def start_subtract(self):
        if not self.chosen:
            self.say(tr("Choose the starting shape first"))
            return
        self.subtract_from = self.chosen
        self.set_tool("select")
        self.say(tr("Click the shape to take away from '{0}'", self.chosen))

    def _need(self):
        if not self.chosen:
            raise PartdownError(tr("choose a shape first"))
        return self.chosen

    def mirror(self):
        n = self._need()
        ax, ok = QtWidgets.QInputDialog.getItem(self, tr("Mirror"), tr("To the other side of the axis:"), ["y", "x"], 0, False)
        if ok:
            self.add(f"{self.fresh(n + '_sym')} = mirror({n}, across: {ax}) + {n}")

    def spin(self):
        n = self._need()
        k, ok = QtWidgets.QInputDialog.getInt(self, tr("Copies around the center"), tr("Number, original included:"), 6, 2, 1000)
        if ok:
            self.add(f"{self.fresh(n + '_copies')} = spin({n}, count: {k})")

    def delete(self):
        n = self._need()
        st = self.stmt()
        i = next(i for i in st.items if i.name == n)
        users = [o.name for o in st.items if o is not i and n in edit.reads(o)]
        if users:
            raise PartdownError(tr("'{0}' is used to draw {1}: delete that shape first", n, ', '.join(users)))
        self.chosen = None
        from .panels import panels
        f = panels["Properties"].form
        if f is not None:
            f.cancel()
        session.apply(edit.delete(session.text(self.file), i), tr("Delete {0}", n), self.file)

    def line_of(self, name):
        d = Document(session.text(self.file))
        st = d.find(self.name)
        i = next((i for i in st.items if i.name == name), None) if st else None
        return d.text[i.span[0]:i.span[1]] if i else ""

    def say(self, info=None, x=None, y=None):
        tip = next(t for k, _, t, _ in TOOLS if k == self.tool)
        if self.tool == "path" and self.clicks:
            tip = (tr("Arc: point on the way, then end") if self.arc else tr("Line")) + tr(" · A to switch · Enter to close")
        s = f"x {fmt(x, 3)}  y {fmt(y, 3)}   " if x is not None else ""
        self.foot.setText(s + (info or tip) + (f"<br><span style='color:#c0392b'>{self.error}</span>" if getattr(self, "error", "")
                                               else ""))

    def keyPressEvent(self, e):
        k = e.key()
        if k == QtCore.Qt.Key_Escape:
            self.subtract_from = None
            self.set_tool("select")
            self.choose(None)
        elif k in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and self.clicks:
            guarded(self.close_shape)()
        elif k == QtCore.Qt.Key_Backspace and self.clicks:
            self.clicks.pop()
            if self.arcs:
                self.arcs.pop()
            self.clear_rubber()
        elif k == QtCore.Qt.Key_Delete and self.chosen:
            guarded(self.delete)()
        elif k == QtCore.Qt.Key_A and self.tool == "path":
            self.arc = not self.arc
            self.say()
        else:
            for key, _, _, short in TOOLS:
                if short and e.text().upper() == short and not e.modifiers() & ~QtCore.Qt.ShiftModifier:
                    self.set_tool(key)
                    return
            super().keyPressEvent(e)

    def finish(self):
        from .panels import panels
        f = panels["Properties"].form
        if f is not None:
            f.cancel()
        self.close_window()
        session.selected.emit(self.file, self.name)
        used = any(self.name in edit.reads(s) for s in session.doc(self.file).stmts if s.kind == "feature")
        if not used and self.value() is not None:
            from .commands import feature_form
            feature_form("extrude", {0: self.name})

    def close_window(self):
        w = self.parent()
        if isinstance(w, QtWidgets.QMdiSubWindow):
            w.close()

    def closeEvent(self, e):
        _editors.pop((self.file, self.name), None)
        try:
            session.rebuilt.disconnect(self.on_rebuilt)
        except (RuntimeError, TypeError):
            pass
        super().closeEvent(e)


def _arc(a, m, b):
    """Points of the arc through three points."""
    (ax, ay), (bx, by), (cx, cy) = a, m, b
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return [m, b]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    t0, t1, t2 = (math.atan2(p[1] - uy, p[0] - ux) for p in (a, m, b))
    full = 2 * math.pi
    ccw = (t1 - t0) % full < (t2 - t0) % full
    sweep = (t2 - t0) % full if ccw else -((t0 - t2) % full)
    return [(ux + r * math.cos(t0 + sweep * k / 40), uy + r * math.sin(t0 + sweep * k / 40)) for k in range(1, 41)]


class LineForm(QtWidgets.QWidget):
    """For a shape written as a formula: its line."""
    done = QtCore.Signal()

    def __init__(self, ed, item):
        super().__init__()
        self.ed, self.item, self.file = ed, item, ed.file
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel(f"<b>{item.name}</b>"))
        self.box = QtWidgets.QPlainTextEdit(ed.line_of(item.name).split("=", 1)[1].strip())
        self.box.setMaximumHeight(110)
        lay.addWidget(self.box)
        t = QtWidgets.QLabel(tr("'a + b' joins, 'a - b' takes away, 'a & b' keeps the common part."))
        t.setWordWrap(True)
        lay.addWidget(t)
        b = QtWidgets.QPushButton(tr("Apply"))
        b.clicked.connect(guarded(self.accept))
        lay.addWidget(b)
        lay.addStretch(1)
        self.timer = QtCore.QTimer(self)

    def accept(self):
        text = session.base_text(self.file)
        i = next(i for i in self.ed.stmt(text).items if i.name == self.item.name)
        new = edit.set_expr(text, i.expr, self.box.toPlainText())
        edit.validate(text, new)
        session.apply(new, tr("Edit {0}", i.name), self.file)
        self.done.emit()

    def cancel(self):
        self.done.emit()


def open_sketch(file, name):
    ed = _editors.get((file, name))
    area = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    if ed is not None:
        area.setActiveSubWindow(ed.parent())
        return ed
    ed = SketchEditor(file, name)
    _editors[(file, name)] = ed
    sub = area.addSubWindow(ed)
    sub.setAttribute(QtCore.Qt.WA_DeleteOnClose)
    sub.setWindowIcon(icon("sketch"))
    ed.showMaximized()
    sub.showMaximized()
    return ed
