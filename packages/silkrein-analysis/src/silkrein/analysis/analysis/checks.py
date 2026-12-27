"""Structural checks on the annotated netlist + causality graph.

Implements algorithms C (floating control pins), D (voltage mismatch), and
E (SCC chicken-and-egg). All checks return structured violation records with
``severity`` / ``reason`` / ``suggested_fix`` fields for agent consumption.
"""
from __future__ import annotations

from typing import Any, Optional

import networkx as nx
from silkrein.analysis.analysis.connector_protection import (
    _is_connector,
    _protection,
)
from silkrein.analysis.analysis.datasheet_domains import (
    PinDomain,
    datasheet_domains,
    unsupplied_candidates,
)
from silkrein.analysis.analysis.enable_tree import build_enable_tree
from silkrein.analysis.analysis.graph import CausalityGraph, NetGraph
from silkrein.analysis.analysis.held_pins import add_findings
from silkrein.analysis.analysis.pulled_nets import assess_pulled
from silkrein.analysis.analysis.supply_domains import (
    io_domains,
    pin_candidates,
    tightest_assignment,
)
from silkrein.analysis.analysis.uncompared_parts import not_assessed

# --- algorithm C: floating control-pin check ---

# (component_value_pattern, pin_function): these pins have a component-internal
# pull that we can't see from the netlist alone. Suppresses false-positive
# "floating" violations on well-known cases.
_DEFAULT_INTERNAL_PULLS: set[tuple[str, str]] = {
    # STM32 MCUs have an internal pull-up on NRST (see ST reference manual).
    ("STM32", "reset"),
    # NXP LPC series also internally pull NRST high.
    ("LPC",   "reset"),
    # Atmel / Microchip AVR + SAM NRST.
    ("SAM",   "reset"),
    ("ATMEGA", "reset"),
    ("ATTINY", "reset"),
}


def check_floating_control_pins(
    graph: NetGraph,
    enable_tree_result: Optional[dict] = None,
    extra_internal_pulls: Optional[set[tuple[str, str]]] = None,
) -> dict:
    """Flag enable/reset pins with no active driver, no hardware pull, and
    no direct power-rail connection, and those a pull or tie holds at the level
    that keeps the part off (``kind: "held_inactive"``). A pin whose active level
    cannot be decided is in ``undecided``, not passed.

    If ``enable_tree_result`` is given, reuse it (cheap). Otherwise recompute.

    ``extra_internal_pulls`` — user-supplied set of ``(value_pattern, function)``
    pairs that should be suppressed because the component has an internal
    pull. The value pattern is case-insensitively substring-matched against the
    component's ``value`` field.
    """
    if enable_tree_result is None:
        enable_tree_result = build_enable_tree(graph)

    internal_pulls = _DEFAULT_INTERNAL_PULLS | (extra_internal_pulls or set())

    violations: list[dict] = []
    suppressed: list[dict] = []

    for floating in enable_tree_result["floating"]:
        ref = floating["target"]
        func = floating["function"]
        comp = graph.components.get(ref, {})
        value_upper = (comp.get("value") or "").upper()

        # Check if this component+function has a known internal pull.
        matched_rule: Optional[tuple[str, str]] = None
        for pat, f in internal_pulls:
            if f == func and pat.upper() in value_upper:
                matched_rule = (pat, f)
                break

        record = {
            "ref": ref,
            "pin": floating["target_pin"],
            "function": func,
            "net": floating["net"],
            "component_value": comp.get("value", ""),
        }

        if matched_rule is not None:
            suppressed.append({
                **record,
                "suppressed_by": f"known internal pull: {matched_rule[0]} {matched_rule[1]}",
            })
            continue

        # Classify severity: reset is critical (won't boot cleanly); enable is
        # a warning (chip stays off, board might still partially work).
        severity = "error" if func == "reset" else "warning"
        suggested = (
            "Add pull-up to VCC (or verify via datasheet that the pin has an internal pull)."
            if func == "enable"
            else
            "Add a pull-up to VCC + decoupling cap, or verify the chip specifies an internal pull-up on NRST."
        )

        violations.append({
            **record,
            "severity": severity,
            "reason": f"{func.upper()} pin has no active driver, no pull-resistor to a rail, and no direct rail connection",
            "suggested_fix": suggested,
        })

    return add_findings({
        "violation_count": len(violations),
        "suppressed_count": len(suppressed),
        "violations": violations,
        "suppressed": suppressed,
    }, enable_tree_result, graph)


