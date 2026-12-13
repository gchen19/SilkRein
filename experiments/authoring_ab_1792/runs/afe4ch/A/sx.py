"""Tiny S-expression reader/writer for KiCad files (stdlib only)."""
import re


class Q(str):
    """A quoted string atom."""


_tok = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)


def parse(text):
    pos = 0
    stack = [[]]
    n = len(text)
    while pos < n:
        m = _tok.match(text, pos)
        if not m:
            if text[pos:].strip() == "":
                break
            raise ValueError("parse error at %d: %r" % (pos, text[pos:pos + 40]))
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            e = stack.pop()
            stack[-1].append(e)
        elif m.group(3) is not None:
            stack[-1].append(Q(m.group(3).replace('\\"', '"').replace('\\\\', '\\')))
        elif m.group(4) is not None:
            stack[-1].append(m.group(4))
    return stack[0][0]


def fmt_atom(a):
    if isinstance(a, Q):
        return '"' + a.replace('\\', '\\\\').replace('"', '\\"') + '"'
    if isinstance(a, float):
        s = ("%.6f" % a).rstrip('0').rstrip('.')
        if s in ("-0", ""):
            s = "0"
        return s
    if isinstance(a, bool):
        return "yes" if a else "no"
    return str(a)


def dump(e, ind=0):
    if not isinstance(e, list):
        return fmt_atom(e)
    # short lists on one line
    if all(not isinstance(x, list) for x in e):
        return "(" + " ".join(fmt_atom(x) for x in e) + ")"
    if e and e[0] in ("pts",) :
        return "(" + " ".join(dump(x) for x in e) + ")"
    out = "(" + " ".join(fmt_atom(x) for x in _head(e))
    for x in e[len(_head(e)):]:
        out += "\n" + "\t" * (ind + 1) + dump(x, ind + 1)
    out += "\n" + "\t" * ind + ")"
    return out


def _head(e):
    h = []
    for x in e:
        if isinstance(x, list):
            break
        h.append(x)
    return h


def find(e, key):
    for x in e:
        if isinstance(x, list) and x and x[0] == key:
            return x
    return None


def findall(e, key):
    return [x for x in e if isinstance(x, list) and x and x[0] == key]
