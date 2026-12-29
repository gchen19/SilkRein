"""Working voltage of a clamp against the line it sits on (#252).

``check_connector_protection`` credits a pin as soon as it reaches a clamp.
This module asks whether that clamp fits: a 3.3 V part on VBUS conducts in
normal operation, a 24 V part on a 5 V line lets the IC behind it take the hit.

Two numbers are needed, and **neither is guessed**. When one is unknown the
verdict is ``unchecked``, which is counted, never a pass.

``vrwm_v`` — the clamp's reverse working (stand-off) voltage, first of:

1. the spec's ``ratings.voltage_v``;
2. a ``VRWM`` property on the part;
3. the part number, only for families whose name states it
   (:func:`vrwm_from_part_number`).

``line_v`` — the voltage of the line, first of:

1. the rail name of the clamp's net, then of the pin's net (``+12V``,
   ``VBUS`` = 5 V). A battery name (``VBAT``) states no voltage: unknown;
2. the rail a resistor pulls the net up to;
3. for a signal, the supply of the ICs it reaches — only when it reaches them
   directly or through protective series parts, and all their supply pins sit
   on one known voltage. That is the IC's limit rather than a measured line
   level, so a mismatch found this way is a warning, not an error. A line
   transceiver (RS-232, RS-485, CAN, LIN) drives levels its supply does not
   set: unknown.
"""
from __future__ import annotations

import re

from silkrein.analysis.analysis.annotate import infer_rail_voltage
from silkrein.analysis.analysis.declared_nets import declared_voltage
from silkrein.analysis.analysis.graph import NetGraph

__all__ = ["clamp_vrwm", "line_voltage", "rate", "vrwm_from_part_number"]

VRWM_PROPERTY = "VRWM"

_NUM = r"(\d{1,3}(?:\.\d+)?)"
#: JEDEC-style suffix: an A (5 %) grade, bidirectional or not, then packing
#: codes. ``SMF4L5.0A`` must not read as 4 V, so something has to end the number.
_GRADE = r"(?:C?A(?!\d)|(?=$|[-_ ,/]))"
_STANDOFF_RE = re.compile(rf"^(?:SM[ABCD]J|SMF){_NUM}{_GRADE}", re.IGNORECASE)
#: These are named for the BREAKDOWN voltage; for the 5 % (A) grade the
#: stand-off is 0.855 of it (P6KE15A: 12.8 V).
_BREAKDOWN_RE = re.compile(rf"^(?:P[46]KE|1\.5KE){_NUM}C?A(?!\d)", re.IGNORECASE)
_BREAKDOWN_TO_VRWM = 0.855
#: Nexperia: ``PESD5V0S1BA``, ``PESD12VS1UB``, ``PTVS3V3S1UR``.
_NEXPERIA_RE = re.compile(r"^(?:PESD|PTVS)(\d{1,2})V(\d?)(?!\d)", re.IGNORECASE)
#: onsemi: ``ESD9B5.0ST5G``, ``SZESD5Z3.3T1G``. The decimal form only.
_ONSEMI_RE = re.compile(r"^(?:SZ)?ESD[59][BLXZ](\d{1,2}\.\d)", re.IGNORECASE)

_TRANSCEIVER_RE = re.compile(
    r"Interface_(UART|CAN_LIN|LineDriver)|RS-?(232|422|485)|\bCAN\b|\bLIN\b", re.IGNORECASE)
#: What ``infer_rail_voltage`` returns for a battery name: a convention, not
#: something the name says.
_BATTERY_CONVENTION_V = infer_rail_voltage("VBAT")
_BATTERY_RE = re.compile(r"^\+?V?BATT?\+?$", re.IGNORECASE)


def vrwm_from_part_number(text: str | None) -> float | None:
    """The stand-off voltage a part number states, or ``None``.

    Covered: ``SMAJ`` / ``SMBJ`` / ``SMCJ`` / ``SMDJ`` / ``SMF`` (stand-off),
    ``P4KE`` / ``P6KE`` / ``1.5KE`` A grades (from the breakdown voltage),
    Nexperia ``PESD<n>V<n>`` / ``PTVS<n>V<n>``, onsemi ``ESD9B5.0``-style.
    ``USBLC6``, ``TPD4E05`` and the like carry a number that is NOT the working
    voltage, so they stay unknown."""
    name = (text or "").strip()
    if m := _STANDOFF_RE.match(name) or _ONSEMI_RE.match(name):
        volts = float(m.group(1))
    elif m := _NEXPERIA_RE.match(name):
        volts = float(f"{m.group(1)}.{m.group(2) or 0}")
    elif m := _BREAKDOWN_RE.match(name):
        volts = round(float(m.group(1)) * _BREAKDOWN_TO_VRWM, 1)
    else:
        return None
    return volts if volts > 0 else None


