"""Which level a boot strap is held at, and whether the part boots from it (#866).

:func:`strap_level` follows a strap pin's net through fitted series parts to the rails
that hold it, and compares the level with :data:`_BOOT_LEVELS`. The table holds only
levels the vendor's datasheet states without a condition this netlist cannot see; a
part or pin that is not in it is ``undecided``, never a finding.

**The rows are not yet verified.** They were written without the documents at hand: the
sections named beside each row say where the level should be confirmed, not that it was.
Until someone has read them, treat a ``wrong_level`` finding as a prompt to check the
datasheet.

``status``: ``ok`` | ``wrong_level`` | ``floating`` | ``undecided``.
"""
from __future__ import annotations

import re as _re
from dataclasses import dataclass

from silkrein.core.component_values import parse_value

from .connector_protection import _is_test_point, _prefix
from .control_level import HIGH, LOW
from .graph import NetGraph, _is_dnp

_ANY = "any"
_MAX_SERIES = 3
#: a divider counts as a level outside the middle half of the supply
_DIVIDER_LOW, _DIVIDER_HIGH = 0.25, 0.75


@dataclass(frozen=True)
class _Row:
    """``run``: the level a normal boot needs, ``_ANY`` when either boots, None when it
    depends on something the netlist does not show. ``internal``: the part's own pull."""
    part: _re.Pattern
    pin: _re.Pattern
    run: str | None
    internal: str | None
    says: str           # what the other level does, or why the level does not decide


# The original ESP32, not the S / C / H / P series: their straps differ.
_ESP32 = _re.compile(r"^(?!.*ESP32-?[SCHP]\d).*ESP32", _re.DOTALL)
_ESP32_WROOM = _re.compile(r"^(?!.*ESP32-?[SCHP]\d).*ESP32-WROOM", _re.DOTALL)
_S3, _C3 = _re.compile(r"ESP32-?S3"), _re.compile(r"ESP32-?C3")


def _gpio(n: str) -> _re.Pattern:
    return _re.compile(rf"(?:GPIO|IO)(?:{n})")


#: First match wins. Matched on value, symbol and description, upper case.
_BOOT_LEVELS: tuple[_Row, ...] = (
    # ST AN2606 and each family's reference manual, "Boot configuration": BOOT0 = 0
    # selects main flash. Not listed: STM32G0 / C0 / U0 (an option bit ignores the pin
    # by default), the newer and the multi-core families. BOOT0 has no pull of its own
    # to rely on; ST's hardware guides (AN2586, AN4080, AN4488) draw a 10k to ground.
    _Row(_re.compile(r"STM32(?:F[0-47]|G4|L[014]|H7(?![RS]))"), _re.compile(r"BOOT0"), LOW, None,
         "the ROM bootloader (or SRAM) starts instead of the program in flash"),
    # ESP32 Series Datasheet, "Strapping Pins", boot mode table: SPI boot needs
    # GPIO0 = 1 (default pull-up); GPIO0 = 0 is download mode.
    _Row(_ESP32, _gpio("0"), HIGH, HIGH, "the ESP32 enters download mode at every reset"),
    # Same section, "Voltage of internal LDO (VDD_SDIO)": MTDI = 0 is 3.3 V (default
    # pull-down), MTDI = 1 is 1.8 V. The WROOM modules carry 3.3 V flash.
    _Row(_ESP32_WROOM, _re.compile(r"(?:GPIO|IO)12|MTDI"), LOW, LOW,
         "the flash supply becomes 1.8 V and the module's 3.3 V flash does not start, "
         "unless the VDD_SDIO eFuses are burnt"),
    _Row(_ESP32, _re.compile(r"(?:GPIO|IO)12|MTDI"), None, LOW,
         "high selects a 1.8 V flash supply: right only for 1.8 V flash or burnt eFuses"),
    # Same section: GPIO2 is read only when GPIO0 is low; MTDO and GPIO5 set the boot
    # log and the SDIO slave timing.
    _Row(_ESP32, _gpio("2"), _ANY, LOW, "read only when GPIO0 is low"),
    _Row(_ESP32, _re.compile(r"(?:GPIO|IO)(?:5|15)|MTDO"), _ANY, HIGH,
         "sets the boot log and the SDIO timing, not the boot source"),
    # ESP32-S3 Series Datasheet, "Strapping Pins": SPI boot needs GPIO0 = 1 (default
    # weak pull-up). GPIO46 is read only when GPIO0 is low. GPIO3 picks the JTAG source.
    # GPIO45 picks the VDD_SPI voltage (default pull-down: 3.3 V).
    _Row(_S3, _gpio("0"), HIGH, HIGH, "the ESP32-S3 enters download mode at every reset"),
    _Row(_S3, _gpio("46"), _ANY, LOW, "read only when GPIO0 is low"),
    _Row(_S3, _gpio("3"), _ANY, None, "picks the JTAG source, not the boot source"),
    _Row(_S3, _gpio("45"), None, LOW,
         "high selects a 1.8 V flash supply: right only for 1.8 V flash or burnt eFuses"),
    # ESP32-C3 Series Datasheet, "Strapping Pins": SPI boot needs GPIO9 = 1 (default
    # weak pull-up). GPIO8 is read only when GPIO9 is low.
    _Row(_C3, _gpio("9"), HIGH, HIGH, "the ESP32-C3 enters download mode at every reset"),
    _Row(_C3, _gpio("8"), _ANY, None, "read only when GPIO9 is low"),
    # RP2040 Datasheet, "Bootrom": the flash chip select held low at reset is BOOTSEL,
    # the USB bootloader. The pad's pull-up is on at reset.
    _Row(_re.compile(r"RP2040"), _re.compile(r"QSPI_SS(?:_N)?|BOOTSEL"), HIGH, HIGH,
         "the RP2040 enters the USB bootloader at every reset"),
)


