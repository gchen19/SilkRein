"""KRT's closing records: what the board it SHIPS looks like (#908).

Every ``JSON_SUMMARY`` a ``route.py`` run prints grades one pass, at the moment
that pass ended. KRT 0.25 prints four more records after the last of them:

* ``JSON_LAPS_PUT_BACK: {"summaries": N}`` — the board went back to an earlier
  one, so the last N summaries describe copper that does not ship;
* ``JSON_REGRADE: {...}`` — every net the run worked on, graded once on the
  shipped board. KRT calls this the run's tally;
* ``JSON_SHIPPED_RULES: {...}`` — the clearance floor and the design-rule
  ledger at the end of the run. A late pass can go below what an earlier
  summary said;
* ``JSON_IMPROVEMENT_GATE: {"verdict": ...}`` — on a board that already had copper,
  whether the result was better. On ``reject`` KRT put the input board back, and
  every tally describes the attempt, not the board that ships.

:func:`.routability_summary._reconciled_summary` folds the summaries as before
and then lets these records have the last word. A KRT that prints none of them
(0.22, or a run stopped early) is read as before. The rules here follow KRT's
own ``route_summary.merge_route_summaries``.
"""
from __future__ import annotations

import json

PUT_BACK_PREFIX = "JSON_LAPS_PUT_BACK:"
REGRADE_PREFIX = "JSON_REGRADE:"
SHIPPED_RULES_PREFIX = "JSON_SHIPPED_RULES:"
GATE_PREFIX = "JSON_IMPROVEMENT_GATE:"
#: The records of which the last one after the last summary counts.
CLOSING_PREFIXES = (REGRADE_PREFIX, SHIPPED_RULES_PREFIX, GATE_PREFIX)

#: The keys of the re-grade that replace the tally's own.
_STATE_KEYS = ("routed_single", "failed_single", "open_single", "failed_multipoint",
               "multipoint_pads_total", "multipoint_pads_connected",
               "successful", "failed")
#: ``design_rules`` keys that belong to one pass, not to the run's ledger
#: (KRT's ``DESIGN_RULES_PER_RUN``): a later ledger does not replace them.
_RULES_PER_PASS = ("unsupported_rules", "scoped_clearance", "kicad_refuses_file",
                   "held_open")
#: ``design_rules`` keys that grade a pass's own copper (KRT's
#: ``STEP_RULE_KEYS``): ``step_rules``, the grade of the shipped copper,
#: replaces them all when KRT printed it.
_STEP_RULES = ("annular_rules", "via_rules", "edge_rules", "hole_rules",
               "board_setup_vias")


def closing_record(line: str, prefix: str) -> dict | None:
    """The JSON object on a ``<prefix> {...}`` line, or None: another line, or
    one that was cut off. A cut record must not count as an empty one."""
    if not line.startswith(prefix):
        return None
    try:
        record = json.loads(line[len(prefix):])
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def mark_put_back(printed: list[dict | None], record: dict) -> None:
    """Mark the last N summaries of ``printed`` as undone. An entry is None
    where the summary line was cut: KRT counted that one too."""
    n = record.get("summaries")
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
        return
    for entry in printed[-n:]:
        if entry is not None:
            entry["put_back"] = True


def apply_closing_records(tally: dict, closing: dict[str, dict],
                          summaries: list[dict]) -> dict:
    """``tally`` with the records KRT printed after its last summary.
    ``summaries`` are the run's own, in print order, without the undone ones."""
    if (rules := closing.get(SHIPPED_RULES_PREFIX)) is not None:
        tally = _apply_shipped_rules(tally, rules)
    if (regrade := closing.get(REGRADE_PREFIX)) is not None:
        tally = _apply_regrade(tally, regrade, summaries)
    if (closing.get(GATE_PREFIX) or {}).get("verdict") == "reject":
        # KRT's own keys and meaning (its ``apply_improvement_gate``).
        tally = {**tally, "shipped": "input board", "shipped_note": (
            "KRT's improvement gate rejected this run and put the input board back; "
            "the net lists and counts describe the rejected attempt")}
    return tally


def shipped_stats(summary: dict | None) -> dict:
    """What a result's stats say of a board KRT rejected; empty for a kept one. The nets of
    the attempt are not on the board that ships, so ``routed_single`` does not name them."""
    summary = summary or {}
    if "shipped" not in summary:
        return {}
    return {"shipped": summary["shipped"], "shipped_note": summary.get("shipped_note"),
            "routed_single": [], "attempt_routed_single": summary.get("routed_single") or []}


