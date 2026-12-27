# SPDX-License-Identifier: LGPL-2.1-or-later
"""Formulas and scenes of .tab files."""
import json

from common import Case
from partdown.errors import PartdownError
from partdown.simulate import Formula, Scene, Template, playable
from partdown.units import Q, quantity

FRAME = 'part "Frame" {\n  material "6061-T6"\n  sketch s on xy { a = rect(20 mm, 20 mm) }\n  body = extrude(s, 5 mm)\n  frame ref = place(origin: [0, 0, 0])\n}'
SLIDE = 'part "Slide" {\n  material "6061-T6"\n  param width = 10 mm in 5..20 mm "Width"\n  sketch s on xy { a = rect(width, 10 mm) }\n  body = extrude(s, 5 mm)\n  frame ref = place(origin: [0, 0, 0])\n}'
RIG = '''partdown 3
assembly "Rig" {
  use frame_1 = part("frame.part")
  use slide = part("slide.part")
  joint travel = prismatic(frame_1.ref, slide.ref, same_way: true, limit: 0..30 mm, at: 0 mm)
}'''
TAB = {
    "title": "Try it", "let": {"strength": "2 MPa * slide.width * slide.width", "k": "100 N/mm"},
    "props": {"base": {"at": [0, "50 mm", "100 mm"], "turn": [0, 0, "90 deg"], "shapes": [{"box": ["10 mm", "20 mm", "2 mm"], "text": "Ab"}]},
              "flag": {"on": "base", "at": ["5 mm", 0, 0], "opacity": 0, "shapes": [{"lathe": [[0, 0], ["2 mm", 0], [0, "4 mm"]]}]},
              "mug": {"model": "mug"}},
    "sliders": [{"name": "Pull", "id": "pull", "range": [0, "400 N"], "value": 0}],
    "ropes": [{"path": [["slide", 0, 0, "60 mm"], ["base", 0, 0, "30 mm"]], "length": "150 mm"}],
    "electronics": {
        "sensors": {"x": {"joint": "travel"}},
        "loop": {"new": "rose(fresh)", "broken": "if(new, 0, max(broken, F >= strength))", "F": "if(broken, 0 N, k * x)"},
        "outputs": [{"motor": "travel", "to": "if(broken, 0 mm, pull / k)", "speed": "2 mm/s"},
                    {"change": "flag", "opacity": "broken"}, {"change": "slide", "scale": [1, 1, "1 + x / 10 mm"]},
                    {"screen": "base", "text": "{F as force (N):1} at {x as length}"},
                    {"mark": "Pull", "at": ["slide", 0, 0, 0], "force": "F", "toward": [1, 0, 0], "most": "200 N", "when": "F > 1 N"}]},
    "scenes": [{"title": "Pull", "duration": "9 s", "steps": [
        {"t": "0.5 s", "for": "1 s", "carry": "design", "to": [0, 0, 0], "turn": [0, 0, "-200 deg"]},
        {"t": "5 s", "set": "fresh", "to": 1, "button": "New"}, {"t": "5.2 s", "set": "fresh", "to": 0},
        {"t": "6 s", "push": "design"}]}]}


class Names:
    def __init__(self, **values):
        self.values, self.edges, self.fresh = values, {}, {}

    def get(self, n):
        return self.values[n]


class Formulas(Case):
    def value(self, text, **values):
        return Formula(text)(Names(**values)).v

    def test_arithmetic(self):
        self.near(self.value("2 + 3 * 4 ^ 2 / 2 - -1"), 27)
        self.near(self.value("max(1 mm, 0.5 cm, 0)"), 5)
        self.near(self.value("clamp((x - 0.3 mm) / 0.9 mm, 0, 1)", x=quantity(0.75, "mm")), 0.5)
        self.near(self.value("if(x > 1.2 mm, 1, 2) + (x <= 1 mm)", x=quantity(1, "mm")), 3)
        self.near(self.value("2 mm/s * 3 s"), 6)
        self.near(self.value("sin(30 deg) + abs(-2) + round(1.6)"), 4.5)

    def test_refused(self):
        for bad in ("1 +", "launch(3)", "3 mm $", "min()"):
            with self.assertRaises(PartdownError):
                Formula(bad)
        with self.assertRaises(ValueError):
            self.value("1 mm + 1 N")

    def test_text(self):
        t = Template("{F as force (kN):1}  {x as length (mm):2}")
        self.assertEqual(t(Names(F=quantity(12340, "N"), x=quantity(-0.001, "mm"))), "12.3 kN  0.00 mm")


class Scenes(Case):
    def scene(self, **change):
        p = self.project(frame__part="partdown 3\n" + FRAME, slide__part="partdown 3\n" + SLIDE, main__asm=RIG,
                         try__tab=json.dumps({**TAB, **change}))
        return Scene(p, "try.tab")

    def test_pull_until_it_breaks(self):
        s = self.scene()
        self.assertEqual(len(s.missing), 2, s.missing)      # the ready-made mug, and the push
        s.set("pull", quantity(150, "N"))
        s.advance(0.5)
        self.near(s.joints["travel"], 1.0)                  # 2 mm/s
        for _ in range(30):
            s.advance(0.1)
        self.near(s.joints["travel"], 1.5)                  # 150 N at 100 N/mm
        self.assertEqual(s.screens, [("base", "150.0 N at 1.50 mm")])
        self.near(s.changes["slide"][1][2], 1.15)
        self.near(s.marks[0].share, 0.75)
        self.near(s.changes["flag"][0], 0)
        s.set("pull", quantity(400, "N"))                   # 200 N is what 10 x 10 mm holds
        for _ in range(30):
            s.advance(0.1)
        self.near(s.changes["flag"][0], 1)
        self.assertEqual(s.marks, [])
        s.set("pull", Q(0))
        s.press(0)
        for _ in range(30):
            s.advance(0.1)
        self.near(s.changes["flag"][0], 0)
        self.near(s.joints["travel"], 0)

    def test_the_stage(self):
        s = self.scene()
        self.near(s.where("flag").Base.y, 55)               # its base is turned by 90 deg
        self.assertEqual(len(s.props["base"].shapes), 2)    # the box, and its text
        for _ in range(10):
            s.advance(0.1)
        self.near(s.turn.Rotation.multVec(s.turn.Base.__class__(1, 0, 0)).x, -0.1736)       # half of -200 deg
        for _ in range(10):
            s.advance(0.1)
        pts, _ = s.rope_points(s.ropes[0])
        self.near(sum((b - a).Length for a, b in zip(pts, pts[1:])), 150, 0.1)      # a cable that hangs free keeps its length

    def test_what_has_no_scene(self):
        self.assertTrue(playable(json.dumps(TAB)))
        for text in ("", "[]", '{"steps": []}', '{"scenes": []}'):
            self.assertFalse(playable(text))
        with self.assertRaises(PartdownError):
            self.scene(electronics={"loop": {"a": "missing + 1"}})
