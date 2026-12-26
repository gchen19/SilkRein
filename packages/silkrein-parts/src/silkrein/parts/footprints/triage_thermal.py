"""#594 — loss and junction temperature of each candidate, as fields of ``triage_parts``.

Three fields can be constrained, ranked on and weighted for the classes of
:data:`~.triage_loss.LOSS_CLASSES`; no distributor and no table gives them, they are
computed at the spec's ``operating_point`` and ``board``:

* ``power_loss`` (W, ``<=``): what the part itself turns into heat, at the worst input and
  load of the project and at the temperature it reaches there.
* ``junction_temperature`` (°C, ``<=``): on this board, at the hot end of the ambient.
* ``junction_margin`` (K, ``>=``): what is left up to the part's own limit.

The part's own limit is ``part_thermal``'s ``junction_max``, else an operating temperature
that a datasheet table or a listing marks as the junction's (TJ). An ambient rating is no
junction limit, and without a limit the margin is unknown.

This module reads each candidate's figures at the worst of what is published, runs the
model (:mod:`.triage_loss`, :mod:`.triage_junction`), judges the constraints on it and
writes the ``thermal`` block of the result.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from silkrein.core.pin_limits import match_notes, match_table, normalize_mpn
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.footprints.triage_attributes import channel_counts, field_readings
from silkrein.parts.footprints.triage_board import BoardSolver, PartThermal, read_part_thermal
from silkrein.parts.footprints.triage_checks import Check, qualifier_conditions
from silkrein.parts.footprints.triage_conditions import (
    Asked,
    for_class,
    gaps,
    read_conditions,
)
from silkrein.parts.footprints.triage_curves import (
    Refused,
    load_curve_tables,
    usable_curves,
)
from silkrein.parts.footprints.triage_datasheet import (
    _JUNCTION,
    _far,
    evaluate_with_tables,
    listed_as_typical,
)
from silkrein.parts.footprints.triage_directions import COMPUTED_FIELDS, JUNCTION_FIELDS
from silkrein.parts.footprints.triage_evidence import PART_OF_LOSS
from silkrein.parts.footprints.triage_junction import (
    RUNAWAY_C,
    SOLDER_MELTS_C,
    BoardModel,
    Junction,
    Path,
    heat_path,
    highest_ambient,
    solve,
    upright_path,
)
from silkrein.parts.footprints.triage_linear import LinearSign, external_pass, linear_sign
from silkrein.parts.footprints.triage_loss import (
    CURVE_CLASSES,
    LOSS_CLASSES,
    LOSS_INPUTS,
    CannotWork,
    Case,
    Lack,
    Loss,
    Value,
    _corner,
    full_load,
    light_load,
    missing_point,
)
from silkrein.parts.footprints.triage_model import (
    Constraint,
    PartRequirement,
    _to_canonical,
)
from silkrein.parts.footprints.triage_packages import (
    normalize_package,
    package_size,
    stands_upright,
    tab_package_area,
)
from silkrein.parts.footprints.triage_ties import TIE_RULE, group_ties, tied_pairs
from silkrein.parts.footprints.triage_units import Quantity, _le, tidy

_NO_SOLVER = ("no board solver was passed to triage_parts (the MCP tool passes one, "
              "silkrein.authoring.authoring.part_thermal)")
_LOAD_FROM = ("the load is the output_current the spec asks for, as it states no "
              "operating_point.load_current")
_THETA_JA = ("the datasheet's θJA, measured on a JEDEC board: not this board's resistance, "
             "and not used here")


# =============================================================================
# Reading what the loss is made of
# =============================================================================

def _loss_request(req: PartRequirement) -> PartRequirement:
    """A requirement whose fields are read at their worst: the guaranteed maximum of what a
    part loses, the minimum of an efficiency. No value is held to the ambient: the model
    follows the temperature itself."""
    ask = [c for c in req.constraints if c.field == "output_current"]
    for name in (*LOSS_INPUTS, "efficiency_pct"):
        if name != "switching_frequency":
            unit = EC.QUANTITIES[name][0]
            ask.append(Constraint(name, "<=", 1e12, unit) if name != "efficiency_pct"
                       else Constraint(name, ">=", 0, unit))
    point = req.operating_point
    if point is not None:
        point = replace(point, asked={k: replace(v, followed=k == "ambient")
                                      for k, v in point.asked.items()})
    return replace(req, constraints=ask, availability=None, package_ceiling=None,
                   operating_point=point)


def _held_to(src: dict, part_class: str) -> tuple[float | None, float | None]:
    """The lowest and the highest temperature a value is given for, ``None`` when it does
    not say."""
    if src["source"] == "distributor":
        given = qualifier_conditions(part_class, src.get("conditions"))
    else:
        row = src["bounds"][0]
        given = for_class(read_conditions(row["conditions"], row.get("measured_at")),
                          part_class)
    return given.spans.get("temperature") or (None, None)


def _values(part_class: str, fields: dict, sources: dict,
            point: dict[str, Asked]) -> dict[str, Value]:
    typical, out = listed_as_typical(part_class), {}
    for name in (*LOSS_INPUTS, "efficiency_pct"):
        v, src = fields.get(name), sources.get(name)
        if not isinstance(v, Quantity) or v.unit != EC.QUANTITIES[name][0]:
            continue
        from_table = src["source"] == "datasheet"
        found = (_far(name, src["bounds"], point, part_class) if from_table else gaps(
            name, qualifier_conditions(part_class, src.get("conditions")), point))
        from_c, at_c = _held_to(src, part_class)
        basis = (src["bounds"][0] if from_table else src).get("basis") or ""
        if not basis.startswith("taken as"):        # one that was counted is no gap (#591)
            basis = ""
        out[name] = Value(
            amount=v.value, display=v.display(), at_c=at_c, from_c=from_c, gaps=found,
            guaranteed=(src["guaranteed"] if from_table else name not in typical), basis=basis,
            limit=from_table and src["bounds"][0]["bound"] != "typ")
    return out


def _outputs(req: PartRequirement, fields: dict) -> tuple[float, ...]:
    """The voltages the project has the part make: both ends of a range, as a boost loses
    most at the highest and a linear part at the lowest. A part that is said to be fixed
    makes its own, where that is in the range."""
    asked, made = req.point().get("output voltage"), fields.get("output_voltage")
    own = made.value if isinstance(made, Quantity) else None
    if asked is not None:
        if own is not None and fields.get("output_kind") == "fixed" \
                and _le(asked.span[0], own) and _le(own, asked.span[1]):
            return (own,)
        return (asked.nominal,) if asked.nominal is not None else tuple(sorted({*asked.span}))
    for con in req.constraints:
        q = _to_canonical(con.value, con.unit) if con.op == "==" else None
        if con.field == "output_voltage" and q is not None and q.unit == "V":
            return (q.value,)
    return () if own is None else (own,)


def _channels(listing: dict, fields: dict) -> int:
    """How many amplifiers, FETs or outputs the package holds, the most anybody says."""
    said = fields.get("number_of_channels")
    return max([1, *channel_counts(listing),
                *([int(said.value)] if isinstance(said, Quantity) else [])])


def _case(req: PartRequirement, listing: dict, fields: dict, sources: dict, chip: PartThermal,
          ambient: Asked | None) -> Case:
    point = req.point()
    if req.part_class in ("opamp", "comparator") and point.get("load", Asked((0, 0))).implied:
        point.pop("load", None)         # what it can drive is not what it drives
    return Case(req.part_class, point, _values(req.part_class, fields, sources, point),
                {**{k: fields.get(k) for k in ("fet_integrated", "synchronous",
                                               "reference_type")},
                 "linear": linear_sign(req.part_class, listing),
                 "external_pass": req.part_class == "ldo" and external_pass(listing)},
                _outputs(req, fields), _channels(listing, fields), chip=chip, ambient=ambient)


def _written(listing: dict) -> list[str]:
    """The listing's part numbers as written: the punctuation says what a suffix is."""
    return [str(listing[k]) for k in ("mpn", "manufacturer_part_number") if listing.get(k)]


