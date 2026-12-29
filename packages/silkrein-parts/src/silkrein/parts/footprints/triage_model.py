"""1c. Requirement model: ``Constraint``, ``AvailabilityFloor``, ``PartRequirement``.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any, Optional

from silkrein.parts.extraction.electrical_characteristics import QUANTITIES
from silkrein.parts.footprints.triage_board import Board
from silkrein.parts.footprints.triage_classes import CLASS_ATTRIBUTE_MAPS
from silkrein.parts.footprints.triage_conditions import SENSED, SENSES, Asked, OperatingPoint
from silkrein.parts.footprints.triage_directions import (
    COMPUTED_FIELDS,
    HARD_LIMIT_FIELDS,
    JUNCTION_FIELDS,
    MAGNITUDE_FIELDS,
    RAIL_FIELDS,
    SIZE_FIELDS,
    SPAN_FIELDS,
    better_direction,
)
from silkrein.parts.footprints.triage_units import (
    DEFAULT_TOLERANCE,
    Quantity,
    _resolve_unit,
    refuse_unknown_keys,
    tidy,
)

# =============================================================================
# 1c. Requirement model
# =============================================================================

VALID_OPS = ("==", "<=", ">=", "range", "enum")


def _to_canonical(value: Any, unit: Optional[str]) -> Optional[Quantity]:
    """Convert a spec-side ``(value, unit)`` pair to a canonical Quantity."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not unit:
        return Quantity(float(value), "")
    resolved = _resolve_unit(str(unit))
    if resolved is None:
        return None
    canon, scale = resolved
    return Quantity(tidy(float(value) * scale), canon)


#: Units that are written with a prefix as often as without: 300 of them may be 300 mA.
_PREFIXED = frozenset({"V", "A", "ohm", "Hz", "H", "F", "C", "s", "W", "Vpp",
                       "V/degC", "A/sqrtHz"})
#: Names that say the unit themselves: ``gain_bandwidth_hz``.
_UNIT_IN_NAME = re.compile(r"_(?:hz|v|db|dbm|pct|bps|kb|v_per_us|nv_sqrthz)$")


#: The unit of each class field in such a unit that no datasheet table has.
_LISTED_UNITS = {"capacitance": "F", "resistance": "ohm", "voltage_rating": "V",
                 "power_rating": "W"}


def lacks_unit(field: str, unit: str | None, canonical: str) -> bool:
    """Is a bare number for ``field``, whose values are in ``canonical``, ambiguous (#591)?"""
    return not unit and canonical in _PREFIXED and not _UNIT_IN_NAME.search(field)


def _check_unit(field: str, value: Any, unit: str | None) -> None:
    ends = value if isinstance(value, (list, tuple)) else [value]
    if not any(isinstance(v, (int, float)) and not isinstance(v, bool) for v in ends):
        return
    canonical = _LISTED_UNITS.get(field) or QUANTITIES.get(field, ("",))[0]
    if lacks_unit(field, unit, canonical):
        msg = (f"constraint {field!r}: {value!r} has no unit: give \"{canonical}\", or it "
               f"with a prefix, such as \"m{canonical}\"")
        raise ValueError(msg)


def _computed_unit(field: str, op: str, value: Any, unit: str | None) -> str:
    """The unit of a constraint on a computed field (#594). Its number needs a unit even in
    degrees, a margin may be in K, and only the op that means something is taken."""
    want = COMPUTED_FIELDS[field]
    asked = "degC" if unit == "K" and field == "junction_margin" else unit
    only = ">=" if better_direction(field) == "higher" else "<="
    if op != only:
        msg = f"constraint {field!r} takes only {only!r}, not {op!r}"
        raise ValueError(msg)
    got = _to_canonical(value, asked) if asked else None
    if got is None or got.unit != want or not math.isfinite(got.value):
        shown = "K" if field == "junction_margin" else want.replace("degC", "C")
        msg = f"constraint {field!r}: {value!r} {unit or 'without a unit'} is no number in {shown}"
        raise ValueError(msg)
    return asked


