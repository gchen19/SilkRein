"""Weighted and Pareto ranking for ``triage_parts`` (issue #460).

The default ranking (:mod:`triage_ranking`) is lexicographic: the first
priority decides and the rest only break ties. This module adds two more
modes over the same survivors:

* ``"weighted"`` — every attribute scores its ratio to the best value present (1.0
  is the best, 0.1 is ten times worse; :mod:`triage_scales` has the scales of what
  has no ratio), and a part's score is the geometric mean of those with the
  caller's weights (equal weights when none are given). The order of two parts that
  have every value does not depend on which others are in the list (#713).
* ``"pareto"`` — every attribute is turned into a *basis* value where higher is
  better (the margin against the requirement when the spec states one); the
  non-dominated set over these, then the next layer once that set is removed, and
  so on; each dominated row names the candidates that dominate it.

In both modes a part that meets every constraint still ranks above a marginal
one (the status key comes first, as in the default mode), and the MPN is the
last tie-break. The scale is stated in the result (``ranking.attributes``):
direction, basis, the scale actually used, and the missing-value policy. A
missing value is never imputed: in weighted mode it scores as one a thousand times
worse than the best (or as the worst one present, if that is worse still), it ranks
below every present value in Pareto mode, and is listed in the row's ``missing``.
So does a value not given at the spec's operating point, where another candidate's is
(#590), and one whose conditions may flatter it, where another's do not (#720).
"""
from __future__ import annotations

import math
from typing import Any

from silkrein.parts.footprints import triage_scales as scales
from silkrein.parts.footprints.triage_checks import _check_constraint
from silkrein.parts.footprints.triage_directions import (
    JUNCTION_FIELDS,
    badness,
    better_direction,
)
from silkrein.parts.footprints.triage_evidence import evidence, flattered_by
from silkrein.parts.footprints.triage_model import (
    Constraint,
    PartRequirement,
    _ranking_constraint,
    _to_canonical,
)
from silkrein.parts.footprints.triage_packages import package_area
from silkrein.parts.footprints.triage_ranking import (
    _fmt_axis,
    comparable_value,
    tier_why,
)
from silkrein.parts.footprints.triage_ties import standing, tie_note
from silkrein.parts.footprints.triage_units import Quantity, difference, tidy

#: The ``ranking`` modes ``triage_parts`` accepts; the first is the default.
RANKING_MODES = ("lexicographic", "weighted", "pareto")

_CHECK_SCORE = {"meets": 1.0, "marginal": 0.5, "fails": 0.0}
_MISSING_POLICY = {
    "weighted": f"missing value scores {scales.MISSING:g}, or as the worst present value "
                "if that is lower; never imputed; listed in the row's 'missing'",
    "pareto": "missing value ranks below every present value on this "
              "attribute; never imputed; listed in the row's 'missing'",
}
_TIE_BREAK = {
    "weighted": "status (meets, passes but not shown at the operating point, other "
                "marginal), then score (higher first), "
                "then MPN",
    "pareto": "status (meets, passes but not shown at the operating point, other "
              "marginal), then Pareto layer (1 = "
              "non-dominated), then MPN",
}


def _weights_error(weights: Any, known: set[str]) -> str | None:
    if not isinstance(weights, dict) or not weights:
        return "weights must be a non-empty {attribute: weight} dict"
    unknown = [str(k) for k in weights if k not in known]
    bad = [str(k) for k, w in weights.items()
           if isinstance(w, bool) or not isinstance(w, (int, float))
           or not math.isfinite(w) or w < 0]
    problems = [
        ("weights name unknown fields: " + ", ".join(unknown)) if unknown
        else None,
        ("weights must be finite numbers >= 0: " + ", ".join(bad)) if bad
        else None,
        "at least one weight must be > 0"
        if not bad and not any(w > 0 for w in weights.values()) else None,
    ]
    return next((p for p in problems if p), None)


def validate_ranking(mode: Any, weights: Any, known: set[str]) -> str | None:
    """Return an error string for a bad ``ranking`` / ``weights``, else None."""
    if mode not in RANKING_MODES:
        return f"unknown ranking {mode!r} (known: {', '.join(RANKING_MODES)})"
    if weights is None:
        return None
    if mode == "lexicographic":
        return "weights apply only to ranking='weighted' or 'pareto'"
    return _weights_error(weights, known)


