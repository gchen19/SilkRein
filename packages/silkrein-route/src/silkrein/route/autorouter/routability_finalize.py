"""Pour nets KRT's in-run plane finalize closed count as routed (SR-2723).

route.py's main pass can leave a zone net open — GND on the UFBGA-81 fixture,
SW on the bq25622 golden — that its in-run plane finalize (#562) then closes,
typically with one tap via, and that the KiCad oracle afterwards verifies
complete. KRT takes those nets out of the final reconciliation's retry list
(``_zone_complete9``), so no later summary ever reports them again and the
main pass's failure entry is the last word in the stdout.

Owner's decision on SR-2723: such a net is **routed** in ``diagnose_routability``'s
census — not a failure, and not a placement signal. This module finds the nets
from KRT's own lines and moves them into the routed list:

* the finalize banner names the zone nets it repaired
  (``Plane finalize (#562): repairing N zone net(s) ...: +3V3, GND``);
* ``JSON_ORACLE:`` carries the oracle's verdict — ``available`` and the
  links it could not close (``remaining_links``, net name first);
* ``Final reconciliation: retrying N ...: <nets>`` names what KRT retried.

A net is credited only when all three agree: the finalize repaired it, the
oracle ran and left no link on it, and the reconciliation did not retry it (a
retried net gets its verdict from the reconciliation's own summary). An oracle
that did not run, or whose link list is unknown with links remaining, credits
nothing. Applied by the probe only — the autoroute backends' route tallies are
unchanged.

SR-2802 adds the owner's confirming trace: :func:`confirm_pour_census` routes a
thin trace through each routed pour net on the probe's board, independent of
the fill, and reports it (or, under ``"require"``, withholds the credit from a
net no trace could confirm).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .routability_summary import _summary_net_names

_FINALIZE_REPAIR_RE = re.compile(
    r"^\s*Plane finalize \(#562\): repairing \d+ zone net\(s\)[^:]*:\s*(.*?)\s*$")
_RECONCILE_LIST_RE = re.compile(
    r"^\s*Final reconciliation: retrying \d+ [^:]*:\s*(.*?)\s*$")
_ORACLE_PREFIX = "JSON_ORACLE:"


def _names(csv: str) -> set[str]:
    return {n.strip() for n in csv.split(",") if n.strip()}


def _finalize_evidence(stdout: str) -> tuple[set[str], dict | None, set[str] | None]:
    """``(repaired zone nets, last oracle verdict, reconciliation retry list)``
    — everything up to the FIRST reconciliation marker, which is the main
    run's (a nested sub-run inside the finalize prints none)."""
    repaired: set[str] = set()
    oracle: dict | None = None
    for line in stdout.splitlines():
        m = _RECONCILE_LIST_RE.match(line)
        if m:
            return repaired, oracle, _names(m.group(1))
        m = _FINALIZE_REPAIR_RE.match(line)
        if m:
            repaired |= _names(m.group(1))
        elif line.startswith(_ORACLE_PREFIX):
            try:
                oracle = json.loads(line[len(_ORACLE_PREFIX):])
            except ValueError:
                oracle = None            # a torn verdict is no verdict
    return repaired, oracle, None


def _oracle_open_nets(oracle: dict | None) -> set[str] | None:
    """Nets the oracle left a link open on; ``None`` when it gave no usable
    verdict (did not run, or links remain and it could not say where)."""
    if not isinstance(oracle, dict) or oracle.get("available") is not True:
        return None
    links = oracle.get("remaining_links")
    if links is None:
        return set() if oracle.get("remaining") == 0 else None
    return {lk[0] for lk in links
            if isinstance(lk, (list, tuple)) and lk and isinstance(lk[0], str)}


def finalize_closed_nets(stdout: str, summary: dict) -> list[str]:
    """Nets ``summary`` holds open that KRT's plane finalize closed and its
    oracle verified complete (see the module docstring).

    #908: when the tally is KRT's re-grade of the shipped board, a net it still
    holds open is open, whatever the finalize had closed before. The nets named
    are then the ones the re-grade itself counts recovered."""
    repaired, oracle, retried = _finalize_evidence(stdout)
    oracle_open = _oracle_open_nets(oracle)
    if not repaired or oracle_open is None:
        return []
    regrade = summary.get("regrade")
    still_open = (set(regrade.get("recovered") or []) if regrade is not None
                  else _summary_net_names(summary, failed_only=True))
    return sorted((repaired & still_open) - oracle_open - (retried or set()))


