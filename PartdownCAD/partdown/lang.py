# SPDX-License-Identifier: LGPL-2.1-or-later
"""Partdown 3 reader.

The source text stays the only truth: every node and statement keeps its span, so an edit replaces a
few characters and leaves comments, layout and unknown lines untouched.
"""
import re
from dataclasses import dataclass, field

from .units import Q, UNIT_RE, UnitError, parse_unit, quantity
from partdown.i18n import tr


class SyntaxProblem(Exception):
    def __init__(self, message, pos):
        super().__init__(message)
        self.message = message
        self.pos = pos


# ---------------------------------------------------------------- expression nodes
@dataclass
class Node:
    span: tuple = field(default=(0, 0), kw_only=True)


@dataclass
class Num(Node):
    q: Q
    unit: str = ""


@dataclass
class Str(Node):
    value: str


@dataclass
class Name(Node):
    id: str


@dataclass
class Attr(Node):
    obj: Node
    id: str


@dataclass
class Index(Node):
    obj: Node
    index: Node


class Kwargs(dict):
    """Remembers which keys were looked at, so that the others can be reported."""

    def __init__(self, *a):
        super().__init__(*a)
        self.read = set()

    def __getitem__(self, k):
        self.read.add(k)
        return super().__getitem__(k)

    def __contains__(self, k):
        self.read.add(k)
        return super().__contains__(k)

    def get(self, k, default=None):
        self.read.add(k)
        return super().get(k, default)

    def items(self):
        self.read.update(self.keys())
        return super().items()


@dataclass
class Call(Node):
    func: Node
    args: list
    kwargs: dict

    @property
    def name(self):
        f = self.func
        return f.id if isinstance(f, (Name, Attr)) else ""


@dataclass
class ListLit(Node):
    items: list


@dataclass
class MapLit(Node):
    pairs: list  # (key node or None, value node)


@dataclass
class Bin(Node):
    op: str
    a: Node
    b: Node


@dataclass
class Neg(Node):
    a: Node


@dataclass
class Guess(Node):
    a: Node


@dataclass
class Range(Node):
    a: Node
    b: Node


# ---------------------------------------------------------------- statements
@dataclass
class Stmt:
    kind: str
    name: str = ""
    data: dict = field(default_factory=dict)
    span: tuple = (0, 0)       # statement text without its comment or line end
    line: int = 0              # 1-based
    error: str = ""
    comments: list = field(default_factory=list)  # comment lines just above
    items: list = field(default_factory=list)     # statements of a sketch

    @property
    def expr(self):
        return self.data.get("expr")


@dataclass
class Token:
    kind: str
    text: str
    start: int
    end: int
    value: object = None


_NUM = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
_FRACTION = re.compile(r"(\d+)/(\d+)(?= ?[A-Za-z])")
_IDENT = re.compile(r"[^\W\d]\w*")
_OPS = ("..", "<=", ">=", "==", "!=", "{", "}", "(", ")", "[", "]", ",", ":", "=", "+", "-", "*", "/", ".", "<", ">",
        "&", "~")
_NOT_UNITS = {"in", "on", "at", "then", "as", "or"}


def tokenize(src, start=0, end=None):
    """Yield tokens; newlines and comments are tokens too. Raise SyntaxProblem on a character out of the language."""
    pos = start
    end = len(src) if end is None else end
    out = []
    while pos < end:
        ch = src[pos]
        if ch in " \t\r\ufeff":
            pos += 1
            continue
        if ch == "\n":
            out.append(Token("nl", "\n", pos, pos + 1))
            pos += 1
            continue
        if src.startswith("//", pos):
            stop = src.find("\n", pos, end)
            stop = end if stop < 0 else stop
            out.append(Token("comment", src[pos:stop].rstrip("\r"), pos, stop))
            pos = stop
            continue
        if ch == '"':
            stop = pos + 1
            buf = []
            while stop < end and src[stop] not in '"\n':
                if src[stop] == "\\" and stop + 1 < end and src[stop + 1] != "\n":
                    stop += 1
                    buf.append({"n": "\n", "t": "\t"}.get(src[stop], src[stop]))
                else:
                    buf.append(src[stop])
                stop += 1
            if stop >= end or src[stop] == "\n":
                out.append(Token("bad", tr("unclosed quote"), pos, stop))
                pos = stop
                continue
            out.append(Token("str", src[pos:stop + 1], pos, stop + 1, "".join(buf)))
            pos = stop + 1
            continue
        if ch.isdigit():
            m = _FRACTION.match(src, pos, end)
            if m and _unit_at(src, m.end(), end):
                value = int(m.group(1)) / (int(m.group(2)) or 1)
            else:
                m = _NUM.match(src, pos, end)
                value = float(m.group())
            stop = m.end()
            unit = _unit_at(src, stop, end)
            if unit:
                out.append(Token("num", src[pos:unit[1]], pos, unit[1], (quantity(value, unit[0]), unit[0])))
                pos = unit[1]
            else:
                out.append(Token("num", src[pos:stop], pos, stop, (Q(value), "")))
                pos = stop
            continue
        m = _IDENT.match(src, pos, end)
        if m:
            out.append(Token("id", m.group(), pos, m.end()))
            pos = m.end()
            continue
        for op in _OPS:
            if src.startswith(op, pos):
                out.append(Token("op", op, pos, pos + len(op)))
                pos += len(op)
                break
        else:
            out.append(Token("bad", tr("unexpected character '{0}'", ch), pos, pos + 1))
            pos += 1
    out.append(Token("eof", "", end, end))
    return out