# -----------------------------------------------------------------------------
# Per-attribute basis values (higher is better) and margins
# -----------------------------------------------------------------------------

def _rel(delta: float, ref: float) -> float:
    return delta / abs(ref) if ref else delta


def _is_numeric(con: Constraint) -> bool:
    vals = con.value if con.op == "range" else [con.value]
    return con.op in ("<=", ">=", "==", "range") and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals)


def _unit_clash(a: str, b: str) -> bool:
    return bool(a) and bool(b) and a != b


def _numeric_margin(con: Constraint, val: Quantity) -> float | None:
    """Signed relative margin of ``val`` against ``con`` (> 0 is inside)."""
    if con.op == "range":
        lo = _to_canonical(con.value[0], con.unit)
        hi = _to_canonical(con.value[1], con.unit)
        if lo is None or hi is None or _unit_clash(lo.unit, val.unit):
            return None
        span = difference(hi.value, lo.value)
        inside = min(difference(val.value, lo.value), difference(hi.value, val.value))
        return inside / span if span else inside
    target = _to_canonical(con.value, con.unit)
    if target is None or _unit_clash(target.unit, val.unit):
        return None
    t, v = target.value, val.value
    off = difference(v, t)
    return {">=": _rel(off, t), "<=": _rel(-off, t),
            "==": -_rel(abs(off), t)}.get(con.op)


def _field_axis(pri: str, req: PartRequirement, fields: dict) -> dict:
    """Basis/margin for a class field (numeric, interval or text)."""
    con = _ranking_constraint(req, pri)
    val = comparable_value(pri, con, fields)
    if val is None:
        return {"basis": None, "margin": None}
    if isinstance(val, Quantity):
        if con is None:
            return {"basis": -badness(pri, val.value), "margin": None, "unit": val.unit,
                    "level": scales.level(pri, val, higher=better_direction(pri) == "higher")}
        if _is_numeric(con):
            margin = _numeric_margin(con, val)
            return {"basis": margin, "margin": margin, "unit": val.unit,
                    "level": None if margin is None else
                    scales.level(pri, val, higher=con.op == ">=") if con.op in (">=", "<=")
                    else scales.target_level(tidy(margin), con.op),
                    **({"note": "unit mismatch"} if margin is None else {})}
    if con is not None:
        score = _CHECK_SCORE[_check_constraint(con, fields).status]
        return {"basis": score, "margin": None, "kind": "check",
                "level": scales.check_level(score)}
    return {"basis": None, "margin": None, "unscorable": True}


def _number(x: Any) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    return float(x)


def _special_axis(pri: str, req: PartRequirement, cand: dict,
                  fields: dict) -> dict:
    """Basis/margin for package / stock / price / lifecycle."""
    floor = req.availability
    basis = margin = level = None
    if pri == "package":
        area = package_area(fields.get("package_raw") or fields.get("package"))
        ceil = package_area(req.package_ceiling) if req.package_ceiling else None
        if area is not None:
            basis, level = -area, scales.ratio_level(area, higher=False)
            margin = _rel(ceil - area, ceil) if ceil else None
    elif pri == "stock":
        stock = _number(cand.get("quantity_available"))
        need = floor.min_stock if floor else None
        if stock is not None:
            basis, level = math.log10(1.0 + max(stock, 0.0)), scales.stock_level(stock)
            margin = _rel(stock - need, max(need, 1)) if need else None
    elif pri == "price":
        price = _number(cand.get("unit_price"))
        cap = floor.max_unit_price if floor else None
        if price is not None:
            basis, level = -price, scales.ratio_level(price, higher=False)
            margin = _rel(cap - price, cap) if cap else None
    else:
        status = str(cand.get("product_status") or "").strip().lower()
        if status:
            basis = 1.0 if status == "active" else 0.0
            level = scales.check_level(basis)
    return {"basis": basis, "margin": margin, "level": level}


_SPECIAL_DIRECTION = {
    "package": ("lower", "-(outline mm², with leads); margin vs package_ceiling"),
    "stock": ("higher", "log10(1 + stock); margin vs availability.min_stock"),
    "price": ("lower", "-unit_price; margin vs availability.max_unit_price"),
    "lifecycle": ("higher", "1 if Active else 0"),
}


