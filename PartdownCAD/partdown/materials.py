# SPDX-License-Identifier: LGPL-2.1-or-later
"""Usual figures of common materials: density kg/m3, modulus, yield and ultimate in MPa, Poisson ratio."""
from .units import Q

MATERIALS = {
    # name: (density, modulus, poisson, yield, ultimate)
    "6061-T6": (2713, 68900, 0.33, 276, 310),
    "7075-T6": (2796, 71700, 0.33, 503, 572),
    "A356-T6": (2680, 72400, 0.33, 185, 262),
    "1018 steel": (7861, 200000, 0.29, 370, 440),
    "4140 steel": (7850, 205000, 0.29, 415, 655),
    "304 stainless": (7916, 193000, 0.29, 215, 505),
    "360 brass": (8500, 97000, 0.34, 170, 385),
    "Ti-6Al-4V": (4430, 113800, 0.34, 827, 896),
    "Titanium": (4430, 113800, 0.34, 827, 896),
    "Magnesium": (1770, 45000, 0.35, 100, 220),
    "PLA": (1240, 3300, 0.36, 50, 55),
    "PETG": (1270, 2100, 0.38, 45, 50),
    "ABS": (1040, 2100, 0.37, 38, 42),
    "ASA": (1070, 2000, 0.37, 38, 44),
    "PC": (1200, 2300, 0.37, 60, 65),
    "PA12": (1010, 1700, 0.39, 45, 48),
    "Carbon fiber": (1600, 70000, 0.1, 570, 600),
}
_KEYS = {"density": "density", "modulus": "modulus", "poisson": "poisson", "yield": "yield", "ultimate": "ultimate"}


def lookup(name, props=None):
    """Figures of a material, with those that the file states on top. Missing ones are None."""
    row = MATERIALS.get(name)
    out = dict(zip(("density", "modulus", "poisson", "yield", "ultimate"), row or (None,) * 5))
    out["name"] = name
    out["known"] = row is not None
    for k, q in (props or {}).items():
        if k in _KEYS and isinstance(q, Q):
            if k == "density":
                out[k] = q.v / 1e-9
            elif k == "poisson":
                out[k] = q.v
            else:
                out[k] = q.v / 1e3
    return out