# --- algorithm D: voltage mismatch check ---

def check_voltage_mismatch(graph: NetGraph, *, pin_limits=None,
                           pin_limits_dir=None) -> dict:
    """Flag signal nets whose endpoints live on different voltage domains.

    Heuristic:
      1. Infer each rail's nominal voltage from its name (via annotate).
      2. For each non-passive component, resolve the supply its signal pins
         swing to (``supply_domains.io_domains``, #411): its one supply; else
         the pin named as an I/O supply (``IOVDD``, ``VDDIO``, ``VIO``);
         else what is left once analog / core / backup supplies are set
         aside. A part still left with several voltages keeps them all as
         candidates.
      3. For each signal net (or its Phase-12a logical group — series
         passives make a chain of nets one logical signal), collect the
         voltages of every endpoint component across the whole group.
      4. Choose one candidate per endpoint so the spread is smallest. If the
         group still spans several voltages, flag a potential mismatch.
      5. If it fits only for some choice of an unresolved part's supply and
         another choice is more than 1 V apart, list the net in ``undecided``
         (not a violation): which supply drives that pin is the question.

    A net with a pull-up to a rail of known voltage goes through
    ``pulled_nets`` instead when no pin on it is push-pull: the pull-up level
    is compared with each pin's domain. Above it is a finding, more than 1 V
    below it is ``undecided``. With a push-pull pin, steps 3-5 apply.

    Logical-signal-group awareness (Phase 12a close-out): a level-shift-
    required chain ``Chip_A (5V) — series R — Chip_B (3.3V)`` surfaces as
    two net names (MCU-side and connector-side). Without group awareness
    each side is single-domain and the check would miss the mismatch.
    With group awareness the series passive doesn't hide the crossing.

    ``pin_limits`` / ``pin_limits_dir`` (#464) are ``kicad_mcp.pin_limits/1``
    tables, as ``build_pin_voltage_overlay`` takes them. A pin whose entry
    names its ``io_supply`` is compared by that supply whatever the names say
    (``basis: "datasheet"`` on the endpoint). ``"none"`` takes the pin out of
    the comparison as long as the net stays within the pin's rated maximum.
    The result then also holds ``datasheet_pins`` (the pins decided),
    ``datasheet_skipped``, ``datasheet_problems`` and ``datasheet_warnings`` (tables
    not confirmed for a part, or matching none: neither decides a pin).

    ``not_assessed`` (#853) lists each part none of whose supply rails has a known
    voltage, with the nets it shares with another powered part: they were not compared.

    Known limitations (see LIMITATIONS.md):
      - Without a table, a part's I/O domain is read from its supply-pin NAMES. A part with
        several I/O banks (VDDIO1 vs VDDIO2), or whose supply pins carry no
        such hint, keeps every supply as a candidate: a real mismatch on one
        bank is reported as ``undecided``, not as a violation.
      - A level shifter is recognised only by its pin names: supplies
        ``VCCA`` + ``VCCB`` with signal pins ``A<n>`` / ``B<n>`` are read
        per side. Any other translator is a part with two candidate
        supplies, so each side is ``undecided`` at worst.
      - I²C / SPI bidirectional buses are downgraded to warnings because
        they're often designed to tolerate mixed domains.

    Protection parts (SR-3261) — an ESD/TVS array's VBUS/VCC reference pin is
    a clamp rail, not the supply of a driver or receiver, so it does not put
    the data lines in that rail's domain. Parts recognised by
    ``connector_protection._protection`` (spec role, ``Power_Protection``
    library, symbol, part number or description) are left out of the domain
    census and listed in ``protection_parts_excluded``. The real endpoints on
    the same net are still compared, so a 5 V driver on a 3.3 V input is
    still flagged with an ESD array beside it.
    """
    component_rail = _primary_power_rail_per_component(graph)
    domain_of = io_domains(graph)
    protection = _protection_parts(graph)
    excluded = []
    for ref in sorted(protection):
        info = component_rail.pop(ref, None)
        domain_of.pop(ref, None)
        if info is not None:
            kind, by = protection[ref]
            excluded.append({"ref": ref, "kind": kind, "recognised_by": by,
                             "rail": info["rail"]})

    by_table, table_report = datasheet_domains(
        graph, pin_limits, pin_limits_dir, exclude=protection)

    violations: list[dict] = []
    warnings: list[dict] = []
    undecided: list[dict] = []
    filed = {"error": violations, "warning": warnings, "undecided": undecided}

    # Build a ``canonical → [member nets]`` index so each logical signal is
    # checked once. Nets without a group are their own canonical.
    groups: dict[str, list[str]] = {}
    for name, t in graph.net_tags.items():
        if t is None or t.kind != "signal":
            continue
        canonical = t.logical_signal_group or name
        groups.setdefault(canonical, []).append(name)

    seen: set[str] = set()
    for canonical, members in groups.items():
        # Skip groups whose canonical we've already handled (defensive — same
        # canonical key naturally dedupes since we iterate the dict).
        if canonical in seen:
            continue
        seen.add(canonical)

        # Use any member's tags for signal_class / effective voltage checks.
        # Phase 12a propagation ensures these are consistent across the group.
        tags = graph.net_tags.get(canonical) or next(
            (graph.net_tags[m] for m in members if graph.net_tags.get(m)), None,
        )
        if tags is None:
            continue

        bidirectional_class = tags.signal_class in ("i2c", "spi", "swd", "status")

        # A pull-up sets the level only when no pin drives the net high; then
        # its level is what each pin is compared with. Else the endpoints are
        # compared as on any net, and the pull-up is at most a question.
        pull_decides, pulled = assess_pulled(
            graph, canonical, tags.signal_class, members, by_table,
            lambda node: _named_candidates(node, domain_of))
        if pull_decides:
            if pulled is not None:
                _file_finding(pulled, bidirectional_class, filed)
            continue

        # Union endpoints across all group members.
        all_nodes: list[tuple[str, dict]] = []
        for m in members:
            for node in graph.nets.get(m, []):
                all_nodes.append((m, node))

        # Group endpoints by the voltage their pin swings to (#411).
        domains, worst_gap_v = _endpoint_domains(all_nodes, domain_of, by_table)

        # Report name is the canonical (single-net case: same as the net).
        net_name = canonical

        if len(domains) <= 1:
            if worst_gap_v > 1.0 and not bidirectional_class:
                undecided.append(_undecided_record(
                    net_name, tags.signal_class, domains, worst_gap_v, members))
            elif pulled is not None:
                undecided.append(pulled)
            continue

        voltages = sorted(domains.keys())
        gap_v = voltages[-1] - voltages[0]

        record = {
            "net": net_name,
            "signal_class": tags.signal_class,
            "voltage_domains": [
                {"voltage_v": v, "endpoints": domains[v]} for v in voltages
            ],
            "gap_v": round(gap_v, 2),
            "logical_signal_members": sorted(members) if len(members) > 1 else None,
            "reason": (
                f"signal net crosses voltage domains {voltages}V — verify level"
                " shifting or that receiver is tolerant to the driver's rail"
            ),
            "suggested_fix": (
                "Add a level shifter (e.g. TXS010x, or discrete MOSFET translator), "
                "or verify via datasheet that the lower-voltage input is rated "
                "for the higher rail."
            ),
        }

        # Severity scoring:
        #   - Gap ≤ 1.0 V → warning (within CMOS noise-margin for most families;
        #     and our "primary rail" heuristic often reports e.g. +BATT 3.7V for
        #     chips whose I/O actually swings at the MCU rail via external pull-ups).
        #   - Gap > 1.0 V on a bidirectional/status bus → warning (I²C/SPI/SWD
        #     open-drain signals' level is set by the pull-up rail, not the
        #     component's power).
        #   - Gap > 1.0 V on a directional signal → error.
        small_gap = gap_v <= 1.0
        record["severity"] = "warning" if small_gap else "error"
        _file_finding(record, bidirectional_class, filed)

    return {
        "violation_count": len(violations),
        "warning_count": len(warnings),
        "undecided_count": len(undecided),
        "violations": violations,
        "warnings": warnings,
        "undecided": undecided,
        "protection_parts_excluded": excluded,
        "not_assessed": not_assessed(graph, domain_of, left_out=protection, decided=by_table),
        **table_report,
    }


