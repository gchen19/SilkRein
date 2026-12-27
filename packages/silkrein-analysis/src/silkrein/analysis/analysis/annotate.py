"""Rule-based net + pin annotation.

The minimum classifier required for Phase 13. Covers ~95% of solar_charger
by name pattern alone; harder cases (passive-traversal pulls, logic-gate
cascades, LLM context classification) are Phase 12 upgrades.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Optional

from .declared_nets import CALLER, SPEC, apply_declared, spec_voltages
from .graph import NetGraph, NetTags, PinTags, _is_dnp
from .rail_voltages import match_rail_voltages
from .regulator_lib import in_regulator_library
from .regulator_outputs import output_evidence

# --- net name classification ---

_GROUND_NAMES = {"GND", "AGND", "DGND", "PGND", "EGND", "CGND", "GNDREF", "GNDA", "GNDD"}

# Matches common power-rail name conventions. Permissive by design — tighten
# later with name-to-rail-membership checks against regulator outputs.
_POWER_NAME_RE = re.compile(
    r"""^\+?(
        V(CC|DD|IN|OUT|BAT|BUS|SYS|DDIO|DDA|DDQ|ANA|REF|PP|CORE|IO|AA|AVDD|DVDD)?
        | A?VCC | A?VDD | DVDD | AVREF
        | BAT[^A-Z]? | BATT
        | \d+(?:\.\d+)?V\d*     # e.g. 3V3, 1V8, 5V, 12V, 3.3V, 12.0V
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)


def classify_net(name: str) -> str:
    """Return the ``kind`` tag for a net: power | ground | signal | unnamed."""
    if not name or name.startswith("<unnamed"):
        return "unnamed"
    # Strip any hierarchical sheet prefix like "/MCU_Touch_Display/..."
    bare = name.upper().rsplit("/", 1)[-1]
    if bare in _GROUND_NAMES:
        return "ground"
    if _POWER_NAME_RE.match(bare):
        return "power"
    return "signal"


# --- voltage inference for power rails ---

# "V-as-decimal-point" notation: +3V3 → 3.3, +5V → 5.0, +1V8 → 1.8,
# +3V0_Display → 3.0. The trailing (_\w+)? captures an optional rail suffix.
_RAIL_VOLTAGE_DIGITS_RE = re.compile(r"^\+?(\d+)V(\d*)(_\w+)?$", re.IGNORECASE)
# Decimal-dot notation: +3.3V → 3.3, 3.3V → 3.3, 12.0V → 12.0.
_RAIL_VOLTAGE_DECIMAL_RE = re.compile(r"^\+?(\d+)\.(\d+)V(_\w+)?$", re.IGNORECASE)
# Named rail carrying an embedded voltage suffix: VDD_3V3 → 3.3, IOVDD_1V8 → 1.8,
# VDDIO_1V8 → 1.8, VCC_5V → 5.0, AVDD_3V3_MCU → 3.3. The alpha prefix must end in
# an underscore *before* the voltage digits, so tolerance markers like
# ``GPIO5V_TOL`` (no underscore between "GPIO" and "5V") stay unparsed.
_RAIL_VOLTAGE_PREFIXED_RE = re.compile(
    r"^\+?[A-Z][A-Z0-9]*_(\d+)V(\d*)(_[A-Z0-9]+)?$", re.IGNORECASE
)


def _volts_from_digits(whole: str, frac: Optional[str]) -> float:
    """Combine an integer part and a ``V``-delimited fractional part into volts."""
    return float(f"{int(whole)}.{frac or '0'}")