def _size_unit(field: str, op: str, value: Any, unit: str | None) -> str:
    """The unit of a constraint on a size (#595): the one its name says, if none is given."""
    want = SIZE_FIELDS[field]
    if op != "<=":
        msg = f"constraint {field!r} takes only '<=', not {op!r}"
        raise ValueError(msg)
    got = _to_canonical(value, unit or want)
    if got is None or got.unit != want or not 0 < got.value < math.inf:
        msg = f"constraint {field!r}: {value!r} {unit or ''} is no positive size in {want}"
        raise ValueError(msg)
    return unit or want


#: Fields without a marginal band: what does not fit by 0.1 mm does not fit.
_NO_BAND = HARD_LIMIT_FIELDS | JUNCTION_FIELDS | SIZE_FIELDS.keys()


def _default_tolerance(field: str) -> float:
    """The marginal band a constraint gets when it states none (#578)."""
    return 0.0 if field in _NO_BAND else DEFAULT_TOLERANCE


def _check_span_op(field: str, op: str) -> None:
    """Refuse a one-sided op on a span: ``supply_voltage_v >= 1.8`` was true
    of a 10..36 V part, because the span's top reaches 1.8 (#578)."""
    if field in SPAN_FIELDS and op in (">=", "<="):
        msg = (f"constraint {field!r} is an operating span, and {op!r} does not "
               f"say whether the part runs at that voltage: use '==' (the span "
               f"includes the value) or 'range' (the span covers [lo, hi], e.g. "
               f"the rail with its tolerance)")
        raise ValueError(msg)


def _check_senses(field: str, senses: Any) -> None:
    if field != SENSED:
        msg = f"constraint {field!r} takes no senses: it says which current a {SENSED} is on"
        raise ValueError(msg)
    if senses not in SENSES:
        msg = f"constraint {field!r}: senses must be one of {', '.join(SENSES)}, not {senses!r}"
        raise ValueError(msg)


def _check_sign(field: str, op: str, value: Any) -> None:
    """Refuse a negative value that would be read the other way round (#591).

    A field compared by size has no sign, and the input limit of a -12 V rail must
    lie *below* -12 V: ``input_voltage_max >= -12`` is true of a -5 V part."""
    ends = value if isinstance(value, (list, tuple)) else [value]
    if not any(isinstance(v, (int, float)) and not isinstance(v, bool) and v < 0 for v in ends):
        return
    if field in MAGNITUDE_FIELDS:
        msg = (f"constraint {field!r} is compared by its size, for a P-channel part too: "
               f"give the value without its sign")
        raise ValueError(msg)
    if field in RAIL_FIELDS and op in (">=", "<="):
        want = "<=" if better_direction(field) == "higher" else ">="
        if op != want:
            msg = (f"constraint {field!r} {op} {value:g}: on a negative rail a limit that "
                   f"reaches further is lower, so write {want!r}")
            raise ValueError(msg)


