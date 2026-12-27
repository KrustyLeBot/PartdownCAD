# SPDX-License-Identifier: LGPL-2.1-or-later
"""Thread sizes: outer diameter, pitch and tap drill, in mm."""
import re

COARSE = {1: .25, 1.2: .25, 1.4: .3, 1.6: .35, 1.8: .35, 2: .4, 2.2: .45, 2.5: .45, 3: .5, 3.5: .6, 4: .7, 5: .8, 6: 1,
          7: 1, 8: 1.25, 10: 1.5, 12: 1.75, 14: 2, 16: 2, 18: 2.5, 20: 2.5, 22: 2.5, 24: 3, 27: 3, 30: 3.5, 33: 3.5,
          36: 4, 39: 4, 42: 4.5, 45: 4.5, 48: 5, 52: 5, 56: 5.5, 60: 5.5, 64: 6}
# drills that shops use where they differ from diameter - pitch
DRILL = {(8, 1.25): 6.8, (10, 1.5): 8.5, (12, 1.75): 10.2, (2.5, .45): 2.05, (2.2, .45): 1.75, (1.6, .35): 1.25,
         (3.5, .6): 2.9, (16, 2): 14.0}
UNC = {"0": 80, "1": 64, "2": 56, "3": 48, "4": 40, "5": 40, "6": 32, "8": 32, "10": 24, "12": 24, "1/4": 20, "5/16": 18,
       "3/8": 16, "7/16": 14, "1/2": 13, "9/16": 12, "5/8": 11, "3/4": 10, "7/8": 9, "1": 8}
G = {"1/16": (7.723, 28, 6.8), "1/8": (9.728, 28, 8.8), "1/4": (13.157, 19, 11.8), "3/8": (16.662, 19, 15.25),
     "1/2": (20.955, 14, 19.0), "5/8": (22.911, 14, 21.0), "3/4": (26.441, 14, 24.5), "1": (33.249, 11, 30.75)}


def parse(size):
    """(outer diameter, pitch) or None."""
    t = size.strip().replace("×", "x").replace(",", ".")
    t = re.sub(r"\s*LH$", "", t)
    m = re.fullmatch(r"M(\d+(?:\.\d+)?)(?:x(\d+(?:\.\d+)?))?", t)
    if m:
        d = float(m.group(1))
        p = float(m.group(2)) if m.group(2) else COARSE.get(d)
        return (d, p) if p else None
    m = re.fullmatch(r"G\s*(\d+(?:/\d+)?)", t)
    if m and m.group(1) in G:
        d, tpi, _ = G[m.group(1)]
        return d, 25.4 / tpi
    m = re.fullmatch(r"#?(\d+(?:/\d+)?)-(\d+)", t)
    if m:
        s = m.group(1)
        if "/" in s:
            a, b = s.split("/")
            d = 25.4 * int(a) / int(b)
        elif s in ("0", "2", "3", "4", "5", "6", "8", "10", "12") or (s == "1" and int(m.group(2)) >= 64):
            d = 25.4 * (0.06 + 0.013 * int(s))
        else:
            d = 25.4 * int(s)
        return d, 25.4 / int(m.group(2))
    return None


def tap_drill(size):
    g = re.fullmatch(r"G\s*(\d+(?:/\d+)?)(?:\s*LH)?", size.strip())
    if g and g.group(1) in G:
        return G[g.group(1)][2], None
    r = parse(size)
    if not r:
        return None, None
    d, p = r
    return DRILL.get((d, p), round(d - p, 3)), r
