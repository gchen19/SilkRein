"""Auto-detect multi-unit chip topology from a footprint extraction.

The goal: agent says ``generate_part("LM358")`` and gets a 3-unit
symbol (2 op-amps + 1 power) without having to pass an explicit
``units=[[...], [...], [...]]`` partition. We do this by inspecting
the pin-function distribution rather than maintaining a part-number
registry — that way the detector works for any op-amp / comparator
regardless of manufacturer or whether we've seen the part before.

Covered topologies (tried in this order — specific before generic):
  - **op-amp / comparator** (``analog_out`` + 2× ``analog_in`` per unit,
    plus a power pair) — LM358, LM324, LM393, LM339, MCP6002, etc.
  - **74xx logic gates** (K-input → 1-output per gate, plus a power pair)
    — hex inverters (74HC04, K=1), quad 2-input gates (74HC00/02/08/32/86,
    K=2), triple 3-input gates (74HC10/11/27, K=3), dual 4-input gates
    (74HC20/21, K=4). Logic chips classify all signal pins as
    ``digital_io``; the detector recovers in/out via the universal
    ``NA``/``NY`` naming convention (digits + ``A``/``B``/``Y`` etc.).
  - **optocouplers** — an LED input side (anode/cathode) paired with a
    phototransistor output side (collector/emitter, optional base). A
    single-channel opto (PC817) splits into an input unit + an output
    unit; multi-channel optos (ILQ74) split by channel index. Recognized
    by role tokens in the pin NAMES, so the LED / transistor grouping is
    correct even when the extractor tags every pin ``unclassified``.
  - **N-identical-block arrays** (the generic catch-all) — dual/quad
    regulators & drivers (``IN1``/``OUT1``/``EN1`` …), transistor arrays
    (``G1``/``D1``/``S1`` …), diode arrays (``A1``/``K1`` …). Detected by
    stripping a trailing channel index (a digit run or a single ``A``-``D``
    letter) from each signal pin name; when the residual stems form K≥2
    IDENTICAL blocks of size ≥2, partition by channel. Power/common pins
    (VCC/VDD/GND/VSS/VEE) are shared into a trailing unit the same way the
    op-amp partitioner handles the supply pair. This subsumes the two
    families above whenever a dedicated detector doesn't match.

Sequential logic (D flip-flops, latches with separate clock/reset/preset
pins) is NOT covered — its extra ``clock``/``reset`` classifications
fail the "only signal + power" check, which is the right answer
(auto-partitioning a flip-flop pinout would mis-group pins). MCUs and
port expanders (``GPIO0``/``GPIO1`` …) fail the array check because each
channel block is a single pin (< 2), so they emit as one crowded unit.

The detector is conservative: returns ``None`` when the topology
doesn't unambiguously match a multi-unit pattern. Caller falls back
to single-unit emission in that case.

Every pin handed in comes back in some unit. A pin the topology does not
explain (an unreadable label, an offset-null, the exposed pad) goes to the
shared unit; it used to vanish from the symbol, leaving a pad no net could
reach (#574).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional, Sequence

from silkroute.parts.symbols.layout import natural_pin_key
from silkroute.parts.symbols.pin_functions import (
    is_exposed_pad_name,
    is_ground_name,
    normalize_function,
)

#: A pin the topology does not explain may ride in the shared unit, but more
#: than this many and the part is probably something else.
_MAX_UNEXPLAINED = 2


@dataclass(frozen=True)
class UnitPlan:
    """How a part splits into units, and what each pin does in one."""
    kind: str                       # "opamp" | "logic" | "optocoupler" | "array"
    units: list[list[str]]
    #: Op-amps only: number -> "out", "+", "-", "v+" or "v-", for the pins whose
    #: role the name settles.
    roles: dict[str, str] = field(default_factory=dict)


def plan_units(pins: Sequence) -> UnitPlan | None:   # type: ignore[type-arg]
    """Recognise the part from its pin functions and names, or return None.

    A single op-amp gives a plan with one unit, because it is drawn like the gates
    of a dual one. ``pins`` is any iterable of objects with ``.number``,
    ``.name`` and ``.function``; this module does not import pydantic.
    """
    if not pins:
        return None

    opamp = _plan_opamp(pins)
    if opamp is not None:
        return opamp

    normalized = _normalize_io_by_name(pins)
    by_fn: dict[str, list] = {}
    for p in normalized:
        by_fn.setdefault(p.function, []).append(p)

    gates = _partition_logic_gates(by_fn) if _is_logic_gate_topology(by_fn) else None
    if gates is not None:
        kind, units = "logic", gates
    # Optocouplers before the generic array heuristic: an opto's roles
    # (anode/cathode vs collector/emitter) are semantic, not a shared
    # stem + channel suffix, so it needs its own grouping.
    elif _is_optocoupler_topology(normalized):
        kind, units = "optocoupler", _partition_optocoupler(normalized)
    # Generic catch-all: N identical channel blocks (regulators, drivers,
    # transistor / diode arrays). Tried last — most permissive.
    elif _is_channel_array_topology(normalized):
        kind, units = "array", _partition_channel_array(normalized)
    else:
        return None
    return UnitPlan(kind, _cover_every_pin(units, pins))


def infer_unit_partition(pins: Sequence) -> Optional[list[list[str]]]:   # type: ignore[no-untyped-def]
    """The pin numbers of each unit when ``pins`` is a recognised multi-unit part.

    None when there is no obvious partition (a single op-amp, an MCU, a
    mixed-signal chip). Every pin number given is in exactly one unit; supplies
    and pins no channel claims are in the last one.
    """
    plan = plan_units(pins)
    return plan.units if plan is not None and len(plan.units) > 1 else None


def _cover_every_pin(units: list[list[str]], pins: Sequence) -> list[list[str]]:
    """Append pins no unit claimed to the last (shared) unit."""
    claimed = {n for unit in units for n in unit}
    left = [p.number for p in pins if p.number not in claimed]
    return [*units[:-1], [*units[-1], *left]] if left else units


# 74xx logic naming: outputs are "Y", "1Y", "2Y", ..., "nY" universally
# (TI / NXP / ON Semi / Diodes all follow this). Inputs are letter-suffixed
# (A/B/C/D) optionally prefixed by a gate index (1A, 2A, …). Match exactly
# one alphabetic char per name token so "VCC" / "GND" / "EN" don't trip the
# input regex.
_NAME_LOOKS_LIKE_LOGIC_OUTPUT = re.compile(r"^\d*Y\d*$", re.I)
# Inputs: A-X excluding I (looks like 1) and Y (output). Allow optional
# digit prefix (1A, 2B) and optional digit suffix (A1, B2).
_NAME_LOOKS_LIKE_LOGIC_INPUT = re.compile(r"^\d*[A-HJ-XZ]\d*$", re.I)


class _Pin:
    """Lightweight pin proxy used to override `.function` without
    mutating the caller's extraction objects."""
    __slots__ = ("number", "name", "function")

    def __init__(self, number: str, name: str, function: str) -> None:
        self.number = number
        self.name = name
        self.function = function


