"""The installed KiCad symbol libraries, looked up by a part's value (#366).

One index for everybody who asks "does KiCad have a symbol for this part, and what are its
pins?": the spec check's pinout rule, the part identity
(:mod:`silkrein.schematic.authoring.part_identity`) and the rule-layout experiments. It holds
where each symbol starts and ends in its file, so the pins of one symbol cost one short read
and not a parse of its library.

A value names a symbol when it IS the symbol's name, or the name up to an order-code suffix:
``MCP1700-3.3`` → ``MCP1700`` → ``MCP1700x-330xxTT``. ``LMR33630`` does not name
``LMR33630ADDA``: the letters that follow may be another package or another part.

A library that cannot be read is one with nothing in it; nothing here raises for a bad file.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

#: KiCad indents a library with one tab; older files and other writers use two spaces.
_TOP_SYMBOL = re.compile(rb'\n(?:\t|  )\(symbol "([^"]+)"')
_FOOTPRINT = re.compile(rb'\(property\s+"Footprint"\s+"([^"]*)"')
_EXTENDS = re.compile(r'\(extends\s+"([^"]+)"')
_NUMBER = re.compile(r'\(number\s+"([^"]*)"')
_PROPERTY = re.compile(r'\(property\s+"([^"]+)"\s+"((?:[^"\\]|\\.)*)"')
_VOLTAGE_TAIL = re.compile(r"[-_ ](?:\d+(?:\.\d+)?V?|\d+V\d+)$", re.IGNORECASE)
_PART_NUMBER = re.compile(r"^(?=.*[A-Z])(?=.*\d)[A-Z0-9][A-Z0-9.+/-]{3,}$")
#: KiCad writes one symbol for a run of order codes: ``x`` for "any", else a separator.
_VARIANT_MARKS = "x-_"
#: The same package under the name this repo's footprint catalog, or an older KiCad, gives it.
_PACKAGE_ALIAS = {"SOT-23-3": "SOT-23", "SOT-223-3_TABPIN2": "SOT-223", "SOT-223-3": "SOT-223"}


@dataclass(frozen=True)
class StockPin:
    """One pin of a symbol: its name, KiCad electrical type and unit."""

    name: str
    type: str
    unit: int


@dataclass(frozen=True)
class _Place:
    path: Path
    start: int
    end: int
    package: str


def parse_pins(block: str) -> dict[str, StockPin]:
    """``{pad: StockPin}`` of a symbol block, as KiCad draws it (body style 1)."""
    from silkrein.parts.authoring.symbol_lib import (
        parse_pin_units,
        parse_pins_from_symbol_block,
        select_body_style,
    )
    drawn = select_body_style(block)
    units = parse_pin_units(drawn)
    return {str(p["number"]): StockPin(str(p.get("name") or ""), str(p.get("type") or ""),
                                       units.get(str(p["number"]), 1))
            for p in parse_pins_from_symbol_block(drawn)}


def properties_of(block: str) -> dict[str, str]:
    """``{name: value}`` of a symbol block's properties; the first of a name wins."""
    out: dict[str, str] = {}
    for name, value in _PROPERTY.findall(block):
        out.setdefault(name, value)
    return out


