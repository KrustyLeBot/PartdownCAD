# SPDX-License-Identifier: LGPL-2.1-or-later
"""Download the source code of the programs in the release: python scripts/get_sources.py <folder>

Gmsh and CalculiX are under the GPL, which asks whoever hands out the programs to hand out their source too. Their versions
are those of FreeCAD's archive (packages.txt there): change them here when FreeCAD changes them.
"""
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "packaging", "freecad.json"), encoding="utf-8") as f:
    V = json.load(f)["version"]
SOURCES = {
    f"source-freecad-{V}.tar.gz": f"https://github.com/FreeCAD/FreeCAD/releases/download/{V}/freecad_source_{V}.tar.gz",
    "source-gmsh-4.15.2.tgz": "https://gmsh.info/src/gmsh-4.15.2-source.tgz",
    "source-calculix-2.23.tar.bz2": "https://www.dhondt.de/ccx_2.23.src.tar.bz2",
}

for name, url in SOURCES.items():
    path = os.path.join(sys.argv[1], name)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=120) as r, open(path, "wb") as f:
        while b := r.read(1 << 20):
            f.write(b)
    with open(path, "rb") as f:
        if f.read(2) not in (b"\x1f\x8b", b"BZ"):
            sys.exit(f"{url} did not give an archive")
    print(name, os.path.getsize(path))