def _file_finding(record: dict, bidirectional_class: bool,
                  filed: dict[str, list[dict]]) -> None:
    """Put a finding in the list its severity names. On a bus or status net an
    error is a warning: they are often built to tolerate mixed domains."""
    if record["severity"] == "error" and bidirectional_class:
        record["severity"] = "warning"
    filed[record["severity"]].append(record)


def _named_candidates(node: dict, domain_of: dict[str, dict]) -> dict[float, str] | None:
    """``{voltage_v: rail}`` a pin may swing to, read from supply-pin names."""
    dom = domain_of.get(node["ref"])
    return pin_candidates(dom, _strip_pad_suffix(
        node.get("pinfunction") or "", str(node["pin"]))) if dom else None


def _endpoint_candidates(
    all_nodes: list[tuple[str, dict]], domain_of: dict[str, dict],
    by_table: dict[tuple[str, str], PinDomain],
) -> list[tuple[str, dict, dict[float, str], dict]]:
    """``(net, node, {voltage_v: rail}, extra)`` per endpoint that takes part
    in the comparison; ``extra`` goes into the endpoint's record."""
    ends, unsupplied = [], []
    for net, node in all_nodes:
        named = _named_candidates(node, domain_of)
        sheet = by_table.get((node["ref"], str(node["pin"])))
        if sheet is None:
            if named:
                ends.append((net, node, named, {}))
        elif sheet.rails:
            ends.append((net, node, sheet.rails, {"basis": "datasheet"}))
        else:
            unsupplied.append((net, node, sheet.v_max, named))
    others = [cands for _, _, cands, _ in ends]
    for net, node, v_max, named in unsupplied:
        cands = unsupplied_candidates(v_max, others, named)
        if cands:
            extra = {} if v_max is None else {"basis": "datasheet", "accepts_up_to_v": v_max}
            ends.append((net, node, cands, extra))
    return ends


