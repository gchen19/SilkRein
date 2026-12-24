"""#725 — a linear regulator among switching ones, by what its own listing says.

A listing says so in its category, in a parameter that names the topology, or in how its
description begins. Those are free text, and "linear" stands in many that mean something
else: the maker Linear Technology, a converter "with integrated LDO", a module that
"replaces linear regulators". So only a category or a parameter that names the regulator
itself counts, and a description only where that is the first thing it says, as in
DigiKey's "IC REG LINEAR 3.3V 3A". Where any part of the listing speaks of switching nothing
is said at all. A dropout voltage alone is no sign: a buck converter has one too.
"""
from __future__ import annotations

import re
from typing import NamedTuple

from silkrein.parts.footprints.triage_loss import CURVE_CLASSES

_KIND = (r"(?:(?:LDO|low[\s-]drop[\s-]?out(?:\s*\(LDO\))?)(?:\s+linear)?"
         r"|linear(?:\s+low[\s-]drop[\s-]?out)?)")
_REGULATOR = rf"{_KIND}(?:\s+voltage)?\s+regulators?\b"
_CATEGORY = re.compile(rf"\b{_REGULATOR}|\bregulators?\s*[-/>:]\s*{_KIND}\b", re.IGNORECASE)
_TOPOLOGY = re.compile(rf"(?:{_KIND}|{_REGULATOR})(?:\s*\(LDO\))?", re.IGNORECASE)
#: "IC REG LINEAR 3.3V 3A", "3-A, fixed low-dropout linear regulator"
_BEGINS = re.compile(
    rf"(?:IC\s+)?(?:[\d.]+[\s-]?m?[AV][\s,]+|(?:fixed|adjustable|positive|negative)[\s,]+)*"
    rf"(?:REG(?:ULATOR)?\s+(?:LINEAR|LDO)\b|{_REGULATOR})", re.IGNORECASE)
#: Anything that speaks of a converter, or of a part that stands in for a linear one.
_OTHERWISE = re.compile(
    r"switch|convert|invert|step[\s-]?(?:up|down)|\b(?:buck|boost|flyback|sepic|smps|pwm|pfm)"
    r"|\bDC[\s/-]*(?:to[\s-]*)?DC\b|charge[\s-]?pump|synchronous|inductor"
    r"|replac|compatib|equivalent|alternative|instead|drop-in", re.IGNORECASE)
_EXTERNAL = re.compile(r"controller|\bctrlr\b|external\s+(?:pass|fet|mosfet|transistor)",
                       re.IGNORECASE)
_TOPOLOGY_KEYS = ("Topology", "Regulator Topology", "Regulator Type", "Function", "Type")
_SWITCHER_KEYS = ("Frequency - Switching", "Synchronous Rectifier")


class LinearSign(NamedTuple):
    """What says that a part is a linear regulator."""

    text: str
    external: bool          # it drives a pass transistor, which has the loss

    @property
    def remark(self) -> str:
        return f"a linear regulator: {self.text}"


def linear_sign(part_class: str, listing: dict) -> LinearSign | None:
    """What says that a candidate of a switching class is a linear regulator, or ``None``
    where nothing says so for certain."""
    if part_class not in CURVE_CLASSES:
        return None
    given = listing.get("parameters") or {}
    category = str(listing.get("category") or "")
    kinds = {k: str(given[k]).strip() for k in _TOPOLOGY_KEYS if given.get(k)}
    words = [str(listing.get(k) or "").strip() for k in ("description", "detailed_description")]
    said = " | ".join([category, *kinds.values(), *words])
    if _OTHERWISE.search(said) or any(
            str(given.get(k) or "-").strip().lower() not in ("-", "no") for k in _SWITCHER_KEYS):
        return None
    signs = [*([f'its category is "{category}"'] if _CATEGORY.search(category) else []),
             *(f'its {k} is "{v}"' for k, v in kinds.items() if _TOPOLOGY.fullmatch(v)),
             *(f'its description is "{w}"' for w in words if _BEGINS.match(w))]
    return LinearSign(signs[0], bool(_EXTERNAL.search(said))) if signs else None


def linear_warnings(part_class: str, entries: list[dict]) -> list[str]:
    """Name each candidate of a switching class that is a linear regulator."""
    found = [(str(e["candidate"].get("mpn") or "?"), sign) for e in entries
             if (sign := linear_sign(part_class, e["listing"]))]
    return [f"{mpn} is no switching regulator but {sign.remark}. " + (
        "Its loss is mostly its external pass transistor's and is not computed" if sign.external
        else "It turns (VIN - VOUT) x load into heat, and a loss computed for it is that one")
        for mpn, sign in found]


__all__ = ["LinearSign", "linear_sign", "linear_warnings"]