def infer_rail_voltage(name: str) -> Optional[float]:
    """Parse a rail name into a nominal voltage.

    Handles the three common KiCad rail-name conventions:
      * V-as-decimal-point — ``+3V3``, ``+5V``, ``+1V8``, ``+3V0_Display``
      * decimal-dot        — ``+3.3V``, ``3.3V``, ``12.0V``
      * embedded suffix    — ``VDD_3V3``, ``IOVDD_1V8``, ``VCC_5V``

    Returns None for rails whose voltage can't be inferred from the name
    (e.g. ``+VSYS``, ``+VDC`` — varies with battery/input, requires annotation;
    or tolerance markers like ``GPIO5V_TOL`` that aren't rails at all).
    """
    if not name:
        return None
    bare = name.rsplit("/", 1)[-1]
    bare_upper = bare.upper()

    # Special cases first.
    if bare_upper == "VBUS":
        return 5.0
    if bare_upper in ("+BATT", "VBAT", "+BAT", "BATT"):
        return 3.7  # Li-ion nominal; real voltage varies 3.0–4.2V

    # Decimal-dot before V-decimal-point so "3.3V" isn't mis-read by the latter.
    m = _RAIL_VOLTAGE_DECIMAL_RE.match(bare)
    if m:
        return _volts_from_digits(m.group(1), m.group(2))
    m = _RAIL_VOLTAGE_DIGITS_RE.match(bare)
    if m:
        return _volts_from_digits(m.group(1), m.group(2))
    m = _RAIL_VOLTAGE_PREFIXED_RE.match(bare)
    if m:
        return _volts_from_digits(m.group(1), m.group(2))
    return None


# --- signal sub-classification ---

# In Python regex, \w includes "_", so \b doesn't fire between "_" and letters.
# We use ``(^|_)`` / ``(_|$)`` as explicit token boundaries to match common
# KiCad net-name conventions like ``BQ25622_I2C_SCL``.
_TOK = r"(?:^|_)"       # start-of-string OR underscore, before the token
_END = r"(?:_|$)"       # underscore OR end-of-string, after the token

_SIGNAL_CLASS_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("i2c",        re.compile(rf"{_TOK}(SDA|SCL|I2C){_END}", re.I)),
    ("spi",        re.compile(rf"{_TOK}(MISO|MOSI|SCK|MOSI|MISO)(_|$)|SPI_(CS|CLK|DATA|MOSI|MISO)", re.I)),
    ("uart",       re.compile(rf"{_TOK}(UART|LPUART)|(_TX$|_RX$|TX$|RX$)", re.I)),
    ("usb_data",   re.compile(rf"{_TOK}(USB_?D[PN]|USB_?DP|USB_?DM){_END}|D\+|D-", re.I)),
    ("swd",        re.compile(rf"{_TOK}(SWCLK|SWDIO|SWO|TDI|TDO|TCK|TMS){_END}", re.I)),
    ("clock",      re.compile(rf"{_TOK}(CLK|CLOCK|XTAL|OSC){_END}", re.I)),
    ("reset",      re.compile(r"(RESET|NRST|RST_?N?|!RESET)", re.I)),
    ("enable",     re.compile(r"(_EN$|_ENABLE$|^EN_|PWR_EN|CE$|SHDN)", re.I)),
    ("status",     re.compile(r"(_PG$|_INT$|_IRQ$|_FAULT|POWER_GOOD|PGOOD|STATUS)", re.I)),
]


def classify_signal_subtype(name: str) -> Optional[str]:
    if not name:
        return None
    bare = name.rsplit("/", 1)[-1]
    for tag, pat in _SIGNAL_CLASS_PATTERNS:
        if pat.search(bare):
            return tag
    return None


# --- pin function classification ---

# Pin-function names from KiCad symbols come as "<NAME>_<pinnum>" (e.g. "EN_7",
# "NRST_23"). Strip the trailing _<digits> before matching.
_PIN_NUM_SUFFIX = re.compile(r"_\d+$")


def _normalize_pin_name(pin_function: Optional[str]) -> str:
    if not pin_function:
        return ""
    return _PIN_NUM_SUFFIX.sub("", pin_function).upper()