def _endpoint_domains(
    all_nodes: list[tuple[str, dict]], domain_of: dict[str, dict],
    by_table: dict[tuple[str, str], PinDomain],
) -> tuple[dict[float, list[dict]], float]:
    """``({voltage: [endpoint]}, worst_gap_v)`` for one logical signal (#411).

    Each endpoint takes the candidate supply that makes the net's spread
    smallest; an endpoint with several carries ``supply_candidates_v``.
    ``worst_gap_v`` is the largest spread any other choice could give (0.0
    when every endpoint's domain is known)."""
    ends = _endpoint_candidates(all_nodes, domain_of, by_table)
    domains: dict[float, list[dict]] = {}
    if not ends:
        return domains, 0.0
    pick = tightest_assignment([sorted(c) for _, _, c, _ in ends])
    for (member_net, node, cands, extra), volts in zip(ends, pick, strict=True):
        end = {"ref": node["ref"], "pin": node["pin"], "rail": cands[volts],
               "via_net": member_net, **extra}
        if len(cands) > 1 and "accepts_up_to_v" not in extra:
            end["supply_candidates_v"] = sorted(cands)
        domains.setdefault(volts, []).append(end)
    worst = 0.0
    if any(len(c) > 1 for _, _, c, _ in ends):
        worst = max((max(a) - min(b)
                     for i, (_, _, a, _) in enumerate(ends)
                     for j, (_, _, b, _) in enumerate(ends) if i != j), default=0.0)
    return domains, worst