def _row(comp: dict, pin_name: str) -> _Row | None:
    from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments
    blob = " ".join(str(comp.get(k) or "") for k in ("value", "lib_id", "description")).upper()
    names = normalize_pin_segments(pin_name)
    return next((r for r in _BOOT_LEVELS
                 if r.part.search(blob) and any(map(r.pin.fullmatch, names))), None)


#: Net names that count as a rail/ground tie (hard strap or pull target).
#: Mirrors ``impedance._POWER_NET_RE`` — kept local so sibling-private churn
#: there can't silently change lint semantics.
_STRAP_RAIL_RE = _re.compile(
    r"^(GND|GNDA|AGND|DGND|PGND|VCC|VDD|VSS|VBUS|VBAT|VBATT|VIN|VOUT|VREF|"
    r"[+\-]?\d+V\d*|[+\-]\d*V\d*)", _re.IGNORECASE,
)

# Symbol-set classification (netlist ``lib_id`` — parse_kicad_netlist_xml
# extracts libsource; NetGraph.from_circuit passes the spec symbol). The sets
# mirror sch_gd/layer2_templates/por_rc.py's measured allow-lists; duplicated
# rather than imported so analysis/ stays independent of the authoring stack.
_STRAP_R_PARTS = frozenset({"R", "R_Small", "R_US"})
_STRAP_C_PARTS = frozenset({"C", "C_Small", "C_Polarized"})
_STRAP_L_PARTS = frozenset({
    "L", "L_Small", "L_Ferrite", "FerriteBead", "Ferrite_Bead",
    "FerriteBead_Small", "Ferrite_Bead_Small",
})


