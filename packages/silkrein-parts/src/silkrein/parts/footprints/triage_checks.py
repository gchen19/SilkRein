"""2. Constraint engine: numeric / interval / availability checks and ``evaluate_candidate``.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from dataclasses import field as dc_field
from typing import Any, Optional

from silkrein.parts.footprints.triage_attributes import (
    _FLAG_FALSE,
    _FLAG_TRUE,
    Reading,
    as_fields,
    field_readings,
    least_favourable,
)
from silkrein.parts.footprints.triage_conditions import (
    RULES,
    Asked,
    Gap,
    Given,
    at_point,
    for_class,
    gaps,
    read_qualifier,
    sense_gap,
)
from silkrein.parts.footprints.triage_directions import SETTABLE_FIELDS
from silkrein.parts.footprints.triage_model import (
    AvailabilityFloor,
    Constraint,
    PartRequirement,
    _ranking_constraint,
    _to_canonical,
    lacks_unit,
)
from silkrein.parts.footprints.triage_packages import (
    contradicts_name,
    normalize_package,
    package_fits,
    package_size,
)
from silkrein.parts.footprints.triage_text import text_matches
from silkrein.parts.footprints.triage_units import (
    Quantity,
    _le,
    _same,
    tidy,
)

# =============================================================================
# 2. Constraint engine
# =============================================================================

_STATUS_ORDER = {"meets": 0, "marginal": 1, "fails": 2}


@dataclass
class Check:
    """One evaluated constraint (or floor) against one candidate."""

    field: str
    op: str
    required: str
    actual: Optional[str]
    status: str  # "meets" | "marginal" | "fails"
    note: str = ""
    # it passes, and is marginal only as the value is not given at the operating
    # point (#590); false when the part is known to do worse there
    elsewhere: bool = False
    # no constraint asks for it: the part does not cover the operating point (#816)
    fit: bool = False

    def to_dict(self) -> dict:
        return {"field": self.field, "op": self.op, "required": self.required,
                "actual": self.actual, "status": self.status, "note": self.note}


@dataclass
class CandidateEvaluation:
    """The explainable verdict for one candidate."""

    status: str
    checks: list[Check] = dc_field(default_factory=list)

    def rejudge(self) -> None:
        """Set ``status`` to the worst of the checks, after one was changed."""
        worst = max((_STATUS_ORDER[c.status] for c in self.checks), default=0)
        self.status = {0: "meets", 1: "marginal", 2: "fails"}[worst]

    @property
    def tier(self) -> int:
        """What a ranking goes by first: the status, with the parts whose figures all
        pass, but not all at the operating point, before those that miss or lack one."""
        if self.status == "marginal":
            return 1 if all(c.elsewhere for c in self.marginal_reasons) else 2
        return {"meets": 0, "fails": 3}[self.status]

    @property
    def violations(self) -> list[Check]:
        return [c for c in self.checks if c.status == "fails"]

    @property
    def marginal_reasons(self) -> list[Check]:
        return [c for c in self.checks if c.status == "marginal"]

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "checks": [c.to_dict() for c in self.checks],
            "violations": [c.to_dict() for c in self.violations],
            "marginal_reasons": [c.to_dict() for c in self.marginal_reasons],
        }


def _numeric_check(con: Constraint, actual: Quantity) -> tuple[str, str]:
    """Evaluate a numeric op → (status, note). Units must already agree.

    The marginal band includes its edge: 330 mV is 10 % over 300 mV."""
    tol = abs(con.tolerance)
    if con.op == "range":
        lo_q = _to_canonical(con.value[0], con.unit)
        hi_q = _to_canonical(con.value[1], con.unit)
        if lo_q is None or hi_q is None:
            return ("marginal", "range bounds are not numeric")
        lo, hi = lo_q.value, hi_q.value
        if _le(lo, actual.value) and _le(actual.value, hi):
            return ("meets", "")
        band = tol * max(abs(lo), abs(hi))
        if _le(max(lo - actual.value, actual.value - hi), band):
            return ("marginal", f"outside {lo:g}..{hi:g} but within "
                                f"{tol:.0%} band")
        return ("fails", f"outside {lo:g}..{hi:g}")
    target_q = _to_canonical(con.value, con.unit)
    if target_q is None:
        return ("marginal", "constraint value is not numeric")
    t = target_q.value
    band = tol * abs(t)
    a = actual.value
    if con.op == "<=":
        if _le(a, t):
            return ("meets", "")
        if _le(a - t, band):
            return ("marginal", f"exceeds limit by {(a - t):g} "
                                f"(within {tol:.0%} band)")
        return ("fails", f"exceeds limit ({actual.display()} > "
                         f"{target_q.display()})")
    if con.op == ">=":
        if _le(t, a):
            return ("meets", "")
        if _le(t - a, band):
            return ("marginal", f"short of floor by {(t - a):g} "
                                f"(within {tol:.0%} band)")
        return ("fails", f"below floor ({actual.display()} < "
                         f"{target_q.display()})")
    # "=="
    if _same(a, t):
        return ("meets", "")
    if _le(abs(a - t), band):
        return ("marginal", f"off target by {abs(a - t):g} "
                            f"(within {tol:.0%} band)")
    return ("fails", f"{actual.display()} != {target_q.display()}")


def _is_interval(v: Any) -> bool:
    """Is ``v`` a ``(lo, hi)`` Quantity interval (an operating span)?"""
    return (isinstance(v, tuple) and len(v) == 2
            and all(isinstance(q, Quantity) for q in v))


def _interval_display(v: tuple) -> str:
    lo, hi = v
    if math.isinf(hi.value):
        return f"{lo.display()} and up (maximum not published)"
    return lo.display() if lo.value == hi.value \
        else f"{lo.display()} ~ {hi.display()}"


def _interval_check(con: Constraint, actual: tuple) -> tuple[str, str]:
    """Evaluate an op against an interval-valued field → (status, note).

    The interval is the candidate's published *operating span* (e.g. supply
    1.8 V ~ 5.5 V), so the ops read as capability:

    * ``range [lo, hi]`` — the span must **cover** the required window
      (part runs on every rail the design will apply);
    * ``== t`` — ``t`` lies inside the span.

    ``>=`` / ``<=`` would test one end only; :class:`Constraint` refuses them
    on a span field, and here they never earn a ``meets``.
    """
    tol = abs(con.tolerance)
    alo, ahi = actual[0].value, actual[1].value
    if con.op == "range":
        lo_q = _to_canonical(con.value[0], con.unit)
        hi_q = _to_canonical(con.value[1], con.unit)
        if lo_q is None or hi_q is None:
            return ("marginal", "range bounds are not numeric")
        lo, hi = lo_q.value, hi_q.value
        if _le(alo, lo) and _le(hi, ahi):
            return ("meets", "")
        band = tol * max(abs(lo), abs(hi))
        if _le(max(alo - lo, hi - ahi), band):
            return ("marginal", f"span {_interval_display(actual)} does not "
                                f"quite cover {lo:g}..{hi:g} (within "
                                f"{tol:.0%} band)")
        return ("fails", f"span {_interval_display(actual)} does not cover "
                         f"{lo:g}..{hi:g}")
    target_q = _to_canonical(con.value, con.unit)
    if target_q is None:
        return ("marginal", "constraint value is not numeric")
    t = target_q.value
    band = tol * abs(t)
    if con.op != "==":
        return ("marginal", f"{con.op} tests one end of the span "
                            f"{_interval_display(actual)}; use == or range")
    # "=="
    if _le(alo, t) and _le(t, ahi):
        return ("meets", "")
    if _le(max(alo - t, t - ahi), band):
        return ("marginal", f"{target_q.display()} just outside span "
                            f"{_interval_display(actual)} (within "
                            f"{tol:.0%} band)")
    return ("fails", f"{target_q.display()} outside span "
                     f"{_interval_display(actual)}")


def set_point(con: Constraint, span: tuple) -> Quantity | None:
    """The value in an adjustable part's ``span`` that suits ``con`` best (#582).

    It is what the part would be set to, so the checks and the rankings read it
    as they read a fixed part's one voltage."""
    lo, hi = span
    want = {"<=": lo.value, ">=": hi.value}.get(con.op, _target(con))
    if want is None:
        return None
    if math.isinf(want):               # no maximum published: ask for the least that will do
        least = _to_canonical(con.value, con.unit)
        want = lo.value if least is None else least.value
    return Quantity(min(max(want, lo.value), hi.value), lo.unit)


