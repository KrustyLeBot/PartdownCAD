# SPDX-License-Identifier: LGPL-2.1-or-later
import os

from PySide6 import QtGui

FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "icons")
_cache = {}


def path(name):
    return os.path.join(FOLDER, name + ".svg")


def icon(name):
    if name not in _cache:
        _cache[name] = QtGui.QIcon(path(name) if os.path.exists(path(name)) else path("feature"))
    return _cache[name]