def _normalize_io_by_name(pins) -> list:
    """Return a copy of ``pins`` with canonical functions, where a coarse
    ``digital_io`` / ``unclassified`` on a 74xx-style name (``1A``, ``2Y``) is
    split into ``digital_in`` / ``digital_out``.

    Pins that don't match a known naming pattern keep their classification; the
    topology check upstream then rejects the chip rather than mis-partition.
    """
    out: list = []
    for p in pins:
        fn = normalize_function(getattr(p, "function", None))
        name = (getattr(p, "name", None) or "").strip()
        if is_exposed_pad_name(name):
            fn = "exposed_pad"
        elif fn in ("digital_io", "unclassified") and name:
            if _NAME_LOOKS_LIKE_LOGIC_OUTPUT.match(name):
                fn = "digital_out"
            elif _NAME_LOOKS_LIKE_LOGIC_INPUT.match(name) and (
                    fn == "digital_io" or name[0].isdigit()):
                fn = "digital_in"
        # An open-drain or tri-state gate output groups like any other.
        elif fn in ("open_drain", "tri_state"):
            fn = "digital_out"
        out.append(_Pin(p.number, name, fn))
    return out


# --- op-amp / comparator detection ----------------------------------------


_CHANNEL = r"(?P<{0}>\d|[A-D])?"
_OPAMP_OUT = re.compile(
    _CHANNEL.format("pre") + r"V?(OUT|(?<=\d)O|O(?=\d))" + _CHANNEL.format("post"))