def _names(listing: dict) -> list[str]:
    return [normalize_mpn(n) for n in _written(listing)]


def _limit(req: PartRequirement, listing: dict, fields: dict, sources: dict,
           chip: PartThermal) -> tuple[float | None, str]:
    """``(the part's own junction limit, where it is from)``."""
    if chip.junction_max is not None:
        return chip.junction_max, "part_thermal junction_max"
    span, src = fields.get("operating_temperature"), sources.get("operating_temperature", {})
    if src.get("source") == "datasheet" and isinstance(span, tuple) and all(
            _JUNCTION.search(" ".join(str(r.get(k) or "") for k in (
                "parameter", "symbol", "conditions"))) for r in src["bounds"]):
        return span[1].value, f"datasheet {src['mpn']}, operating junction temperature"
    tops = [x.value[1].value for x in field_readings(req.part_class, listing).get(
        "operating_temperature", []) if "TJ" in x.raw.upper() and isinstance(x.value, tuple)]
    if tops:
        return min(tops), "the listing's operating temperature, marked (TJ)"
    return None, ("no junction limit is published for it: an ambient rating is none (give "
                  "part_thermal junction_max)")


# =============================================================================
# One candidate
# =============================================================================

@dataclass
class Verdict:
    """All that was computed for one candidate."""

    loss: Loss | None = None
    light: Loss | None = None
    junction: Junction = field(default_factory=Junction)
    path: Path | None = None
    limit: float | None = None
    limit_from: str = ""
    ambient_c: float | None = None
    cannot: str | None = None                       # the conversion is impossible
    unknown: list[str] = field(default_factory=list)    # what no figure can be had without
    theta_ja: str | None = None
    linear: LinearSign | None = None                # a linear part in a switching class
    upright: bool = False                           # its tab is in the air, off the board
    notes: tuple[str, ...] = ()

    @property
    def at_c(self) -> float:
        """The temperature the loss is stated at: the junction's where it is known."""
        j = self.junction
        return next((t for t in (j.nominal, j.low, self.ambient_c) if t is not None), 25.0)

    @property
    def lacks(self) -> list[Lack]:
        """What leaves the loss without an upper end."""
        if self.loss is None:
            return []
        j = self.junction
        out = self.loss.lacks_at(j.high if j.high is not None else self.at_c)
        if j.nominal is None and not self.loss.unknown and any(
                t.drift or t.hot for t in self.loss.terms):
            out.append(Lack("the loss rises with the junction temperature, which is not "
                            "known"))
        return out

    @property
    def high_w(self) -> float | None:
        """The upper end of the loss, where it has one."""
        j = self.junction
        if self.lacks or (j.nominal is not None and j.high is None):
            return None
        return self.loss.at(self.at_c if j.high is None else j.high)[2]

    @property
    def margin(self) -> float | None:
        t = self.junction.nominal
        return None if t is None or self.limit is None else tidy(self.limit - t)