def _setting_check(con: Constraint, actual: tuple) -> tuple[str, str]:
    """Can an adjustable part be set to what ``con`` asks for?"""
    at = set_point(con, actual)
    if at is None:
        return ("marginal", "constraint value is not numeric")
    status, note = _numeric_check(con, at)
    span = _interval_display(actual)
    if status == "meets" and math.isinf(actual[1].value) and at.value > actual[0].value:
        return ("marginal", f"adjustable, {span}: {at.display()} may be out of reach")
    if status == "meets":
        how = "with its feedback network" if con.field == "output_voltage" else "on the board"
        return (status, f"adjustable, {span}: set it {how}")
    return (status, f"adjustable, {span}: {note}")


def describe_output(fields: dict) -> dict | None:
    """Whether a regulator is fixed or adjustable, and what it can produce."""
    value, kind = fields.get("output_voltage"), fields.get("output_kind")
    if value is None:
        return None
    if _is_interval(value):
        return {"kind": "adjustable", "voltage": _interval_display(value),
                "note": "needs its feedback network, usually two more resistors"}
    return {"kind": "fixed", "voltage": value.display(),
            **({"note": "assumed: no output type or maximum is given, and an "
                        "adjustable part lists its reference voltage here"}
               if kind == "assumed fixed" else {})}