_OPAMP_IN = re.compile(
    _CHANNEL.format("pre") + r"(V?IN|(?<=\d)I|I(?=\d))?" + _CHANNEL.format("post"))
_OPAMP_IN_LETTER = re.compile(
    _CHANNEL.format("pre") + r"V?IN(?P<mid>\d|[A-D])?(?P<sign>[PNM])" + _CHANNEL.format("post"))
_OPAMP_OUTPUT_WORDS = frozenset({
    "analog_out", "digital_out", "open_drain", "open_emitter", "tri_state"})
_OPAMP_COARSE = frozenset({"analog_io", "unclassified"})
_SUPPLY_WORDS = frozenset({"power_in", "ground"})


def _opamp_name(raw: str) -> str:
    """``raw`` with markup, typographic minus signs and words for a polarity
    reduced to ``+`` / ``-``, ``IN`` and ``OUT``."""
    name = re.sub(r"[_^~]\{([^}]*)\}", r"\1", raw.upper())
    name = name.translate(str.maketrans("\u2212\u2013\u2014", "---"))
    name = re.sub(r"NON-?\s*INVERTING", "+", name)
    name = re.sub(r"INVERTING", "-", name)
    return re.sub(r"[\s_()/]|(?<=IN|UT)PUT", "", name)


def _opamp_input(name: str) -> tuple[str | None, str | None]:
    """``(polarity, channel)`` when ``name`` is an op-amp input's."""
    signs = re.findall(r"[+\-]", name)
    m = _OPAMP_IN.fullmatch(re.sub(r"[+\-]", "", name)) if len(signs) == 1 else None
    if m:
        return signs[0], m["pre"] or m["post"]
    if m := _OPAMP_IN_LETTER.fullmatch(name):
        return "+" if m["sign"] == "P" else "-", m["pre"] or m["mid"] or m["post"]
    return None, None


def _opamp_supply(name: str, fn: str) -> str | None:
    """``+`` or ``-`` when the pin is a supply."""
    if fn not in _SUPPLY_WORDS and fn != "unclassified":
        return None
    if fn == "ground" or is_ground_name(name):
        return "-"
    named = re.fullmatch(r"V\+|[AD]?V(CC|DD)\+?|\+?VS\+?", name)
    return "+" if named or fn == "power_in" else None


def _opamp_pin(p) -> tuple[str | None, str | None, str | None]:   # type: ignore[no-untyped-def]
    """``(role, polarity, channel)`` of a pin read as an op-amp's.

    ``role`` is ``"out"``, ``"in"``, ``"supply"``, ``"extra"`` (allowed, but no
    part of a gate) or None: a pin no op-amp has.
    """
    fn = normalize_function(getattr(p, "function", None))
    raw = getattr(p, "name", None) or ""
    if is_exposed_pad_name(raw) or fn in ("nc", "exposed_pad", "reserved"):
        return "extra", None, None
    name = _opamp_name(raw)
    sign, channel = _opamp_input(name)
    if fn == "analog_in" or (sign and fn in _OPAMP_COARSE):
        return "in", sign, channel
    m = _OPAMP_OUT.fullmatch(name)
    if fn in _OPAMP_OUTPUT_WORDS or (m and fn in _OPAMP_COARSE):
        return "out", None, (m["pre"] or m["post"]) if m else None
    if supply := _opamp_supply(name, fn):
        return "supply", supply, None
    return ("extra" if fn == "unclassified" else None), None, None


