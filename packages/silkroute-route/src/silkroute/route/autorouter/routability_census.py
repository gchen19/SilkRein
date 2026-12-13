"""The routability probe's census, checked against the board (SR-2572).

``diagnose_routability`` reports which nets KRT routed and which it failed.
Those lists come out of KRT's ``JSON_SUMMARY`` lines, and a misread of them
(SR-2572: a nested sub-run's one-net summary taken for the run) used to come
back ``ok: true`` with a census of 9 of a board's 64 nets — nothing in the
result said so. This module counts the other side: the nets the board says
the probe was asked to route, so a census that does not add up is reported as
partial instead of returned as the answer.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from fnmatch import fnmatchcase
from pathlib import Path


def board_multipad_nets(pcb: Path | str) -> dict[str, int] | None:
    """``{net name: pad count}`` for every named net with two or more pads —
    the nets a router has something to connect on. ``None`` when the board
    cannot be parsed (the census is then reported as unchecked, not passed)."""
    from silkroute.core.analysis.pdn_parse import _parse_pcb
    try:
        doc = _parse_pcb(pcb)
    except Exception:
        return None
    names = doc["net_names"]
    counts = Counter(names.get(p.net_id, "") for p in doc["pads"].values())
    return {n: c for n, c in counts.items() if n and c >= 2}


def _selected(name: str, route_nets: Iterable[str] | None,
              known: set[str]) -> bool:
    """Does KRT's ``--nets`` selection take ``name``? Mirrors KRT's
    ``expand_net_patterns``: ``unconnected-*`` nets are out of every wildcard,
    patterns apply in order, ``!pat`` excludes (unless it literally names a
    net — an active-low net), and an exclusion-only list implies ``*``."""
    pats = list(route_nets or [])

    def _excl(p: str) -> bool:
        return p.startswith("!") and not p.startswith("\\!") and p not in known

    if not pats or all(_excl(p) for p in pats):
        pats = ["*", *pats]
    wild_ok = not name.lower().startswith("unconnected-")
    take = False
    for p in pats:
        if _excl(p):
            if fnmatchcase(name, p[1:]):
                take = False
            continue
        lit = p[1:] if p.startswith("\\!") else p
        if name == lit or (wild_ok and fnmatchcase(name, lit)):
            take = True
    return take


def probe_census(pcb: Path | str, *, routed: Iterable[str],
                 failed: Iterable[str], already_connected: Iterable[str] = (),
                 route_nets: Iterable[str] | None = None) -> dict:
    """Both sides of the probe's net count.

    ``expected`` is every multi-pad net the selection takes; ``reported`` the
    nets the probe gave a verdict on (routed, failed, or skipped by KRT as
    already connected). ``missing`` is the difference: nets the probe was
    asked about and said nothing on. ``complete`` is ``False`` when any is
    missing, ``None`` when the board could not be read."""
    board = board_multipad_nets(pcb)
    reported = set(routed) | set(failed) | set(already_connected)
    if board is None:
        return {"complete": None, "reason": "board could not be parsed",
                "nets_reported": len(reported)}
    known = set(board)
    expected = {n for n in board if _selected(n, route_nets, known)}
    missing = sorted(expected - reported)
    return {
        "complete": not missing,
        "nets_expected": len(expected),
        "nets_reported": len(reported & expected),
        "pads_expected": sum(board[n] for n in expected),
        "missing": missing,
        "already_connected": sorted(set(already_connected) & expected),
    }