def _check_constraint(con: Constraint, fields: dict) -> Check:
    actual = fields.get(con.field)
    required = con.required_display()
    if actual is None:
        return Check(con.field, con.op, required, None, "marginal",
                     "candidate is missing this field")
    # enum / textual equality
    if con.op == "enum" or (con.op == "==" and isinstance(con.value, str)):
        allowed = (con.value if isinstance(con.value, list) else [con.value])
        allowed_l = [str(v).strip().lower() for v in allowed]
        if isinstance(actual, bool):
            actual_l = "yes" if actual else "no"
            actual_disp = actual_l
        else:
            actual_disp = str(actual)
            actual_l = actual_disp.strip().lower()
        # let flag-valued fields match "yes"/"true" spellings
        if actual_l in _FLAG_TRUE:
            match = bool(set(allowed_l) & _FLAG_TRUE) or actual_l in allowed_l
        elif actual_l in _FLAG_FALSE:
            match = bool(set(allowed_l) & _FLAG_FALSE) or actual_l in allowed_l
        else:
            match = text_matches(con.field, allowed_l, actual_disp)
        if match:
            return Check(con.field, con.op, required, actual_disp, "meets")
        if match is None:
            return Check(con.field, con.op, required, actual_disp, "marginal",
                         f"whether {actual_disp!r} is {' or '.join(map(str, allowed))} "
                         f"cannot be told from the text")
        return Check(con.field, con.op, required, actual_disp, "fails",
                     f"{actual_disp!r} not in [{', '.join(allowed)}]")
    if con.op == "==" and isinstance(con.value, bool):
        if isinstance(actual, bool):
            if actual == con.value:
                return Check(con.field, con.op, required, str(actual), "meets")
            return Check(con.field, con.op, required, str(actual), "fails",
                         f"expected {con.value}")
        return Check(con.field, con.op, required, str(actual), "marginal",
                     "expected a yes/no field")
    # interval-valued fields (operating spans, e.g. supply_voltage_v)
    if _is_interval(actual):
        disp = _interval_display(actual)
        target = _to_canonical(
            con.value if con.op != "range" else con.value[1], con.unit)
        if target is not None and target.unit and actual[0].unit \
                and target.unit != actual[0].unit:
            return Check(con.field, con.op, required, disp, "marginal",
                         f"unit mismatch (spec {target.unit}, "
                         f"candidate {actual[0].unit})")
        judge = _setting_check if con.field in SETTABLE_FIELDS else _interval_check
        status, note = judge(con, actual)
        return Check(con.field, con.op, required, disp, status, note)
    # numeric ops
    if not isinstance(actual, Quantity):
        return Check(con.field, con.op, required, str(actual), "marginal",
                     "field is not numeric on this candidate")
    target = _to_canonical(
        con.value if con.op != "range" else con.value[1], con.unit)
    if target is not None and target.unit and actual.unit \
            and target.unit != actual.unit:
        return Check(con.field, con.op, required, actual.display(), "marginal",
                     f"unit mismatch (spec {target.unit}, "
                     f"candidate {actual.unit})")
    if lacks_unit(con.field, con.unit, actual.unit):
        return Check(con.field, con.op, required, actual.display(), "marginal",
                     f"the constraint names no unit (candidate {actual.unit})")
    status, note = _numeric_check(con, actual)
    return Check(con.field, con.op, required, actual.display(), status, note)