def _plan_opamp(pins: Sequence) -> UnitPlan | None:   # type: ignore[type-arg]
    """An op-amp or comparator: N outputs, 2N analog inputs, two supplies.

    An extra signal pin (a clock, an enable) means it is something else.
    """
    read = [(p, *_opamp_pin(p)) for p in pins]
    if any(role is None for _, role, _, _ in read):
        return None
    outs = sorted((p for p, role, _, _ in read if role == "out"),
                  key=lambda p: natural_pin_key(p.number))
    ins = [p for p, role, _, _ in read if role == "in"]
    supplies = sorted(((sign != "+", natural_pin_key(p.number), p)
                       for p, role, sign, _ in read if role == "supply"), key=lambda s: s[:2])
    unexplained = [p for p, role, _, _ in read if role == "extra"
                   and normalize_function(getattr(p, "function", None)) == "unclassified"
                   and not is_exposed_pad_name(p.name or "")]
    if (not outs or len(ins) != 2 * len(outs) or len(supplies) != 2
            or len(unexplained) > _MAX_UNEXPLAINED):
        return None

    polarity = {p.number: sign for p, role, sign, _ in read if role == "in" and sign}
    if len(outs) == 1 and sorted(polarity.values()) != ["+", "-"]:
        return None                 # one output and two inputs is not yet an op-amp

    channel = {p.number: ch for p, _, _, ch in read}
    gates = _pair_by_channel(outs, ins, channel) or _greedy_distance_pairing(outs, ins, 2)
    roles = {p.number: "out" for p in outs} | polarity
    negative = [p.number for low, _, p in supplies if low]
    if len(negative) == 1:
        roles |= {p.number: "v-" if low else "v+" for low, _, p in supplies}
    supply_unit = [p.number for _, _, p in supplies]
    units = [[*gates[0], *supply_unit]] if len(gates) == 1 else [*gates, supply_unit]
    return UnitPlan("opamp", _cover_every_pin(units, pins), roles)


def _pair_by_channel(
    outs: list, ins: list, channel: dict[str, str | None],
) -> list[list[str]] | None:
    """Gates by the channel their names carry; None when the names do not settle it."""
    named = [channel[o.number] for o in outs]
    if None in named or len(set(named)) != len(named):
        return None
    gates = [[o.number, *(i.number for i in ins if channel[i.number] == channel[o.number])]
             for o in outs]
    return gates if all(len(g) == 3 for g in gates) else None


# --- 74xx logic gate detection -------------------------------------------


_LOGIC_ALLOWED_FUNCTIONS = frozenset({
    "digital_out", "digital_in", "power_in", "ground", "nc", "exposed_pad", "reserved",
})
_LOGIC_MAX_INPUTS_PER_GATE = 8       # 74HC30 is the widest mainstream chip


def _is_logic_gate_topology(by_fn: dict[str, list]) -> bool:
    """True iff the chip looks like a 74xx K-input/1-output gate array:
    N ≥ 2 outputs, K*N inputs (K ∈ {1..8}), 2 power pins, optional NC,
    nothing else classified.

    Single-gate chips (N=1) — single gates in SC-70 packages, 74HC1G00 —
    fall through to single-unit emission like single op-amps do.
    """
    outs = by_fn.get("digital_out", [])
    ins = by_fn.get("digital_in", [])
    pwr_in = by_fn.get("power_in", [])
    gnd = by_fn.get("ground", [])

    n_out = len(outs)
    n_in = len(ins)
    n_pwr = len(pwr_in) + len(gnd)

    if n_out < 2:
        return False
    if n_pwr != 2:
        return False

    if n_in == 0 or n_in % n_out != 0:
        return False
    k = n_in // n_out
    if k < 1 or k > _LOGIC_MAX_INPUTS_PER_GATE:
        return False

    # Nothing else classified (NC is allowed — gets folded into the power unit).
    other = sum(
        len(v) for kk, v in by_fn.items()
        if kk not in _LOGIC_ALLOWED_FUNCTIONS and kk != "unclassified"
    )
    return other == 0 and len(by_fn.get("unclassified", [])) <= _MAX_UNEXPLAINED