class ThermalCheck:
    """The thermal side of one ``triage_parts`` call. Each candidate is solved once, however
    many build quantities it is ranked for."""

    def __init__(self, req: PartRequirement, tables: list, part_thermal: dict,
                 solver: BoardSolver | None, curves: dict | None = None) -> None:
        self.tables, self.chips, self.solver = tables, part_thermal, solver
        self.curves = curves or {}
        self.curves_used: dict[str, dict] = {}
        self.curves_refused: dict[str, list[Refused]] = {}
        self.ask, self.req = _loss_request(req), req
        self._done: dict[int, tuple[Verdict, dict]] = {}
        ambient = req.point().get("ambient")
        self.ambient_c = None if ambient is None else ambient.span[1]
        self.model = (BoardModel(req.board, solver, self.ambient_c)
                      if req.board and solver and self.ambient_c is not None else None)

    def _chip(self, listing: dict) -> PartThermal:
        """What is known of the part, its digitised efficiency curves among it (#593)."""
        names = _names(listing)
        chip = next((self.chips[n][1] for n in names if n in self.chips), PartThermal())
        hit = match_table(_written(listing), self.curves)
        if hit is None or self.req.part_class not in CURVE_CLASSES:
            return chip
        found, refused = usable_curves(hit[0])
        mpn = str(listing.get("mpn") or "?")
        self.curves_refused[mpn] = refused
        self.curves_used[mpn] = {
            "used": [c.label for c in found],
            "not_used": [f"{r.name}: {r.why}" for r in refused],
            "unreviewed": [c.label for c in found if not c.reviewed]}
        return replace(chip, curves=(*chip.curves, *found))

    def verdict(self, listing: dict) -> Verdict:
        """All that can be computed for one listing."""
        fields, sources, _ = evaluate_with_tables(self.ask, listing, self.tables)
        chip = self._chip(listing)
        out = Verdict(ambient_c=self.ambient_c)
        out.limit, out.limit_from = _limit(self.ask, listing, fields, sources, chip)
        ja = fields.get("theta_ja")
        out.theta_ja = ja.display() if isinstance(ja, Quantity) else None
        case = _case(self.ask, listing, fields, sources, chip, self.req.point().get("ambient"))
        out.linear = case.flags["linear"]
        out.notes = (*([out.linear.remark] if out.linear else []),
                     *([_LOAD_FROM] if "load" in case.point and case.point["load"].implied
                       else []))
        missing = missing_point(case)
        if missing:
            out.unknown.append(f"the loss needs {', '.join(missing)}")
        else:
            try:
                start = 25.0 if self.ambient_c is None else self.ambient_c
                out.loss, out.light = full_load(case, start), light_load(case, start)
            except CannotWork as e:
                out.cannot = str(e)
        out.unknown += self._no_board()
        if out.loss is None or self.model is None:
            return out
        raw = fields.get("package_raw") or fields.get("package")
        name = stands_upright(raw)
        if name and chip.pad_mm is None:
            out.upright = True
            out.path = upright_path(name, chip, self.model.solver.band_pct)
            out.junction = solve(out.loss, out.path, self.ambient_c)
            return out
        size = package_size(raw)
        known = size.area if size.source in ("string", "table") else \
            tab_package_area(raw)
        out.path = heat_path(self.model, chip, known, normalize_package(raw))
        out.junction = solve(out.loss, out.path, self.ambient_c)
        return out

    def _no_board(self) -> list[str]:
        """Why no junction temperature can be computed for any part."""
        return [text for bad, text in (
            (self.req.board is None, "the junction temperature needs the spec's board"),
            (self.ambient_c is None, "the junction temperature needs operating_point.ambient"),
            (self.solver is None, _NO_SOLVER)) if bad]

    def judge(self, index: int, entry: dict) -> None:
        """Add the computed fields to one entry, and judge the constraints on them."""
        if index not in self._done:
            verdict = self.verdict(entry["listing"])
            self._done[index] = verdict, _report(verdict, self.model)
        verdict, report = self._done[index]
        shown = verdict.loss is not None and not verdict.lacks
        why = [x.text for x in verdict.lacks]
        partial = verdict.loss is not None and verdict.loss.partial
        entry["thermal"] = report
        for name, value in _computed(verdict).items():
            entry["fields"][name] = value
            entry["field_sources"][name] = {
                "source": "computed", "method": verdict.loss.method,
                "operating_point": {"shown": shown, **({"why": why} if why else {}),
                                    **({"optimistic": [PART_OF_LOSS]} if partial else {})}}
        for con, chk in zip(self.req.constraints, entry["evaluation"].checks, strict=False):
            if con.field in COMPUTED_FIELDS:
                _judge(con, chk, verdict)
        entry["evaluation"].rejudge()

    def summary(self, survivors: list[dict], asked: Iterable[str]) -> dict:
        """The result's own ``thermal`` block: the model, its band and who ties."""
        fields = sorted(JUNCTION_FIELDS.intersection(asked)) or ["junction_temperature"]
        return {
            "model": {"band_pct": self.solver.band_pct if self.solver else None,
                      "ambient_c": self.ambient_c,
                      "assumed": list(self.req.board.assumed) if self.req.board else []},
            "ties": {f: tied_pairs(survivors, f) for f in fields},
            "tie_rule": TIE_RULE,
            **({"curves": dict(sorted(self.curves_used.items()))} if self.curves_used else {})}


