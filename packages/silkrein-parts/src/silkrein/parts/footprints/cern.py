"""CERN's KiCad libraries as a footprint backend (#827).

About 20,000 manufacturer part numbers, each with a symbol and a footprint, free
and without a key. Strong on connectors (Samtec, Molex, Harting, LEMO), Xilinx, and
older Texas Instruments and Analog Devices parts; thin on recent ones.

A part is taken only when its order code is the one asked for, reel and finish
codes aside. When CERN has it with more than one footprint or symbol, that is a
refusal naming the entries, and ``extra={"cern_part": <entry>}`` picks one: they
are lying and standing variants, long and short leads, and sometimes a row that
carries another part's number.

What is repaired in our copy, never in CERN's file:

* **Pin types.** Compared with KiCad's own symbols over 518 shared parts, a pin
  CERN calls ``power_in`` is one in 61 % of the cases no name rule settles (most
  others are a regulator's output), and an ``output`` in 66 % (many are open
  collector). Both, and every pin whose name settles its type, go through
  ``unspecified`` and get their type from the name, as an LCSC symbol's do.
* **Placeholders.** KiCad fills ``${DEVICE}`` from CERN's database; here the
  index's column is written in, and the value is the part number.
* **3D models.** Every footprint links one that CERN does not publish.
"""
from __future__ import annotations

import re
from pathlib import Path

from silkrein.core.sexpr import escape, quote
from silkrein.parts.footprints.backends import FootprintArtifact, FootprintQuery
from silkrein.parts.footprints.cern_library import (
    ENV_VAR,
    LICENSE,
    URL,
    CernLibraryError,
    CernRow,
    index_rows,
    item_path,
    open_library,
)
from silkrein.parts.footprints.mpn_match import EXACT, norm, same_order_code
from silkrein.parts.symbols.adopted_types import confident_type_by_name
from silkrein.parts.symbols.library_text import _TOKEN
from silkrein.parts.symbols.symbol_pins import iter_pin_texts

