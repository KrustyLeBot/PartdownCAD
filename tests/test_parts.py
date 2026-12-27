# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parts: volumes worked out by hand, names of faces, exports, checks and stress tests."""
import json
import math
import os

from common import Case

from partdown import checks, export, naming, tabtext
from partdown.errors import PartdownError
from partdown.stresstest import StressTest

PI = math.pi
PLATE = """
  material "6061-T6"
  param w = 60 mm in 40..90 mm "Width"
  sketch base on xy { outline = rect(w, 40 mm) }
  block = extrude(base, 10 mm)
"""


class Volumes(Case):
    def volume(self, body, want, tol=1e-6):
        r = self.part(body)
        self.assertLess(abs(r.shape.Volume - want) / want, tol, f"{r.shape.Volume} != {want}")
        return r

    def test_extrude_and_hole(self):
        self.volume(PLATE + "  h = hole(block.top, at: [0, 0], d: 8 mm)", 24000 - PI * 16 * 10)

    def test_cut_through_and_repeat(self):
        self.volume(PLATE + """
  sketch s on block.top { hole = circle(d: 5 mm, center: [-20 mm, 0]) }
  c = cut(s)
  r = repeat(c, count: 3, by: [20 mm, 0, 0])
""", 24000 - 3 * PI * 6.25 * 10)

    def test_revolve(self):
        self.volume("""
  sketch p on xz { outline = rect(5 mm, 20 mm, center: [12.5 mm, 10 mm]) }
  ring = revolve(p, axis: y)
""", PI * (15 ** 2 - 10 ** 2) * 20)

    def test_fillet_and_chamfer(self):
        self.volume(PLATE + "  f = fillet(edges(block.top, block.front), 2 mm)", 24000 - (4 - PI) * 60)
        self.volume(PLATE + "  f = chamfer(edges(block.top, block.front), 2 mm)", 24000 - 2 * 60)

    def test_shell(self):
        self.volume(PLATE + "  s = shell(open: block.top, wall: 2 mm)", 24000 - 56 * 36 * 8)

    def test_param_from_outside(self):
        from partdown.units import quantity
        r = self.part(PLATE, w=quantity(80, "mm"))
        self.near(r.shape.Volume, 32000)

    def test_an_unknown_option_is_reported(self):
        r = self.part(PLATE + "  h = hole(block.top, at: [0, 0], d: 8 mm, deepness: 3 mm)", clean=False)
        self.assertEqual([(m.level, "deepness" in m.text) for m in r.messages], [("warning", True)])

    def test_a_bad_line_leaves_the_rest(self):
        r = self.part(PLATE + "  x = fillet(edges(nothing.top), 2 mm)\n  h = hole(block.top, at: [0, 0], d: 8 mm)", clean=False)
        self.assertEqual(len([m for m in r.messages if m.level == "error"]), 1)
        self.near(r.shape.Volume, 24000 - PI * 160)


class Names(Case):
    def test_every_face_has_a_name(self):
        r = self.part(PLATE + "  h = hole(block.top, at: [10 mm, 0], d: 8 mm)\n  f = fillet(edges(block.top, block.sides), 1 mm)")
        for i in range(len(r.body.faces)):
            t = naming.face_ref(r.builder, i)
            self.assertEqual(naming.evaluate(r.builder, t), [i], t)

    def test_copied_edges(self):
        """The 3D view gives copies of the edges."""
        r = self.part(PLATE)
        top = [e.copy() for e in r.shape.Edges if all(v.Z > 9.9 for v in e.Vertexes)]
        self.assertEqual(naming.edges_ref(r.builder, top), "edges(block.top)")
        two = [e for e in top if e.BoundBox.YLength < 1e-6 and e.CenterOfMass.y < 0 or e.BoundBox.XLength < 1e-6 and e.CenterOfMass.x < 0]
        t = naming.edges_ref(r.builder, two)
        self.assertEqual(len(naming._edges_of(r.builder, t)), 2, t)