_PIN_FUNCTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    # Order matters: more specific before more general.
    ("ground",      re.compile(r"^(GND|VSS|AGND|DGND|PGND|VSSA|EGND|GND_?\w*)$")),
    ("power_in",    re.compile(r"^(V(CC|DD|IN|BAT|BUS|SYS|DDA|DDIO|A|DDQ)|AVDD|DVDD|AVCC|V\d+V\d*|BAT(T)?)(_.*)?$")),
    ("power_out",   re.compile(r"^(V(OUT|SYS)|SW|LX|SYS|OUT\d*|VOUT\d*)$")),
    ("reset",       re.compile(r"^(N?RST|!?RESET|POR|!RST)$")),
    ("enable",      re.compile(r"^(!?EN|CE|ON|CHG_EN|SHDN|!SHDN|PS|EN_?N?)$")),
    ("power_good",  re.compile(r"^(PG|POWER_GOOD|PGOOD|READY|FAULT_?N?)$")),
    ("clock_in",    re.compile(r"^(CLK_IN|XIN|OSC_IN|XTAL1|XTAL_IN)$")),
    ("clock_out",   re.compile(r"^(CLK_OUT|XOUT|OSC_OUT|XTAL2|XTAL_OUT)$")),
    ("nc",          re.compile(r"^(NC|DNC|NIC|RESERVED)$")),
]


def classify_pin_function(pin_function: Optional[str], pin_type: Optional[str] = None) -> Optional[str]:
    """Classify a pin's functional role.

    Resolution order:
      1. Ground — name starts with GND/VSS (overrides everything; KiCad symbols
         sometimes mis-tag GND pins with pintype=power_out).
      2. Pintype — ``power_in`` / ``power_out`` pintypes are authoritative
         (these come from explicit annotation in the symbol library).
      3. Name patterns — for pintypes ``input`` / ``output`` / ``bidirectional``,
         refine function by name (enable, reset, PG, clocks, etc.).
         Name matches that contradict the pintype are skipped.
      4. GPIO-like fallback — generic ``digital_io`` for pin names matching
         standard GPIO conventions.
    """
    name = _normalize_pin_name(pin_function)
    pt = (pin_type or "").lower()
    if not name:
        return None

    # 1. Ground trumps pintype (KiCad symbols sometimes tag GND as power_out).
    if name in ("GND", "VSS", "AGND", "DGND", "PGND", "EGND", "VSSA") or name.startswith("GND"):
        return "ground"

    # 2. Pintype is authoritative for power_in / power_out.
    if pt == "power_in":
        return "power_in"
    if pt == "power_out":
        return "power_out"

    # 3. Name-based patterns, with pintype-based contradiction filtering.
    for fn, pat in _PIN_FUNCTION_PATTERNS:
        if not pat.match(name):
            continue
        # Skip regex matches that contradict pintype (e.g. a "VOUT" name with
        # pintype=input is a sense pin until the netlist says otherwise).
        if fn == "power_out" and pt in ("input",):
            continue
        if fn == "power_in" and pt in ("output", "open_collector", "open_emitter"):
            continue
        return fn

    # 4. GPIO-like fallback.
    if pt in ("output", "bidirectional", "tri_state", "open_collector", "open_emitter"):
        if re.match(r"^(P[A-Z]\d+|GPIO\w*|IO\d+|PIN\w*)$", name):
            return "digital_io"
    return None


# Same regulator value pattern as power_tree.py's REGULATOR_VALUE_PATTERNS,
# duplicated here to avoid a circular import.
_REG_VALUE_RE = re.compile(
    r"(BQ2\d{4,}|TPS[26]\d{4,}|TPS2[25]\d{3,}|TPS7\d{4,}|MAX\d{4,}|"
    r"LT\d{4,}|LTC\d{4,}|MP\d{4,}|RT\d{4,}|LM\d{3,}|AP\d{4,}|"
    r"LDO|BUCK|BOOST|CHARGER|REGULATOR|LOAD[-_]?SWITCH)",
    re.IGNORECASE,
)


