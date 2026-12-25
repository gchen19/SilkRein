"""#462 — datasheet electrical-characteristics values in ``triage_parts``.

A candidate with a ``kicad_mcp.electrical_characteristics/1`` table
(:mod:`silkrein.parts.extraction.electrical_characteristics`) has its fields
taken from that table instead of from the distributor's parametrics. This
module only chooses each field's VALUE and says where it came from; the
constraint checks and the ranking are the ones triage already runs.

The rules:

* **The operating point first (#590).** Where the spec states one, the rows given
  there are the only ones read, and of several sources the most trusted that has
  such a value: a distributor's 200 mV ``@ 300mA`` goes before a datasheet's 20 mV
  at 10 mA. Where no source has one, the rules below choose, and a pass is
  ``marginal`` with the reason ("given at 5 V, project is 1.8 V").
* **Datasheet over distributor.** Every quantity the table has can be constrained
  and ranked on (#591); one that is also a class field replaces the distributor's value.
  The field's source names the table, page, conditions and bound, and the distributor
  value it replaced.
* **A supply range holds where the part operates (#723).** One given at 25 °C alone has
  that from the heading of its table, as every row has. It is held to the part's operating
  temperature range instead, and is ``marginal`` when that is not known or too narrow. A
  row for a range of temperatures, or for another one, keeps its own.
* **Reviewed over unreviewed.** When several tables match a candidate, a
  field is taken from a reviewed table first. An unreviewed table (an LLM
  extraction nobody has read) is still used, as pin-limit tables are, and
  every value from it says ``reviewed: false``. Two tables of one MPN that are
  equally reviewed are read as one table, with a warning.
* **Whose table it is (#695).** A table is read for its own MPN, an alias, or a number that
  only adds an order code to one of these. Where what is added is not known to be one
  (``LMV321`` for an ``LMV321AIDBVR``), nothing is read from the table, and a pass on a
  quantity it states is ``marginal``: the table may be the one that says otherwise.
* **The bound a constraint needs.** ``>=`` reads the row's ``min``, ``<=`` its
  ``max``, ``range`` both (the worse check wins); ``==``, ``enum`` and an
  unconstrained field read ``typ``. Several rows for one quantity (25 °C and
  full temperature range) give the most conservative bound, compared in the
  field's own unit (900 nA against 5 µA), whatever order the table lists them.
* **A rating is its one figure.** An input limit of 5.5 V is printed under MAX and a
  breakdown voltage of 30 V under MIN; either is the limit a ``>=`` needs
  (:data:`_RATINGS`). So is a regulator's rated output current.
* **A supply current is the part's.** Rows given per channel are multiplied by the
  number of channels (:func:`_supply_rows`).
* **One constraint, one check.** Two constraints on a field (``>= 15 MHz`` and
  ``<= 50 MHz``) each read the bound they need and are judged on their own; the
  field's ranking value is the one the ranking's constraint reads.
* **A switch current limit is on the peak or on the valley current (#727).** A row says which
  in ``senses``. A constraint that asks for a kind reads the rows of that kind; where the
  table has none, the check is ``marginal`` whatever the value. One that asks for none is
  judged on each kind the table names, and is ``marginal`` when they give different verdicts.
* **A limit does not hide a worse typical.** When the guaranteed limit passes
  and a row without that bound (a typical of 1.5 MHz at 1.8 V) does not, the
  check is ``marginal`` and names both. Nor does a typical at the project's supply hide a
  guaranteed limit that fails and states no supply, or another one.
* **Rows that disagree decide nothing.** Typical values at several conditions
  (12 MHz at VS = 5 V, 1.5 MHz at 1.8 V), or several operating spans, are each
  judged. When some pass and some fail, and the spec does not say which
  condition applies, the check is ``marginal`` and names every row (#580). The
  value reported is the worst typical, or the overlap of the spans.
* **A ``typ`` is not a limit.** When a ``>=`` / ``<=`` / ``range`` constraint's
  bound is missing, the value used is the typical (or the other bound), and the
  note says that nothing is guaranteed. A pass on a typical counts where the
  distributor's figure for the field is a typical too, which passes as well
  (#590); otherwise (a dropout, listed as a maximum; a CMRR, not listed) and on
  the other bound it is ``marginal``. A ``fails`` stands. A ``range`` with one of
  its two limits missing still fails on the other: a guaranteed 1 MHz minimum is
  below 3..6 MHz whatever the typical.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from silkrein.core.pin_limits import match_notes
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.footprints.triage_attributes import (
    _FLAG_FALSE,
    _FLAG_TRUE,
    CLASS_ATTRIBUTE_MAPS,
    SAYS_PER_CHANNEL,
    channel_counts,
    counted_for,
    field_readings,
)
from silkrein.parts.footprints.triage_bias import hold_to_bias
from silkrein.parts.footprints.triage_checks import (
    _JUNCTION_NOTE,
    _STATUS_ORDER,
    CandidateEvaluation,
    Check,
    _check_constraint,
    _is_interval,
    _target,
    evaluate_candidate,
    for_candidate,
    hold_to_point,
    hold_to_sides,
    listing_sources,
    point_source,
    qualifier_conditions,
    settle_fields,
)
from silkrein.parts.footprints.triage_conditions import (
    SENSED,
    Asked,
    Gap,
    Given,
    _shown,
    at_point,
    elsewhere,
    for_class,
    gaps,
    read_conditions,
    says_load,
    sense_gap,
    silent,
    span_text,
)
from silkrein.parts.footprints.triage_directions import (
    MAGNITUDE_FIELDS,
    RAIL_FIELDS,
    SETTABLE_FIELDS,
    badness,
    better_direction,
    magnitude,
)
from silkrein.parts.footprints.triage_model import (
    Constraint,
    PartRequirement,
    _ranking_constraint,
)
from silkrein.parts.footprints.triage_stability import hold_to_gain
from silkrein.parts.footprints.triage_units import Quantity, _le, _same, tidy

__all__ = ["apply_datasheet_checks", "datasheet_fields", "evaluate_with_tables",
           "listed_as_typical", "load_tables", "table_notes"]

_LIMIT_OPS = {">=": ("min",), "<=": ("max",), "range": ("min", "max")}
# for each bound, which of two candidate values is the conservative one
_WORSE = {"min": min, "max": max}

#: Quantities whose one figure is the limit, in whichever column a datasheet prints it:
#: 5.5 V under MAX is the input voltage the part takes, 30 V under MIN the V(BR)DSS. In
#: the order to look; a figure under TYP is still a typical.
_RATINGS = {
    **dict.fromkeys(("input_voltage_max", "output_voltage_max", "gate_source_voltage_max",
                     # the lowest common mode, (V-) - 0.1 V, is under MIN
                     "input_headroom_low", "input_headroom_high"), ("max", "min", "typ")),
    # "stable at gains of 5 or more", whichever column holds the 5
    "min_stable_gain": ("max", "min", "typ"),
    **dict.fromkeys(("input_voltage_min", "drain_source_voltage", "isolation_voltage",
                     "saturation_current", "rms_current", "drain_current",
                     "drain_current_case"), ("min", "max", "typ"))}
#: Quantities no vendor gives a limit for.
_ONLY_TYPICAL = frozenset({"efficiency_pct", "theta_ja", "phase_margin",
                           "input_current_noise_density"})
#: Those a distributor lists by their typical value, or by a nominal one. Not a rated
#: output current, a tolerance or a DCR ("36mOhm Max"), whatever the parameter's name.
_TYPICAL_BY_NATURE = _ONLY_TYPICAL | {
    "gain_bandwidth_hz", "slew_rate_v_per_us", "input_noise_density_nv_sqrthz",
    "input_offset_voltage", "input_bias_current", "quiescent_current",
    "quiescent_current_per_channel", "hysteresis", "switching_frequency",
    "low_frequency_noise", "inductance", "saturation_current", "rms_current",
    "self_resonant_frequency", "on_resistance", "number_of_channels"}
_AMPLIFIERS = ("opamp", "comparator")
#: What a class's datasheets give a limit for, though other classes' do not.
_GUARANTEED = {"opamp": {"psrr_db"}, "comparator": {"psrr_db"}}
#: Conditions at another value of which a guaranteed limit still says something of the
#: project's: a supply, not a frequency or a temperature.
_NEAR_ENOUGH = frozenset({"supply", "output voltage"})

_TOTAL, _PER_CHANNEL = "quiescent_current", "quiescent_current_per_channel"
_CHANNELS = "number_of_channels"
_SUPPLY_RANGE, _OPERATES = "supply_voltage_v", "operating_temperature"
#: The temperature a datasheet's table is headed with, where its rows give no other.
_ROOM = (25.0, 25.0)

_JUNCTION = re.compile(r"\bT_?J\b|junction", re.IGNORECASE)

#: One bound read from one row: the value in the field's canonical unit, the
#: bound's name and the row.
_Reading = tuple[Quantity, str, dict]


def load_tables(source: Any) -> tuple[list[EC.ECTable], list[str]]:
    """``source`` is a directory or file path, an :class:`ECTable`, a parsed
    dict, or a list of those. Returns the usable tables and one line per
    problem (never raises)."""
    items = source if isinstance(source, (list, tuple)) else [source]
    tables: list[EC.ECTable] = []
    problems: list[str] = []
    for item in items:
        if isinstance(item, EC.ECTable):
            tables.append(item)
            problems.extend(item.skipped)
        elif isinstance(item, dict):
            try:
                tables.append(EC.table_from_dict(item))
                problems.extend(tables[-1].skipped)
            except EC.ECError as e:
                problems.extend(e.args[1])
        elif isinstance(item, (str, Path)):
            t, p = EC.load_ec_dir(item)
            tables.extend(t)
            problems.extend(p)
        else:
            problems.append(f"not a table, file or directory: {type(item).__name__}")
    return tables, problems


def table_notes(candidates: list[dict], tables: list[EC.ECTable]) -> list[str]:
    """A warning per candidate whose table is not confirmed to be its own, and one that
    names the tables no candidate matched."""
    return match_notes({str(c.get("mpn") or "?"): _names(c) for c in candidates}, tables,
                       what="datasheet table", part="candidate")


def _names(candidate: dict) -> list[str]:
    return [str(candidate[k]) for k in ("mpn", "manufacturer_part_number")
            if candidate.get(k)]


def _given(r: dict, part_class: str) -> Given:
    return for_class(read_conditions(r.get("conditions"), r.get("measured_at")), part_class)


def _supply_rows(table: EC.ECTable, quantity: str, counts: list[int],
                 part_class: str) -> list[dict]:
    """The rows of a supply current, for the whole part or one channel: 538 µA per
    amplifier is 1.08 mA of a dual (#591). ``basis`` says how it was counted, and
    ``channels_unknown`` that it could not be. An amplifier's row that names neither is
    taken as the whole part's, and says so; a regulator's is."""
    channels = counted_for(counts, total=quantity == _TOTAL)
    out = []
    for r in table.parameters:
        if r.get("quantity") not in (_TOTAL, _PER_CHANNEL):
            continue
        per = r["quantity"] == _PER_CHANNEL or bool(
            SAYS_PER_CHANNEL.search(f"{r['parameter']} {r.get('conditions') or ''}"))
        if channels == 1 or per == (quantity == _PER_CHANNEL):
            said = per or channels == 1 or part_class not in _AMPLIFIERS
            out.append(r if said else {
                **r, "basis": "taken as the whole part's, which the datasheet does not say"})
        elif channels is None:
            have = "a channel's" if per else "the whole part's"
            out.append({**r, "channels_unknown": True,
                        "basis": f"{have}, and how many channels the part has is not known"})
        else:
            scaled = {b: None if r.get(b) is None else
                      tidy(r[b] * channels if per else r[b] / channels)
                      for b in ("min", "typ", "max")}
            out.append({**r, **scaled, "basis": f"{channels} channels, "
                        + ("given for each" if per else "given for all")})
    return out


def _values(r: dict) -> dict[str, float]:
    """A row's bounds, in the unit triage compares them in."""
    return {b: q.value for b in ("min", "typ", "max") if r.get(b) is not None
            and (q := EC.row_quantity(r[b], r["unit"])) is not None}


def _sized(r: dict, quantity: str) -> dict:
    """A row with its bounds as sizes. A gate rated -5 to +20 V keeps the 20 V beside the
    5 V it is read as."""
    low, typ, high = (r.get(b) for b in ("min", "typ", "max"))
    out = {**r, **dict(zip(("min", "typ", "max"), magnitude(quantity, low, typ, high),
                           strict=True))}
    if quantity == "gate_source_voltage_max" and low is not None and high is not None \
            and low < 0 < high and not _same(-low, high):
        out["larger_side"] = max(-low, high)
    return out


def _rows_for(table: EC.ECTable, quantity: str, point: dict[str, Asked],
              part_class: str, counts: list[int]) -> tuple[list[dict], list[dict]]:
    """The table's rows for ``quantity`` that say most about the operating point, and the
    others."""
    rows = (_supply_rows(table, quantity, counts, part_class)
            if quantity in (_TOTAL, _PER_CHANNEL)
            else [r for r in table.parameters if r.get("quantity") == quantity])
    if quantity in MAGNITUDE_FIELDS:
        rows = [_sized(r, quantity) for r in rows]
    near = [r for kind in _by_sense(rows).values() for r in at_point(
        quantity, kind, point, lambda r: (_given(r, part_class), _values(r)))]
    return near, [r for r in rows if not any(r is x for x in near)]


def _headed(rows: list[dict], point: dict[str, Asked], operates: Any) -> list[dict]:
    """The rows of a supply range that are all given at 25 °C, held to the temperatures the
    part ``operates`` at (#723): ``holds_over`` says that these cover the project's,
    ``ambient_open`` why that is not shown."""
    asked = point.get("ambient")
    if asked is None or _shown(asked, _ROOM) or any(
            read_conditions(r.get("conditions"), r.get("measured_at")).spans.get(
                "temperature") != _ROOM for r in rows):
        return rows
    if not _is_interval(operates):
        said = {"ambient_open": "the part's operating temperature range, over which a supply "
                                "range holds, is not known: look it up and save it as "
                                "operating_temperature"}
    else:
        span = (operates[0].value, operates[1].value)
        said = {"holds_over" if _shown(asked, span) else "ambient_open":
                f"the part operates at {span_text(span, 'degC')}"}
    return [{**r, **said} for r in rows]


def _by_sense(rows: list[dict]) -> dict[str | None, list[dict]]:
    """``rows`` by the current their limit is on (#727): all under ``None`` for any other
    quantity."""
    out: dict[str | None, list[dict]] = {}
    for r in rows:
        out.setdefault(r.get("senses"), []).append(r)
    return out


def _other_sense(con: Constraint | None, rows: list[dict]) -> dict[str, Gap]:
    """Why the rows read do not have the kind of limit ``con`` asks for."""
    asked = con.senses if con else None
    said = {r.get("senses") for r in rows}
    return sense_gap(asked, said.pop() if len(said) == 1 else None)


def _far(quantity: str, rows: list[dict], point: dict[str, Asked],
         part_class: str) -> dict[str, Gap]:
    """Why the rows read are not at the operating point, the worst of them for each
    condition."""
    out: dict[str, Gap] = {}
    for r in rows:
        found = gaps(quantity, _given(r, part_class), point)
        if r.get("holds_over"):
            found.pop("ambient", None)
        elif r.get("ambient_open") and "ambient" in found:
            gap = found["ambient"]
            found["ambient"] = Gap(gap.level, f"{gap.text}, and {r['ambient_open']}",
                                   gap.optimistic)
        for word, gap in found.items():
            if word not in out or (gap.level, gap.optimistic) > (
                    out[word].level, out[word].optimistic):
                out[word] = gap
        if r.get("channels_unknown"):
            out["channels"] = Gap(2, r["basis"])
    return out


def _order(x: _Reading) -> tuple:
    """Sorts readings on everything a note or source shows of them, so that the
    table's row order cannot matter."""
    q, bound, r = x
    return (q.value, str(r.get("conditions") or ""), str(r.get("parameter") or ""),
            r.get("page") or 0, r["unit"], bound)


def _readings(rows: list[dict], bound: str) -> list[_Reading]:
    """``bound`` of every row that gives it in a unit triage can read, sorted."""
    return sorted(((q, bound, r) for r in rows if r.get(bound) is not None
                   and (q := EC.row_quantity(r[bound], r["unit"])) is not None), key=_order)


def _limit(rows: list[dict], bound: str) -> _Reading | None:
    """The most conservative guaranteed ``min`` or ``max`` across ``rows``."""
    got = _readings(rows, bound)
    if not got:
        return None
    worst = _WORSE[bound](x[0].value for x in got)
    return next(x for x in got if x[0].value == worst)


def _worst(got: list[_Reading], con: Constraint | None, field: str) -> _Reading:
    """The least favourable of several readings for ``con`` (or, with no
    constraint, for the field's better direction)."""
    if con is None and better_direction(field):
        return max(got, key=lambda x: badness(field, x[0].value))
    op = con.op if con is not None else None
    if op == ">=":
        return got[0]
    aim = None if con is None else _target(con)
    if aim is not None:
        return max(got, key=lambda x: abs(x[0].value - aim))
    return got[-1]


def _spans(rows: list[dict]) -> list[tuple[_Reading, _Reading]]:
    """Every row's operating span, in an order the table's cannot change."""
    got = [(lo[0], hi[0]) for r in rows
           if (lo := _readings([r], "min")) and (hi := _readings([r], "max"))]
    return sorted(got, key=lambda s: (s[0][0].value, _order(s[1]), _order(s[0])))


def _choose_span(rows: list[dict]) -> tuple | None:
    """The overlap of the rows' spans: where every row says the part runs."""
    spans = _spans(rows)
    if not spans:
        return None
    lo = max((s[0] for s in spans), key=lambda x: x[0].value)
    hi = min((s[1] for s in spans), key=lambda x: x[0].value)
    if not _le(lo[0].value, hi[0].value):   # no overlap: show the narrowest row
        lo, hi = min(spans, key=lambda s: (s[1][0].value - s[0][0].value, s[0][0].value))
    differ = not all(_same(a[0].value, spans[0][0][0].value)
                     and _same(b[0].value, spans[0][1][0].value) for a, b in spans)
    return (lo[0], hi[0]), [lo, hi], True, spans if differ else []


def _verdict(con: Constraint, x: _Reading) -> int:
    """How ``con`` judges one reading, as a ``_STATUS_ORDER`` rank."""
    return _STATUS_ORDER[_check_constraint(con, {con.field: x[0]}).status]


def _doubts(rows: list[dict], con: Constraint, limits: list[_Reading]) -> list[tuple]:
    """The rows a passing guaranteed limit would hide: those that lack the bound
    ``con`` needs and do worse on their typical (or their other bound).

    Returned with the limits, as alternatives; empty when there are none, or
    when a limit fails, which settles the check."""
    need = _LIMIT_OPS[con.op]
    passed = max(_verdict(con, x) for x in limits)
    if passed == _STATUS_ORDER["fails"]:
        return []
    others = [b for b in ("typ", "min", "max") if b not in need]
    lacking = [r for r in rows if not all(_readings([r], b) for b in need)]
    seen = [g[0] for r in lacking
            if (g := next((g for b in others if (g := _readings([r], b))), None))]
    worse = sorted((x for x in seen if _verdict(con, x) > passed), key=_order)
    return [(x,) for x in (*limits, *worse)] if worse else []


def _is_rating(field: str, part_class: str) -> bool:
    """An amplifier's output current is no rating: its MAX is what a short circuit draws."""
    return field in _RATINGS or (field == "output_current" and part_class not in _AMPLIFIERS)


def _ratings(rows: list[dict], field: str) -> list[_Reading]:
    """Each row's one figure for a rating, the worst of them first."""
    got = []
    for r in rows:
        order = _RATINGS.get(field, ("min", "max", "typ"))
        if field == "output_current" and not r.get("min"):
            order = ("max", "typ")      # "0 to 3 A" is a load range: the part gives 3 A
        if field in RAIL_FIELDS and any((r.get(b) or 0) < 0 for b in order):
            order = (order[1], order[0], order[2])    # -36 V to -3 V: MIN is the far end
        got.append(next((g[0] for b in order if (g := _readings([r], b))), None))
    return sorted((x for x in got if x), key=lambda x: (-badness(field, x[0].value), _order(x)))


def _rating(rows: list[dict], field: str) -> tuple | None:
    """:func:`_choose` for a rating."""
    got = _ratings(rows, field)
    return (got[0][0], got[:1], got[0][1] != "typ", []) if got else None


def _choose_near(rows: tuple[list[dict], list[dict]], con: Constraint | None, field: str,
                 req: PartRequirement) -> tuple | None:
    """:func:`_choose` from the rows nearest to the operating point. A typical value
    there does not hide a guaranteed limit that does worse, 0.3 mV at 5 V beside 2 mV at
    no stated supply: that comes back as an alternative. Not a limit measured where the
    part does worse than in the project, or at another frequency or temperature."""
    near, others = rows
    chosen = _choose(near, con, field, req.part_class)
    if chosen is None or con is None or chosen[2]:
        return chosen
    point = req.point()
    telling = [r for r in others if all(
        g.level in (1, 3) or (g.level == 2 and word in _NEAR_ENOUGH)
        for word, g in gaps(field, _given(r, req.part_class), point).items())]
    limits = ([x for x in _ratings(telling, field) if x[1] != "typ"][:1]
              if _is_rating(field, req.part_class) else
              [x for b in _LIMIT_OPS.get(con.op, ()) if (x := _limit(telling, b)) is not None])
    value, used, guaranteed, alternatives = chosen
    passed = max(_verdict(con, x) for x in used)
    worse = [(x,) for x in limits if _verdict(con, x) > passed]
    if worse:
        alternatives = [*(alternatives or [(x,) for x in used]), *worse]
    return value, used, guaranteed, alternatives


def _choose_sense(rows: tuple[list[dict], list[dict]], con: Constraint | None, field: str,
                  req: PartRequirement) -> tuple | None:
    """:func:`_choose_near`, from the rows of the kind of limit that ``con`` asks for, if
    there are any. Where it asks for none and the kinds give different verdicts, each comes
    back as an alternative."""
    near, others = map(_by_sense, rows)
    kinds = {s: (near[s], others.get(s, [])) for s in near}
    if con is not None and con.senses:
        return _choose_near(kinds.get(con.senses, rows), con, field, req)
    if con is None or len(kinds) < 2:
        return _choose_near(rows, con, field, req)
    each = [c for k in kinds.values() if (c := _choose_near(k, con, field, req))]
    verdicts = [max(_verdict(con, x) for x in c[1]) for c in each]
    if len(set(verdicts)) < 2:
        return _choose_near(rows, con, field, req)
    value, used, guaranteed, _ = each[verdicts.index(max(verdicts))]
    return value, used, guaranteed, [alt for c in each
                                     for alt in (c[3] or [(x,) for x in c[1]])]


def _choose(rows: list[dict], con: Constraint | None, field: str,
            part_class: str) -> tuple | None:
    """``(value, readings used, guaranteed, alternatives)``, or ``None`` when no
    row helps. ``alternatives`` holds every reading when they differ and no
    rule makes one of them the limit."""
    if EC.QUANTITIES[field][1] == "interval":
        return _choose_span(rows)
    if _is_rating(field, part_class):
        return _rating(rows, field)
    need = _LIMIT_OPS.get(con.op, ()) if con is not None else ()
    limits = [x for b in need if (x := _limit(rows, b)) is not None]
    if con is not None and limits:
        # a range has two: one that fails settles it, with the other missing or not
        failed = [x for x in limits if _verdict(con, x) == _STATUS_ORDER["fails"]]
        if failed or len(limits) == len(need):
            return limits[0][0], limits, True, _doubts(rows, con, limits)
    # no limit wanted (``==``, enum, unconstrained), or the limit is missing:
    # the typical, else whichever bound there is — a limit is then unguaranteed. With
    # no constraint that is the bound on the field's worse side
    order = (("typ", "max", "min") if need or (con is None
                                               and better_direction(field) == "lower")
             else ("typ", "min", "max"))
    got = next((g for b in order if (g := _readings(rows, b))), None)
    if got is None:
        return None
    pick = _worst(got, con, field)
    differ = not _same(got[0][0].value, got[-1][0].value)
    return pick[0], [pick], not need, [(x,) for x in got] if differ else []


def _reading_dict(x: _Reading) -> dict:
    _, bound, r = x
    return {"bound": bound, "value": r[bound], "unit": r["unit"],
            "parameter": r["parameter"], "conditions": r.get("conditions"),
            **{k: r[k] for k in ("symbol", "measured_at", "basis", "channels_unknown",
                                 "larger_side", "senses", "holds_over", "ambient_open")
               if r.get(k)},
            "page": r.get("page")}


def _pick_dict(chosen: tuple) -> dict:
    """What was read: the bounds, whether they are limits, and the other rows."""
    _, used, guaranteed, alternatives = chosen
    over = used[0][2].get("holds_over")
    return {"bounds": [_reading_dict(x) for x in used], "guaranteed": guaranteed,
            **({"basis": f"given at 25 °C, as a table's heading does, and taken to hold where "
                         f"{over}"} if over else {}),
            **({"rows_differ": [[_reading_dict(x) for x in alt] for alt in alternatives]}
               if alternatives else {})}


def _whose(table: EC.ECTable, how: str, replaced: Any) -> dict:
    return {"source": "datasheet", "mpn": table.mpn, "match": how,
            "reviewed": table.reviewed, "origin": table.origin, "file": table.file,
            "replaced": _display(replaced) if replaced is not None else None}


def _source(table: EC.ECTable, how: str, chosen: tuple, replaced: Any,
            own: list[dict], at: dict) -> dict:
    return {**_whose(table, how, replaced), **_pick_dict(chosen), **at,
            # several constraints on the field: what each one read, in spec order
            **({"by_constraint": own} if len(own) > 1 else {})}


def _display(v: Any) -> str:
    if isinstance(v, Quantity):
        return v.display()
    if isinstance(v, tuple) and len(v) == 2 and all(isinstance(q, Quantity) for q in v):
        return f"{v[0].display()} .. {v[1].display()}"
    return str(v)


def _most_telling(req: PartRequirement, field: str, found: list[tuple]) -> tuple:
    """Of the sources' ``(value, source)``, the most trusted first, the first one that is
    given at the operating point; else the first. One that names no load is not taken as
    given at the load a constraint implies. And one that is silent on a condition is not
    taken as given at the project's where a more trusted one gives the value elsewhere."""
    point, stated = req.point(), set()
    for hit in found:
        source = hit[1]
        given = ([_given(r, req.part_class) for r in source.get("bounds", [])]
                 if source["source"] == "datasheet" else
                 [qualifier_conditions(req.part_class, source.get("conditions"))])
        if source.get("operating_point", {}).get("shown", True) and all(
                says_load(field, g, point) and not stated & silent(field, g, point)
                for g in given):
            return hit
        stated.update(*(elsewhere(field, g, point) for g in given))
    return found[0]


def datasheet_fields(req: PartRequirement, candidate: dict, fields: dict,
                     tables: list[EC.ECTable],
                     sources: dict | None = None) -> tuple[dict, dict]:
    """``(fields, sources)``: the candidate's fields with datasheet values in
    place of distributor ones, and ``{field: source}`` for every field.

    ``sources`` are the distributor values' (:func:`listing_sources`), else
    ``{"source": "distributor"}`` each. With no matching table both come back
    unchanged. A field with several constraints also lists what each one read
    (``by_constraint``)."""
    if sources is None:
        sources = {f: {"source": "distributor"} for f in fields
                   if f not in ("package_raw", "output_kind")}
    hits = EC.match_tables(_names(candidate), tables)
    if not hits:
        return fields, sources
    out, sources = dict(fields), dict(sources)
    # a table's output voltage is a fixed part's; it says nothing of what an
    # adjustable one can be set to (#582), whichever vendor calls it adjustable
    readings = field_readings(req.part_class, candidate)
    settable = {f for f in SETTABLE_FIELDS
                if any(isinstance(x.value, tuple) for x in readings.get(f, []))}
    counts = channel_counts(candidate)
    # the channels first: a supply current is counted with them. And the temperature range,
    # to which a supply range is held
    for quantity in sorted(set(EC.QUANTITIES) - settable,
                           key=lambda q: (q not in (_CHANNELS, _OPERATES), q)):
        # a table under a shorter part number may be a sibling's, of another fixed voltage
        usable = [(t, how) for t, how in hits if not (
            how == "prefix" and quantity == "output_voltage" and quantity in fields)]
        found = [hit for table, how in usable
                 if (hit := _from_table(req, table, how, quantity, out, counts))]
        if quantity in fields:
            found.append((fields[quantity], sources[quantity]))
        if found:
            out[quantity], sources[quantity] = _most_telling(req, quantity, found)
        n = out.get(_CHANNELS)
        if quantity == _CHANNELS and n and n.value >= 1 \
                and sources[quantity]["source"] == "datasheet":
            counts = [int(n.value)]
    return out, sources


def _text_from_table(table: EC.ECTable, how: str, quantity: str,
                     replaced: Any) -> tuple[Any, dict] | None:
    """:func:`_from_table` for a quantity in words: all that the rows say, as a
    distributor lists several (``"PFM, Forced PWM"``)."""
    rows = sorted((r for r in table.parameters if r.get("quantity") == quantity),
                  key=lambda r: (r["text"], r.get("page") or 0, r["parameter"]))
    if not rows:
        return None
    text = ", ".join(dict.fromkeys(r["text"] for r in rows))
    value = {**dict.fromkeys(_FLAG_TRUE, True),
             **dict.fromkeys(_FLAG_FALSE, False)}.get(text.lower(), text)
    return value, {**_whose(table, how, replaced), "text": text, "rows": [
        {k: r.get(k) for k in ("text", "parameter", "conditions", "page")} for r in rows]}


def _from_table(req: PartRequirement, table: EC.ECTable, how: str, quantity: str,
                fields: dict, counts: list[int]) -> tuple[Any, dict] | None:
    """``(value, source)`` for one field from one table, if it has a row for it. ``fields``
    are the candidate's, with this one as a distributor gives it."""
    replaced = fields.get(quantity)
    if EC.QUANTITIES[quantity][1] == "text":
        return _text_from_table(table, how, quantity, replaced)
    point = req.point()
    rows = _rows_for(table, quantity, point, req.part_class, counts)
    if quantity == _SUPPLY_RANGE:
        rows = (_headed(rows[0], point, fields.get(_OPERATES)), rows[1])
    con = _ranking_constraint(req, quantity)
    chosen = _choose_sense(rows, con, quantity, req)
    if chosen is None:
        return None
    own = [{"required": c.required_display(),
            **_pick_dict(_choose_sense(rows, c, quantity, req) or chosen)}
           for c in req.constraints if c.field == quantity]
    used = [r for *_, r in chosen[1]]
    at = point_source(quantity, {**_far(quantity, used, point, req.part_class),
                                 **_other_sense(con, used)}, req)
    return chosen[0], {**_source(table, how, chosen, replaced, own, at),
                       **_drift(table, quantity, used, point)}


_DRIFT_UNIT = re.compile(r"([mu\u00b5\u03bcn]?)V/(?:°C|°K|K|C|degC)", re.IGNORECASE)
_VOLTS = {"": 1.0, "m": 1e-3, "u": 1e-6, "\u00b5": 1e-6, "\u03bc": 1e-6, "n": 1e-9}
_OFFSET_DRIFT = re.compile(r"drift|temperature|offset|\bd\s?V_?(?:OS|IO)|\bTC", re.IGNORECASE)
_NO_OFFSET = re.compile(r"output|reference|current", re.IGNORECASE)


def _drift(table: EC.ECTable, quantity: str, used: list[dict], point: dict[str, Asked]) -> dict:
    """What the table's own drift row adds to an offset that was measured at another
    temperature than the project's (#678). A remark: the check is not decided by it, since
    a drift is an average over its range."""
    ambient = point.get("ambient")
    if quantity != "input_offset_voltage" or ambient is None:
        return {}
    at = [s for r in used if (s := read_conditions(
        r.get("conditions"), r.get("measured_at")).spans.get("temperature"))]
    away = max((max(s[0] - ambient.span[0], ambient.span[1] - s[1]) for s in at), default=0.0)
    if away <= 0:
        return {}
    slopes = []
    for r in table.parameters:
        unit = _DRIFT_UNIT.fullmatch(str(r.get("unit") or "").replace(" ", ""))
        name = f"{r['parameter']} {r.get('symbol') or ''}"
        named = r.get("quantity") == "input_offset_drift"
        if not unit or not (named or (not r.get("quantity") and _OFFSET_DRIFT.search(name)
                                      and not _NO_OFFSET.search(name))):
            continue
        ends = [abs(r[b]) for b in ("min", "max") if r.get(b) is not None]
        value, bound = (max(ends), "max") if ends else (r.get("typ"), "typ")
        if value is not None:
            over = read_conditions(
                r.get("conditions"), r.get("measured_at")).spans.get("temperature")
            covers = over is not None and _le(over[0], ambient.span[0]) \
                and _le(ambient.span[1], over[1])
            # a maximum before a typical, then the row of the project's range, the closest one
            slopes.append((bound == "max", covers, over[0] - over[1] if covers else 0.0,
                           abs(value) * _VOLTS[unit[1].lower()], bound, r))
    if not slopes:
        return {}
    *_, slope, bound, row = max(slopes, key=lambda s: s[:4])
    worst = max((abs(q.value) for r in used for b in ("min", "typ", "max")
                 if r.get(b) is not None and (q := EC.row_quantity(r[b], r["unit"]))), default=0.0)
    return {"drift": {
        "bound": bound, "value": row[bound] if row.get(bound) is not None else row["min"],
        "unit": row["unit"], "page": row.get("page"), "over_k": tidy(away),
        "adds": _small_volts(slope * away), "with_offset": _small_volts(worst + slope * away)}}


def _small_volts(v: float) -> str:
    return f"{v * 1e6:.4g} µV" if v < 1e-3 else f"{v * 1e3:.4g} mV"


def _drift_text(d: dict) -> str:
    return (f"its drift of {d['value']:g} {d['unit']} ({d['bound']}) adds up to {d['adds']} over "
            f"{d['over_k']:g} °C: {d['with_offset']} with the offset, before any error from the "
            f"common mode or the supply")


def _reading_text(r: dict) -> str:
    return (f"{r['bound']} {r['value']:g} {r['unit']}".strip()
            + (f" on the {r['senses']} current" if r.get("senses") else "")
            + (f" at {r['conditions']}" if r.get("conditions") else "")
            + (f" ({r['basis']})" if r.get("basis") else "")
            + (f" p.{r['page']}" if r.get("page") else ""))


def _note(src: dict) -> str:
    b = ", ".join(_reading_text(r) for r in src["bounds"])
    who = "reviewed" if src["reviewed"] else "unreviewed extraction"
    return f"datasheet {src['mpn']} ({b}; {who})"


def _row_value(row: list[dict]) -> Any:
    """The value of one row's readings: a quantity, or a span from two."""
    qs = [EC.row_quantity(r["value"], r["unit"]) for r in row]
    return qs[0] if len(qs) == 1 else tuple(qs)


def _judge_rows(chk: Check, con: Constraint, rows_differ: list[list[dict]]) -> str | None:
    """Judge each differing row on its own. One verdict: it stands. Several:
    ``marginal``, and the returned note says which row gives which."""
    verdicts = [(_check_constraint(con, {con.field: _row_value(row)}),
                 ", ".join(_reading_text(r) for r in row)) for row in rows_differ]
    if len({one.status for one, _ in verdicts}) == 1:
        # the overlap of spans can miss where every single row passes, or back
        chk.status, chk.note = verdicts[0][0].status, chk.note or verdicts[0][0].note
        return None
    chk.status, chk.note = "marginal", ""
    return ("the datasheet's rows disagree and none of them settles it: "
            + "; ".join(f"{text} {one.status}" for one, text in verdicts))


def listed_as_typical(part_class: str) -> set[str]:
    """The fields whose distributor figure is itself a typical, by its name: a
    ``Gain Bandwidth Product``, not a ``Voltage Dropout (Max)`` or an ``Rds On (Max) @
    Id, Vgs``. And the quantities no vendor guarantees."""
    typical = _TYPICAL_BY_NATURE | ({"output_current"} if part_class == "opamp" else set())
    # a regulator's rejection has no MIN in any datasheet, an amplifier's does (#817)
    return _ONLY_TYPICAL | ({"psrr_db"} - _GUARANTEED.get(part_class, set())) | {
        s.field for s in CLASS_ATTRIBUTE_MAPS[part_class]["fields"] if s.field in typical
        and not any("(Max)" in p or "(Min)" in p for p in s.attributes)}


def _judge_text(chk: Check, con: Constraint, src: dict) -> None:
    """:func:`_judge` for a quantity in words."""
    said = {t.strip().lower() for t in src["text"].split(",")}
    if said & _FLAG_TRUE and said & _FLAG_FALSE:
        chk.status, chk.note = "marginal", f"the datasheet's rows disagree: {src['text']}"
    who = "reviewed" if src["reviewed"] else "unreviewed extraction"
    page = next((f" p.{r['page']}" for r in src["rows"] if r["page"]), "")
    text = f"datasheet {src['mpn']} ({src['text']}{page}; {who})"
    chk.note = "; ".join(t for t in (chk.note, text) if t)


def _judge(chk: Check, con: Constraint, src: dict, req: PartRequirement) -> None:
    """Set ``chk`` to the verdict of ``con`` on what ``src`` says it read, held to the
    operating point."""
    bounds = src["bounds"]
    interval = EC.QUANTITIES[con.field][1] == "interval"
    ends = [_check_constraint(con, {con.field: _row_value(row)})
            for row in ([bounds] if interval else [[r] for r in bounds])]
    worst = max(ends, key=lambda c: _STATUS_ORDER[c.status])
    chk.status, chk.note = worst.status, worst.note
    chk.actual = " .. ".join(str(c.actual) for c in ends)
    for r in bounds:
        if r.get("larger_side"):
            hold_to_sides(chk, con, EC.row_quantity(r["larger_side"], r["unit"]))
    passed = chk.status == "meets"
    disagree = _judge_rows(chk, con, src["rows_differ"]) if src.get("rows_differ") else None
    notes = [n for n in (chk.note, disagree) if n]
    if con.field == SENSED and con.senses is None and chk.status != "meets":
        notes.append("the constraint does not say whether it is the limit on the peak or on the "
                     'valley current that counts: give it "senses": "peak" or "valley"')
    if not src["guaranteed"] and passed:
        # a typical passes where a distributor's would (#590); the bound on the other
        # side ("never above 9 MHz", for >= 5) shows nothing
        if con.field not in listed_as_typical(req.part_class) or any(
                r["bound"] != "typ" for r in bounds):
            chk.status = "marginal"
        limit = " ".join(["/".join(_LIMIT_OPS.get(con.op, ())), "limit"]).strip()
        notes.append(f"the datasheet gives only a {'/'.join(r['bound'] for r in bounds)} "
                     f"value here, not a guaranteed {limit}")
    if con.field == "operating_temperature" and any(
            _JUNCTION.search(" ".join(str(r.get(k) or "") for k in (
                "parameter", "symbol", "conditions"))) for r in bounds):
        notes.append(_JUNCTION_NOTE)
    if src.get("basis"):
        notes.append(src["basis"])
    chk.note = "; ".join([*notes, _note(src)])
    hold_to_point(chk, {**_far(con.field, bounds, req.point(), req.part_class),
                        **_other_sense(con, bounds)})
    if src.get("drift"):
        chk.note = "; ".join(t for t in (chk.note, _drift_text(src["drift"])) if t)


def apply_datasheet_checks(req: PartRequirement, evaluation: CandidateEvaluation,
                           fields: dict, sources: dict) -> CandidateEvaluation:
    """Re-judge each constraint whose field came from a datasheet on the bound
    it needs: a ``range`` at both, rows that disagree row by row, a pass on a value
    not given at the operating point demoted to ``marginal``, each note naming its
    source and conditions. Recomputes the candidate's status; returns the same
    evaluation object."""
    nth: dict[str, int] = {}
    # evaluate_candidate puts one check per constraint first, in spec order
    for con, chk in zip(req.constraints, evaluation.checks, strict=False):
        src = sources.get(con.field)
        if not src or src.get("source") != "datasheet":
            continue
        if "text" in src:
            _judge_text(chk, con, src)
            continue
        i = nth[con.field] = nth.get(con.field, -1) + 1
        _judge(chk, con, {**src, **src["by_constraint"][i], "rows_differ":
                          src["by_constraint"][i].get("rows_differ")}
               if "by_constraint" in src else src, req)
    evaluation.rejudge()
    return evaluation


def _hold_to_table(req: PartRequirement, evaluation: CandidateEvaluation, candidate: dict,
                   tables: list[EC.ECTable]) -> CandidateEvaluation:
    """Where a table comes close to the candidate's number and may be another part's, a
    pass on a quantity it states is ``marginal``. A miss stands: it is the listing's."""
    near = EC.near(_names(candidate), tables)
    if near is None:
        return evaluation
    stated = {r.get("quantity") for r in near.table.parameters}
    for con, chk in zip(req.constraints, evaluation.checks, strict=False):
        if con.field in stated:
            chk.status = "marginal" if chk.status == "meets" else chk.status
            chk.note = "; ".join(t for t in (chk.note, (
                f"not read from the datasheet table of {near.table.mpn}, which states it: "
                f"{near.why()}")) if t)
    evaluation.rejudge()
    return evaluation


def evaluate_with_tables(req: PartRequirement, candidate: dict, tables: list[EC.ECTable],
                         ) -> tuple[dict, dict, CandidateEvaluation]:
    """``(fields, sources, evaluation)``: one candidate judged on its datasheet
    tables' values and the distributor's."""
    fields, readings = settle_fields(req, candidate)
    req = for_candidate(req, readings)
    fields, sources = datasheet_fields(req, candidate, fields, tables,
                                       listing_sources(req, fields, readings))
    listed = {f: found for f, found in readings.items()
              if sources[f]["source"] == "distributor"}
    evaluation = apply_datasheet_checks(
        req, evaluate_candidate(req, candidate, fields, listed), fields, sources)
    _hold_to_table(req, evaluation, candidate, tables)
    hold_to_bias(req, evaluation, candidate, fields, sources)
    hold_to_gain(req, evaluation, fields, sources)
    return fields, sources, evaluation
