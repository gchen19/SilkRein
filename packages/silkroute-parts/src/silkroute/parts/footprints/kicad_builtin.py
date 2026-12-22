"""KiCad built-in (stock) library backend.

Retrieves symbols — and, when the symbol names one, footprints — from KiCad's
own installed official libraries. This is the **free, local, license-clean,
high-quality** source that was previously missing: KiCad ships ~15k verified
symbols + thousands of footprints (passives, connectors, regulators, common
ICs/MCUs, op-amps, logic), and for any part KiCad already has, this returns a
known-good symbol with zero network and zero API cost.

Scope (be honest about it)
--------------------------
This backend is **symbol-primary**. KiCad's generic symbols (e.g. ``LM358``)
often leave the ``Footprint`` property empty because the package is the user's
choice, so a footprint is paired **only when the symbol names a resolvable
one** (many specific parts — regulators, connectors, dedicated ICs — do).
``fetch`` returns ``ok=True`` whenever a symbol matches; the footprint is a
bonus, and its absence is surfaced as a reason/warning rather than a failure,
because a verified KiCad symbol is itself the valuable artifact.

Matching
--------
:mod:`.mpn_match` reads what is left over between the ordered number and the
symbol name (#576). ``match_quality`` in the artifact's metadata is ``exact``,
``wildcard_full`` (KiCad's ``x`` placeholder filled), ``packing_suffix`` (only
reel / finish codes left, or the footprint's own package code) or ``inexact``.
Only the first three pair a footprint. An ``inexact`` match returns the symbol
with the stock candidates and their packages named: ``NE555PWR`` is a TSSOP-8 and
KiCad's ``NE555P`` a DIP-8. A cut inside a number (LM35 / LM358) never matches.
A symbol whose footprint is not the package its own number ends in is a mistake
in the library, and its footprint is not paired either.

Layout
------
Supports both on-disk layouts (mirrors ``authoring/symbol_lib.py``):
  * KiCad 10: ``<lib>.kicad_symdir/<symbol>.kicad_sym`` (per-symbol files —
    each is already a complete one-symbol library, so we copy it).
  * Legacy (≤9): one monolithic ``<lib>.kicad_sym`` per library (we extract
    the single symbol block and wrap it).

A symbol derived from another one (``extends``) is written flattened, with what
it inherits: alone, KiCad loads nothing from its file (SR-3093).

License: KiCad's libraries are CC-BY-SA 4.0 with the KiCad library exception,
which permits use in any design. We stamp the lib_id + license into metadata.
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

from silkroute.parts.footprints.adopted import is_original, library_inodes, symbol_names
from silkroute.parts.footprints.backends import FootprintArtifact, FootprintBackend, FootprintQuery
from silkroute.parts.footprints.mpn_match import (
    INEXACT,
    PACKING_SUFFIX,
    NameMatch,
    match_name,
    names_this_package,
    package_code,
    package_marker_base,
    rank,
)
from silkroute.parts.footprints.mpn_match import norm as _norm
from silkroute.parts.package_family import family_classes
from silkroute.parts.symbols.derived import DerivedSymbolError, flatten_symbol
from silkroute.parts.symbols.generators import _extract_symbol_blocks

_LICENSE = "CC-BY-SA-4.0 WITH KiCad-Libraries-Exception"
_MAX_CANDIDATES = 8  # stock alternatives named for an inexact match


def _symbol_roots() -> list[Path]:
    """Installed KiCad symbol-library roots (reuses the authoring finder)."""
    from silkroute.parts.authoring.symbol_lib import _default_stock_library_roots
    return [r for r in _default_stock_library_roots() if r.is_dir()]


def _footprint_roots(symbol_roots: list[Path]) -> list[Path]:
    """Footprint roots, derived from symbol roots' sibling ``footprints/`` dir
    plus an env override (``KICAD_FOOTPRINT_DIR``)."""
    import os
    roots: list[Path] = []
    env = os.environ.get("KICAD_FOOTPRINT_DIR")
    if env:
        roots.append(Path(env).expanduser())
    for s in symbol_roots:
        if s.name == "symbols":
            cand = s.parent / "footprints"
            if cand.is_dir():
                roots.append(cand)
    # de-dup, preserve order
    seen: set[str] = set()
    out: list[Path] = []
    for r in roots:
        if str(r) not in seen and r.is_dir():
            seen.add(str(r))
            out.append(r)
    return out


def _safe_stem(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s or "").strip("_") or "part"


@dataclass(frozen=True)
class _SymEntry:
    lib: str
    name: str
    path: str          # per-symbol file (symdir) OR monolithic legacy lib
    per_symbol_file: bool
    footprint: str | None = None  # its default footprint, when the index read it
    datasheet: str | None = None  # likewise; its address names the maker


def _build_index(roots_key: tuple[str, ...]) -> tuple[_SymEntry, ...]:
    """Index every stock symbol as ``_SymEntry``: cached until a library is added,
    removed or rewritten, or a symbol file appears in or leaves one (SR-3064)."""
    return _index_at(roots_key, tuple(_library_stamp(r) for r in roots_key))


def _library_stamp(root: str) -> tuple:
    """Names and stats of ``root``'s libraries. ``ctime`` is in it because a
    rewrite can restore the size and the mtime; nothing restores the ctime. A
    stat, not the content, because the index holds names only and every symbol
    is read from disk when it is used."""
    def stat_of(name: str) -> tuple:
        try:
            st = os.stat(os.path.join(root, name))
        except OSError:
            return (name,)
        return (name, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return ()
    return tuple(stat_of(n) for n in names if n.endswith((".kicad_symdir", ".kicad_sym")))


@lru_cache(maxsize=8)
def _index_at(roots_key: tuple[str, ...], stamp: tuple) -> tuple[_SymEntry, ...]:
    """:func:`_build_index` at one state of the libraries.

    Symdir entries are gathered by *filename* (cheap — no file reads); legacy
    monolithic libs are read once to enumerate their symbol names.
    """
    entries: list[_SymEntry] = []
    for root_s in roots_key:
        root = Path(root_s)
        for symdir in sorted(root.glob("*.kicad_symdir")):
            lib = symdir.name[: -len(".kicad_symdir")]
            for f in sorted(symdir.glob("*.kicad_sym")):
                entries.append(_SymEntry(lib, f.stem, str(f), True))
        for legacy in sorted(root.glob("*.kicad_sym")):
            lib = legacy.stem
            try:
                blocks = _extract_symbol_blocks(legacy.read_text())
            except OSError:
                continue
            entries.extend(
                _SymEntry(lib, name, str(legacy), False, _block_footprint(block),
                          _block_property(block, "Datasheet"))
                for name, block in blocks.items())
    return tuple(entries)


@dataclass(frozen=True)
class StockMatch:
    """The best stock symbol for a part number, and how good it is."""
    entry: _SymEntry
    how: NameMatch
    candidates: tuple[_SymEntry, ...] = ()  # an inexact match's alternatives
    conflict: str = ""   # why the library's own entry for this number is wrong

    @property
    def lib_id(self) -> str:
        return f"{self.entry.lib}:{self.entry.name}"

    def candidate_packages(self) -> list[dict[str, str]]:
        """One stock symbol per package this number could mean."""
        by_package: dict[str, str] = {}
        for e in self.candidates:
            fp = _entry_footprint(e)
            if fp:
                by_package.setdefault(fp, f"{e.lib}:{e.name}")
        return [{"lib_id": lib_id, "footprint_id": fp}
                for fp, lib_id in list(by_package.items())[:_MAX_CANDIDATES]]


def _entry_footprint(e: _SymEntry) -> str:
    if e.footprint is not None:
        return e.footprint
    try:
        return _read_footprint_property(Path(e.path).read_text(), e.name)
    except (OSError, UnicodeDecodeError):
        return ""


def _entry_datasheet(e: _SymEntry) -> str:
    if e.datasheet is not None:
        return e.datasheet
    try:
        blocks = _extract_symbol_blocks(Path(e.path).read_text())
    except (OSError, UnicodeDecodeError):
        return ""
    return _block_property(blocks.get(e.name, ""), "Datasheet")


def _against_its_code(
    hits: list[tuple[NameMatch, _SymEntry]], mpn: str,
) -> StockMatch | None:
    """What to use when the best symbol's footprint is not the package ``mpn``
    ends in; None when it is, or when that cannot be told.

    KiCad's THVD1450DR (D is the SOIC-8, R the reel) names a VSON-8, and its
    DAC8551IxDGK (the VSSOP-8) does too. For the first the THVD1450D beside it is
    right, and is taken; the second has no replacement, so its package is open."""
    best = hits[0][1]
    footprint = _entry_footprint(best)
    name = footprint.partition(":")[2].removeprefix("Texas_")
    if not family_classes(name):
        return None             # no name to judge by
    code = package_code(mpn, _entry_datasheet(best))
    if code is None or code.fits(footprint):
        return None
    said = (f"KiCad's symbol {best.lib}:{best.name} names the footprint {footprint}, but "
            f"{code.code} at the end of {mpn} is another package")
    for how, e in hits[1:]:
        if how.proven and code.fits(_entry_footprint(e)):
            return StockMatch(e, how, conflict=f"{said}; {e.lib}:{e.name} was used instead")
    if not code.certain:
        return None
    return StockMatch(best, NameMatch(INEXACT, hits[0][0].leftover), conflict=said)


def match_stock(entries: tuple[_SymEntry, ...], mpn: str) -> StockMatch | None:
    """Best stock symbol for ``mpn`` (see the module docstring).

    Symbols that tie, or that differ only in KiCad's package tail
    (``LM317_TO3`` / ``LM317_TO-220``), settle nothing when their footprints
    differ: the match is then inexact.
    """
    hits = [(how, e) for e in entries if (how := match_name(e.name, mpn)) is not None]
    if not hits:
        return None
    hits.sort(key=lambda h: (rank(h[0]), f"{h[1].lib}:{h[1].name}"))
    how, best = hits[0]
    if how.proven:
        if fixed := _against_its_code(hits, mpn):
            return fixed
        base = package_marker_base(best.name)
        rivals = [
            e for h, e in hits
            if rank(h) == rank(how) or (base and package_marker_base(e.name) == base)]
        if len({_entry_footprint(e) for e in rivals} - {""}) <= 1 or _norm(
                best.name) == _norm(mpn):
            return StockMatch(best, how)
        return StockMatch(best, NameMatch(INEXACT, how.leftover, how.stub), tuple(rivals))
    for h, e in hits:
        if not h.stub and names_this_package(h.leftover, _entry_footprint(e)):
            return StockMatch(e, NameMatch(PACKING_SUFFIX, h.leftover))
    return StockMatch(best, how, tuple(e for _h, e in hits))


def _match(entries: tuple[_SymEntry, ...], mpn: str) -> Optional[_SymEntry]:
    """The symbol of :func:`match_stock`, whatever its quality."""
    found = match_stock(entries, mpn)
    return found.entry if found else None


def _block_property(block: str, name: str) -> str:
    """Property ``name`` of one symbol block, ``""`` when unset."""
    m = re.search(rf'\(property\s+"{name}"\s+"([^"]*)"', block)
    return m.group(1) if m else ""


def _block_footprint(block: str) -> str:
    return _block_property(block, "Footprint")


def _read_footprint_property(symbol_text: str, symbol_name: str) -> str:
    """Pull the ``Footprint`` property value for ``symbol_name`` from a lib.

    Scans for the named symbol's block then the first ``(property "Footprint"
    "<lib:name>" ...)`` within it. Returns "" when absent/empty.
    """
    blocks = _extract_symbol_blocks(symbol_text)
    block = blocks.get(symbol_name)
    if block is None and blocks:
        block = next(iter(blocks.values()))  # per-symbol file: the only block
    return _block_footprint(block or "")


class KicadBuiltinBackend:
    """``FootprintBackend`` over KiCad's installed stock libraries.

    No network, no key, no API cost. ``available()`` is True when at least one
    installed symbol-library root is found.
    """

    name: str = "kicad_builtin"

    def __init__(
        self, *,
        symbol_roots: Optional[list[Path]] = None,
        footprint_roots: Optional[list[Path]] = None,
    ):
        self._symbol_roots = symbol_roots if symbol_roots is not None else _symbol_roots()
        self._footprint_roots = (
            footprint_roots if footprint_roots is not None
            else _footprint_roots(self._symbol_roots)
        )

    def available(self) -> tuple[bool, str]:
        if not self._symbol_roots:
            return (
                False,
                "no installed KiCad symbol libraries found (set "
                "KICAD_SYMBOL_DIR or install KiCad's libraries)",
            )
        return (True, f"KiCad stock libraries ({len(self._symbol_roots)} root(s))")

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        avail, why = self.available()
        if not avail:
            return FootprintArtifact(ok=False, source=self.name, reason=why)

        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        entries = _build_index(tuple(str(r) for r in self._symbol_roots))
        found = match_stock(entries, query.part_number)
        if found is None:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"part_number": query.part_number},
                reason=f"no KiCad stock symbol matches {query.part_number!r}",
            )

        match = found.entry
        stem = _safe_stem(query.part_number)
        lib_id = found.lib_id

        # --- symbol: copy (symdir) or extract+wrap (legacy) ---------------
        src_text = Path(match.path).read_text()
        warnings: list[str] = []
        try:
            flat = flatten_symbol(Path(match.path), match.name)
        except DerivedSymbolError as exc:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"part_number": query.part_number, "lib_id": lib_id},
                reason=f"KiCad stock symbol {lib_id!r} cannot be used: {exc}")
        fp_id = _read_footprint_property(flat or src_text, match.name)
        sym_path = self._place_symbol(
            match, src_text, flat, out_dir / f"{stem}.kicad_sym", warnings,
            keep_footprint=found.how.proven)

        # --- footprint: pair iff the symbol names a resolvable one, and the
        # match proves the package ----------------------------------------
        mod_path: Path | None = None
        in_place = False
        fp_reason = ""
        candidates = [] if found.how.proven else found.candidate_packages()
        if found.conflict and found.how.proven:
            warnings.append(found.conflict)
        if found.conflict and not found.how.proven:
            fp_reason = found.conflict
        elif candidates:
            fp_reason = _unproven_package(query.part_number, found, candidates)
        elif fp_id and ":" in fp_id:
            mod_src = self._resolve_footprint(fp_id)
            if mod_src is not None:
                mod_path, in_place = self._place_footprint(
                    mod_src, out_dir / f"{stem}.pretty", warnings)
            else:
                fp_reason = f"symbol names footprint {fp_id!r} but it wasn't found in stock libs"
        else:
            fp_reason = "symbol carries no default footprint (generic symbol — pick a package)"

        meta = {
            "lib_id": lib_id,
            "symbol_name": match.name,
            "footprint_id": fp_id,
            "license": _LICENSE,
            "attribution": f"{lib_id} from KiCad stock libraries",
            "matched_via": "kicad_builtin",
            "match_quality": found.how.quality,
            **({"candidates": candidates} if candidates else {}),
            # True when the footprint named is a library's own file, not a copy.
            **({"adopted_in_place": True, "original_of": "library"}
               if in_place else {}),
            **({"warnings": warnings} if warnings else {}),
        }
        return FootprintArtifact(
            ok=True, source=self.name,
            symbol_path=sym_path,
            kicad_mod_path=mod_path,
            raw_metadata=meta,
            reason=fp_reason or None,
        )

    # --- output paths that are somebody's library (SR-3077) -----------------

    def library_roots(self) -> list[Path]:
        """Every root, symbol or footprint, whose files are never written."""
        return [Path(r) for r in (*self._symbol_roots, *self._footprint_roots)]

    def _why_kept(self, dst: Path) -> str | None:
        """Why ``dst`` must not be written, or ``None``. The libraries are only
        listed when there is a file to ask about. A ``.kicad_sym`` that is not
        one symbol is kept wherever it is: replacing it would lose the others."""
        if not dst.is_file():
            return None
        if is_original(dst, library_inodes(self.library_roots())):
            return "is a file of a KiCad library"
        if dst.suffix == ".kicad_sym":
            names = symbol_names(dst)
            if names is None:
                return "is not a symbol library that can be read"
            if len(names) > 1:
                return f"is a library of {len(names)} symbols"
        return None

    def _place_symbol(
        self, match: _SymEntry, src_text: str, flat: str | None, dst: Path,
        warnings: list[str], *, keep_footprint: bool = True,
    ) -> Path | None:
        """Write the matched symbol, ``flat`` when it is a derived one, to
        ``dst``; the file that holds it. Without ``keep_footprint`` the copy
        names no footprint: the symbol's own is for another package.

        When ``dst`` is kept, that is ``dst`` if it is what we would have
        written, else the library file if it holds this symbol alone and whole,
        else none: a consumer reads a part's symbol file as that one symbol."""
        src = Path(match.path)
        if flat is not None:
            data = flat.encode()
        elif match.per_symbol_file:
            data = src.read_bytes()
        else:
            block = _extract_symbol_blocks(src_text).get(match.name, "")
            data = _wrap_single_symbol(block).encode()
        if not keep_footprint:
            data = re.sub(
                rb'(\(property\s+"Footprint"\s+)"[^"]*"', rb'\1""', data, count=1)
        why = self._why_kept(dst)
        if why is None:
            dst.write_bytes(data)
            return dst
        named: Path | None = None
        if dst.read_bytes() == data:
            named = dst
        elif flat is None and symbol_names(src) == [match.name]:
            named = src
        warnings.append(
            f"symbol: {dst} {why} and was not written; this result names "
            + (str(named) if named else
               f"no symbol file (the symbol is '{match.lib}:{match.name}', in {src})")
            + "; choose an out_dir outside the library to get a copy")
        return named

    def _place_footprint(
        self, src: Path, pretty: Path, warnings: list[str],
    ) -> tuple[Path, bool]:
        """Copy ``src`` into ``pretty``: the footprint to name, and whether it
        is a library's own file. When the output path is one, that is the file
        there if it is the same footprint, else ``src`` itself."""
        dst = pretty / f"{src.stem}.kicad_mod"
        why = self._why_kept(dst)
        if why is None:
            pretty.mkdir(exist_ok=True)
            shutil.copyfile(src, dst)
            return dst, False
        named = dst if dst.read_bytes() == src.read_bytes() else src
        warnings.append(
            f"footprint: {dst} {why} and was not written; this result names "
            f"{named}; choose an out_dir outside the library to get a copy")
        return named, True

    def _resolve_footprint(self, fp_id: str) -> Optional[Path]:
        """``lib:name`` → ``<fp_root>/<lib>.pretty/<name>.kicad_mod`` on disk."""
        lib, _, name = fp_id.partition(":")
        if not lib or not name:
            return None
        from silkroute.core.lib_id_policy import check_lib_id, within_library
        check_lib_id(fp_id, what="footprint id")            # SR-2655
        for root in self._footprint_roots:
            cand = root / f"{lib}.pretty" / f"{name}.kicad_mod"
            if cand.is_file():
                return within_library(cand, root / f"{lib}.pretty",
                                      lib_id=fp_id, what="footprint id")
        return None