_LIFECYCLE_FAIL = ("obsolete", "discontinued", "end of life", "end-of-life", "eol",
                   "last time buy")
#: DigiKey's wording, the short form, and Mouser's.
_LIFECYCLE_MARGINAL = ("not for new design", "nrnd", "not recommended for new design")
#: Mouser marks a part it has just begun to sell with one of the last two.
_LIFECYCLE_ACTIVE = ("active", "new product", "new at mouser")


def lifecycle_kind(status: Any) -> str:
    """``"active"`` | ``"nrnd"`` | ``"gone"`` | ``"unknown"`` (none given) | ``"other"``."""
    low = str(status or "").strip().lower()
    if not low:
        return "unknown"
    if low in _LIFECYCLE_ACTIVE:
        return "active"
    if any(k in low for k in _LIFECYCLE_FAIL):
        return "gone"
    return "nrnd" if any(k in low for k in _LIFECYCLE_MARGINAL) else "other"


def _candidate_moq(candidate: dict) -> Optional[int]:
    """The candidate's minimum order quantity, or ``None`` when unknowable.

    Prefers the explicit ``minimum_order_quantity`` (both backends parse it
    from the live payload); falls back to the smallest price-break quantity
    (``supply.py``'s MOQ convention), also for a minimum given as 0. Tolerates both the dict
    (``{"qty": ...}``) and tuple ``(qty, price)`` price-break spellings.
    """
    moq = candidate.get("minimum_order_quantity")
    if isinstance(moq, (int, float)) and not isinstance(moq, bool) and moq > 0:
        return int(moq)
    qtys = []
    for pb in candidate.get("price_breaks") or []:
        q = pb.get("qty") if isinstance(pb, dict) else \
            (pb[0] if isinstance(pb, (list, tuple)) and pb else None)
        if isinstance(q, (int, float)) and not isinstance(q, bool):
            qtys.append(int(q))
    return min(qtys) if qtys else None


def _check_availability(floor: AvailabilityFloor, candidate: dict) -> list[Check]:
    checks: list[Check] = []
    stock = candidate.get("quantity_available")
    req = f">= {floor.min_stock} in stock"
    if stock is None:
        checks.append(Check("stock", ">=", req, None, "marginal",
                            "stock unknown"))
    elif int(stock) >= floor.min_stock:
        checks.append(Check("stock", ">=", req, str(int(stock)), "meets"))
    else:
        checks.append(Check("stock", ">=", req, str(int(stock)), "fails",
                            f"only {int(stock)} in stock"))
    if floor.lifecycle != "any":
        status_raw = str(candidate.get("product_status") or "").strip()
        kind = lifecycle_kind(status_raw)
        req = f"lifecycle {floor.lifecycle}"
        accept_nrnd = floor.lifecycle == "active_or_nrnd"
        if kind == "unknown":
            checks.append(Check("lifecycle", "==", req, None, "marginal",
                                "lifecycle unknown"))
        elif kind == "active":
            checks.append(Check("lifecycle", "==", req, status_raw, "meets"))
        elif kind == "gone":
            checks.append(Check("lifecycle", "==", req, status_raw, "fails",
                                f"lifecycle is {status_raw}"))
        elif kind == "nrnd":
            # NRND is acceptable under active_or_nrnd, flagged under active.
            checks.append(Check("lifecycle", "==", req, status_raw,
                                "meets" if accept_nrnd else "marginal",
                                f"lifecycle is {status_raw}"))
        else:
            checks.append(Check("lifecycle", "==", req, status_raw, "marginal",
                                f"unrecognized lifecycle {status_raw!r}"))
    if floor.max_unit_price is not None:
        price = candidate.get("unit_price")
        req = f"<= {floor.max_unit_price:g} unit price"
        if not isinstance(price, (int, float)) or isinstance(price, bool):
            checks.append(Check("price", "<=", req, None, "marginal",
                                "unit price unknown"))
        elif _le(float(price), floor.max_unit_price):
            checks.append(Check("price", "<=", req, f"{float(price):g}",
                                "meets"))
        else:
            checks.append(Check("price", "<=", req, f"{float(price):g}",
                                "fails", f"unit price {float(price):g} "
                                f"exceeds {floor.max_unit_price:g}"))
    if floor.max_moq is not None:
        moq = _candidate_moq(candidate)
        req = f"<= {floor.max_moq} minimum order"
        if moq is None:
            checks.append(Check("moq", "<=", req, None, "marginal",
                                "minimum order quantity unknown"))
        elif moq <= floor.max_moq:
            checks.append(Check("moq", "<=", req, str(moq), "meets"))
        else:
            checks.append(Check("moq", "<=", req, str(moq), "fails",
                                f"must order at least {moq} "
                                f"(cap {floor.max_moq})"))
    return checks


