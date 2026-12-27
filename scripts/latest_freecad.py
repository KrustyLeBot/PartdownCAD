# SPDX-License-Identifier: LGPL-2.1-or-later
"""Print the latest stable FreeCAD, as one line of JSON: python scripts/latest_freecad.py

{"version": …, "windows": {"url": …, "sha256": …}, "linux": {…}, "source": {…}}. The other scripts use it too. When the
variable FREECAD_JSON holds such a line, they take that version instead: the jobs of one run then all work on the same one.
GITHUB_TOKEN, if there is one, is used to ask GitHub.
"""
import json
import os
import re
import sys
import urllib.request

API = "https://api.github.com/repos/FreeCAD/FreeCAD/releases/latest"
FILES = {"windows": r"FreeCAD_.*Windows-x86_64\.7z", "linux": r"FreeCAD_.*Linux-x86_64\.AppImage", "source": r"freecad_source_.*\.tar\.gz"}


def choose(release):
    out = {"version": release["tag_name"]}
    for key, pattern in FILES.items():
        found = [a for a in release["assets"] if re.fullmatch(pattern, a["name"])]
        if len(found) != 1 or not (found[0].get("digest") or "").startswith("sha256:"):
            sys.exit(f"FreeCAD {out['version']}: expected one file {pattern} with its checksum, found {[a['name'] for a in found]}")
        out[key] = {"url": found[0]["browser_download_url"], "sha256": found[0]["digest"][7:]}
    return out


def latest():
    if os.environ.get("FREECAD_JSON"):
        return json.loads(os.environ["FREECAD_JSON"])
    request = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json"})
    if os.environ.get("GITHUB_TOKEN"):
        request.add_header("Authorization", "Bearer " + os.environ["GITHUB_TOKEN"])
    with urllib.request.urlopen(request, timeout=60) as r:
        return choose(json.load(r))


if __name__ == "__main__":
    print(json.dumps(latest()))