def credit_finalize_closed(summary: dict, stdout: str) -> dict:
    """``summary`` with the finalize-closed nets moved to ``routed_single``,
    the counters and pad tally moved with them, and the nets named under
    ``finalize_closed`` (the audit trail). Unchanged when there are none."""
    closed = set(finalize_closed_nets(stdout, summary))
    if not closed:
        return summary
    if "regrade" in summary:       # already counted routed; only name them
        return {**summary, "finalize_closed": sorted(closed)}
    out = dict(summary)
    out["routed_single"] = list(summary.get("routed_single") or []) + sorted(
        closed - set(summary.get("routed_single") or []))
    for key in ("failed_single", "open_single"):
        if key in summary:
            out[key] = [n for n in summary[key] or [] if n not in closed]
    mp = list(summary.get("failed_multipoint") or [])
    out["failed_multipoint"] = [m for m in mp if m.get("net_name") not in closed]
    pads = sum(len(m.get("failed_pads") or []) for m in mp
               if m.get("net_name") in closed)
    _bump(out, "multipoint_pads_connected", pads,
          ceiling=summary.get("multipoint_pads_total"))
    _bump(out, "successful", len(closed))
    _bump(out, "failed", -len(closed), floor=0)
    out["finalize_closed"] = sorted(closed)
    return out


def _bump(d: dict, key: str, by: int, *, floor: int | None = None,
          ceiling=None) -> None:
    """Move an integer counter KRT printed; leave an absent or odd one alone."""
    v = d.get(key)
    if not isinstance(v, int) or isinstance(v, bool):
        return
    v += by
    if floor is not None:
        v = max(floor, v)
    if isinstance(ceiling, int) and not isinstance(ceiling, bool):
        v = min(ceiling, v)
    d[key] = v


# --- SR-2802: confirm a pour-served net with a thin trace -----------------------

#: ``diagnose_routability(confirm_pour=...)``: ``"report"`` routes the thin
#: confirming trace and reports it, leaving SR-2723's credit as it was;
#: ``"require"`` withholds the credit from a net no trace could confirm.
CONFIRM_POUR_MODES = ("report", "require")


def confirm_pour_census(summary: dict, probe_out: Path, pcb: Path, *, mode: str,
                        width_mm: float | None = None, backend=None) -> tuple[dict, dict]:
    """``(summary, block)`` after routing a thin confirming trace (SR-2802,
    :mod:`.pour_confirm`) through every pour net ``summary`` counts routed,
    on the probe's own output board, graded under ``pcb``'s rules.

    The candidates are the routed nets that own a zone; the ones whose pads
    KiCad already joins with every fill stripped are ``track_complete`` and
    need no trace. Under ``"require"`` an ``unconfirmed`` net is moved from
    ``routed_single`` to ``failed_single`` (``withheld`` names it); under
    ``"report"`` the census is unchanged and the block is the audit trail."""
    if mode not in CONFIRM_POUR_MODES:
        msg = f"confirm_pour must be one of {CONFIRM_POUR_MODES} or None, got {mode!r}"
        raise ValueError(msg)
    from .pour_confirm import confirm_pour_nets, zone_nets
    block: dict = {"mode": mode, "checked": False, "withheld": []}
    if not Path(probe_out).is_file():
        block["reason"] = "the probe wrote no board to confirm on"
        return summary, block
    routed = set(summary.get("routed_single") or [])
    cand = sorted(routed & zone_nets(Path(probe_out).read_text(errors="replace")))
    block.update(confirm_pour_nets(probe_out, cand, rules_from=pcb, width_mm=width_mm,
                                   backend=backend))
    if mode != "require" or not block.get("checked"):
        return summary, block
    return _withhold(summary, set(block["unconfirmed"]), block)


def _withhold(summary: dict, nets: set[str], block: dict) -> tuple[dict, dict]:
    """``summary`` with ``nets`` moved from routed back to failed."""
    nets &= set(summary.get("routed_single") or [])
    if not nets:
        return summary, block
    out = dict(summary)
    out["routed_single"] = [n for n in summary["routed_single"] if n not in nets]
    out["failed_single"] = list(summary.get("failed_single") or []) + sorted(nets)
    _bump(out, "successful", -len(nets), floor=0)
    _bump(out, "failed", len(nets))
    block["withheld"] = sorted(nets)
    return out, block
