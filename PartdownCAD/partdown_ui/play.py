# SPDX-License-Identifier: LGPL-2.1-or-later
"""The scenes of a .tab file, played in the 3D view."""
import math
import time

import FreeCAD
import FreeCADGui as Gui
from PySide6 import QtCore, QtWidgets

from partdown import simulate
from partdown.errors import PartdownError
from partdown.export import is_assembly, item_shape, rgb
from partdown.simulate import Scene, glyph, layout, shown_as
from partdown.units import Q, UnitError

from .control import _note, _title, open_text, overlay
from .icons import icon
from .panels import panels, show_form
from .session import guarded, session
from .view3d import STEEL, views
from partdown.i18n import tr

FRAME = 33              # ms
CLEAR = 0.75            # how transparent glass is


# ---------------------------------------------------------------- Coin nodes
def _mesh(shape, fine=0.15):
    from pivy import coin
    pts, tris = shape.tessellate(fine)
    sep = coin.SoSeparator()
    h = coin.SoShapeHints()
    h.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
    h.creaseAngle = 0.5
    sep.addChild(h)
    c = coin.SoCoordinate3()
    c.point.setValues(0, len(pts), [tuple(p) for p in pts])
    sep.addChild(c)
    f = coin.SoIndexedFaceSet()
    idx = [i for t in tris for i in (*t, -1)]
    f.coordIndex.setValues(0, len(idx), idx)
    sep.addChild(f)
    return sep


def _material(color, shiny=False, transparency=0.0, glow=False):
    from pivy import coin
    m = coin.SoMaterial()
    m.diffuseColor = color
    m.specularColor = (0.45, 0.45, 0.45) if shiny else (0.1, 0.1, 0.1)
    m.shininess = 0.5 if shiny else 0.1
    if glow:
        m.emissiveColor = color
    m.transparency = transparency
    return m


def _place(node, p):
    node.translation = tuple(p.Base)
    node.rotation.setValue(*p.Rotation.Q)


class Solid:
    """Something that can move, fade, stretch and slide: a prop, or a part of the design that the file changes."""

    def __init__(self, shapes, center, clear=0.0):
        from pivy import coin
        self.center, self.clear = center, clear
        self.node = coin.SoSwitch()
        self.node.whichChild = coin.SO_SWITCH_ALL
        sep = coin.SoSeparator()
        self.node.addChild(sep)
        self.at = coin.SoTransform()
        self.own = coin.SoTransform()
        self.own.center = tuple(center)
        sep.addChild(self.at)
        sep.addChild(self.own)
        self.materials = []
        for shape, color, shiny in shapes:
            s = coin.SoSeparator()
            m = _material(color, shiny, clear)
            self.materials.append(m)
            s.addChild(m)
            s.addChild(_mesh(shape))
            sep.addChild(s)

    def update(self, place, opacity=1.0, scale=(1, 1, 1), shift=(0, 0, 0)):
        from pivy import coin
        self.node.whichChild = coin.SO_SWITCH_ALL if opacity > 0.004 else coin.SO_SWITCH_NONE
        t = 1 - opacity * (1 - self.clear)
        for m in self.materials:
            m.transparency = t
        _place(self.at, place)
        self.own.scaleFactor = tuple(max(1e-4, x) for x in scale)
        self.own.translation = tuple(shift)


class Line:
    """A line of text on the face of a prop, that changes while the scene plays."""

    letters = {}

    def __init__(self, color):
        from pivy import coin
        self.node = coin.SoSeparator()
        self.at = coin.SoTransform()
        self.node.addChild(self.at)
        self.node.addChild(_material(color, glow=True))
        self.row = coin.SoSeparator()
        self.node.addChild(self.row)
        self.text = None

    def update(self, place, text, width, height):
        from pivy import coin
        _place(self.at, place)
        if text == self.text:
            return
        self.text = text
        self.row.removeAllChildren()
        letters, total, size = layout(text, width, height)
        for ch, x in letters:
            shape = glyph(ch)[0]
            if shape is None:
                continue
            if ch not in self.letters:
                self.letters[ch] = _mesh(shape, 0.02)
                self.letters[ch].ref()
            s = coin.SoSeparator()
            t = coin.SoTransform()
            t.translation = ((x - total / 2) * size, -size / 2, 0.3)
            t.scaleFactor = (size, size, size)
            s.addChild(t)
            s.addChild(self.letters[ch])
            self.row.addChild(s)