def _computed(v: Verdict) -> dict[str, Quantity]:
    out = {}
    if v.loss is not None and not v.loss.unknown and not v.junction.runaway:
        out["power_loss"] = Quantity(tidy(v.loss.at(v.at_c)[1]), "W")
    if v.junction.nominal is not None:
        out["junction_temperature"] = Quantity(tidy(v.junction.nominal), "degC")
        if v.margin is not None:
            out["junction_margin"] = Quantity(v.margin, "degC")
    return out


# =============================================================================
# The checks
# =============================================================================

def _why_open(v: Verdict, *, junction: bool) -> list[str]:
    """What keeps a figure from being shown."""
    return [*(v.unknown if junction or v.loss is None else []),
            *(v.junction.why if junction else []), *(x.text for x in v.lacks),
            *(v.loss.larger if v.loss else ())]


def _corner_text(v: Verdict) -> str:
    """How the loss was found and where, and that the part is no switching one."""
    return f"{v.loss.method} at {_corner(v.loss)}" + (f", as {v.linear.remark}" if v.linear else "")


def _loss_text(v: Verdict) -> str:
    """What the part loses, for a temperature that cannot be given (#725)."""
    if v.loss is None or v.loss.unknown:
        return ""
    low, nominal, _ = v.loss.at(v.at_c)
    least = f"; at least {low:.3g} W of it is certain" if low < nominal * 0.999 else ""
    return f"it loses {nominal:.3g} W ({_corner_text(v)}{least})"