@dataclass
class Constraint:
    """One typed parametric constraint.

    ``value`` stays in the spec's own unit; :meth:`canonical` converts. For
    ``range`` the value is ``[lo, hi]``; for ``enum`` a list of allowed
    strings. ``tolerance`` is the relative marginal band for numeric ops;
    unset, it is 10 %, or 0 for an operating limit (``HARD_LIMIT_FIELDS``).
    A span field (``SPAN_FIELDS``) takes only ``==`` and ``range``. A number needs its
    unit, unless the field's name says it or there is only one: 300 may be mA or A.
    ``senses`` asks for the limit on the ``peak`` or the ``valley`` current, of a
    ``switch_current_limit`` alone (#727).
    """

    field: str
    op: str
    value: Any
    unit: Optional[str] = None
    tolerance: float | None = None
    senses: str | None = None

    def __post_init__(self) -> None:
        if self.senses is not None:
            _check_senses(self.field, self.senses)
        if self.tolerance is None:
            self.tolerance = _default_tolerance(self.field)
        if self.op not in VALID_OPS:
            raise ValueError(
                f"constraint {self.field!r}: unknown op {self.op!r} "
                f"(valid: {', '.join(VALID_OPS)})"
            )
        if not self.unit and self.field.endswith("_nv_sqrthz") and self.op != "enum":
            self.unit = "nV/√Hz"
        if self.field in COMPUTED_FIELDS:
            self.unit = _computed_unit(self.field, self.op, self.value, self.unit)
            if self.tolerance and self.field in JUNCTION_FIELDS:
                msg = (f"constraint {self.field!r} takes no tolerance: it is judged with the "
                       f"board model's own band")
                raise ValueError(msg)
        if self.field in SIZE_FIELDS:
            self.unit = _size_unit(self.field, self.op, self.value, self.unit)
        _check_unit(self.field, self.value, self.unit)
        _check_span_op(self.field, self.op)
        _check_sign(self.field, self.op, self.value)
        if self.op == "range":
            try:
                lo, hi = self.value
            except (TypeError, ValueError):
                raise ValueError(
                    f"constraint {self.field!r}: range value must be [lo, hi], "
                    f"got {self.value!r}"
                ) from None
            self.value = [lo, hi]
        if self.op == "enum":
            if not isinstance(self.value, (list, tuple)) or not self.value:
                raise ValueError(
                    f"constraint {self.field!r}: enum value must be a non-empty "
                    f"list, got {self.value!r}"
                )
            self.value = [str(v) for v in self.value]

    # -- interchange ---------------------------------------------------------

    def to_dict(self) -> dict:
        d = {"field": self.field, "op": self.op, "value": self.value,
             "unit": self.unit}
        if self.tolerance != _default_tolerance(self.field):
            d["tolerance"] = self.tolerance
        if self.senses:
            d["senses"] = self.senses
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Constraint":
        if not isinstance(d, dict):
            raise ValueError(f"constraint must be a dict, got {type(d).__name__}")
        missing = [k for k in ("field", "op", "value") if k not in d]
        if missing:
            raise ValueError(f"constraint missing key(s): {', '.join(missing)}")
        refuse_unknown_keys(d, f"constraint {d['field']!r}",
                            ("field", "op", "value", "unit", "tolerance", "senses"))
        return cls(
            field=str(d["field"]),
            op=str(d["op"]),
            value=d["value"],
            unit=d.get("unit"),
            tolerance=(None if d.get("tolerance") is None
                       else float(d["tolerance"])),
            senses=d.get("senses"),
        )

    # -- display -------------------------------------------------------------

    def required_display(self) -> str:
        if self.op == "range":
            lo, hi = self.value
            u = self.unit or ""
            return f"{lo}..{hi} {u}".rstrip() + (f" ({self.senses})" if self.senses else "")
        if self.op == "enum":
            return " | ".join(self.value)
        u = self.unit or ""
        return f"{self.op} {self.value} {u}".rstrip() + (
            f" ({self.senses})" if self.senses else "")


@dataclass
class AvailabilityFloor:
    """Minimum sourcing bar: stock on hand + lifecycle + optional price cap.

    ``lifecycle`` is one of:
      * ``"active"`` — only Active meets; NRND/unknown are marginal;
        Obsolete-class statuses fail.
      * ``"active_or_nrnd"`` — Active *and* NRND both meet (NRND is
        explicitly acceptable here); unknown is marginal; Obsolete-class
        statuses still fail.
      * ``"any"`` — skip the lifecycle check.

    ``max_unit_price`` (when set) caps the candidate's ``unit_price``: over
    the cap fails with a ``price`` violation; a candidate with no price is
    marginal (missing data never silently passes).

    ``max_moq`` (when set) caps the candidate's minimum order quantity: a
    part you must buy 3000 of fails a ``max_moq: 10`` floor with a ``moq``
    violation. The candidate's MOQ is its ``minimum_order_quantity`` field
    (both distributor backends populate it from the live payload); when that
    is absent the smallest price-break quantity stands in (the ``supply.py``
    convention); when neither exists the check is marginal.
    """

    min_stock: int = 1
    lifecycle: str = "active"
    max_unit_price: Optional[float] = None
    max_moq: Optional[int] = None

    def to_dict(self) -> dict:
        d = {"min_stock": self.min_stock, "lifecycle": self.lifecycle}
        if self.max_unit_price is not None:
            d["max_unit_price"] = self.max_unit_price
        if self.max_moq is not None:
            d["max_moq"] = self.max_moq
        return d

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> Optional["AvailabilityFloor"]:
        if d is None:
            return None
        if not isinstance(d, dict):
            raise ValueError("availability must be a dict or null")
        refuse_unknown_keys(d, "availability",
                            ("min_stock", "lifecycle", "max_unit_price", "max_moq"))
        mp = d.get("max_unit_price")
        mq = d.get("max_moq")
        return cls(
            min_stock=int(d.get("min_stock", 1)),
            lifecycle=str(d.get("lifecycle", "active")).lower(),
            max_unit_price=(float(mp) if mp is not None else None),
            max_moq=(int(mq) if mq is not None else None),
        )


