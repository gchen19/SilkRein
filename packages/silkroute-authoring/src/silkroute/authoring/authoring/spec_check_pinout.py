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
pinout this rule does not mention has not been checked.
"""
from __future__ import annotations

import re
from pathlib import Path

from silkroute.authoring.authoring.spec_check_values import (
    is_positive_supply,
    strip_parts,
)

_TOP_SYMBOL = re.compile(rb'\n\t\(symbol "([^"]+)"')
_FOOTPRINT = re.compile(rb'\(property\s+"Footprint"\s+"([^"]*)"')
_VOLTAGE_TAIL = re.compile(r"[-_ ](?:\d+(?:\.\d+)?V?|\d+V\d+)$", re.IGNORECASE)
_PART_NUMBER = re.compile(r"^(?=.*[A-Z])(?=.*\d)[A-Z0-9][A-Z0-9.+/-]{3,}$")
#: KiCad writes one symbol for a run of order codes: ``x`` for "any", else a separator.
_VARIANT_MARKS = "x-_"


class _Stock:
    """One symbol-library root as it read at ``stamp``: each symbol's package, and the
    rails of the symbols looked at. Reading every header takes about 0.4 s, once."""

    def __init__(self, root: Path, stamp: tuple) -> None:
        self.stamp = stamp
        self.packages: dict[str, str] = {}
        self.rails: dict[str, tuple | None] = {}
        for path in sorted(root.glob("*.kicad_sym")):
            self._read(path)
        for lib in sorted(root.glob("*.kicad_symdir")):       # KiCad 10: a file per symbol
            for path in sorted(lib.glob("*.kicad_sym")):
                self._read(path, lib.stem)

    def _read(self, path: Path, lib: str | None = None) -> None:
        text = path.read_bytes()
        heads = list(_TOP_SYMBOL.finditer(text))
        for m, end in zip(heads, [*(h.start() for h in heads[1:]), len(text)], strict=True):
            own = _FOOTPRINT.search(text, m.end(), end)
            name = m.group(1).decode("utf-8", "replace")
            self.packages[f"{lib or path.stem}:{name}"] = _package(
                own.group(1).decode("utf-8", "replace") if own else "")


_STOCK: dict[Path, _Stock] = {}


def _stock(root: Path) -> _Stock:
    stamp = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                  for p in sorted(root.iterdir()))
    held = _STOCK.get(root)
    if held is None or held.stamp != stamp:
        held = _STOCK[root] = _Stock(root, stamp)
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
    without both."""
    from silkroute.core.authoring.sch.net_roles import is_ground_net
    from silkroute.parts.authoring.symbol_lib import (
        SymbolNotFound,
        extract_symbol_block,
        parse_pins_from_symbol_block,
    )
    try:
        block = extract_symbol_block(lib_id)
    except (SymbolNotFound, ValueError, OSError):
        return None
    pins = [p for p in parse_pins_from_symbol_block(block)
            if p.get("type") in ("power_in", "power_out")]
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
    return [r for r in _default_stock_library_roots() if r.is_dir()][:1]


def pinout_mismatches(circuit) -> list[dict]:
    """``parts.pinout_mismatch`` rows; none where KiCad's libraries are not installed."""
    from silkroute.core.authoring.sch.net_roles import is_ground_net
    strips = [p for p in strip_parts(circuit) if _bases(p)]
    roots = _roots() if strips else []
    if not roots:
        return []
    stock = _stock(roots[0])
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
                       f"and its pads disagree with KiCad's {lib_id}: the symbol has {said}, "
                       f"the spec has {drawn}. Check the datasheet's pinout for this package, "
                       f"then rewire the pads or use \"symbol\": \"{lib_id}\".",
            "refs": [part.ref], "nets": sorted({pads[p] for p in hot + cold})})
    return out