def _set(chk: Check, status: str, note: str, actual: str | None, *,
         elsewhere: bool = False) -> None:
    chk.status, chk.note, chk.actual, chk.elsewhere = status, note, actual, elsewhere


def _judge(con: Constraint, chk: Check, v: Verdict) -> None:
    """Judge one constraint on a computed field: it passes on the upper end of the figure
    and fails on the lower one."""
    if v.cannot:
        _set(chk, "fails", v.cannot, None)
    elif v.junction.runaway:
        _set(chk, "fails", f"thermal runaway: loss and cooling do not balance below "
             f"{RUNAWAY_C:g} °C, so there is no temperature to give"
             + (f"; at the ambient {text}" if (text := _loss_text(v)) else ""), None)
    elif con.field == "power_loss":
        _judge_loss(con, chk, v)
    else:
        _judge_junction(con, chk, v)


def _judge_loss(con: Constraint, chk: Check, v: Verdict) -> None:
    limit = _to_canonical(con.value, con.unit).value
    why = [*_why_open(v, junction=False), *(v.junction.why if not v.lacks else [])]
    if v.loss is None:
        _set(chk, "marginal", "; ".join(["the loss is not known", *why]), None)
        return
    j = v.junction
    low = v.loss.at(j.low if j.low is not None else v.at_c)[0]
    high = v.high_w
    nominal = v.loss.at(v.at_c)[1]
    actual = f"at least {low:.3g} W" if v.loss.unknown else f"{nominal:.3g} W"
    how = _corner_text(v)
    if low > limit * (1 + abs(con.tolerance)):
        _set(chk, "fails", f"{how}: at least {low:.3g} W", actual)
    elif high is not None and high <= limit:
        _set(chk, "meets", "; ".join(t for t in (how, v.loss.omits) if t), actual)
    else:
        near = not v.loss.unknown and nominal <= limit
        _set(chk, "marginal", "; ".join([how, *(why or [
            f"between {low:.3g} and {high:.3g} W" if high is not None else ""])]), actual,
            elsewhere=bool(near and v.lacks and all(x.elsewhere for x in v.lacks)))


def _band_text(j: Junction) -> str:
    if j.nominal is None:
        return "" if j.low is None else f"at least {j.low:.0f} °C"
    high = "no known upper end" if j.high is None else f"{j.high:.0f} °C"
    return f"{j.nominal:.0f} °C, from {j.low:.0f} °C to {high} with the board model's band"


def _heat_sink(v: Verdict, limit: float | None) -> list[str]:
    """What a heat sink has to do for a part whose tab stands in the air (#755)."""
    if not v.upright or limit is None or v.loss.unknown or v.ambient_c >= limit:
        return []
    watts = v.loss.at(v.at_c)[1]
    text = (f"to stay at {limit:g} °C it needs at most "
            f"{(limit - v.ambient_c) / (watts or 1.0):.3g} K/W from junction to air, heat sink "
            f"included, for {watts:.3g} W")
    return [text] if watts else []


