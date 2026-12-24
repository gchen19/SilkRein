"""4. Ranking and rationale: priorities, rank key, the why-over-next explanation.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

from typing import Any, Optional

from silkrein.parts.extraction.electrical_characteristics import QUANTITIES
from silkrein.parts.footprints.triage_checks import (
    _check_constraint,
    _interval_display,
    _is_interval,
    _target,
    set_point,
)
from silkrein.parts.footprints.triage_directions import (
    SETTABLE_FIELDS,
    badness,
    better_direction,
)
from silkrein.parts.footprints.triage_evidence import evidence, flattered_by, unlike
from silkrein.parts.footprints.triage_model import (
    Constraint,
    PartRequirement,
    _ranking_constraint,
)
from silkrein.parts.footprints.triage_packages import (
    normalize_package,
    package_area,
    package_size,
)
from silkrein.parts.footprints.triage_ties import standing, tie_note
from silkrein.parts.footprints.triage_units import (
    Quantity,
    difference,
    tidy,
)

# =============================================================================
# 4. Ranking + rationale
# =============================================================================

_SPECIAL_PRIORITIES = ("package", "stock", "price", "lifecycle")
_WORST = float("inf")


def _effective_priorities(req: PartRequirement) -> list[str]:
    """Spec priorities, defaulted, deduped, with the availability tail pinned."""
    pri = list(req.priorities)
    if not pri:
        pri = (["package"] if req.package_ceiling else []) + \
              [c.field for c in req.constraints]
    for tail in ("stock", "price", "lifecycle"):
        if tail not in pri:
            pri.append(tail)
    seen: set = set()
    out: list[str] = []
    for p in pri:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _constraint_for(req: PartRequirement, field: str) -> Optional[Constraint]:
    for c in req.constraints:
        if c.field == field:
            return c
    return None


def undirected_error(req: PartRequirement, names: list[str]) -> str | None:
    """Refuse to rank on a field with no better direction and no constraint.

    Ranking it anyway put the lowest value first, whatever the field (#577)."""
    bad = [n for n in dict.fromkeys(names)
           if n not in _SPECIAL_PRIORITIES and better_direction(n) is None
           and _constraint_for(req, n) is None]
    if not bad:
        return None
    return (f"cannot rank on {', '.join(bad)}: neither more nor less is better "
            f"for such a field. Add a constraint that says what is wanted "
            f"('==' or 'range' for a number, '==' or 'enum' for text), or drop "
            f"it from the ranking")


def comparable_value(field: str, con: Constraint | None, fields: dict) -> Any:
    """The field's value for ranking: an adjustable part's is what it would be
    set to, so it ranks level with a fixed part at that voltage (#582). ``None`` in
    another unit: a tolerance of 0.3 nH is no smaller than one of 2 %."""
    val = fields.get(field)
    if isinstance(val, Quantity) and val.unit != QUANTITIES.get(field, (val.unit,))[0]:
        return None
    if con is not None and field in SETTABLE_FIELDS and _is_interval(val):
        return set_point(con, val)
    return val


def _priority_component(pri: str, req: PartRequirement, candidate: dict,
                        fields: dict) -> float:
    """Lower-is-better scalar for one priority axis. Missing data = worst."""
    if pri == "package":
        area = package_area(fields.get("package_raw") or fields.get("package"))
        return area if area is not None else _WORST
    if pri == "stock":
        stock = candidate.get("quantity_available")
        return -float(stock) if stock is not None else 0.0
    if pri == "price":
        price = candidate.get("unit_price")
        return float(price) if isinstance(price, (int, float)) else _WORST
    if pri == "lifecycle":
        return 0.0 if str(candidate.get("product_status") or "") \
            .strip().lower() == "active" else 1.0
    con = _ranking_constraint(req, pri)
    val = comparable_value(pri, con, fields)
    if isinstance(val, Quantity):
        if con is not None and con.op == ">=":
            return -val.value
        if con is not None and con.op in ("==", "range"):
            target = _target(con)
            return _WORST if target is None else abs(difference(val.value, target))
        return badness(pri, val.value) if con is None else val.value
    if val is None:
        return _WORST
    # textual field: satisfied-constraint-first, else stable on the text
    if con is not None:
        return 0.0 if _check_constraint(con, fields).status == "meets" else 1.0
    return 0.0


def _rank_key(entry: dict, priorities: list[str],
              req: PartRequirement) -> tuple:
    parts: list = [entry["evaluation"].tier]
    for p in priorities:
        value = tidy(_priority_component(p, req, entry["candidate"], entry["fields"]))
        if (tied := standing(entry, p)) is not None:
            value = tied.group          # parts the board model cannot tell apart (#594)
        parts.append((_WORST if value == _WORST else evidence(p, entry), value))
    parts.append(str(entry["candidate"].get("mpn") or ""))
    return tuple(parts)


def _fmt_axis(pri: str, entry: dict) -> str:
    """Human display of one priority axis for one candidate."""
    cand, fields = entry["candidate"], entry["fields"]
    if pri == "package":
        raw = fields.get("package_raw") or fields.get("package")
        name = normalize_package(raw)
        return f"{name}, {package_size(raw).display()}" if name else "unknown"
    if pri == "stock":
        s = cand.get("quantity_available")
        return f"{int(s)}" if s is not None else "unknown"
    if pri == "price":
        p = cand.get("unit_price")
        return f"{p:g} {cand.get('currency') or 'USD'}" \
            if isinstance(p, (int, float)) else "unknown"
    if pri == "lifecycle":
        return str(cand.get("product_status") or "unknown")
    v = fields.get(pri)
    if isinstance(v, Quantity):
        return v.display()
    if _is_interval(v):
        return _interval_display(v)
    return str(v) if v is not None else "unknown"


def _unknown_axis(pri: str, req: PartRequirement, entry: dict) -> bool:
    """Is this axis unknown for the candidate, so that no order may be claimed? An unknown
    stock or lifecycle ranks beside an empty or an inactive one, but is not one."""
    key = {"stock": "quantity_available", "lifecycle": "product_status"}.get(pri)
    if key:
        return entry["candidate"].get(key) in (None, "")
    return _priority_component(pri, req, entry["candidate"],
                               entry["fields"]) == _WORST


_AXIS_VERB = {"package": "smaller package", "stock": "more stock",
              "price": "cheaper", "lifecycle": "better lifecycle"}


def tier_why(entry: dict, nxt: dict) -> str:
    """Why ``entry`` ranks before ``nxt``, whose status or evidence is worse."""
    mpn = nxt["candidate"].get("mpn") or "?"
    if entry["evaluation"].status == "meets":
        return f"meets all constraints while {mpn} is {nxt['evaluation'].status}"
    return (f"every value passes, if not all given at the operating point, while {mpn} "
            f"is near a limit or lacks a value")


def _why_over_next(entry: dict, nxt: dict, priorities: list[str],
                   req: PartRequirement) -> str:
    return (_why(entry, nxt, priorities, req) + _passed_over(entry, nxt, priorities, req)
            + tie_note(entry, nxt, priorities))


def _passed_over(entry: dict, nxt: dict, priorities: list[str], req: PartRequirement) -> str:
    """Name each priority of the caller's that could not decide because neither part has a
    value (#678)."""
    ka, kb = (_rank_key(e, priorities, req) for e in (entry, nxt))
    if ka[0] != kb[0]:
        return ""
    lost = []
    for p, a, b in zip(priorities, ka[1:], kb[1:], strict=False):
        if a != b:
            break
        if p in req.priorities and _unknown_axis(p, req, entry) and _unknown_axis(p, req, nxt):
            lost.append(p)
    return f"; {' and '.join(lost)} could not decide: unknown for both" if lost else ""


def _why(entry: dict, nxt: dict, priorities: list[str], req: PartRequirement) -> str:
    ka = _rank_key(entry, priorities, req)
    kb = _rank_key(nxt, priorities, req)
    nxt_mpn = nxt["candidate"].get("mpn") or "?"
    if ka[0] < kb[0]:
        return tier_why(entry, nxt)
    axes = ["status"] + priorities + ["mpn"]
    for i in range(1, len(ka)):
        if ka[i] != kb[i]:
            axis = axes[i]
            if axis == "mpn":
                break
            if _unknown_axis(axis, req, nxt):
                name = "package size" if axis == "package" else axis
                return (f"{name} is unknown for {nxt_mpn}, which ranks after "
                        f"({_fmt_axis(axis, entry)} vs {_fmt_axis(axis, nxt)})")
            if ka[i][0] and ka[i][0] != kb[i][0]:
                return (f"{axis} is less certain for {nxt_mpn}, which ranks after: "
                        f"{flattered_by(axis, nxt)} "
                        f"({_fmt_axis(axis, entry)} vs {_fmt_axis(axis, nxt)})")
            if ka[i][0] != kb[i][0]:
                return (f"{axis} is not given at the operating point for {nxt_mpn}, "
                        f"which ranks after "
                        f"({_fmt_axis(axis, entry)} vs {_fmt_axis(axis, nxt)})")
            verb = _AXIS_VERB.get(axis, f"better {axis}")
            return (f"{verb} than {nxt_mpn} "
                    f"({_fmt_axis(axis, entry)} vs {_fmt_axis(axis, nxt)})"
                    f"{unlike(axis, entry, nxt)}")
    return f"ties with {nxt_mpn}; MPN order"