class Arrow:
    """A force, drawn over everything else."""

    def __init__(self, span):
        from pivy import coin
        self.span = span
        self.node = coin.SoAnnotation()
        self.node.addChild(_material((0.93, 0.36, 0.10), glow=True))
        self.at = coin.SoTransform()
        self.node.addChild(self.at)
        r = span * 0.006
        body = coin.SoSeparator()
        t = coin.SoTranslation()
        self.mid = t
        body.addChild(t)
        self.shaft = coin.SoCylinder()
        self.shaft.radius = r
        body.addChild(self.shaft)
        self.node.addChild(body)
        self.tip = coin.SoTranslation()
        self.node.addChild(self.tip)
        c = coin.SoCone()
        c.bottomRadius = 2.6 * r
        c.height = 6 * r
        self.head = 6 * r
        self.node.addChild(c)
        f = coin.SoFont()
        f.name = "Arial:Bold"
        f.size = 16
        self.node.addChild(f)
        self.label = coin.SoText2()
        self.node.addChild(self.label)

    def update(self, m, text):
        n = self.span * (0.03 + 0.12 * m.share)
        _place(self.at, FreeCAD.Placement(m.at, FreeCAD.Rotation(FreeCAD.Vector(0, 1, 0), m.toward)))
        self.shaft.height = n
        self.mid.translation = (0, n / 2, 0)
        self.tip.translation = (0, n + self.head / 2, 0)
        self.label.string = "   " + text


class Rope:
    SIDES = 8

    def __init__(self, color):
        from pivy import coin
        self.node = coin.SoSeparator()
        self.node.addChild(_material(color))
        h = coin.SoShapeHints()
        h.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
        h.creaseAngle = 1.5
        self.node.addChild(h)
        self.points = coin.SoCoordinate3()
        self.node.addChild(self.points)
        self.faces = coin.SoIndexedFaceSet()
        self.node.addChild(self.faces)
        self.count = 0

    def update(self, pts, radius):
        ring = []
        for i, p in enumerate(pts):
            d = pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]
            u = d.cross(FreeCAD.Vector(0, 0, 1))
            if u.Length < 1e-6:
                u = FreeCAD.Vector(1, 0, 0)
            u.normalize()
            w = u.cross(d).normalize() if d.Length > 1e-9 else FreeCAD.Vector(0, 1, 0)
            for k in range(self.SIDES):
                a = 2 * math.pi * k / self.SIDES
                ring.append(tuple(p + u * (radius * math.cos(a)) + w * (radius * math.sin(a))))
        self.points.point.setValues(0, len(ring), ring)
        if self.count != len(pts):
            self.count = len(pts)
            n, idx = self.SIDES, []
            for i in range(len(pts) - 1):
                for k in range(n):
                    a, b = i * n + k, i * n + (k + 1) % n
                    idx += [a, b, b + n, a + n, -1]
            self.faces.coordIndex.setValues(0, len(idx), idx)


