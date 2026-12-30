"""What a routed board's DRC reports say: errors by type, and the verdict of the route.

Pure helpers of :mod:`.orchestrator`, moved here verbatim (#9). ``orchestrator``
re-exports all three, so either path imports them.
"""
from __future__ import annotations

from pathlib import Path

from .route_verdict import is_routing_error, pad_only_mask_bridges


def _has_copper_pour(pcb_path: Path | str) -> bool:
    """``True`` iff the board carries a *copper* pour ``(zone …)`` on a real net.

    Two zone dialects must both be recognised:

    * our emitter / native pcbnew save → ``(net N)`` + ``(net_name "GND")``;
    * an SES-imported routed board → name-form ``(net "GND")`` and **no**
      ``(net_name …)`` at all (pcbnew drops the numeric net table on import).

    A keep-out rule area carries neither a non-empty quoted net nor a non-empty
    ``net_name`` (it's ``(net 0)`` / ``(name "…")``), so it's correctly excluded
    — refilling a keep-out-only / plane-less board is a no-op, keeping it
    byte-identical through the verify step. Cheap text scan; missing/unreadable
    file ⇒ ``False``."""
    import re
    try:
        text = Path(pcb_path).read_text()
    except Exception:
        return False
    for m in re.finditer(r"\(zone\b", text):
        window = text[m.start():m.start() + 400]
        nm = re.search(r'\(net_name\s+"([^"]+)"\)', window)
        if nm and nm.group(1).strip():
            return True
        # SES-imported name-form: (net "GND") with a non-empty quoted name.
        nf = re.search(r'\(net\s+"([^"]+)"\)', window)
        if nf and nf.group(1).strip():
            return True
    return False


def _errors_by_type(report: dict) -> dict[str, int]:
    """DRC ERROR counts by type; warnings and pad-only mask bridges (#186) excluded."""
    out: dict[str, int] = {}
    for v in (report.get("violations", []) if isinstance(report, dict) else []):
        if is_routing_error(v):
            t = str(v.get("type", "?"))
            out[t] = out.get(t, 0) + 1
    return dict(sorted(out.items()))


def drc_verdict(before: dict | None, after: dict | None, cooperative: dict | None) -> dict:
    """SR-1229 — the manufacturability verdict of a route, from its before/after DRC.

    Returns ``{"result": {...}, "adopted_with_violations": {...}|None, "reason", "warning"}``
    where ``result`` carries ``drc_errors_by_type`` (after), ``drc_errors_added_by_type``
    (after − before, positive only), ``unconnected_after`` and ``drc_clean``
    (0 errors AND 0 unconnected). ``adopted_with_violations`` is the added-errors
    dict when a cooperative (KRT) finish was adopted and the route added errors —
    the sub-rule rescue class — and is ``None`` otherwise. Pure; unit-tested.

    ``None`` for a report is a DRC that did not run (#683): with no ``after`` every
    result key is ``None``, with no ``before`` only ``drc_errors_added_by_type``."""
    if after is None:
        return {"result": dict.fromkeys(("drc_errors_by_type", "drc_errors_added_by_type",
                                         "unconnected_after", "drc_clean",
                                         "mask_bridge_pad_only")),
                "adopted_with_violations": None, "reason": None,
                "warning": "the routed board was not graded: its DRC gave no report"}
    b = _errors_by_type(before)
    a = _errors_by_type(after)
    added = (None if before is None
             else {t: a[t] - b.get(t, 0) for t in a if a[t] > b.get(t, 0)})
    unconnected = len(after.get("unconnected_items", [])) if isinstance(after, dict) else 0
    clean = (not a) and unconnected == 0
    adopted = bool(cooperative and cooperative.get("adopted"))
    # SR-1864: a summary that carries the finish's OWN added errors (graded against
    # the Freerouting board) is believed — errors Freerouting itself added are
    # not blamed on an adopted finish that added none. A summary without the key
    # keeps the SR-1229 reading (any added error is the adopted finish's).
    by_finish = (cooperative or {}).get("errors_added_by_type", added)
    adopted_bad = added if (adopted and added and by_finish) else None
    reason = warning = None
    if adopted_bad:
        rescued = (cooperative or {}).get("sub_rule_rescued") or []
        reason = ("cooperative finish adopted but it ADDED DRC errors "
                  f"{adopted_bad}" + (f" (sub-rule rescued nets: {rescued})" if rescued else "")
                  + " — the board is not fab-clean")
        warning = reason
    elif added:
        warning = f"route added DRC errors {added} — see drc_errors_added_by_type"
    elif before is None:
        warning = ("the input board's DRC gave no report, so which errors this route "
                   "added is unknown")
    return {"result": {"drc_errors_by_type": a, "drc_errors_added_by_type": added,
                       "unconnected_after": unconnected, "drc_clean": clean,
                       "mask_bridge_pad_only": pad_only_mask_bridges(after)},
            "adopted_with_violations": adopted_bad, "reason": reason, "warning": warning}