def _reclassify_regulator_outputs(graph: NetGraph) -> None:
    """Third-pass correction for KiCad symbol library quirks.

    Many regulator symbols mark *all* power-domain pins as ``pintype=power_in``
    (including their actual outputs — VOUT, SYS, OUT). Our pintype-authoritative
    classifier then misses the regulator's outputs entirely.

    For components whose value matches a known regulator pattern, override
    ``power_in`` with ``power_out`` when :func:`output_evidence` finds the pin
    on the part's output rail. A pin typed ``input`` needs more than its name.
    """
    for ref, comp in graph.components.items():
        value = comp.get("value") or ""
        if not (_REG_VALUE_RE.search(value) or in_regulator_library(comp)):
            continue
        for net_name, nodes in graph.nets.items():
            for node in nodes:
                if node["ref"] != ref:
                    continue
                evidence = output_evidence(graph, ref, node, net_name)
                if evidence is not None:
                    graph.pin_tags[(ref, str(node["pin"]))] = PinTags(
                        function="power_out",
                        sources={"function": f"regulator_output:{evidence}"},
                    )


def _detect_pulls_and_effective_voltage(graph: NetGraph) -> None:
    """Phase 12a — for each signal net, find pull-resistor connections.

    A net is "pulled up to rail X" if there is at least one resistor with one
    terminal on this net and the other on a known power rail. A net is
    "pulled down" if the other terminal is on ground.

    The net's ``effective_voltage_v`` is set to the pull-up rail's voltage
    when a pull-up exists — this is the logic-level voltage for open-drain
    and bidirectional signals (I²C, status lines, resets with external pulls).
    """
    for net_name, nodes in graph.nets.items():
        tags = graph.net_tags.get(net_name)
        if tags is None or tags.kind != "signal":
            continue

        up_rails: set[str] = set()
        up_voltages: dict[str, Optional[float]] = {}
        down_rail: Optional[str] = None

        for node in nodes:
            ref = node["ref"]
            if not ref.startswith("R") or _is_dnp(graph.components.get(ref, {})):
                continue            # an unfitted resistor pulls nothing (#865)
            # Find the *other* pin of the resistor.
            other_pins = [p for p, n in graph.pins_of(ref) if n != net_name]
            for other in other_pins:
                other_net = graph.net_of(ref, other)
                if other_net is None:
                    continue
                other_tags = graph.net_tags.get(other_net)
                if other_tags is None:
                    continue
                if other_tags.kind == "power":
                    up_rails.add(other_net)
                    up_voltages[other_net] = other_tags.voltage_nominal_v
                elif other_tags.kind == "ground":
                    if down_rail is None:
                        down_rail = other_net

        if up_rails:
            sorted_rails = sorted(up_rails)
            tags.pull_up_rails = sorted_rails
            tags.pull_up_rail = sorted_rails[0]  # canonical
            tags.sources["pull_up_rail"] = "rule"
            if len(sorted_rails) > 1:
                tags.multiple_pull_ups = True
                tags.sources["multiple_pull_ups"] = "rule"
            # Effective voltage: use the canonical rail's voltage. When rails
            # have the same voltage (two +3V0 pull-ups for redundancy),
            # effective_voltage_v is well-defined; when they differ, we still
            # record the canonical rail's voltage and rely on
            # ``multiple_pull_ups`` to flag the case for review.
            ev = up_voltages.get(sorted_rails[0])
            if ev is not None:
                tags.effective_voltage_v = ev
                tags.sources["effective_voltage_v"] = "pull_up_rail"
        if down_rail:
            tags.pull_down_rail = down_rail
            tags.sources["pull_down_rail"] = "rule"


# Polarity-token pairs for differential signal naming. More specific tokens
# (D+/D-, DP/DM) come first so we don't match the bare "+" in "D+".
_POLARITY_SUBS: list[tuple[str, str]] = [
    ("D+", "D-"),     # USB: e.g. Net-(J1-D+)/Net-(J1-D-)
    ("DP", "DM"),     # USB: e.g. Net-(U6-DP1)/Net-(U6-DM1)
    ("_DP", "_DM"),   # Explicit _DP/_DM pairs
    ("_P", "_N"),     # Generic P/N (LVDS_TX_P/LVDS_TX_N)
    ("TX_P", "TX_N"),
    ("RX_P", "RX_N"),
]