class StockIndex:
    """The symbol-library roots as they read at ``stamp``. A library in two roots is the
    first one's, as when the build looks a symbol up. Reading every header takes about
    0.4 s, once."""

    def __init__(self, roots: Iterable[Path], stamp: tuple) -> None:
        self.stamp = stamp
        self._at: dict[str, _Place] = {}
        self._pins: dict[str, dict[str, StockPin]] = {}
        self._pads: dict[str, frozenset[str]] = {}
        self._props: dict[str, dict[str, str]] = {}
        self._by_head: dict[str, list[str]] = {}
        taken: set[str] = set()
        for root in roots:
            own = {p.stem: [p] for p in sorted(root.glob("*.kicad_sym"))}
            for lib in sorted(root.glob("*.kicad_symdir")):   # KiCad 10: a file per symbol
                own.setdefault(lib.stem, sorted(lib.glob("*.kicad_sym")))
            for name in own.keys() - taken:
                for path in own[name]:
                    self._read(path, name)
            taken |= own.keys()
        self._at = dict(sorted(self._at.items(), key=lambda kv: kv[0].partition(":")[0]))
        for lib_id in self._at:
            head = _bare(lib_id.partition(":")[2])[:4]
            self._by_head.setdefault(head, []).append(lib_id)

    def _read(self, path: Path, lib: str) -> None:
        try:
            text = path.read_bytes()
        except OSError:
            return
        heads = list(_TOP_SYMBOL.finditer(text))
        ends = [*(h.start() for h in heads[1:]), len(text)]
        for m, end in zip(heads, ends, strict=False):         # no head, one end
            own = _FOOTPRINT.search(text, m.end(), end)
            name = m.group(1).decode("utf-8", "replace")
            self._at.setdefault(f"{lib}:{name}", _Place(
                path, m.start(), end,
                package_name(own.group(1).decode("utf-8", "replace") if own else "")))

    def __contains__(self, lib_id: str) -> bool:
        return lib_id in self._at

    def __iter__(self):
        return iter(self._at)

    def package(self, lib_id: str) -> str:
        """The bare package name of the symbol's own footprint, ``""`` when it has none."""
        return self._at[lib_id].package if lib_id in self._at else ""

    def _chain(self, lib_id: str) -> list[str]:
        """The symbol's block, then its parent's when it is derived (``extends``)."""
        out: list[str] = []
        lib = lib_id.partition(":")[0]
        while lib_id in self._at and len(out) < 6:
            at = self._at[lib_id]
            try:
                with at.path.open("rb") as fh:
                    fh.seek(at.start)
                    out.append(fh.read(at.end - at.start).decode("utf-8", "replace"))
            except OSError:
                break
            parent = _EXTENDS.search(out[-1])
            if parent is None:
                break
            lib_id = f"{lib}:{parent.group(1)}"
        return out

    def pins(self, lib_id: str) -> dict[str, StockPin]:
        """``{pad: StockPin}``; ``{}`` for a symbol that is not there or cannot be read."""
        if lib_id not in self._pins:
            chain = self._chain(lib_id)
            try:
                self._pins[lib_id] = parse_pins(chain[-1].strip("\n")) if chain else {}
            except Exception:          # somebody else's file: nothing to compare with
                self._pins[lib_id] = {}
        return self._pins[lib_id]

    def pads(self, lib_id: str) -> frozenset[str]:
        """The pad numbers of a symbol, without the cost of parsing its pins: for a caller
        that sifts hundreds of symbols."""
        if lib_id not in self._pads:
            chain = self._chain(lib_id)
            self._pads[lib_id] = frozenset(_NUMBER.findall(chain[-1]) if chain else ())
        return self._pads[lib_id]

    def properties(self, lib_id: str) -> dict[str, str]:
        """The symbol's properties, with its parent's where it has none of its own."""
        if lib_id not in self._props:
            out: dict[str, str] = {}
            for block in self._chain(lib_id):
                for name, value in properties_of(block).items():
                    out.setdefault(name, value)
            self._props[lib_id] = out
        return self._props[lib_id]

    def named(self, base: str) -> list[str]:
        """The symbols ``base`` names (see the module docstring), in any package."""
        n = len(base)
        return [lib_id for lib_id in self._by_head.get(_bare(base)[:4], ())
                if (name := lib_id.partition(":")[2])[:n].upper() == base
                and (len(name) == n or name[n] in _VARIANT_MARKS)]

    def family(self, base: str) -> list[str]:
        """The symbols whose name starts with ``base``, or that ``base`` starts with up to
        its order code. Good enough to say what KIND of part it is, never for its pins."""
        key = _bare(base)
        if len(key) < 5 or not re.search(r"\d", key):
            return []
        names = [(lib_id, _bare(lib_id.partition(":")[2]))
                 for lib_id in self._by_head.get(key[:4], ())]
        longer = [lib_id for lib_id, name in names
                  if name.startswith(key) or _stands_for(lib_id.partition(":")[2], key)]
        shorter = [(len(name), lib_id) for lib_id, name in names
                   if len(name) >= 5 and key.startswith(name) and not key[len(name)].isdigit()
                   ] if not longer else []
        most = max((n for n, _lib in shorter), default=0)
        return longer or [lib_id for n, lib_id in shorter if n == most]

    def fits_package(self, lib_id: str, footprint: str) -> bool:
        """The symbol is drawn for the package of ``footprint``, by name: its own footprint
        is that package or, when it has none, one of its footprint filters allows it."""
        package = package_name(footprint)
        own = self.package(lib_id)
        if not package:
            return False
        if own:
            return same_package(own, package)
        filters = self.properties(lib_id).get("ki_fp_filters", "").upper().split()
        return any(_filter_allows(f, package) for f in filters)

    def candidates(self, base: str, footprint: str) -> list[str]:
        """The symbols ``base`` names that are drawn for the package of ``footprint``."""
        return [lib_id for lib_id in self.named(base) if self.fits_package(lib_id, footprint)]


