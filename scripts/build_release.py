# SPDX-License-Identifier: LGPL-2.1-or-later
"""Put the extension into FreeCAD's official Windows archive.

    python scripts/build_release.py [--freecad FreeCAD_26.3-Windows-x86_64.7z] [--out dist]

Without --freecad, the latest stable FreeCAD is downloaded; with it, the file must still be that version. FreeCAD's own files are not unpacked nor
compressed again: 7-Zip adds ours beside them. Needs `7z` on the path.
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

from latest_freecad import latest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 22):
            h.update(b)
    return h.hexdigest()


def extension(target):
    """The extension's folder, with its licence."""
    shutil.copytree(os.path.join(ROOT, "PartdownCAD"), target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy(os.path.join(ROOT, "LICENSE"), target)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--freecad")
    a.add_argument("--out", default=os.path.join(ROOT, "dist"))
    a = a.parse_args()
    fc = latest()
    version = re.search(r"<version>(.*?)</version>", read("PartdownCAD", "package.xml")).group(1)
    os.makedirs(a.out, exist_ok=True)
    seven = shutil.which("7z") or shutil.which("7zz") or sys.exit("7z was not found")
    with tempfile.TemporaryDirectory(dir=a.out) as tmp:
        src = a.freecad
        if not src:
            src = os.path.join(tmp, "freecad.7z")
            urllib.request.urlretrieve(fc["windows"]["url"], src)
        if digest(src) != fc["windows"]["sha256"]:
            sys.exit(f"FreeCAD's archive doesn't have the checksum of FreeCAD {fc['version']} for Windows")
        top = f"PartdownCAD-{version}"
        out = os.path.join(a.out, f"PartdownCAD-{version}-Windows-x86_64.7z")
        work = os.path.join(tmp, "work.7z")
        shutil.copyfile(src, work)
        subprocess.run([seven, "rn", work, os.path.basename(fc["windows"]["url"])[:-3], top], check=True, stdout=subprocess.DEVNULL)
        stage = os.path.join(tmp, "stage")
        extension(os.path.join(stage, top, "Mod", "PartdownCAD"))
        os.makedirs(os.path.join(stage, top, "bin"))
        shutil.copy(os.path.join(ROOT, "packaging", "branding.xml"), os.path.join(stage, top, "bin"))
        shutil.copy(os.path.join(ROOT, "packaging", "GPL-2.0.txt"), os.path.join(stage, top))
        for n in ("README.txt", "LICENSES.txt"):
            text = read("packaging", n).format(version=version, freecad=fc["version"])
            with open(os.path.join(stage, top, n), "w", encoding="utf-8-sig", newline="\r\n") as f:
                f.write(text)
        subprocess.run([seven, "a", work, top], cwd=stage, check=True, stdout=subprocess.DEVNULL)
        # one top folder, with FreeCAD and the extension both in it
        listed = subprocess.run([seven, "l", "-ba", "-slt", work], check=True, stdout=subprocess.PIPE, text=True, errors="replace").stdout
        paths = {p.replace("\\", "/") for p in re.findall(r"^Path = (.*?)\r?$", listed, re.M)}
        if {p.split("/")[0] for p in paths} != {top} or not {f"{top}/bin/freecad.exe", f"{top}/Mod/PartdownCAD/InitGui.py"} <= paths:
            sys.exit("FreeCAD's archive is not laid out as expected")
        os.replace(work, out)
        ext = os.path.join(tmp, "ext", "PartdownCAD")
        extension(ext)
        shutil.make_archive(os.path.join(a.out, f"PartdownCAD-{version}-extension"), "zip", os.path.dirname(ext), "PartdownCAD")
    with open(out + ".sha256", "w") as f:
        f.write(f"{digest(out)}  {os.path.basename(out)}\n")
    print(out, os.path.getsize(out) // 1_000_000, "MB")


if __name__ == "__main__":
    main()
