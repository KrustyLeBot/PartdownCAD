# SPDX-License-Identifier: LGPL-2.1-or-later
"""The real window, driven by simulated clicks: freecad tests/ui_smoke.py

Writes a log and screenshots in the folder named by PARTDOWN_SMOKE (default: ui-smoke), "OK" on the log's last line when all is well.
"""
import FreeCAD
import json
import os
import shutil
import sys
import traceback

import FreeCADGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

OUT = os.path.abspath(os.environ.get("PARTDOWN_SMOKE", "ui-smoke"))
os.makedirs(OUT, exist_ok=True)
log = open(os.path.join(OUT, "log.txt"), "w", encoding="utf-8")
LEFT, NOMOD = QtCore.Qt.LeftButton, QtCore.Qt.NoModifier

PLATE = """partdown 3
part "Bracket plate" {
  material "6061-T6"
  param width = 80 mm in 40..160 mm "Width"
  // The plate
  sketch outline_1 on xy { outline = rect(width, 50 mm, corner: 6 mm) }
  plate = extrude(outline_1, 8 mm)
  holes = hole(plate.top, at: [[-30 mm, -15 mm], [-30 mm, 15 mm]], d: 6 mm)
  color plate.bottom "#d8782a"
}
"""
POST = """partdown 3
part "Post" {
  material "304 stainless"
  sketch disc on xy { outline = circle(d: 16 mm) }
  post = extrude(disc, 40 mm)
}
"""
TEST = {"title": "Post pulled sideways", "body": "post", "inputs": ["post.volume"], "target": 1.5, "maxDeflection": "1 mm",
        "clamps": [{"name": "Foot", "faces": [[0, 0, 0]]}],
        "forces": [{"name": "Side load", "faces": [[0, 0, "40 mm"]], "force": ["500 N", 0, 0]}]}

SCENE = {"title": "Push", "sliders": [{"name": "Force", "id": "push", "range": [0, "100 N"], "value": 0, "shownAs": "force (N)"}],
         "props": {"screen": {"at": ["60 mm", 0, "20 mm"], "turn": ["90 deg", 0, 0], "shapes": [{"box": ["40 mm", "16 mm", "2 mm"], "ink": "#7fe3a8", "color": "#0c141b"}]}},
         "camera": {"from": ["20 deg", "20 deg"], "at": [0, 0, "20 mm"], "span": "200 mm"},
         "electronics": {"loop": {"bend": "push / (100 N/mm)"},
                         "outputs": [{"screen": "screen", "text": "{bend as length (mm):2}"}, {"change": "post", "opacity": 0.5, "scale": [1, 1, "1 + bend / 10 mm"]},
                                     {"mark": "Push", "at": ["post", 0, 0, "40 mm"], "force": "push", "toward": [1, 0, 0], "most": "100 N", "when": "push > 1 N"}]},
         "scenes": [{"title": "Push the post", "duration": "2 s"}]}


def say(*a):
    print(*a, file=log, flush=True)
    print(*a, flush=True)


def wait(ms):
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(ms, loop.quit)
    loop.exec()


def shot(name):
    wait(300)
    mw = Gui.getMainWindow()
    mw.screen().grabWindow(mw.winId()).save(os.path.join(OUT, name + ".png"))
    say("shot", name)


def check(what, ok, detail=""):
    say("ok  " if ok else "FAIL", what, detail)
    if not ok:
        raise AssertionError(what)


