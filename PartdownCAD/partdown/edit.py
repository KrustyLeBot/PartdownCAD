# SPDX-License-Identifier: LGPL-2.1-or-later
"""Changes to a file's text. Each touches only the characters it must: comments, layout and formulas stay.

Every function takes a text (or a Document) and returns the new text.
"""
import re

from .errors import PartdownError
from .lang import (Attr, Bin, Call, Document, Guess, Index, Name, Neg, Num, SyntaxProblem, parse_expression, tokenize,
                   walk)
from .units import Q, UnitError, fmt, parse_unit
from partdown.i18n import tr

ORDER = ["material", "color", "mass", "com", "bought", "designation", "made", "or_made", "use", "param", "let"]


def splice(text, span, new):
    return text[:span[0]] + new + text[span[1]:]


def _doc(d):
    return d if isinstance(d, Document) else Document(d)


def check_expression(text):
    """The expression's text, stripped; raise a readable error if it isn't one."""
    text = text.strip()
    if not text:
        raise PartdownError(tr("the value is empty"))
    try:
        parse_expression(text)
    except (SyntaxProblem, UnitError) as e:
        raise PartdownError(tr("'{0}': {1}", text, e)) from None
    return text


def number_text(value, unit, digits=4):
    """'12.5 mm' for a base value and a unit's text."""
    if not unit:
        return fmt(value, 6)
    u = parse_unit(unit)
    v = value / u.v
    if abs(v - round(v, digits)) > 1e-9 * max(1, abs(v)):
        digits = 6
    return fmt(v, digits) + (" " if not unit.startswith("%") else "") + unit


def same_unit(node, src_text, q):
    """Text of a quantity in the unit that this expression already uses."""
    for n in walk(node):
        if isinstance(n, Num) and n.unit and tuple(parse_unit(n.unit).d) == tuple(q.d):
            return number_text(q.v, n.unit)
    return default_text(q)


def default_text(q):
    d = tuple(q.d)
    if d == (0, 0, 0, 0, 0, 0):
        return fmt(q.v, 6)
    if d == (1, 0, 0, 0, 0, 0):
        return number_text(q.v, "mm")
    if d == (0, 0, 0, 0, 0, 1):
        return number_text(q.v, "deg")
    raise PartdownError(tr("give the unit"))


# ---------------------------------------------------------------- statements
def _line_bounds(text, span):
    a = text.rfind("\n", 0, span[0]) + 1
    b = text.find("\n", span[1])
    return a, len(text) if b < 0 else b + 1


def _eol(text):
    return "\r\n" if "\r\n" in text else "\n"


def indent_of(text, pos):
    a = text.rfind("\n", 0, pos) + 1
    return re.match(r"[ \t]*", text[a:]).group()


def _alone(text, span):
    """Is the statement alone on its lines?"""
    a, b = _line_bounds(text, span)
    after = text[span[1]:b].strip()
    return not text[a:span[0]].strip() and (not after or after.startswith("//"))


def insert_after(text, stmt, new, doc=None):
    """Put statement lines after another one, or at the top of the block if there is none."""
    eol = _eol(text)
    if stmt is None:
        doc = doc or Document(text)
        pos = doc.body[0]
        ind = "  "
        for s in doc.stmts:
            ind = indent_of(text, s.span[0]) if _alone(text, s.span) else ind
            break
        block = eol.join(ind + ln if ln else ln for ln in new.split("\n"))
        rest = text[pos:]
        m = re.match(r"[ \t]*(//[^\n]*)?\r?\n", rest)
        if m:
            pos += m.end()
            return text[:pos] + block + eol + text[pos:]
        return text[:pos] + eol + block + eol + rest.lstrip(" \t")
    ind = indent_of(text, stmt.span[0])
    if not _alone(text, stmt.span):
        # several things on that line: open it
        a = text[:stmt.span[1]]
        z = text[stmt.span[1]:].lstrip(" \t")
        ind = ind if ind else "  "
        return a + eol + eol.join(ind + ln for ln in new.split("\n")) + eol + z
    _, b = _line_bounds(text, stmt.span)
    block = eol.join(ind + ln if ln else ln for ln in new.split("\n")) + eol
    if b == len(text) and not text.endswith("\n"):
        block = eol + block
    return text[:b] + block + text[b:]


def append(text, new):
    """At the end of the block."""
    d = Document(text)
    if not d.stmts:
        return insert_after(text, None, new, d)
    return insert_after(text, d.stmts[-1], new, d)