def _identify_diff_pairs(graph: NetGraph) -> None:
    """Phase 12a — pair differential signal nets by name convention.

    Approach: for each net, try substituting each positive polarity token
    with its negative counterpart. If the resulting name also exists in the
    netlist, we've found a pair. Tag both nets symmetrically.

    Handles: ``USB_DP/USB_DM``, ``Net-(U6-DP1)/Net-(U6-DM1)``,
    ``LVDS_TX_P/LVDS_TX_N``, and similar. Does **not** handle cases where
    partner nets have additional suffixes that also differ (e.g.
    ``Net-(J1-D+-PadA6)`` vs ``Net-(J1-D--PadA7)`` — pad numbers differ too),
    which requires structural (connector-pin) matching. See LIMITATIONS.md.
    """
    all_names = set(graph.nets.keys())
    # #702: a pair the spec declared is not re-paired by name, from either end.
    declared = {n for n, t in graph.net_tags.items() if t.sources.get("diff_partner") == SPEC}
    all_names -= declared
    already_paired: set[str] = set(declared)

    for name in list(graph.nets.keys()):
        if name in already_paired:
            continue
        for pos, neg in _POLARITY_SUBS:
            if pos not in name:
                continue
            # Try replacing first occurrence, and last (some names have
            # multiple polarity-looking tokens — e.g. sheet paths).
            candidates: list[str] = []
            first_idx = name.find(pos)
            if first_idx != -1:
                candidates.append(name[:first_idx] + neg + name[first_idx + len(pos):])
            last_idx = name.rfind(pos)
            if last_idx != first_idx and last_idx != -1:
                candidates.append(name[:last_idx] + neg + name[last_idx + len(pos):])

            partner = next((c for c in candidates if c in all_names and c != name), None)
            if partner is None:
                continue

            ta = graph.net_tags.get(name)
            tb = graph.net_tags.get(partner)
            if ta is None or tb is None:
                continue
            ta.diff_partner = partner
            ta.signal_class = "diff_pair"
            ta.sources["diff_partner"] = "rule"
            ta.sources["signal_class"] = "rule_diff_pair"
            tb.diff_partner = name
            tb.signal_class = "diff_pair"
            tb.sources["diff_partner"] = "rule"
            tb.sources["signal_class"] = "rule_diff_pair"

            already_paired.add(name)
            already_paired.add(partner)
            break


# Positive/negative polarity tokens that can appear inside a connector pin's
# ``pinfunction``. Kept narrow — connector pinfunctions are typically short
# (``D+_A6``, ``DP_1``) so we don't need the broader substitution ladder
# ``_POLARITY_SUBS`` uses for signal-net names.
_CONN_POS_TOKENS = ("D+", "DP")
_CONN_NEG_TOKENS = ("D-", "DM")


def _identify_diff_pairs_structural(graph: NetGraph) -> None:
    """Phase 12a close-out — pair connector D+/D- nets structurally.

    When a USB-C-style receptacle carries labels like
    ``Net-(J1-D+-PadA6)`` / ``Net-(J1-D--PadA7)``, the pad numbers differ so
    :func:`_identify_diff_pairs` can't reach them by name substitution. This
    pass walks each connector's pins, finds the net attached to its D+ pin
    and the net attached to its D- pin, and pairs those directly.

    Skips pairs already set by the name-based pass so we don't clobber an
    established ``diff_partner``.
    """
    for ref in sorted(graph.components):
        if not ref.startswith("J"):
            continue
        pos_nets: set[str] = set()
        neg_nets: set[str] = set()
        for node in sum((graph.nets[n] for n in graph.nets), []):
            if node["ref"] != ref:
                continue
            pf = (node.get("pinfunction") or "").upper()
            net = graph.net_of(ref, node["pin"])
            if net is None:
                continue
            if any(tok in pf for tok in _CONN_POS_TOKENS):
                pos_nets.add(net)
            elif any(tok in pf for tok in _CONN_NEG_TOKENS):
                neg_nets.add(net)
        # Require exactly one pos / one neg net on this connector — connectors
        # with multiple USB ports would need pin-number-proximity matching,
        # which is a Phase 12b upgrade (none of the solar_charger connectors
        # hit that shape today).
        if len(pos_nets) != 1 or len(neg_nets) != 1:
            continue
        pn = next(iter(pos_nets))
        nn = next(iter(neg_nets))
        if pn == nn:
            continue
        ta = graph.net_tags.get(pn)
        tb = graph.net_tags.get(nn)
        if ta is None or tb is None:
            continue
        if ta.diff_partner or tb.diff_partner:
            continue  # already paired by the name-based pass
        ta.diff_partner = nn
        ta.signal_class = "diff_pair"
        ta.sources["diff_partner"] = "connector_structural"
        ta.sources["signal_class"] = "connector_structural"
        tb.diff_partner = pn
        tb.signal_class = "diff_pair"
        tb.sources["diff_partner"] = "connector_structural"
        tb.sources["signal_class"] = "connector_structural"