def _apply_shipped_rules(tally: dict, record: dict) -> dict:
    out = dict(tally)
    if "min_clearance_used" in record:
        out["min_clearance_used"] = record["min_clearance_used"]
    ledger, step = record.get("design_rules"), record.get("step_rules")
    if not isinstance(ledger, dict):
        return out
    old = out.get("design_rules")
    old = old if isinstance(old, dict) else {}
    keep = _RULES_PER_PASS if isinstance(step, dict) else _RULES_PER_PASS + _STEP_RULES
    new = {k: v for k, v in ledger.items() if k not in _STEP_RULES}
    if isinstance(step, dict):
        new.update({k: v for k, v in step.items() if k in _STEP_RULES})
    new.update({k: old[k] for k in keep if k in old})
    out["design_rules"] = new
    return out


def _pad_counts(tally: dict, record: dict, single: set, pairs: dict) -> dict:
    """The multipoint pad counts, with every open pad of the shipped board in them.

    KRT leaves a net it put in ``failed_single`` / ``open_single`` out of its
    counts, even one of 17 pads with 16 connected: it weighs such a net as one.
    The placer's score reads total - connected and would miss the open pad.
    ``pad_pairs`` has the net's own count (N pads make N - 1 pairs), so it goes
    back in. The total never drops below the first pass's: the board has the
    same pads whichever nets stayed open."""
    total, connected = (record.get(f"multipoint_pads_{k}") for k in ("total", "connected"))
    if total is None or connected is None:
        return {}
    left_out = [p for n, p in pairs.items() if n in single and p["total"] >= 2]
    unconnected = total - connected + sum(p["total"] - p["connected"] for p in left_out)
    total = max(total + sum(p["total"] + 1 for p in left_out),
                tally.get("multipoint_pads_total") or 0)
    return {"multipoint_pads_total": total,
            "multipoint_pads_connected": total - unconnected}


def _newest(summaries: list[dict], key: str, net_key: str = "net") -> dict[str, list[dict]]:
    """Per net, the entries of list ``key`` in the last summary that names it."""
    out: dict[str, list[dict]] = {}
    for summary in summaries:
        here: dict[str, list[dict]] = {}
        for entry in summary.get(key) or []:
            if isinstance(entry, dict) and isinstance(entry.get(net_key), str):
                here.setdefault(entry[net_key], []).append(entry)
        out.update(here)
    return out


def _apply_regrade(tally: dict, record: dict, summaries: list[dict]) -> dict:
    """``tally`` with its routed / open state replaced by the re-grade.

    What the re-grade does not carry stays the fold's, such as the rescue
    block. The ``blockers`` / ``boxed_in`` evidence of each open net is the
    newest any pass printed: the fold drops it when a lap connects the net, but
    a later lap can cut that net again.
    The re-grade's own disclosure (``recovered``, ``unowned_broken``, …) is
    kept under ``regrade``, which also says that the tally is a re-grade."""
    if not all(isinstance(record.get(k), list) for k in ("routed_single", "failed_single")):
        return tally
    out = dict(tally)
    out.update({k: record[k] for k in _STATE_KEYS if k in record})
    pairs = {n: p for n, p in (record.get("pad_pairs") or {}).items()
             if isinstance(p, dict)
             and all(isinstance(p.get(k), int) for k in ("total", "connected"))}
    single = {*out["failed_single"], *(out.get("open_single") or [])}
    out.update(_pad_counts(tally, record, single, pairs))
    graded_mp = list(record.get("failed_multipoint") or [])
    named = {m.get("net_name") for m in graded_mp}
    broken = single | named
    # The re-grade names no pads for a failed_single net. The newest list a pass
    # printed is still right when it names as many pads as are open now;
    # otherwise it is old, and is dropped.
    out["failed_multipoint"] = graded_mp + [
        m for n, ms in _newest(summaries, "failed_multipoint", "net_name").items()
        for m in ms if n in single - named and n in pairs
        and len(m.get("failed_pads") or []) == pairs[n]["total"] - pairs[n]["connected"]]
    for key in ("blockers", "boxed_in"):
        if any(key in s for s in summaries):
            out[key] = [e for n, es in _newest(summaries, key).items() if n in broken
                        for e in es]
    if "already_connected" in tally:     # skipped at the start, broken since
        out["already_connected"] = [n for n in tally["already_connected"]
                                    if n not in broken]
    out["regrade"] = {k: v for k, v in record.items()
                      if k not in _STATE_KEYS and k not in ("pad_pairs", "seconds")}
    return out