def _bare(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def _stands_for(name: str, key: str) -> bool:
    """``STM32F103C8Tx`` stands for ``STM32F103C8T6``: each ``x`` is any one character."""
    if "x" not in name or len(name) < 6:
        return False
    literal = "".join("." if c == "x" else c.upper() for c in name if c.isalnum())
    return re.fullmatch(literal, key) is not None


def _filter_allows(pattern: str, package: str) -> bool:
    """``SOIC*3.9x4.9mm*P1.27mm*`` allows the bare ``SOIC-8`` as well as the full name."""
    pattern = pattern.rpartition(":")[2]
    head = pattern.partition("*")[0]
    if _NUMBERED.match(package) and not re.search(r"\d", pattern):
        return False                    # ``SOT*``: which one, it does not say
    if fnmatchcase(package, pattern):
        return True
    sized = not _NUMBERED.match(package) or re.search(r"\d", head)
    return len(head) >= 3 and bool(sized) and fnmatchcase(package, head + "*")


#: Families whose number names the package: a SOT-23 is no small SOT-223.
_NUMBERED = re.compile(r"(SOT|SC|SOD|TO|DO|TSOT)[-_]?\d")


def package_name(footprint: str) -> str:
    """``Package_TO_SOT_SMD:SOT-23-3`` → ``SOT-23``."""
    bare = str(footprint or "").rpartition(":")[2].upper()
    return _PACKAGE_ALIAS.get(bare, bare)


def same_package(own: str, package: str) -> bool:
    """KiCad adds the body size after an underscore: ``SOIC-8`` is its
    ``SOIC-8_3.9x4.9mm_P1.27mm``, and not its ``SOIC-8-1EP_…``."""
    return own == package or own.startswith(package + "_") or package.startswith(own + "_")


def part_numbers(value: str | None, mpn: str | None = None) -> list[str]:
    """The part numbers a stock symbol may be named after: the value and the MPN, each as
    written and without a voltage suffix. Empty for ``MCU`` or ``1k``."""
    out = []
    for raw in (value, mpn):
        name = str(raw or "").strip().upper()
        out += [b for b in (name, _VOLTAGE_TAIL.sub("", name)) if _PART_NUMBER.match(b)]
    return list(dict.fromkeys(out))


def voltage_variants(lib_ids: list[str], base: str, value: str) -> list[str]:
    """Of ``lib_ids`` named after ``base``, those of the voltage ``value`` states (``3.3`` →
    ``33`` in ``-330xxTT``); all of them when it states none."""
    volts = re.sub(r"\D", "", str(value or "").upper().partition(base)[2])
    if not volts:
        return list(lib_ids)
    says = re.compile(rf"(?<!\d){volts}")
    tails = {lib_id: lib_id.partition(":")[2].upper().partition(base)[2] for lib_id in lib_ids}
    return [lib_id for lib_id in lib_ids
            if says.search(re.sub(r"(?<=\d)[.VP](?=\d)", "", tails[lib_id]))]


def variant_volts(lib_id: str) -> str | None:
    """The voltage variant a symbol's name states: ``AMS1117-3.3`` and ``MCP1700x-330xxTT`` →
    ``3.3``, ``LM2596S-ADJ`` → ``ADJ``; ``None`` when it states none."""
    m = re.search(r"[-_](ADJ|\d{1,2}(?:\.\d+)?|\d{3})(?=V?(?:[xX_-]|$))",
                  lib_id.partition(":")[2])
    if m is None or m[1] == "ADJ":
        return m and m[1]
    volts = float(m[1]) / (100 if len(m[1]) == 3 and m[1].isdigit() else 1)
    return f"{volts:g}"


_INDEX: dict[tuple, StockIndex] = {}


def _listing(root: Path) -> tuple:
    """What tells one state of ``root`` from another; ``()`` when it cannot be listed."""
    try:
        return tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                     for p in sorted(root.iterdir()))
    except OSError:
        return ()


def stock_roots() -> list[Path]:
    """The installed symbol-library roots; empty where KiCad's libraries are not."""
    from silkrein.parts.authoring.symbol_lib import _default_stock_library_roots
    return [r for r in dict.fromkeys(_default_stock_library_roots()) if r.is_dir()]


def stock_index(roots: list[Path] | None = None) -> StockIndex:
    """The index of ``roots`` (:func:`stock_roots` by default) as they read now."""
    roots = stock_roots() if roots is None else roots
    key, stamp = tuple(roots), tuple(_listing(r) for r in roots)
    held = _INDEX.get(key)
    if held is None or held.stamp != stamp:
        held = _INDEX[key] = StockIndex(roots, stamp)
    return held


def pads_by_ref(nets: Iterable[tuple[str, Iterable]]) -> dict[str, dict[str, str]]:
    """``{ref: {pad: net name}}`` from ``(name, nodes)`` pairs."""
    out: dict[str, dict[str, str]] = {}
    for name, nodes in nets:
        for ref, pad in nodes:
            out.setdefault(str(ref), {})[str(pad)] = str(name)
    return out


def described(pins: Mapping[str, StockPin]) -> str:
    """``1=GND, 2=VO, 3=VI`` in pad order."""
    order = sorted(pins, key=lambda p: (not p.isdigit(), int(p) if p.isdigit() else 0, p))
    return ", ".join(f"{p}={pins[p].name}" for p in order)