def _package_check(raw: str, ceiling: str, required: str) -> Check:
    """Is the package no larger than the ceiling? Says which size it had to
    assume, and which it does not know (#583)."""
    name, cap = normalize_package(raw) or raw, normalize_package(ceiling) or ceiling
    if contradicts_name(raw) or (name == cap and package_fits(raw, ceiling) is False):
        name = raw                  # the name alone would hide what differs
    if name == "NONSTANDARD":       # an inductor's, with the size beside it (#591)
        name = raw
    if contradicts_name(ceiling):
        cap = ceiling
    sizes = [(name, package_size(raw)), (cap, package_size(ceiling))]
    unknown = list(dict.fromkeys(n for n, size in sizes if size.area is None))
    if unknown:
        return Check("package", "<=", required, name, "marginal",
                     f"package size not comparable: the size of {' and '.join(unknown)} "
                     f"is unknown (a size in the name is read, e.g. 'DFN-8 (2x2)')")
    note = "; ".join(f"{n} names no size, {size.area:g} mm² assumed"
                     for n, size in dict.fromkeys(sizes) if size.source == "typical")
    if package_fits(raw, ceiling):
        return Check("package", "<=", required, name, "meets", note)
    larger = f"{name} is larger than {cap}"
    return Check("package", "<=", required, name, "fails",
                 f"{larger}; {note}" if note else larger)


def _target(con: Constraint) -> float | None:
    """What ``==`` or ``range`` aims at, in the canonical unit."""
    ends = {"==": [con.value], "range": con.value}.get(con.op, [])
    aim = [q.value for v in ends if (q := _to_canonical(v, con.unit)) is not None]
    return tidy(sum(aim) / len(aim)) if aim else None


def qualifier_conditions(part_class: str, text: str | None) -> Given:
    """What a distributor's text after ``@`` states for a part of this class."""
    volts = {"opamp": "vs", "comparator": "vs", "mosfet": "vgs"}.get(part_class)
    return for_class(read_qualifier(text, volts), part_class)


def reading_conditions(part_class: str, x: Reading) -> Given:
    """The conditions after a distributor value's ``@``."""
    return qualifier_conditions(part_class, x.qualifier)


def settle_fields(req: PartRequirement,
                  candidate: dict) -> tuple[dict, dict[str, list[Reading]]]:
    """``(fields, readings)`` for one candidate (#581).

    Of values given at different conditions, those that say most about the
    operating point are read (#590). A field its vendors still disagree on takes the
    value that does worst against the spec, and ``readings`` keeps every vendor's
    for the checks."""
    chosen: dict[str, Reading] = {}
    readings: dict[str, list[Reading]] = {}
    published = field_readings(req.part_class, candidate)
    point = for_candidate(req, published).point()
    for field, every in published.items():
        found = readings[field] = at_point(
            field, every, point,
            lambda x: (reading_conditions(req.part_class, x),
                       {"": x.value.value} if isinstance(x.value, Quantity) else {}))
        con = _ranking_constraint(req, field)
        if len(found) == 1:
            chosen[field] = found[0]
            continue
        if con is None:
            chosen[field] = least_favourable(field, found)
            continue
        ranks = [_STATUS_ORDER[_check_constraint(con, {field: x.value}).status]
                 for x in found]
        worst = [x for x, n in zip(found, ranks, strict=True) if n == max(ranks)]
        chosen[field] = least_favourable(
            field, worst, con.op, _target(con),
            lambda v, con=con, settable=field in SETTABLE_FIELDS:
                set_point(con, v) if settable and _is_interval(v) else v)
    return as_fields(chosen), readings


