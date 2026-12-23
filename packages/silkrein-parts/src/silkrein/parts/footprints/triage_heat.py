"""#594 — the one warning that a triage chose without a junction temperature.

An LDO that would reach 180 °C meets every electrical limit, so without a ``board``, an
ambient and a limit it can come out first with ``selection_ok: true``. :func:`heat_warnings`
says once per call that nothing held the parts to a temperature, which part loses the most
as far as its figures tell, and what to give. It changes no verdict and no order.

**A temperature plays its part**, and nothing is said, when a constraint is on
``junction_temperature`` or ``junction_margin`` (one that cannot be computed is *marginal*
and says why), or when the parts are ranked on one that a board makes known. A limit on
``power_loss`` is none: half a watt is harmless on one board and too much on another.

**It is not said where it would only be noise**, as a warning on every call is not read:

* no ``operating_point``: a plain search says nowhere that current flows, and the guide's
  first step is to state one;
* no load current, neither stated nor asked for as ``output_current``;
* a part that loses less than :data:`NEGLIGIBLE_W`. What an estimate leaves out is taken
  to be at most the power the converter delivers. An op-amp, a comparator or a reference
  counts only for a loss its figures show, since few of them heat up at all.
"""
from __future__ import annotations

from collections.abc import Collection
from typing import NamedTuple

from silkrein.parts.footprints.triage_directions import JUNCTION_FIELDS
from silkrein.parts.footprints.triage_loss import CURVE_CLASSES, LOSS_CLASSES, _corner
from silkrein.parts.footprints.triage_model import PartRequirement
from silkrein.parts.footprints.triage_thermal import ThermalCheck, Verdict, _channels, _names

#: Below this no temperature is worth asking for: 40 K even in the smallest packages, at
#: some 400 K/W.
NEGLIGIBLE_W = 0.1
_SMALL_SIGNAL = frozenset({"opamp", "comparator", "voltage_reference"})


class _Part(NamedTuple):
    mpn: str
    verdict: Verdict
    channels: int

    @property
    def watts(self) -> float | None:
        """What it loses, ``None`` where the figures do not say."""
        loss = self.verdict.loss
        return None if loss is None or loss.unknown else loss.at(self.verdict.at_c)[1]


def _heats_up(part: _Part, req: PartRequirement) -> bool:
    """May the part lose enough for its temperature to matter?"""
    v, kind = part.verdict, req.part_class
    if v.cannot:                        # it does not do the conversion at all
        return False
    if v.loss is None:
        return kind not in _SMALL_SIGNAL
    known = v.loss.at(v.at_c)[1] * (part.channels if v.loss.load else 1)
    if known >= NEGLIGIBLE_W:
        return True
    if kind in _SMALL_SIGNAL:
        return False
    if kind in CURVE_CLASSES:
        return (v.loss.unknown or v.loss.method == "estimate") \
            and abs(v.loss.vout) * v.loss.load >= NEGLIGIBLE_W
    return v.loss.unknown or (kind == "mosfet" and "frequency" in req.point())


def _judged(req: PartRequirement, check: ThermalCheck, asked: Collection[str]) -> bool:
    """Does a junction temperature play its part in the choice?"""
    return any(c.field in JUNCTION_FIELDS for c in req.constraints) or (
        check.model is not None and not JUNCTION_FIELDS.isdisjoint(asked))


def _hottest(parts: list[_Part]) -> str | None:
    """The part that comes out hottest on the board that was given."""
    runaway = [p.mpn for p in parts if p.verdict.junction.runaway]
    if runaway:
        return f"{', '.join(runaway)} has no temperature at which loss and cooling balance"
    known = [p for p in parts if p.verdict.junction.nominal is not None]
    if not known:
        return None
    top = max(known, key=lambda p: p.verdict.junction.nominal)
    return f"{top.mpn} would reach about {top.verdict.junction.nominal:.0f} °C" + (
        "" if len(parts) == 1 else ", the hottest" if len(known) == len(parts)
        else ", the hottest of those that can be computed")


def _loses_most(parts: list[_Part], part_class: str) -> str | None:
    """The part that loses the most, as far as its figures say, or what they lack."""
    known = [p for p in parts if p.watts is not None]
    if not known:
        return next((p.verdict.unknown[0] for p in parts if p.verdict.loss is None), None)
    top = max(known, key=lambda p: p.watts)
    loss = top.verdict.loss
    how = ", estimated from RDS(on)" if loss.method == "estimate" else (
        " in conduction alone" if part_class == "mosfet" else "")
    each = f", in one of its {top.channels} channels" if top.channels > 1 and loss.load else ""
    most = "" if len(parts) == 1 else (
        ", the most of them" if len(known) == len(parts)
        else ", the most of those whose loss can be computed")
    return f"{top.mpn} loses about {top.watts:.2g} W at {_corner(loss)}{how}{each}{most}"


def _to_give(req: PartRequirement, check: ThermalCheck, survivors: list[dict]) -> str:
    unsaid = any(check.chips.keys().isdisjoint(_names(e["listing"])) for e in survivors)
    out = [*(["a board"] if req.board is None else []),
           *(["operating_point.ambient"] if check.ambient_c is None else []),
           "a constraint on junction_temperature or junction_margin",
           *(["part_thermal (each part's exposed pad and θJC)"] if unsaid else [])]
    return out[0] if len(out) == 1 else f"{', '.join(out[:-1])} and {out[-1]}"


def heat_warnings(req: PartRequirement, check: ThermalCheck | None, tables: list,
                  survivors: list[dict], asked: Collection[str]) -> list[str]:
    """The warning that no junction temperature had a say, or nothing."""
    if req.part_class not in LOSS_CLASSES or req.operating_point is None:
        return []
    if req.part_class not in _SMALL_SIGNAL and "load" not in req.point():
        return []
    check = check or ThermalCheck(req, tables, {}, None)
    if _judged(req, check, asked):
        return []
    parts = [_Part(str(e["candidate"].get("mpn") or "?"), check.verdict(e["listing"]),
                   _channels(e["listing"], e["fields"])) for e in survivors]
    parts = [p for p in parts if not p.verdict.cannot]
    if not any(_heats_up(p, req) for p in parts):
        return []
    hottest = _hottest(parts)
    head = ("junction temperatures were computed, but nothing limits them" if hottest
            else "no junction temperature was looked at")
    figure = hottest or _loses_most(parts, req.part_class)
    return [f"{head}: a part that overheats is not marked down"
            + (f"; {figure}" if figure else "") + f". Give {_to_give(req, check, survivors)}"]


__all__ = ["NEGLIGIBLE_W", "heat_warnings"]