def _describe(pri: str, req: PartRequirement, column: list[dict]) -> dict:
    """Direction + basis + requirement text for one attribute."""
    if pri in _SPECIAL_DIRECTION:
        direction, basis = _SPECIAL_DIRECTION[pri]
        requirement = {
            "package": req.package_ceiling,
            "stock": req.availability.min_stock if req.availability else None,
            "price": (req.availability.max_unit_price
                      if req.availability else None),
        }.get(pri)
        return {"direction": direction, "basis": basis,
                "requirement": requirement}
    con = _ranking_constraint(req, pri)
    if pri in JUNCTION_FIELDS:
        return {"direction": better_direction(pri),
                "basis": "the best value of the group of parts that tie (thermal.tie_rule)",
                "requirement": con.required_display() if con else None}
    if con is None:
        higher = better_direction(pri) == "higher"
        return {"direction": "higher" if higher else "lower",
                "basis": f"{'' if higher else '-'}value (no requirement)",
                "requirement": None}
    checked = ("satisfied", "constraint check: meets 1, marginal 0.5, fails 0")
    direction, basis = {
        ">=": ("higher", "margin (value - req) / |req|"),
        "<=": ("lower", "margin (req - value) / |req|"),
        "==": ("closer", "-|value - target| / |target|"),
        "range": ("inside", "min(value - lo, hi - value) / (hi - lo)"),
    }.get(con.op, checked) if _is_numeric(con) else checked
    if any(c.get("kind") == "check" for c in column):
        direction, basis = checked
    return {"direction": direction, "basis": basis,
            "requirement": con.required_display()}


def _axis(pri: str, req: PartRequirement, entry: dict) -> dict:
    axis = (_special_axis(pri, req, entry["candidate"], entry["fields"])
            if pri in _SPECIAL_DIRECTION else _field_axis(pri, req, entry["fields"]))
    if (tied := standing(entry, pri)) is not None:
        axis["basis"] = -badness(pri, tied.basis)
        axis["level"] = scales.level(pri, Quantity(tied.basis, axis["unit"]),
                                     higher=better_direction(pri) == "higher")
    return {**axis, **{k: tidy(axis[k]) for k in ("basis", "margin")
                       if axis[k] is not None}}


# -----------------------------------------------------------------------------
# Scoring
# -----------------------------------------------------------------------------

def _drop_elsewhere(column: list[dict], levels: list[int], entries: list[dict],
                    attr: str) -> None:
    """Count a value not given at the operating point as missing beside one that is
    (#590), and where no part has one, a value that may be flattered beside one that is
    not (:func:`.triage_evidence.evidence`, #720)."""
    best = min((n for x, n in zip(column, levels, strict=True) if x["basis"] is not None),
               default=0)
    for x, n, e in zip(column, levels, entries, strict=True):
        if n > best and x["basis"] is not None:
            x.update(basis=None, note="not given at the operating point" + (
                f": {flattered_by(attr, e)}" if best else ""))


def _attribute_table(entries: list[dict], attrs: list[str],
                     req: PartRequirement) -> tuple[list[str], list[dict],
                                                    list[list[dict]]]:
    """Per-entry axes, the scorable attributes and their stated scales."""
    axes = [[_axis(a, req, e) for a in attrs] for e in entries]
    for j, a in enumerate(attrs):
        _drop_elsewhere([row[j] for row in axes], [evidence(a, e) for e in entries], entries, a)
    keep, excluded = [], []
    for j, a in enumerate(attrs):
        col = [row[j] for row in axes]
        if any(c.get("unscorable") for c in col) and \
                all(c["basis"] is None for c in col):
            excluded.append({"attribute": a,
                             "reason": "non-numeric with no constraint to "
                                       "check it against"})
        else:
            keep.append(j)
    return [attrs[j] for j in keep], excluded, \
        [[row[j] for j in keep] for row in axes]


def _score_attributes(axes: list[list[dict]], attrs: list[str],
                      req: PartRequirement) -> list[dict]:
    """Score each attribute against the best value present, in place."""
    out = []
    for j, a in enumerate(attrs):
        column = [row[j] for row in axes]
        present = [x["basis"] for x in column if x["basis"] is not None]
        for x, score in zip(column, scales.scores(
                [None if x["basis"] is None else x["level"] for x in column]), strict=True):
            x["score"] = score
        con = None if a in _SPECIAL_DIRECTION else _ranking_constraint(req, a)
        op = "check" if any(x.get("kind") == "check" for x in column) else con and con.op
        unit = next((x["unit"] for x in column if x.get("unit")), None)
        lo, hi = (min(present), max(present)) if present else (None, None)
        out.append({"method": f"against the best value present: {scales.rule(a, unit, op)}",
                    "worst": lo, "best": hi,
                    **({"note": "all present values equal: each scores 1.0"}
                       if present and hi == lo else {})})
    return out