def insert_kind(text, kind, new):
    """A new param, use, … next to its likes, else after the header lines that come before that kind."""
    d = Document(text)
    last = None
    want = ORDER.index(kind) if kind in ORDER else len(ORDER)
    for s in d.stmts:
        if s.kind == kind or (s.kind in ORDER and ORDER.index(s.kind) <= want):
            last = s
        elif s.kind not in ORDER and s.kind != "off":
            break
    return insert_after(text, last, new, d)


def delete(text, stmt):
    """Remove a statement; its line too when it holds nothing else."""
    if _alone(text, stmt.span):
        a, b = _line_bounds(text, stmt.span)
        return text[:a] + text[b:]
    a, b = stmt.span
    while b < len(text) and text[b] in " \t":
        b += 1
    return text[:a] + text[b:]


def suppress(text, stmt):
    """Turn a statement into `//off` lines, which Partdown skips."""
    if not _alone(text, stmt.span):
        raise PartdownError(tr("this line holds several statements: separate them in the text first"))
    body = text[stmt.span[0]:stmt.span[1]]
    lines = body.split("\n")
    ind = indent_of(text, stmt.span[0])
    out = []
    for ln in lines:
        extra = ln[len(ind):] if ln.startswith(ind) else ln.lstrip()
        out.append("//off " + extra if not out else ind + "//off " + extra)
    return splice(text, stmt.span, "\n".join(out))


def _balance(s):
    n = 0
    for t in tokenize(s):
        if t.kind == "op":
            n += {"{": 1, "(": 1, "[": 1, "}": -1, ")": -1, "]": -1}.get(t.text, 0)
    return n


def restore(text, stmt):
    """Bring a suppressed statement back, with the lines that go with it."""
    a, _ = _line_bounds(text, stmt.span)
    lines = text[a:].split("\n")
    out, total = [], 0
    for k, ln in enumerate(lines):
        m = re.match(r"([ \t]*)//off (.*)$", ln, re.S)
        if not m:
            break
        out.append(m.group(1) + m.group(2))
        total += _balance(m.group(2).rstrip("\r"))
        if total <= 0:
            break
    n = len(out)
    return text[:a] + "\n".join(out + lines[n:])


def off_groups(doc):
    """Suppressed statements, the lines of one statement put together: [(first Stmt, text)]."""
    out, total, buf, first = [], 0, [], None
    for s in doc.stmts:
        if s.kind != "off":
            if first:
                out.append((first, "\n".join(buf)))
            first, buf, total = None, [], 0
            continue
        if first is None:
            first = s
        buf.append(s.data["text"])
        total += _balance(s.data["text"])
        if total <= 0:
            out.append((first, "\n".join(buf)))
            first, buf, total = None, [], 0
    if first:
        out.append((first, "\n".join(buf)))
    return out


def move(text, stmt, up=True):
    """Swap a statement with the one above or below."""
    d = Document(text)
    k = next(i for i, s in enumerate(d.stmts) if s.span == stmt.span)
    o = k - 1 if up else k + 1
    if not 0 <= o < len(d.stmts):
        raise PartdownError(tr("this line is already at the end"))
    a, b = sorted((d.stmts[k], d.stmts[o]), key=lambda s: s.span[0])
    if not (_alone(text, a.span) and _alone(text, b.span)):
        raise PartdownError(tr("these lines are not separate in the text"))
    (a0, a1), (b0, b1) = _line_bounds(text, a.span), _line_bounds(text, b.span)
    return text[:a0] + _nl(text[b0:b1]) + text[a1:b0] + _nl(text[a0:a1], b1 == len(text)) + text[b1:]


def _nl(s, last=False):
    return s if s.endswith("\n") or last else s + "\n"


# ---------------------------------------------------------------- values
def set_param(text, name, value):
    """Give a param a new default: a Q, kept in the unit it is written in, or an expression's text."""
    d = _doc(text)
    s = d.find(name, ("param", "let"))
    if s is None:
        raise PartdownError(tr("'{0}' is not a parameter of this file", name))
    new = same_unit(s.expr, d.text, value) if isinstance(value, Q) else check_expression(value)
    return splice(d.text, s.expr.span, new)


def add_param(text, name, value, low=None, high=None, label=""):
    check_name(_doc(text), name)
    ln = f"param {name} = {check_expression(value)}"
    if low and high:
        ln += f" in {range_text(low, high)}"
    if label:
        ln += ' "' + label.replace("\\", "\\\\").replace('"', "'") + '"'
    return insert_kind(text if isinstance(text, str) else text.text, "param", ln)


