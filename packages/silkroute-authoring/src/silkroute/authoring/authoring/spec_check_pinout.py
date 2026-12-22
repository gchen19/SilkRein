"""``parts.pinout_mismatch`` — a strip whose pads disagree with the part's stock symbol (#366).

An IC drawn as ``Connector_Generic:Conn_*`` has no pin names, so nothing on the sheet or in
ERC can say that pad 1 is wired as the wrong pin. KiCad's stock libraries know the pinout of
many such parts. The rule compares, and speaks only when the answer needs no guess:

* the part's value (or MPN) IS a stock symbol's name, or the name up to an order-code
  suffix: ``MCP1700-3.3`` → ``MCP1700`` → ``MCP1700x-330xxTT``;
* the symbol's own footprint is the package the spec uses, by name;
* every stock symbol that passes both agrees on which pads are ground and which are supply;
* and the spec has them crossed: a stock ground pad on a positive supply net AND a stock
  supply pad on a ground net.

Anything less (another package, a family whose variants differ, one odd pin) is silent: a
pinout this rule does not mention has not been checked. A library that cannot be read is
one with nothing to compare; it never stops the rest of the spec check.
"""
from __future__ import annotations

import re
from pathlib import Path

from silkroute.authoring.authoring.spec_check_values import (
    is_positive_supply,
    strip_parts,
)

#: KiCad indents a library with one tab; older files and other writers use two spaces.
_TOP_SYMBOL = re.compile(rb'\n(?:\t|  )\(symbol "([^"]+)"')
_FOOTPRINT = re.compile(rb'\(property\s+"Footprint"\s+"([^"]*)"')
_VOLTAGE_TAIL = re.compile(r"[-_ ](?:\d+(?:\.\d+)?V?|\d+V\d+)$", re.IGNORECASE)
_PART_NUMBER = re.compile(r"^(?=.*[A-Z])(?=.*\d)[A-Z0-9][A-Z0-9.+/-]{3,}$")
#: KiCad writes one symbol for a run of order codes: ``x`` for "any", else a separator.
_VARIANT_MARKS = "x-_"


class _Stock:
    """The symbol-library roots as they read at ``stamp``: each symbol's package, and the
    rails of the symbols looked at. A library in two roots is the first one's, as when the
    build looks a symbol up. Reading every header takes about 0.4 s, once."""

    def __init__(self, roots: list[Path], stamp: tuple) -> None:
        self.stamp = stamp
        self.packages: dict[str, str] = {}
        self.rails: dict[str, tuple | None] = {}
        taken: set[str] = set()
        for root in roots:
            own = {p.stem: [p] for p in sorted(root.glob("*.kicad_sym"))}
            for lib in sorted(root.glob("*.kicad_symdir")):   # KiCad 10: a file per symbol
                own.setdefault(lib.stem, sorted(lib.glob("*.kicad_sym")))
            for name in own.keys() - taken:
                for path in own[name]:
                    self._read(path, name)
            taken |= own.keys()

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
            self.packages[f"{lib}:{name}"] = _package(
                own.group(1).decode("utf-8", "replace") if own else "")


_STOCK: dict[tuple, _Stock] = {}


def _listing(root: Path) -> tuple:
    """What tells one state of ``root`` from another; ``()`` when it cannot be listed."""
    try:
        return tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                     for p in sorted(root.iterdir()))
    except OSError:
        return ()


def _stock(roots: list[Path]) -> _Stock:
    key, stamp = tuple(roots), tuple(_listing(r) for r in roots)
    held = _STOCK.get(key)
    if held is None or held.stamp != stamp:
        held = _STOCK[key] = _Stock(roots, stamp)
    return held


def _bases(part) -> list[str]:
    """The part numbers a stock symbol may be named after."""
    said = [part.value, (part.properties or {}).get("MPN")]
    out = []
    for raw in said:
        name = str(raw or "").strip().upper()
        out += [b for b in (name, _VOLTAGE_TAIL.sub("", name)) if _PART_NUMBER.match(b)]
    return list(dict.fromkeys(out))


def _candidates(base: str, package: str, stock: _Stock) -> list[str]:
    n = len(base)
    out = []
    for lib_id, own in stock.packages.items():
        name = lib_id.partition(":")[2]
        if _same_package(own, package) and name[:n].upper() == base \
                and (len(name) == n or name[n] in _VARIANT_MARKS):
            out.append(lib_id)
    return out


