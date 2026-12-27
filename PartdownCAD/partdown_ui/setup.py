# SPDX-License-Identifier: LGPL-2.1-or-later
"""What our workbench changes around itself in FreeCAD's window."""
import FreeCAD
import FreeCADGui as Gui
from PySide6 import QtCore, QtWidgets

from .session import PREFS, session

GENERAL = "User parameter:BaseApp/Preferences/General"
HIDDEN_BARS = ("File", "Edit", "Clipboard", "Macro", "Structure", "Help", "Individual Views")
HIDDEN_DOCKS = ("Model", "Tasks", "Selection View", "Report View", "Python Console")
FREED_KEYS = ("Std_Save", "Std_Undo", "Std_Redo", "Std_Open", "Std_New", "Std_SaveAll", "Std_Delete")
_state = {}


def first_run():
    """Our defaults, set once: what the user changes afterwards stays."""
    if PREFS.GetInt("Defaults", 0) >= 1:
        return
    if FreeCAD.ConfigGet("ExeName") != "PartdownCAD":
        return          # added to someone's own FreeCAD: leave their settings alone
    g = FreeCAD.ParamGet(GENERAL)
    g.SetString("AutoloadModule", "PartdownWorkbench")
    FreeCAD.ParamGet("User parameter:BaseApp/Preferences/Mod/Start").SetBool("ShowOnStartup", False)
    FreeCAD.ParamGet("User parameter:BaseApp/Preferences/Mod/Start").SetBool("FirstStart2024", False)
    v = FreeCAD.ParamGet("User parameter:BaseApp/Preferences/View")
    v.SetBool("Gradient", True)
    for side in ("OverlayLeft", "OverlayRight", "OverlayTop", "OverlayBottom"):
        FreeCAD.ParamGet("User parameter:BaseApp/MainWindow/DockWindows/" + side).SetString("Widgets", "")
    PREFS.SetInt("Defaults", 1)


class Manipulator:
    """Take FreeCAD's own document commands out of the menus: ours save the Partdown text."""

    def modifyMenuBar(self):
        return [{"remove": c} for c in ("Std_New", "Std_Open", "Std_RecentFiles", "Std_Save", "Std_SaveAs", "Std_SaveCopy", "Std_SaveAll",
                                        "Std_Revert", "Std_MergeProjects", "Std_ProjectInfo", "Std_Undo", "Std_Redo", "Std_Cut",
                                        "Std_Copy", "Std_Paste", "Std_DuplicateSelection", "Std_Delete", "Std_Refresh",
                                        "Std_TransformManip", "Std_Placement", "Std_Alignment", "Std_Edit", "Std_UserEditMode",
                                        "Std_Part", "Std_Group", "Std_VarSet", "Std_AnnotationLabel", "Std_LinkActions",
                                        "Std_TextDocument", "Std_Export", "Std_Import")]

    def modifyContextMenu(self, recipient):
        if recipient != "View":
            return []
        return [{"remove": c} for c in ("Std_TransformManip", "Std_Placement", "Std_Delete", "Std_Edit", "Std_Cut", "Std_Copy", "Std_Paste",
                                        "Std_TreeSelection", "Std_ToggleFreeze", "Std_SendToPythonConsole")]



class CloseFilter(QtCore.QObject):
    def eventFilter(self, o, e):
        if e.type() == QtCore.QEvent.Close and session.project is not None and session.modified():
            if not session.may_discard():
                e.ignore()
                return True
        return False


def install():
    """Once, when the workbench is first used."""
    from . import commands, control, panels, view3d
    commands.install()
    view3d.install()
    panels.install()
    control.install()
    mw = Gui.getMainWindow()
    _state["filter"] = CloseFilter(mw)
    mw.installEventFilter(_state["filter"])
    session.status.connect(lambda t: mw.statusBar().showMessage(t, 8000))


def _bars():
    return {b.objectName(): b for b in Gui.getMainWindow().findChildren(QtWidgets.QToolBar)}


def hide_bars():
    if "bars" not in _state:
        return
    for n, b in _bars().items():
        if n in HIDDEN_BARS and not b.isHidden():
            b.hide()
            if n not in _state["bars"]:
                _state["bars"].append(n)


def enter():
    from . import panels
    mw = Gui.getMainWindow()
    if "bars" not in _state:
        _state["bars"] = []
        docks = {d.objectName(): d for d in mw.findChildren(QtWidgets.QDockWidget)}
        _state["docks"] = [n for n in HIDDEN_DOCKS if n in docks and docks[n].isVisible()]
        _state["keys"] = {}
        for c in FREED_KEYS:
            cmd = Gui.Command.get(c)
            if cmd:
                _state["keys"][c] = [a.shortcuts() for a in cmd.getAction()]
                for a in cmd.getAction():
                    a.setShortcuts([])
    hide_bars()
    QtCore.QTimer.singleShot(250, hide_bars)          # FreeCAD puts them back after a change of workbench
    for n in _state["docks"]:
        mw.findChild(QtWidgets.QDockWidget, n).hide()
    for n, _, _ in panels.AREAS:
        d = panels.dock(n)
        d.toggleViewAction().setVisible(True)
        if n not in _state.get("closed", ()):
            d.show()
    if not _state.get("sized"):
        _state["sized"] = True
        panels.arrange()


def leave():
    from . import panels
    mw = Gui.getMainWindow()
    _state["closed"] = [n for n, _, _ in panels.AREAS if not panels.dock(n).isVisible() and not mw.tabifiedDockWidgets(panels.dock(n))]
    for n, _, _ in panels.AREAS:
        panels.dock(n).hide()
        panels.dock(n).toggleViewAction().setVisible(False)
    bars = _bars()
    for n in _state.pop("bars", []):
        if n in bars:
            bars[n].show()
    for n in _state.pop("docks", []):
        mw.findChild(QtWidgets.QDockWidget, n).show()
    for c, keys in _state.pop("keys", {}).items():
        for a, k in zip(Gui.Command.get(c).getAction(), keys):
            a.setShortcuts(k)