def _judge_junction(con: Constraint, chk: Check, v: Verdict) -> None:
    j, asked = v.junction, _to_canonical(con.value, con.unit).value
    margin = con.field == "junction_margin"
    limit, need = asked, ""
    if margin:
        limit = None if v.limit is None else v.limit - asked
        need = f"its limit is {v.limit:g} °C ({v.limit_from})" if limit is not None \
            else v.limit_from
    shown = v.margin if margin else j.nominal
    unit = "K" if margin else "°C"
    actual = None if shown is None else f"{shown:.1f} {unit}"
    temps = _band_text(j)
    lost = _loss_text(v) if j.nominal is None else ""
    if j.low is not None and j.low > min(
            SOLDER_MELTS_C, math.inf if limit is None else limit):
        past = "" if limit is not None and j.low > limit else \
            f"above the {SOLDER_MELTS_C:g} °C at which solder melts"
        if j.nominal is None and not v.upright:
            temps += " by the best way through this board, without a heat sink"
        _set(chk, "fails", "; ".join(t for t in (temps, past, lost, need) if t), actual)
        return
    if limit is not None and j.high is not None and j.high <= limit:
        left_out = v.loss.omits if v.loss is not None else ""
        _set(chk, "meets", "; ".join(t for t in (temps, need, left_out) if t), actual)
        return
    why = [*_why_open(v, junction=True), *_heat_sink(v, limit)]
    inside = shown is not None and limit is not None and j.high is not None
    if inside:
        why = [f"the limit is within the board model's band: {temps}", *v.loss.larger]
        temps = ""
    # it passes at the upper end of the band too, but for a value given elsewhere
    near = (not why or all(x.elsewhere for x in v.lacks)) and v.lacks and limit is not None \
        and j.nominal is not None and not v.junction.why and not v.unknown \
        and v.ambient_c + (j.nominal - v.ambient_c) * (1 + v.path.band) <= limit
    _set(chk, "marginal", "; ".join(t for t in (temps, lost, need, *why) if t), actual,
         elsewhere=bool(near))


# =============================================================================
# The report
# =============================================================================

def _loss_dict(loss: Loss, t_c: float) -> dict:
    low, nominal, high = loss.at(t_c)
    return {"input_v": loss.vin, "output_v": loss.vout, "load_a": loss.load,
            "at_c": round(t_c, 1), "method": loss.method,
            "watts": None if loss.unknown else round(nominal, 6),
            "low_w": round(low, 6), "high_w": None if high is None else round(high, 6),
            "terms": {t.name: round(t.at(t_c)[1], 6) for t in loss.terms},
            "lacks": [x.text for x in loss.lacks_at(t_c)], "notes": [*loss.notes, *loss.larger]}


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 1)


def _report(v: Verdict, model: BoardModel | None) -> dict:
    j, out = v.junction, {}
    out["loss"] = _loss_dict(v.loss, v.at_c) if v.loss and not j.runaway else None
    # at light load the part is cool: its loss is stated at the ambient
    out["light_load_loss"] = _loss_dict(
        v.light, 25.0 if v.ambient_c is None else v.ambient_c) if v.light else None
    watts = v.loss.at(v.at_c)[1] if v.loss else 0.0
    path = v.path if v.path and v.path.nominal and not j.runaway else None
    out["theta_junction_to_air_k_w"] = round(path.nominal(watts), 2) if path else None
    out["junction_c"] = {"nominal": _round(j.nominal), "low": _round(j.low),
                         "high": _round(j.high)}
    out["runaway"] = j.runaway
    out["junction_limit_c"], out["junction_limit_from"] = v.limit, v.limit_from
    out["margin_k"] = _round(v.margin)
    out["highest_ambient_c"] = highest_ambient(v.loss, v.path, v.limit) \
        if path and v.limit is not None else None
    rise = 0.0 if j.nominal is None else j.nominal - v.ambient_c
    out["half_band_k"] = round(rise * model.solver.band_pct / 100, 3) if model else 0.0
    out["unknown"] = [*([v.cannot] if v.cannot else []), *v.unknown, *j.why]
    out["notes"] = [*v.notes, *(v.path.notes if v.path else ())]
    if v.theta_ja:
        out["reference_only"] = {"theta_ja": v.theta_ja, "note": _THETA_JA}
    return out