def _dominates(a: list[dict], b: list[dict]) -> bool:
    def key(x: dict) -> float:
        return -math.inf if x["basis"] is None else x["basis"]
    pairs = [(key(x), key(y)) for x, y in zip(a, b, strict=True)]
    return all(p >= q for p, q in pairs) and any(p > q for p, q in pairs)


def _pareto_layers(axes: list[list[dict]]) -> list[int]:
    layer = [0] * len(axes)
    remaining = set(range(len(axes)))
    n = 0
    while remaining:
        n += 1
        front = {i for i in remaining
                 if not any(_dominates(axes[k], axes[i])
                            for k in remaining if k != i)}
        for i in front:
            layer[i] = n
        remaining -= front
    return layer


def _mpn(entry: dict) -> str:
    return str(entry["candidate"].get("mpn") or "")


def _short(score: float) -> float:
    """Four digits, not four places: a score can be a thousandth."""
    return float(f"{score:.4g}")


def _row_attributes(attrs: list[str], row: list[dict], entry: dict) -> dict:
    return {a: {"value": _fmt_axis(a, entry), "margin": x["margin"],
                "score": _short(x["score"]), "missing": x["basis"] is None,
                **({"note": x["note"]} if "note" in x else {})}
            for a, x in zip(attrs, row, strict=True)}


# -----------------------------------------------------------------------------
# Why-over-next
# -----------------------------------------------------------------------------

def _status_why(a: dict, b: dict) -> str | None:
    if a["entry"]["evaluation"].tier != b["entry"]["evaluation"].tier:
        return tier_why(a["entry"], b["entry"])
    return None


def _compared(a: dict, b: dict, attrs: list[str]) -> tuple[list[str], list[str],
                                                          list[str]]:
    """``(better, worse, unknown)``: how ``a`` compares with ``b``. An attribute
    one of them does not state is ``unknown``: the ranking puts it last, but no
    order may be claimed for it (#583)."""
    better, worse, unknown = [], [], []
    for name, x, y in zip(attrs, a["axes"], b["axes"], strict=True):
        if (x["basis"] is None) != (y["basis"] is None):
            row, cell = (a, x) if x["basis"] is None else (b, y)
            unknown.append(f"{name} {cell.get('note', 'unknown')} for "
                           f"{_mpn(row['entry']) or '?'}")
        elif x["basis"] is None:
            continue
        elif x["basis"] > y["basis"]:
            better.append(name)
        elif x["basis"] < y["basis"]:
            worse.append(name)
    return better, worse, unknown


def _weighted_why(a: dict, b: dict, attrs: list[str], wts: list[float]) -> str:
    nxt = _mpn(b["entry"]) or "?"
    why = _status_why(a, b)
    if why:
        return why
    if math.isclose(a["score"], b["score"], abs_tol=1e-12):
        return f"ties with {nxt} on score {a['score']:.3g}; MPN order"
    total = sum(wts) or 1.0
    gains = sorted((((x["score"] / y["score"]) ** (w / total),
                     f"unknown for {nxt}" if y["basis"] is None else "", name)
                    for name, w, x, y in zip(attrs, wts, a["axes"], b["axes"],
                                             strict=True)
                    if w > 0 and x["score"] > y["score"]), reverse=True)
    lead = ", ".join(f"{n} x{g:.3g}" + (f" ({u})" if u else "")
                     for g, u, n in gains[:3])
    return (f"score {a['score']:.3g} vs {b['score']:.3g} over {nxt}"
            + (f"; largest gains: {lead}" if lead else ""))


def _pareto_why(a: dict, b: dict, attrs: list[str]) -> str:
    nxt = _mpn(b["entry"]) or "?"
    why = _status_why(a, b)
    if why:
        return why
    better, worse, unknown = _compared(a, b, attrs)
    if _dominates(a["axes"], b["axes"]):
        gains = [f"better {', '.join(better)}"] if better else []
        return f"dominates {nxt} ({'; '.join(gains + unknown)}; no worse elsewhere)"
    if a["layer"] < b["layer"]:
        return (f"Pareto layer {a['layer']} vs {b['layer']} for {nxt} "
                f"(dominated by {', '.join(b['dominated_by'])})")
    if not better and not worse and not unknown:
        return f"ties with {nxt} on every attribute; MPN order"
    sides = [f"{side} {', '.join(names)}"
             for side, names in (("better", better), ("worse", worse)) if names]
    return (f"trade-off with {nxt} on the same layer "
            f"({'; '.join(sides + unknown)}); MPN order")


