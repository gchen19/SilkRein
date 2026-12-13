"""Role-based pin banking for mid-size parts (SR-87 session 1).

The plain :func:`kicad_mcp.symbols.layout.lay_out` alternates signal pins
L/R by pin number — fine for an 8-pin op-amp, illegible for a 48-pin MCU
(the "single dense pin column" failure). This module classifies pins into
**banks** by role using a data-driven pattern table, then lays the banks
out per KLC-style convention:

  - power rails        → top (grouped by rail, ``power_in`` typed)
  - ground / negative supply / thermal pad → bottom
  - control / debug / clock (RESET, BOOT, SWD, JTAG, XTAL, EN) → left
  - analog (VREF / ADC / DAC / AIN)  → left, below control
  - classified inputs  → left;  classified outputs / bidirectional → right
  - IO ports (PA0…PA15, GPIO0…, P1.0…) → contiguous numerically-ordered
    runs, whole port groups balanced between left and right
  - unmatched pins     → a visible **"other"** bank on the right (counted
    in the report — never silently mixed into another bank)
  - NC pins            → right, bottom-most, typed ``no_connect``

A one-grid-slot **gap** separates adjacent banks on the same side, so the
grouping is visible at a glance.

Classification is deterministic: the rule table is ordered (first match
wins), names are matched segment-by-segment for multiplexed pins
("PB3/JTDO"), and every layout ordering is a total sort — the same pin
set always yields byte-identical output regardless of input order.

Electrical types are ERC-load-bearing (repo gotcha: KiCad's
``power_pin_not_driven`` needs supply pins typed ``power_in``): the
power/ground banks force ``power_in`` (or keep an extractor-declared
``power_out``); the NC bank forces ``no_connect``. Other banks defer to
the extractor's function when specific, else use a conservative
bank-default (``passive`` for analog/other, ``bidirectional`` for ports,
``input`` for control).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Optional

from silkroute.core.authoring.sch.pin_roles import _normalize_segments
from silkroute.parts.symbols.layout import (
    FUNCTION_TO_ELECTRICAL,
    MIN_BODY_HALF,
    PIN_LENGTH,
    PIN_SPACING,
    LaidOutPin,
    PinElectricalType,
    PinSide,
    PinSpec,
    SymbolLayout,
    _ceil_to,
    natural_pin_key,
)

# Pin-count threshold for the "auto" banking mode in
# build_symbol_from_extraction: parts with at least this many pins get the
# banked layout; smaller parts keep the legacy alternate-L/R layout
# (byte-identical to pre-SR-87 output).
BANKED_LAYOUT_MIN_PINS = 12

# Pin-count threshold for the "auto" MULTI-UNIT mode (SR-87 session 2): parts
# with at least this many pins split their banks across separately-placeable
# KiCad units (IO port units + a control/analog unit + a dedicated power
# unit) instead of one giant banked body. Below it, the single-unit banked
# layout stays (byte-identical to session-1 output — the 48-pin MCU fixture
# renders fine as one body; a 100-pin LQFP does not).
BANKED_MULTI_UNIT_MIN_PINS = 64

# Per-unit pin ceiling for non-power units. Whole port groups pack into a
# unit until the next group would exceed this; a single group larger than
# the ceiling (flat GPIO0…GPIO99 numbering on BGAs) paginates into
# consecutive ceiling-sized chunks, one unit per chunk. 48 pins ≈ 24 rows
# per side ≈ 61 mm of body — the largest column that still reads on A3.
UNIT_MAX_PINS = 48


# --- bank identifiers ---------------------------------------------------------

BANK_POWER = "power"
BANK_GROUND = "ground"
BANK_CONTROL = "control"
BANK_ANALOG = "analog"
BANK_PORT = "port"          # expands to "port:<GROUP>" per port group
BANK_SIGNAL_IN = "signal_in"
BANK_SIGNAL_OUT = "signal_out"
BANK_OTHER = "other"
BANK_NC = "nc"


@dataclass(frozen=True)
class BankRule:
    """One row of the classification table.

    ``pattern`` is applied with ``re.fullmatch`` (case-insensitive) to each
    normalized name segment of the pin. ``group_pattern``, when set, extracts
    the port-group key from the match (port banks only).
    """
    bank: str
    pattern: str
    description: str
    group: Optional[str] = None   # None, or a template like "P{letter}"


# Ordered rule table — first match wins. NC outranks everything (a pin the
# datasheet calls NC is never anything else); ground outranks power so
# VSS*/GND* never match the V-rail patterns; ports outrank control so PA13
# (SWDIO alt function) stays in its port run.
BANK_RULES: tuple[BankRule, ...] = (
    BankRule(
        BANK_NC,
        r"NC|N\.?C\.?|DNC|DNU|NOT?_?CONNECTED?|RSVD\d*|RESERVED\d*",
        "no-connect / reserved",
    ),
    BankRule(
        BANK_GROUND,
        r"[APDIO]?GND[A-Z0-9_]*|VSS[A-Z0-9_]*|GNDA|AGND|PGND|DGND|"
        r"EP(?:AD)?|E_?PAD|EXPOSED_?PAD|THERMAL_?PAD|PAD|TAB|"
        r"V-|VEE[A-Z0-9_]*",
        "ground / negative supply / thermal pad",
    ),
    BankRule(
        BANK_POWER,
        r"V(?:DD|CC|BAT|PP|CORE|SYS|BUS|AUX|IO|REG|CAP|LDO)[A-Z0-9_+]*|"
        r"VIN\d*|VOUT\d*|AVDD[A-Z0-9_]*|DVDD[A-Z0-9_]*|PVDD[A-Z0-9_]*|"
        r"AVCC[A-Z0-9_]*|DVCC[A-Z0-9_]*|V\+|VS\+?",
        "positive supply rail",
    ),
    # Port rules before control/analog: a multiplexed name like "PA13"
    # (SWDIO alt) belongs with its port run.
    BankRule(
        BANK_PORT, r"P(?P<letter>[A-Z])(?P<idx>\d{1,2})",
        "IO port, letter style (PA0…PA15)", group="P{letter}",
    ),
    BankRule(
        BANK_PORT, r"P(?P<num>\d)\.(?P<idx>\d{1,2})",
        "IO port, dotted style (P1.0…P1.7)", group="P{num}",
    ),
    BankRule(
        BANK_PORT, r"PIO(?P<num>\d)_(?P<idx>\d{1,2})",
        "IO port, PIO style (PIO0_5)", group="PIO{num}",
    ),
    BankRule(
        BANK_PORT, r"GPIO_?(?P<idx>\d{1,3})",
        "IO port, flat GPIO numbering", group="GPIO",
    ),
    BankRule(
        BANK_PORT, r"IO_?(?P<idx>\d{1,3})",
        "IO port, flat IO numbering", group="IO",
    ),
    BankRule(
        BANK_CONTROL,
        r"N?RST[A-Z0-9_]*|N?RESET[A-Z0-9_]*|MCLR[A-Z0-9_]*|"
        r"BOOT[A-Z0-9_]*|"
        r"SWDIO|SWCLK|SWO|SWDIO[A-Z0-9_]*|"
        r"JT(?:AG|MS|CK|DI|DO)[A-Z0-9_]*|TMS|TCK|TDI|TDO|N?TRST|"
        r"XTAL\d*[A-Z0-9_]*|XIN|XOUT|EXTAL|"
        r"OSC\d*_?(?:IN|OUT)|OSC32_(?:IN|OUT)|"
        r"EN(?:ABLE)?\d*|CE|STBY|WAKE[A-Z0-9_]*|SLEEP|TEST|DBG[A-Z0-9_]*",
        "control / debug / clock",
    ),
    BankRule(
        BANK_ANALOG,
        r"VREF[+\-]?[A-Z0-9_]*|AREF|AIN\d+[A-Z0-9_]*|"
        r"ADC[A-Z0-9_]*|DAC[A-Z0-9_]*|A\d{1,2}|AN\d+[A-Z0-9_]*|"
        r"COMP\d*[+\-]?|IN[+\-]|VINP\d*|VINN\d*",
        "analog (references / converters / analog IO)",
    ),
)


# Extractor-function fallback when no name rule matches. Signal direction
# functions steer left (inputs) / right (outputs + bidi); everything else
# lands in the visible "other" bank.
_FUNCTION_FALLBACK_BANK: dict[str, str] = {
    "ground": BANK_GROUND,
    "nc": BANK_NC,
    "power_in": BANK_POWER,
    "power_out": BANK_POWER,
    "analog_io": BANK_ANALOG,
    "analog_in": BANK_ANALOG,
    "analog_out": BANK_ANALOG,
    "clock": BANK_CONTROL,
    "reset": BANK_CONTROL,
    "enable": BANK_CONTROL,
    "digital_in": BANK_SIGNAL_IN,
    "digital_out": BANK_SIGNAL_OUT,
    "digital_io": BANK_SIGNAL_OUT,   # bidirectional reads best on the right
}

# Conservative electrical-type default per bank, used when the extractor's
# function doesn't already pin down a specific KiCad type.
_BANK_DEFAULT_ELECTRICAL: dict[str, PinElectricalType] = {
    BANK_POWER: "power_in",
    BANK_GROUND: "power_in",
    BANK_NC: "no_connect",
    BANK_ANALOG: "passive",
    BANK_PORT: "bidirectional",
    BANK_CONTROL: "input",
    BANK_SIGNAL_IN: "input",
    BANK_SIGNAL_OUT: "output",
    BANK_OTHER: "passive",
}

_COMPILED_RULES: tuple[tuple[BankRule, re.Pattern], ...] = tuple(
    (rule, re.compile(rule.pattern, re.IGNORECASE)) for rule in BANK_RULES
)


@dataclass
class BankedPin:
    """One pin with its bank assignment resolved."""
    spec: PinSpec
    bank: str                    # BANK_* constant ("port" for all port banks)
    bank_key: str                # bank id incl. port group, e.g. "port:PA"
    group: Optional[str]         # port-group key ("PA"), None for non-ports
    group_index: int             # numeric index within the port group (PA3 → 3)
    rule_index: int              # matched rule's position (999 = fallback)
    electrical_type: PinElectricalType = "unspecified"


@dataclass
class BankingReport:
    """What the classifier decided — surfaced in SymbolBuildResult so a rule
    miss is visible in the tool result, never silent.

    ``units`` (SR-87 session 2) is empty for the single-unit banked layout; the
    banked multi-unit layout fills it with one ``{unit, role, count, banks}``
    entry per emitted KiCad unit, and each ``banks`` entry additionally
    carries the ``unit`` it landed in.
    """
    banks: list[dict] = field(default_factory=list)   # ordered {bank, side, count, pins}
    port_groups: dict[str, list[str]] = field(default_factory=dict)
    other_pins: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    units: list[dict] = field(default_factory=list)   # {unit, role, count, banks}

    def to_dict(self) -> dict:
        return {
            "banks": [dict(b) for b in self.banks],
            "port_groups": {k: list(v) for k, v in self.port_groups.items()},
            "other_pins": list(self.other_pins),
            "counts": dict(self.counts),
            "units": [dict(u) for u in self.units],
        }



def classify_bank(pin: PinSpec) -> BankedPin:
    """Classify one pin against the rule table (first match wins, segments
    tried in name order), falling back to the extractor function, then to
    the visible "other" bank."""
    segments = _normalize_segments(pin.name)
    for seg in segments:
        for idx, (rule, rx) in enumerate(_COMPILED_RULES):
            m = rx.fullmatch(seg)
            if not m:
                continue
            group: Optional[str] = None
            group_index = 0
            if rule.group is not None:
                group = rule.group.format(**{
                    k: v for k, v in m.groupdict().items() if v is not None
                })
                idx_s = m.groupdict().get("idx")
                group_index = int(idx_s) if idx_s and idx_s.isdigit() else 0
            bank_key = f"{rule.bank}:{group}" if group else rule.bank
            return BankedPin(
                spec=pin, bank=rule.bank, bank_key=bank_key,
                group=group, group_index=group_index, rule_index=idx,
                electrical_type=_electrical_for(rule.bank, pin.function),
            )
    func = (pin.function or "unclassified").lower()
    bank = _FUNCTION_FALLBACK_BANK.get(func, BANK_OTHER)
    return BankedPin(
        spec=pin, bank=bank, bank_key=bank, group=None, group_index=0,
        rule_index=999,
        electrical_type=_electrical_for(bank, pin.function),
    )


def _electrical_for(bank: str, function: Optional[str]) -> PinElectricalType:
    """Resolve the KiCad electrical type for a banked pin.

    Power / ground / NC banks are authoritative (ERC depends on them);
    other banks keep a specific extractor-declared type and only use the
    bank default when the extractor said nothing useful.
    """
    func = (function or "unclassified").lower()
    base = FUNCTION_TO_ELECTRICAL.get(func)
    if bank == BANK_POWER:
        return base if base in ("power_in", "power_out") else "power_in"
    if bank == BANK_GROUND:
        return "power_in"
    if bank == BANK_NC:
        return "no_connect"
    if base is not None and base != "unspecified":
        return base
    return _BANK_DEFAULT_ELECTRICAL[bank]


def classify_banks(pins: list[PinSpec]) -> list[BankedPin]:
    """Classify every pin. Order-preserving; deterministic."""
    return [classify_bank(p) for p in pins]


# --- differential-pair adjacency ----------------------------------------------
#
# Two pins form a differential pair when their normalized names differ only by
# a trailing polarity marker: ``+``/``-`` (D+/D-) or ``_P``/``_N``
# (RXD_P/RXD_N). A KLC-legible symbol keeps the two halves of a pair on
# adjacent slots, positive above negative, so the pair reads as a unit and the
# routed diff-pair is obvious on the schematic. The underscore-less bare
# ``P``/``N`` suffix is deliberately NOT treated as a polarity marker — it would
# false-pair "VIN"/"VIP" or split "EN".

_DIFF_PAIR_RE = re.compile(r"(?P<base>.+?)(?P<pol>\+|-|_P|_N)", re.IGNORECASE)


def diff_pair_key(name: str) -> Optional[tuple[str, int]]:
    """Return ``(base, polarity_rank)`` for a diff-pair member, else ``None``.

    ``polarity_rank`` is 0 for the positive half (``+`` / ``_P``) and 1 for the
    negative half (``-`` / ``_N``) — the pair's slot order. ``base`` is the
    upper-cased name with the polarity marker stripped; a pair is two pins
    sharing a ``base`` with opposite ranks.
    """
    n = _normalize_segments(name)[0]
    m = _DIFF_PAIR_RE.fullmatch(n)
    if not m:
        return None
    base = m.group("base").upper()
    if not base:
        return None
    pol = m.group("pol").upper()
    return (base, 0 if pol in ("+", "_P") else 1)


def _pair_adjacent(bank: list[BankedPin]) -> list[BankedPin]:
    """Reorder one already-sorted bank so diff-pair halves sit on consecutive
    slots in polarity order (positive first). Non-pair pins keep their order;
    a pair is anchored at the slot of whichever half sorted first, so the
    result stays a deterministic function of the pin set."""
    by_base: dict[str, list[BankedPin]] = {}
    for bp in bank:
        key = diff_pair_key(bp.spec.name)
        if key is not None:
            by_base.setdefault(key[0], []).append(bp)
    # Real pairs: exactly two members with opposite polarity ranks.
    pairs: dict[str, list[BankedPin]] = {}
    for base, members in by_base.items():
        ranks = {diff_pair_key(m.spec.name)[1] for m in members}
        if len(members) == 2 and ranks == {0, 1}:
            pairs[base] = sorted(
                members, key=lambda m: diff_pair_key(m.spec.name)[1])
    if not pairs:
        return bank

    result: list[BankedPin] = []
    placed: set[str] = set()
    for bp in bank:
        if bp.spec.number in placed:
            continue
        key = diff_pair_key(bp.spec.name)
        if key is not None and key[0] in pairs:
            for m in pairs[key[0]]:
                result.append(m)
                placed.add(m.spec.number)
        else:
            result.append(bp)
            placed.add(bp.spec.number)
    return result


# --- bank ordering + side assignment ------------------------------------------


def _rail_group(name: str) -> str:
    """Group key for power/ground rails: VDD_1/VDD_2 → "VDD"; GND×4 → "GND"."""
    n = _normalize_segments(name)[0]
    return re.sub(r"_?\d+$", "", n) or n


def _sorted_bank(pins: list[BankedPin]) -> list[BankedPin]:
    """Total order within a bank: rule precedence, then natural name, then
    natural pin number (names can repeat — GND × 4)."""
    return sorted(pins, key=lambda bp: (
        bp.rule_index,
        natural_pin_key(_normalize_segments(bp.spec.name)[0]),
        natural_pin_key(bp.spec.number),
    ))


def _sorted_port_bank(pins: list[BankedPin]) -> list[BankedPin]:
    """Port banks order strictly by numeric index (PA0, PA1, … PA15)."""
    return sorted(pins, key=lambda bp: (
        bp.group_index, natural_pin_key(bp.spec.number),
    ))


def _grouped_rail_banks(pins: list[BankedPin]) -> list[list[BankedPin]]:
    """Split a power/ground bank into per-rail groups (VDD | VDDA | VBAT),
    each group internally ordered, groups ordered by rail name with the
    plain digital rail (VDD/VCC) first when present."""
    by_rail: dict[str, list[BankedPin]] = {}
    for bp in pins:
        by_rail.setdefault(_rail_group(bp.spec.name), []).append(bp)

    def rail_rank(rail: str) -> tuple:
        # Plain digital rails first, then everything else alphabetically.
        primary = 0 if rail in ("VDD", "VCC", "GND", "VSS") else 1
        return (primary, natural_pin_key(rail))

    return [
        _sorted_bank(by_rail[rail])
        for rail in sorted(by_rail, key=rail_rank)
    ]


# Top/bottom pins sit every 3 grid slots (7.62 mm) instead of every slot:
# each supply pin grows a power symbol or net label in the schematic, and
# adjacent texts ("VCC" "VCC" at 2.54 mm, "VOUT""VOUT" at 5.08 mm) overlap
# at tighter pitches (eyeballed on the MCU + PMIC fixtures). The inter-bank
# gap is 5 slots (12.7 mm) so the rail grouping stays visible at the wider
# pitch.
_TB_PIN_STRIDE = 3
_TB_BANK_GAP = 4    # extra empty slots at a bank boundary (total 5-slot gap)

# ~1.0 mm per character at the 1.27 mm pin font — same heuristic the plain
# layout uses for horizontal name width.
_CHAR_WIDTH = 1.0


def _side_slots(
    banks: list[list[BankedPin]], *, stride: int = 1, bank_gap: int = 1,
) -> list[Optional[BankedPin]]:
    """Flatten ordered banks into grid slots. ``None`` slots are visible
    gaps: ``stride - 1`` empty slots between pins of one bank, ``bank_gap``
    extra empty slots at each bank boundary."""
    slots: list[Optional[BankedPin]] = []
    for bank in banks:
        if not bank:
            continue
        if slots:
            slots.extend([None] * bank_gap)
        for j, bp in enumerate(bank):
            if j:
                slots.extend([None] * (stride - 1))
            slots.append(bp)
    return slots


def lay_out_banked(pins: list[PinSpec]) -> tuple[SymbolLayout, BankingReport]:
    """Lay out ``pins`` as a single-unit symbol with role banks + gaps.

    Returns ``(layout, report)``. Raises ``ValueError`` on empty input or
    duplicate pin numbers (mirrors :func:`layout.lay_out`).
    """
    if not pins:
        raise ValueError("symbol layout requires ≥1 pin")
    if len(set(p.number for p in pins)) != len(pins):
        nums = [p.number for p in pins]
        dupes = sorted({n for n in nums if nums.count(n) > 1})
        raise ValueError(f"duplicate pin numbers not allowed: {dupes}")

    banked = classify_banks(pins)

    by_bank: dict[str, list[BankedPin]] = {}
    for bp in banked:
        by_bank.setdefault(bp.bank_key, []).append(bp)

    # --- assemble per-side ordered bank lists ---
    top_banks = _grouped_rail_banks(by_bank.get(BANK_POWER, []))
    bottom_banks = _grouped_rail_banks(by_bank.get(BANK_GROUND, []))

    # KLC-style duplicate-output demotion: a rail with several power_out
    # pins (VOUT on pins 13+14) keeps ONE power_out; the duplicates become
    # passive. Wiring all of them to the same net is the normal use, and
    # KiCad's pin_to_pin ERC errors on power_out × power_out — the emitted
    # symbol must survive its own intended hookup.
    _demote_duplicate_power_out(top_banks)

    left_banks: list[list[BankedPin]] = []
    right_banks: list[list[BankedPin]] = []
    for bank_id in (BANK_CONTROL, BANK_ANALOG, BANK_SIGNAL_IN):
        if by_bank.get(bank_id):
            left_banks.append(_sorted_bank(by_bank[bank_id]))
    for bank_id in (BANK_SIGNAL_OUT, BANK_OTHER):
        if by_bank.get(bank_id):
            right_banks.append(_sorted_bank(by_bank[bank_id]))

    # Port groups: whole groups, numerically ordered inside, groups sorted by
    # key; each group goes to the currently-shorter side (ties → left) so a
    # 32-pin dual-port MCU splits PA|PB instead of stacking one huge column.
    port_keys = sorted(
        (k for k in by_bank if k.startswith(f"{BANK_PORT}:")),
        key=lambda k: natural_pin_key(k.split(":", 1)[1]),
    )
    def _side_height(banks: list[list[BankedPin]]) -> int:
        n_pins = sum(len(b) for b in banks)
        n_gaps = max(0, sum(1 for b in banks if b) - 1)
        return n_pins + n_gaps

    for key in port_keys:
        group = _sorted_port_bank(by_bank[key])
        if _side_height(left_banks) <= _side_height(right_banks):
            left_banks.append(group)
        else:
            right_banks.append(group)

    # NC pins always land last on the right, visibly separated.
    if by_bank.get(BANK_NC):
        right_banks.append(_sorted_bank(by_bank[BANK_NC]))

    layout = _lay_out_sides(top_banks, bottom_banks, left_banks, right_banks)
    report = _build_report(
        top_banks, bottom_banks, left_banks, right_banks, banked)
    return layout, report


def _demote_duplicate_power_out(rail_banks: list[list[BankedPin]]) -> None:
    """KLC-style demotion, in place: within each rail group, keep ONE
    ``power_out`` pin; duplicates become ``passive`` (see caller comment)."""
    for rail in rail_banks:
        seen_out = False
        for bp in rail:
            if bp.electrical_type == "power_out":
                if seen_out:
                    bp.electrical_type = "passive"
                seen_out = True


def _lay_out_sides(
    top_banks: list[list[BankedPin]],
    bottom_banks: list[list[BankedPin]],
    left_banks: list[list[BankedPin]],
    right_banks: list[list[BankedPin]],
) -> SymbolLayout:
    """Geometry core shared by the single-unit banked layout and the per-unit
    multi-unit layout: ordered per-side bank lists → placed pins + body
    extents. Mutates the bank lists in place (diff-pair reorder) so the
    caller's report reflects the final slot order."""
    # Diff-pair adjacency: within each bank, keep the two halves of a
    # differential pair (RXD_P/RXD_N, D+/D-) on consecutive slots, positive
    # above negative. Applied in place so the report reflects the final order.
    for banks in (top_banks, bottom_banks, left_banks, right_banks):
        for i, bank in enumerate(banks):
            banks[i] = _pair_adjacent(bank)

    left_slots = _side_slots(left_banks)
    right_slots = _side_slots(right_banks)
    top_slots = _side_slots(top_banks, stride=_TB_PIN_STRIDE,
                            bank_gap=_TB_BANK_GAP)
    bottom_slots = _side_slots(bottom_banks, stride=_TB_PIN_STRIDE,
                               bank_gap=_TB_BANK_GAP)

    # --- body sizing (2.54 grid throughout) ---
    def _vertical_span(slots: list[Optional[BankedPin]]) -> tuple[float, float]:
        """(y_top, y_bottom) for a vertical run of slots, grid-aligned."""
        n = len(slots)
        if n == 0:
            return (0.0, 0.0)
        y_top = math.ceil((n - 1) / 2) * PIN_SPACING
        return (y_top, y_top - (n - 1) * PIN_SPACING)

    ly_top, ly_bot = _vertical_span(left_slots)
    ry_top, ry_bot = _vertical_span(right_slots)
    vert_extent = max(ly_top, -ly_bot, ry_top, -ry_bot, 0.0)

    # Top/bottom pin NAMES render vertically, descending INTO the body: the
    # top edge must clear the longest such name before the first left/right
    # pin row starts, or "VDD_1" collides with the topmost left-bank name
    # (eyeballed on the MCU fixture — the LIMITATIONS.md pin-convention
    # blind spot area).
    def _name_clear(slots: list[Optional[BankedPin]]) -> float:
        longest = max(
            (len(bp.spec.name) for bp in slots if bp is not None), default=0)
        return longest * _CHAR_WIDTH + PIN_SPACING if longest else 0.0

    lr_top = max(ly_top, ry_top, 0.0)
    lr_bot = min(ly_bot, ry_bot, 0.0)
    body_half_h = max(
        vert_extent + PIN_SPACING,
        (lr_top + _name_clear(top_slots)) if top_slots else 0.0,
        (-lr_bot + _name_clear(bottom_slots)) if bottom_slots else 0.0,
        MIN_BODY_HALF,
    )
    body_half_h = _ceil_to(body_half_h, PIN_SPACING)

    n_tb = max(len(top_slots), len(bottom_slots))
    horiz_extent = math.ceil((n_tb - 1) / 2) * PIN_SPACING if n_tb else 0.0
    max_name_l = max(
        (len(bp.spec.name) for bp in left_slots if bp is not None), default=0)
    max_name_r = max(
        (len(bp.spec.name) for bp in right_slots if bp is not None), default=0)
    name_width = (max_name_l + max_name_r) * _CHAR_WIDTH + 2 * PIN_SPACING
    body_half_w = max(
        horiz_extent + PIN_SPACING,
        name_width / 2,
        MIN_BODY_HALF,
    )
    body_half_w = _ceil_to(body_half_w, PIN_SPACING)

    # --- place pins ---
    laid: list[LaidOutPin] = []
    for i, bp in enumerate(left_slots):
        if bp is None:
            continue
        y = ly_top - i * PIN_SPACING
        laid.append(_laid(bp, "L", -body_half_w - PIN_LENGTH, y, 0))
    for i, bp in enumerate(right_slots):
        if bp is None:
            continue
        y = ry_top - i * PIN_SPACING
        laid.append(_laid(bp, "R", body_half_w + PIN_LENGTH, y, 180))
    for i, bp in enumerate(top_slots):
        if bp is None:
            continue
        x = -math.ceil((len(top_slots) - 1) / 2) * PIN_SPACING + i * PIN_SPACING
        laid.append(_laid(bp, "T", x, body_half_h + PIN_LENGTH, 270))
    for i, bp in enumerate(bottom_slots):
        if bp is None:
            continue
        x = -math.ceil((len(bottom_slots) - 1) / 2) * PIN_SPACING + i * PIN_SPACING
        laid.append(_laid(bp, "B", x, -body_half_h - PIN_LENGTH, 90))

    return SymbolLayout(
        pins=laid,
        body_half_width=body_half_w,
        body_half_height=body_half_h,
    )