# ---------------------------------------------------------------- the panel
class Slider(QtWidgets.QWidget):
    moved = QtCore.Signal(str, object)

    def __init__(self, data, scene):
        super().__init__()
        self.id, self.kind = data["id"], data.get("shownAs")
        lo, hi = (scene._value(x) for x in data["range"])
        self.dim = hi.d if hi.v else lo.d
        self.lo, self.hi = lo.v, hi.v
        step = scene._value(data["step"]).v if "step" in data else (self.hi - self.lo) / 100
        self.n = max(1, round((self.hi - self.lo) / step)) if step > 0 else 100
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        row = QtWidgets.QHBoxLayout()
        name = QtWidgets.QLabel(str(data.get("name", self.id)))
        name.setWordWrap(True)
        row.addWidget(name, 1)
        self.text = QtWidgets.QLabel()
        self.text.setStyleSheet("font-weight: bold")
        row.addWidget(self.text)
        lay.addLayout(row)
        self.bar = QtWidgets.QSlider(QtCore.Qt.Horizontal, minimum=0, maximum=self.n)
        self.bar.setObjectName("sim_" + self.id)
        lay.addWidget(self.bar)
        self.reset(scene.settings[self.id])
        self.bar.valueChanged.connect(self.changed)

    def quantity(self):
        return Q(self.lo + (self.hi - self.lo) * self.bar.value() / self.n, self.dim)

    def reset(self, q):
        self.bar.blockSignals(True)
        self.bar.setValue(round((q.v - self.lo) / ((self.hi - self.lo) or 1) * self.n))
        self.bar.blockSignals(False)
        self.text.setText(shown_as(self.quantity(), self.kind))

    def changed(self, _):
        self.text.setText(shown_as(self.quantity(), self.kind))
        self.moved.emit(self.id, self.quantity())