def for_candidate(req: PartRequirement, readings: dict[str, list[Reading]],
                  ) -> PartRequirement:
    """``req`` as one candidate is held to it: an adjustable part's dropout, accuracy or
    PSRR must say at which output voltage it was given (#590)."""
    word, op = "output voltage", req.operating_point
    if op is None or word not in op.asked or not any(
            _is_interval(x.value) for x in readings.get("output_voltage", [])):
        return req
    return replace(req, operating_point=replace(
        op, asked={**op.asked, word: replace(op.asked[word], open=True)}))


def point_source(quantity: str, found: dict[str, Gap], req: PartRequirement) -> dict:
    """What a field's source says of the operating point: is the value ``shown``
    there, and if not why, and which conditions may make it look better than it would be
    there. Empty when nothing was compared."""
    if not found and (req.operating_point is None or not any(
            quantity in rule.bears_on for rule in RULES
            if rule.word in req.operating_point.asked)):
        return {}
    easy = [word for word, g in found.items() if g.level and g.optimistic]
    return {"operating_point": {"shown": not any(g.level for g in found.values()),
                                **({"why": [g.text for g in found.values()]} if found else {}),
                                **({"optimistic": easy} if easy else {})}}


def listing_sources(req: PartRequirement, fields: dict,
                    readings: dict[str, list[Reading]]) -> dict[str, dict]:
    """``{field: source}`` for the distributor's values: the conditions the vendor
    gives, whether that is the operating point, and every vendor's where they differ."""
    point, out = for_candidate(req, readings).point(), {}
    for field, found in readings.items():
        x = next((x for x in found if x.value is fields[field]), found[0])
        out[field] = {
            "source": "distributor",
            **({"conditions": x.qualifier} if x.qualifier else {}),
            **({"basis": x.basis} if x.basis else {}),
            **point_source(field, {**gaps(field, reading_conditions(req.part_class, x), point),
                                   **_unsaid_sense(_ranking_constraint(req, field))}, req),
            **({"vendors_differ": [y.to_dict() for y in found]} if len(found) > 1 else {})}
    return out


def _unsaid_sense(con: Constraint | None) -> dict[str, Gap]:
    """No listing says which current a switch current limit is on."""
    return sense_gap(con.senses if con else None, None)


def hold_to_point(chk: Check, found: dict[str, Gap]) -> Check:
    """Hold a check to the operating point (#590). A pass on a value that is not given
    there is ``marginal``; a miss stands, unless the value was measured where the part
    does worse than in the project, or is another figure than the one asked for."""
    if chk.actual is None or not found:
        return chk
    if chk.status == "meets" and any(g.level for g in found.values()):
        chk.status = "marginal"
        chk.elsewhere = all(g.level < 3 for g in found.values())
    elif chk.status == "fails" and any(g.level in (0, 4) for g in found.values()):
        chk.status = "marginal"
    chk.note = "; ".join(t for t in (chk.note, *(g.text for g in found.values())) if t)
    return chk


def hold_to_sides(chk: Check, con: Constraint, larger: Quantity | None) -> Check:
    """A gate rated +6 V and -4 V takes a 5 V drive, one way only (#591): a miss on the
    smaller side alone does not rule the part out."""
    if larger is not None and chk.status == "fails" and _check_constraint(
            con, {con.field: larger}).status == "meets":
        chk.status = "marginal"
        chk.note = (f"{chk.actual} on one side of zero and {larger.display()} on the other: "
                    f"only one of them is enough")
    return chk