def _laid(bp: BankedPin, side: PinSide, x: float, y: float, angle: int) -> LaidOutPin:
    return LaidOutPin(
        number=bp.spec.number, name=bp.spec.name,
        electrical_type=bp.electrical_type,
        side=side, x=x, y=y, angle=angle,
    )


def _build_report(
    top_banks: list[list[BankedPin]],
    bottom_banks: list[list[BankedPin]],
    left_banks: list[list[BankedPin]],
    right_banks: list[list[BankedPin]],
    all_banked: list[BankedPin],
) -> BankingReport:
    report = BankingReport()
    for side, banks in (
        ("T", top_banks), ("B", bottom_banks),
        ("L", left_banks), ("R", right_banks),
    ):
        for bank in banks:
            if not bank:
                continue
            report.banks.append({
                "bank": bank[0].bank_key,
                "side": side,
                "count": len(bank),
                "pins": [f"{bp.spec.number}:{bp.spec.name}" for bp in bank],
            })
    port_members: dict[str, list[BankedPin]] = {}
    for bp in all_banked:
        report.counts[bp.bank_key] = report.counts.get(bp.bank_key, 0) + 1
        if bp.group is not None:
            port_members.setdefault(bp.group, []).append(bp)
        if bp.bank == BANK_OTHER:
            report.other_pins.append(f"{bp.spec.number}:{bp.spec.name}")
    # Deterministic regardless of input pin order: groups sorted by key,
    # members in numeric port order.
    report.port_groups = {
        key: [bp.spec.name for bp in _sorted_port_bank(port_members[key])]
        for key in sorted(port_members, key=natural_pin_key)
    }
    report.other_pins.sort(key=natural_pin_key)
    report.counts = dict(sorted(report.counts.items()))
    return report