# -----------------------------------------------------------------------------
# Entry point
# -----------------------------------------------------------------------------

def rank_survivors(survivors: list[dict], req: PartRequirement,
                   priorities: list[str], mode: str,
                   weights: dict | None = None) -> tuple[list[dict], dict]:
    """Order ``survivors`` by ``mode`` ("weighted" | "pareto").

    Returns ``(rows, meta)``: ``rows`` are best-first, each ``{"entry",
    "extra", "why", "top"}`` where ``extra`` is merged into the ranked row and
    ``top`` marks the best part, or each of several when none is better (#577);
    ``meta`` is the result's ``ranking`` block.
    """
    if weights:
        attrs = [p for p in priorities if weights.get(p, 0) > 0] + \
            [k for k, w in weights.items() if w > 0 and k not in priorities]
    else:
        attrs = list(priorities)
    attrs, excluded, axes = _attribute_table(survivors, attrs, req)
    wts = [float(weights[a]) if weights else 1.0 for a in attrs]
    stated = _score_attributes(axes, attrs, req)
    rows = [{"entry": e, "axes": ax, "score": scales.combine([x["score"] for x in ax], wts)}
            for e, ax in zip(survivors, axes, strict=True)]
    for row, layer in zip(rows, _pareto_layers(axes), strict=True):
        row["layer"] = layer
        row["dominated_by"] = sorted(
            _mpn(o["entry"]) or "?" for o in rows
            if o is not row and _dominates(o["axes"], row["axes"]))
    status = lambda r: r["entry"]["evaluation"].tier  # noqa: E731
    if mode == "weighted":
        rows.sort(key=lambda r: (status(r), -r["score"], _mpn(r["entry"])))
    else:
        rows.sort(key=lambda r: (status(r), r["layer"], _mpn(r["entry"])))
    # The layers mix the statuses: a marginal part can push one that meets the
    # spec down a layer, but does not decide between those that do.
    rivals = [r["axes"] for r in rows if status(r) == status(rows[0])]
    out = []
    for i, r in enumerate(rows):
        extra: dict = {"attributes": _row_attributes(attrs, r["axes"],
                                                     r["entry"]),
                       "missing": [a for a, x in zip(attrs, r["axes"],
                                                     strict=True)
                                   if x["basis"] is None]}
        if mode == "weighted":
            extra["score"] = _short(r["score"])
        else:
            extra["pareto_layer"] = r["layer"]
            extra["dominated_by"] = r["dominated_by"]
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        why = ("last ranked survivor" if nxt is None else
               _weighted_why(r, nxt, attrs, wts) if mode == "weighted" else
               _pareto_why(r, nxt, attrs))
        why += tie_note(r["entry"], nxt["entry"], attrs) if nxt else ""
        top = i == 0 if mode == "weighted" else i < len(rivals) and not any(
            _dominates(x, r["axes"]) for x in rivals)
        out.append({"entry": r["entry"], "extra": extra, "why": why, "top": top})
    meta: dict = {
        "mode": mode,
        "attributes": [{"attribute": a,
                        **_describe(a, req, [ax[j] for ax in axes]),
                        "scale": s,
                        "missing_policy": _MISSING_POLICY[mode],
                        **({"weight": w} if mode == "weighted" else {})}
                       for j, (a, s, w) in enumerate(
                           zip(attrs, stated, wts, strict=True))],
        "excluded": excluded,
        "tie_break": _TIE_BREAK[mode],
    }
    if mode == "weighted":
        meta["weights"] = dict(zip(attrs, wts, strict=True))
        meta["weights_source"] = "caller" if weights else "equal (default)"
        meta["score"] = "weighted geometric mean of the attribute scores"
    else:
        meta["pareto_front"] = [_mpn(r["entry"]) for r in rows
                                if r["layer"] == 1]
        meta["dominated"] = [{"mpn": _mpn(r["entry"]),
                              "dominated_by": r["dominated_by"]}
                             for r in rows if r["layer"] > 1]
    return out, meta