def _unit_at(src, pos, end):
    """A unit right after a number, with at most spaces between. Return (text, end) or None."""
    p = pos
    while p < end and src[p] in " \t":
        p += 1
    m = UNIT_RE.match(src, p, end)
    if not m:
        return None
    text = m.group()
    first = re.match(r"[^\W\d]+", text)
    if first and first.group() in _NOT_UNITS:
        return None
    while text:
        stop = p + len(text)
        # "10 mm-x" or a call is no unit
        if parse_unit(text) is not None and not (stop < end and (src[stop].isalnum() or src[stop] in "_(")):
            return text, stop
        cut = max(text.rfind(c) for c in "/·-")
        if cut <= 0:
            return None
        text = text[:cut]
    return None


class Parser:
    def __init__(self, src):
        self.src = src
        self.toks = tokenize(src)
        self.i = 0
        self.depth = 0
        self.line_starts = [0] + [m.end() for m in re.finditer("\n", src)]

    # -- token helpers
    def line_of(self, pos):
        import bisect
        return bisect.bisect_right(self.line_starts, pos)

    def _skip(self):
        while True:
            t = self.toks[self.i]
            if t.kind == "comment" or (t.kind == "nl" and self.depth > 0):
                self.i += 1
            else:
                return t

    def peek(self):
        return self._skip()

    def next(self):
        t = self._skip()
        if t.kind == "bad":
            raise SyntaxProblem(t.text, t.start)
        if t.kind != "eof":
            self.i += 1
        return t

    def at(self, text):
        t = self.peek()
        return t.kind in ("op", "id") and t.text == text

    def accept(self, text):
        if self.at(text):
            return self.next()
        return None

    def expect(self, text):
        t = self.peek()
        if t.kind in ("op", "id") and t.text == text:
            return self.next()
        raise SyntaxProblem(tr("'{0}' expected", text) + (tr(", found '{0}'", t.text) if t.text.strip() else ""), t.start)

    def ident(self):
        t = self.next()
        if t.kind != "id":
            raise SyntaxProblem(tr("name expected"), t.start)
        return t

    def prev_end(self):
        j = self.i - 1
        while j >= 0 and self.toks[j].kind in ("nl", "comment"):
            j -= 1
        return self.toks[j].end if j >= 0 else 0

    # -- expressions
    def expression(self):
        a = self.additive()
        t = self.peek()
        if t.kind == "op" and t.text in ("<", ">", "<=", ">=", "==", "!="):
            self.next()
            b = self.additive()
            return Bin(t.text, a, b, span=(a.span[0], b.span[1]))
        return a

    def additive(self):
        a = self.term()
        while True:
            t = self.peek()
            if t.kind == "op" and t.text in ("+", "-", "&"):
                self.next()
                b = self.term()
                a = Bin(t.text, a, b, span=(a.span[0], b.span[1]))
            else:
                break
        if self.at(".."):
            self.next()
            b = self.additive()
            a = Range(a, b, span=(a.span[0], b.span[1]))
        return a

    def term(self):
        a = self.unary()
        while True:
            t = self.peek()
            if t.kind == "op" and t.text in ("*", "/"):
                self.next()
                b = self.unary()
                a = Bin(t.text, a, b, span=(a.span[0], b.span[1]))
            else:
                return a

    def unary(self):
        t = self.peek()
        if t.kind == "op" and t.text in ("-", "+", "~"):
            self.next()
            a = self.unary()
            if t.text == "+":
                return a
            return (Neg if t.text == "-" else Guess)(a, span=(t.start, a.span[1]))
        return self.postfix()

    def postfix(self):
        a = self.primary()
        while True:
            t = self.peek()
            if t.kind != "op":
                return a
            if t.text == ".":
                self.next()
                n = self.ident()
                a = Attr(a, n.text, span=(a.span[0], n.end))
            elif t.text == "[" and not isinstance(a, (Num, Str)):
                self.next()
                self.depth += 1
                idx = self.expression()
                end = self.expect("]").end
                self.depth -= 1
                a = Index(a, idx, span=(a.span[0], end))
            elif t.text == "(" and isinstance(a, (Name, Attr)):
                a = self.call(a)
            else:
                return a

    def call(self, func):
        self.expect("(")
        self.depth += 1
        args, kwargs = [], {}
        while not self.at(")"):
            t = self.peek()
            if t.kind == "id" and self._colon_after():
                key = self.next().text
                self.expect(":")
                if key in kwargs:
                    raise SyntaxProblem(tr("'{0}:' is given twice", key), t.start)
                kwargs[key] = self.expression()
            else:
                args.append(self.expression())
            if not self.accept(","):
                break
        end = self.expect(")").end
        self.depth -= 1
        return Call(func, args, Kwargs(kwargs), span=(func.span[0], end))

    def _colon_after(self):
        j = self.i + 1
        while self.toks[j].kind in ("nl", "comment"):
            j += 1
        return self.toks[j].kind == "op" and self.toks[j].text == ":"

    def primary(self):
        t = self.next()
        if t.kind == "num":
            return Num(t.value[0], t.value[1], span=(t.start, t.end))
        if t.kind == "str":
            return Str(t.value, span=(t.start, t.end))
        if t.kind == "id":
            return Name(t.text, span=(t.start, t.end))
        if t.kind == "op" and t.text == "(":
            self.depth += 1
            e = self.expression()
            end = self.expect(")").end
            self.depth -= 1
            e.span = (t.start, end)
            return e
        if t.kind == "op" and t.text == "[":
            self.depth += 1
            items, pairs, is_map = [], [], False
            while not self.at("]"):
                e = self.expression()
                if self.accept(":"):
                    is_map = True
                    pairs.append((e, self.expression()))
                else:
                    items.append(e)
                    pairs.append((None, e))
                if not self.accept(","):
                    break
            end = self.expect("]").end
            self.depth -= 1
            return MapLit(pairs, span=(t.start, end)) if is_map else ListLit(items, span=(t.start, end))
        raise SyntaxProblem(tr("expression expected, found '{0}'", t.text.strip() or tr("end of line")), t.start)

    # -- statements
    def statements(self, inside_sketch=False):
        """Statements until the closing brace. A wrong line becomes a 'bad' statement."""
        out, comments = [], []
        while True:
            t = self.toks[self.i]
            if t.kind == "nl":
                # a blank line cuts a comment from what follows
                if self.i > 0 and self.toks[self.i - 1].kind == "nl":
                    comments = []
                self.i += 1
                continue
            if t.kind == "comment":
                off = re.match(r"//off (.*)", t.text)
                if off:
                    out.append(Stmt("off", data={"text": off.group(1)}, span=(t.start, t.end),
                                    line=self.line_of(t.start), comments=comments))
                    comments = []
                else:
                    first = self.i == 0 or self.toks[self.i - 1].kind == "nl"
                    if first:
                        comments = comments + [t.text]
                self.i += 1
                continue
            if t.kind == "eof" or (t.kind == "op" and t.text == "}"):
                return out
            start_i, start = self.i, t.start
            self.depth = 0
            try:
                s = self.sketch_item() if inside_sketch else self.statement()
                tail = self.toks[self.i]
                if tail.kind not in ("nl", "comment", "eof") and not (tail.kind == "op" and tail.text == "}") \
                        and not inside_sketch:
                    raise SyntaxProblem(tr("'{0}' is one too many", tail.text), tail.start)
                s.span = (start, self.prev_end())
            except (SyntaxProblem, UnitError) as e:
                self.i = start_i
                self._skip_line()
                m = re.match(r"(?:sketch|let|param|frame|joint|use|close)?\s*(\w+)", self.src[start:self.prev_end()])
                s = Stmt("bad", name=m.group(1) if m else "", error=str(e), span=(start, self.prev_end()))
            s.line = self.line_of(start)
            s.comments = comments
            comments = []
            out.append(s)

    def _skip_line(self):
        level = 0
        while True:
            t = self.toks[self.i]
            if t.kind == "eof":
                return
            if t.kind == "op":
                if t.text in "([{":
                    level += 1
                elif t.text in ")]}":
                    if level == 0 and t.text == "}":
                        return
                    level = max(0, level - 1)
            # an unclosed bracket must not swallow the file: a new line that starts a statement ends it
            if t.kind == "nl" and (level == 0 or self._starts_statement(self.i + 1)):
                return
            self.i += 1

    def _starts_statement(self, j):
        while self.toks[j].kind == "nl":
            j += 1
        a, b = self.toks[j], self.toks[min(j + 1, len(self.toks) - 1)]
        return a.kind == "id" and ((b.kind == "op" and b.text == "=") or
                                   (b.kind == "id" and a.text in _KEYWORDS))

    def sketch_item(self):
        t = self.ident()
        if t.text == "keep":
            return Stmt("keep", data={"expr": self.expression()})
        self.expect("=")
        return Stmt("shape", name=t.text, data={"expr": self.expression()})

    def statement(self):
        t = self.ident()
        w = t.text
        nxt = self.peek()
        assign = nxt.kind == "op" and nxt.text == "="
        method = None if assign else getattr(self, "st_" + w, None)
        if method and w in _KEYWORDS:
            return method(t)
        self.expect("=")
        e = self.expression()
        if not isinstance(e, Call):
            raise SyntaxProblem(tr("a function is expected; for a number or a point, write 'let'"), e.span[0])
        return Stmt("feature", name=w, data={"expr": e})

    def st_param(self, _):
        name = self.ident().text
        data = {}
        if self.accept(":"):
            data["type"] = self.ident().text
        self.expect("=")
        data["expr"] = self.expression()
        if self.accept("in"):
            data["range"] = self.expression()
        if self.peek().kind == "str":
            data["label"] = self.next().value
        return Stmt("param", name=name, data=data)

    def _named(self, kind):
        name = self.ident().text
        self.expect("=")
        return Stmt(kind, name=name, data={"expr": self.expression()})

    def st_let(self, _):
        return self._named("let")

    def st_frame(self, _):
        return self._named("frame")

    def st_use(self, _):
        return self._named("use")

    def st_joint(self, _):
        return self._named("joint")

    def st_close(self, _):
        return self._named("close")

    def st_pose(self, _):
        return self._named("pose")

    def st_fit(self, _):
        return self._named("fit")

    def st_physics(self, _):
        return self._named("physics")

    def st_arm(self, _):
        return self._named("arm")

    def st_datum(self, _):
        return self._named("datum")

    def st_tolerance(self, _):
        return self._named("tolerance")

    def st_check(self, _):
        return Stmt("check", data={"expr": self.expression()})

    def st_sketch(self, _):
        name = self.ident().text
        self.expect("on")
        data = {"on": self.expression()}
        if self.accept("at"):
            data["at"] = self.expression()
        opening = self.expect("{")
        saved, self.depth = self.depth, 0
        items = self.statements(inside_sketch=True)
        closing = self.expect("}")
        self.depth = saved
        data["body"] = (opening.end, closing.start)
        s = Stmt("sketch", name=name, data=data)
        s.items = items
        return s

    def _options(self):
        kw = {}
        if self.at("("):
            c = self.call(Name("", span=(self.peek().start,) * 2))
            kw = c.kwargs
        return kw

    def st_material(self, _):
        t = self.next()
        if t.kind != "str":
            raise SyntaxProblem(tr("material name in quotes expected"), t.start)
        return Stmt("material", data={"name": t.value, "name_span": (t.start, t.end), "props": self._options()})

    def st_color(self, _):
        data = {}
        if self.peek().kind != "str":
            data["faces"] = self.expression()
        t = self.next()
        if t.kind != "str":
            raise SyntaxProblem(tr("color in quotes expected"), t.start)
        data["color"] = t.value
        data["color_span"] = (t.start, t.end)
        return Stmt("color", data=data)

    def st_mass(self, _):
        return Stmt("mass", data={"expr": self.expression()})

    def st_com(self, _):
        return Stmt("com", data={"expr": self.expression()})

    def st_bought(self, _):
        return Stmt("bought")

    def st_designation(self, _):
        t = self.next()
        if t.kind != "str":
            raise SyntaxProblem(tr("text in quotes expected"), t.start)
        return Stmt("designation", data={"text": t.value, "text_span": (t.start, t.end)})

    def _operations(self):
        self.expect("by")
        ops = []
        while True:
            t = self.next()
            if t.kind not in ("id", "str"):
                raise SyntaxProblem(tr("operation expected"), t.start)
            ops.append((t.value if t.kind == "str" else t.text, self._options()))
            if not self.accept("then"):
                break
        data = {"ops": ops}
        if self.accept("as"):
            data["label"] = self.next().value
        return data

    def st_made(self, _):
        return Stmt("made", data=self._operations())

    def st_or(self, _):
        self.expect("made")
        data = self._operations()
        while self.accept(","):
            word = self.ident().text
            t = self.next()
            if t.kind != "str":
                raise SyntaxProblem(tr("text in quotes expected"), t.start)
            data[word] = t.value
            if word == "material":
                data["props"] = self._options()
        return Stmt("or_made", data=data)