# --- banked multi-unit planning (SR-87 session 2) -------------------------------
#
# Large parts (100-pin MCUs, BGAs) don't fit one legible body even with the
# banked layout — the fix is KiCad's own convention for big symbols: split
# the banks across separately-placeable UNITS. Unit roles, in emission order:
#
#   1. "misc"  — control / debug / clock + analog + classified signal +
#                "other" pins. The part's identity unit; placed first.
#   2. "io"    — IO port groups, whole groups packed per unit up to
#                UNIT_MAX_PINS; an oversized flat group (GPIO0…GPIO99)
#                paginates into ceiling-sized chunks, one unit per chunk.
#   3. "power" — every supply / ground / thermal-pad / NC pin, LAST (the
#                KiCad multi-unit convention: LM358 unit 3, 74xx unit N+1).
#                Pins keep their bank-resolved electrical types, so supply
#                pins stay ``power_in`` — the ``power_pin_not_driven`` ERC
#                contract survives the unit split.
#
# Planning is a total function of the pin set: banks and groups are sorted,
# packing is first-fit in sorted order, so the same pins always produce the
# same units regardless of input order.

UNIT_ROLE_MISC = "misc"
UNIT_ROLE_IO = "io"
UNIT_ROLE_POWER = "power"


@dataclass
class PlannedUnit:
    """One planned KiCad unit: an ordered list of pin groups (banks / port
    groups / pagination chunks) that will lay out together."""
    role: str                            # UNIT_ROLE_* constant
    banks: list[list[BankedPin]]

    @property
    def pin_count(self) -> int:
        return sum(len(b) for b in self.banks)

    def pin_numbers(self) -> list[str]:
        return [bp.spec.number for bank in self.banks for bp in bank]


