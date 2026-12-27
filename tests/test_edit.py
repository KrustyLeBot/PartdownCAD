# SPDX-License-Identifier: LGPL-2.1-or-later
from common import Case, Document

from partdown import edit
from partdown.errors import PartdownError
from partdown.lang import walk
from partdown.units import quantity

T = '''partdown 3
part "Bloc" {
  material "6061-T6"
  // La largeur utile
  param width = 80 mm in 40..160 mm "Largeur"   // au choix
  param d = 1/2 inch "Trou"
  let half = width / 2

  sketch plan on xy {
    outline = rect(width, 50 mm, corner: 6 mm)  // contour
    hole_a = circle(d: d, center: [half - 10 mm, 0])
    area = outline - hole_a
  }
  block = extrude(plan, 20 mm)
  bore = hole(block.top, at: [0, 0], d: 5 mm)
  rim = fillet(edges(block.top, block.sides), 2 mm)
  designation "Bloc {width:mm}"
}
'''


class Edit(Case):
    def ok(self, t):
        d = Document(t)
        self.assertEqual(d.error, "")
        self.assertEqual([s.error for s in d.stmts if s.kind == "bad"], [])
        return d

    def test_param(self):
        t = edit.set_param(T, "width", quantity(92.5, "mm"))
        self.assertEqual(t, T.replace("= 80 mm in", "= 92.5 mm in"))
        t = edit.set_param(T, "d", quantity(25.4, "mm"))
        self.assertIn('param d = 1 inch "Trou"', t)
        t = edit.set_param(T, "half", "width / 3")
        self.assertIn("let half = width / 3\n", t)
        with self.assertRaises(PartdownError):
            edit.set_param(T, "half", "width / ")

    def test_kwargs(self):
        d = Document(T)
        c = d.find("bore").expr
        t = edit.set_kwarg(T, c, "depth", "8 mm")
        self.assertIn("d: 5 mm, depth: 8 mm)", t)
        c = Document(t).find("bore").expr
        self.assertEqual(edit.set_kwarg(t, c, "depth", None), T)
        self.assertIn("hole(block.top, d: 5 mm)", edit.set_kwarg(T, d.find("bore").expr, "at", None))

    def test_insert_delete(self):
        d = Document(T)
        t = edit.insert_after(T, d.find("block"), "a = extrude(plan, 1 mm)\nb = extrude(plan, 2 mm)")
        self.assertIn("20 mm)\n  a = extrude(plan, 1 mm)\n  b = extrude(plan, 2 mm)\n  bore", t)
        t = edit.delete(t, Document(t).find("a"))
        self.assertEqual(edit.delete(t, Document(t).find("b")), T)
        t = edit.add_param(T, "h", "20 mm", "5 mm", "40 mm", "Hauteur")
        self.assertIn('"Trou"\n  let half = width / 2\n', T)
        self.assertIn('param h = 20 mm in 5..40 mm "Hauteur"', t)
        self.ok(t)
        with self.assertRaises(PartdownError):
            edit.add_param(T, "half", "2 mm")
        empty = 'partdown 3\npart "Vide" {\n}\n'
        self.assertEqual(edit.append(empty, "x = 1"), 'partdown 3\npart "Vide" {\n  x = 1\n}\n')
        self.ok(edit.append('partdown 3\npart "Vide" { }', "let x = 1"))

    def test_suppress(self):
        for name in ("bore", "plan"):
            t = edit.suppress(T, Document(T).find(name))
            d = self.ok(t)
            self.assertIsNone(d.find(name))
            groups = edit.off_groups(d)
            self.assertEqual(len(groups), 1)
            self.assertEqual(edit.restore(t, groups[0][0]), T)

    def test_sketch(self):
        d = Document(T)
        t = edit.add_to_sketch(T, d.find("plan"), "extra = circle(d: 3 mm)")
        self.assertIn("- hole_a\n    extra = circle(d: 3 mm)\n  }", t)
        one = 'partdown 3\npart "x" {\n  sketch s on xy { a = circle(d: 3 mm) }\n}\n'
        t = edit.add_to_sketch(one, Document(one).find("s"), "b = circle(d: 5 mm)")
        self.assertEqual(len(self.ok(t).find("s").items), 2)
        none = one.replace(" a = circle(d: 3 mm) ", "")
        self.assertEqual(len(self.ok(edit.add_to_sketch(none, Document(none).find("s"), "b = 1")).find("s").items), 1)

    def test_rename(self):
        t = edit.rename(T, "width", "largeur")
        self.assertNotIn("width", t)
        self.ok(t)
        t = edit.rename(T, "d", "bore_d")
        self.assertIn("circle(d: bore_d,", t)
        self.assertIn("hole(block.top, at: [0, 0], d: 5 mm)", t)
        a = 'x = fixed(p.seat, q[1].seat, seat: seat)'
        self.assertEqual(edit.rename(a, "seat", "s", attr_of={"q"}), 'x = fixed(p.seat, q[1].s, seat: seat)')

    def test_dependents(self):
        d = Document(T)
        self.assertEqual([s.name for s in edit.dependents(d, d.find("plan"))], ["block", "bore", "rim"])

    def test_move(self):
        d = Document(T)
        t = edit.move(T, d.find("bore"), up=False)
        self.assertLess(t.index("rim ="), t.index("bore ="))
        self.assertEqual(edit.move(t, Document(t).find("bore")), T)

    def test_drag_keeps_formula(self):
        c = Document(T).find("plan").items[1].expr.kwargs["center"].items
        t = edit.move_value(T, c[0], (32, 30))
        self.assertIn("[half - 8 mm, 0]", t)
        t = edit.move_value(T, c[0], (40, 30))
        self.assertIn("[half, 0]", t)
        t = edit.move_value(T, c[1], (-3.5, 0))
        self.assertIn("[half - 10 mm, -3.5 mm]", t)
        w = Document(T).find("plan").items[0].expr.args[0]
        self.assertIn("rect(width + 2 mm, 50", edit.move_value(T, w, (82, 80)))

    def test_crlf(self):
        w = T.replace("\n", "\r\n")
        t = edit.append(w, "a = extrude(plan, 3 mm)\nb = 2")
        self.assertEqual(t.count("\n"), t.count("\r\n"))
        t = edit.suppress(w, Document(w).find("plan"))
        self.assertEqual(edit.restore(t, edit.off_groups(Document(t))[0][0]), w)

    def test_text_spans(self):
        d = Document(T)
        for s in d.stmts:
            for n in walk(s.expr):
                self.assertTrue(d.src(n).strip())