def _positive(value: Any, what: str, *, zero_ok: bool = False) -> float:
    ok = (isinstance(value, (int, float)) and not isinstance(value, bool)
          and math.isfinite(value) and (value > 0 or (zero_ok and value == 0)))
    if not ok:
        msg = f"{what} must be a number {'>= 0' if zero_ok else '> 0'}, got {value!r}"
        raise ValueError(msg)
    return float(value)


@dataclass
class Build:
    """The production run the part is bought for (#579): price breaks, minimum
    orders and stock are judged at :attr:`need` pieces, not at one."""

    boards: int
    qty_per_board: float = 1
    attrition_pct: float = 0.0

    @property
    def need(self) -> int:
        """Pieces to have in hand, attrition included."""
        pieces = self.boards * self.qty_per_board * (100.0 + self.attrition_pct) / 100.0
        return math.ceil(round(pieces, 6))

    def to_dict(self) -> dict:
        return {"boards": self.boards, "qty_per_board": self.qty_per_board,
                "attrition_pct": self.attrition_pct}

    @classmethod
    def from_dict(cls, d: dict | None) -> Build | None:
        if d is None:
            return None
        if not isinstance(d, dict) or "boards" not in d:
            msg = "build must be {boards, qty_per_board, attrition_pct}"
            raise ValueError(msg)
        refuse_unknown_keys(d, "build", ("boards", "qty_per_board", "attrition_pct"))
        boards = _positive(d["boards"], "build.boards")
        if boards != int(boards):
            msg = f"build.boards must be a whole number, got {d['boards']!r}"
            raise ValueError(msg)
        return cls(boards=int(boards),
                   qty_per_board=_positive(d.get("qty_per_board", 1), "build.qty_per_board"),
                   attrition_pct=_positive(d.get("attrition_pct", 0), "build.attrition_pct",
                                           zero_ok=True))


@dataclass
class Currency:
    """The currency prices are compared in, and what one unit of each other
    currency is worth in it (``{"base": "USD", "rates": {"EUR": 1.08}}``)."""

    base: str
    rates: dict[str, float] = dc_field(default_factory=dict)

    def rate(self, code: str) -> float:
        return self.rates[code]

    def to_dict(self) -> dict:
        return {"base": self.base, "rates": dict(self.rates)}

    @classmethod
    def from_dict(cls, d: dict | None) -> Currency | None:
        if d is None:
            return None
        if (not isinstance(d, dict) or not d.get("base")
                or not isinstance(d.get("rates") or {}, dict)):
            msg = 'currency must be {"base": "USD", "rates": {"EUR": ...}}'
            raise ValueError(msg)
        refuse_unknown_keys(d, "currency", ("base", "rates"))
        base = str(d["base"]).strip().upper()
        rates = {str(k).strip().upper(): _positive(v, f"currency.rates.{k}")
                 for k, v in (d.get("rates") or {}).items()}
        if rates.get(base, 1.0) != 1.0:
            msg = f"currency.rates.{base} must be 1: {base} is the base"
            raise ValueError(msg)
        return cls(base=base, rates={**rates, base: 1.0})


