# SPDX-License-Identifier: LGPL-2.1-or-later
import FreeCADGui


class PartdownWorkbench(FreeCADGui.Workbench):
    MenuText = "Partdown CAD"

    def __init__(self):
        from partdown_ui.icons import path
        from partdown.i18n import tr
        self.__class__.Icon = path("partdown")
        self.__class__.ToolTip = tr("Open and edit Partdown parts and assemblies")

    def Initialize(self):
        from partdown_ui import commands, setup
        setup.install()
        for title, keys in commands.TOOLBARS:
            self.appendToolbar(title, commands.names(keys))
        for title, keys in commands.MENUS:
            self.appendMenu(title, commands.names(keys))

    def Activated(self):
        from PySide6 import QtCore
        from partdown_ui import setup
        FreeCADGui.PartdownManipulator = getattr(FreeCADGui, "PartdownManipulator", None) or setup.Manipulator()
        FreeCADGui.addWorkbenchManipulator(FreeCADGui.PartdownManipulator)
        QtCore.QTimer.singleShot(0, setup.enter)

    def Deactivated(self):
        from partdown_ui import setup
        FreeCADGui.removeWorkbenchManipulator(FreeCADGui.PartdownManipulator)
        setup.leave()

    def GetClassName(self):
        return "Gui::PythonWorkbench"


def _start():
    import os
    from partdown_ui import icons
    from partdown_ui.setup import first_run
    FreeCADGui.addLanguagePath(os.path.join(os.path.dirname(icons.__file__), "..", "resources", "translations"))
    first_run()


_start()
FreeCADGui.addWorkbench(PartdownWorkbench())