class Files(Case):
    ASM = """
        partdown 3
        assembly "Pair" {
          use a = part("a.part")
          use b = part("a.part")
          joint j = fixed(a.up, b.up, same_way: true, offset_a: place(origin: [0, 0, 6 mm], z: [0, 0, 1], x: [1, 0, 0]))
          %s
        }
    """
    PART = 'partdown 3\npart "A" {\n' + PLATE + "  frame up = place(origin: [0, 0, 0], z: [0, 0, 1])\n}"

    def test_step_and_stl(self):
        p = self.project(a__part=self.PART, m__asm=self.ASM % "")
        r = p.build("m.asm")
        import Part
        f = os.path.join(p.folder, "o.step")
        export.step(r, f)
        s = Part.read(f)
        self.assertEqual(len(s.Solids), 2)
        self.assertLess(abs(s.Volume - 48000), 1e-3)
        export.stl(p.build("a.part"), os.path.join(p.folder, "o.stl"))
        import Mesh
        self.near(Mesh.Mesh(os.path.join(p.folder, "o.stl")).Volume, 24000, 0.5)

    def test_collisions(self):
        p = self.project(a__part=self.PART, m__asm=self.ASM % "check no_collisions()\ncheck clearance(a, b) >= 1 mm\ncheck size.z < 20 mm",
                         n__asm=self.ASM % "fit press = press(a, b)")
        r = p.build("m.asm")
        c = checks.collisions(r)
        self.assertEqual([(x.a, x.b) for x in c], [("a", "b")])
        self.near(c[0].volume, 60 * 40 * 4)
        v = checks.check_lines(r, [s for s in p.doc("m.asm").stmts if s.kind == "check"], p.text("m.asm"), c)
        self.assertEqual([x.ok for x in v], [False, False, True])
        self.assertEqual(checks.collisions(p.build("n.asm")), [])

    def test_pages(self):
        t = tabtext.page("x.tab", json.dumps({"title": "T<1>", "steps": [{"title": "Un", "note": "a\nb"}], "buy": [{"name": "vis", "count": 2}]}))
        for x in ("T&lt;1&gt;", "Assembly steps", "a<br>b", "vis"):
            self.assertIn(x, t)
        self.assertIn("JSON", tabtext.page("x.tab", "{oops"))


class Stress(Case):
    """A bar 10 x 10 x 100 mm, held at one end and pulled: 1000 N over 100 mm2 is 10 MPa."""
    PART = """
        partdown 3
        part "Bar" {
          material "6061-T6"
          param w = 10 mm in 8..20 mm "Width"
          sketch s on xy { outline = rect(w, 10 mm) }
          bar = extrude(s, 100 mm)
        }
    """
    TEST = json.dumps({"title": "Pull", "body": "bar", "inputs": ["bar.w"], "target": 2, "maxDeflection": "1 mm",
                       "clamps": [{"name": "End", "faces": [[0, 0, 0]]}],
                       "forces": [{"name": "Load", "faces": [[0, 0, "100 mm"]], "force": [0, 0, "1000 N"]}],
                       "madeFor": {"answer": "kept"}}, indent=1)

    def test_solve_then_out_of_date(self):
        p = self.project(bar__part=self.PART, bar__test=self.TEST)
        t = StressTest(p, "bar.test")
        self.assertEqual(t.status()[0], "made")
        a = t.solve()
        self.assertEqual(a.verdict, "pass")
        self.assertLess(abs(a.deflection - 10 * 100 / 68900) / 0.0145, 0.03)
        self.assertGreater(a.peak, 9.9)
        self.assertLess(a.peak, 16)              # the held end can't get thinner: a little more than 10 there
        self.assertEqual(StressTest(p, "bar.test").status()[0], "ok")
        p.set_text("bar.part", p.text("bar.part").replace("= 10 mm in", "= 12 mm in"))
        self.assertEqual(StressTest(p, "bar.test").status()[0], "stale")
        p.set_text("bar.part", p.text("bar.part").replace("= 12 mm in", "= 10 mm in"))
        self.assertEqual(StressTest(p, "bar.test").status()[0], "ok")
        self.assertIn('"kept"', p.text("bar.test"))

    def test_errors_are_ours(self):
        p = self.project(bar__part=self.PART, bar__test="{", other__test='{"body": "nothing"}')
        for n in ("bar.test", "other.test"):
            with self.assertRaises(PartdownError):
                StressTest(p, n)