_KEYWORDS = {"param", "let", "frame", "use", "joint", "close", "pose", "fit", "physics", "arm", "datum", "tolerance",
             "check", "sketch", "material", "color", "mass", "com", "bought", "designation", "made", "or"}


class Document:
    """One .part or .asm file."""

    def __init__(self, text):
        self.text = text
        self.version = None
        self.kind = ""
        self.title = ""
        self.title_span = (0, 0)
        self.stmts = []
        self.body = (0, 0)
        self.error = ""
        self._parse()

    def _parse(self):
        p = Parser(self.text)
        p.depth = 1
        try:
            p.expect("partdown")
            t = p.next()
            self.version = int(t.value[0].v) if t.kind == "num" else None
            if self.version != 3:
                self.error = tr("Partdown version not supported: {0}", t.text)
            t = p.ident()
            if t.text not in ("part", "assembly"):
                raise SyntaxProblem(tr("'part' or 'assembly' expected"), t.start)
            self.kind = t.text
            t = p.next()
            if t.kind != "str":
                raise SyntaxProblem(tr("title in quotes expected"), t.start)
            self.title, self.title_span = t.value, (t.start, t.end)
            opening = p.expect("{")
            p.depth = 0
            self.stmts = p.statements()
            closing = p.toks[p.i]
            self.body = (opening.end, closing.start)
            if closing.kind == "eof":
                self.error = self.error or tr("closing brace missing at the end of the file")
            else:
                p.i += 1
                p.depth = 1
                rest = p.peek()
                if rest.kind != "eof":
                    self.error = self.error or tr("line {0}: text after the end of the block", p.line_of(rest.start))
        except (SyntaxProblem, UnitError) as e:
            pos = getattr(e, "pos", 0)
            self.error = tr("line {0}: {1}", p.line_of(pos), e)

    def find(self, name, kinds=None):
        for s in self.stmts:
            if s.name == name and s.kind not in ("bad", "off") and (kinds is None or s.kind in kinds):
                return s
        return None

    def src(self, node):
        return self.text[node.span[0]:node.span[1]]

    def names(self):
        out = set()
        for s in self.stmts:
            if s.name:
                out.add(s.name)
        return out


def parse_expression(text):
    p = Parser(text)
    p.depth = 1
    e = p.expression()
    t = p.peek()
    if t.kind != "eof":
        raise SyntaxProblem(tr("'{0}' is one too many", t.text), t.start)
    return e


def walk(node):
    """All expression nodes under a node."""
    if node is None:
        return
    yield node
    kids = []
    if isinstance(node, Attr):
        kids = [node.obj]
    elif isinstance(node, Index):
        kids = [node.obj, node.index]
    elif isinstance(node, Call):
        kids = [node.func] + node.args + list(node.kwargs.values())
    elif isinstance(node, ListLit):
        kids = node.items
    elif isinstance(node, MapLit):
        kids = [n for k, v in node.pairs for n in (k, v) if n is not None]
    elif isinstance(node, (Bin, Range)):
        kids = [node.a, node.b]
    elif isinstance(node, (Neg, Guess)):
        kids = [node.a]
    for k in kids:
        yield from walk(k)
