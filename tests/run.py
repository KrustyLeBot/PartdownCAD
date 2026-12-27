# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run the tests: <FreeCAD's python> tests/run.py [part of a test's name ...]"""
import FreeCAD  # noqa: F401
import os
import sys
import unittest

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
suite = unittest.defaultTestLoader.discover(here, "test_*.py")


def flat(s):
    for t in s:
        if isinstance(t, unittest.TestSuite):
            yield from flat(t)
        else:
            yield t


words = sys.argv[1:]
chosen = unittest.TestSuite(t for t in flat(suite) if not words or any(w in t.id() for w in words))
ok = unittest.TextTestRunner(verbosity=1).run(chosen).wasSuccessful()
sys.stdout.flush()
sys.stderr.flush()
os._exit(0 if ok else 1)