def _undecided_record(net: str, signal_class: str | None,
                      domains: dict[float, list[dict]], worst_gap_v: float,
                      members: list[str]) -> dict:
    parts = sorted({e["ref"] for ends in domains.values() for e in ends
                    if "supply_candidates_v" in e})
    return {
        "net": net,
        "signal_class": signal_class,
        "severity": "undecided",
        "voltage_domains": [{"voltage_v": v, "endpoints": domains[v]}
                            for v in sorted(domains)],
        "worst_gap_v": round(worst_gap_v, 2),
        "unresolved_parts": parts,
        "logical_signal_members": sorted(members) if len(members) > 1 else None,
        "reason": (
            f"fits if {', '.join(parts)} drives this pin from the matching supply; "
            f"another of its supplies is {worst_gap_v:.2f} V away"
        ),
        "suggested_fix": (
            "Check in the datasheet which supply this pin belongs to. If it is "
            "the matching one there is nothing to fix. A pin_limits table that "
            "names the pin's io_supply records the answer."
        ),
    }


def _protection_parts(graph: NetGraph) -> dict[str, tuple[str, str]]:
    """``ref -> (kind, recognised_by)`` for every protection part (SR-3261).

    Reuses the SR-2590 connector-protection recogniser so both checks agree on
    what a protection part is. Fuses are series elements, not clamps; they
    are never a voltage-domain endpoint anyway (no power_in pin), so only
    clamp kinds are returned.
    """
    pin_count: dict[str, int] = {}
    for ref, _pin in graph.pin_to_net:
        pin_count[ref] = pin_count.get(ref, 0) + 1
    out: dict[str, tuple[str, str]] = {}
    for ref, comp in graph.components.items():
        part = {"ref": ref, **(comp or {})}
        if _is_connector(part):
            continue
        hit = _protection(part, pin_count.get(ref, 0))
        if hit is not None and hit[0] != "fuse":
            out[ref] = hit
    return out


def _primary_power_rail_per_component(graph: NetGraph) -> dict[str, dict]:
    """Map each component to its primary power rail (first ``power_in`` pin
    on a rail whose voltage is known).
    """
    result: dict[str, dict] = {}
    for (ref, pin), tags in graph.pin_tags.items():
        if tags.function != "power_in":
            continue
        if ref in result:
            continue
        if ref[0] in ("R", "C", "L") or ref.startswith("FB") or ref.startswith("J"):
            # Passives and connectors don't count as "powered components" here.
            continue
        net = graph.net_of(ref, pin)
        if net is None:
            continue
        ntags = graph.net_tags.get(net)
        if ntags is None or (ntags.voltage_nominal_v or 0) <= 0:
            continue        # unknown, or a declared negative rail: no logic level (#702)
        result[ref] = {"rail": net, "voltage_v": ntags.voltage_nominal_v}
    return result


# --- algorithm E: chicken-and-egg / power-cycle detector ---

def check_power_cycles(graph: NetGraph, causality: CausalityGraph) -> dict:
    """Detect chicken-and-egg / circular power-up dependencies.

    Returns a dict with:
      - ``cycles``:    every non-trivial SCC, as a list of component/rail names.
      - ``critical``:  cycles with no valid external entry point.
      - ``info``:      cycles that do have an external entry.
    """
    sccs = [set(c) for c in nx.strongly_connected_components(causality.graph) if len(c) > 1]
    critical: list[dict] = []
    info: list[dict] = []

    for scc in sccs:
        entries = _valid_external_entries(causality, scc)
        scc_list = sorted(scc)
        record = {
            "cycle": scc_list,
            "size": len(scc),
            "member_kinds": _classify_scc_members(graph, scc),
            "entries": entries,
        }
        if entries:
            info.append(record)
        else:
            record["severity"] = "critical"
            record["reason"] = (
                "Power/enable cycle has no external entry point — no member "
                "of this set can come up without another already being powered."
            )
            critical.append(record)

    return {
        "cycle_count": len(sccs),
        "critical": critical,
        "info": info,
        "cycles": [sorted(c) for c in sccs],
    }