# =============================================================================
# The entry points of triage_parts
# =============================================================================

def thermal_check(req: PartRequirement, tables: list, asked: list[str], part_thermal: object,
                  solver: BoardSolver | None, curves: object = None,
                  candidates: Iterable[dict] = (),
                  ) -> tuple[ThermalCheck | None, list[str]]:
    """``(the check for one spec, problems with its curve files and whose curves no
    candidate is confirmed to have)``; no check when nothing
    asks for it. Raises ``ValueError`` for a faulty ``part_thermal``."""
    chips = read_part_thermal(part_thermal)
    tabled, problems = ({}, []) if curves is None else load_curve_tables(curves)
    problems = [*problems, *match_notes({str(c.get("mpn") or "?"): _written(c)
                                         for c in candidates}, tabled.values(),
                                        what="curve file", part="candidate")]
    if req.part_class not in LOSS_CLASSES or not (
            req.board or chips or (tabled and req.part_class in CURVE_CLASSES)
            or COMPUTED_FIELDS.keys() & set(asked)):
        return None, problems
    return ThermalCheck(req, tables, chips, solver, tabled), problems


def thermal_extras(check: ThermalCheck | None, req: PartRequirement, survivors: list[dict],
                   asked: list[str], candidates: list[dict]) -> tuple[dict, list[str]]:
    """``(result keys, warnings)`` for the whole triage."""
    if check is None:
        return {}, ([f"board is not used: the {req.part_class} class has no loss model"]
                    if req.board else [])
    have = {n for c in candidates for n in _names(c)}
    stray = [name for key, (name, _) in sorted(check.chips.items()) if key not in have]
    warnings = [f"part_thermal names {', '.join(stray)}, which is no candidate's MPN"] \
        if stray else []
    return {"thermal": check.summary(survivors, asked)}, [
        *warnings, *_unswitched(check, req, survivors), *_curve_warnings(check)]


def _unswitched(check: ThermalCheck, req: PartRequirement, survivors: list[dict]) -> list[str]:
    """Name the MOSFETs whose computed figures leave out the switching loss that the stated
    frequency brings (#818): the largest die then looks the coolest."""
    if req.part_class != "mosfet":
        return []
    without = [str(e["listing"].get("mpn") or "?") for e in survivors
               if (loss := check.verdict(e["listing"]).loss) is not None and loss.partial]
    return [(f"power_loss and junction_temperature are of conduction alone for "
             f"{', '.join(without)}: the switching loss that the stated frequency brings needs "
             f"part_thermal.transition_time and operating_point.input_voltage. Without it a "
             f"larger and slower FET looks better than it is")] if without else []


def _not_used(refused: list[Refused]) -> list[str]:
    """One line for each reason, with the figures (#728); ``thermal.curves`` has each curve."""
    out = []
    for why in dict.fromkeys(r.why for r in refused):
        same = [r for r in refused if r.why == why]
        figures = "; ".join(dict.fromkeys(r.figure for r in same))
        out.append(f"efficiency curve not used: {same[0].name}: {why}" if len(same) == 1 else
                   f"{len(same)} efficiency curves not used (of each: {why}): {figures}")
    return out


def _curve_warnings(check: ThermalCheck) -> list[str]:
    """The efficiency curves a part has and no loss can come from, and the unreviewed ones."""
    return [f"{mpn}: {text}" for mpn, got in sorted(check.curves_used.items()) for text in (
        *_not_used(check.curves_refused[mpn]),
        *([f"efficiency curves read from a plot and not reviewed: {'; '.join(got['unreviewed'])}"]
          if got["unreviewed"] else []))]


__all__ = ["ThermalCheck", "Verdict", "group_ties", "thermal_check", "thermal_extras"]
