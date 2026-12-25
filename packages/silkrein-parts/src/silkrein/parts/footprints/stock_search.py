"""Search KiCad's installed libraries by what a part or a package is (#712).

``fetch_footprint`` needs a part number or an exact ``Lib:Name``. This answers the
question before that: which stock footprint is a ``QFN-32 5x5 P0.5 EP3.45``, and
which ones fit the ``74HC595``, whose symbol names none.

* A footprint is judged by what its name states (body, pitch, exposed pad, in
  KiCad's naming) and by the pads its file has.
* A symbol lists the stock footprints that its ``ki_fp_filters`` allow and that have
  a pad for each of its pins. A filter alone is no proof: ``SOT?23*`` also allows the
  five- and the eight-pin part.

The libraries are read once per process (about 15,000 footprints and 23,000 symbols,
a few seconds) and again when a library changes.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, NoReturn

from silkrein.core.kicad_install import stock_symbol_roots
from silkrein.parts.footprints.kicad_builtin import _library_stamp
from silkrein.parts.footprints.mpn_match import match_name
from silkrein.parts.footprints.package_reference import footprint_roots
from silkrein.parts.package_family import family_classes
from silkrein.parts.symbols.library_text import _scan

PITCH_TOL_MM = 0.02
#: A body this far off is still listed, below the nearer ones.
BODY_TOL_MM = 0.35
MAX_LIMIT = 50
#: Footprints listed for one symbol; ``footprint_count`` has the total.
PER_SYMBOL = 6


def _refuse(why: str) -> NoReturn:
    raise ValueError(why)


# --- the two indexes -------------------------------------------------------------

@dataclass(frozen=True)
class StockFootprint:
    lib: str
    name: str
    pads: frozenset[str]          # the pad numbers, without mounting pads
    mount: str                    # "smd", "tht" or "" when the file does not say
    text: str                     # description and tags
    body: tuple[float, float] | None = None
    pitch: float | None = None
    ep: tuple[float, float] | None = None
    #: Exposed pads the name states: 2 for ``QFN-40-32-2EP``.
    ep_count: int = 0

    @property
    def lib_id(self) -> str:
        return f"{self.lib}:{self.name}"


@dataclass(frozen=True)
class StockSymbol:
    lib: str
    name: str
    pins: frozenset[str]
    description: str
    keywords: str
    footprint: str
    filters: tuple[str, ...]

    @property
    def lib_id(self) -> str:
        return f"{self.lib}:{self.name}"

    @property
    def text(self) -> str:
        return f"{self.description} {self.keywords}"


_N = r"(\d+(?:\.\d+)?)"
_BODY = re.compile(rf"_{_N}x{_N}(?:x{_N})?mm(?=_|-|$)")
_PITCH = re.compile(rf"_P{_N}(?:x{_N})?mm")
_EP = re.compile(rf"_EP{_N}x{_N}mm")
_EP_COUNT = re.compile(r"-(\d+)EP(?=_|-|$)")
_PAD = re.compile(r'\(pad\s+"((?:[^"\\]|\\.)*)"')
_ATTR = re.compile(r"\(attr\s+(smd|through_hole)")
_TEXT = re.compile(r'\((?:descr|tags)\s+"((?:[^"\\]|\\.)*)"')
#: Pads that hold a part and are no pin of it.
_MOUNTING = {"", "MP"}


def _pair(m: re.Match | None) -> tuple[float, float] | None:
    return (float(m[1]), float(m[2])) if m else None


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _footprint(path: Path) -> StockFootprint:
    text, name = _read(path), path.stem
    attr = _ATTR.search(text)
    pitch = _PITCH.search(name)
    return StockFootprint(
        lib=path.parent.stem, name=name,
        pads=frozenset(_PAD.findall(text)) - _MOUNTING,
        mount={"smd": "smd", "through_hole": "tht"}[attr[1]] if attr else "",
        text=" ".join(_TEXT.findall(text)),
        body=_pair(_BODY.search(name)), pitch=float(pitch[1]) if pitch else None,
        ep=_pair(_EP.search(name)), ep_count=int(m[1]) if (m := _EP_COUNT.search(name)) else 0)


@lru_cache(maxsize=4)
def _footprints_at(roots: tuple[str, ...], _stamp: tuple) -> tuple[StockFootprint, ...]:
    """Every footprint of ``roots``. A library in two of them is the first one's."""
    libraries: dict[str, Path] = {}
    for root in roots:
        for lib in sorted(Path(root).glob("*.pretty")):
            libraries.setdefault(lib.stem, lib)
    return tuple(_footprint(p) for lib in libraries.values()
                 for p in sorted(lib.glob("*.kicad_mod")))


