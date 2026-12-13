"""Bypass-bank detection — Slice 1 of the bypass-cap rail placement pass.

A **bypass bank** is a supply-rail net (VBUS / PMID / VCC / 3V3 / …) bypassed by one
or more 2-pin capacitors that return to GND, tapping **one** multi-pin consumer IC
pin — or, behind the opt-in ``multi_pin_consumer`` lever (SR-838 case A), a pin GROUP
on one such consumer. This is the structural unit the future ``BypassCapRail`` Layer-2 motif lays
out as a cap row hanging off a rail offset from the IC's pin band (the gold pattern),
instead of the current fan-along-the-pin-band that lets the supply trunk weave the
caps (see ``design/sch_gd_bypass_cap_rail_pass_scope_2026-06-01.md``).

PURE STRUCTURAL — derived from the circuit netlist only, no placement. The
"should the motif fire" tightness decision (Slice 2) is a separate, placement-aware
predicate; detection just enumerates the banks.

Two things the netlist shape alone gets wrong: a connector is not a consumer
(SR-2075, declined on positive evidence, see ``_is_connector``), and a signal
net is not a supply rail (SR-2076 / SR-2103 — a net is a bank only on positive
evidence that it IS a supply, see ``_is_supply_net``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from silkroute.core.authoring.sch.net_roles import is_power_net
from silkroute.core.authoring.sch.pin_roles import pin_name_roles
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

from ..sch.power_symbols import power_symbol_for

# Net names treated as ground (the cap's return). Upper-cased compare.
_GND_NAMES = frozenset({"GND", "GNDA", "AGND", "DGND", "PGND", "GNDPWR", "VSS", "VSSA", "0"})

# A net carrying one of these parts is an OSCILLATOR net, never a supply rail —
# a crystal LOAD cap (chip pin ↔ cap ↔ GND) is topologically identical to a
# bypass cap, and treating it as one lets the bypass_rail motif weave the
# crystal net into a supply row (kit's /CLKIN\EXTAL ⊕ /VDDPLL net merge, SR-271).
# The ``_osc_caps`` exclusion in bypass_rail only protects caps the oscillator
# MOTIF detects; kit's crystal (bias resistor across it) defeats that detection,
# so the guard must live here, on pure structure.
_OSC_LIB_PREFIXES = ("Device:Crystal", "Device:Resonator", "Device:Oscillator")


# SR-2103: a bank is a SUPPLY rail's decoupling, so detection asks for positive
# evidence that the net is a supply before it calls the net a bank (see
# ``_is_supply_net``). The pin types that vouch for a supply pin on their own:
_SUPPLY_PIN_TYPES = frozenset({"power_in", "power_out"})

# Pin-name roles (``sch.pin_roles``) that name a decoupled node which is not a
# rail in ``net_roles`` vocabulary: ``DEC1``-``4`` / ``VCAP1`` (internal
# regulator), ``VREF+`` / ``AREF`` (reference), ``AVCC`` / ``VDDA`` (analog
# supply). Each takes a cap to ground as decoupling, never as a filter.
_SUPPLY_ROLES = frozenset({"int_reg", "vref", "analog_supply"})

# Decoupled supply pins that neither vocabulary names, each datasheet-checked
# and each present in the routine corpus on a ``passive`` stand-in symbol (so
# only the NET name can carry the evidence there):
#   * ``BIAS``   — LT8640/LT8640S pin 1: the internal regulator's supply input,
#                  bypassed with 1 uF (lt8640, lt8640s).
#   * ``LDOCAP`` — TPS7H4012 pin 6: the internal LDO's output, 1 uF to GND
#                  (tps7h4012).
_SUPPLY_PIN_STEMS = frozenset({"BIAS", "LDOCAP"})

# ``V+`` / ``V-`` / ``VS+`` / ``VCC-`` — an op-amp's split supply. ``is_power_net``
# reads only a LEADING sign as a rail, and the bare ``+`` / ``-`` input pins
# must not match, so the supply stem is required. ``VIN+`` is deliberately not
# here: on an INA or ADC it is a differential INPUT.
_SPLIT_SUPPLY_RE = re.compile(r"^(?:V|VS|VCC|VDD|VEE|VSS)[+-]$")

# ``VIN_5V`` / ``VDD_1V8`` / ``VCC_3V3`` — a rail stem qualified by a voltage.
# Only voltage spellings may follow the stem, so ``VOUT_SENSE`` / ``VIN_SNS``
# (signals that merely start with a rail stem) stay out.
_VOLTAGE_SUFFIX_RE = re.compile(r"^\d+V\d*$|^\d+P\d+V?$")


def _is_supply_name(name: str) -> bool:
    """True when ``name`` (a net or a pin name) spells a decoupled supply node."""
    if not name or not re.search(r"[A-Za-z0-9]", name):
        return False             # a bare ``+`` / ``-`` is an op-amp INPUT
    u = name.strip().upper()
    if is_power_net(u) or power_symbol_for(name) is not None:
        return True
    if pin_name_roles(u) & _SUPPLY_ROLES:
        return True
    if _SPLIT_SUPPLY_RE.match(u) or u in _SUPPLY_PIN_STEMS:
        return True
    head, *tail = u.split("_")
    return bool(tail) and is_power_net(head) and all(
        _VOLTAGE_SUFFIX_RE.match(t) for t in tail)


def _is_supply_net(net_name: str, anchors, parts, catalog) -> bool:
    """SR-2103: POSITIVE evidence that ``net_name`` is a supply rail.

    Any one of: the net's name spells a supply (``_is_supply_name``), or an
    anchoring pin is typed ``power_in`` / ``power_out``, or an anchoring pin's
    NAME spells one. Otherwise the net is a signal and yields no bank.

    This replaces SR-2099's one-sided ``_is_signal_pin``, which declined only a
    pin positively typed as a signal and so let every ``passive`` /
    ``unspecified`` signal pin through: soft-start (``SS``, ``SS1-3``,
    ``SS_TR``), a charger's ``CC``, a reference ``SET``, ``POR``, ``AIN``,
    ``RF_OUT``. The stand-in symbols (``Connector_Generic:Conn_01xNN``, every
    pin ``passive`` ``Pin_N``) are why "passive means signal" cannot work
    either; on them the net name is the only evidence there is, and the rail
    nets on them (``VIN_5V``, ``VDD_1V8``, ``V+``, ``BIAS``, ``LDOCAP``) are
    named for what they are. Measured over the corpus in SR-2103.
    """
    if _is_supply_name(net_name):
        return True
    if catalog is None:
        return False
    for (r, pad) in anchors:
        p = parts.get(r)
        if p is None:
            continue
        try:
            ptype = catalog.pin_type(_lib_id(p), pad)
            pname = catalog.pin_name(_lib_id(p), pad)
        except Exception:
            continue
        if ptype in _SUPPLY_PIN_TYPES or _is_supply_name(pname):
            return True
    return False


# SR-838 case B: the source of a supply rail is not always an IC pin. A buck's
# OUTPUT rail is the INDUCTOR node — on ``lmr33630`` / ``tps56a37`` / ``tps7h4012``
# the whole of ``VOUT`` is ``{L1.2, C<n>.1, C<m>.1, R1.1}``, every member a 2-pin
# passive — so ``ic_pins`` is empty and the V1 predicate can never see the
# textbook bulk‖HF pair sitting on it, no matter how the count gate is relaxed.
# Detection now names the source explicitly instead of assuming it.
SOURCE_IC = "ic"                # a >=3-pad consumer pin (the V1 shape)
SOURCE_INDUCTOR = "inductor"    # a 2-pin Device:L output pad (case B)


@dataclass(frozen=True)
class BypassBank:
    """One supply rail's bypass-cap group, keyed on the part that SOURCES it.

    ``cap_refs`` is sorted for determinism. ``ic_pad`` is the source pin on
    ``supply_net``; the caps' other pin is on ``gnd_net``.

    ``ic_pads`` is the FULL pad group the rail taps on ``consumer_ref`` (SR-838
    case A — a supply split across several pins of one consumer, the routine
    switcher/PMIC/FPGA shape). It defaults to ``(ic_pad,)`` so every V1
    construction, comparison and hash is unchanged; ``ic_pad`` stays the first
    pad of the group, which is what a single-pad consumer (a ``PinRef`` anchor)
    must pick anyway. A consumer that draws geometry per pin — the lead comb in
    ``layer2_templates/bypass_rail.py`` — must iterate ``ic_pads``, so the rail
    it CLAIMS in ``handled_nets`` visibly reaches every pin it bypasses.

    ``source_kind`` says what ``consumer_ref``/``ic_pad`` actually name:
    :data:`SOURCE_IC` (a multi-pin consumer, the original and only V1 shape) or
    :data:`SOURCE_INDUCTOR` (SR-838 case B — a passive-only rail sourced by an
    inductor, where ``consumer_ref`` is the inductor ref, NOT a consumer at all).
    The field defaults to :data:`SOURCE_IC` so existing constructions and
    comparisons are unchanged.

    ⚠ A consumer of this list that assumes an IC — anything calling
    ``pin_world(consumer, ic_pad)`` and reasoning about a body edge, or building
    a ``PinRef`` anchor — must filter on ``source_kind`` rather than trust the
    name. ``layer2_templates/bypass_rail.py`` does exactly that.
    """
    consumer_ref: str
    supply_net: str
    ic_pad: str
    gnd_net: str
    cap_refs: tuple[str, ...]
    source_kind: str = SOURCE_IC
    ic_pads: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.ic_pads:
            object.__setattr__(self, "ic_pads", (self.ic_pad,))


def _lib_id(part) -> str:
    return part.symbol or default_symbol_for(part.ref, part.footprint)


def _is_cap(part) -> bool:
    return _lib_id(part).startswith("Device:C")


def _is_connector(part) -> bool:
    """SR-2075: a ``J``-prefixed ref or an explicit ``role == "connector"`` — the
    same class boundary as ``pcb.silk_labels.is_connector_class`` (SR-1327).

    NOT the symbol library: 30 routine fixtures draw their IC with a
    ``Connector_Generic:Conn_01xNN`` stand-in symbol (ref ``U1``), so the lib id
    cannot tell a header from a regulator. The ref and the role can.
    """
    m = re.match(r"[A-Za-z]+", part.ref or "")
    return ((m.group(0).upper() if m else "") == "J"
            or getattr(part, "role", None) == "connector")


def _other_pad(pad: str) -> str:
    """The opposite pin of a standard 2-pin passive (pads '1'/'2')."""
    return "2" if str(pad) == "1" else "1"


def _ground_returning_caps(net, parts, pin_net, gnd, pincount):
    """``(cap refs, gnd net)`` for ``net``: its 2-pin ``Device:C`` members whose
    OTHER pad lands on a ground net. Both bank shapes require at least one."""
    caps: list[str] = []
    gnd_net = ""
    for (r, pad) in net.nodes:
        p = parts.get(r)
        if p is None or not _is_cap(p) or pincount(r) > 2:
            continue
        other = pin_net.get((r, _other_pad(pad)))
        if other in gnd:
            caps.append(r)
            gnd_net = other
    return caps, gnd_net


def _pad_key(pad: str):
    """Natural sort key for a pad number: numeric pads in numeric order, named
    pads after them alphabetically. Keeps ``ic_pads`` deterministic."""
    s = str(pad)
    return (0, int(s), "") if s.isdigit() else (1, 0, s)


def detect_bypass_banks(circuit, catalog=None, *,
                        gnd_names: frozenset = _GND_NAMES,
                        multi_pin_consumer: bool = False) -> list[BypassBank]:
    """Enumerate bypass banks in ``circuit``.

    Two shapes, both requiring at least one 2-pin ``Device:C`` whose OTHER pad
    lands on a ground net:

    * :data:`SOURCE_IC` — the net has EXACTLY ONE multi-pin (>=3 pad) consumer
      pin. The original V1 predicate, with two declines: the consumer is a
      connector (SR-2075 — a header is where a rail ENTERS the sheet, nothing
      there is being bypassed), or nothing says the net is a supply (SR-2103,
      see ``_is_supply_net``). A declined net yields no bank of any shape.
      Case B below is exempt from the supply test (its structure is the
      evidence), not from the connector decline.
    * :data:`SOURCE_INDUCTOR` — SR-838 case B — the net has NO multi-pin pin at
      all, exactly one ``Device:L`` pad, and **at least two** ground-returning
      caps. That is a buck output rail: the inductor sources it and the caps are
      its bulk‖HF pair. The inductor pad is the anchor.

    The inductor requirement is what keeps case B tight. "Zero IC pins and >=2
    caps" alone would also admit filter and snubber nets; requiring the single
    ``Device:L`` source pins it to the rail shape, and measured over the 99
    routine fixtures it matches exactly three nets — ``lmr33630`` / ``tps56a37``
    / ``tps7h4012`` ``VOUT``, each `{L1.2, C.1, C.1, R1.1}`.

    ``multi_pin_consumer`` (SR-838 case A — OPT-IN, default OFF ⇒ byte-identical
    corpus) relaxes the V1 count gate from "exactly one multi-pin pin" to "one
    or more multi-pin pins, ALL on the SAME consumer ref". A supply split across
    several pins of one part is routine (LMR33630 VIN on U1.2+U1.3, an MCU's VDD
    on four pins, ltm4644's four VIN/VOUT channels), and V1 rejects every one of
    them. The resulting bank carries the whole pad group in ``ic_pads``.

    The same-ref requirement is the narrowing: it keeps ``dual_ldo``'s shared
    ``VDD_3V3`` rail (two DIFFERENT consumer ICs' pins, the case
    ``selection.py`` calls out) excluded, because a rail feeding two ICs is a
    distribution net, not one part's bypass bank — no single pin band can own
    it. Ground is excluded earlier by name, as in V1.

    ``catalog`` (a ``SymbolCatalog``) gives pin counts; without it, passives count
    as 2-pin and everything else as multi-pin (a safe fallback for consumer
    detection).

    Returns banks sorted by (consumer_ref, supply_net) — deterministic.
    """
    parts = {p.ref: p for p in circuit.parts}
    gnd_upper = {g.upper() for g in gnd_names}
    gnd = {n.name for n in circuit.nets if n.name.upper() in gnd_upper}

    pin_net: dict[tuple[str, str], str] = {}
    for net in circuit.nets:
        for node in net.nodes:
            pin_net[(node[0], str(node[1]))] = net.name

    def pincount(ref: str) -> int:
        p = parts.get(ref)
        if p is None:
            return 0
        if catalog is not None:
            try:
                return len(catalog.pin_numbers(_lib_id(p)))
            except Exception:
                pass
        lib = _lib_id(p)
        passive = lib.startswith(("Device:C", "Device:R", "Device:L",
                                  "Device:D", "Device:LED"))
        return 2 if passive else 99

    banks: list[BypassBank] = []
    for net in circuit.nets:
        if net.name in gnd:
            continue
        if any((p := parts.get(r)) is not None
               and _lib_id(p).startswith(_OSC_LIB_PREFIXES)
               for (r, _pad) in net.nodes):
            continue                 # oscillator net — load caps are not bypass
        ic_pins = [(r, str(pad)) for (r, pad) in net.nodes
                   if r in parts and pincount(r) >= 3]
        # The rail's ground-returning 2-pin caps — needed by both shapes below.
        caps, gnd_net = _ground_returning_caps(net, parts, pin_net, gnd, pincount)
        if not caps:
            continue

        # SR-2075: the pins that would anchor the bank must belong to a
        # consumer. Checked on the group as a whole, and the net is then
        # skipped outright — never re-counted without those pins, which would
        # turn "IC pin + header pin" (two pins, no bank) into a new one-pin
        # bank and move sheets this change has no business moving.
        if ic_pins and all(_is_connector(parts[r]) for (r, _pad) in ic_pins):
            continue
        # SR-2103 (was SR-2076's one-sided signal-pin decline): only a supply rail
        # is decoupled. A consumer-pin net with no positive supply evidence —
        # its name, or an anchoring pin's type or name — is a signal, whatever
        # its pins are typed, and yields no bank. Case B below needs none: its
        # single inductor source plus a bulk‖HF cap pair IS the rail evidence,
        # and a buck's output node may well be auto-named.
        if ic_pins and not _is_supply_net(net.name, ic_pins, parts, catalog):
            continue

        if len(ic_pins) == 1:        # V1: exactly one consumer IC pin on the rail
            consumer, ic_pad = ic_pins[0]
            banks.append(BypassBank(
                consumer_ref=consumer, supply_net=net.name, ic_pad=ic_pad,
                gnd_net=gnd_net, cap_refs=tuple(sorted(caps)),
                source_kind=SOURCE_IC))
            continue

        # SR-838 case A (OPT-IN) — the rail taps SEVERAL pins of ONE consumer.
        # Same shape as V1, one part, one pin band; only the count differs. A
        # rail spanning two different consumers is NOT admitted (see docstring).
        if multi_pin_consumer and len(ic_pins) >= 2:
            refs = {r for (r, _pad) in ic_pins}
            if len(refs) == 1:
                consumer = next(iter(refs))
                pads = tuple(sorted({pad for (_r, pad) in ic_pins}, key=_pad_key))
                banks.append(BypassBank(
                    consumer_ref=consumer, supply_net=net.name, ic_pad=pads[0],
                    gnd_net=gnd_net, cap_refs=tuple(sorted(caps)),
                    source_kind=SOURCE_IC, ic_pads=pads))
                continue

        # SR-838 case B — a PASSIVE-ONLY rail sourced by an inductor (a buck's
        # output node). Deliberately narrow: no multi-pin pin anywhere on the
        # net, exactly one Device:L pad to anchor on, and >= 2 caps so this is a
        # real bulk‖HF pair rather than a single stray cap on a passive net.
        if ic_pins or len(caps) < 2:
            continue
        l_pins = [(r, str(pad)) for (r, pad) in net.nodes
                  if (p := parts.get(r)) is not None
                  and _lib_id(p).startswith("Device:L") and pincount(r) <= 2]
        if len(l_pins) != 1:
            continue
        src_ref, src_pad = l_pins[0]
        banks.append(BypassBank(
            consumer_ref=src_ref, supply_net=net.name, ic_pad=src_pad,
            gnd_net=gnd_net, cap_refs=tuple(sorted(caps)),
            source_kind=SOURCE_INDUCTOR))

    banks.sort(key=lambda b: (b.consumer_ref, b.supply_net))
    return banks
