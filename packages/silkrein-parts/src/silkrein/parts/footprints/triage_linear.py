"""#725 — a linear regulator among switching ones, by what its own listing says.

A listing says so in its category, in a parameter that names the topology, or in how its
description begins. Those are free text, and "linear" stands in many that mean something
else: the maker Linear Technology, a converter "with integrated LDO", a module that
"replaces linear regulators". So only a category or a parameter that names the regulator
itself counts, and a description only where that is the first thing it says, as in
DigiKey's "IC REG LINEAR 3.3V 3A". Where any part of the listing speaks of switching nothing
is said at all. A dropout voltage alone is no sign: a buck converter has one too. Where a
part lists one and nothing that only a switching part has, the user is asked (#753).

A linear controller drives a pass transistor outside, which has the loss (#754).
"""
from __future__ import annotations

import re
from typing import Any, NamedTuple

from silkrein.parts.footprints.triage_loss import CURVE_CLASSES
from silkrein.parts.footprints.triage_model import PartRequirement
from silkrein.parts.footprints.triage_units import Quantity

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
_WITHOUT = re.compile(r"\b(?:no|not|without|eliminat\w+|replac\w+)\b[^.;|]*?\bexternal\b[^.;|]*",
                      re.IGNORECASE)
#: "Linear Regulator Controllers", "IC REG CTRLR 1OUT", "external PNP pass transistor", but
#: not "for microcontrollers"
_EXTERNAL = re.compile(
    r"\b(?:regulators?|LDO\)?|linear|REG)(?:\s+(?:voltage|linear|LDO|regulators?))*"
    r"\s+(?:controllers?|ctrlr)\b"
    r"|\bexternal\s+(?:[\w-]+\s+){0,2}(?:pass|fet|mosfet|transistor)\b", re.IGNORECASE)
_TOPOLOGY_KEYS = ("Topology", "Regulator Topology", "Regulator Type", "Function", "Type")
_SWITCHER_KEYS = ("Frequency - Switching", "Synchronous Rectifier")
_SWITCHES = re.compile(r"frequency|synchronous|switch|duty|inductor|\brds|on[\s-]?resistance",
                       re.IGNORECASE)
_DROPOUT = re.compile(r"drop[\s-]?out", re.IGNORECASE)
_FET_FIELDS = ("switching_frequency", "high_side_rds_on", "low_side_rds_on")


class LinearSign(NamedTuple):
    """What says that a part is a linear regulator."""

    text: str
    external: bool          # it drives a pass transistor, which has the loss

    @property
    def remark(self) -> str:
        return f"a linear regulator: {self.text}"


def _texts(listing: dict) -> list[str]:
    """What a listing says of its kind: category, topology parameters, descriptions."""
    given = listing.get("parameters") or {}
    return [str(listing.get("category") or ""),
            *(str(given[k]).strip() for k in _TOPOLOGY_KEYS if given.get(k)),
            *(str(listing.get(k) or "").strip() for k in ("description", "detailed_description"))]


def _stated(value: Any) -> bool:
    return str(value or "-").strip().lower() not in ("-", "no")


def external_pass(listing: dict) -> bool:
    """Does the listing say that the pass transistor is outside the part (#754)?"""
    return any(_EXTERNAL.search(_WITHOUT.sub(" ", text)) for text in _texts(listing))


def linear_sign(part_class: str, listing: dict) -> LinearSign | None:
    """What says that a candidate of a switching class is a linear regulator, or ``None``
    where nothing says so for certain."""
    if part_class not in CURVE_CLASSES:
        return None
    given = listing.get("parameters") or {}
    category = str(listing.get("category") or "")
    kinds = {k: str(given[k]).strip() for k in _TOPOLOGY_KEYS if given.get(k)}
    words = _texts(listing)[-2:]
    if _OTHERWISE.search(" | ".join(_texts(listing))) or any(
            _stated(given.get(k)) for k in _SWITCHER_KEYS):
        return None
    signs = [*([f'its category is "{category}"'] if _CATEGORY.search(category) else []),
             *(f'its {k} is "{v}"' for k, v in kinds.items() if _TOPOLOGY.fullmatch(v)),
             *(f'its description is "{w}"' for w in words if _BEGINS.match(w))]
    return LinearSign(signs[0], external_pass(listing)) if signs else None


def _maybe_linear(part_class: str, entry: dict) -> str | None:
    """The dropout voltage of a candidate of a switching class about which nothing says that
    it switches, though nothing says either that it is linear (#753)."""
    listing, fields = entry["listing"], entry.get("fields") or {}
    given = {k: v for k, v in (listing.get("parameters") or {}).items() if _stated(v)}
    drop = next((f"{k}: {v}" for k, v in given.items() if _DROPOUT.search(k)), None)
    if part_class not in CURVE_CLASSES or drop is None or linear_sign(part_class, listing) \
            or _OTHERWISE.search(" | ".join(_texts(listing))) \
            or any(_SWITCHES.search(k) for k in given) \
            or any(fields.get(k) is not None for k in _FET_FIELDS):
        return None
    return drop


def _as_linear(req: PartRequirement, fields: dict) -> str:
    """What such a part would lose if it were linear, at the worst of the project's point."""
    point, own = req.point(), fields.get("output_voltage")
    supply, load, out = (point.get(k) for k in ("supply", "load", "output voltage"))
    low = own.value if isinstance(own, Quantity) else out.span[0] if out else None
    if supply is None or load is None or low is None or not 0 < low < supply.span[1]:
        return ""
    watts = (supply.span[1] - low) * load.span[1]
    return (f" It would then turn {watts:.3g} W into heat, at {supply.span[1]:g} V to {low:g} V "
            f"and {load.span[1]:g} A.")


def linear_warnings(req: PartRequirement, entries: list[dict]) -> list[str]:
    """Name each candidate of a switching class that is a linear regulator, and each that
    may be one."""
    part_class = req.part_class
    asked = [f"{e['candidate'].get('mpn') or '?'} may be a linear regulator: it lists a dropout "
             f"voltage ({drop}) and nothing that says it switches."
             f"{_as_linear(req, e.get('fields') or {})} Look at its datasheet"
             for e in entries if (drop := _maybe_linear(part_class, e))]
    found = [(str(e["candidate"].get("mpn") or "?"), sign) for e in entries
             if (sign := linear_sign(part_class, e["listing"]))]
    return [f"{mpn} is no switching regulator but {sign.remark}. " + (
        "Its loss is mostly its external pass transistor's and is not computed" if sign.external
        else "It turns (VIN - VOUT) x load into heat, and a loss computed for it is that one")
        for mpn, sign in found] + asked


__all__ = ["LinearSign", "external_pass", "linear_sign", "linear_warnings"]
