# SPDX-License-Identifier: LGPL-2.1-or-later
import math
import os

import common
from common import Case

LINK = '''
partdown 3
part "Bielle" {
  param length = 40 mm in 10..200 mm "Longueur"
  let holder_speed = 1
  sketch plan on xy { outline = slot(from: [0, 0], to: [length, 0], width: 10 mm) }
  link = extrude(plan, 4 mm)
  bore = hole(link.top, at: [[0, 0], [length, 0]], d: 4 mm)
  frame a = place(origin: [0, 0, 0], z: [0, 0, 1], x: [1, 0, 0])
  frame b = place(origin: [length, 0, 0], z: [0, 0, 1], x: [1, 0, 0])
  frame ends = axis(bore, at: link.top)
}
'''
PIN = '''
partdown 3
part "Axe" {
  sketch s on xy { c = circle(d: 4 mm) }
  pin = extrude(s, 10 mm)
  frame foot = place(origin: [0, 0, 0], z: [0, 0, -1], x: [1, 0, 0])
}
'''


class Asm(Case):
    def asm(self, body, clean=True, **more):
        p = self.project(**dict({"link__part": LINK, "pin__part": PIN,
                                "main__asm": 'partdown 3\nassembly "A" {\n' + body + "\n}"}, **more))
        r = p.build("main.asm")
        if clean:
            self.assertEqual([m.text for m in r.messages if m.level != "info"], [])
        self.p = p
        return r

    def at(self, r, label, p=(0, 0, 0)):
        return tuple(r.placements[label].multVec(common.FreeCAD.Vector(*p)))

    def close_to(self, a, b, tol=1e-5):
        self.assertLess(max(abs(x - y) for x, y in zip(a, b)), tol, f"{a} != {b}")

    def test_face_to_face(self):
        r = self.asm('use l = part("link.part")\nuse p = part("pin.part")\njoint j = fixed(l.ends[1], p.foot)')
        self.close_to(self.at(r, "p", (0, 0, 10)), (40, 0, 14))

    def test_sets(self):
        r = self.asm('use l = part("link.part")\nuse p = part("pin.part", copies: 2)\njoint j = fixed(l.ends, p.foot,'
                     ' offset_a: [[1, place(origin: [0, 0, 3 mm], z: [0, 0, 1])]])')
        self.close_to(self.at(r, "p[0]"), (0, 0, 4))
        self.close_to(self.at(r, "p[1]"), (40, 0, 7))

    def test_revolute_and_followers(self):
        r = self.asm('''use l = part("link.part")
            use m = part("link.part", length: 20 mm)
            use p = part("pin.part")
            joint turn = revolute(l.b, m.a, same_way: true, limit: -90..180 deg, at: 90 deg)
            joint slide = prismatic(world, p.foot, follows: turn, per_turn: 8 mm)
            pose folded = [turn: 180 deg]''')
        self.close_to(self.at(r, "m", (20, 0, 0)), (40, 20, 0))
        self.close_to(self.at(r, "p"), (0, 0, 0))
        r.solve(r.poses["folded"])
        self.close_to(self.at(r, "m", (20, 0, 0)), (20, 0, 0))
        self.close_to(self.at(r, "p"), (0, 0, 2))

    def test_four_bar(self):
        r = self.asm('''use ground = part("link.part", length: 60 mm)
            use crank = part("link.part", length: 20 mm)
            use coupler = part("link.part", length: 70 mm)
            use rocker = part("link.part", length: 50 mm)
            joint drive = revolute(ground.a, crank.a, same_way: true, at: 60 deg)
            joint j1 = revolute(crank.b, coupler.a, same_way: true, free: true, at: 0 deg)
            joint j2 = revolute(ground.b, rocker.a, same_way: true, free: true, at: 80 deg)
            close last = revolute(coupler.b, rocker.b, same_way: true)''')
        for d in (60, 90, 150, 240, 330, 400):
            r.solve({"drive": math.radians(d)})
            self.close_to(self.at(r, "coupler", (70, 0, 0)), self.at(r, "rocker", (50, 0, 0)))

    def test_screw(self):
        r = self.asm('use l = part("link.part")\nuse p = part("pin.part")\n'
                     "joint s = cylindrical(world, p.foot, same_way: true, pitch: 3 mm, limit: 0..720 deg)")
        r.solve({"s": 4 * math.pi})
        self.close_to(self.at(r, "p"), (0, 0, 6))

    def test_planar_and_ball(self):
        r = self.asm('use l = part("link.part")\nuse p = part("pin.part")\nuse q = part("pin.part")\n'
                     "joint s = planar(l.a, p.foot, limit_x: 0..50 mm, at_y: 10 mm)\njoint b = ball(world, q.foot, limit: 25 deg)")
        self.close_to(self.at(r, "p"), (0, 10, 0))
        r.solve({"s.x": 7, "b.rx": math.radians(20)})
        self.close_to(self.at(r, "p"), (7, 10, 0))
        self.assertAlmostEqual(self.at(r, "q", (0, 0, 10))[1], -10 * math.sin(math.radians(20)), 6)

    def test_cam(self):
        r = self.asm('''use cam = part("cam.part")
            use p = part("pin.part")
            joint turn = revolute(world, cam.mid, same_way: true)
            frame up = place(origin: [0, 0, 0], z: [0, 1, 0], x: [1, 0, 0])
            joint lift = prismatic(up, p.axle, same_way: true, free: true, at: 30 mm)
            close ride = rides(p.axle, cam.rim, radius: 5 mm)''', cam__part='''
            partdown 3
            part "Came" {
              sketch profile on xy { disc = circle(d: 40 mm, center: [6 mm, 0]) }
              cam = extrude(profile, 5 mm)
              frame mid = place(origin: [0, 0, 0], z: [0, 0, 1], x: [1, 0, 0])
              frame rim = track(profile)
            }''', pin__part=PIN.replace("frame foot", "frame axle = place(origin: [0, 0, 0], z: [0, 1, 0], x: [1, 0, 0])\n frame foot"))
        self.assertAlmostEqual(self.at(r, "p")[1], math.sqrt(25 ** 2 - 36), 3)
        r.solve({"turn": math.pi / 2})
        self.assertAlmostEqual(self.at(r, "p")[1], 31, 3)

    def test_subassembly(self):
        arm = '''partdown 3
            assembly "Bras" {
              use l = part("link.part")
              use m = part("link.part")
              joint elbow = revolute(l.b, m.a, same_way: true, at: 90 deg)
              pose x = []
            }'''
        r = self.asm('use base = part("link.part")\nuse arm = assembly("arm.asm")\nuse p = part("pin.part")\n'
                     "joint j = fixed(base.b, arm.l.a, same_way: true)\njoint k = fixed(arm.m.b, p.foot)", arm__asm=arm)
        self.assertEqual([i.label for i in r.items], ["base", "arm.l", "arm.m", "p"])
        self.close_to(self.at(r, "p"), (80, 40, 0))
        r.solve({"arm.elbow": 0.0})
        self.close_to(self.at(r, "p"), (120, 0, 0))

    def test_mirror(self):
        r = self.asm('use l = part("link.part", mirror: yz)\nuse p = part("pin.part")\njoint j = fixed(l.b, p.foot)')
        self.close_to(self.at(r, "p"), (-40, 0, 0))

    def test_step_assembly(self):
        f = self.folder()
        doc = common.FreeCAD.newDocument("T")
        import Import
        import Part
        for n, x in (("Cap screw", 0), ("Cap screw", 50), ("Lid", 100)):
            o = doc.addObject("Part::Feature", "o")
            o.Label = n
            o.Shape = Part.makeBox(10, 10, 10)
            o.Placement.Base.x = x
        Import.export(doc.Objects, os.path.join(f, "pump.step"))
        common.FreeCAD.closeDocument("T")
        with open(os.path.join(f, "main.asm"), "w") as g:
            g.write('partdown 3\nassembly "P" {\n use pump = assembly("pump.step", without: [cap_screw[1]], material: ["PLA"])\n}\n')
        r = common.Project(f).build("main.asm")
        self.assertEqual([m.text for m in r.messages], [])
        self.assertEqual([i.label for i in r.items], ["pump.cap_screw[0]", "pump.lid"])
        self.assertAlmostEqual(r.items[1].result.shape.BoundBox.XMin, 100, 4)
        self.assertGreater(r.mass_kg, 0)

    def test_errors_are_said(self):
        r = self.asm('use l = part("link.part")\nuse p = part("pin.part")\njoint j = fixed(l.nope, p.foot)', clean=False)
        self.assertTrue(any("nope" in m.text for m in r.messages))
        self.assertIn("p", r.placements)

    def test_cache_follows_files(self):
        r = self.asm('use l = part("link.part")')
        self.assertIs(self.p.build("main.asm"), r)
        self.p.set_text("link.part", LINK.replace("40 mm in", "50 mm in"))
        self.assertAlmostEqual(self.p.build("main.asm").items[0].result.shape.BoundBox.XMax, 55, 4)
        self.assertTrue(self.p.modified("link.part"))