def _chunk_group(group: list[BankedPin], ceiling: int) -> list[list[BankedPin]]:
    """Split an already-ordered group into consecutive chunks of ≤ ceiling."""
    if len(group) <= ceiling:
        return [group]
    return [group[i:i + ceiling] for i in range(0, len(group), ceiling)]


def _pack_groups(
    groups: list[list[BankedPin]], ceiling: int, role: str,
) -> list[PlannedUnit]:
    """Pack ordered pin groups into units, first-fit in order: a group joins
    the current unit unless that would exceed ``ceiling`` (whole groups only;
    oversized groups are pre-chunked)."""
    units: list[PlannedUnit] = []
    current: list[list[BankedPin]] = []
    current_count = 0
    for group in groups:
        for chunk in _chunk_group(group, ceiling):
            if current and current_count + len(chunk) > ceiling:
                units.append(PlannedUnit(role=role, banks=current))
                current, current_count = [], 0
            current.append(chunk)
            current_count += len(chunk)
    if current:
        units.append(PlannedUnit(role=role, banks=current))
    return units


def plan_banked_units(pins: list[PinSpec]) -> Optional[list[PlannedUnit]]:
    """Plan a bank→unit split for ``pins``. Returns ``None`` when the split
    degenerates (fewer than 2 units, or no non-power unit) — the caller
    falls back to the single-unit banked layout.

    Raises ``ValueError`` on empty input or duplicate pin numbers (mirrors
    :func:`lay_out_banked`).
    """
    if not pins:
        raise ValueError("symbol layout requires ≥1 pin")
    if len(set(p.number for p in pins)) != len(pins):
        nums = [p.number for p in pins]
        dupes = sorted({n for n in nums if nums.count(n) > 1})
        raise ValueError(f"duplicate pin numbers not allowed: {dupes}")

    banked = classify_banks(pins)
    by_bank: dict[str, list[BankedPin]] = {}
    for bp in banked:
        by_bank.setdefault(bp.bank_key, []).append(bp)

    # Misc unit(s): the part's identity — control, analog, classified
    # signals, and the visible "other" bank, in the single-unit side order.
    misc_groups = [
        _sorted_bank(by_bank[bank_id])
        for bank_id in (BANK_CONTROL, BANK_ANALOG, BANK_SIGNAL_IN,
                        BANK_SIGNAL_OUT, BANK_OTHER)
        if by_bank.get(bank_id)
    ]
    misc_units = _pack_groups(misc_groups, UNIT_MAX_PINS, UNIT_ROLE_MISC)

    # IO units: whole port groups in sorted-key order.
    port_keys = sorted(
        (k for k in by_bank if k.startswith(f"{BANK_PORT}:")),
        key=lambda k: natural_pin_key(k.split(":", 1)[1]),
    )
    io_groups = [_sorted_port_bank(by_bank[key]) for key in port_keys]
    io_units = _pack_groups(io_groups, UNIT_MAX_PINS, UNIT_ROLE_IO)

    # Power unit: rails + grounds + NC, always one unit, always last.
    power_banks = (
        _grouped_rail_banks(by_bank.get(BANK_POWER, []))
        + _grouped_rail_banks(by_bank.get(BANK_GROUND, []))
    )
    if by_bank.get(BANK_NC):
        power_banks.append(_sorted_bank(by_bank[BANK_NC]))
    power_units = (
        [PlannedUnit(role=UNIT_ROLE_POWER, banks=power_banks)]
        if power_banks else []
    )

    units = misc_units + io_units + power_units
    if len(units) < 2 or not (misc_units or io_units):
        return None
    return units


