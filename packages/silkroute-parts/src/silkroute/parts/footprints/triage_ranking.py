"""4. Ranking and rationale: priorities, rank key, the why-over-next explanation.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from silkroute.parts.footprints.triage_checks import (
    _STATUS_ORDER,
    _check_constraint,
    _interval_display,
    _is_interval,
)
from silkroute.parts.footprints.triage_directions import better_direction
from silkroute.parts.footprints.triage_model import (
    Constraint,
    PartRequirement,
    _to_canonical,
)
from silkroute.parts.footprints.triage_packages import (
    normalize_package,
    package_area,
)
from silkroute.parts.footprints.triage_units import (
    Quantity,
)

# =============================================================================
# 4. Ranking + rationale
# =============================================================================

_SPECIAL_PRIORITIES = ("package", "stock", "price", "lifecycle")
_WORST = float("inf")
#: Of several constraints on one field, which kind decides the ranking.
_RANK_OPS = ("==", "range", ">=", "<=", "enum")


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
    """The constraint ``field`` is ranked by, whatever order the spec lists them.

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
    val = fields.get(pri)
    con = _ranking_constraint(req, pri)
    if isinstance(val, Quantity):
        if con is not None and con.op == ">=":
            return -val.value
        if con is not None and con.op in ("==", "range"):
            target = _to_canonical(
                con.value if con.op == "=="
                else (con.value[0] + con.value[1]) / 2.0, con.unit)
            return abs(val.value - target.value) if target else _WORST
        if con is None and better_direction(pri) == "higher":
            return -val.value
        return val.value  # "<=", or unconstrained and lower is better
    if val is None:
        return _WORST
    # textual field: satisfied-constraint-first, else stable on the text
    if con is not None:
        return 0.0 if _check_constraint(con, fields).status == "meets" else 1.0
    return 0.0


def _rank_key(entry: dict, priorities: list[str],
              req: PartRequirement) -> tuple:
    parts: list = [_STATUS_ORDER[entry["evaluation"].status]]
    for p in priorities:
        parts.append(_priority_component(p, req, entry["candidate"],
                                         entry["fields"]))
    parts.append(str(entry["candidate"].get("mpn") or ""))
    return tuple(parts)


def _fmt_axis(pri: str, entry: dict) -> str:
    """Human display of one priority axis for one candidate."""
    cand, fields = entry["candidate"], entry["fields"]
    if pri == "package":
        pkg = normalize_package(fields.get("package_raw")
                                or fields.get("package")) or "unknown"
        return pkg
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


_AXIS_VERB = {"package": "smaller package", "stock": "more stock",
              "price": "cheaper", "lifecycle": "better lifecycle"}


def _why_over_next(entry: dict, nxt: dict, priorities: list[str],
                   req: PartRequirement) -> str:
    ka = _rank_key(entry, priorities, req)
    kb = _rank_key(nxt, priorities, req)
    nxt_mpn = nxt["candidate"].get("mpn") or "?"
    if ka[0] < kb[0]:
        return (f"meets all constraints while {nxt_mpn} is "
                f"{nxt['evaluation'].status}")
    axes = ["status"] + priorities + ["mpn"]
    for i in range(1, len(ka)):
        if ka[i] != kb[i]:
            axis = axes[i]
            if axis == "mpn":
                break
            verb = _AXIS_VERB.get(axis, f"better {axis}")
            return (f"{verb} than {nxt_mpn} "
                    f"({_fmt_axis(axis, entry)} vs {_fmt_axis(axis, nxt)})")
    return f"ties with {nxt_mpn}; MPN order"