def _strap_part_class(comp: dict, connected_pins: int) -> str:
    """'R'/'C'/'L'/'LED'/'SW'/'SELECT' (jumper/connector)/'IC'/'OTHER'."""
    lib_id = comp.get("lib_id") or ""
    lib, _, part = lib_id.partition(":")
    pu = part.upper()
    if part in _STRAP_R_PARTS:
        return "R"
    if part in _STRAP_C_PARTS:
        return "C"
    if part in _STRAP_L_PARTS:
        return "L"
    if pu.startswith("LED"):
        return "LED"
    if lib == "Switch" or pu.startswith("SW"):
        return "SW"
    if lib.startswith(("Connector", "Jumper")) or _re.search(
            r"JUMPER|CONN|HDR|PORT|\bJP", pu):
        return "SELECT"
    if not lib_id:
        # No symbol info (older netlist export): fall back to refdes prefix.
        ref = comp.get("ref") or ""
        for prefix, klass in (("LED", "LED"), ("SW", "SW"), ("JP", "SELECT"),
                              ("R", "R"), ("C", "C"), ("L", "L"),
                              ("J", "SELECT"), ("D", "LED")):
            if ref.startswith(prefix):
                return klass
    return "IC" if connected_pins >= 3 else "OTHER"


_GROUND_RE = _re.compile(r"^(?:[ADPE]?GND|VSS|0V(?!\d))", _re.IGNORECASE)
_NEGATIVE_RE = _re.compile(r"^(?:-|VREF)", _re.IGNORECASE)


def _rail_level(graph: NetGraph, net: str, ref: str) -> str | None:
    """The level of ``net`` when it is a rail: by a supply pin of ``ref`` or a supply
    output on it, else by its name. None when it is no rail, or its level is unclear."""
    supply = [n for n in graph.nodes_on(net) if (n.get("pintype") or "").startswith("power_")
              and (n["ref"] == ref or n["pintype"].startswith("power_out"))]
    bare = net.rsplit("/", 1)[-1]
    if _GROUND_RE.match(bare) or any(_GROUND_RE.match(n.get("pinfunction") or "") for n in supply):
        return LOW
    if _NEGATIVE_RE.match(bare):
        return None
    return HIGH if supply or _STRAP_RAIL_RE.match(bare) else None


#: pin types that set a net's level against a weak pull. An open-collector output can
#: only pull one way, but that way may be the one the internal pull works against. A
#: ``power_out`` pin seldom gets here: ``_rail_level`` reads its net as a supply first.
_DRIVES = frozenset({"output", "bidirectional", "tri_state", "open_collector",
                     "open_emitter", "power_out"})
#: those of them that beat a fitted pull resistor too (#996). An open-collector or
#: open-emitter output beside a pull is wired-OR: released, the pull holds the net. A
#: bidirectional pin is an input until somebody sets it up. Neither changes a pulled strap.
_BEATS_A_PULL = frozenset({"output", "tri_state"})
#: no type at all is what a graph built from a spec has on every pin
_UNKNOWN_TYPE = frozenset({"", "unspecified"})
#: a part with three pins or more is an ``IC`` to :func:`_strap_part_class`; these are not
_NO_CHIP = frozenset({"R", "RN", "RV", "C", "CN", "CON", "L", "FB", "D", "LED", "F", "J", "P",
                      "JP", "X", "Y", "Q", "S", "SW", "K", "BTN", "TP"})
_CHIP_SELECT = _re.compile(r"N?CS(?:_?N)?|CE")


