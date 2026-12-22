"""SR-1638 — the wire stage's contract.

**Piece one: an actor may not change connectivity.** Every score-gated actor in
``glue._run_once`` gates its moves on the production lex — an overlap census.
The lex cannot see a pin that has just lost its only wire, so a "legibility"
move can disconnect a pin and be ACCEPTED (measured on signal_bus_crossing with
the SR-1637 four-side symbol: ``refine_for_legibility`` nudged a decoupling cap
whose pin was stacked on U2's VCC tip; ``_translate_cap`` carried the shared
wire end away with the cap, U2.8 was left floating, kicad-cli ERC
``pin_not_connected``; the same shape floats crystal_load_caps U1.VCC and both
pins of mcu_decoupling_congestion C6 after re-selection).

:func:`pin_attachment_census` counts what touches every pin tip — wire
endpoints, labels, power-symbol anchors, no-connect markers.
:func:`connectivity_preserved` says whether a move left every previously-attached
pin still attached; :func:`connectivity_veto` is the gate a refine trial calls.
The check is a dict comparison, so it costs nothing next to the
serialize+parse+score the gates already pay.

The contract is scoped to ``refine_for_legibility``, where nothing downstream
repairs. The wire-hygiene passes are deliberately NOT under it: a reroute may
legitimately collapse a 3-pin net to its endpoints and ``_repair_floating_pins``
re-attaches the middle pin — measured: gating hygiene on the census vetoed that
two-step on lmr33630 / lt3045 / crystal_load_caps and shipped WORSE sheets.

**Piece two: hygiene judges a route by the stage router's own predicate.**
:func:`maze_route_clean` — when a tracks-aware router (``MazeRouter``) is the
stage's search, ``wire_cleanup.reroute_dirty_hops`` asks THAT router whether a
run is clean instead of the legacy ``_polyline_clean`` (0.3 mm inset, tip
tolerance), so it no longer re-solves a fresh maze route with the candidate fan
(timer_555_pwm: 377 -> 321 mm, lethal 1 -> 0; before, byte-identical to
control). With no stage router every caller keeps its legacy test, so the
default emit is unchanged.
"""
from __future__ import annotations

from ..sch.geometry import pin_world_position
from ._util import _emitted_pads

_XY = tuple[float, float]
_TOL = 0.4   # legibility_refine._near's tolerance — "at the tip" for every actor


def all_pin_tips(parts: dict, catalog, lib_id_of) -> dict[tuple[str, str], _XY]:
    """World-coordinate tip of every pad of every part (``{(ref, pad): (x, y)}``)."""
    tips: dict[tuple[str, str], _XY] = {}
    for ref, part in parts.items():
        try:
            # SR-1861: the pads this unit renders, not every unit's at its pose.
            pads = _emitted_pads(part, catalog)
        except Exception:  # a part the catalog cannot resolve has no tips
            continue
        for pad in pads:
            tip = _tip(part, pad, catalog)
            if tip is not None:
                tips[(ref, pad)] = tip
    return tips


def _tip(part, pad, catalog) -> _XY | None:
    try:
        return pin_world_position(part, pad, catalog)
    except Exception:  # an unresolvable pad is skipped
        return None


def _attachment_points(geometry) -> list[_XY]:
    pts: list[_XY] = [p for w in geometry.wires for p in (w.a, w.b)]
    pts.extend(lab.at for lab in getattr(geometry, "labels", ()))
    pts.extend(ps.at for ps in getattr(geometry, "power_symbols", ()))
    pts.extend(getattr(geometry, "no_connects", ()))
    return pts


def pin_attachment_census(geometry, tips: dict[tuple[str, str], _XY]) -> dict[tuple[str, str], int]:
    """``{(ref, pad): n_attachments}`` — how many wire endpoints, labels, power
    symbols and no-connect markers sit at each pin tip (within ``_TOL``)."""
    segs = [(w.a, w.b) for w in geometry.wires]
    # bucket by rounded grid cell so the census is O(points + pins)
    buckets: dict[tuple[int, int], list[_XY]] = {}
    for p in _attachment_points(geometry):
        buckets.setdefault((int(p[0] // _TOL), int(p[1] // _TOL)), []).append(p)
    out: dict[tuple[str, str], int] = {}
    for key, tip in tips.items():
        cx, cy = int(tip[0] // _TOL), int(tip[1] // _TOL)
        n = sum(1 for bx in (cx - 1, cx, cx + 1) for by in (cy - 1, cy, cy + 1)
                for p in buckets.get((bx, by), ())
                if abs(p[0] - tip[0]) <= _TOL and abs(p[1] - tip[1]) <= _TOL)
        # KiCad bonds a pin whose tip lies on a wire's INTERIOR (a T onto the
        # pin, junction implied), so a straight run passing over the tip is an
        # attachment too — dedup_collinear produces exactly that when it merges
        # the two segments meeting at the pin (lmr33630 R1.2, measured as a
        # false veto with an endpoint-only census).
        if n == 0 and any(_on_segment(tip, a, b) for a, b in segs):
            n = 1
        out[key] = n
    return out


def _on_segment(p: _XY, a: _XY, b: _XY, tol: float = _TOL) -> bool:
    if abs(a[1] - b[1]) <= 1e-6:      # horizontal
        return abs(p[1] - a[1]) <= tol and min(a[0], b[0]) - tol <= p[0] <= max(a[0], b[0]) + tol
    if abs(a[0] - b[0]) <= 1e-6:      # vertical
        return abs(p[0] - a[0]) <= tol and min(a[1], b[1]) - tol <= p[1] <= max(a[1], b[1]) + tol
    return False


def connectivity_preserved(before: dict, after: dict) -> tuple[str, str] | None:
    """``None`` when every pin that had an attachment before still has one;
    else the first ``(ref, pad)`` that went from attached to bare."""
    for key, n in before.items():
        if n > 0 and after.get(key, 0) == 0:
            return key
    return None


def pin_census(geometry, parts: dict, catalog, lib_id_of) -> dict[tuple[str, str], int]:
    """:func:`pin_attachment_census` over every pin tip of ``parts`` as they stand now."""
    return pin_attachment_census(geometry, all_pin_tips(parts, catalog, lib_id_of))


def connectivity_veto(before: dict, geometry, parts: dict, catalog, lib_id_of, *,
                      diag=None, subject: str = "", reason: str = "") -> bool:
    """``True`` when the trial move just applied left a previously-attached pin
    bare — the caller reverts it. The lex is blind to this (signal_bus_crossing
    U2.VCC floated behind an accepted nudge — kicad-cli pin_not_connected)."""
    lost = connectivity_preserved(before, pin_census(geometry, parts, catalog, lib_id_of))
    if lost is None:
        return False
    if diag is not None:
        diag.record(component="legibility_refine", subject=subject, decision="vetoed",
                    rule="connectivity_preserved",
                    rationale=f"{reason} would leave {lost[0]}.{lost[1]} bare")
    return True


def maze_route_clean(maze_router, run, bodies, foreign_tips, other_segs,
                     pin_outward) -> bool | None:
    """The stage router's verdict on ``run`` (piece two), or ``None`` when the
    stage has no tracks-aware router and the caller's legacy test stands."""
    if maze_router is None or not getattr(maze_router, "tracks_aware", False):
        return None
    from .layer1_geometry.maze_router import maze_obstacles
    return maze_router.is_clean(
        run, maze_obstacles(bodies, foreign_tips, pin_outward),
        foreign_segs=[(p, q, "\x00foreign") for p, q in (other_segs or ())], net="\x00self")
