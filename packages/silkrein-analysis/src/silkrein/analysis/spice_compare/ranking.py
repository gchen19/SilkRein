"""#596 — an order of the candidates, only where there is one.

A figure from a vendor's model and one from a behavioural model differ by the models as much as
by the parts, so they are never put in one order: each fidelity has a group of its own. A group
of generic figures gets no order: they differ, or agree, by what was assumed. A group of
model files whose maker nobody named gets none either (#1050, #1294): one may be the
vendor's and the other an ideal block written by hand. Nor does a figure that hangs on nothing
the parts differ in.
"""
from __future__ import annotations

from .rows import DATASHEET, GENERIC, UNVERIFIED, USER_SUPPLIED, VENDOR

#: Whether less of a figure is better. The others are not ranked.
LESS_IS_BETTER = {
    "droop_v": True, "overshoot_v": True, "settling_s": True, "ripple_low_load_v": True,
    "ripple_high_load_v": True, "efficiency_low_load": False, "efficiency_high_load": False,
    "startup_overshoot_v": True,
}
#: Figures closer than this are a tie: time steps and the step's place in the clock cycle
#: move them that much.
TIE = 0.02
#: Nor do figures differ that the solver cannot tell apart: a share of the bench's output
#: level, and a time.
SAME_OF_LEVEL, SAME_S = 1e-5, 1e-9
NOTE = ("Ranked within one fidelity only. Figures of different fidelity are not comparable: "
        "the models differ as well as the parts. Generic, user-supplied and unverified figures "
        "are not ranked.")
#: Why a group has no order.
_NO_ORDER = {
    GENERIC: "a number this figure hangs on was assumed, or the model is a generic one",
    USER_SUPPLIED: ("nothing says who made these models; if you know, say it in the candidate's "
                    "model: fidelity = vendor, from_datasheet or generic"),
    UNVERIFIED: ("these models came from a site that is no known vendor's; if you know who made "
                 "them, say it in the candidate's model: fidelity = vendor, from_datasheet or "
                 "generic"),
}


def _order(entries: list[tuple[str, float]], *, less: bool, same: float) -> list[dict]:
    entries = sorted(entries, key=lambda e: (e[1] if less else -e[1], e[0]))
    out: list[dict] = []
    lead = None
    for i, (name, value) in enumerate(entries, 1):
        if lead is None or abs(value - lead) > max(TIE * max(abs(lead), abs(value)), same):
            lead, rank = value, i
        out.append({"rank": rank, "name": name, "value": value})
    for row in out:
        if sum(r["rank"] == row["rank"] for r in out) > 1:
            row["tie"] = True
    return out


def rank(rows: list[dict], level_v: float = 0.0) -> dict:
    """``{"note", "by_metric": {metric: [group]}}`` over the rows that have figures.
    ``level_v`` is the bench's output voltage, for the least difference that counts."""
    by_metric: dict[str, list[dict]] = {}
    for metric, less in LESS_IS_BETTER.items():
        groups = []
        for fidelity in (VENDOR, DATASHEET, USER_SUPPLIED, UNVERIFIED, GENERIC):
            held = [(r["name"], r["metrics"][metric]) for r in rows
                    if metric in (r.get("metrics") or {})
                    and r["metrics"][metric]["fidelity"] == fidelity]
            valued = [(n, m["value"]) for n, m in held if m["value"] is not None]
            if not held:
                continue
            group: dict = {"fidelity": fidelity}
            if fidelity in _NO_ORDER:
                group["not_ranked"] = sorted(n for n, _ in held)
                group["why"] = _NO_ORDER[fidelity]
            else:
                if len(valued) == 1:
                    group["alone"] = valued[0][0]       # nothing to be ahead of
                else:
                    group["order"] = _order(valued, less=less, same={
                        "_v": SAME_OF_LEVEL * level_v, "_s": SAME_S}.get(metric[-2:], 0.0))
                without = sorted(n for n, m in held if m["value"] is None)
                if without:
                    group["without_a_figure"] = without
            groups.append(group)
        if groups:
            by_metric[metric] = groups
    return {"note": NOTE, "tie_within": TIE, "by_metric": by_metric}


__all__ = ["LESS_IS_BETTER", "NOTE", "TIE", "rank"]
