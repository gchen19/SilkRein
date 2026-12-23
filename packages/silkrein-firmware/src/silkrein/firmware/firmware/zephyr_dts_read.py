"""SR-2675 — a reader for the devicetree SOURCE a board is built on: the SoC
``.dtsi`` chain in a Zephyr workspace, and the skeleton's own files.

What SR-2675 needs from it is small and exact: for a node LABEL (``&i2c1``,
``&rcc``), the ``compatible`` that picks its binding, the properties that are
already set somewhere in the chain, and the final ``status``. So this is not
a devicetree compiler. It follows ``#include`` of ``.dts`` / ``.dtsi`` files
(a C header is skipped: it defines macros, not nodes), strips comments, and
reads nodes and properties by brace depth. A ``&label { … }`` block merges
into the node that label names, later files over earlier ones, as dtc does;
``/delete-property/`` removes. Values are kept as source text — macros are
not expanded, because nothing here needs a value, only whether it is set.

What it does NOT do, and so cannot report: ``#if`` branches (both arms are
read), ``/delete-node/``, and nodes reached only by path (``&{/soc/…}``).
None of these appears in the SoC files the skeleton includes; were one to,
a property would be reported set or unset wrongly — the build itself
(``west build``) stays the verdict.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["DtNode", "read_tree", "strings"]

_PP = re.compile(r"^[ \t]*#[ \t]*(include|define|undef|if|ifdef|ifndef|elif|else|endif|"
                 r"pragma|error|warning)\b(.*)$", re.MULTILINE)
_INCLUDE = re.compile(r'\s*[<"]([^>"]+)[>"]')
_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[{};]|[^"{};]+')
_HEADER = re.compile(r"^((?:[A-Za-z_][\w]*\s*:\s*)*)(\S+)$")


@dataclass
class DtNode:
    """One devicetree node: its name, labels, properties (``{name: source
    text}``, ``""`` for a boolean), children by name, and the files that
    touched it."""
    name: str
    labels: list[str] = field(default_factory=list)
    props: dict[str, str] = field(default_factory=dict)
    children: dict[str, DtNode] = field(default_factory=dict)
    files: list[str] = field(default_factory=list)

    @property
    def compatible(self) -> list[str]:
        return strings(self.props.get("compatible", ""))

    @property
    def status(self) -> str:
        """``okay`` | ``disabled`` | …; a node with no status is okay."""
        got = strings(self.props.get("status", ""))
        return got[0] if got else "okay"


def strings(value: str) -> list[str]:
    """``'"a", "b"'`` → ``['a', 'b']``."""
    return re.findall(r'"((?:\\.|[^"\\])*)"', value or "")


def _strip_comments(text: str) -> str:
    out, i = [], 0
    for m in re.finditer(r'"(?:\\.|[^"\\\n])*"|/\*.*?\*/|//[^\n]*', text, re.DOTALL):
        out.append(text[i:m.start()])
        tok = m.group(0)
        out.append(tok if tok.startswith('"') else "\n" * tok.count("\n") or " ")
        i = m.end()
    out.append(text[i:])
    return "".join(out)


class _Reader:
    def __init__(self, include_dirs: list[Path], overlay: dict[str, str]):
        self.dirs = include_dirs
        self.overlay = overlay          # file name -> text, for files not on disk
        self.labels: dict[str, DtNode] = {}
        self.root = DtNode("/")
        self.read: list[str] = []
        self.missing: list[str] = []
        self._stack: list[DtNode | None] = []
        self._buf = ""

    def _resolve(self, name: str, here: Path | None) -> tuple[str, str | None]:
        if name in self.overlay:
            return name, self.overlay[name]
        cands = ([here / name] if here is not None else []) + [d / name for d in self.dirs]
        for p in cands:
            if p.is_file():
                return str(p), p.read_text(encoding="utf-8", errors="replace")
        return name, None

    def file(self, name: str, here: Path | None = None) -> None:
        key, text = self._resolve(name, here)
        if text is None:
            self.missing.append(name)
            return
        if key in self.read:
            return
        self.read.append(key)
        folder = Path(key).parent if key not in self.overlay else here
        body = _strip_comments(text)
        pos = 0
        for m in _PP.finditer(body):
            self._statements(body[pos:m.start()], key)
            pos = m.end()
            if m.group(1) == "include":
                inc = _INCLUDE.match(m.group(2))
                if inc and inc.group(1).endswith((".dtsi", ".dts")):
                    self.file(inc.group(1), folder)
        self._statements(body[pos:], key)

    # -- statements ------------------------------------------------------
    def _statements(self, text: str, src: str) -> None:
        for tok in _TOKEN.findall(text):
            if tok == "{":
                self._open(self._buf.strip(), src)
                self._buf = ""
            elif tok == "}":
                if self._stack:
                    self._stack.pop()
                self._buf = ""
            elif tok == ";":
                self._prop(self._buf.strip())
                self._buf = ""
            else:
                self._buf += tok

    def _open(self, header: str, src: str) -> None:
        parent = self._stack[-1] if self._stack else None
        header = re.sub(r"^/omit-if-no-ref/\s*", "", header)
        node: DtNode | None
        if header == "/":
            node = self.root
        elif header.startswith("&"):
            label = header[1:].strip()
            node = self.labels.get(label)
            if node is None:        # a reference to a label defined later / elsewhere
                node = self.labels.setdefault(label, DtNode(f"&{label}", [label]))
        else:
            m = _HEADER.match(header)
            if m is None or parent is None:
                node = None
            else:
                labels = re.findall(r"([A-Za-z_]\w*)\s*:", m.group(1))
                name = m.group(2)
                node = parent.children.get(name)
                if node is None:
                    node = next((self.labels[x] for x in labels if x in self.labels), None)
                    node = node or DtNode(name)
                    node.name = name
                    parent.children[name] = node
                for x in labels:
                    if x not in node.labels:
                        node.labels.append(x)
                    self.labels[x] = node
        if node is not None and src not in node.files:
            node.files.append(src)
        self._stack.append(node)

    def _prop(self, stmt: str) -> None:
        node = self._stack[-1] if self._stack else None
        if node is None or not stmt or stmt.startswith("/dts-v1/"):
            return
        if stmt.startswith("/delete-property/"):
            node.props.pop(stmt.split(None, 1)[-1].strip(), None)
            return
        if stmt.startswith("/"):
            return                       # /delete-node/, /memreserve/ …
        name, eq, value = stmt.partition("=")
        node.props[name.strip()] = value.strip() if eq else ""


def read_tree(root_file: str, include_dirs: list[Path],
              overlay: dict[str, str] | None = None) -> dict:
    """Read ``root_file`` (a path, or a name in ``overlay``) and everything it
    includes. ``{labels: {label: DtNode}, root, read: [files], missing:
    [includes not found]}``."""
    r = _Reader([Path(d) for d in include_dirs], dict(overlay or {}))
    r.file(root_file)
    return {"labels": r.labels, "root": r.root, "read": r.read, "missing": r.missing}
