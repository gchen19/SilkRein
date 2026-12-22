"""#595 — the rectifier diode of a list, held to the voltage and the current of the stage.

Diodes have no part class in triage, so the two figures are read here, by the names that
the distributors give them. Where vendors differ the lower one counts.
"""
from __future__ import annotations

import re

from silkroute.parts.footprints.compare.words import number
from silkroute.parts.footprints.triage_attributes import _raw_rows
from silkroute.parts.footprints.triage_units import parse_quantity

from .needs import Findings
from .stage import Stage

_VOLTS = ("Voltage - DC Reverse (Vr) (Max)", "Voltage - DC Reverse (Vr)",
          "Voltage - Peak Reverse (Max)")
_AMPS = ("Current - Average Rectified (Io)", "Current - Average Rectified (Io) (per Diode)",
         "Current - Rectified")


def _rated(part: dict, names: tuple[str, ...], unit: str) -> float | None:
    for name in names:
        # "200mA (DC)" is the same figure
        said = [parse_quantity(re.sub(r"\s*\(DC\)\s*$", "", raw))
                for _, raw in _raw_rows(part, name)]
        got = [q.value for q in said if q is not None and q.unit == unit and q.value > 0]
        if got:
            return min(got)
    return None


def hold_diodes(some: list[tuple[str, dict | None, int]], stage: Stage, inside: bool | None,
                out: Findings) -> None:
    """``some`` are ``(what to call it, its record, pieces)``. ``inside`` says whether the
    part has a switch of its own that rectifies: the diode beside that one takes its
    voltage, and which share of the current is not known."""
    volts, amps = stage.diode()
    alone = len(some) == 1 and some[0][2] == 1 and not inside
    for name, part, _ in some:
        for names, unit, need, what in ((_VOLTS, "V", volts, "reverse voltage"),
                                        (_AMPS, "A", amps, "mean current")):
            if unit == "A" and not alone:
                continue
            have = _rated(part or {}, names, unit)
            if have is None:
                out.open.append(f"the rated {what} of {name} is not known; it needs "
                                f"{number(need, unit)}")
            elif have < need * (1 - 1e-9):
                out.fails.append(f"the rated {what} of {name} is {number(have, unit)}, below "
                                 f"the {number(need, unit)} it takes")
    if not alone and not inside:
        out.open.append("it has several rectifier diodes, and how they share the current is "
                        "not known")


__all__ = ["hold_diodes"]