class _Holds:
    """What a net's resistors and open contacts hold it at."""

    def __init__(self) -> None:
        self.pulls: list[dict] = []         # {level, ohms, says}
        self.others: set[str] = set()       # parts that may set the level
        self.drivers: set[str] = set()      # those of them with a pin that drives (#986)
        self.push_pull: set[str] = set()    # other parts' outputs that beat a fitted pull
        self.untyped: set[tuple[str, str]] = set()      # chip pins of unknown type
        self.not_fitted: list[str] = []

    def level(self) -> str | None:
        levels = {p["level"] for p in self.pulls}
        if len(levels) < 2:
            return next(iter(levels), None)
        if any(p["ohms"] is None for p in self.pulls):
            return None
        up, down = (sum(1 / max(p["ohms"], 1e-3) for p in self.pulls if p["level"] == side)
                    for side in (HIGH, LOW))
        share = up / (up + down)
        return HIGH if share >= _DIVIDER_HIGH else LOW if share <= _DIVIDER_LOW else None


    def add_part(self, comp: dict, klass: str, node: dict, strap: tuple[str, str]) -> None:
        """Note a part that may set the level, and what its pin can do. ``strap``: the
        strapped part and the name of the strap pin."""
        other, kind = node["ref"], (node.get("pintype") or "").split("+")[0]
        self.others.add(other)
        if kind in _DRIVES:
            self.drivers.add(other)
            if kind in _BEATS_A_PULL and other != strap[0]:
                self.push_pull.add(other)
        elif kind in _UNKNOWN_TYPE and _is_chip(comp, klass, other) and not _is_selected(
                node, strap[1]):
            self.untyped.add((other, str(node["pin"])))

    def contested(self, ref: str, internal: bool) -> str | None:
        """Why the pull may not decide the level: a pin on the net may drive it.

        Beside a fitted pull only the pins of other parts count. With the internal pull
        alone, a driving or untyped pin of ``ref``, the strapped part itself, counts too."""
        by = "its internal pull" if internal else ", ".join(p["says"] for p in self.pulls)
        if internal and self.drivers:
            return (f"only {by} holds it, and {', '.join(sorted(self.drivers))} "
                    "drives the net and decides the level at reset")
        if not internal and self.push_pull:
            return (f"only {by} holds it, and an output of {', '.join(sorted(self.push_pull))} "
                    "is on the net: at reset that output, when it is on, decides the level")
        if pins := sorted(f"{r}.{p}" for r, p in self.untyped if internal or r != ref):
            return (f"only {by} holds it, and the pin type of {', '.join(pins)} "
                    "is unknown: it may drive the net at reset")
        return None


def _is_chip(comp: dict, klass: str, ref: str) -> bool:
    """An IC, by its class or, with one or two pins connected, by its reference."""
    prefix = _prefix(ref)
    return prefix not in _NO_CHIP if klass == "IC" else klass == "OTHER" and prefix in ("U", "IC")


def _is_selected(node: dict, strap_name: str) -> bool:
    """The strap is a flash chip select (RP2040) and this is the flash's own: an input."""
    from silkrein.core.authoring.sch.pin_roles import has_role, normalize_pin_segments
    name = (node.get("pinfunction") or "").removesuffix(f"_{node['pin']}")
    return has_role(strap_name, "qspi") and any(
        map(_CHIP_SELECT.fullmatch, normalize_pin_segments(name)))


def _walk(graph: NetGraph, ref: str, pin: str, net: str, pin_name: str) -> _Holds:
    found = _Holds()
    seen, frontier = {net}, [(net, 0.0, "")]
    for _hop in range(_MAX_SERIES + 1):
        ahead: list[tuple[str, float | None, str]] = []
        for here, ohms, first in frontier:
            for node in graph.nodes_on(here):
                other = node["ref"]
                if (other, str(node["pin"])) == (ref, pin):
                    continue
                comp, pins = graph.components.get(other, {}), graph.pins_of(other)
                if _is_dnp(comp):
                    found.not_fitted.append(other)
                    continue
                klass = _strap_part_class(comp, len(pins))
                if klass in ("R", "L") and len(pins) == 2:
                    far = {n for _p, n in pins} - seen
                    own = parse_value(comp.get("value")) if klass == "R" else 0.0
                    total = None if None in (own, ohms) else own + ohms
                    ahead += [(n, total, first or other) for n in sorted(far)]
                elif _may_set(comp, klass, node):
                    found.add_part(comp, klass, node, (ref, pin_name))
        frontier = []
        for far, ohms, first in ahead:
            if level := _rail_level(graph, far, ref):
                found.pulls.append({"level": level, "ohms": ohms, "says": f"{first} to {far}"})
            elif far not in seen:
                seen.add(far)
                frontier.append((far, ohms, first))
    return found


def _may_set(comp: dict, klass: str, node: dict) -> bool:
    """Can this part, on the net, set its level at power-up?"""
    if klass == "C" or _is_test_point(comp):
        return False
    if klass == "SW":       # a push button is open until somebody presses it
        lib_id = comp.get("lib_id") or ""
        return bool(lib_id) and "PUSH" not in lib_id.upper()
    return (node.get("pintype") or "").split("+")[0] not in ("input", "power_in", "no_connect")