def _build_logical_signal_groups(graph: NetGraph) -> None:
    """Phase 12a close-out — union signal nets connected via series passives.

    A series R/L/FB with both pins on signal nets (neither on power nor ground)
    carries the same logical signal between the two nets. Pull-ups are
    excluded naturally: their other pin lands on a power rail, so they won't
    join two signal nets.

    After unioning, each group's members get a shared
    ``logical_signal_group`` tag (the canonical / sorted-first member) and
    we propagate ``signal_class`` / ``effective_voltage_v`` across the group
    when exactly one value is already set. Conflicting values are left
    alone — they indicate either a level shifter or a classifier
    disagreement worth a human look.
    """
    # Union-find over net names.
    parent: dict[str, str] = {name: name for name in graph.nets}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for ref in sorted(graph.components):
        if not (ref.startswith(("R", "L")) or ref.startswith("FB")):
            continue
        pins = graph.pins_of(ref)
        if len(pins) != 2:
            continue
        nets = {n for _p, n in pins}
        if len(nets) != 2:
            continue
        a, b = sorted(nets)
        ka = graph.net_kind(a)
        kb = graph.net_kind(b)
        if ka == "signal" and kb == "signal":
            union(a, b)

    groups: dict[str, list[str]] = {}
    for name in graph.nets:
        if graph.net_kind(name) != "signal":
            continue
        groups.setdefault(find(name), []).append(name)

    for root, members in groups.items():
        if len(members) <= 1:
            continue  # single-net groups aren't interesting to tag
        canonical = sorted(members)[0]
        # Gather the group's pre-existing signal_class and effective_voltage_v;
        # propagate only when exactly one distinct value is set.
        classes = {
            graph.net_tags[m].signal_class
            for m in members
            if graph.net_tags.get(m) and graph.net_tags[m].signal_class
        }
        voltages = {
            graph.net_tags[m].effective_voltage_v
            for m in members
            if graph.net_tags.get(m) and graph.net_tags[m].effective_voltage_v is not None
        }
        shared_class = next(iter(classes)) if len(classes) == 1 else None
        shared_voltage = next(iter(voltages)) if len(voltages) == 1 else None

        for m in members:
            t = graph.net_tags.get(m)
            if t is None:
                continue
            t.logical_signal_group = canonical
            t.sources["logical_signal_group"] = "passive_traversal"
            if shared_class and t.signal_class is None:
                t.signal_class = shared_class
                t.sources["signal_class"] = "passive_traversal"
            if shared_voltage is not None and t.effective_voltage_v is None:
                t.effective_voltage_v = shared_voltage
                t.sources["effective_voltage_v"] = "passive_traversal"