_NAMED = 8           # entries named in a refusal
_DISTRUSTED = ("power_in", "output")
_FLAGGED = re.compile(r"no[tr]\b|obsolete|discont|end of|sourcing|preliminary", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\$\{([^}\"]*)\}")
_ORIGIN = f"CERN KiCad libraries, (c) CERN, {LICENSE}, changed by SilkRein"
_ALTERNATE = " [alt]"        # the same part drawn another way


def _safe_stem(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_") or "part"


# --- which entry ---------------------------------------------------------------

def match_rows(rows: tuple[CernRow, ...], part_number: str) -> list[CernRow]:
    """The entries of this order code; those that spell it exactly, if any do."""
    start = norm(part_number)[:3]       # no two names of one part differ before that
    found = [(how.quality, row) for row in rows
             if row.mpn and norm(row.mpn).startswith(start)
             and (how := same_order_code(row.mpn, part_number)) is not None]
    exact = [row for quality, row in found if quality == EXACT]
    return exact or [row for _, row in found]


def _near(rows: tuple[CernRow, ...], part_number: str) -> list[str]:
    """Order codes that begin like this one, for the reason."""
    start = norm(part_number)[:7]
    if len(start) < 5:
        return []
    return sorted({row.mpn for row in rows if norm(row.mpn).startswith(start)})[:_NAMED]


def _one_drawing(rows: list[CernRow]) -> list[CernRow]:
    """``rows`` less the alternate drawings of a symbol that is there as well."""
    plain = {(r.symbol, r.footprint) for r in rows}
    return [r for r in rows if not r.symbol.endswith(_ALTERNATE)
            or (r.symbol.removesuffix(_ALTERNATE), r.footprint) not in plain]


def pick_row(
    rows: tuple[CernRow, ...], part_number: str, cern_part: str | None = None,
) -> CernRow:
    """The one entry to use. :class:`CernLibraryError` says why there is none."""
    if cern_part:
        found = [r for r in rows if cern_part in (r.id, r.key)]
        if not found:
            msg = f"CERN has no entry {cern_part!r}"
            raise CernLibraryError(msg)
    else:
        found = match_rows(rows, part_number)
        if not found:
            near = _near(rows, part_number)
            msg = f"CERN has no part {part_number!r}" + (
                f"; it has {', '.join(near)}" if near else "")
            raise CernLibraryError(msg)
    found = _one_drawing(found)
    drawn = {(r.symbol, r.footprint): r for r in reversed(found)}
    if len(drawn) > 1:
        choice = [f"{r.id} (footprint {r.footprint}, symbol {r.symbol})"
                  for r in reversed(drawn.values())]
        more = f" and {len(choice) - _NAMED} more" if len(choice) > _NAMED else ""
        msg = (f"CERN has {cern_part or part_number!r} drawn in {len(choice)} ways; "
               f"pick one with cern_part=: {'; '.join(choice[:_NAMED])}{more}")
        raise CernLibraryError(msg)
    return found[0]


# --- our copy ------------------------------------------------------------------

def _list_end(text: str, start: int) -> int:
    """Where the list that opens at ``start`` ends; strings may hold brackets."""
    depth = 0
    for token in _TOKEN.finditer(text, start):
        depth += {"(": 1, ")": -1}.get(token[0], 0)
        if depth == 0:
            return token.end()
    msg = "a list in CERN's file is never closed"
    raise CernLibraryError(msg)


def _symbol_block(library: str, name: str) -> tuple[str, str]:
    """``(what the library says before its first symbol, the symbol)``."""
    first = re.search(r'\(symbol\s+"', library)
    here = re.search(rf'^(?:\t|  )\(symbol {re.escape(quote(name))}', library, re.MULTILINE)
    if first is None or here is None:
        msg = f"CERN's library file has no symbol {name!r}"
        raise CernLibraryError(msg)
    start = library.index("(", here.start())
    return library[:first.start()].rstrip(), library[start:_list_end(library, start)]


def _distrust(block: str) -> str:
    """``block`` with ``unspecified`` on each pin whose type is not CERN's to say;
    ``settle_adopted_symbol`` types them by name afterwards."""
    pins = list(iter_pin_texts(block))
    names = [p.name for p in pins]
    for pin in reversed(pins):
        if pin.electrical_type in _DISTRUSTED or (
                confident_type_by_name(pin.name, names) not in (None, pin.electrical_type)):
            block = f"{block[:pin.type_start]}unspecified{block[pin.type_end:]}"
    return block


def _with_property(block: str, name: str, value: str) -> str:
    """``block`` with this property set, a hidden one added when it has none."""
    own = re.compile(rf'(\(property\s+{re.escape(quote(name))}\s+)"(?:[^"\\]|\\.)*"')
    if own.search(block):
        return own.sub(lambda m: m[1] + quote(value), block, count=1)
    unit = re.search(r'\(symbol\s+"', block[1:])
    at = unit.start() + 1 if unit else len(block) - 1
    new = (f"(property {quote(name)} {quote(value)}\n\t\t\t(at 0 0 0)\n\t\t\t(effects\n"
           f"\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t\t(hide yes)\n"
           f"\t\t\t)\n\t\t)\n\t\t")
    return block[:at] + new + block[at:]


def symbol_copy(library: str, row: CernRow, part_number: str) -> str:
    """A library that holds the row's symbol alone, named for ``part_number``."""
    name = row.symbol.partition(":")[2]
    head, block = _symbol_block(library, name)
    new = _safe_stem(part_number)
    units = re.compile(rf'(\(symbol\s+)"{re.escape(escape(name))}((?:_\d+_\d+)?)"')
    block = units.sub(lambda m: f'{m[1]}"{new}{m[2]}"', block)
    block = _with_property(_distrust(block), "Value", part_number)
    columns = {k.lower(): v for k, v in row.fields}
    block = _PLACEHOLDER.sub(
        lambda m: escape(columns.get(m[1].lower(), "")), block)
    for prop, value in (("Description", row.description), ("Manufacturer", row.manufacturer),
                        ("MPN", part_number), ("Source", _ORIGIN)):
        if value:
            block = _with_property(block, prop, value)
    return f"{head}\n\t{block}\n)\n"


def footprint_copy(text: str, name: str) -> str:
    """The footprint under ``name``, its description saying where it is from, and
    without its links to 3D models that are not there."""
    text = re.sub(r'^\(footprint\s+"(?:[^"\\]|\\.)*"', lambda _m: f"(footprint {quote(name)}",
                  text, count=1)
    while (link := re.search(r'\s*\(model\s+"\$\{CERN_3DMODEL_DIR\}', text)) is not None:
        start = text.index("(", link.start())
        text = text[:link.start()] + text[_list_end(text, start):]
    said = re.search(r'\(descr\s+"((?:[^"\\]|\\.)*)"', text)
    if said:
        return f"{text[:said.end(1)]}{'; ' if said[1] else ''}{_ORIGIN}{text[said.end(1):]}"
    at = re.search(r"\(layer\s+[^)]*\)", text)        # the footprint's own comes first
    return text if at is None else (
        f"{text[:at.end()]}\n\t(descr {quote(_ORIGIN)}){text[at.end():]}")


# --- the backend ---------------------------------------------------------------

def _row_warnings(row: CernRow, part_number: str, manufacturer: str | None) -> list[str]:
    out = []
    if same_order_code(row.mpn, part_number) is None:     # only by cern_part
        out.append(f"CERN's entry {row.id} is {row.mpn or row.key}, not {part_number}: it was "
                   f"taken because it was asked for; compare the pins and the package")
    if _FLAGGED.match(row.status):
        out.append(f"CERN marks {row.mpn or row.key} {row.status!r}: check that it can "
                   f"still be bought")
    theirs, ours = norm(row.manufacturer), norm(manufacturer or "")
    if theirs and ours and not (theirs.startswith(ours) or ours.startswith(theirs)):
        out.append(f"CERN's entry is {row.manufacturer}'s part, not {manufacturer}'s (a "
                   f"maker may have changed its name); compare the package")
    return out


class CernBackend:
    """``FootprintBackend`` over CERN's published KiCad libraries.

    ``query.extra`` may hold ``cern_part`` (the entry to use, see
    :func:`pick_row`). ``offline=True`` uses only what was downloaded before.
    """

    name: str = "cern"

    def __init__(self, *, offline: bool = False):
        self._library = open_library(offline=offline)

    def available(self) -> tuple[bool, str]:
        if self._library is None:
            return False, f"turned off by ${ENV_VAR}"
        return self._library.available()

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        """Never raises for a part or a network that is not there: ``reason`` says."""
        ok, why = self.available()
        if not ok or self._library is None:
            return FootprintArtifact(ok=False, source=self.name, reason=why)
        try:
            return self._fetch(query, Path(out_dir))
        except (CernLibraryError, UnicodeDecodeError) as exc:
            return FootprintArtifact(
                ok=False, source=self.name, reason=str(exc),
                raw_metadata={"part_number": query.part_number})

    def _fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        library = self._library
        row = pick_row(index_rows(library), query.part_number,
                       (query.extra or {}).get("cern_part"))
        symbol = symbol_copy(
            library.read(item_path(row.symbol, symbol=True)).decode("utf-8"),
            row, query.part_number)
        fp_name = _safe_stem(row.footprint.partition(":")[2])
        footprint = footprint_copy(
            library.read(item_path(row.footprint, symbol=False)).decode("utf-8"), fp_name)

        stem = _safe_stem(query.part_number)
        pretty = out_dir / f"{stem}.pretty"
        pretty.mkdir(parents=True, exist_ok=True)
        sym_path, mod_path = out_dir / f"{stem}.kicad_sym", pretty / f"{fp_name}.kicad_mod"
        sym_path.write_text(symbol, encoding="utf-8")
        mod_path.write_text(footprint, encoding="utf-8")
        warnings = _row_warnings(row, query.part_number, query.manufacturer)
        return FootprintArtifact(
            ok=True, source=self.name, kicad_mod_path=mod_path, symbol_path=sym_path,
            raw_metadata={
                "cern_part": row.id, "matched_mpn": row.mpn,
                "matched_manufacturer": row.manufacturer,
                "matched_description": row.description, "status": row.status,
                "symbol_id": row.symbol, "footprint_id": row.footprint,
                "library": URL, "commit": library.commit, "license": LICENSE,
                "attribution": _ORIGIN,
                **({"warnings": warnings} if warnings else {}),
            })


__all__ = ["CernBackend", "footprint_copy", "match_rows", "pick_row", "symbol_copy"]