def _valid_external_entries(causality: CausalityGraph, scc: set[str]) -> list[dict]:
    """Edges from nodes outside ``scc`` into nodes inside it."""
    entries = []
    for u, v, data in causality.graph.edges(data=True):
        if v in scc and u not in scc:
            entries.append({
                "from": u, "to": v, "kind": data.get("kind", ""),
                "note": data.get("note", ""),
            })
    return entries


def _classify_scc_members(graph: NetGraph, scc: set[str]) -> dict[str, list[str]]:
    """Split SCC members into components vs rails for reporting."""
    components = [m for m in scc if m in graph.components]
    rails = [m for m in scc if m in graph.nets]
    other = [m for m in scc if m not in graph.components and m not in graph.nets]
    return {"components": sorted(components), "rails": sorted(rails), "other": sorted(other)}


# --- algorithm F: MCU boot-strap conflict lint (SR-384/SR-387/SR-390 stretch) ------

# The SR-385 pin-role table deliberately claims only UNAMBIGUOUS strap names
# (BOOT0, RCON, BOOTSEL, ...). Vendor-specific straps that ride generic GPIO
# names (the ESP32's GPIO0/2/5/12/15) would FP on every other chip, so they
# are gated on the component's value/description instead — the same
# value-pattern convention as ``_DEFAULT_INTERNAL_PULLS`` above. Espressif:
# https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32/schematic-checklist.html
import re as _re

#
# Gates are substrings of the value/description blob, and the MOST SPECIFIC
# matching gate wins: a gate that is a substring of another matching gate is
# dropped (``_strap_tables_for``), so an ESP32-S3 is NOT also linted with the
# classic ESP32's GPIO2/5/12/15 — those are ordinary GPIOs there. ESP32-S3
# straps are GPIO0/3/45/46 (SR-3221), per Espressif's S3 checklist:
# https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32s3/schematic-checklist.html
_ESP32S3_STRAPS = _re.compile(r"(?:GPIO|IO)(?:0|3|45|46)")

_PART_STRAP_PINFUNCS: tuple[tuple[str, "_re.Pattern"], ...] = (
    ("ESP32", _re.compile(r"(?:GPIO|IO)(?:0|2|5|12|15)|MTDI|MTDO")),
    ("ESP32-S3", _ESP32S3_STRAPS),
    ("ESP32S3", _ESP32S3_STRAPS),
)


def _strap_tables_for(blob: str, tables: tuple) -> list:
    """The ``(gate, regex)`` rows that apply to a part whose upper-cased
    value/description is ``blob``: every row whose gate occurs in it, minus
    rows whose gate is a strict substring of another matching gate (the more
    specific part family supersedes the generic one)."""
    hits = [(pat.upper(), rx) for pat, rx in tables if pat.upper() in blob]
    return [(pat, rx) for pat, rx in hits
            if not any(pat != other and pat in other for other, _ in hits)]


def _strip_pad_suffix(pinfunction: str, pin: str) -> str:
    """``('IO0_27', '27') -> 'IO0'`` — some netlists (the stock
    ESP32-S3-WROOM-1, SR-3221) carry the pin name with its own pad number
    appended. Stripped ONLY when the suffix equals this node's pad, so a pin
    genuinely named ``IO0_27`` on another pad keeps its name."""
    suffix = f"_{pin}"
    if pin and pinfunction.endswith(suffix) and len(pinfunction) > len(suffix):
        return pinfunction[: -len(suffix)]
    return pinfunction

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

#: Above this, a cap on a strap slows the rise past the boot-latch window
#: (Espressif: "do not put high-value capacitors on GPIO0"). 470 nF clears the
#: common 100 nF strap/POR filter while catching the 1 uF+ bricks.
STRAP_HEAVY_CAP_FARADS = 470e-9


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


