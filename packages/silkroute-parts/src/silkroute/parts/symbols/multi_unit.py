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
"""

from __future__ import annotations

import re
from typing import Optional, Sequence

from silkroute.parts.symbols.layout import natural_pin_key


def infer_unit_partition(pins: Sequence) -> Optional[list[list[str]]]:   # type: ignore[no-untyped-def]
    """Infer a multi-unit partition from pin function classifications.

    ``pins`` is the extractor's ``FootprintExtraction.pins`` list (or any
    iterable of objects with ``.number``, ``.name``, ``.function``).
    Untyped here on purpose so this module doesn't pull pydantic at import
    time — extraction depends on pydantic; symbols should be importable
    without it.

    Returns a list of pin-number lists — one inner list per unit — when
    the topology matches a recognized multi-unit pattern. Returns ``None``
    when there's no obvious partition (single op-amp; MCU; mixed-signal
    chip with random functions; insufficient classification info).

    Currently recognized patterns:
      - **Op-amp / comparator family** (≥2 op-amps): exactly N
        ``analog_out`` pins, 2N ``analog_in`` pins, 2 power pins
        (``power_in`` + ``ground``), and NOTHING else classified. Each
        output is paired with the 2 nearest inputs by natural pin-number
        distance, giving N op-amp units. Power pins become the (N+1)th
        unit.
    """
    if not pins:
        return None

    # Normalize ambiguous-direction tags into in/out using NAME hints.
    # Both extractor outputs commonly need this:
    #   - analog_io  → analog_out / analog_in   (op-amp OUT*/IN* naming)
    #   - digital_io → digital_out / digital_in (74xx NY/NA naming)
    normalized = _normalize_io_by_name(pins)

    by_fn: dict[str, list] = {}
    for p in normalized:
        fn = (getattr(p, "function", None) or "unclassified").lower()
        by_fn.setdefault(fn, []).append(p)

    if _is_opamp_topology(by_fn):
        return _partition_opamp(by_fn)

    if _is_logic_gate_topology(by_fn):
        return _partition_logic_gates(by_fn)

    # Optocouplers before the generic array heuristic: an opto's roles
    # (anode/cathode vs collector/emitter) are semantic, not a shared
    # stem + channel suffix, so it needs its own grouping.
    if _is_optocoupler_topology(normalized):
        return _partition_optocoupler(normalized)

    # Generic catch-all: N identical channel blocks (regulators, drivers,
    # transistor / diode arrays). Tried last — most permissive.
    if _is_channel_array_topology(normalized):
        return _partition_channel_array(normalized)

    return None


_NAME_LOOKS_LIKE_ANALOG_OUTPUT = re.compile(r"\bOUT\d*\b|\bO\d+\b", re.I)
_NAME_LOOKS_LIKE_ANALOG_INPUT = re.compile(r"\bIN\d*[+\-]?\b|\bI\d+\b", re.I)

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
    """Return a copy of ``pins`` where ambiguous ``*_io`` classifications
    are split into ``*_in`` / ``*_out`` using NAME hints.

    Two name conventions, both universal in their domain:
      - **Op-amp**: ``analog_io`` with name ``OUT[n]`` → ``analog_out``;
        name ``IN[n][+/-]`` → ``analog_in``.
      - **74xx logic**: ``digital_io`` with name ``[n]Y[n]`` →
        ``digital_out``; name ``[n][A-X excl I,Y][n]`` → ``digital_in``.

    Pins that don't match a known naming pattern keep their original
    classification; the topology check upstream then rejects the chip
    rather than mis-partition.
    """
    out: list = []
    for p in pins:
        fn = (getattr(p, "function", None) or "unclassified").lower()
        name = (getattr(p, "name", None) or "").strip()
        if fn == "analog_io" and name:
            if _NAME_LOOKS_LIKE_ANALOG_OUTPUT.search(name):
                out.append(_Pin(p.number, name, "analog_out"))
                continue
            if _NAME_LOOKS_LIKE_ANALOG_INPUT.search(name):
                out.append(_Pin(p.number, name, "analog_in"))
                continue
        elif fn == "digital_io" and name:
            if _NAME_LOOKS_LIKE_LOGIC_OUTPUT.match(name):
                out.append(_Pin(p.number, name, "digital_out"))
                continue
            if _NAME_LOOKS_LIKE_LOGIC_INPUT.match(name):
                out.append(_Pin(p.number, name, "digital_in"))
                continue
        out.append(p)
    return out


# --- op-amp / comparator detection ----------------------------------------


# Function names that should be the ONLY classifications present on an
# op-amp / comparator. Any other functions (clock, reset, enable, …) means
# this isn't a plain op-amp chip and we shouldn't auto-partition.
_OPAMP_ALLOWED_FUNCTIONS = frozenset({
    "analog_out", "analog_in", "power_in", "ground",
})


def _is_opamp_topology(by_fn: dict[str, list]) -> bool:
    """True iff the pin distribution matches a multi-op-amp chip:
    N ≥ 2 outputs, exactly 2N inputs, exactly 2 power pins, nothing else."""
    outs = by_fn.get("analog_out", [])
    ins = by_fn.get("analog_in", [])
    pwr_in = by_fn.get("power_in", [])
    gnd = by_fn.get("ground", [])

    n_out = len(outs)
    n_in = len(ins)
    n_pwr = len(pwr_in) + len(gnd)

    # Single op-amp (N=1) emits cleanly as a single-unit symbol —
    # KiCad's stock convention is one body with V+ on top, V- on bottom.
    # Only enable auto-partition for genuinely multi-unit chips.
    if n_out < 2:
        return False

    if n_in != 2 * n_out:
        return False

    # Must have exactly V+ + V- — anything else (e.g. an extra reference
    # pin) isn't a plain op-amp.
    if n_pwr != 2:
        return False

    # No other classified functions allowed. ``unclassified`` is fine because
    # the extractor sometimes can't read every pin label; we treat unclassified
    # the same as "not present" here.
    other = sum(
        len(v) for k, v in by_fn.items()
        if k not in _OPAMP_ALLOWED_FUNCTIONS and k != "unclassified"
    )
    return other == 0


def _partition_opamp(by_fn: dict[str, list]) -> list[list[str]]:
    """Pair each output with its 2 nearest inputs by pin-number distance.

    Algorithm:
      1. Sort outputs by natural pin order (so unit numbering matches
         a sensible left-to-right reading of the chip's pinout).
      2. For each output, find the 2 unused inputs with the smallest
         natural-pin-key distance to that output's pin number.
      3. Pin numbers are typically interleaved on op-amp chips
         (LM358 SOIC-8: 1=OUT1, 2=IN1-, 3=IN1+, 5=IN2+, 6=IN2-, 7=OUT2),
         so distance-based pairing matches the datasheet's grouping.
      4. Power pins (V+ / V-) become the last unit.

    The 2 nearest-input heuristic is what makes this robust across
    pinout variants (DIP vs SOIC vs MSOP often re-order pins).
    """
    outs = sorted(by_fn["analog_out"], key=lambda p: natural_pin_key(p.number))
    ins = list(by_fn["analog_in"])
    pwr_in = by_fn.get("power_in", [])
    gnd = by_fn.get("ground", [])

    units: list[list[str]] = []
    used_in_numbers: set[str] = set()

    for out in outs:
        out_key = natural_pin_key(out.number)
        # Compute distance from each unused input to this output. The
        # natural-pin-key is a tuple — convert to an int by taking the
        # last digit-component so we can compute simple absolute deltas.
        # Pin numbers are always numeric for op-amps (no BGA designators),
        # so int(p.number) is safe.
        available = [
            (abs(_pin_distance(out.number, ip.number)), ip)
            for ip in ins if ip.number not in used_in_numbers
        ]
        available.sort(key=lambda t: (t[0], natural_pin_key(t[1].number)))
        chosen = [ip for _, ip in available[:2]]
        unit = [out.number, *(ip.number for ip in chosen)]
        units.append(unit)
        used_in_numbers.update(ip.number for ip in chosen)

    # Power unit — V+ first, V- second by convention.
    power_unit = [p.number for p in pwr_in] + [p.number for p in gnd]
    units.append(power_unit)
    return units


# --- 74xx logic gate detection -------------------------------------------


_LOGIC_ALLOWED_FUNCTIONS = frozenset({
    "digital_out", "digital_in", "power_in", "ground", "nc",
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
    return other == 0


def _partition_logic_gates(by_fn: dict[str, list]) -> list[list[str]]:
    """Group inputs / outputs into K-input gates.

    74xx pin names universally carry the gate index as a leading digit
    (``1A``, ``1Y``, ``2A``, ``2Y``, …); when every signal name follows
    that convention, group strictly by name-prefix gate index. That
    matches the datasheet exactly even when the chip's pin numbers
    aren't sequential (e.g. 74HC10 triple 3-input has gate 1 = pins
    1, 2, 13, 12 — not contiguous).

    When the name convention isn't consistent (single-gate chips with
    just ``A``/``B``/``Y``, or extractor missed reading some names),
    fall back to distance-based greedy pairing — each output grabs its
    K nearest inputs by pin number.

    NC pins land in the power unit alongside V+ / V- (matches KiCad's
    stock convention for chips like 74HC20 that have unused pins).
    """
    n_out = len(by_fn["digital_out"])
    n_in = len(by_fn["digital_in"])
    k = n_in // n_out

    outs = list(by_fn["digital_out"])
    ins = list(by_fn["digital_in"])

    by_gate = _group_by_gate_index_prefix(outs, ins, k, n_out)
    if by_gate is not None:
        units = by_gate
    else:
        units = _greedy_distance_pairing(outs, ins, k)

    # Power + NC pins all live in the last unit.
    power = (
        [p.number for p in by_fn.get("power_in", [])]
        + [p.number for p in by_fn.get("ground", [])]
        + [p.number for p in by_fn.get("nc", [])]
    )
    units.append(power)
    return units


_GATE_INDEX_PREFIX_RE = re.compile(r"^(\d+)[A-Z]\d*$", re.I)


def _group_by_gate_index_prefix(
    outs: list, ins: list, k: int, n_gates: int,
) -> Optional[list[list[str]]]:
    """When every input/output name has a gate-index prefix (``1A``,
    ``2Y``, …), return a partition keyed by that index. Returns ``None``
    if the convention isn't consistent — caller falls back to
    distance-based pairing."""

    def gate_index_of(p) -> Optional[int]:
        m = _GATE_INDEX_PREFIX_RE.match((getattr(p, "name", None) or "").strip())
        return int(m.group(1)) if m else None

    by_gate: dict[int, dict] = {}
    for p in outs + ins:
        idx = gate_index_of(p)
        if idx is None:
            return None
        slot = by_gate.setdefault(idx, {"out": None, "ins": []})
        if p in outs:
            if slot["out"] is not None:    # two outputs sharing index 1 — bail
                return None
            slot["out"] = p
        else:
            slot["ins"].append(p)

    # Every gate must have exactly 1 output + K inputs.
    if len(by_gate) != n_gates:
        return None
    for slot in by_gate.values():
        if slot["out"] is None or len(slot["ins"]) != k:
            return None

    # Sort gates by index for stable ordering.
    units: list[list[str]] = []
    for idx in sorted(by_gate):
        slot = by_gate[idx]
        ins_sorted = sorted(slot["ins"], key=lambda p: natural_pin_key(p.number))
        units.append([slot["out"].number, *(ip.number for ip in ins_sorted)])
    return units


def _greedy_distance_pairing(outs: list, ins: list, k: int) -> list[list[str]]:
    """Fallback: each output (sorted by pin number) grabs its K nearest
    unused inputs by pin-number distance. Same heuristic as the op-amp
    partition. Used when name-based grouping can't be applied."""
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
# Octal is the widest mainstream array (ULN2803, 8-ch resistor/diode nets);
# beyond that a "K-channel" match is far more likely to be an MCU port.
_ARRAY_MAX_CHANNELS = 8
_ARRAY_MIN_BLOCK_SIZE = 2
# Non-power signal pins that carry no channel index (e.g. a common-anode
# net's shared node). Kept tight so MCUs / peripheral chips with several
# specially-named pins don't slip through as arrays.
_ARRAY_MAX_LEFTOVER = 1


