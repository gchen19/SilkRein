"""#709 — which way a UART net runs, read from the pin at its far end.

A net called ``UART1_TX`` is SOMEBODY's TX. Two things on the sheet speak to
whose: the pin name at the other end of the net, and the net name itself.

* A device pin named ``RXD`` on ``UART1_TX``: both say this end transmits.
  That is a direction.
* A device pin named ``TXD`` on ``UART1_TX``: the pin says this end receives,
  the name read from this end says it transmits. The net may be named from
  the device's side, or the wire may be wrong. That is not a direction by itself; it is a
  TODO, unless the MCU pin can carry only one of the two
  (:func:`pinmux.required_function`).
* A bus transceiver (CAN, LIN, RS-485, infrared) names its pins from the MCU's
  side (#1367): its ``RXD`` is an output to the MCU and its ``TXD`` an input, so
  ``RXD`` on ``UART1_RX`` is the pair that agrees. What is one,
  :mod:`transceiver_pins` says from ALL the part's pins; where it finds a bus
  pin and no types that settle ``RXD`` and ``TXD``, the direction stays open.
* A connector or test-point pin named ``RXD``: a label for whoever plugs in,
  written from the board's side or from the cable's. It counts only as one of
  three that agree: the net says TX, the label says the other side receives,
  and the MCU pin can carry TX and not RX. Otherwise the direction is a TODO
  and the result carries a warning (:func:`label_warning`).
"""
from __future__ import annotations

import re
from typing import NamedTuple

from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments

__all__ = ["OPPOSITE", "far_note", "is_connector", "label_warning", "read_direction"]

OPPOSITE = {"tx": "rx", "rx": "tx", "rts": "cts", "cts": "rts"}
_PEER_UART = re.compile(r"U?\d?(TX|RX|RTS|CTS)D?\d*")
_CONNECTOR_REF = re.compile(r"(?:J|JP|P|CN|CON|CONN|X|TP)\d")
_CONNECTOR_LIB = re.compile(r"(?:^|:)(?:Connector|Conn_|TestPoint)", re.IGNORECASE)


def is_connector(ref: str, lib_id: str | None = None) -> bool:
    """A connector, header or test point, by its reference (``J3``, ``TP1``)
    or its symbol (``Connector_Generic:…``, ``Connector:TestPoint``)."""
    return bool(_CONNECTOR_REF.match(ref.upper()) or _CONNECTOR_LIB.search(lib_id or ""))


def _uart_names(pin_name: str) -> list[str]:
    return [m.group(1).lower()
            for seg in normalize_pin_segments(pin_name)
            for m in (_PEER_UART.fullmatch(tok) for tok in re.split(r"[^A-Z0-9]+", seg))
            if m]


class _Far(NamedTuple):
    """A far pin named TX/RX/RTS/CTS."""
    reads: str | None            # this MCU's signal by it; None: the symbol does not settle it
    evidence: str
    at_connector: bool
    because: str = ""            # why a transceiver's pin is not crossed


def _far_pin(sig: str, pin: str, name: str, how: str, mark: dict | None,
             *, at_connector: bool) -> _Far:
    """``mark`` is ``{bus, settled}`` of a transceiver (:func:`pin_map.transceiver_mark`)."""
    text = f"{pin} is named {name}{how}"
    if at_connector or mark is None or sig not in ("tx", "rx"):
        return _Far(OPPOSITE[sig], text, at_connector)
    ref = pin.rpartition(".")[0]
    if not mark["settled"]:
        return _Far(None, f"{text}, and {ref} has the bus pins of a transceiver ({mark['bus']}), "
                    f"but its symbol's pin types do not settle which way its RXD and TXD run",
                    at_connector=False)
    runs = "an output to the MCU" if sig == "rx" else "an input from the MCU"
    because = f"{ref} is a transceiver ({mark['bus']}): its {name} is {runs}"
    return _Far(sig, f"{text}, and {because}", at_connector=False, because=because)