def range_text(low, high):
    low, high = check_expression(low), check_expression(high)
    a, b = parse_expression(low), parse_expression(high)
    if isinstance(a, Num) and isinstance(b, Num) and a.unit == b.unit and a.unit:
        return f"{low[:-len(a.unit)].strip()}..{high}"
    return f"{low}..{high}"


def set_expr(text, node, new):
    return splice(text, node.span, check_expression(new))


def set_kwarg(text, call, key, value):
    """Set, add or (with None) take away `key: value` in a call."""
    if key in call.kwargs:
        node = call.kwargs[key]
        if value is not None:
            return splice(text, node.span, check_expression(value))
        a = node.span[0]
        a = text.rfind(key, call.span[0], a)
        b = node.span[1]
        before = text[:a].rstrip()
        if before.endswith(","):
            return before[:-1] + text[b:]
        rest = text[b:]
        m = re.match(r"\s*,\s*", rest)
        return text[:a] + (rest[m.end():] if m else rest)
    if value is None:
        return text
    end = call.span[1] - 1
    if text[end] != ")":
        raise PartdownError(tr("call not recognised"))
    has = bool(call.args or call.kwargs)
    body = text[:end].rstrip()
    sep = "" if not has or body.endswith(",") else ", "
    if body.endswith(","):
        sep = " "
    return body + sep + f"{key}: {check_expression(value)}" + text[end:]


def add_to_sketch(text, sketch, new):
    """A new line at the end of a sketch's block."""
    eol = _eol(text)
    ind = indent_of(text, sketch.span[0])
    a, b = sketch.data["body"]
    inner = text[a:b]
    if sketch.items:
        last = sketch.items[-1]
        if "\n" in inner:
            li = indent_of(text, last.span[0]) if _alone(text, last.span) else ind + "  "
            _, e = _line_bounds(text, last.span)
            if e <= b:
                return text[:e] + eol.join(li + ln for ln in new.split("\n")) + eol + text[e:]
    li = ind + "  "
    lines = [ln.strip() for ln in inner.strip().split("\n")] if inner.strip() else []
    lines += new.split("\n")
    return text[:a] + eol + eol.join(li + ln for ln in lines) + eol + ind + text[b:]


# ---------------------------------------------------------------- names
def check_name(doc, name):
    if not re.fullmatch(r"[^\W\d]\w*", name):
        raise PartdownError(tr("'{0}': a name starts with a letter and has no space or hyphen", name))
    if name in used_names(doc):
        raise PartdownError(tr("the name '{0}' is already taken in this file", name))


def used_names(doc):
    out = set(doc.names())
    for s in doc.stmts:
        for i in s.items:
            if i.name:
                out.add(i.name)
    for t in tokenize(doc.text):
        if t.kind == "id":
            out.add(t.text)
    return out


def free_name(doc, base):
    names = used_names(doc)
    if base not in names:
        return base
    k = 2
    while f"{base}_{k}" in names:
        k += 1
    return f"{base}_{k}"


def _nodes(stmt):
    for v in stmt.data.values():
        if hasattr(v, "span"):
            yield from walk(v)
        elif isinstance(v, (list, tuple)):
            for x in v:
                if hasattr(x, "span"):
                    yield from walk(x)
        elif isinstance(v, dict):
            for x in v.values():
                if hasattr(x, "span"):
                    yield from walk(x)
    for i in stmt.items:
        yield from _nodes(i)


def reads(stmt):
    """Names that a statement uses."""
    return {n.id for n in _nodes(stmt) if isinstance(n, Name)}


def dependents(doc, stmt):
    """Statements below that need this one, directly or through others."""
    gone = {stmt.name} if stmt.name else set()
    out = []
    for s in doc.stmts:
        if s.span[0] <= stmt.span[0] or s.kind in ("off", "bad"):
            continue
        if gone & reads(s):
            out.append(s)
            if s.name:
                gone.add(s.name)
    return out