def _partition_logic_gates(by_fn: dict[str, list]) -> list[list[str]] | None:
    """One unit per gate and one for the supplies, or None when the names say the
    pins are not gates.

    The gate index in front of the names (``1A``, ``1Y``) decides, because pin
    numbers do not: gate 1 of a 74HC10 is pins 1, 2, 13 and 12. ``A1`` / ``Y1`` and
    ``INA`` / ``OUTA`` are left to the channel arrays. Pins are paired by distance
    only when their names tell nothing apart, A, B and Y on every gate. Counts that
    divide evenly prove nothing: a CD4511's seven inputs and seven segments, or an
    RS-485 driver and receiver, are no gates.

    NC pins go to the supply unit, as in KiCad's 74HC20.
    """
    outs, ins = by_fn["digital_out"], by_fn["digital_in"]
    k = len(ins) // len(outs)
    units = _group_by_gate_index(outs, ins, k)
    if units is None:
        # Triple 3-input gates have no gate whose pins lie side by side.
        if len(_told_apart(outs)) > 1 or len(_told_apart(ins)) > k or k == 3:
            return None
        units = _greedy_distance_pairing(outs, ins, k)

    shared = [p.number for fn in ("power_in", "ground", "nc") for p in by_fn.get(fn, [])]
    return [*units, shared]


def _bare_name(p) -> str:   # type: ignore[no-untyped-def]
    """``1~{OE}``, ``/1OE`` and ``1OE#`` are all ``1OE``."""
    name = re.sub(r"[_^~]\{([^}]*)\}", r"\1", (getattr(p, "name", None) or "").upper())
    return re.sub(r"[\s~/#*]", "", name)


def _told_apart(pins: list) -> set[str]:
    """The distinct names of ``pins``; one that repeats the pin's number is none."""
    return {"" if _bare_name(p) == str(p.number).upper() else _bare_name(p) for p in pins}


def _group_by_gate_index(outs: list, ins: list, k: int) -> list[list[str]] | None:
    """Gates by the index in front of every name: one output and ``k`` inputs each.
    None when a name has no index or the gates differ."""
    by_gate: dict[int, tuple[list[str], list[str]]] = {}
    for pins, side in ((outs, 0), (ins, 1)):
        for p in pins:
            m = re.fullmatch(r"(\d+)[A-Z]+\d*[+\-]?", _bare_name(p))
            if m is None:
                return None
            by_gate.setdefault(int(m[1]), ([], []))[side].append(p.number)
    if any(len(o) != 1 or len(i) != k for o, i in by_gate.values()):
        return None
    return [[*o, *sorted(i, key=natural_pin_key)] for _, (o, i) in sorted(by_gate.items())]


def _greedy_distance_pairing(outs: list, ins: list, k: int) -> list[list[str]]:
    """Each output, by pin number, takes its K nearest unused inputs. Only for pins
    whose names do not say which gate they belong to."""
    outs_sorted = sorted(outs, key=lambda p: natural_pin_key(p.number))
    units: list[list[str]] = []
    used: set[str] = set()
    for out in outs_sorted:
        available = [
            (_pin_distance(out.number, ip.number), ip)
            for ip in ins if ip.number not in used
        ]
        available.sort(key=lambda t: (t[0], natural_pin_key(t[1].number)))
        chosen = [ip for _, ip in available[:k]]
        units.append([out.number, *(ip.number for ip in chosen)])
        used.update(ip.number for ip in chosen)
    return units


# --- optocoupler detection -----------------------------------------------