def _unproven_package(
    mpn: str, found: StockMatch, candidates: list[dict[str, str]],
) -> str:
    """Why an inexact match pairs no footprint, with the packages to pick from."""
    named = ", ".join(f"{c['lib_id']} = {c['footprint_id']}" for c in candidates)
    left = found.how.leftover
    gap = (f"the order code leaves {left!r} open" if found.how.stub
           else f"{left!r} is not a packing code" if left
           else "the number fits several packages")
    own = "" if _entry_footprint(found.entry) else (
        "the symbol carries no default footprint; ")
    return (f"{own}{found.lib_id} matches {mpn!r} by family only ({gap}), so its "
            f"package is not proven; stock candidates: {named}")


def _wrap_single_symbol(block: str) -> str:
    """Wrap one extracted symbol block in a complete ``(kicad_symbol_lib …)``."""
    from silkroute.parts.symbols.generators import (
        GENERATOR_NAME,
        GENERATOR_VERSION,
        KICAD_SYM_VERSION,
    )
    body = (block + "\n") if block.strip() else ""
    return (
        "(kicad_symbol_lib\n"
        f"\t(version {KICAD_SYM_VERSION})\n"
        f'\t(generator "{GENERATOR_NAME}")\n'
        f'\t(generator_version "{GENERATOR_VERSION}")\n'
        + body + ")\n"
    )


__all__ = ["KicadBuiltinBackend", "StockMatch", "match_stock"]