@dataclass
class PartRequirement:
    """A structured part spec: class + constraints + package/availability floors.

    Interchange shape is documented in the module docstring; ``from_dict`` /
    ``to_dict`` round-trip it. Part classes are data (``CLASS_ATTRIBUTE_MAPS``
    keys); each carries its own canonical fields (gain_bandwidth_hz, bits,
    sample_rate_hz, ...) — nothing here is LDO-specific.
    """

    part_class: str
    constraints: list[Constraint] = dc_field(default_factory=list)
    package_ceiling: Optional[str] = None
    availability: Optional[AvailabilityFloor] = None
    priorities: list[str] = dc_field(default_factory=list)
    build: Build | None = None
    currency: Currency | None = None
    operating_point: OperatingPoint | None = None
    board: Board | None = None

    def __post_init__(self) -> None:
        """Refuse a negative supply of a part that runs between two rails (#590)."""
        supply = self.operating_point and self.operating_point.asked.get("supply")
        cmap = CLASS_ATTRIBUTE_MAPS.get(self.part_class, {"fields": ()})
        if supply and supply.span[0] < 0 and any(
                s.field == "supply_voltage_v" for s in cmap["fields"]):
            msg = (f"operating_point: the supply of a part of class {self.part_class} counts "
                   f"from rail to rail, so it is positive: ±15 V is 30 V")
            raise ValueError(msg)

    def point(self) -> dict[str, Asked]:
        """Where the project runs the part, by :data:`~.triage_conditions.RULES` word.

        A spec that states no load but wants ``output_current >= 300 mA`` runs a
        regulator at 300 mA: its dropout at 10 mA is not the one asked about (#590)."""
        point = dict(self.operating_point.asked) if self.operating_point else {}
        loads = [q.value for c in self.constraints
                 if c.field == "output_current" and c.op in (">=", "==")
                 and (q := _to_canonical(c.value, c.unit)) is not None and q.unit == "A"]
        if loads and "load" not in point:
            point["load"] = Asked((max(loads),) * 2, implied=True)
        return point

    def to_dict(self) -> dict:
        return {
            "part_class": self.part_class,
            "constraints": [c.to_dict() for c in self.constraints],
            "package_ceiling": self.package_ceiling,
            "availability": (self.availability.to_dict()
                             if self.availability else None),
            "priorities": list(self.priorities),
            **({"build": self.build.to_dict()} if self.build else {}),
            **({"currency": self.currency.to_dict()} if self.currency else {}),
            **({"operating_point": self.operating_point.to_dict()}
               if self.operating_point else {}),
            **({"board": self.board.to_dict()} if self.board else {}),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PartRequirement":
        if not isinstance(d, dict):
            raise ValueError(f"spec must be a dict, got {type(d).__name__}")
        if not d.get("part_class"):
            raise ValueError("spec missing 'part_class'")
        refuse_unknown_keys(d, "spec", (
            "part_class", "constraints", "package_ceiling", "availability", "priorities",
            "build", "currency", "operating_point", "board"))
        return cls(
            part_class=str(d["part_class"]).lower().strip(),
            constraints=[Constraint.from_dict(c)
                         for c in (d.get("constraints") or [])],
            package_ceiling=d.get("package_ceiling"),
            availability=AvailabilityFloor.from_dict(d.get("availability")),
            priorities=[str(p) for p in (d.get("priorities") or [])],
            build=Build.from_dict(d.get("build")),
            currency=Currency.from_dict(d.get("currency")),
            operating_point=OperatingPoint.from_dict(d.get("operating_point")),
            board=Board.from_dict(d.get("board")),
        )


#: Of several constraints on one field, which kind decides the ranking.
_RANK_OPS = ("==", "range", ">=", "<=", "enum")


def _bound(con: Constraint) -> float:
    q = _to_canonical(con.value, con.unit)
    return q.value if q is not None else 0.0


def _window(low: Constraint, high: Constraint) -> Constraint | None:
    """``>= low`` and ``<= high`` as one ``range`` in ``low``'s unit, or
    ``None`` when the two are not in the same kind of unit."""
    lo, hi = (_to_canonical(c.value, c.unit) for c in (low, high))
    one = _to_canonical(1, low.unit)
    if lo is None or hi is None or one is None or lo.unit != hi.unit:
        return None
    return Constraint(low.field, "range", [low.value, hi.value / one.value], low.unit)


def _ranking_constraint(req: PartRequirement, field: str) -> Constraint | None:
    """The constraint ``field`` is ranked by, whatever order the spec lists them,
    and by which its value is chosen where vendors disagree on it (#581).

    One constraint is that one. Of several, a target (``==``, then ``range``)
    decides; else, with a floor and a ceiling, the one on the field's better
    side, or the window between them when neither side is better."""
    cons = sorted((c for c in req.constraints if c.field == field),
                  key=lambda c: (_RANK_OPS.index(c.op), c.required_display()))
    if len(cons) < 2 or cons[0].op in ("==", "range", "enum"):
        return cons[0] if cons else None
    floors, caps = ([c for c in cons if c.op == op] for op in (">=", "<="))
    low = max(floors, key=_bound) if floors else None
    high = min(caps, key=_bound) if caps else None
    if low is None or high is None:
        return low or high
    better = better_direction(field)
    if better is None:
        return _window(low, high) or low
    return low if better == "higher" else high