# Role tokens recognized in optocoupler pin names, after stripping any
# trailing channel index. Both the full datasheet words and the classic
# single-letter forms (PC817: A / C / E / K) are accepted. Matching is on
# the WHOLE residual stem (not a substring) so ``VCC`` can't read as a
# collector, etc.
_OPTO_ROLE_TOKENS = {
    "ANODE": "anode", "A": "anode", "LEDA": "anode",
    "CATHODE": "cathode", "K": "cathode", "LEDK": "cathode",
    "COLLECTOR": "collector", "COL": "collector", "C": "collector",
    "EMITTER": "emitter", "EMI": "emitter", "E": "emitter",
    "BASE": "base", "B": "base",
}
_OPTO_INPUT_ROLES = frozenset({"anode", "cathode"})
_OPTO_OUTPUT_ROLES = frozenset({"collector", "emitter", "base"})
_OPTO_REQUIRED_ROLES = frozenset({"anode", "cathode", "collector", "emitter"})


def _opto_role_of(p) -> tuple[Optional[str], Optional[str]]:
    """Return ``(role, channel)`` for an optocoupler pin.

    ``role`` is one of anode/cathode/collector/emitter/base (or ``None``
    when the name isn't a recognized opto role); ``channel`` is the trailing
    channel index when the pin belongs to a multi-channel device."""
    name = (getattr(p, "name", None) or "").strip()
    stem, channel = _split_channel_suffix(name) or (name, None)
    return _OPTO_ROLE_TOKENS.get(stem.upper()), channel


def _is_optocoupler_topology(pins: list) -> bool:
    """True iff the non-power pins carry BOTH an LED input side
    (anode + cathode) AND a phototransistor output side (collector +
    emitter). Requiring the output roles is what separates an optocoupler
    from a plain 2-terminal diode array (anode/cathode only)."""
    roles = {
        _opto_role_of(p)[0]
        for p in pins if not _is_power_or_common(p)
    }
    roles.discard(None)
    return _OPTO_REQUIRED_ROLES <= roles


def _partition_optocoupler(pins: list) -> list[list[str]]:
    """Split an optocoupler into schematic units.

    Multi-channel (role names carry a channel index — ``ANODE1``,
    ``COLLECTOR2`` …): one unit per channel, each holding that channel's
    LED + transistor pins.

    Single-channel (no channel index): one input unit (anode + cathode)
    and one output unit (collector + emitter + optional base) — the
    galvanic-isolation boundary drawn as two bodies, KiCad's convention
    for 4-pin optos.

    Power / NC pins (and any recognized-role pin that has no channel on a
    multi-channel part) land in a trailing shared unit, mirroring the
    op-amp partitioner's supply unit."""
    power = [p for p in pins if _is_power_or_common(p)]
    signal = [p for p in pins if not _is_power_or_common(p)]

    roled = [(p, *_opto_role_of(p)) for p in signal]   # (pin, role, channel)
    channels = sorted(
        {ch for _, role, ch in roled if role and ch is not None},
        key=_channel_sort_key,
    )

    units: list[list[str]] = []
    shared: list = list(power)

    if channels:
        for ch in channels:
            members = [p for p, role, c in roled if c == ch]
            members.sort(key=lambda p: natural_pin_key(p.number))
            units.append([p.number for p in members])
        # Recognized-role pins without a channel are a shared common leg.
        shared += [p for p, role, c in roled if c is None]
    else:
        ins = [p for p, role, _ in roled if role in _OPTO_INPUT_ROLES]
        outs = [p for p, role, _ in roled if role in _OPTO_OUTPUT_ROLES]
        ins.sort(key=lambda p: natural_pin_key(p.number))
        outs.sort(key=lambda p: natural_pin_key(p.number))
        units.append([p.number for p in ins])
        units.append([p.number for p in outs])
        # Any leftover unrecognized signal pin joins the shared unit.
        shared += [p for p, role, _ in roled if role is None]

    if shared:
        units.append([p.number for p in shared])
    return units


# --- generic N-identical-block array detection ---------------------------