def _infer_power_pins_from_net_membership(graph: NetGraph) -> None:
    """Second-pass inference: unclassified input-type pins on power nets are
    most likely power inputs (e.g. MAX38641's ``IN_1`` pin has ``pintype=input``
    rather than ``power_in`` in some symbols).

    Passives (R/C/L/FB) are excluded — they connect to power rails as
    decoupling or pulls, not as consumers.
    """
    for net_name, nodes in graph.nets.items():
        tags = graph.net_tags.get(net_name)
        if tags is None or tags.kind != "power":
            continue
        for node in nodes:
            ref, pin = node["ref"], str(node["pin"])
            if (ref, pin) in graph.pin_tags:
                continue
            if ref[0] in ("R", "C", "L") or ref.startswith("FB"):
                continue
            pt = (node.get("pintype") or "").lower()
            if pt in ("input", "bidirectional"):
                graph.pin_tags[(ref, pin)] = PinTags(
                    function="power_in",
                    sources={"function": "net_membership"},
                )


# --- top-level: annotate a NetGraph in place ---

def _kind_of(net_name: str, given: Mapping[str, float]) -> str:
    """The net's kind: ``power`` when the caller gave it a voltage, else by name."""
    kind = classify_net(net_name)
    if net_name not in given:
        return kind
    if kind == "ground":
        msg = f"rail_voltages names {net_name!r}, which is a ground net"
        raise ValueError(msg)
    return "power"


def annotate(graph: NetGraph, rail_voltages: Mapping[str, float] | None = None) -> None:
    """Populate ``graph.net_tags`` and ``graph.pin_tags`` using rule-based inference.

    ``rail_voltages`` (``{net: volts}``) replaces the voltage read from a net's name;
    a net named there is a power rail whatever its name says. Names that match no
    net are ignored here: :func:`.rail_voltages.rail_voltage_report` lists them.
    Raises ``ValueError`` for a ground net. A ``voltage_v`` the spec declared does the
    same for its net where the caller says nothing, except that a ground stays one; the
    spec's other declarations go on the tags too (:mod:`.declared_nets`, #702).
    """
    asked, _unmatched = match_rail_voltages(graph.nets, rail_voltages)
    given = {**{net: v for net, v in spec_voltages(graph).items()
                if classify_net(net) != "ground"}, **asked}
    for net_name in graph.nets:
        kind = _kind_of(net_name, given)
        subclass = classify_signal_subtype(net_name) if kind == "signal" else None
        voltage = given.get(net_name, infer_rail_voltage(net_name) if kind == "power" else None)
        sources_map: dict[str, str] = {"kind": "rule"}
        if subclass:
            sources_map["signal_class"] = "rule"
        if voltage is not None:
            sources_map["voltage_nominal_v"] = (
                CALLER if net_name in asked else SPEC if net_name in given else "rule")
        graph.net_tags[net_name] = NetTags(
            kind=kind,
            voltage_nominal_v=voltage,
            signal_class=subclass,
            sources=sources_map,
        )
    apply_declared(graph)

    for net_name, nodes in graph.nets.items():
        for node in nodes:
            pin_fn = classify_pin_function(
                node.get("pinfunction"),
                node.get("pintype"),
            )
            if pin_fn is not None:
                graph.pin_tags[(node["ref"], str(node["pin"]))] = PinTags(
                    function=pin_fn,
                    sources={"function": "rule"},
                )

    # Second pass: fill in power_in for pins on power nets that pintype alone
    # didn't catch (common when LDO input pins are marked pintype=input).
    _infer_power_pins_from_net_membership(graph)

    # Third pass: correct regulator output pins mistagged as power_in in the
    # symbol library (a widespread quirk in community-provided symbols).
    _reclassify_regulator_outputs(graph)

    # Fourth pass: detect pull-up/pull-down resistors on signal nets and
    # derive each net's "effective logic voltage."
    _detect_pulls_and_effective_voltage(graph)

    # Fifth pass: pair up differential signals by name convention.
    _identify_diff_pairs(graph)

    # Sixth pass: pair connector D+/D- structurally when name-sub can't reach
    # them (pad numbers in auto-generated net names differ between P and N).
    _identify_diff_pairs_structural(graph)

    # Seventh pass: union signal nets that share a series passive (R/L/FB
    # with both pins on signals) and propagate class / effective voltage
    # across the chain.
    _build_logical_signal_groups(graph)