def _far_pins(peers: list[str], parts: dict, series: dict) -> tuple[list[_Far], list[_Far]]:
    """``(pins on the net, pins past one series part)``."""
    near, past = [], []
    for peer in peers:
        ref, _, num = peer.rpartition(".")
        part = parts.get(ref, {})
        name = (part.get("pins") or {}).get(num, "")
        near += [_far_pin(sig, peer, name, "", part.get("transceiver"),
                          at_connector=is_connector(ref, part.get("lib_id")))
                 for sig in _uart_names(name)]
        via = series.get(ref) or {}
        for far in (via.get("through", {}).get(num) or {}).get("pins", ()):
            far_ref = far["pin"].rpartition(".")[0]
            at_connector = far_ref in via.get("connectors", ()) or is_connector(far_ref)
            past += [_far_pin(sig, far["pin"], far["name"],
                              f", through {via['kind']} {ref} ({via['value']})",
                              via.get("transceivers", {}).get(far_ref),
                              at_connector=at_connector) for sig in _uart_names(far["name"])]
    return near, past


def far_note(peers: list[str], series: dict | None) -> str:
    """What a walk through the net's series parts reached, for a TODO that
    could not read a direction: ``'; past R34 (22) the net reaches J8.5
    (Pin_5)'`` — or ``''`` when there is nothing to walk."""
    notes = []
    for peer in peers:
        ref, _, num = peer.rpartition(".")
        hop = ((series or {}).get(ref) or {}).get("through", {}).get(num)
        if hop is None:
            continue
        far = ", ".join(f"{f['pin']} ({f['name'] or 'unnamed'})" for f in hop["pins"])
        notes.append(f"past {ref} ({series[ref]['value']}) the net reaches "
                     f"{far or 'nothing'}")
    return "".join(f"; {n}" for n in notes)


def label_warning(row: dict, named: str, label: dict, pin_says: str) -> str:
    """Why a connector's label was not taken for a UART's direction: what each
    of the net name, the label and the MCU pin says."""
    return (f"pin {row['pin']} {row['name']}, net {row['net']}: UART direction left "
            f"open, because the net name, the connector label and the MCU pin do not all "
            f"agree. The net name says {named.upper()}; {label['evidence']}, which makes "
            f"this end {label['reads']}; {pin_says}. Check which side the names describe")


def read_direction(named: str, peers: list[str], parts: dict,
                   series: dict | None = None) -> dict:
    """This MCU's signal on a UART net whose name says ``named`` (``'tx'``).

    ``{signal, evidence}`` when a device pin at the far end and the net name
    agree; else ``{signal: None, why}``, plus ``far_signal`` and ``evidence``
    when a device pin says the opposite of the name. ``transceiver`` says why
    the pin that ``evidence`` quotes was read uncrossed, when it is a transceiver's;
    ``unsettled`` is set where the symbol leaves open whether the part is one.
    A pin on the net itself is read first; only when none of those is named is the net followed
    through ONE series resistor / ferrite bead (``series``,
    :mod:`series_walk`). A connector's pin never outweighs a device's; where
    only a connector is named, ``label`` is ``{agrees, reads, evidence}`` for the
    caller to weigh against what the MCU pin can carry.
    """
    near, past = _far_pins(peers, parts, series or {})
    found = near or past
    said = ([f for f in near if not f.at_connector]
            or [f for f in past if not f.at_connector])
    if not found:
        return {"signal": None, "why": "no pin at the other end is named TX/RX/RTS/CTS"
                + far_note(peers, series)}
    if not said:
        reads, evidence = {f.reads for f in found}, "; ".join(f.evidence for f in found)
        label = {"agrees": reads == {named}, "evidence": evidence,
                 "reads": " and ".join(sorted(reads)).upper()}
        return {"signal": None, "label": label, "why": (
            f"{evidence}, a connector or test point: the label "
            f"does not say whether it is this board's {named.upper()} or the other side's")}
    if unsettled := [f.evidence for f in said if f.reads is None]:
        return {"signal": None, "unsettled": True, "why": "; ".join(unsettled)}
    if len({f.reads for f in said}) > 1:
        return {"signal": None, "why": f"peers disagree ({'; '.join(f.evidence for f in said)})"}
    far, evidence = said[0].reads, said[0].evidence
    because = {"transceiver": said[0].because} if said[0].because else {}
    if far == named:
        return {"signal": far, "evidence": evidence, **because}
    return {"signal": None, "far_signal": far, "evidence": evidence, **because, "why": (
        f"the net name says {named.upper()} and the far end says {far.upper()} "
        f"({evidence})")}
