"""#370 — ``autoroute``'s placement preflight: look at the placement before routing it.

A router cannot fix a placement. Two overlapping parts, a pad on another net's
pad or a pad off the board are in the routed board exactly as they were in the
unrouted one — after the route has been paid for (measured on the SR-1792 A/B
corpus: one ``engine="best"`` run spent 1 856 s routing a board with seven
colliding pairs and returned them all).

This runs the geometric sections of ``check_placement`` (no kicad-cli, ~0.2 s
on a 40-part board) and returns them as ``result["placement_preflight"]``.

``mode``:

* ``"warn"`` — report and route. Hand-laid reference boards tuck
  courtyards into each other on purpose (7 of the repo's own ``good_placement``
  boards do), so an overlap is not refused unasked.
* ``"auto"`` (#380; ``autoroute``'s default) — refuse only the findings nobody
  places on purpose: a pad
  short, pads of two nets inside the clearance rule, a drilled pad in another
  part's courtyard, a pad off the board (``blocking``). A courtyard overlap or
  a part in a keep-out is reported and routed. On the 174 readable boards this
  repo tracks, 13 carry a blocking finding and none of them is a board somebody
  meant; of the 16 with a courtyard overlap and nothing else, at least 10 are.
  It became the default once the Freerouting suite had been run under it: 31
  router calls, every placement clean, none refused.
* ``"refuse"`` — a placement with ANY error is not routed; the findings come
  back with ``error: "illegal_placement"``.
* ``"off"`` — no check.

KiCad's own DRC is NOT part of it: on the same corpus 35 of 69 boards carry a
``hole_clearance`` error between a connector's own pads and its own mounting
holes, which no placement changes.
"""
from __future__ import annotations

from silkroute.core.unrun_check import TOOL_FAILURES, unrun

MODES = ("warn", "auto", "refuse", "off")
_ROWS = 5
_SECTIONS = ("courtyard_overlaps", "pad_conflicts", "outside_outline",
             "pth_in_courtyard", "footprints_in_keepout")


def placement_preflight(pcb_path, mode: str = "warn") -> dict | None:
    """The preflight block for ``pcb_path``, or ``None`` when ``mode`` is ``"off"``.
    ``refused`` is True in ``"refuse"`` mode on a placement with errors and in
    ``"auto"`` mode on one with ``blocking`` errors. A
    board that cannot be read is ``checked: False`` and is never refused here —
    the router's own reader says why."""
    if mode not in MODES:
        msg = f"placement_preflight must be one of {MODES}, got {mode!r}"
        raise ValueError(msg)
    if mode == "off":
        return None
    from silkroute.layout.authoring.pcb.placement_check import check_placement
    try:
        chk = check_placement(pcb_path, run_drc=False)
    except Exception as exc:     # the preflight never costs a route
        return unrun(exc, expected=(*TOOL_FAILURES, ValueError),
                     what="placement preflight", mode=mode, refused=False)
    if not chk.get("ok"):
        return {"mode": mode, "checked": False, "refused": False,
                "reason": chk.get("reason")}
    # A clean placement costs the result four keys (autoroute's summary form is
    # held to a byte ceiling, #165); the counts and rows come only with errors.
    counts = chk.get("counts") or {}
    # ``errors`` here is overlaps + pad conflicts + holes in courtyards + parts in
    # a keep-out + pads past the edge (no DRC ran), so the rest is what blocks.
    blocking = (chk["errors"] - counts.get("courtyard_overlaps", 0)
                - counts.get("footprints_in_keepout", 0))
    out = {"mode": mode, "checked": True, "errors": chk["errors"],
           "refused": (mode == "refuse" and chk["errors"] > 0)
           or (mode == "auto" and blocking > 0)}
    if chk["errors"]:
        out["blocking"] = blocking
        out["counts"] = {k: v for k, v in counts.items()
                         if v and k != "drc_errors"}
        out["findings"] = {k: chk[k][:_ROWS] for k in _SECTIONS if chk.get(k)}
        out["note"] = ("the placement has errors no router can fix; they will be in the "
                       "routed board. check_placement lists every one."
                       + ("" if out["refused"] else
                          " placement_preflight='refuse' stops before routing."))
    return out


def refusal(pcb_path, pre: dict) -> dict:
    """The ``autoroute`` result for a refused placement: nothing routed or written."""
    n = pre["blocking"] if pre["mode"] == "auto" else pre["errors"]
    return {"ok": False, "stage": "placement_preflight", "pcb_in": str(pcb_path),
            "error": "illegal_placement", "placement_preflight": pre,
            "reason": (f"placement has {n} error(s) no router can fix "
                       f"({', '.join(f'{k}={v}' for k, v in pre['counts'].items() if v)}); "
                       "not routed. Fix the placement (check_placement lists them) or "
                       "pass placement_preflight='warn' to route anyway.")}