def check_strap_conflicts(
    graph: NetGraph,
    *,
    heavy_cap_farads: float = STRAP_HEAVY_CAP_FARADS,
    extra_strap_parts: Optional[tuple] = None,
) -> dict:
    """Flag boot-strap hazards a symbol library cannot see (SR-384 rule 5).

    Strap pins resolve through the SR-385 ``boot_strap`` pin-name role (plus the
    value-gated vendor table above). Per strap net, four warnings:

    * ``strap_led_load`` — an LED (direct or through its series R) loads the
      strap: the classic ESP32 GPIO2 boot failure.
    * ``strap_heavy_cap`` — a cap above ``heavy_cap_farads`` slows the rise
      past the latch window (ESP32 GPIO0 rule).
    * ``strap_floating_button`` — a boot button with NO pull resistor on the
      net: the strap floats whenever the button is up.
    * ``strap_ic_load`` — another IC's pin loads the strap (the GPIO12/MTDI
      brick class). Suppressed when the strap pin ALSO carries the ``qspi``
      role — the RP2040 BOOTSEL form, where the flash legitimately shares the
      node and the qspi_flash motif owns it.

    Mode-select hardware (jumpers, headers, connectors) and series filter
    passives are reported in ``suppressed`` — deliberate strapping, not a
    conflict (measured on kit's JP101/MCU_PORT201: 4 select-hardware entries,
    zero warnings). A strap net that IS a rail/GND is a hard strap and only
    appears in the ``straps`` inventory. All warnings are severity
    ``warning``: a strap conflict boots wrong, it doesn't smoke.
    """
    from silkrein.analysis.analysis.ac_pdn import parse_capacitance
    from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments, pin_name_roles

    strap_tables = _PART_STRAP_PINFUNCS + tuple(extra_strap_parts or ())
    violations: list[dict] = []
    suppressed: list[dict] = []
    straps: list[dict] = []

    n_pins = {ref: len(graph.pins_of(ref)) for ref in graph.components}

    def _is_strap_pin(comp: dict, pinfunction: Optional[str],
                      pin: str) -> bool:
        if not pinfunction:
            return False
        name = _strip_pad_suffix(pinfunction, pin)
        if "boot_strap" in pin_name_roles(name):
            return True
        blob = ((comp.get("value") or "") + " "
                + (comp.get("description") or "")).upper()
        segs = normalize_pin_segments(name)
        return any(rx.fullmatch(seg)
                   for _pat, rx in _strap_tables_for(blob, strap_tables)
                   for seg in segs)

    def _other_net(ref: str, this_net: str) -> Optional[str]:
        nets = {n for _p, n in graph.pins_of(ref)}
        nets.discard(this_net)
        return next(iter(nets)) if len(nets) == 1 else None

    for aref in sorted(graph.components):
        comp = graph.components[aref]
        if n_pins.get(aref, 0) < 3:
            continue                        # strap anchors are MCUs, not passives
        if _strap_part_class(comp, n_pins[aref]) != "IC":
            continue
        for pin, net_name in sorted(graph.pins_of(aref)):
            node = next((n for n in graph.nodes_on(net_name)
                         if n["ref"] == aref and str(n["pin"]) == pin), None)
            pf = node.get("pinfunction") if node else None
            if not _is_strap_pin(comp, pf, pin):
                continue
            anchor_roles = pin_name_roles(_strip_pad_suffix(pf, pin))
            base = {"ref": aref, "pin": pin, "pinfunction": pf,
                    "net": net_name}

            if _STRAP_RAIL_RE.match(net_name):
                straps.append({**base, "members": [],
                               "note": "hard-strapped to a rail/ground net"})
                continue

            members = []
            has_pull = False
            findings: list[dict] = []
            local_suppressed: list[dict] = []
            sw_members: list[str] = []
            for n in graph.nodes_on(net_name):
                mref, mpin = n["ref"], str(n["pin"])
                if mref == aref and mpin == pin:
                    continue
                mcomp = graph.components.get(mref, {})
                klass = _strap_part_class(mcomp, n_pins.get(mref, 0))
                members.append({"ref": mref, "pin": mpin, "class": klass})
                far = _other_net(mref, net_name)
                if klass == "R" and n_pins.get(mref, 0) == 2:
                    if far and _STRAP_RAIL_RE.match(far):
                        has_pull = True
                    elif far:
                        # Chain walk: R whose far node is exactly one LED.
                        others = [o for o in graph.nodes_on(far)
                                  if o["ref"] != mref]
                        if len(others) == 1 and _strap_part_class(
                                graph.components.get(others[0]["ref"], {}),
                                n_pins.get(others[0]["ref"], 0)) == "LED":
                            findings.append({
                                **base, "member": others[0]["ref"],
                                "severity": "warning",
                                "kind": "strap_led_load",
                                "reason": ("LED (through series "
                                           f"{mref}) loads boot strap "
                                           f"'{pf}' — the sink/source current "
                                           "shifts the latched level (ESP32 "
                                           "GPIO2 class)"),
                                "suggested_fix": (
                                    "Move the indicator to a non-strap GPIO, "
                                    "or buffer it (Espressif: >=10k series)."),
                            })
                elif klass == "LED":
                    findings.append({
                        **base, "member": mref, "severity": "warning",
                        "kind": "strap_led_load",
                        "reason": (f"LED {mref} directly on boot strap '{pf}' "
                                   "(ESP32 GPIO2 class)"),
                        "suggested_fix": (
                            "Move the indicator to a non-strap GPIO, or "
                            "buffer it (Espressif: >=10k series)."),
                    })
                elif klass == "C":
                    # SR-2615: the repo's one value reading, so a cap drawn
                    # "1u" (no unit letter) is assessed like "1uF".
                    farads = parse_capacitance(mcomp.get("value") or "")
                    if farads is not None and farads > heavy_cap_farads:
                        findings.append({
                            **base, "member": mref, "severity": "warning",
                            "kind": "strap_heavy_cap",
                            "reason": (f"{mcomp.get('value')} on boot strap "
                                       f"'{pf}' delays the rise past the "
                                       "boot-latch window (Espressif GPIO0 "
                                       "rule)"),
                            "suggested_fix": (
                                f"Keep strap capacitance <= "
                                f"{int(heavy_cap_farads * 1e9)} nF, or move "
                                "the filter behind a buffer."),
                        })
                elif klass == "SW":
                    sw_members.append(mref)
                elif klass == "SELECT":
                    local_suppressed.append({
                        **base, "member": mref, "kind": "strap_ic_load",
                        "suppressed_by": ("mode-select hardware "
                                          "(jumper/header) — deliberate "
                                          "strapping"),
                    })
                elif klass in ("L", "OTHER"):
                    local_suppressed.append({
                        **base, "member": mref, "kind": "strap_ic_load",
                        "suppressed_by": f"2-pin {klass} member — series/"
                                         "filter element, not a load",
                    })
                elif klass == "IC":
                    if "qspi" in anchor_roles:
                        local_suppressed.append({
                            **base, "member": mref, "kind": "strap_ic_load",
                            "suppressed_by": ("strap shares the QSPI "
                                              "chip-select (RP2040 BOOTSEL "
                                              "form) — qspi_flash owns this "
                                              "node"),
                        })
                    else:
                        findings.append({
                            **base, "member": mref, "severity": "warning",
                            "kind": "strap_ic_load",
                            "reason": (f"IC {mref} pin loads boot strap "
                                       f"'{pf}' — its leakage/drive can flip "
                                       "the latched level (ESP32 GPIO12/MTDI "
                                       "brick class)"),
                            "suggested_fix": (
                                "Re-route the peripheral to a non-strap pin, "
                                "or verify the load is high-impedance at "
                                "power-up."),
                        })

            for swref in sw_members:
                if not has_pull:
                    findings.append({
                        **base, "member": swref, "severity": "warning",
                        "kind": "strap_floating_button",
                        "reason": (f"boot button {swref} on strap '{pf}' with "
                                   "no pull resistor — the strap floats "
                                   "whenever the button is up"),
                        "suggested_fix": ("Add a 10k pull to the strap's "
                                          "default level (ST AN2586)."),
                    })

            violations.extend(findings)
            suppressed.extend(local_suppressed)
            straps.append({**base, "members": members})

    return {
        "violation_count": len(violations),
        "suppressed_count": len(suppressed),
        "violations": violations,
        "suppressed": suppressed,
        "straps": straps,
    }