def _channel_array_partition(pins: list) -> Optional[list[list[str]]]:
    """Core of the generic array heuristic. Returns a per-channel partition
    when the signal pins form K≥2 identical blocks, else ``None``.

    Groups pins by the trailing channel index stripped from each name; the
    residual stem identifies the pin's role WITHIN a channel. A channel
    suffix WINS over the power-function classification, so a regulator's
    ``IN1`` / ``OUT1`` (tagged ``power_in`` / ``power_out`` by the
    extractor) stay per-channel while a bare ``VCC`` / ``GND`` is shared.
    A match requires every channel to carry the exact same set of stems
    (identical blocks) and each block to hold ≥2 pins."""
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
        split = _split_channel_suffix(name)
        if split is not None:
            stem, ch = split
            channeled.setdefault(ch, []).append((stem, p))
        elif _is_power_or_common(p):
            shared.append(p)
        else:
            leftover.append(p)

    if not channeled:
        return None
    if len(leftover) > _ARRAY_MAX_LEFTOVER:
        return None

    k = len(channeled)
    if k < _ARRAY_MIN_CHANNELS or k > _ARRAY_MAX_CHANNELS:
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
# or a single ``A``-``D`` letter (``OUTA``, ``INB``). The stem must be
# non-empty so a bare ``1`` or ``A`` isn't split into an empty role.
_CHANNEL_DIGIT_SUFFIX = re.compile(r"^(?P<stem>.*\D)(?P<ch>\d+)$")
_CHANNEL_LETTER_SUFFIX = re.compile(r"^(?P<stem>.+?)(?P<ch>[A-D])$", re.I)


