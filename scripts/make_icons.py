#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Write the extension's icons, drawn on a 24 x 24 grid. Run it after changing a drawing."""
import os

INK, ACC, LITE, WARM, RED, GREEN = "#2f3e4e", "#1f8a9e", "#bfe3ea", "#e8892b", "#d0453c", "#3c9d57"


def p(d, fill="none", stroke=INK, w=1.6, extra=""):
    return f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{w}" stroke-linejoin="round" stroke-linecap="round" {extra}/>'


def c(x, y, r, fill="none", stroke=INK, w=1.6):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{w}"/>'


BOX = p("M3 9 L12 5 L21 9 L12 13 Z", LITE) + p("M3 9 V16 L12 20 L21 16 V9", "none") + p("M12 13 V20")
FLAT = p("M3 17 L12 13 L21 17 L12 21 Z", "#ffffff")
ICONS = {
    "partdown": p("M3 8 L12 3.5 L21 8 V16 L12 20.5 L3 16 Z", ACC, INK) + p("M3 8 L12 12.5 L21 8 M12 12.5 V20.5", "none", "#fff", 1.4)
    + p("M6.2 12.5 V15.5 M8.6 13.7 V16.7", "none", "#fff", 1.4),
    "folder": p("M3 6 H9 L11 8 H21 V19 H3 Z", "#f5d58a") + p("M3 11 H21"),
    "new": p("M6 3 H14 L18 7 V21 H6 Z", "#fff") + p("M14 3 V7 H18") + p("M12 11 V17 M9 14 H15", "none", ACC, 2),
    "newpart": BOX + p("M18 2 V7 M15.5 4.5 H20.5", "none", ACC, 2),
    "newasm": p("M3 12 L8 10 L13 12 V17 L8 19 L3 17 Z", LITE) + p("M11 8 L16 6 L21 8 V13 L16 15 L13 14", "#fff")
    + p("M5 2 V7 M2.5 4.5 H7.5", "none", ACC, 2),
    "save": p("M4 4 H17 L20 7 V20 H4 Z", LITE) + p("M8 4 V9 H15 V4 M7 20 V13 H17 V20", "#fff"),
    "saveall": p("M7 3 H18 L21 6 V17 H7 Z", "#fff") + p("M3 7 V21 H17", "none") + p("M10 3 V7 H16 V3 M10 17 V12 H18 V17", LITE),
    "undo": p("M9 5 L4 10 L9 15", "none", INK, 2) + p("M4 10 H14 C18 10 20 13 20 15.5 C20 18 18 20 15 20", "none", INK, 2),
    "redo": p("M15 5 L20 10 L15 15", "none", INK, 2) + p("M20 10 H10 C6 10 4 13 4 15.5 C4 18 6 20 9 20", "none", INK, 2),
    "sketch": p("M4 20 L20 20 L20 4 L4 4 Z", "#fff", "#9aa7b3", 1.2) + c(9, 14, 4, LITE, ACC) + p("M12 10 L18 4.5 L20 6.5 L14 12 L11.5 12.5 Z", WARM),
    "extrude": FLAT + p("M7 15 V9 L12 6.8 L17 9 V15 L12 17.2 Z", LITE) + p("M12 6 V1.5 M10 3.5 L12 1.5 L14 3.5", "none", WARM, 1.8),
    "cut": BOX + p("M8.5 9 L12 7.4 L15.5 9 L12 10.6 Z", "#fff", RED) + p("M12 1.5 V6 M10.3 4.4 L12 6.2 L13.7 4.4", "none", RED, 1.7),
    "revolve": p("M12 2 V22", "none", WARM, 1.4, 'stroke-dasharray="3 2"') + p("M6 7 C6 5 18 5 18 7 V16 C18 19 6 19 6 16 Z", LITE)
    + p("M6 7 C6 9 18 9 18 7"),
    "hole": BOX + '<ellipse cx="12" cy="9" rx="3.6" ry="1.7" fill="#2f3e4e"/>' + p("M8.4 9 V12", "none", "#7c8b99", 1),
    "fillet": p("M4 20 V11 C4 7 7 4 11 4 H20", "none", ACC, 2.6) + p("M4 20 H20 V4", LITE, INK) + p("M4 11 V4 H11", "none", "#9aa7b3", 1.2,
                                                                                                    'stroke-dasharray="2 2"'),
    "chamfer": p("M4 20 V11 L11 4 H20 V20 Z", LITE) + p("M4 11 L11 4", "none", ACC, 2.8),
    "shell": p("M3 8 L12 4 L21 8 V16 L12 20 L3 16 Z", LITE) + p("M6 8.5 L12 6 L18 8.5 L12 11 Z", INK),
    "draft": p("M8 4 H16 L20 20 H4 Z", LITE) + p("M20 20 V4", "none", WARM, 1.4, 'stroke-dasharray="2 2"'),
    "rib": p("M4 3 V20 H21 V16 H8 V3 Z", LITE) + p("M8 6 L18 16 H8 Z", ACC),
    "thread": p("M8 3 H16 V21 H8 Z", LITE) + p("M7 7 L17 5 M7 11 L17 9 M7 15 L17 13 M7 19 L17 17", "none", INK, 1.6),
    "repeat": p("M3 9 H8 V15 H3 Z", ACC) + p("M10 9 H15 V15 H10 Z", LITE) + p("M17 9 H22 V15 H17 Z", LITE),
    "spin": c(12, 12, 7, "none", "#9aa7b3", 1.2) + c(12, 5, 2.6, ACC) + c(18, 15.5, 2.6, LITE) + c(6, 15.5, 2.6, LITE),
    "mirror": p("M12 2 V22", "none", WARM, 1.6, 'stroke-dasharray="3 2"') + p("M9.5 6 V18 L3 18 Z", ACC) + p("M14.5 6 V18 L21 18 Z", LITE),
    "loft": p("M7 5 L12 3 L17 5 L12 7 Z", "#fff") + p("M7 5 L3 17 L12 21 L21 17 L17 5 L12 7 Z", LITE) + p("M12 7 V21"),
    "sweep": p("M5 20 C5 9 9 6 19 6", "none", ACC, 5) + p("M5 20 C5 9 9 6 19 6", "none", LITE, 2.6) + c(19, 6, 2.5, "#fff"),
    "tube": p("M5 21 C5 11 11 8 20 8", "none", INK, 7) + p("M5 21 C5 11 11 8 20 8", "none", LITE, 4.2),
    "offset": p("M4 6 H12 V18 H4 Z", LITE) + p("M17 6 V18", "none", ACC, 2.4) + p("M12.5 12 H15.5", "none", WARM, 1.8),
    "move": p("M12 3 V21 M3 12 H21 M12 3 L10 5.5 M12 3 L14 5.5 M12 21 L10 18.5 M12 21 L14 18.5 M3 12 L5.5 10 M3 12 L5.5 14 "
              "M21 12 L18.5 10 M21 12 L18.5 14", "none", INK, 1.7),
    "delete": p("M6 7 H18 L17 21 H7 Z", "#f3c9c6") + p("M4 7 H20 M9 7 V4 H15 V7 M10 11 V17 M14 11 V17"),
    "thicken": p("M4 16 C8 8 16 8 20 16", "none", INK, 6) + p("M4 16 C8 8 16 8 20 16", "none", LITE, 3.4),
    "fill": p("M4 17 C4 5 20 5 20 17 Z", LITE) + p("M2 17 H22"),
    "split": p("M4 6 H20 V10 H4 Z", LITE) + p("M4 14 H20 V18 H4 Z", "#fff") + p("M2 12 H22", "none", RED, 1.4, 'stroke-dasharray="3 2"'),
    "lip": p("M3 20 V9 H9 V5 H13 V9 H21 V20 Z", LITE),
    "flange": p("M3 18 H15 C18 18 19 17 19 14 V5", "none", INK, 5) + p("M3 18 H15 C18 18 19 17 19 14 V5", "none", LITE, 2.6),
    "import": p("M5 12 V20 H19 V12", "none") + p("M12 3 V14 M8 10.5 L12 14.5 L16 10.5", "none", ACC, 2),
    "frame": p("M8 16 V4 M8 4 L6 7 M8 4 L10 7", "none", "#2b62c9", 1.9) + p("M8 16 H20 M20 16 L17 14 M20 16 L17 18", "none", RED, 1.9)
    + p("M8 16 L3 21", "none", GREEN, 1.9),
    "param": p("M4 7 H20 M4 12 H20 M4 17 H20", "none", "#9aa7b3") + c(9, 7, 2.3, ACC) + c(15, 12, 2.3, WARM) + c(7, 17, 2.3, ACC),
    "material": c(12, 12, 8.5, LITE) + p("M5.5 17 L17 5.5 M8 19.5 L19.5 8 M4 12.5 L12.5 4", "none", INK, 1.2),
    "part": BOX,
    "insert": BOX + p("M12 1 V7 M9.8 5 L12 7.2 L14.2 5", "none", ACC, 1.8),
    "joint": c(7, 12, 4.4, LITE) + c(17, 12, 4.4, "#fff") + p("M7 12 H17", "none", WARM, 2.2),
    "mate": p("M2 8 H9 V16 H2 Z", LITE) + p("M15 8 H22 V16 H15 Z", "#fff") + p("M9 12 H11 M15 12 H13 M11 10 L13 12 L11 14", "none", WARM, 1.8),
    "pose": p("M5 21 V4 L18 8 L5 12", LITE),
    "check": c(12, 12, 9, "#e3f4e7", GREEN) + p("M7.5 12.5 L10.8 15.8 L16.8 8.8", "none", GREEN, 2.2),
    "clash": p("M3 7 H13 V17 H3 Z", LITE) + p("M10 4 H21 V14 H10 Z", "none") + p("M10 7 H13 V14 H10 Z", RED, RED),
    "test": p("M3 19 H21", "none", INK, 2) + p("M4 15 C9 15 11 11 20 6", "none", ACC, 4) + p("M20 1.5 V5 M18.5 3.8 L20 5.4 L21.5 3.8",
                                                                                         "none", RED, 1.6),
    "step": p("M5 3 H14 L18 7 V21 H5 Z", "#fff") + '<text x="11.5" y="17" font-size="6.4" text-anchor="middle" font-family="sans-serif" '
    f'font-weight="bold" fill="{ACC}">STEP</text>',
    "stl": p("M5 3 H14 L18 7 V21 H5 Z", "#fff") + '<text x="11.5" y="17" font-size="7.4" text-anchor="middle" font-family="sans-serif" '
    f'font-weight="bold" fill="{WARM}">STL</text>',
    "pick": p("M5 3 L18 13 L12 14 L9 20 Z", "#fff", INK, 1.7),
    "error": c(12, 12, 9, RED, RED) + p("M12 6.5 V13 M12 16.8 V17", "none", "#fff", 2.4),
    "off": c(12, 12, 8, "none", "#9aa7b3", 2) + p("M6.5 17.5 L17.5 6.5", "none", "#9aa7b3", 2),
    "note": p("M5 4 H19 V20 H5 Z", "#fff", "#9aa7b3") + p("M8 9 H16 M8 13 H16", "none", "#9aa7b3"),
    "feature": BOX,
    "tab": p("M3 5 H21 V20 H3 Z", "#fff") + p("M3 9 H21 M8 5 V9 M7 16 L11 12 L14 15 L18 11", "none", ACC),
    "stress": p("M3 19 H21") + p("M5 19 V13 H9 V19 M10 19 V8 H14 V19 M15 19 V4 H19 V19", LITE),
    "table": p("M3 5 H21 V19 H3 Z", "#fff") + p("M3 10 H21 M3 14.5 H21 M10 5 V19"),
    # sketch editor
    "line": p("M4 18 L11 6 L20 13", "none", INK, 1.8) + c(4, 18, 1.8, ACC) + c(11, 6, 1.8, ACC) + c(20, 13, 1.8, ACC),
    "rect": p("M4 7 H20 V17 H4 Z", LITE) + c(4, 7, 1.6, ACC) + c(20, 17, 1.6, ACC),
    "circle": c(12, 12, 8, LITE) + c(12, 12, 1.5, ACC, ACC),
    "slot": p("M8 7 H16 A5 5 0 0 1 16 17 H8 A5 5 0 0 1 8 7 Z", LITE) + c(8, 12, 1.3, ACC, ACC) + c(16, 12, 1.3, ACC, ACC),
    "polygon": p("M5 18 L8 5 L18 7 L20 16 Z", LITE),
    "ngon": p("M12 3.5 L19.4 7.8 V16.2 L12 20.5 L4.6 16.2 V7.8 Z", LITE),
    "ellipse": '<ellipse cx="12" cy="12" rx="9" ry="5.5" fill="#bfe3ea" stroke="#2f3e4e" stroke-width="1.6"/>',
    "spline": p("M5 14 C4 6 11 3 14 8 C17 12 22 10 19 16 C16 21 6 20 5 14 Z", LITE),
    "stroke": p("M4 18 L10 8 L20 8", "none", INK, 6) + p("M4 18 L10 8 L20 8", "none", LITE, 3.4),
    "gear": p("M10.5 2.5 H13.5 L14 5.5 L16.5 6.6 L19 4.9 L21 7 L19.3 9.6 L20.2 12 L22.5 12.6 V14 L19.8 15 L18.6 17.4 L20 20 "
              "L17.8 21.3 L15.5 19.4 L12 20.3 L8.5 19.4 L6.2 21.3 L4 20 L5.4 17.4 L4.2 15 L1.5 14 V12.6 L3.8 12 L4.7 9.6 L3 7 L5 4.9 "
              "L7.5 6.6 L10 5.5 Z", LITE, INK, 1.2) + c(12, 12.7, 3, "#fff"),
    "text": p("M5 6 V4 H19 V6 M12 4 V20 M9 20 H15", "none", INK, 2),
    "path": p("M4 17 V7 H12 C18 7 18 17 12 17 Z", LITE),
    "drawing": p("M4 4 H20 V20 H4 Z", "#fff", "#9aa7b3") + p("M7 16 C9 8 12 8 13 12 C14 16 17 14 17 8", "none", ACC, 1.8),
    "outline": p("M4 7 L12 4 L20 7 V17 L12 20 L4 17 Z", "none", WARM, 1.8, 'stroke-dasharray="3 2"'),
    "subtract": c(9, 12, 6.5, LITE) + c(15.5, 12, 5.5, "#fff", RED),
    "close": p("M5 13 L10 18 L20 6", "none", GREEN, 2.8),
    "select": p("M6 3 L18 13 L12.5 13.8 L9.5 19.5 Z", "#fff"),
    "snap": p("M6 4 V12 A6 6 0 0 0 18 12 V4 H14 V12 A2 2 0 0 1 10 12 V4 Z", LITE) + p("M6 7 H10 M14 7 H18", "none", RED, 1.8),
}

out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "PartdownCAD", "resources", "icons")
os.makedirs(out, exist_ok=True)
for name, body in ICONS.items():
    with open(os.path.join(out, name + ".svg"), "w", encoding="utf-8") as f:
        f.write(f'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 24 24">{body}</svg>\n')
print(len(ICONS), "icons")
