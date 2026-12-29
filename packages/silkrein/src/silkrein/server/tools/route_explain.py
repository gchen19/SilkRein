"""MCP tools — why a routed board is not clean, and a bounded retry (#143).

Importing this module REGISTERS its tools on the shared ``mcp`` instance. Both read the
record ``route_with_intent`` leaves beside each routed board. The work is in
:mod:`silkrein.route.explain` and :mod:`silkrein.route.patch_loop`; what is added here is the
room between parts, which the layout package measures.
"""
from __future__ import annotations

import re
from pathlib import Path

from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import mcp

_PAD = re.compile(r"[Pp]ad (\S+) (?:\[.*\] )?of (\S+)")
#: Causes that room between parts, or for a via, can explain.
_ROOM = ("walled_pad", "full_channel", "unknown", "plane_layer")


def _room(before: str, rows: list[dict]) -> None:
    """Name, on each open row whose cause is about room, the gaps beside its pads that hold
    fewer tracks than they need and the pads with no room for a via."""
    from silkrein.layout.authoring.pcb.placement_channels import report_placement_channels
    wanted = [r for r in rows if r["kind"] == "open" and r["cause"] in _ROOM]
    if not wanted:
        return
    report = report_placement_channels(before)
    if not report.get("ok"):
        return
    no_via = {b["pad"] for b in (report.get("via_room") or {}).get("blocked") or []}
    for row in wanted:
        pads = {(ref, pad) for pair in row["between"] for text in pair
                for pad, ref in _PAD.findall(text)}
        gaps = [{"part": side["part"], "side": side["side"],
                 **{k: gap[k] for k in ("between", "at", "need", "fit")}}
                for side in report.get("sides") or [] for gap in side.get("gaps") or []
                if not gap["fits"] and any(ref == side["part"] and pad in gap["pins"]
                                           for ref, pad in pads)]
        row["room"] = {"tight_gaps": gaps,
                       "no_room_for_a_via": sorted(f"{r}.{p}" for r, p in pads
                                                   if f"{r}.{p}" in no_via)}


@mcp.tool()
def explain_route(pcb_path: str, before_pcb: str | None = None, probe: bool = True,
                  probe_timeout_s: float = 120.0, max_rows: int = 0) -> dict:
    """Explain why a routed board is not clean: a cause for every open net and every new DRC error.
    Read-only, whichever router laid the board.

    ``pcb_path`` is the routed board. The board it was routed from comes from the record
    ``route_with_intent`` leaves beside it; after any other route pass ``before_pcb``. Errors
    count only when the route added them, under that board's rules; ``errors_by_type`` also
    has the ones that were there before.

    ``causes`` counts them. ``treatments`` has, per cause, what it ``means``, its ``nets``,
    the ``dials`` that treat it on this router and, where one can be worked out, a ``patch``
    ready for ``patch_route``. Causes: ``rule_gap`` (the router was not given the rule),
    ``router_defect`` (it broke a rule), ``pour_gap``, ``time``, ``unfinished``, ``order``,
    ``full_channel``, ``plane_layer``, ``walled_pad``, ``covered_pad`` (its own
    footprint draws copper over it; usually the footprint is wrong), ``unknown``.

    ``rows``: per net, what is open or wrong, the ``evidence``, where, ``blockers``,
    ``stopped_at``, what was ``laid``, distance to its ``corridor``, tight ``room`` beside its
    pads, and its ``regions``. ``max_rows`` caps ``rows`` and ``regions``; 0 gives all.
    ``stopped`` is empty unless the route was cut short.

    Open nets without a pour are probed with KRT (up to four runs of 10-40 s;
    ``probe=False`` skips it and leaves them ``unknown``). The probe says what KRT can do on
    this board now. It is not proof of why another router stopped, and no DRC grades it.
    """
    from silkrein.route.explain import explain_route as _explain
    out = _explain(pcb_path, before_pcb, probe=probe, probe_timeout_s=probe_timeout_s,
                   max_rows=max_rows)
    if out["ok"] and out["rows"]:
        _room(out["before_pcb"], out["rows"])
    return out


def _routed_from(call: dict) -> Path | None:
    """The board every round is routed from: what a round goes stale with."""
    from silkrein.route.run_record import read
    record = read(call["pcb_path"])[0]
    return record and record["input"]


@mcp.tool()
@records.routes(source=_routed_from, target="pcb_path")
def patch_route(pcb_path: str, patch: dict, max_rounds: int = 3) -> dict:
    """Route the original board again under a small change to the intent, as one round of a
    capped loop. Read ``explain_route`` first; its ``patch`` values fit here.

    ``pcb_path`` is a board ``route_with_intent`` (an empty intent is fine) or an earlier
    round returned: the change applies to the intent of THAT board, so send the best one. A
    route that returned no board has a ``route_record``; pass the board's path all the same.

    ``patch`` is a JSON merge patch on the intent: objects merge, ``null`` deletes. Lists of
    named items (``net_classes``, ``diff_pairs``, ``length_match``, ``corridors``,
    ``keepouts``) change by name: a list adds or updates items, ``{name: null}`` removes one.
    Example: ``{"dials": {"engine": "trouting"}, "net_classes": [{"name": "FINE", "nets":
    ["CLK"], "track_width_mm": 0.15, "clearance_mm": 0.15}]}``. An invalid, unchanged or
    already tried intent is refused and uses no round.

    ``max_rounds`` (1-10) is fixed by the first patch. Each round writes its own board,
    ``<stem>.round<n>.kicad_pcb``, and a row in ``<stem>.kicad_mcp.rounds.json``.

    Returns the round's ``open`` and ``new_errors`` (graded under the ORIGINAL board's rules,
    so loosening a rule gains nothing), ``before``, ``better``, ``dials_used``,
    ``intent_ignored``, ``arms`` (how each router of engine ``best`` did: ``unconnected``,
    all ``drc_errors``, seconds), the ``best`` round so far with its board, ``rounds_left``
    and ``stopped_because`` (``clean`` | ``round_cap`` | null; 0 left once clean). A round
    without new errors ranks above one with, however many nets it leaves open. ``ok`` says a
    board came back, not that it is clean. A round takes as long as the route did. A new
    ``route_with_intent`` on the original board starts a new loop.
    """
    from silkrein.route.patch_loop import patch_route as _patch
    from silkrein.server.tools.routing import autoroute
    return _patch(pcb_path, patch, route_fn=autoroute, max_rounds=max_rounds)
