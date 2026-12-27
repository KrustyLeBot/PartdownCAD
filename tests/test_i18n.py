# SPDX-License-Identifier: LGPL-2.1-or-later
"""Each catalog must fit the texts of the code."""
import ast
import glob
import json
import os
import re

from common import HERE, Case

ROOT = os.path.join(os.path.dirname(HERE), "PartdownCAD")


def texts():
    """Every literal of the code: some titles are translated through a variable."""
    out = set()
    for p in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True):
        with open(p, encoding="utf-8") as f:
            for n in ast.walk(ast.parse(f.read())):
                if isinstance(n, ast.Constant) and isinstance(n.value, str):
                    out.add(n.value)
    return out


def translated():
    """The literals given to tr()."""
    for p in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True):
        with open(p, encoding="utf-8") as f:
            for n in ast.walk(ast.parse(f.read())):
                if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr" and isinstance(n.args[0], ast.Constant):
                    yield n.args[0].value


class Catalogs(Case):
    def test_catalogs(self):
        have = texts()
        for p in glob.glob(os.path.join(ROOT, "resources", "translations", "*.json")):
            with open(p, encoding="utf-8") as f:
                cat = json.load(f)
            for k, v in cat.items():
                self.assertIn(k, have, f"{os.path.basename(p)}: no longer in the code")
                self.assertEqual(sorted(re.findall(r"\{\d[^}]*\}", k)), sorted(re.findall(r"\{\d[^}]*\}", v)), k)
            missing = {k for k in translated() if k not in cat}
            self.assertEqual(missing, set(), os.path.basename(p))