def _volts(value) -> float | None:
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*V?\s*$", str(value), re.IGNORECASE)
    return float(m.group(1)) or None if m else None


def clamp_vrwm(comp: dict) -> tuple[float | None, str | None]:
    """``(volts, source)`` of a clamp, ``(None, None)`` when nothing states it."""
    declared = (comp.get("ratings") or {}).get("voltage_v")
    if declared is not None:
        return float(declared), "ratings.voltage_v"
    props = {str(k).lower(): v for k, v in (comp.get("properties") or {}).items()}
    if (volts := _volts(props.get(VRWM_PROPERTY.lower()))) is not None:
        return volts, f"`{VRWM_PROPERTY}` property"
    symbol = (comp.get("lib_id") or "").split(":", 1)[-1]
    for text in (comp.get("value"), props.get("mpn"), symbol):
        if (volts := vrwm_from_part_number(text)) is not None:
            return volts, f"part number {text}"
    return None, None


def _named_voltage(graph: NetGraph, net: str) -> float | None:
    if (volts := declared_voltage(graph, net)) is not None:
        return volts
    if _BATTERY_RE.match(net.rsplit("/", 1)[-1]):
        return None
    return infer_rail_voltage(net)


def _pull_up_voltage(graph: NetGraph, net: str) -> float | None:
    tags = graph.net_tags.get(net)
    if tags is None or tags.multiple_pull_ups:
        return None
    # annotate also carries the level across series resistors of any value; a
    # 24 V input behind 10 k is not a 3.3 V line.
    if tags.sources.get("effective_voltage_v") != "pull_up_rail":
        return None
    if (volts := declared_voltage(graph, tags.pull_up_rail)) is not None:
        return volts
    volts = tags.effective_voltage_v
    return None if volts == _BATTERY_CONVENTION_V else volts


def _supply_voltage(graph: NetGraph, refs: list[str], is_rail) -> float | None:
    """The one voltage every supply pin of ``refs`` sits on, else ``None``."""
    found: set[float | None] = set()
    for ref in refs:
        comp = graph.components.get(ref, {})
        if _TRANSCEIVER_RE.search(" ".join(
                str(comp.get(k) or "") for k in ("lib_id", "value", "description"))):
            return None
        rails = {net for _, net in graph.pins_of(ref) if is_rail(net)}
        found |= {_named_voltage(graph, net) for net in rails} or {None}
    return found.pop() if len(found) == 1 else None


def line_voltage(graph: NetGraph, nets: list[str], victims: list[str], is_rail
                 ) -> tuple[float | None, str | None]:
    """``(volts, source)`` of the line through ``nets`` (clamp's net first).
    ``victims`` are the ICs it reaches directly; empty for a power pin."""
    for net in nets:
        if (volts := _named_voltage(graph, net)) is not None:
            stated = declared_voltage(graph, net) is not None
            return volts, f"{'declared voltage of' if stated else 'net name'} {net}"
    for net in nets:
        if (volts := _pull_up_voltage(graph, net)) is not None:
            return volts, f"pull-up on {net}"
    if victims and (volts := _supply_voltage(graph, victims, is_rail)) is not None:
        return volts, f"supply of {', '.join(victims)}"
    return None, None


def rate(vrwm: tuple[float | None, str | None], line: tuple[float | None, str | None]
         ) -> dict:
    """``{vrwm_v, line_v, source, verdict}``: ``below_line`` (it conducts in
    normal operation), ``far_above_line`` (VRWM > 2 x line + 1 V), ``ok``, or
    ``unchecked`` when either voltage is unknown."""
    (vrwm_v, vrwm_from), (line_v, line_from) = vrwm, line
    if vrwm_v is None or line_v is None:
        verdict = "unchecked"
    elif vrwm_v < line_v:
        verdict = "below_line"
    elif vrwm_v > 2 * line_v + 1:
        verdict = "far_above_line"
    else:
        verdict = "ok"
    return {"vrwm_v": vrwm_v, "line_v": line_v,
            "source": {"vrwm": vrwm_from, "line": line_from}, "verdict": verdict}