def _split_channel_suffix(name: str) -> Optional[tuple[str, str]]:
    """Split ``name`` into ``(stem, channel)`` by stripping a trailing
    channel index. Digit suffixes win over letter suffixes (``OUT1`` →
    ``OUT`` / ``1``). Returns ``None`` when the name carries no channel
    index (``IN``, ``GND``, a bare ``A``)."""
    if not name:
        return None
    m = _CHANNEL_DIGIT_SUFFIX.match(name)
    if m:
        return m.group("stem").upper(), m.group("ch")
    m = _CHANNEL_LETTER_SUFFIX.match(name)
    if m:
        return m.group("stem").upper(), m.group("ch").upper()
    return None


def _channel_sort_key(ch: str):
    """Order channels numerically when they're digits, alphabetically
    otherwise, so unit numbering reads 1, 2, 10 (not 1, 10, 2) and A, B, C."""
    return (0, int(ch)) if ch.isdigit() else (1, ch)


def _pin_distance(a: str, b: str) -> int:
    """Absolute distance between two pin numbers.

    Op-amp pin numbers are always pure integers (no BGA designators), so
    a direct int subtraction is the right metric. Falls back to a coarse
    string-comparison-based distance for non-numeric pin numbers so the
    function doesn't crash on weird input — but op-amp topology check
    upstream should prevent that case from ever firing.
    """
    try:
        return abs(int(a) - int(b))
    except (TypeError, ValueError):
        # Lex distance is a poor proxy but better than crashing.
        return abs(hash(a) - hash(b)) % 1000


__all__ = [
    "infer_unit_partition",
]
