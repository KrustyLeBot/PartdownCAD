# SPDX-License-Identifier: LGPL-2.1-or-later
"""Download the source code of the programs in a release: python scripts/get_sources.py <Windows archive> <folder>

Gmsh and CalculiX are under the GPL, which asks whoever hands out the programs to hand out their source too. Their versions
are read in the archive itself. Needs `7z` on the path.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.request

from latest_freecad import latest

archive, folder = sys.argv[1:]
seven = shutil.which("7z") or shutil.which("7zz") or sys.exit("7z was not found")


def inside(path, pattern):
    """The version that a file of the archive tells."""
    data = subprocess.run([seven, "e", "-so", archive, "*/" + path], check=True, stdout=subprocess.PIPE).stdout
    m = re.search(pattern, data) or sys.exit(f"{path}: version not found")
    return m.group(1).decode()


fc = latest()
gmsh = inside("share/doc/gmsh/CHANGELOG.txt", rb"\A\s*(\d+\.\d+\.\d+)")
ccx = inside("bin/ccx.exe", rb"CalculiX Version (\d+\.\d+)")
SOURCES = {
    f"source-freecad-{fc['version']}.tar.gz": (fc["source"]["url"], fc["source"]["sha256"]),
    f"source-gmsh-{gmsh}.tgz": (f"https://gmsh.info/src/gmsh-{gmsh}-source.tgz", None),
    f"source-calculix-{ccx}.tar.bz2": (f"https://www.dhondt.de/ccx_{ccx}.src.tar.bz2", None),
}

for name, (url, sha256) in SOURCES.items():
    path = os.path.join(folder, name)
    digest = hashlib.sha256()
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=120) as r, open(path, "wb") as f:
        while b := r.read(1 << 20):
            f.write(b)
            digest.update(b)
    with open(path, "rb") as f:
        if f.read(2) not in (b"\x1f\x8b", b"BZ"):
            sys.exit(f"{url} did not give an archive")
    if sha256 and digest.hexdigest() != sha256:
        sys.exit(f"{url} doesn't have the expected checksum")
    print(name, os.path.getsize(path))
