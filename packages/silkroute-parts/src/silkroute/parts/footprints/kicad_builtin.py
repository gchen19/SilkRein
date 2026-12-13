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
KiCad symbol names frequently fold the package suffix into the name
(``NE555P``, ``ATmega328P-AU``) while an MPN may carry a different suffix
(``LM358DR``). So matching is normalized (lower-case, alnum-only) with three
tiers: exact, then symbol-name-is-a-prefix-of-MPN (``LM358`` ⊂ ``LM358DR``),
then MPN-is-a-prefix-of-symbol-name (``LM358`` ⊂ ``LM358DR``). Closest length
wins; ties break deterministically by ``lib:name``.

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
from silkroute.parts.symbols.derived import DerivedSymbolError, flatten_symbol
from silkroute.parts.symbols.generators import _extract_symbol_blocks

_LICENSE = "CC-BY-SA-4.0 WITH KiCad-Libraries-Exception"
_MIN_MATCH_LEN = 3  # normalized symbol-name length floor (avoid trivial hits)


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


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _safe_stem(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s or "").strip("_") or "part"


@dataclass(frozen=True)
class _SymEntry:
    lib: str
    name: str
    path: str          # per-symbol file (symdir) OR monolithic legacy lib
    per_symbol_file: bool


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
            for name in blocks:
                entries.append(_SymEntry(lib, name, str(legacy), False))
    return tuple(entries)


def _wildcard_pattern(sym_norm: str) -> str:
    """Regex for a KiCad symbol name where ``x`` is a single-char wildcard.

    KiCad folds part-variant characters into the symbol name as a lowercase
    ``x`` placeholder (``STM32F103C8Tx`` covers ``…T6``/``…T7``, ``STM32F100C8Tx``,
    etc.). Each ``x`` becomes ``.`` (one char); everything else is literal.
    """
    return "".join("." if ch == "x" else re.escape(ch) for ch in sym_norm)


def _match(entries: tuple[_SymEntry, ...], mpn: str) -> Optional[_SymEntry]:
    """Best symbol for ``mpn`` (see module docstring for the matching rule)."""
    target = _norm(mpn)
    if not target:
        return None
    best: Optional[tuple[tuple[int, int], str, _SymEntry]] = None
    for e in entries:
        n = _norm(e.name)
        if len(n) < _MIN_MATCH_LEN:
            continue
        if n == target:
            score = (0, 0)
        elif target.startswith(n):           # symbol name ⊂ MPN (LM358 ⊂ LM358DR)
            score = (1, len(target) - len(n))
        elif n.startswith(target) and len(target) >= 4:  # MPN ⊂ symbol name
            score = (2, len(n) - len(target))
        elif "x" in n and len(n) >= 6 and n.count("x") <= 3:
            # Wildcard tier (lowest priority — only fires when the literal
            # tiers all missed). KiCad's `x` variant placeholder matches any
            # single MPN char: symbol `STM32F103C8Tx` ↔ MPN `STM32F103C8T6`.
            pat = _wildcard_pattern(n)
            if re.fullmatch(pat, target):
                score = (3, 0)
            elif re.match(pat + r"$", target[: len(n)]) and len(target) >= len(n):
                score = (3, len(target) - len(n))  # wildcard-symbol ⊂ MPN
            else:
                continue
        else:
            continue
        key = (score, f"{e.lib}:{e.name}")
        if best is None or key < (best[0], best[1]):
            best = (score, f"{e.lib}:{e.name}", e)
    return best[2] if best else None


def _read_footprint_property(symbol_text: str, symbol_name: str) -> str:
    """Pull the ``Footprint`` property value for ``symbol_name`` from a lib.

    Scans for the named symbol's block then the first ``(property "Footprint"
    "<lib:name>" ...)`` within it. Returns "" when absent/empty.
    """
    blocks = _extract_symbol_blocks(symbol_text)
    block = blocks.get(symbol_name)
    if block is None and blocks:
        block = next(iter(blocks.values()))  # per-symbol file: the only block
    if not block:
        return ""
    m = re.search(r'\(property\s+"Footprint"\s+"([^"]*)"', block)
    return m.group(1) if m else ""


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
        match = _match(entries, query.part_number)
        if match is None:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"part_number": query.part_number},
                reason=f"no KiCad stock symbol matches {query.part_number!r}",
            )

        stem = _safe_stem(query.part_number)
        lib_id = f"{match.lib}:{match.name}"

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
        sym_path = self._place_symbol(
            match, src_text, flat, out_dir / f"{stem}.kicad_sym", warnings)

        # --- footprint: pair iff the symbol names a resolvable one --------
        fp_id = _read_footprint_property(flat or src_text, match.name)
        mod_path: Path | None = None
        in_place = False
        fp_reason = ""
        if fp_id and ":" in fp_id:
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
        warnings: list[str],
    ) -> Path | None:
        """Write the matched symbol, ``flat`` when it is a derived one, to
        ``dst``; the file that holds it.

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


__all__ = ["KicadBuiltinBackend"]
