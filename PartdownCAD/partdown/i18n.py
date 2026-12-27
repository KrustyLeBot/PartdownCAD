# SPDX-License-Identifier: LGPL-2.1-or-later
"""English texts, and their translations in resources/translations/<language>.json.

The language is the one that FreeCAD shows. A text without a translation stays in English.
"""
import json
import os

FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "translations")
_catalog = {}


def code():
    """`fr`, `en`…: the language of FreeCAD's window. English without a window, unless PARTDOWN_LANG says otherwise."""
    if os.environ.get("PARTDOWN_LANG"):
        return os.environ["PARTDOWN_LANG"]
    try:
        import FreeCAD
        if FreeCAD.GuiUp:
            import FreeCADGui
            return FreeCADGui.supportedLocales().get(FreeCADGui.getLocale(), "en")
    except (ImportError, AttributeError):
        pass
    return "en"


def load(lang=None):
    _catalog.clear()
    lang = lang or code()
    for name in (lang, lang.split("-")[0]):
        path = os.path.join(FOLDER, name + ".json")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                _catalog.update(json.load(f))
            return


def tr(text, *args):
    """The text in the person's language, with {0}, {1}… filled in."""
    t = _catalog.get(text) or text
    return t.format(*args) if args else t


load()