def _package(footprint: str) -> str:
    bare = str(footprint or "").rpartition(":")[2].upper()
    return "SOT-23" if bare == "SOT-23-3" else bare


def _same_package(own: str, package: str) -> bool:
    """KiCad adds the body size after an underscore: ``SOIC-8`` is its
    ``SOIC-8_3.9x4.9mm_P1.27mm``, and not its ``SOIC-8-1EP_…``."""
    return own == package or own.startswith(package + "_")


def _rails(lib_id: str) -> tuple[frozenset, frozenset, tuple] | None:
    """``(ground pads, supply pads, ((pad, name), …))`` of a stock symbol; ``None`` for one
    without both, or one that cannot be read."""
    from silkroute.core.authoring.sch.net_roles import is_ground_net
    from silkroute.parts.authoring.symbol_lib import (
        extract_symbol_block,
        parse_pins_from_symbol_block,
    )
    try:
        pins = [p for p in parse_pins_from_symbol_block(extract_symbol_block(lib_id))
                if p.get("type") in ("power_in", "power_out")]
    except Exception:              # somebody else's file: nothing to compare with
        return None
    ground = frozenset(str(p["number"]) for p in pins if is_ground_net(p["name"]))
    supply = frozenset(str(p["number"]) for p in pins
                       if not is_ground_net(p["name"])
                       and not str(p["name"]).upper().startswith(("V-", "VEE", "-")))
    if not ground or not supply:
        return None
    return ground, supply, tuple(sorted((str(p["number"]), str(p["name"])) for p in pins))


def _stock_rails(part, stock: _Stock) -> tuple | None:
    """``(lib_id, rails)`` when the stock symbols for ``part`` agree, else ``None``."""
    package = _package(part.footprint)
    for base in _bases(part) if package else ():
        found = []
        for lib_id in _candidates(base, package, stock):
            if lib_id not in stock.rails:
                stock.rails[lib_id] = _rails(lib_id)
            found.append((lib_id, stock.rails[lib_id]))
        if not found:
            continue
        # name the variant with the part's own voltage (3.3 → 33 in ``-330xxTT``)
        volts = re.sub(r"\D", "", str(part.value).upper().partition(base)[2])
        found.sort(key=lambda row: volts not in row[0].upper().partition(base)[2])
        agree = len({r and r[:2] for _lib_id, r in found}) == 1
        return found[0] if agree and found[0][1] else None
    return None


def _roots() -> list[Path]:
    from silkroute.parts.authoring.symbol_lib import _default_stock_library_roots
    return [r for r in dict.fromkeys(_default_stock_library_roots()) if r.is_dir()]


def pinout_mismatches(circuit) -> list[dict]:
    """``parts.pinout_mismatch`` rows; none where KiCad's libraries are not installed."""
    from silkroute.core.authoring.sch.net_roles import is_ground_net
    strips = [p for p in strip_parts(circuit) if _bases(p)]
    roots = _roots() if strips else []
    if not roots:
        return []
    stock = _stock(roots)
    nets_of: dict[str, dict[str, str]] = {}
    for net in circuit.nets:
        for ref, pad in net.nodes:
            nets_of.setdefault(ref, {})[str(pad)] = net.name
    out: list[dict] = []
    for part in strips:
        known = _stock_rails(part, stock)
        if known is None:
            continue
        lib_id, (ground, supply, names) = known
        pads = nets_of.get(part.ref, {})
        hot = sorted(p for p in ground if is_positive_supply(pads.get(p, "")))
        cold = sorted(p for p in supply if is_ground_net(pads.get(p)))
        if not hot or not cold:
            continue
        said = ", ".join(f"{pad}={name}" for pad, name in names)
        drawn = ", ".join(f"{pad} on {pads[pad]!r}" for pad, _n in names if pad in pads)
        out.append({
            "rule": "parts.pinout_mismatch",
            "message": f"{part.ref} ({part.value}, {part.footprint}) is drawn as a plain strip "
                       f"and its pads disagree with the library symbol {lib_id}: it has {said}, "
                       f"the spec has {drawn}. Check the datasheet's pinout for this package, "
                       f"then rewire the pads or use \"symbol\": \"{lib_id}\".",
            "refs": [part.ref], "nets": sorted({pads[p] for p in hot + cold})})
    return out