_ARRAY_MIN_CHANNELS = 2
_SEQUENTIAL = frozenset({"clock", "clock_in", "reset", "reset_in"})
# Octal is the widest mainstream array (ULN2803, 8-ch resistor/diode nets);
# beyond that a "K-channel" match is far more likely to be an MCU port.
_ARRAY_MAX_CHANNELS = 8
_ARRAY_MIN_BLOCK_SIZE = 2
# Non-power signal pins that carry no channel index (e.g. a common-anode
# net's shared node). Kept tight so MCUs / peripheral chips with several
# specially-named pins don't slip through as arrays.
_ARRAY_MAX_LEFTOVER = 1


def _channel_array_partition(pins: list) -> Optional[list[list[str]]]:
    """The channels of an array, lettered A to D or, on a hex or octal part, A to H."""
    return _split_into_channels(pins, "D") or _split_into_channels(pins, "H")


def _split_into_channels(pins: list, last: str) -> list[list[str]] | None:
    """Core of the generic array heuristic. Returns a per-channel partition
    when the signal pins form K≥2 identical blocks, else ``None``.

    Groups pins by the trailing channel index stripped from each name; the
    residual stem identifies the pin's role WITHIN a channel. A channel
    suffix WINS over the power-function classification, so a regulator's
    ``IN1`` / ``OUT1`` (tagged ``power_in`` / ``power_out`` by the
    extractor) stay per-channel while a bare ``VCC`` / ``GND`` is shared.
    A match requires every channel to carry the exact same set of stems
    (identical blocks) and each block to hold ≥2 pins. ``last`` is the highest
    letter read as a channel: past D it also ends words (GATE, SENSE), so there
    the letters must run from A without a gap."""
    channeled: dict[str, list] = {}   # channel -> list[(stem, pin)]
    shared: list = []                 # supply / common / NC — replicated
    leftover: list = []               # non-power signal with no channel
    for p in pins:
        fn = (getattr(p, "function", None) or "").lower()
        name = (getattr(p, "name", None) or "").strip()
        if fn == "nc":
            # NC pins carry no channel role even when named like one ("NC"
            # would otherwise strip to stem "N" / channel "C").
            shared.append(p)
            continue
        # Canonical rail NAMES (VCC / GND / VSS / VEE …) are shared before
        # any suffix stripping — otherwise "GND" / "VCC" strip to a bogus
        # channel "D" / "C". Function-only power (a regulator's IN1 tagged
        # power_in) is NOT caught here, so its channel suffix still wins.
        if name.upper() in _POWER_NAMES:
            shared.append(p)
            continue
        split = _split_channel_suffix(name, last)
        if split is not None:
            stem, ch = split
            channeled.setdefault(ch, []).append((stem, p))
        elif _is_power_or_common(p):
            shared.append(p)
        else:
            leftover.append(p)

    # Flip-flops stay whole: which preset belongs to which half is not this
    # heuristic's to say.
    sequential = any(
        normalize_function(getattr(p, "function", None)) in _SEQUENTIAL for p in pins)
    if not channeled or sequential or len(leftover) > _ARRAY_MAX_LEFTOVER:
        return None

    k = len(channeled)
    if k < _ARRAY_MIN_CHANNELS or k > _ARRAY_MAX_CHANNELS:
        return None
    if last > "D" and sorted(channeled) != list("ABCDEFGH"[:k]):
        return None

    # Every channel must be the same identical block of size >= 2.
    stem_signatures: set[tuple[str, ...]] = set()
    for members in channeled.values():
        if len(members) < _ARRAY_MIN_BLOCK_SIZE:
            return None
        stem_signatures.add(tuple(sorted(stem for stem, _ in members)))
    if len(stem_signatures) != 1:
        return None

    units: list[list[str]] = []
    for ch in sorted(channeled, key=_channel_sort_key):
        members = channeled[ch]
        members.sort(key=lambda t: natural_pin_key(t[1].number))
        units.append([p.number for _, p in members])

    shared_numbers = [p.number for p in shared] + [p.number for p in leftover]
    if shared_numbers:
        units.append(shared_numbers)
    return units