def _lay_out_planned_unit(unit: PlannedUnit) -> tuple[
    list[list[BankedPin]], list[list[BankedPin]],
    list[list[BankedPin]], list[list[BankedPin]], SymbolLayout,
]:
    """Assign the unit's groups to sides and run the shared geometry core.

    Side rules per role:
      - power: supply rails top, ground rails bottom, NC right — the
        single-unit convention, minus everything that lives elsewhere now.
      - misc: control / analog / inputs left; outputs / other right (same
        semantic sides as the single-unit banked layout).
      - io: groups balanced left/right by running height (ties → left),
        in planned order.

    Returns ``(top, bottom, left, right, layout)`` — the (possibly
    diff-pair-reordered) side lists feed the report.
    """
    top: list[list[BankedPin]] = []
    bottom: list[list[BankedPin]] = []
    left: list[list[BankedPin]] = []
    right: list[list[BankedPin]] = []

    if unit.role == UNIT_ROLE_POWER:
        for bank in unit.banks:
            if bank[0].bank == BANK_POWER:
                top.append(bank)
            elif bank[0].bank == BANK_GROUND:
                bottom.append(bank)
            else:                       # NC
                right.append(bank)
        _demote_duplicate_power_out(top)
    elif unit.role == UNIT_ROLE_MISC:
        for bank in unit.banks:
            if bank[0].bank in (BANK_CONTROL, BANK_ANALOG, BANK_SIGNAL_IN):
                left.append(bank)
            else:                       # signal_out / other
                right.append(bank)
    else:                               # io
        def _height(banks: list[list[BankedPin]]) -> int:
            n_pins = sum(len(b) for b in banks)
            n_gaps = max(0, sum(1 for b in banks if b) - 1)
            return n_pins + n_gaps
        for bank in unit.banks:
            if _height(left) <= _height(right):
                left.append(bank)
            else:
                right.append(bank)

    layout = _lay_out_sides(top, bottom, left, right)
    return top, bottom, left, right, layout