def strap_level(graph: NetGraph, ref: str, pin: str, pin_name: str) -> dict:
    """``{level, set_by, boot_level, status, tied, ...}`` of strap pin ``ref.pin``.

    ``level`` is ``high`` | ``low`` | ``floating`` | None (could not be told), and
    ``boot_level`` what a normal boot needs, None where the table does not say.
    ``reason`` is there for every status but a plain ``ok``."""
    net = graph.net_of(ref, pin) or ""
    row = _row(graph.components.get(ref, {}), pin_name)
    tie = _rail_level(graph, net, ref)
    holds = _Holds() if tie else _walk(graph, ref, pin, net, pin_name)
    level = tie or holds.level()
    set_by = f"tied to {net}" if tie else ", ".join(p["says"] for p in holds.pulls) or None
    why = None
    if level is None and holds.pulls:
        why = f"the pulls disagree ({set_by})"
    elif level is None and row and row.internal:
        why = holds.contested(ref, internal=True)
        if not why:
            level, set_by = row.internal, "internal pull"
    elif level is None and holds.others:
        why = f"no pull; {', '.join(sorted(holds.others))} may set it"
    elif level is None and not _STRAP_RAIL_RE.match(net):
        level = "floating"
    verdict = _judge(row, level, why)
    # Only an ``ok`` is taken back: a pull to the wrong level stays the finding it is.
    why = holds.contested(ref, internal=False) if holds.pulls else None
    if why and verdict == {"status": "ok"}:
        level, verdict = None, _judge(row, None, why)
    out = {"level": level, "set_by": set_by, "tied": tie is not None,
           "boot_level": row.run if row else None}
    if holds.others:
        out["also_on_net"] = sorted(holds.others)
    if holds.not_fitted:
        out["not_fitted"] = sorted(set(holds.not_fitted))
    return {**out, **verdict}


def _judge(row: _Row | None, level: str | None, why: str | None) -> dict:
    if row is None:
        return {"status": "undecided",
                "reason": "the boot level of this pin is not known here: check the datasheet"}
    if row.run == _ANY:
        return {"status": "ok", "reason": row.says}
    if why or level is None:
        return {"status": "undecided", "reason": why or "the level of its net is not known"}
    if row.run is None:
        return ({"status": "ok"} if level == row.internal
                else {"status": "undecided", "reason": row.says})
    if level == "floating":
        return {"status": "floating", "reason": f"when it reads {_opposite(row.run)}, {row.says}"}
    return {"status": "ok"} if level == row.run else {"status": "wrong_level", "reason": row.says}


def _opposite(level: str) -> str:
    return LOW if level == HIGH else HIGH


def level_findings(base: dict, pin_name: str, strap: dict) -> list[dict]:
    """The finding for a strap at a level that stops a normal boot, or at none."""
    who, run = f"{base['ref']}.{base['pin']} ({pin_name})", strap["boot_level"]
    absent = strap.get("not_fitted")
    if strap["status"] == "wrong_level":
        by = strap["set_by"] if strap["tied"] else f"held {strap['level']} by {strap['set_by']}"
        return [{**base, "severity": "error", "kind": "strap_wrong_level",
                 "level": strap["level"], "boot_level": run,
                 "reason": f"{who} is {by}: {strap['reason']}",
                 "suggested_fix": (f"Pull it {'up' if run == HIGH else 'down'} with a resistor; "
                                   "a button may take it the other way.")}]
    if strap["status"] == "floating":
        only = f" ({', '.join(absent)} on its net: do-not-populate)" if absent else ""
        return [{**base, "severity": "warning", "kind": "strap_floating",
                 "level": "floating", "boot_level": run,
                 "reason": f"{who} floats{only}: {strap['reason']}",
                 "suggested_fix": f"Add a 10k pull-{'up' if run == HIGH else 'down'}."}]
    return []
