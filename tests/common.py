# SPDX-License-Identifier: LGPL-2.1-or-later
"""Helpers of the tests. Run them with FreeCAD's own Python: see tests/run.py."""
import FreeCAD  # noqa: F401  (first: it sets the interpreter up)
import os
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "PartdownCAD"))

from partdown.build import Builder  # noqa: E402
from partdown.lang import Document  # noqa: E402
from partdown.project import Project  # noqa: E402


class Case(unittest.TestCase):
    def folder(self, **files):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for n, text in files.items():
            name = n.replace("__", ".")
            with open(os.path.join(d.name, name), "w", encoding="utf-8") as f:
                f.write(textwrap.dedent(text).strip() + "\n")
        return d.name

    def project(self, **files):
        return Project(self.folder(**files))

    def part(self, body, folder="", clean=True, **overrides):
        r = Builder(Document('partdown 3\npart "Essai" {\n' + textwrap.dedent(body) + "\n}\n"), overrides, folder=folder).run()
        if clean:
            self.assertEqual([(m.line, m.text) for m in r.messages if m.level != "info"], [])
            if r.body:
                self.assertTrue(r.shape.isValid())
        return r

    def near(self, a, b, tol=1e-3):
        self.assertLess(abs(a - b), tol, f"{a} != {b}")