def lay_out_banked_units(
    pins: list[PinSpec],
) -> tuple[list[SymbolLayout], BankingReport]:
    """Lay out ``pins`` as a banked MULTI-UNIT symbol (SR-87 session 2).

    Plans the bank→unit split via :func:`plan_banked_units`, then runs the
    shared banked geometry core per unit. Returns ``(unit_layouts, report)``
    where ``report.units`` records the unit plan and every ``report.banks``
    entry carries the unit it landed in.

    Raises ``ValueError`` when the pin set doesn't split into ≥2 meaningful
    units — callers should check :func:`plan_banked_units` first (or catch)
    and fall back to :func:`lay_out_banked`.
    """
    plan = plan_banked_units(pins)
    if plan is None:
        raise ValueError(
            "pin set does not split into multiple banked units — "
            "use lay_out_banked for the single-unit layout"
        )

    all_banked: list[BankedPin] = []
    layouts: list[SymbolLayout] = []
    report = BankingReport()
    for unit_no, unit in enumerate(plan, start=1):
        top, bottom, left, right, layout = _lay_out_planned_unit(unit)
        layouts.append(layout)
        unit_bank_keys: list[str] = []
        for side, banks in (("T", top), ("B", bottom),
                            ("L", left), ("R", right)):
            for bank in banks:
                if not bank:
                    continue
                unit_bank_keys.append(bank[0].bank_key)
                report.banks.append({
                    "bank": bank[0].bank_key,
                    "side": side,
                    "unit": unit_no,
                    "count": len(bank),
                    "pins": [f"{bp.spec.number}:{bp.spec.name}"
                             for bp in bank],
                })
                all_banked.extend(bank)
        report.units.append({
            "unit": unit_no,
            "role": unit.role,
            "count": unit.pin_count,
            "banks": unit_bank_keys,
        })

    # Whole-part rollups, same shape as the single-unit report.
    port_members: dict[str, list[BankedPin]] = {}
    for bp in all_banked:
        report.counts[bp.bank_key] = report.counts.get(bp.bank_key, 0) + 1
        if bp.group is not None:
            port_members.setdefault(bp.group, []).append(bp)
        if bp.bank == BANK_OTHER:
            report.other_pins.append(f"{bp.spec.number}:{bp.spec.name}")
    report.port_groups = {
        key: [bp.spec.name for bp in _sorted_port_bank(port_members[key])]
        for key in sorted(port_members, key=natural_pin_key)
    }
    report.other_pins.sort(key=natural_pin_key)
    report.counts = dict(sorted(report.counts.items()))
    return layouts, report


__all__ = [
    "BANKED_LAYOUT_MIN_PINS",
    "BANKED_MULTI_UNIT_MIN_PINS",
    "BANK_RULES",
    "BankRule",
    "BankedPin",
    "BankingReport",
    "PlannedUnit",
    "UNIT_MAX_PINS",
    "classify_bank",
    "classify_banks",
    "diff_pair_key",
    "lay_out_banked",
    "lay_out_banked_units",
    "plan_banked_units",
]