class SceneForm(QtWidgets.QWidget):
    done = QtCore.Signal()

    def __init__(self, name, number=0):
        super().__init__()
        self.name, self.number = name, number
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            self.scene = s = Scene(session.project, name, number)
            session.open_file(s.file)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.file = s.file
        self.lay = QtWidgets.QVBoxLayout(self)
        self.lay.addWidget(_title(s.title if len(s.titles) > 1 else f"{s.title} : {s.titles[0]}"))
        if len(s.titles) > 1:
            box = QtWidgets.QComboBox()
            box.addItems(s.titles)
            box.setCurrentIndex(number)
            box.activated.connect(guarded(lambda k: play(self.name, k)))
            self.lay.addWidget(box)
        self.sliders = []
        for d in s.sliders:
            if len(d.get("range") or []) == 2:
                w = Slider(d, s)
                w.moved.connect(self.slid)
                self.sliders.append(w)
                self.lay.addWidget(w)
        self.reading = QtWidgets.QLabel()
        self.reading.setObjectName("sim_reading")
        self.reading.setStyleSheet("font-size: 15pt; font-weight: bold")
        self.reading.setWordWrap(True)
        self.lay.addWidget(self.reading)
        for k, (text, _) in enumerate(s.buttons):
            b = QtWidgets.QPushButton(text)
            b.setObjectName(f"sim_button_{k}")
            b.clicked.connect(guarded(lambda _=0, k=k: self.press(k)))
            self.lay.addWidget(b)
        row = QtWidgets.QHBoxLayout()
        self.go = QtWidgets.QPushButton(tr("Pause"))
        self.go.setObjectName("sim_pause")
        self.go.clicked.connect(guarded(self.toggle))
        row.addWidget(self.go)
        b = QtWidgets.QPushButton(tr("Start again"))
        b.setObjectName("sim_again")
        b.clicked.connect(guarded(self.again))
        row.addWidget(b)
        self.lay.addLayout(row)
        self.lay.addWidget(_note("<small>" + tr("The scene follows the formulas written in the file. It is not a calculation of strength, "
                                                "and weight and contacts are not simulated.") + "</small>"))
        if s.missing:
            self.lay.addWidget(_note("<small>" + tr("Not shown here: {0}.", ", ".join(s.missing)) + "</small>"))
        row = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton(tr("Read the file"))
        b.clicked.connect(guarded(lambda: open_text(self.name)))
        row.addWidget(b)
        b = QtWidgets.QPushButton(tr("Close"))
        b.setObjectName("sim_close")
        b.clicked.connect(self.cancel)
        row.addWidget(b)
        self.lay.addLayout(row)
        self.lay.addStretch(1)
        self.open = True
        self.timer = QtCore.QTimer(self, interval=FRAME)
        self.timer.timeout.connect(self.tick)
        self.stage()
        self.last = time.perf_counter()
        self.timer.start()
        session.rebuilt.connect(self.changed)

    # ------------------------------------------------------------ the stage
    def stage(self):
        from pivy import coin
        s = self.scene
        self.doc = views.docs[self.file]
        root = coin.SoSeparator()
        self.solids, self.lines, self.ropes = {}, {}, []
        for n, p in s.props.items():
            if p.shapes:
                box = FreeCAD.BoundBox()
                for x, _, _ in p.shapes:
                    box.add(x.BoundBox)
                self.solids[n] = Solid(p.shapes, box.Center)
        r = session.result(self.file)
        self.hidden = []
        doc = FreeCAD.getDocument(self.doc)
        changed = {k for k in s.changes if k not in s.props}
        clear = {i.label for i in s.asm.items if i.use in s.finish or i.label in s.finish or "all" in s.finish}
        for it in r.items:
            if it.label not in changed | clear:
                continue
            o = next((doc.getObject(on) for (dn, on), lb in views.labels.items() if dn == self.doc and lb == it.label), None)
            shape = item_shape(it)
            if o is None or shape is None or not o.ViewObject.Visibility:
                continue
            o.ViewObject.Visibility = False
            self.hidden.append(o.Name)
            self.solids[it.label] = Solid([(shape, rgb(it.result.color, STEEL), True)], shape.BoundBox.Center,
                                          CLEAR if it.label in clear else 0.0)
        # what lets light through is drawn last
        order = sorted(self.solids, key=lambda n: self._opacity(n) * (1 - self.solids[n].clear), reverse=True)
        for n in order:
            root.addChild(self.solids[n].node)
        for n, _ in s.screens:
            p = s.props.get(n)
            if p is not None and p.panel:
                self.lines[n] = Line(p.ink)
                root.addChild(self.lines[n].node)
        for d in s.ropes:
            self.ropes.append((d, Rope(rgb(d.get("color"), (0.2, 0.2, 0.2)))))
            root.addChild(self.ropes[-1][1].node)
        cam = s.data.get("camera") or {}
        self.span = s._length(cam["span"]) if "span" in cam else 1.5 * r.shape.BoundBox.DiagonalLength if getattr(r, "shape", None) else 500.0
        self.arrows = coin.SoSeparator()
        self.arrow_nodes = {}
        root.addChild(self.arrows)
        overlay.show(self.file, root)
        self.look(cam)
        self.draw()

    def _opacity(self, n):
        c = self.scene.changes.get(n)
        p = self.scene.props.get(n)
        return c[0] if c and c[0] is not None else p.opacity if p else 1.0

    def look(self, cam):
        """The file's own point of view, kept until the scene is closed."""
        view = Gui.getDocument(self.doc).ActiveView
        if not hasattr(self, "camera_before"):
            self.camera_before = view.getCamera()
        if "from" not in cam and "at" not in cam:
            return
        s = self.scene
        a, e = (s._value(x).v for x in cam.get("from") or (0.4, 0.2))
        at = s.point(cam.get("at") or [0, 0, 0])
        back = FreeCAD.Vector(math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e))
        right = FreeCAD.Vector(math.cos(a), math.sin(a), 0)
        node = view.getCameraNode()
        node.orientation.setValue(*FreeCAD.Rotation(right, back.cross(right), back, "ZXY").Q)
        size = view.getSize()
        tall = self.span * max(1 / 1.6, size[1] / max(size[0], 1))
        if hasattr(node, "height"):
            node.height = tall
            far = 3 * self.span
        else:
            far = tall / 2 / math.tan(node.heightAngle.getValue() / 2)
        node.position = tuple(at + back * far)
        node.focalDistance = far

    # ------------------------------------------------------------ playing
    def tick(self):
        now = time.perf_counter()
        dt, self.last = min(now - self.last, 0.2), now
        try:
            self.scene.advance(dt)
            self.draw()
        except (PartdownError, UnitError, RuntimeError, ReferenceError) as e:
            self.timer.stop()
            self.reading.setText(tr("The scene stopped: {0}", e))
            return
        if self.scene.over() and not self.scene.sliders:
            self.toggle()

    def draw(self):
        s = self.scene
        doc = FreeCAD.getDocument(self.doc)
        for o in doc.Objects:
            lb = views.labels.get((self.doc, o.Name))
            if lb in s.placements and lb not in self.solids and not o.Placement.isSame(s.placements[lb], 1e-7):
                o.Placement = s.placements[lb]
        for n, solid in self.solids.items():
            _, scale, shift = s.changes.get(n, (None, (1, 1, 1), (0, 0, 0)))
            solid.update(s.where(n), self._opacity(n), scale, shift)
        texts = []
        for n, text in s.screens:
            texts.append(text.strip())
            if n in self.lines:
                p = s.props[n]
                self.lines[n].update(s.where(n).multiply(p.panel[0]), text.strip(), p.panel[1], p.panel[2])
        for d, rope in self.ropes:
            rope.update(*s.rope_points(d))
        shown = {m.name for m in s.marks}
        for n in [n for n in self.arrow_nodes if n not in shown]:
            self.arrows.removeChild(self.arrow_nodes.pop(n).node)
        for m in s.marks:
            if m.name not in self.arrow_nodes:
                self.arrow_nodes[m.name] = Arrow(self.span)
                self.arrows.addChild(self.arrow_nodes[m.name].node)
            self.arrow_nodes[m.name].update(m, m.name)
        self.reading.setText("\n".join(texts))

    def slid(self, name, q):
        self.scene.set(name, q)
        self.resume()

    def press(self, k):
        self.scene.press(k)
        self.resume()

    def resume(self):
        if not self.timer.isActive():
            self.last = time.perf_counter()
            self.timer.start()
        self.go.setText(tr("Pause"))

    def toggle(self):
        if self.timer.isActive():
            self.timer.stop()
            self.go.setText(tr("Go on"))
        else:
            if self.scene.over():
                self.scene.restart()
            self.resume()

    def again(self):
        play(self.name, self.number)

    def changed(self, name):
        """A dimension was changed: the scene is built again from the new design."""
        if self.open:
            QtCore.QTimer.singleShot(0, guarded(lambda: self.open and play(self.name, self.number)))

    def cancel(self):
        if not self.open:
            return
        self.open = False
        self.timer.stop()
        try:
            session.rebuilt.disconnect(self.changed)
        except (RuntimeError, TypeError):
            pass
        overlay.clear()
        if self.doc in FreeCAD.listDocuments():
            doc = FreeCAD.getDocument(self.doc)
            for n in self.hidden:
                o = doc.getObject(n)
                if o is not None:
                    o.ViewObject.Visibility = True
            r = session.result(self.file)
            if is_assembly(r):
                r.solve(session.joint_values.get(self.file, {}))
                views.place(self.file)
            view = Gui.getDocument(self.doc).ActiveView
            if view is not None and hasattr(self, "camera_before"):
                view.setCamera(self.camera_before)
        self.done.emit()


def play(name, number=0):
    before = panels["Properties"].form
    if before is not None:
        before.cancel()         # it puts the view back as it was, before this one changes it
    show_form(SceneForm(name, number))


def open_tab(name):
    """A .tab file: played when it has scenes, else read."""
    if name.endswith((".tab", ".tab.txt")) and simulate.playable(session.project.text(name)):
        play(name)
    else:
        open_text(name)
