"""What each symbol id reads as on disk, and since when (SR-3064).

Everything derived from a symbol — pins, geometry, a memoised sch_gd sheet — is
held by caches that do not see the ``.kicad_sym``. They agree with each other
only if they are dropped together, so they share one number:

* a **generation** is a set of symbol reads that were all current at once. It
  grows as symbols are first read and is replaced, never edited, when one of
  its reads would now give something else. A cache keyed on
  :func:`symbol_generation` therefore cannot outlive the text it came from;
* a **snapshot** (:func:`symbol_snapshot`) holds one generation for a whole
  build. The disk is checked once, when the outermost snapshot opens; a file
  rewritten during the build is picked up by the next one, so no sheet mixes
  two versions. It is per context, so a build in another thread keeps its own.

Outside a snapshot every read and every :func:`symbol_generation` call checks
the disk. Content is compared, not a stat: a same-size rewrite inside one mtime
tick, or one with the mtime restored, is invisible to a stat.
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

# (library, symbol, explicit stock_library_root or "")
_Ref = tuple[str, str, str]


@dataclass(frozen=True)
class SymbolRead:
    """One symbol id's answer: the file's ``text``, or the ``error`` instead."""

    text: str | None
    error: Exception | None = None
    path: str = ""

    def same_as(self, other: SymbolRead) -> bool:
        return (self.text == other.text
                and type(self.error) is type(other.error)
                and str(self.error) == str(other.error))


@dataclass
class _Generation:
    number: int
    reads: dict[_Ref, SymbolRead] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)      # by file


_LOCK = threading.RLock()
_now: list[_Generation] = [_Generation(0)]               # the one current generation
_held: ContextVar[_Generation | None] = ContextVar("symbol_snapshot", default=None)


def _read(ref: _Ref, texts: dict[str, str]) -> SymbolRead:
    """``ref`` as it reads now; a file already in ``texts`` is not read again."""
    from .symbol_lib import find_symbol_file
    lib, name, root = ref
    try:
        path = str(find_symbol_file(lib, name, root or None))
        if path not in texts:
            texts[path] = Path(path).read_text()
        return SymbolRead(texts[path], path=path)
    except (LookupError, OSError, ValueError) as exc:   # missing / unreadable / refused
        return SymbolRead(None, exc.with_traceback(None))


def _checked() -> _Generation:
    """The current generation, replaced first if any of its reads is stale."""
    with _LOCK:
        texts: dict[str, str] = {}
        if not all(_read(ref, texts).same_as(was) for ref, was in _now[0].reads.items()):
            _now[0] = _Generation(_now[0].number + 1)
        return _now[0]


def symbol_generation() -> int:
    """The generation in force: part of the key of anything derived from a symbol."""
    held = _held.get()
    return (held if held is not None else _checked()).number


def read_symbol_file(lib: str, name: str, root: Path | str | None) -> SymbolRead:
    """The text of the file that holds ``lib:name``, or the error finding it."""
    ref = (lib, name, "" if root is None else str(root))
    with _LOCK:
        gen = _held.get()
        if gen is not None:
            if ref not in gen.reads:
                gen.reads[ref] = _read(ref, gen.texts)
            return gen.reads[ref]
        texts: dict[str, str] = {}
        read = _read(ref, texts)
        was = _now[0].reads.get(ref)
        if was is not None and was.same_as(read):
            return was
        if was is not None or any(_now[0].texts.get(p, t) != t for p, t in texts.items()):
            _now[0] = _Generation(_now[0].number + 1)
        if read.text is not None:
            # The equal text already held, if any: a monolithic library is one str.
            text = _now[0].texts.setdefault(read.path, read.text)
            read = SymbolRead(text, path=read.path)
        _now[0].reads[ref] = read
        return read


def with_generation(key: str) -> str:
    """``key`` for a memo of something drawn with symbols: it stops matching when
    any symbol read so far changes. Until one does, it is ``key`` itself."""
    number = symbol_generation()
    return f"{key}@symbols{number}" if number else key


@contextmanager
def symbol_snapshot() -> Iterator[None]:
    """Hold the symbols' text still for the block (or the decorated call). A
    snapshot inside a snapshot is the outer one."""
    if _held.get() is not None:
        yield
        return
    token = _held.set(_checked())
    try:
        yield
    finally:
        _held.reset(token)
