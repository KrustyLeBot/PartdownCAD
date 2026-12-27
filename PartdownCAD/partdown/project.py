# SPDX-License-Identifier: LGPL-2.1-or-later
"""A folder of Partdown files: listing, texts (saved or being edited) and built results."""
import hashlib
import os
from collections import OrderedDict

from .errors import PartdownError
from .lang import Document
from partdown.i18n import tr

KINDS = OrderedDict([
    (".asm", "assembly"), (".part", "part"), (".test", "test"), (".stress", "stress"), (".tab", "tab"),
    (".json", "json"), (".step", "step"), (".stp", "step"), (".stl", "stl"), (".svg", "drawing"),
    (".dxf", "drawing"), (".md", "text"), (".txt", "text"),
])


def split_name(filename):
    """('tube.part', 'part') for tube.part and for tube.part.txt."""
    low = filename.lower()
    if low.endswith(".txt"):
        inner = os.path.splitext(low[:-4])[1]
        if inner in (".asm", ".part", ".test", ".stress", ".tab"):
            return filename[:-4], KINDS[inner]
    return filename, KINDS.get(os.path.splitext(low)[1], "")


def read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


def write_text(path, text):
    """Replace the file in one step, so that a crash never leaves half of it."""
    tmp = path + ".tmp~"
    with open(tmp, "wb") as f:
        f.write(text.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class Project:
    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        self.texts = {}          # name -> text being edited, not saved yet
        self._disk = {}          # path -> (mtime, size, text)
        self._docs = {}          # name -> (text, Document)
        self._built = OrderedDict()
        self._stack = []
        self._deps = []
        self.progress = None     # called with each file's name before it is built

    # ------------------------------------------------------------ files
    def files(self):
        """[(name, kind, path)], subfolders included, hidden ones left out."""
        out = []
        for base, dirs, names in os.walk(self.folder):
            dirs[:] = sorted(d for d in dirs if not d.startswith((".", "__")))
            for n in sorted(names, key=str.lower):
                if n.startswith(".") or n.endswith("~"):
                    continue
                name, kind = split_name(n)
                if kind:
                    rel = os.path.relpath(os.path.join(base, name), self.folder).replace(os.sep, "/")
                    out.append((rel, kind, os.path.join(base, n)))
            if len(out) > 5000:
                break
        order = list(KINDS.values())
        out.sort(key=lambda x: (order.index(x[1]), x[0].lower()))
        return out

    def path(self, name):
        p = os.path.join(self.folder, *name.replace("\\", "/").split("/"))
        if not os.path.exists(p) and os.path.exists(p + ".txt"):
            return p + ".txt"
        return p

    def name_of(self, path):
        rel = os.path.relpath(path, self.folder).replace(os.sep, "/")
        head, tail = os.path.split(rel)
        n, _ = split_name(tail)
        return head + "/" + n if head else n

    def exists(self, name):
        return name in self.texts or os.path.exists(self.path(name))

    def disk_text(self, name):
        p = self.path(name)
        try:
            st = os.stat(p)
        except OSError:
            raise PartdownError(tr("file not found: {0}", name)) from None
        c = self._disk.get(p)
        if c and c[:2] == (st.st_mtime_ns, st.st_size):
            return c[2]
        t = read_text(p)
        self._disk[p] = (st.st_mtime_ns, st.st_size, t)
        return t

    def text(self, name):
        return self.texts[name] if name in self.texts else self.disk_text(name)

    def set_text(self, name, text):
        try:
            same = self.disk_text(name) == text
        except PartdownError:
            same = False
        if same:
            self.texts.pop(name, None)
        else:
            self.texts[name] = text

    def save(self, name):
        if name in self.texts:
            write_text(self.path(name), self.texts[name])
            del self.texts[name]

    def modified(self, name):
        return name in self.texts

    def doc(self, name):
        t = self.text(name)
        c = self._docs.get(name)
        if c and c[0] == t:
            return c[1]
        d = Document(t)
        self._docs[name] = (t, d)
        return d

    # ------------------------------------------------------------ building
    def _token(self, name):
        try:
            if name.lower().endswith((".part", ".asm")):
                return hashlib.sha1(self.text(name).encode()).hexdigest()
            st = os.stat(self.path(name))
            return (st.st_mtime_ns, st.st_size)
        except (PartdownError, OSError):
            return None

    def note(self, name):
        """Say that what is being built depends on this file."""
        for d in self._deps:
            d.add(name)

    def build(self, name, overrides=None, stop_after=None):
        """PartResult or AsmResult, from the cache while no file it reads has changed."""
        name = name.replace("\\", "/")
        if name.endswith(".txt") and split_name(name)[0] != name:
            name = split_name(name)[0]
        overrides = overrides or {}
        key = (name, tuple(sorted((k, v.v, tuple(v.d)) for k, v in overrides.items())), stop_after)
        hit = self._built.get(key)
        if hit and all(self._token(n) == t for n, t in hit[1].items()):
            self._built.move_to_end(key)
            for n in hit[1]:
                self.note(n)
            return hit[0]
        if name in self._stack:
            raise PartdownError(tr("{0} uses itself", name))
        if self.progress:
            self.progress(name)
        doc = self.doc(name)
        self._stack.append(name)
        self._deps.append({name})
        try:
            folder = os.path.dirname(self.path(name))
            sub = os.path.dirname(name)

            def loader(file, over):
                return self.build(os.path.normpath(os.path.join(sub, file)).replace(os.sep, "/"), over)
            if name.lower().endswith(".asm"):
                from .asm import Assembler
                b = Assembler(doc, overrides, loader, folder, stop_after)
            else:
                from .build import Builder
                b = Builder(doc, overrides, loader, folder, stop_after)
            b.note = lambda f: self.note(os.path.normpath(os.path.join(sub, f)).replace(os.sep, "/"))
            res = b.run()
        finally:
            self._stack.pop()
            deps = self._deps.pop()
        res.file = name
        res.deps = deps
        for d in self._deps:
            d |= deps
        self._built[key] = (res, {n: self._token(n) for n in deps})
        while len(self._built) > 300:
            self._built.popitem(last=False)
        return res

    def users(self, name):
        """Files of the project whose text names this one."""
        out = []
        for n, kind, _ in self.files():
            if n != name and kind in ("assembly", "part", "test") and f'"{os.path.basename(name)}"' in self.text(n):
                out.append(n)
        return out
