"""The spec-check rule that reads LED polarities (#366).

``parts.polarity_suspect`` — an LED that can only be drawn backwards: its anode on ground,
or its cathode on a positive supply. It returns rows of ``{rule, message, refs, nets}``;
:mod:`.spec_check` turns them into findings.
"""
from __future__ import annotations

import re

from silkrein.schematic.authoring.part_identity.kinds import says_led
from silkrein.schematic.authoring.part_identity.rails import (
    VOLTS,
    is_below_ground,
    is_ground_name,
    is_positive_supply,
)

# --- LED polarity ------------------------------------------------------------------

#: KiCad's one-LED symbols, all with pin 1 = K and pin 2 = A. The others hold several
#: LEDs, or (``LED_Dual_Bidirectional``) two that face each other.
_DEVICE_LEDS = frozenset({
    "LED", "LED_45deg", "LED_45deg_Filled", "LED_Filled", "LED_Small", "LED_Small_Filled",
    "LED_Series",
})

def _pin_names(part, lib_symbols: dict) -> dict[str, str]:
    """``{pad: "K" | "A"}`` of a single two-pin LED, else ``{}``. The pins of a symbol the
    spec carries itself are read; KiCad's LED symbols, and a plain ``Device:D`` that the
    part calls an LED, number the cathode 1 and the anode 2. No other symbol is judged."""
    from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for

    def called_led(name: str) -> bool:
        return says_led(name, part.value, part.footprint)
    lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
    lib, _, name = lib_id.rpartition(":")
    if lib_id in lib_symbols:
        from silkrein.parts.authoring.symbol_lib import parse_pins_from_symbol_block
        pins = parse_pins_from_symbol_block(lib_symbols[lib_id])
        names = {str(p["number"]): str(p["name"]).upper() for p in pins}
        return names if sorted(names.values()) == ["A", "K"] and called_led(name) else {}
    if lib == "Device" and (name in _DEVICE_LEDS or (name == "D" and called_led(""))):
        return {"1": "K", "2": "A"}
    return {}


#: A word that can name a rail above the ones with a plain supply name: a boosted or
#: switched node, a charge pump, the top of an LED string.
_RAIL_WORD = re.compile(
    r"(?:^|[^A-Z])(?:HV|HT|PWR|POWER|RAIL|SUPPLY|BOOST|BST|BOOT|SW|LX|PH|CP|PP|BAT|BUS"
    r"|ANODE|LEDP)")


def _maybe_below_ground(net: str) -> bool:
    """``net`` could be a rail under ground: named so, or named like a rail this module
    has no sign for (``VOFF``, ``USB_5V``)."""
    u = net.upper()
    return is_below_ground(u) or u.endswith("-") or (
        not is_positive_supply(u) and (u.startswith("V") or bool(re.search(VOLTS, u))))


def _maybe_rail(net: str) -> bool:
    """``net`` could be a rail of its own, as high as any other."""
    u = net.upper()
    return is_positive_supply(u) or u.startswith(("V", "+")) or u.endswith("+") \
        or bool(re.search(VOLTS, u) or _RAIL_WORD.search(u))


class _Netlist:
    """The nets of a circuit, as the LED rule walks them."""

    def __init__(self, circuit) -> None:
        self.nodes_of = {n.name: list(dict.fromkeys(n.nodes)) for n in circuit.nets}
        self.nets_of: dict[str, dict[str, str]] = {}
        for name, nodes in self.nodes_of.items():
            for ref, pad in nodes:
                self.nets_of.setdefault(ref, {})[str(pad)] = name
        self.below_ground = any(is_below_ground(n) for n in self.nodes_of)

    def near(self, net: str) -> dict[str, str]:
        """``{far net: resistor}`` for every two-pin resistor on ``net``."""
        out: dict[str, str] = {}
        for ref, _pad in self.nodes_of[net]:
            pads = list(self.nets_of[ref].values())
            if ref.startswith("R") and len(pads) == 2:
                out.update({n: ref for n in pads if n != net})
        return out

    def series(self, net: str) -> list[tuple[str, str]]:
        """``net`` itself and, when only the LED and one resistor are on it, the net
        beyond that resistor: ``[(net, resistor or "")]``."""
        far = self.near(net) if len(self.nodes_of[net]) == 2 else {}
        return [(net, ""), *far.items()]

    def pumped(self, net: str, ref: str) -> bool:
        """Another diode or an inductor is on ``net``: it can take the net past a rail
        (a boost or inverting output, an LED string, an anti-parallel pair)."""
        return any(r != ref and r.startswith(("D", "L")) for r, _pad in self.nodes_of[net])


def _led_fault(ref: str, k: str, a: str, nets: _Netlist) -> str:
    """What is wrong with LED ``ref`` whose cathode is on ``k`` and anode on ``a``, or
    ``""``. Accused on the net itself or one series resistor away; excused by any net a
    resistor away that could be the rail that lights it."""
    def said(point):
        return f"{point[0]!r}" + (f" through {point[1]}" if point[1] else "")
    fed = next((p for p in nets.series(k) if is_positive_supply(p[0])), None)
    grounded = next((p for p in nets.series(a) if is_ground_name(p[0])), None)
    if grounded and not any(is_ground_name(n) for n, _r in nets.series(k)) \
            and not any(_maybe_below_ground(n) for n in (k, *nets.near(k))) \
            and (fed or not (nets.below_ground or nets.pumped(k, ref))):
        return f"its anode (A) is on ground {said(grounded)}"
    if fed and not nets.pumped(a, ref) \
            and not any(_maybe_rail(n) for n in (a, *nets.near(a))):
        return f"its cathode (K) is on the supply {said(fed)}"
    return ""


def polarity_suspects(circuit, lib_symbols: dict) -> list[dict]:
    """``parts.polarity_suspect`` rows. Only LEDs are judged: a rectifier, TVS or Zener
    is meant to be reverse-biased."""
    nets = _Netlist(circuit)
    out: list[dict] = []
    for part in circuit.parts:
        pads = nets.nets_of.get(part.ref, {})
        names = _pin_names(part, lib_symbols)
        if not names or set(pads) != set(names):
            continue
        side = {names[pad]: net for pad, net in pads.items()}
        fault = _led_fault(part.ref, side["K"], side["A"], nets)
        if fault:
            out.append({
                "rule": "parts.polarity_suspect",
                "message": f"LED {part.ref} looks reversed: {fault}, so no current can "
                           f"light it. Its cathode is on {side['K']!r} and its anode on "
                           f"{side['A']!r}; pad 1 of KiCad's LED symbols is the cathode "
                           "and pad 2 the anode. Swap the two nodes if that is not meant.",
                "refs": [part.ref], "nets": sorted(set(side.values()))})
    return out