def scenario():
    from partdown_ui import commands, control, panels, play
    from partdown_ui.session import session
    from partdown_ui.view3d import views
    mw = Gui.getMainWindow()
    mw.resize(1500, 900)
    mw.move(0, 0)
    check("workbench", Gui.activeWorkbench().name() == "PartdownWorkbench", FreeCAD.ConfigGet("ExeName"))
    folder = os.path.join(OUT, "project")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    for n, t in (("plate.part", PLATE), ("post.part", POST), ("post.test", json.dumps(TEST, indent=1)), ("push.tab", json.dumps(SCENE, indent=1))):
        with open(os.path.join(folder, n), "w", encoding="utf-8") as f:
            f.write(t)
    session.open_folder(folder)
    session.open_file("plate.part")
    before = session.result().shape.Volume

    # a circle drawn on the top face, then extruded
    r = session.result()
    top = next(i for i, f in enumerate(r.body.faces) if f.CenterOfMass.z > 7.99)
    solid = next(o for o in FreeCAD.getDocument(views.docs["plate.part"]).Objects if o.isDerivedFrom("Part::Feature"))
    look = solid.ViewObject.ShapeAppearance
    check("coloured faces are opaque", len(look) > 1 and all(m.Transparency == 0 for m in look))
    Gui.Selection.addSelection(solid.Document.Name, solid.Name, f"Face{top + 1}")
    wait(100)
    ed = commands.create_sketch(views.reference("face"))
    wait(300)
    canvas = ed.canvas

    def click(x, y):
        p = canvas.mapFromScene(QtCore.QPointF(x, y))
        QtTest.QTest.mouseMove(canvas.viewport(), p)
        QtTest.QTest.mouseClick(canvas.viewport(), LEFT, NOMOD, p)
        QtWidgets.QApplication.processEvents()
    ed.set_tool("circle")
    click(20, 0)
    click(30, 0)
    check("circle drawn", "circle(d: 20 mm" in session.text(), session.text().split("\n")[-4:-2])
    shot("sketch")
    ed.finish()
    wait(500)
    form = panels.panels["Properties"].form
    check("extrude form", form is not None and form.function == "extrude")
    form.fields[1].set("15 mm")
    wait(500)
    form.accept()
    wait(200)
    grown = session.result().shape.Volume - before
    check("material added", abs(grown - 3.141592653589793 * 100 * 15) < 0.01, grown)
    shot("part")
    commands.save()
    with open(os.path.join(folder, "plate.part"), encoding="utf-8", newline="") as f:
        check("saved", f.read() == session.text() and not session.modified())
    session.undo()
    session.undo()
    session.undo(True)
    session.undo(True)
    check("undo and redo", abs(session.result().shape.Volume - before - grown) < 1e-6)

    # an assembly
    commands.create_file("Bracket", ".asm", commands.EMPTY_ASM)
    for f in ("plate.part", "post.part"):
        commands.insert_component(f)
    doc = views.docs[session.active]
    for label, wanted in (("plate", lambda c: c.z > 22.9), ("post", lambda c: abs(c.z) < 1e-6)):
        obj = next(o for (d, o), lb in views.labels.items() if d == doc and lb == label)
        res = next(i for i in session.result().items if i.label == label).result
        k = next(i for i, f in enumerate(res.body.faces) if wanted(f.CenterOfMass))
        Gui.Selection.addSelection(doc, obj, f"Face{k + 1}")
    commands.mate()
    wait(400)
    panels.panels["Properties"].form.accept()
    wait(200)
    at = session.result().placements["post"].Base
    check("two faces mated", (at - FreeCAD.Vector(20, 0, 23)).Length < 1e-6, at)
    control.check()
    check("no collision", panels.panels["Properties"].form.clashes == [])
    shot("assembly")
    commands.save_all()

    # a scene
    play.open_tab("push.tab")
    form = panels.panels["Properties"].form
    form.sliders[0].bar.setValue(form.sliders[0].bar.maximum())
    wait(700)
    check("scene plays", form.timer.isActive() and form.reading.text() == "1.00 mm" and len(form.arrow_nodes) == 1, form.reading.text())
    check("nothing left out", form.scene.missing == [] and form.hidden, form.scene.missing)
    shot("scene")
    form.cancel()
    check("scene put away", all(o.ViewObject.Visibility for o in FreeCAD.getDocument(doc).Objects))

    # a stress test, out of date after a change
    control.open_test("post.test")
    form = panels.panels["Properties"].form
    form.run()
    shot("stress")
    # 500 N at 40 mm on a 16 mm bar: 32 F L / (pi d^3) = 49.7 MPa by hand, at the held end
    check("stress solved", form.state == "ok" and 40 < form.answer.peak < 90, form.answer.peak)
    session.open_file("post.part")
    session.apply(session.text().replace("d: 16 mm", "d: 18 mm"), "Edit")
    wait(1500)
    check("test out of date", "post.test" in panels.panels["Project"].stale, panels.panels["Project"].stale)
    session.undo()
    wait(1500)
    check("test up to date again", "post.test" not in panels.panels["Project"].stale)


def go():
    code = 1
    try:
        scenario()
        say("OK")
        code = 0
    except Exception:
        say(traceback.format_exc())
        try:
            shot("failure")
        except Exception:
            pass
    log.close()
    sys.stdout.flush()
    os._exit(code)


QtCore.QTimer.singleShot(3000, go)