def _differ_note(rows: list[dict]) -> str:
    return ("vendors differ: " + ", ".join(f"{r['source']} {r['value']}" for r in rows)
            + "; judged on the least favourable")


_JUNCTION_NOTE = "the range is the junction's: the part's own heating comes on top of the ambient"


def _judge(con: Constraint, fields: dict, found: list[Reading], part_class: str,
           point: dict[str, Asked]) -> Check:
    """One constraint, against every vendor's value when they differ: the worst
    check stands, and its note names them all. Each is held to the operating point."""
    if not found:
        return _check_constraint(con, fields)
    checks = []
    for x in sorted(found, key=lambda x: x.value is not fields.get(con.field)):
        far = gaps(con.field, reading_conditions(part_class, x), point)
        chk = hold_to_point(hold_to_sides(
            _check_constraint(con, {con.field: x.value}), con, x.larger),
            {**far, **_unsaid_sense(con)})
        if x.qualifier and all(g.level == 1 for g in far.values()):
            # said here where no gap says it
            chk.note = "; ".join(t for t in (chk.note, f"given at {x.qualifier}") if t)
        if x.basis:
            chk.note = "; ".join(t for t in (chk.note, x.basis) if t)
        if con.field == "gate_threshold_voltage" and con.op in (">=", "range") \
                and chk.status == "meets":      # "Vgs(th) (Max) @ Id"
            chk.status = "marginal"
            chk.note = "; ".join(t for t in (chk.note, "the listing gives only the maximum") if t)
        if con.field == "operating_temperature" and "TJ" in x.raw.upper():
            chk.note = "; ".join(t for t in (chk.note, _JUNCTION_NOTE) if t)
        checks.append(chk)
    chk = max(checks, key=lambda c: _STATUS_ORDER[c.status])
    if len(found) > 1:
        note = _differ_note([x.to_dict() for x in found])
        chk.note = f"{chk.note}; {note}" if chk.note else note
    return chk


def _note_status_conflict(checks: list[Check], candidate: dict) -> None:
    """Name the vendors in the lifecycle check when their statuses differ."""
    rows = next((c["values"] for c in candidate.get("parameter_conflicts") or []
                 if isinstance(c, dict) and c.get("parameter") == "product_status"), None)
    for chk in checks:
        if rows and chk.field == "lifecycle":
            note = _differ_note(rows)
            chk.note = f"{chk.note}; {note}" if chk.note else note


def evaluate_candidate(req: PartRequirement, candidate: dict,
                       fields: Optional[dict] = None,
                       readings: dict[str, list[Reading]] | None = None,
                       ) -> CandidateEvaluation:
    """Evaluate one PartListing-shaped candidate dict against the spec.

    Fails iff any check fails; marginal when clean of failures but at least
    one check is marginal (tolerance-band near-miss or missing field).
    ``fields`` and ``readings`` are :func:`settle_fields`' when not given.
    """
    if fields is None:
        fields, readings = settle_fields(req, candidate)
    readings = readings or {}
    point = for_candidate(req, readings).point()
    checks: list[Check] = []
    for con in req.constraints:
        checks.append(_judge(con, fields, readings.get(con.field, []),
                             req.part_class, point))
    if req.package_ceiling:
        pkg_raw = fields.get("package_raw") or fields.get("package")
        req_disp = f"<= {normalize_package(req.package_ceiling)}"
        if pkg_raw is None:
            checks.append(Check("package", "<=", req_disp, None, "marginal",
                                "candidate package unknown"))
        else:
            packages = readings.get("package", [])
            raws = [x.raw for x in packages] or [str(pkg_raw)]
            chk = max((_package_check(raw, req.package_ceiling, req_disp) for raw in raws),
                      key=lambda c: _STATUS_ORDER[c.status])
            if len(packages) > 1:
                note = _differ_note([x.to_dict() for x in packages])
                chk.note = f"{chk.note}; {note}" if chk.note else note
            checks.append(chk)
    if req.availability is not None:
        checks.extend(_check_availability(req.availability, candidate))
        _note_status_conflict(checks, candidate)
    evaluation = CandidateEvaluation(status="meets", checks=checks)
    evaluation.rejudge()
    return evaluation
