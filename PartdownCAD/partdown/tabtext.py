# SPDX-License-Identifier: LGPL-2.1-or-later
"""The .tab, .json and text files as pages to read. Nothing is played or changed."""
import html
import json
import os
from partdown.i18n import tr

LISTS = {"buy": tr("To buy"), "tools": tr("Tools"), "before": tr("To check before you start"), "making": tr("Making the parts"),
         "steps": tr("Assembly steps"), "inputs": tr("Depends on"), "scenes": tr("Scenes"), "sliders": tr("Settings"), "props": tr("Props"), "let": tr("Values"),
         "design": tr("Design"), "camera": tr("View"), "joints": tr("Joints"), "ropes": tr("Cables"), "electronics": tr("Electronics"),
         "suggest": tr("Tab ideas"), "risks": tr("Risks"), "parts": tr("Parts"), "do": tr("Operation"), "blank": tr("Blank"), "name": tr("Name"),
         "note": tr("Note"), "count": tr("Quantity"), "title": tr("Title"), "price": tr("Price"), "url": tr("Link"), "tool": tr("Tool"), "moves": tr("Moves"),
         "add": tr("add"), "from": tr("from"), "up": tr("upward"), "on": "sur", "size": tr("Size"), "material": tr("Material")}
FIRST = ("title", "name", "note", "about", "text")
MOVES = {"add": tr("add"), "on": "sur", "from": tr("from side"), "up": tr("upward"), "turn": tr("turn"), "flip": tr("flip")}


def _e(x):
    return html.escape(str(x)).replace("\n", "<br>")


def _short(v):
    """A value that fits on a line, or None."""
    if v is None:
        return tr("none")
    if isinstance(v, bool):
        return "oui" if v else "non"
    if isinstance(v, (int, float)):
        return f"{v:g}"
    if isinstance(v, str):
        return _e(v)
    if isinstance(v, list) and len(v) <= 12 and all(isinstance(x, (int, float, str)) for x in v):
        return _e(", ".join(str(x) for x in v))
    if isinstance(v, dict) and len(v) <= 6 and all(isinstance(x, (int, float, str)) for x in v.values()):
        return _e(", ".join(f"{MOVES.get(k, k)}: {x}" for k, x in v.items()))
    return None


def _value(v, depth=0):
    s = _short(v)
    if s is not None:
        return s
    if isinstance(v, list):
        if all(_short(x) is not None for x in v):
            return "<ul>" + "".join(f"<li>{_short(x)}</li>" for x in v) + "</ul>"
        if all(isinstance(x, dict) for x in v):
            return "<ol>" + "".join(f"<li>{_entry(x, depth + 1)}</li>" for x in v) + "</ol>"
        return "<ul>" + "".join(f"<li>{_value(x, depth + 1)}</li>" for x in v) + "</ul>"
    return _entry(v, depth + 1)


def _entry(d, depth):
    head = d.get("title") or d.get("name")
    out = f"<b>{_e(head)}</b>" if isinstance(head, (str, int, float)) else ""
    for k in ("note", "about", "text"):
        if isinstance(d.get(k), str):
            out += f"<p>{_e(d[k])}</p>"
    rows = [(k, v) for k, v in d.items() if k not in FIRST or k in ("name", "title") and d[k] != head or not isinstance(v, (str, int, float))]
    if rows:
        out += "<table cellspacing='0' cellpadding='3'>" + "".join(
            f"<tr><td><i>{_e(LISTS.get(k, MOVES.get(k, k)))}</i></td><td>{_value(v, depth)}</td></tr>" for k, v in rows) + "</table>"
    return out


def _table(rows):
    """Things that have the same few columns."""
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    if len(keys) > 7 or any(_short(v) is None for r in rows for v in r.values()):
        return None
    head = "".join(f"<th align='left'>{_e(LISTS.get(k, k))}</th>" for k in keys)
    return "<table border='1' cellspacing='0' cellpadding='5'><tr>" + head + "</tr>" + "".join(
        "<tr>" + "".join(f"<td>{_short(r[k]) if k in r else ''}</td>" for k in keys) + "</tr>" for r in rows) + "</table>"


def page(name, text):
    """HTML for a file of the project."""
    base = os.path.basename(name)
    try:
        d = json.loads(text) if base.rsplit(".", 1)[-1].lower() in ("tab", "json", "test") else None
        problem = ""
    except ValueError as e:
        d, problem = None, tr("<p><b>This file is not valid JSON:</b> {0}</p>", _e(e))
    if not isinstance(d, dict):
        if isinstance(d, list):
            return f"<h2>{_e(base)}</h2>{_value(d)}"
        return f"<h2>{_e(base)}</h2>{problem}<pre>{html.escape(text)}</pre>"
    out = f"<h2>{_e(d.get('title') or base)}</h2>"
    if isinstance(d.get("about"), str):
        out += f"<p>{_e(d['about'])}</p>"
    small = {k: v for k, v in d.items() if k not in ("title", "about") and _short(v) is not None and k not in LISTS}
    if small:
        out += "<p>" + "<br>".join(f"<i>{_e(k)}</i> : {_short(v)}" for k, v in small.items()) + "</p>"
    for k, v in d.items():
        if k in ("title", "about") or k in small or v in ({}, [], None):
            continue
        out += f"<h3>{_e(LISTS.get(k, k))}</h3>"
        out += (_table(v) if isinstance(v, list) and all(isinstance(x, dict) for x in v) else None) or _value(v)
    return out
