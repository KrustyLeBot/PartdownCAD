# SPDX-License-Identifier: LGPL-2.1-or-later
"""What is open, what has changed, undo and redo. The panels and the 3D view follow its signals."""
import os

import FreeCAD
from PySide6 import QtCore, QtWidgets

from partdown import edit
from partdown.errors import PartdownError
from partdown.lang import Document
from partdown.project import Project
from partdown.i18n import tr

PREFS = FreeCAD.ParamGet("User parameter:BaseApp/Preferences/Mod/PartdownCAD")
MODELS = (".part", ".asm")


class Session(QtCore.QObject):
    projectChanged = QtCore.Signal()          # another folder, or files added or removed
    activeChanged = QtCore.Signal()           # another file is in front
    rebuilt = QtCore.Signal(str)              # this file's shape or text changed
    selected = QtCore.Signal(str, str)        # file, statement's name
    filesChanged = QtCore.Signal()            # saved or not
    status = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.project = None
        self.active = ""
        self.open = []
        self.history = {}                     # name -> ([(text, label)], [(text, label)])
        self.rollback = {}                    # name -> statement after which new lines go
        self.joint_values = {}                # assembly -> {joint: value}
        self._preview = None                  # (name, text before)
        self._last = (None, 0)
        self.results = {}

    # ------------------------------------------------------------ project
    def open_folder(self, folder):
        if not self.may_discard():
            return False
        for n in list(self.open):
            self.close_file(n)
        self.project = Project(folder)
        self.project.progress = lambda n: self.status.emit(tr("Building {0}…", n))
        self.active = ""
        self.history, self.rollback, self.joint_values, self.results = {}, {}, {}, {}
        self._preview = None
        recents = [folder] + [r for r in self.recents() if r != folder]
        PREFS.SetString("Recents", "\n".join(recents[:8]))
        self.projectChanged.emit()
        return True

    @staticmethod
    def recents():
        return [r for r in PREFS.GetString("Recents", "").split("\n") if r and os.path.isdir(r)]

    def modified(self):
        return sorted(self.project.texts) if self.project else []

    def may_discard(self, names=None):
        """Ask about unsaved changes. False means: stop."""
        self.cancel_preview()
        names = [n for n in self.modified() if names is None or n in names]
        if not names:
            return True
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, "Partdown CAD",
                                    tr("Save the changes?\n\n") + "\n".join(names[:12]),
                                    QtWidgets.QMessageBox.Save | QtWidgets.QMessageBox.Discard | QtWidgets.QMessageBox.Cancel)
        r = box.exec()
        if r == QtWidgets.QMessageBox.Cancel:
            return False
        if r == QtWidgets.QMessageBox.Save:
            return self.save(names)
        for n in names:
            self.project.texts.pop(n, None)
        self.filesChanged.emit()
        return True

    def save(self, names=None):
        self.commit_preview()
        for n in names if names is not None else [self.active]:
            try:
                self.project.save(n)
            except OSError as e:
                QtWidgets.QMessageBox.critical(None, "Partdown CAD", tr("{0} could not be saved:\n{1}", n, e))
                return False
        self.filesChanged.emit()
        self.status.emit(tr("Saved"))
        return True

    # ------------------------------------------------------------ files
    def open_file(self, name):
        if name not in self.open:
            self.open.append(name)
        self.active = name
        self.rebuild(name)
        self.activeChanged.emit()

    def activate(self, name):
        if name != self.active:
            self.commit_preview()
            self.active = name
            self.activeChanged.emit()

    def close_file(self, name):
        if name in self.open:
            self.open.remove(name)
        self.results.pop(name, None)
        if self.active == name:
            self.active = self.open[-1] if self.open else ""
            self.activeChanged.emit()

    def is_asm(self, name=None):
        return (name or self.active).lower().endswith(".asm")

    def text(self, name=None):
        return self.project.text(name or self.active)

    def doc(self, name=None):
        return self.project.doc(name or self.active)

    def result(self, name=None):
        return self.results.get(name or self.active)

    # ------------------------------------------------------------ building
    def rebuild(self, name=None, quiet=False):
        name = name or self.active
        if not name:
            return None
        slow = QtCore.QElapsedTimer()
        slow.start()
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            stop = self.rollback.get(name)
            if stop and self.doc(name).find(stop) is None:
                stop = None
                self.rollback.pop(name, None)
            r = self.project.build(name, stop_after=stop)
            if self.is_asm(name) and r.items:
                r.solve(self.joint_values.get(name, {}))
        except PartdownError as e:
            from partdown.build import Message, PartResult
            r = PartResult(title=name)
            r.messages.append(Message(0, "error", str(e)))
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.results[name] = r
        if not quiet:
            self.rebuilt.emit(name)
        n = len([m for m in r.messages if m.level == "error"])
        self.status.emit(tr("{0}: {1} in {2:.1f} s", name, tr("built") if not n else str(n) + tr(" error(s)"), slow.elapsed() / 1000))
        return r

    def _refresh_users(self, name):
        """Assemblies in other tabs that use this file."""
        for n in self.open:
            r = self.results.get(n)
            if n != name and r is not None and name in getattr(r, "deps", ()):
                self.rebuild(n)

    # ------------------------------------------------------------ changes
    def apply(self, text, label, name=None, merge=False):
        """Commit a new text: one step of undo. ``merge`` joins quick changes of one kind."""
        name = name or self.active
        before = self.text(name)
        if self._preview and self._preview[0] == name:
            before = self._preview[1]
            self._preview = None
        if text == before:
            self.project.set_text(name, text)
            self.rebuild(name)
            return
        undo, redo = self.history.setdefault(name, ([], []))
        now = QtCore.QDateTime.currentMSecsSinceEpoch()
        same = merge and undo and self._last[0] == (name, label) and now - self._last[1] < 1500
        self._last = ((name, label), now)
        if not same:
            undo.append((before, label))
            del undo[:-200]
        redo.clear()
        self.project.set_text(name, text)
        if name in self.open:
            self.rebuild(name)
        self._refresh_users(name)
        self.filesChanged.emit()

    def preview(self, text, name=None, rebuild=True):
        """Show a text without committing it."""
        name = name or self.active
        if self._preview and self._preview[0] != name:
            self.cancel_preview()
        if not self._preview:
            self._preview = (name, self.text(name))
        self.project.set_text(name, text)
        return self.rebuild(name) if rebuild else None

    def base_text(self, name=None):
        """The text without the preview."""
        name = name or self.active
        return self._preview[1] if self._preview and self._preview[0] == name else self.text(name)

    def cancel_preview(self):
        if self._preview:
            name, before = self._preview
            self._preview = None
            self.project.set_text(name, before)
            self.rebuild(name)

    def commit_preview(self, label=tr("Edit")):
        if self._preview:
            name = self._preview[0]
            self.apply(self.text(name), label, name)

    def undo(self, redo=False):
        self.cancel_preview()
        name = self.active
        a, b = self.history.get(name, ([], []))
        if redo:
            a, b = b, a
        if not a:
            return
        text, label = a.pop()
        b.append((self.text(name), label))
        self._last = (None, 0)
        self.project.set_text(name, text)
        self.rebuild(name)
        self._refresh_users(name)
        self.filesChanged.emit()
        self.status.emit((tr("Redone: ") if redo else tr("Undone: ")) + label)

    def can_undo(self, redo=False):
        h = self.history.get(self.active)
        return bool(h and h[1 if redo else 0])

    def insert(self, lines, label, name=None):
        """Add statements at the end, or where the file is rolled back to."""
        name = name or self.active
        text, last = self.inserted(self.base_text(name), lines, name)
        edit.validate(self.base_text(name), text)
        if name in self.rollback:
            self.rollback[name] = last
        self.apply(text, label, name)

    def inserted(self, text, lines, name=None):
        name = name or self.active
        d = Document(text)
        stop = self.rollback.get(name)
        s = d.find(stop) if stop else None
        new = edit.insert_after(text, s, lines, d) if s else edit.append(text, lines)
        last = lines.strip().split("\n")[-1]
        first = Document('partdown 3\npart "x" {\n' + lines + "\n}").stmts
        return new, (first[-1].name if first and first[-1].name else last)

    def set_rollback(self, name, stmt):
        if stmt:
            self.rollback[name] = stmt
        else:
            self.rollback.pop(name, None)
        self.rebuild(name)

    def free_name(self, base, name=None):
        return edit.free_name(Document(self.base_text(name or self.active)), base)


session = Session()


def guarded(fn):
    """Show an error of ours in a box in place of a traceback. What a signal says that ``fn`` doesn't take is dropped."""
    import functools
    import inspect
    ps = inspect.signature(fn).parameters.values()
    most = 99 if any(p.kind == p.VAR_POSITIONAL for p in ps) else sum(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in ps)

    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a[:most], **k)
        except PartdownError as e:
            QtWidgets.QMessageBox.warning(None, "Partdown CAD", str(e)[:1].upper() + str(e)[1:])
        except OSError as e:
            QtWidgets.QMessageBox.warning(None, "Partdown CAD", str(e))
    return run
