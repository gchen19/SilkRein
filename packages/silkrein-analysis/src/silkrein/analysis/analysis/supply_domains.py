"""Which supply a part's signal pins swing to (#411).

``check_voltage_mismatch`` used to give each part ONE supply: its first
``power_in`` pin on a rail of known voltage. A part with a 1.1 V core and
3.3 V I/O (RP2040) was then compared by whichever came first, and its flash
lines read "3.3 V against 1.1 V" on a correctly wired board.

Here every supply of a part is kept, and its I/O domain is resolved in three
steps, each named in ``basis``:

``single_supply``
    All of the part's supply pins sit on one voltage.
``io_supply_pin``
    The part has a pin named as an I/O supply (``IOVDD``, ``VDDIO``, ``VIO``,
    ``VCCIO``, ``VDRIVE``, ``VLOGIC`` …). Its signal pins swing to that.
``non_io_supplies_excluded``
    Supplies named as analog, core, backup, PLL, USB or regulator-input pins
    (``VDDA``, ``DVDD_CORE``, ``VBAT``, ``VCAP`` …) are set aside; one voltage
    is left.
``ambiguous``
    More than one voltage is left. The caller gets every candidate and must
    not pick one: a net is a finding only when NO candidate fits.

A two-supply translator (``VCCA`` + ``VCCB``) is resolved per pin: a pin
named ``A<n>`` swings to ``VCCA``, ``B<n>`` to ``VCCB``.

A datasheet table that names a pin's supply overrides all of this for that pin:
:mod:`.datasheet_domains`.
"""
from __future__ import annotations

import re

from silkrein.analysis.analysis.graph import NetGraph

_IO_SUPPLY_RE = re.compile(
    r"(?:^|[^A-Z0-9])"
    r"(?:IOVDD|IOVCC|VDD_?IO|VCC_?IO|DVDD_?IO|VIO|VDDPST|VLOGIC|VDRIVE)"
    r"[_0-9]*(?:$|[^A-Z])"
)
_NON_IO_SUPPLY_RE = re.compile(
    r"AVDD|VDDA|AVCC|VCCA|VREF|VBAT|VBACKUP|V_?CORE|VDD_?CORE|DVDD_?CORE|VCAP"
    r"|PLL|USB_?VDD|VDD_?USB|ADC_|VREG|VPP"
)
_SIDE_SUPPLY_RE = re.compile(r"^V(?:CC|DD|REF)?_?([AB])$")
_SIDE_PIN_RE = re.compile(r"^(?:I/?O)?_?([AB])_?\d*$")


def _is_powered_part(ref: str) -> bool:
    """Passives and connectors are not powered components here (same rule as
    ``checks._primary_power_rail_per_component``)."""
    return not (ref[0] in ("R", "C", "L") or ref.startswith(("FB", "J")))


def _bare_pin_name(name: str, pad: str) -> str:
    """``('VCCA_1', '1') -> 'VCCA'``: kicad-cli's netlist appends a pin's pad number to
    a name the symbol uses more than once. Stripped only when the suffix IS this pad
    (the rule of ``checks._strip_pad_suffix``), so a pin named ``A1_2`` on pad 2 is
    ``A1`` and a pin genuinely named ``IO0_27`` on another pad keeps its name."""
    suffix = f"_{pad}"
    if pad and name.endswith(suffix) and len(name) > len(suffix):
        return name[: -len(suffix)]
    return name


def _pin_names(graph: NetGraph) -> dict[tuple[str, str], str]:
    return {(n["ref"], str(n["pin"])):
            _bare_pin_name((n.get("pinfunction") or "").upper(), str(n["pin"]))
            for nodes in graph.nets.values() for n in nodes}


def supply_rails(graph: NetGraph) -> dict[str, list[dict]]:
    """``ref -> [{pin, pin_name, rail, voltage_v}]`` for every ``power_in`` pin
    of a powered part that sits on a rail of known voltage, in pin order."""
    names = _pin_names(graph)
    out: dict[str, list[dict]] = {}
    for (ref, pin), tags in graph.pin_tags.items():
        if tags.function != "power_in" or not _is_powered_part(ref):
            continue
        net = graph.net_of(ref, pin)
        ntags = graph.net_tags.get(net) if net is not None else None
        if ntags is None or ntags.voltage_nominal_v is None:
            continue
        out.setdefault(ref, []).append({
            "pin": pin, "pin_name": names.get((ref, pin), ""),
            "rail": net, "voltage_v": ntags.voltage_nominal_v,
        })
    return out