def _is_channel_array_topology(pins: list) -> bool:
    """True iff the pins form K≥2 identical channel blocks (see
    :func:`_channel_array_partition`)."""
    return _channel_array_partition(pins) is not None


def _partition_channel_array(pins: list) -> list[list[str]]:
    """Partition K identical channel blocks into K units + a shared supply
    unit. Only call when :func:`_is_channel_array_topology` is True."""
    partition = _channel_array_partition(pins)
    assert partition is not None      # guarded by _is_channel_array_topology
    return partition


# --- shared helpers -------------------------------------------------------


# Function classes and names that mark a pin as a shared supply / common
# rail rather than a per-channel signal.
_POWER_FUNCTIONS = frozenset({"power_in", "power_out", "ground"})
_POWER_NAMES = frozenset({
    "VCC", "VDD", "VDDA", "VDDIO", "AVCC", "DVCC",
    "GND", "VSS", "VEE", "AGND", "DGND", "VSSA",
    "V+", "V-",
})


def _is_power_or_common(p) -> bool:
    """True for supply / ground / common pins that should be shared across
    every unit instead of assigned to one channel."""
    fn = (getattr(p, "function", None) or "").lower()
    if fn in _POWER_FUNCTIONS:
        return True
    name = (getattr(p, "name", None) or "").strip().upper()
    return name in _POWER_NAMES


# A trailing channel index is either a run of digits (``IN1``, ``OUT12``)
# or a single letter (``OUTA``, ``INB``). The stem must be
# non-empty so a bare ``1`` or ``A`` isn't split into an empty role.
_CHANNEL_DIGIT_SUFFIX = re.compile(r"^(?P<stem>.*\D)(?P<ch>\d+)$")
# ``1B``, ``1IN+``: the channel comes first. Without this a ULN2803's 1B..8B and
# 1C..8C split into a unit of all bases and a unit of all collectors.
_CHANNEL_DIGIT_PREFIX = re.compile(r"^(?P<ch>\d+)(?P<stem>[A-Z][A-Z+\-]*)$", re.I)


def _split_channel_suffix(name: str, last: str = "D") -> tuple[str, str] | None:
    """Split ``name`` into ``(stem, channel)`` by stripping a trailing channel
    index, a number or a letter up to ``last``. Digit suffixes win over letter
    suffixes (``OUT1`` → ``OUT`` / ``1``). Returns ``None`` when the name carries no channel
    index (``IN``, ``GND``, a bare ``A``)."""
    if not name:
        return None
    m = _CHANNEL_DIGIT_SUFFIX.match(name)
    if m:
        return m.group("stem").upper(), m.group("ch")
    m = _CHANNEL_DIGIT_PREFIX.match(name)
    if m:
        return m.group("stem").upper(), m.group("ch")
    if len(name) > 1 and "A" <= name[-1].upper() <= last:
        return name[:-1].upper(), name[-1].upper()
    return None


def _channel_sort_key(ch: str):
    """Order channels numerically when they're digits, alphabetically
    otherwise, so unit numbering reads 1, 2, 10 (not 1, 10, 2) and A, B, C."""
    return (0, int(ch)) if ch.isdigit() else (1, ch)


def _pin_distance(a: str, b: str) -> int:
    """Absolute distance between two pin numbers; for ball designators the row and
    column steps added. Never ``hash()``: that is salted per process, so one
    datasheet gave different units on each run."""
    try:
        return abs(int(a) - int(b))
    except (TypeError, ValueError):
        def ball(n: str) -> tuple[int, int]:
            row, col = re.sub(r"\d", "", str(n)).upper(), re.sub(r"\D", "", str(n))
            place = 0
            for ch in row:
                place = place * 26 + ord(ch) - 64
            return place, int(col or 0)
        (ra, ca), (rb, cb) = ball(a), ball(b)
        return abs(ra - rb) + abs(ca - cb)


__all__ = [
    "UnitPlan",
    "infer_unit_partition",
    "plan_units",
]
