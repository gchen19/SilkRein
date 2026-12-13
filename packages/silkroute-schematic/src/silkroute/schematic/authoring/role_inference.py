"""Phase 4c-keepout-6 — Rule-based role inference from lib_id +
net topology.

Lets the placer's K-series passes engage on auto-inferred specs
that lack manual role tags. Closes the visual half of K20.

Sibling to ``subsystem_inference``: same module shape (a single
``infer_*`` entry-point + a result dataclass), but operating at
per-part granularity instead of per-cluster. Where subsystem
inference uses Louvain on the weighted net graph, role inference
uses **deterministic rules** over ``lib_id`` substrings + a tiny
amount of net-membership topology (decoupling-cap detection).

Why rule-based here, but graph-based for subsystems:

- Subsystem boundaries are emergent — there's no "this lib_id
  always belongs to subsystem X" pattern, so a graph-clustering
  approach is the right tool.
- Roles are a small enumerated set tied closely to part identity
  — ``STM32`` is always an MCU, ``Connector:USB_C_*`` is always
  a connector. A curated lib_id table beats any graph approach
  on both interpretability and precision.

Pure stdlib. No torch / no embedding model / no networkx
required (the only topology check is "this cap touches a power
net and a GND net" — a dict lookup, not graph clustering).

Conservative on purpose — the strategy doc calls for "high
precision, low recall." Adding patterns is cheap; un-adding them
after a misclassification surfaces in production is costly. When
no rule fires the function returns ``None`` for that ref and the
placer fallback handles it. **Never guess** ``passive`` for a
multi-pin IC; bad role guesses hurt more than missing ones.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from silkroute.core.authoring.pcb.spec_model import (
    ROLE_ENUM,
    CircuitSpec,
    NetSpec,
    PartSpec,
)

# --- Curated lib_id substring patterns ---------------------------------------
#
# Conservative on purpose — see module docstring. Substring match is
# case-sensitive (KiCad lib_ids preserve case; ``STM32`` ≠ ``stm32``).
# Add patterns here when a testbed surfaces a clear miss; never widen
# eagerly.

MCU_LIB_ID_PATTERNS: tuple[str, ...] = (
    "STM32",                            # ST microcontrollers
    "ATmega", "ATtiny", "ATSAM",        # Atmel / Microchip
    "PIC18", "PIC32",                   # Microchip PIC
    "RP2040",                           # Raspberry Pi
    "ESP32", "ESP8266",                 # Espressif
    "nRF52", "nRF53",                   # Nordic
    "MSP430",                           # TI
)

POWER_MGMT_LIB_ID_PATTERNS: tuple[str, ...] = (
    "TPS",          # TI power family (TPS22917, TPS25810, TPS61235, TPS2514...)
    "LM78", "LM79", "LM2", "LM3", "LM4", "LM7", "LM9",  # TI linears (broad)
    "BQ25",         # TI battery chargers
    "MAX38",        # Maxim chargers / converters
    "MCP73",        # Microchip chargers
    "MIC2",         # Microchip linears
    "AP", "AMS1", "AMS2", "AMS3",       # Diodes Inc / common AMS
    "AOZ",          # Alpha & Omega DCDC
    "ADP", "ADM",   # Analog Devices linear / supervisors
)


# --- Net-name classifiers ---------------------------------------------------
#
# Defined inline rather than imported from subsystem_inference: that module
# treats every net uniformly (graph weighting handles the imbalance), so it
# never needed name-based matchers. Keeping the matchers local also keeps
# this module's only authoring import to the dataclasses it consumes.

_POWER_NET_PREFIXES: tuple[str, ...] = (
    "VCC", "VDD", "VSYS", "VBUS", "VBAT", "VBATT",
)
_POWER_NET_REGEX = re.compile(r"^\+")  # +3V3, +5V, +12V, ...
_GND_NET_NAMES: frozenset[str] = frozenset({"GND", "GROUND"})


def _is_power_net(name: str) -> bool:
    """True for ``+3V3`` / ``VCC`` / ``VDD`` / ``VBUS`` / ``VBAT`` / ``VSYS``."""
    if not name:
        return False
    if _POWER_NET_REGEX.match(name):
        return True
    upper = name.upper()
    return any(upper.startswith(prefix) for prefix in _POWER_NET_PREFIXES)


def _is_gnd_net(name: str) -> bool:
    """True for ``GND`` / ``ground`` / ``GROUND`` (case-insensitive)."""
    if not name:
        return False
    return name.upper() in _GND_NET_NAMES


# --- Per-rule predicates ----------------------------------------------------


_TP_REF_REGEX = re.compile(r"^TP\d*$")


def _is_test_point(part: PartSpec) -> bool:
    """Rule 1 (highest priority — checked BEFORE the connector rule
    so ``Connector:TestPoint`` resolves to ``test_pad``, not
    ``connector``).

    Match by ref-prefix (``TP``, ``TP1``, ``TP12``…), value
    ``"TestPoint"``, or any ``lib_id`` containing ``TestPoint``.
    """
    if part.ref and _TP_REF_REGEX.match(part.ref):
        return True
    if part.value and part.value.strip() == "TestPoint":
        return True
    if part.symbol and "TestPoint" in part.symbol:
        return True
    return False


def _is_connector(part: PartSpec) -> bool:
    """Rule 2: ``lib_id`` starts with a ``Connector*`` namespace, or
    matches ``USB_C_Receptacle*``."""
    sym = part.symbol or ""
    if sym.startswith("Connector:") or sym.startswith("Connector_Generic"):
        return True
    if "USB_C_Receptacle" in sym:
        return True
    return False


_LED_VALUE_TOKENS: tuple[str, ...] = (
    "LED", "Yellow", "Red", "Green", "Blue", "Orange", "White", "Amber",
)


def _led_match(part: PartSpec) -> tuple[bool, str]:
    """Rule 3: lib_id ``Device:LED`` (high confidence) or value
    contains an LED color token (low confidence).

    Returns ``(matched, confidence)``.
    """
    if part.symbol == "Device:LED":
        return True, "high"
    val = part.value or ""
    for tok in _LED_VALUE_TOKENS:
        # Word-boundary-ish match: split on whitespace so "Red LED" hits
        # but "Reduce" doesn't trip "Red".
        if any(piece == tok for piece in val.replace("/", " ").split()):
            return True, "low"
    return False, ""


def _matches_any_pattern(lib_id: Optional[str], patterns: tuple[str, ...]) -> bool:
    """Substring match with case-sensitive comparison (KiCad lib_id
    convention)."""
    if not lib_id:
        return False
    return any(pat in lib_id for pat in patterns)


# --- Net-membership index ---------------------------------------------------


def _index_part_nets(circuit: CircuitSpec) -> dict[str, list[NetSpec]]:
    """Build ``{ref: [nets touching this part]}``.

    Net membership is unique per net (a part appearing on multiple
    pads of the same net counts once). Order is preserved from
    ``circuit.nets`` so downstream rules are deterministic.
    """
    index: dict[str, list[NetSpec]] = {p.ref: [] for p in circuit.parts}
    for net in circuit.nets:
        seen_refs: set[str] = set()
        for ref, _pad in net.nodes:
            if ref in seen_refs:
                continue
            seen_refs.add(ref)
            if ref in index:
                index[ref].append(net)
    return index


def _is_decoupling_cap(part: PartSpec, nets_for_part: list[NetSpec]) -> bool:
    """Rule 6: ``ref`` starts with ``C`` AND exactly 2 distinct nets
    touched AND one is a power net + one is GND.

    Inductors are explicitly excluded — L between power and GND would
    be a short, not a decoupling pattern. (The brief notes "R6
    generalizes but inductors don't go between power and GND in
    practice; keep the rule cap-only.")
    """
    if not part.ref or not part.ref.startswith("C"):
        return False
    if len(nets_for_part) != 2:
        return False
    names = [n.name for n in nets_for_part]
    has_power = any(_is_power_net(n) for n in names)
    has_gnd = any(_is_gnd_net(n) for n in names)
    return has_power and has_gnd


def _is_filter_inductor(part: PartSpec, nets_for_part: list[NetSpec]) -> bool:
    """Rule 7: ``ref`` starts with ``L`` AND exactly 2 nets touched AND
    one is on a power net.

    Inductors that bridge two power nets (input rail → output rail of
    a buck converter) are the canonical filter pattern. We don't
    require the *other* endpoint to be a signal net; it can be another
    rail.
    """
    if not part.ref or not part.ref.startswith("L"):
        return False
    if len(nets_for_part) != 2:
        return False
    names = [n.name for n in nets_for_part]
    return any(_is_power_net(n) for n in names)


def _is_generic_passive(part: PartSpec) -> bool:
    """Rule 8: ``ref`` starts with ``R`` / ``C`` / ``L``.

    Only fires after rules 6/7 don't, so this lands on caps that
    aren't decoupling, inductors that aren't filters, and resistors
    in general. Resistor decoupling (a series ferrite-equivalent) is
    rare enough to leave to the author.
    """
    if not part.ref:
        return False
    return part.ref[0] in {"R", "C", "L"}


# --- Public API -------------------------------------------------------------


@dataclass
class RoleInferenceResult:
    """Output of :func:`infer_roles_from_topology`.

    Attributes:
        roles: Maps each part ref to its inferred role (a value from
            :data:`ROLE_ENUM`) or to ``None`` when no rule fires.
        confidence_by_ref: ``"high"`` (lib_id matched a curated list)
            or ``"low"`` (heuristic fired such as net-topology-based
            decoupling-cap detection or value-string LED match).
            Refs that didn't match any rule are absent from this dict.
        unrouted_refs: Sorted list of refs that didn't match any rule.
            The placer falls back to ungrouped layout for these — the
            caller can decide whether to flag them for explicit agent
            annotation or accept the fallback silently.
    """
    roles: dict[str, Optional[str]]
    confidence_by_ref: dict[str, str]  # "high" | "low"
    unrouted_refs: list[str]


def infer_roles_from_topology(circuit: CircuitSpec) -> RoleInferenceResult:
    """Per-part rule-based role inference.

    Rules fire in priority order; **first match wins**. The order is
    chosen so the more specific identity wins over the more generic
    one — e.g. ``test_point`` is checked before ``connector`` so a
    ``Connector:TestPoint`` symbol resolves to ``test_pad``, not
    ``connector``.

    Order (with the role each rule assigns):

    1. **test_point** → ``test_pad`` (high). Ref matches ``TP``/``TP\\d+``,
       or value is ``"TestPoint"``, or ``lib_id`` contains ``TestPoint``.
    2. **connector** → ``connector`` (high). ``lib_id`` starts with
       ``Connector:`` / ``Connector_Generic`` or contains
       ``USB_C_Receptacle``.
    3. **LED indicator** → ``indicator`` (high if ``Device:LED``,
       low if value-only color match).
    4. **MCU** → ``mcu`` (high). ``lib_id`` matches one of
       :data:`MCU_LIB_ID_PATTERNS`.
    5. **power management** → ``power_mgmt`` (high). ``lib_id``
       matches one of :data:`POWER_MGMT_LIB_ID_PATTERNS`.
    6. **decoupling cap** → ``decoupling`` (low). ``ref`` starts with
       ``C`` AND has exactly 2 distinct nets AND one is power + one is
       GND.
    7. **filter inductor** → ``filter`` (low). ``ref`` starts with
       ``L`` AND has exactly 2 nets AND one is power.
    8. **generic passive** → ``passive`` (low). ``ref`` starts with
       ``R``/``C``/``L`` and no earlier rule fired.
    9. Otherwise → ``None`` and the part lands in
       :attr:`RoleInferenceResult.unrouted_refs`.

    Author intent is **always preserved** — a part with
    ``role`` already set by the spec keeps that role unchanged in
    the output (Decision #2 generalized to: explicit author intent
    wins over inference). The ``confidence_by_ref`` for an
    explicit-role part is reported as ``"high"`` (the author's
    annotation, not the inference's).

    Args:
        circuit: spec to classify. Pure read; returns a new result
            object. ``circuit.parts`` and ``circuit.nets`` are not
            mutated.

    Returns:
        :class:`RoleInferenceResult`. Empty input returns an empty
        result with no errors.

    Determinism: identical input always produces identical output —
    no randomness, no I/O, no global state. Required for caching +
    reproducibility downstream.
    """
    roles: dict[str, Optional[str]] = {}
    confidence: dict[str, str] = {}
    unrouted: list[str] = []

    if not circuit.parts:
        return RoleInferenceResult(
            roles={}, confidence_by_ref={}, unrouted_refs=[],
        )

    # One net-membership pass; rules 6/7 reuse this index.
    nets_by_ref = _index_part_nets(circuit)

    for part in circuit.parts:
        # Author intent wins. Surface explicit roles in ``roles`` so
        # the caller can treat the dict as the single source of truth
        # without having to re-merge against the original spec.
        if part.role is not None:
            roles[part.ref] = part.role
            confidence[part.ref] = "high"
            continue

        nets_for_part = nets_by_ref.get(part.ref, [])
        inferred: Optional[str] = None
        conf: Optional[str] = None

        # Rule 1: test points (BEFORE connectors — order matters here).
        if _is_test_point(part):
            inferred, conf = "test_pad", "high"

        # Rule 2: connectors.
        elif _is_connector(part):
            inferred, conf = "connector", "high"

        # Rule 3: LED indicators.
        elif True:
            led_hit, led_conf = _led_match(part)
            if led_hit:
                inferred, conf = "indicator", led_conf
            # Rule 4: MCUs.
            elif _matches_any_pattern(part.symbol, MCU_LIB_ID_PATTERNS):
                inferred, conf = "mcu", "high"
            # Rule 5: power management.
            elif _matches_any_pattern(part.symbol, POWER_MGMT_LIB_ID_PATTERNS):
                inferred, conf = "power_mgmt", "high"
            # Rule 6: decoupling caps.
            elif _is_decoupling_cap(part, nets_for_part):
                inferred, conf = "decoupling", "low"
            # Rule 7: filter inductors.
            elif _is_filter_inductor(part, nets_for_part):
                inferred, conf = "filter", "low"
            # Rule 8: generic R/C/L (must fire AFTER 6 and 7).
            elif _is_generic_passive(part):
                inferred, conf = "passive", "low"
            # Rule 9: no rule fires.

        # Sanity: never emit a value outside ROLE_ENUM (e.g. if a
        # future rule edit forgets to update the enum).
        if inferred is not None:
            assert inferred in ROLE_ENUM, (
                f"role_inference produced {inferred!r} not in ROLE_ENUM"
            )
            roles[part.ref] = inferred
            confidence[part.ref] = conf  # type: ignore[assignment]
        else:
            roles[part.ref] = None
            unrouted.append(part.ref)

    unrouted.sort()
    return RoleInferenceResult(
        roles=roles, confidence_by_ref=confidence, unrouted_refs=unrouted,
    )


__all__ = [
    "infer_roles_from_topology",
    "RoleInferenceResult",
    "MCU_LIB_ID_PATTERNS",
    "POWER_MGMT_LIB_ID_PATTERNS",
]