def is_ground(graph: NetGraph, net: str) -> bool:
    """The net is a ground by its name or its pins, so no voltage is asked for it (#1354)."""
    tags = graph.net_tags.get(net)
    return tags is not None and tags.kind == "ground"


def unknown_io_supplies(graph: NetGraph) -> dict[str, dict[str, str]]:
    """``{ref: {pin: net}}`` of each supply pin named as an I/O supply whose net's voltage
    is not known, in pin order. One tied to ground is an unused bank, not an unknown rail."""
    names = _pin_names(graph)
    out: dict[str, dict[str, str]] = {}
    for (ref, pin), tags in graph.pin_tags.items():
        if tags.function != "power_in" or not _IO_SUPPLY_RE.search(names.get((ref, pin), "")):
            continue
        net = graph.net_of(ref, pin)
        ntags = graph.net_tags.get(net) if net is not None else None
        if ntags is not None and ntags.voltage_nominal_v is None and not is_ground(graph, net):
            out.setdefault(ref, {})[pin] = net
    return out


def _by_voltage(supplies: list[dict]) -> dict[float, str]:
    """voltage -> first rail carrying it."""
    out: dict[float, str] = {}
    for s in supplies:
        out.setdefault(s["voltage_v"], s["rail"])
    return out


def _resolve(supplies: list[dict]) -> dict:
    # A logic level is never a negative rail when the part also has a positive one.
    positive = [s for s in supplies if s["voltage_v"] > 0]
    supplies = positive or supplies
    rails = _by_voltage(supplies)
    if len(rails) == 1:
        return {"basis": "single_supply", "rails": rails}

    sides = {m.group(1): s for s in supplies
             if (m := _SIDE_SUPPLY_RE.match(s["pin_name"]))}
    if len(sides) == 2:
        return {"basis": "ambiguous", "rails": rails,
                "sides": {k: s["voltage_v"] for k, s in sides.items()}}

    io = [s for s in supplies if _IO_SUPPLY_RE.search(s["pin_name"])]
    if io:
        io_rails = _by_voltage(io)
        basis = "io_supply_pin" if len(io_rails) == 1 else "ambiguous"
        return {"basis": basis, "rails": io_rails}

    rest = [s for s in supplies if not _NON_IO_SUPPLY_RE.search(s["pin_name"])]
    if rest and len(rest) < len(supplies):
        rest_rails = _by_voltage(rest)
        if len(rest_rails) == 1:
            return {"basis": "non_io_supplies_excluded", "rails": rest_rails}
        return {"basis": "ambiguous", "rails": rest_rails}
    return {"basis": "ambiguous", "rails": rails}


def io_domains(graph: NetGraph) -> dict[str, dict]:
    """``ref -> {basis, rails: {voltage_v: rail}, sides?}`` — see the module doc."""
    return {ref: _resolve(s) for ref, s in supply_rails(graph).items()}


def pin_candidates(domain: dict, pin_name: str) -> dict[float, str]:
    """The ``{voltage_v: rail}`` a signal pin of this part may swing to. One
    entry means the domain is known."""
    sides = domain.get("sides")
    if sides:
        m = _SIDE_PIN_RE.match((pin_name or "").upper())
        if m:
            volts = sides[m.group(1)]
            return {volts: domain["rails"][volts]}
    return domain["rails"]


def tightest_assignment(candidates: list[list[float]]) -> list[float]:
    """One voltage per endpoint, chosen so the spread (max − min) is smallest.

    ``candidates[i]`` is endpoint i's sorted, non-empty candidate list. Each
    candidate value is tried as the floor; every endpoint then takes its
    smallest candidate at or above it."""
    best: list[float] | None = None
    for floor in sorted({v for c in candidates for v in c}):
        pick = [next((v for v in c if v >= floor), None) for c in candidates]
        if None in pick:
            break
        if best is None or max(pick) - min(pick) < max(best) - min(best):
            best = pick
    assert best is not None  # the lowest floor always yields an assignment
    return best