def rename(text, old, new, attr_of=None):
    """Rename a statement, and all its uses in this file.

    With ``attr_of``, rename instead ``x.old`` where x is one of these names, for the other files.
    """
    d = Document(text)
    toks = [t for t in tokenize(text) if t.kind != "nl" and t.kind != "comment"]
    spots = []
    if attr_of is None:
        check_name(d, new)
        for k, t in enumerate(toks):
            if t.kind != "id" or t.text != old:
                continue
            before = toks[k - 1].text if k else ""
            after = toks[k + 1].text if k + 1 < len(toks) else ""
            if before == "." or (after == ":" and before in ("(", ",") and not _in_list(toks, k)):
                continue
            spots.append(t)
    else:
        for k, t in enumerate(toks):
            if t.kind == "id" and t.text == old and k >= 2 and toks[k - 1].text == ".":
                j = k - 2
                if toks[j].text == "]":
                    while j > 0 and toks[j].text != "[":
                        j -= 1
                    j -= 1
                if toks[j].text in attr_of:
                    spots.append(t)
    for t in reversed(spots):
        text = splice(text, (t.start, t.end), new)
    if attr_of is None:
        text = re.sub(r"\{" + re.escape(old) + r"([:}])", lambda m: "{" + new + m.group(1), text)
        # suspended lines must still work once they are back
        text = re.sub(r"(?m)^(\s*//off )(.*)$", lambda m: m.group(1) + re.sub(r"(?<![\w.])" + re.escape(old) + r"(?!\w|\s*:)", new, m.group(2)),
                      text)
    return text


def _in_list(toks, k):
    depth = 0
    for t in reversed(toks[:k]):
        if t.text in (")", "]", "}"):
            depth += 1
        elif t.text in ("(", "[", "{"):
            if depth == 0:
                return t.text == "["
            depth -= 1
    return False


def validate(old, new):
    """Refuse a change that breaks the file's syntax. Return the new Document."""
    a, b = _doc(old), Document(new)
    if b.error and not a.error:
        raise PartdownError(b.error)
    bad = {s.data.get("text", s.error) for s in a.stmts if s.kind == "bad"}
    for s in b.stmts:
        if s.kind == "bad" and s.data.get("text", s.error) not in bad and \
                len([x for x in b.stmts if x.kind == "bad"]) > len([x for x in a.stmts if x.kind == "bad"]):
            raise PartdownError(tr("line {0}: {1}", s.line, s.error))
    return b


# ---------------------------------------------------------------- numbers under the pointer
def literal(node):
    """(Num, sign) when an expression is only a number, else None."""
    if isinstance(node, Num):
        return node, 1
    if isinstance(node, (Neg, Guess)) and isinstance(node.a, Num):
        return node.a, -1 if isinstance(node, Neg) else 1
    return None


def move_value(text, node, value, dims_unit="mm"):
    """Give an expression a new value while keeping its formula: `width / 2` becomes `width / 2 + 3 mm`.

    A plain number is simply replaced. ``value`` is in base units, with the value it has now.
    """
    new, now = value
    src = text[node.span[0]:node.span[1]]
    lit = literal(node)
    if lit is not None or not _has_names(node):
        unit = dims_unit
        for n in walk(node):
            if isinstance(n, Num) and n.unit:
                unit = n.unit
        return splice(text, node.span, "0" if abs(new) < 1e-9 and dims_unit == "mm" else number_text(round(new, 6), unit))
    delta = new - now
    if abs(delta) < 1e-9:
        return text
    if isinstance(node, Bin) and node.op in "+-":
        tail = literal(node.b)
        if tail and tail[1] > 0:
            k = 1 if node.op == "+" else -1
            v = tail[0].q.v * k + delta
            head = text[node.a.span[0]:node.a.span[1]]
            if abs(v) < 1e-9:
                return splice(text, node.span, head)
            unit = tail[0].unit or dims_unit
            return splice(text, node.span, f"{head} {'+' if v > 0 else '-'} {number_text(abs(v), unit)}")
    simple = isinstance(node, (Name, Num, Attr, Index, Call)) or (isinstance(node, Bin) and node.op in "+-*/&")
    if not simple:
        src = f"({src})"
    return splice(text, node.span, f"{src} {'+' if delta > 0 else '-'} {number_text(abs(delta), dims_unit)}")


def _has_names(node):
    return any(isinstance(n, Name) for n in walk(node))


def point_text(x, y, digits=3):
    return f"[{_mm(x, digits)}, {_mm(y, digits)}]"


def _mm(v, digits=3):
    s = fmt(round(v, digits), digits)
    return "0" if s == "0" else s + " mm"


def placement_text(pl):
    """place(...) for a FreeCAD placement."""
    z = pl.Rotation.multVec(type(pl.Base)(0, 0, 1))
    x = pl.Rotation.multVec(type(pl.Base)(1, 0, 0))

    def vec(v):
        return "[" + ", ".join(fmt(round(c, 6), 6) for c in v) + "]"
    s = f"place(origin: [{', '.join(_mm(c, 4) for c in pl.Base)}], z: {vec(z)}"
    if (x - type(pl.Base)(1, 0, 0)).Length > 1e-9:
        s += f", x: {vec(x)}"
    return s + ")"