def _pretty_stamp(root: Path) -> tuple:
    return tuple(sorted((p.name, p.stat().st_mtime_ns) for p in root.glob("*.pretty")))


def stock_footprints(roots: Sequence[Path] | None = None) -> tuple[StockFootprint, ...]:
    """The installed footprints; empty without a KiCad library."""
    found = [Path(r) for r in (footprint_roots() if roots is None else roots)]
    return _footprints_at(tuple(map(str, found)), tuple(_pretty_stamp(r) for r in found))


# A symbol of the library itself is indented once: by a tab, or by two blanks before KiCad 8.
_TOP_SYMBOL = re.compile(r'^(?:\t|  )\(symbol "((?:[^"\\]|\\.)*)"', re.MULTILINE)
_PROPERTY = re.compile(r'\(property\s+"(Footprint|Description|ki_description|ki_keywords|'
                       r'ki_fp_filters)"\s+"((?:[^"\\]|\\.)*)"')
_EXTENDS = re.compile(r'\(extends\s+"((?:[^"\\]|\\.)*)"')
_PIN_NUMBER = re.compile(r'\(number\s+"((?:[^"\\]|\\.)*)"')


def _plain(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def _symbol_blocks(text: str) -> list[tuple[str, str]]:
    starts = [(m[1], m.start()) for m in _TOP_SYMBOL.finditer(text)]
    if not starts:                  # another layout: by tokens, some ten times slower
        return [(name, text[a:b]) for name, a, b in _scan(text).symbols]
    ends = [at for _, at in starts[1:]] + [len(text)]
    return [(_plain(name), text[at:end]) for (name, at), end in zip(starts, ends, strict=True)]


@dataclass
class _Raw:
    parent: str | None
    pins: frozenset[str]
    fields: dict[str, str] = field(default_factory=dict)


def _raw(block: str) -> _Raw:
    fields: dict[str, str] = {}
    for key, value in _PROPERTY.findall(block):
        fields.setdefault("Description" if key == "ki_description" else key, _plain(value))
    parent = _EXTENDS.search(block)
    return _Raw(_plain(parent[1]) if parent else None,
                frozenset(_PIN_NUMBER.findall(block)) - _MOUNTING,
                fields)


def _symbols_of(lib: str, files: Iterable[Path]) -> list[StockSymbol]:
    """The symbols of one library. A derived one has its root's pins, and its parent's
    text where its own is empty, as KiCad has it."""
    raws = {name: _raw(block) for path in files for name, block in _symbol_blocks(_read(path))}

    def chain(name: str) -> list[_Raw]:
        seen: dict[str, _Raw] = {}
        at: str | None = name
        while at is not None and at in raws and at not in seen:
            seen[at] = raws[at]
            at = raws[at].parent
        return list(seen.values())

    out = []
    for name in raws:
        line = chain(name)

        def first(key: str, line: list[_Raw] = line) -> str:
            said = (raw.fields.get(key, "") for raw in line)
            return next((value for value in said if value not in ("", "~")), "")

        out.append(StockSymbol(
            lib=lib, name=name, pins=line[-1].pins, description=first("Description"),
            keywords=first("ki_keywords"), footprint=first("Footprint"),
            filters=tuple(first("ki_fp_filters").split())))
    return out


@lru_cache(maxsize=4)
def _symbols_at(roots: tuple[str, ...], _stamp: tuple) -> tuple[StockSymbol, ...]:
    libraries: dict[str, list[Path]] = {}
    for root in map(Path, roots):
        for lib in sorted(root.glob("*.kicad_symdir")):
            libraries.setdefault(lib.stem, sorted(lib.glob("*.kicad_sym")))
        for path in sorted(root.glob("*.kicad_sym")):
            libraries.setdefault(path.stem, [path])
    return tuple(s for lib, files in libraries.items() for s in _symbols_of(lib, files))


def stock_symbols(roots: Sequence[Path] | None = None) -> tuple[StockSymbol, ...]:
    """The installed symbols; empty without a KiCad library."""
    found = [Path(r) for r in (stock_symbol_roots() if roots is None else roots)]
    found = [r for r in found if r.is_dir()]
    return _symbols_at(tuple(map(str, found)), tuple(_library_stamp(str(r)) for r in found))


# --- the question ----------------------------------------------------------------

@dataclass(frozen=True)
class Wanted:
    """What is searched for: words, and what is known of the package."""
    words: tuple[str, ...] = ()
    pins: int | None = None
    pitch: float | None = None
    body: tuple[float, float] | None = None
    ep: tuple[float, float] | None = None       # (0, 0): there must be none

    def to_dict(self) -> dict[str, Any]:
        said = {"words": list(self.words), "pins": self.pins, "pitch_mm": self.pitch,
                "body_mm": self.body, "ep_mm": self.ep}
        return {k: list(v) if isinstance(v, tuple) else v for k, v in said.items() if v or v == 0}


_MM = r"(?:\s*mm)?"
_ASK_EP = re.compile(rf"\bE?EP\s*{_N}{_MM}(?:\s*x\s*{_N}{_MM})?(?![\w.])", re.IGNORECASE)
_ASK_PITCH = re.compile(rf"\bP\s*{_N}{_MM}(?![\w.])|(?<![\w.]){_N}{_MM}[\s-]*pitch\b"
                        rf"|\bpitch\s*{_N}{_MM}(?![\w.])", re.IGNORECASE)
# "1x04" and "2x10" are the rows of a header, not a body.
_ASK_BODY = re.compile(rf"(?<![\w.])(?![12]x\d\d(?![\d.]|\s*mm))"
                       rf"{_N}{_MM}\s*x\s*{_N}{_MM}(?![\w.])", re.IGNORECASE)
_ASK_PINS = re.compile(r"(?<![\w.])(\d+)[\s-]*(?:pins?|leads?|pads?)\b", re.IGNORECASE)
_FAMILY_COUNT = re.compile(r"([A-Za-z]+)-?(\d{1,4})")
#: The number behind these is part of the package's name.
_CODED = re.compile(r"T?SOT|TO|SC|SOD|DO|SMA|SMB|SMC", re.IGNORECASE)


def _pair_of(name: str, value: Any) -> tuple[float, float] | None:
    if value is None:
        return None
    pair = [value, value] if isinstance(value, (int, float)) else list(value)
    if len(pair) != 2 or not all(isinstance(v, (int, float)) and v >= 0 for v in pair):
        _refuse(f"{name}: give [x, y] in mm or one number, got {value!r}")
    return float(pair[0]), float(pair[1])


def read_query(query: str, *, pins: int | None = None, pitch: float | None = None,
               body: Any = None, ep: Any = None) -> Wanted:
    """``QFN-32 5x5 P0.5 EP3.45`` as words and figures. A figure given by name wins
    over one in the text."""
    text = query
    read: dict[str, Any] = {}
    for key, pattern in (("ep", _ASK_EP), ("pitch", _ASK_PITCH), ("body", _ASK_BODY),
                         ("pins", _ASK_PINS)):
        if m := pattern.search(text):
            read[key] = [float(g) for g in m.groups() if g]
            text = f"{text[:m.start()]} {text[m.end():]}"
    words = []
    for word in text.replace(",", " ").split():
        m = _FAMILY_COUNT.fullmatch(word)
        if m and not _CODED.fullmatch(m[1]) and family_classes(m[1]) and "pins" not in read:
            read["pins"] = [int(m[2])]
            words.append(m[1])
        else:
            words.append(word)
    exposed = read.get("ep")
    return Wanted(
        words=tuple(words),
        pins=pins if pins is not None else int(read["pins"][0]) if "pins" in read else None,
        pitch=pitch if pitch is not None else read["pitch"][0] if "pitch" in read else None,
        body=_pair_of("body", body) or (tuple(read["body"]) if "body" in read else None),
        ep=_pair_of("ep", ep if ep is not None or not exposed else [exposed[0], exposed[-1]]))


@lru_cache(maxsize=512)
def _word(word: str) -> re.Pattern:
    """``SOT23-5`` finds SOT-23-5 and not SOT-23-52: runs of letters and of digits, with
    or without a dash between them, ending where a number ends."""
    runs = re.findall(r"[A-Za-z]+|\d+|[^A-Za-z\d\s_-]+", word)
    if not runs:
        return re.compile(re.escape(word))
    head = r"(?<!\d)" if runs[0].isdigit() else ""
    tail = r"(?!\d)" if runs[-1].isdigit() else ""
    return re.compile(head + r"[-_ ]?".join(map(re.escape, runs)) + tail, re.IGNORECASE)


def _word_rank(word: str, item: StockFootprint | StockSymbol) -> int | None:
    """Where ``word`` is found: 0 the whole name, 1 its start, 2 inside it, 3 the
    library's name (or a metric size), 5 the description; None when nowhere."""
    if m := _word(word).search(item.name):
        if word.isdigit() and item.name.startswith("Metric", m.end()):
            return 3                # 0603 is the inch size, not the metric one of an 0201
        if m.end() == len(item.name) and m.start() == 0:
            return 0
        return 1 if m.start() == 0 else 2
    if _word(word).search(item.lib):
        return 3
    return 5 if _word(word).search(item.text) else None


def _words_rank(words: Sequence[str], item: StockFootprint | StockSymbol) -> int | None:
    total = 0
    for word in words:
        rank = _word_rank(word, item)
        if rank is None:
            return None
        total += rank
    return total


def _unfound(words: Sequence[str], items: Sequence[StockFootprint | StockSymbol]) -> list[str]:
    return [w for w in words if all(_word_rank(w, i) is None for i in items)]


# --- footprints ------------------------------------------------------------------

def _gap(asked: tuple[float, float], has: tuple[float, float]) -> float:
    return round(max(abs(a - b) for a, b in zip(sorted(asked), sorted(has), strict=True)), 3)


def _pins_fit(pins: int, fp: StockFootprint) -> bool:
    """Each exposed pad is one pad more, and counts as no pin in a package's name.

    Several of them may share one number, so one more is right too.
    """
    return len(fp.pads) - pins in {0, min(fp.ep_count, 1), fp.ep_count}


def judge_footprint(wanted: Wanted, fp: StockFootprint) -> tuple[float, list[str]] | None:
    """``(distance, what differs or is not stated)``, or None when it is another one."""
    if wanted.pins is not None and not _pins_fit(wanted.pins, fp):
        return None
    score, notes = 0.0, []
    if wanted.pitch is not None:
        if fp.pitch is None:
            score, notes = score + 6, [*notes, "pitch not stated in the name"]
        elif abs(fp.pitch - wanted.pitch) > PITCH_TOL_MM:
            return None
    if wanted.body is not None:
        if fp.body is None:
            score, notes = score + 6, [*notes, "body not stated in the name"]
        elif (gap := _gap(wanted.body, fp.body)) > BODY_TOL_MM:
            return None
        elif gap:
            score += 10 * gap
            notes.append(f"body is {fp.body[0]:g} x {fp.body[1]:g} mm")
    if wanted.ep is not None:
        if (max(wanted.ep) > 0) != (fp.ep_count > 0 or fp.ep is not None):
            return None
        if fp.ep and (gap := _gap(wanted.ep, fp.ep)):
            score += 4 * gap
            notes.append(f"exposed pad is {fp.ep[0]:g} x {fp.ep[1]:g} mm")
        elif fp.ep is None and max(wanted.ep) > 0:
            score, notes = score + 3, [*notes, "exposed pad size not stated in the name"]
    asked = sum(v is not None for v in (wanted.pitch, wanted.body))
    if not wanted.words and asked and score >= 6 * asked:
        return None                 # nothing but a pad count speaks for it
    return score, notes


def _footprint_row(fp: StockFootprint, notes: Sequence[str] = ()) -> dict[str, Any]:
    row = {"lib_id": fp.lib_id, "pads": len(fp.pads), "mount": fp.mount or None}
    return {**row, "differs": list(notes)} if notes else row


def search_footprints(wanted: Wanted, limit: int,
                      stock: Sequence[StockFootprint]) -> dict[str, Any]:
    hits = []
    for fp in stock:
        found = _words_rank(wanted.words, fp)
        if found is not None and (judged := judge_footprint(wanted, fp)):
            hits.append((judged[0] + found, len(fp.name), fp.lib_id, fp, judged[1]))
    hits.sort(key=lambda h: h[:3])
    return {"count": len(hits), "results": [_footprint_row(h[3], h[4]) for h in hits[:limit]]}


# --- symbols ---------------------------------------------------------------------

@lru_cache(maxsize=4096)
def _filter(pattern: str) -> re.Pattern:
    """A ``ki_fp_filters`` entry: ``*`` and ``?``, the whole name, any case."""
    body = "".join({"*": ".*", "?": "."}.get(c, re.escape(c)) for c in pattern)
    return re.compile(body, re.IGNORECASE)


def _allows(pattern: str, fp: StockFootprint) -> bool:
    """KiCad compares a filter with a colon with ``Lib:Name``, any other with the name."""
    return bool(_filter(pattern).fullmatch(fp.lib_id if ":" in pattern else fp.name))


def footprints_for(symbol: StockSymbol, wanted: Wanted,
                   stock: Sequence[StockFootprint]) -> dict[str, Any]:
    """The stock footprints a symbol's filters allow: its own default, then the
    best of each filter in turn."""
    if not symbol.filters:
        return {"footprints": [], "footprint_count": 0,
                "footprint_note": "the symbol has no footprint filters; search the footprints "
                                  "for the package on the datasheet"}
    figures = Wanted(pitch=wanted.pitch, body=wanted.body, ep=wanted.ep)
    ranked, allowed = [], set()
    for order, pattern in enumerate(symbol.filters):
        fits = []
        for fp in stock:
            if fp.lib_id in allowed or not _allows(pattern, fp):
                continue
            judged = judge_footprint(figures, fp)
            if judged is None:
                continue
            allowed.add(fp.lib_id)
            if symbol.pins <= fp.pads:
                fits.append((fp.lib_id != symbol.footprint, len(fp.pads) - len(symbol.pins),
                             judged[0], len(fp.name), fp.lib_id, fp, judged[1]))
        fits.sort(key=lambda h: h[:5])
        ranked += [(fp.lib_id != symbol.footprint, place, order, fp, notes)
                   for place, (*_, fp, notes) in enumerate(fits)]
    ranked.sort(key=lambda h: h[:3])
    rows = [_footprint_row(fp, notes) for *_, fp, notes in ranked[:PER_SYMBOL]]
    out: dict[str, Any] = {"footprints": rows, "footprint_count": len(ranked)}
    if dropped := len(allowed) - len(ranked):
        out["footprint_note"] = (f"{dropped} more pass the filters but lack a pad with the number "
                                 f"of one of the symbol's pins")
    elif not allowed:
        out["footprint_note"] = "no stock footprint passes the filters and the figures asked for"
    return out


def _symbol_rank(wanted: Wanted, symbol: StockSymbol) -> float | None:
    if wanted.pins is not None and len(symbol.pins) != wanted.pins:
        return None
    rank = _words_rank(wanted.words, symbol)
    if rank is not None or len(wanted.words) != 1:
        return rank
    how = match_name(symbol.name, wanted.words[0])      # STM32F103C8T6 is KiCad's STM32F103C8Tx
    return None if how is None else 0.5 if how.proven else 4


def search_symbols(wanted: Wanted, limit: int, symbols: Sequence[StockSymbol],
                   stock: Sequence[StockFootprint]) -> dict[str, Any]:
    hits = [(rank, len(s.name), s.lib_id, s) for s in symbols
            if (rank := _symbol_rank(wanted, s)) is not None]
    hits.sort(key=lambda h: h[:3])
    rows = [{"lib_id": s.lib_id, "pins": len(s.pins), "description": s.description,
             "default_footprint": s.footprint or None, "footprint_filters": list(s.filters),
             **footprints_for(s, wanted, stock)} for *_, s in hits[:limit]]
    return {"count": len(hits), "results": rows}


def search_library(kind: str, query: str = "", *, pins: int | None = None,
                   pitch: float | None = None, body: Any = None, ep: Any = None, limit: int = 8,
                   footprint_dirs: Sequence[Path] | None = None,
                   symbol_dirs: Sequence[Path] | None = None) -> dict[str, Any]:
    """The answer of the ``search_kicad_library`` tool; ``ValueError`` for a question
    that cannot be asked."""
    if kind not in ("footprint", "symbol"):
        _refuse(f"kind must be \"footprint\" or \"symbol\", got {kind!r}")
    if not 1 <= limit <= MAX_LIMIT:
        _refuse(f"limit must be from 1 to {MAX_LIMIT}, got {limit}")
    if kind == "footprint":
        wanted = read_query(query, pins=pins, pitch=pitch, body=body, ep=ep)
    else:                           # a part number is not taken apart
        wanted = Wanted(tuple(query.split()), pins, pitch, _pair_of("body", body),
                        _pair_of("ep", ep))
    if not wanted.words and (kind == "symbol" or wanted.to_dict().keys() <= {"words", "pins"}):
        _refuse("nothing to search for: give a query" + (
            ", or a pitch or a body" if kind == "footprint" else ""))
    stock = stock_footprints(footprint_dirs)
    items = stock if kind == "footprint" else stock_symbols(symbol_dirs)
    if not items:
        _refuse(f"no KiCad {kind} library is installed on this machine; set "
                f"KICAD_{kind.upper()}_DIR to the directory that holds them")
    found = (search_footprints(wanted, limit, stock) if kind == "footprint" else
             search_symbols(wanted, limit, items, stock))
    out = {"ok": True, "kind": kind, "read_as": wanted.to_dict(), **found}
    if not found["count"]:
        nowhere = _unfound(wanted.words, items)
        out["hint"] = (f"not in any {kind}: {', '.join(nowhere)}" if nowhere else
                       "each word is known but no entry has all that was asked; drop a figure "
                       "or a word")
    return out


__all__ = ["StockFootprint", "StockSymbol", "Wanted", "footprints_for", "read_query",
           "search_footprints", "search_library", "search_symbols", "stock_footprints",
           "stock_symbols"]
