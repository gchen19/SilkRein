"""SR-1579 — the ``place`` sheet-edge clamp must not chase the extreme it moves.

The clamp used to re-place its follower at the margin every iteration, taking
the margin from the live population. The follower's own springs then dragged
that population after it, so the margin moved and the clamp followed: a 4-node
layout translated to x=-123.9 over the production 300 iterations with its span
unchanged, and ``bq25622_charger`` solved its placed IC to x=-3122 — well
inside ``_DIVERGE_MM``, so nothing caught it.

The corpus fixture could not catch it either: ``place_sheet_left`` asserts only
that the placed part is outboard of every other part, which a runaway satisfies
at every iteration count. These tests assert the property a runaway breaks —
STABILITY as the solve runs longer — and they assert the contract as MEASURED,
not as guessed: the clamp line is frozen at the seeds, the placed part sits on
it (or beyond), and the rest of the layout is left to converge normally.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import (
    PlaceNode,
    _rigid_groups,
    _sheet_targets,
    solve_layout,
)

_EDGES = [("H", "A", 1.0), ("H", "B", 1.0), ("A", "C", 1.0), ("B", "C", 1.0)]
_HALF = {"H": (6.0, 6.0), "A": (5.0, 5.0), "B": (5.0, 5.0), "C": (5.0, 5.0)}


def _nodes(hx: float = 20.0):
    pos = {"H": (hx, 40.0), "A": (40.0, 40.0), "B": (60.0, 40.0), "C": (80.0, 40.0)}
    return {r: PlaceNode(pos=p, half=_HALF[r]) for r, p in pos.items()}


def _solve(iters, rule=("left", 12.7), hx=20.0):
    return solve_layout(_nodes(hx), _EDGES, [], iters=iters, rigid=[("H", None, rule)])


def _target(rule=("left", 12.7), hx=20.0):
    nodes = _nodes(hx)
    pos = {r: [n.pos[0], n.pos[1]] for r, n in nodes.items()}
    groups, sheet = _rigid_groups([("H", None, rule)])
    return _sheet_targets(pos, nodes, groups, sheet, 2.54)["H"]


def test_the_placed_part_does_not_move_as_the_solve_runs_longer():
    """THE regression. Pre-fix H.x was 13.5 / -5.4 / -123.9 at 10 / 50 / 300 —
    marching, never settling."""
    xs = {i: _solve(i)["H"][0] for i in (10, 50, 300, 1000)}
    assert max(xs.values()) - min(xs.values()) < 1e-6, xs


def test_the_layout_converges_instead_of_translating():
    """The runaway was a rigid TRANSLATION — the span stayed constant while
    everything slid, so a span check would have passed throughout. The
    centroid is what moves in a translation; assert it settles."""
    def centroid(out):
        return sum(p[0] for p in out.values()) / len(out)

    a, b = _solve(300), _solve(1000)
    assert abs(centroid(a) - centroid(b)) < 1e-6, (centroid(a), centroid(b))
    for ref in ("A", "B", "C"):
        assert abs(a[ref][0] - b[ref][0]) < 1e-6, (ref, a[ref], b[ref])


def test_the_clamp_is_one_sided_an_already_outboard_part_is_not_pulled_to_the_line():
    """'Be at least this far out', not 'sit exactly here'. Started far outboard,
    H is never re-placed ONTO the frozen line — springs may draw it in, but the
    clamp itself does nothing while the constraint is satisfied."""
    _axis, line, _side = _target(hx=-120.0)
    out = _solve(300, hx=-120.0)
    assert out["H"][0] < line, (out["H"][0], line)


def test_the_placed_part_is_still_outboard_on_every_side():
    """The fix must not cost the property the clamp exists for: the placed
    part's body clears every other body on the named side."""
    for side in ("left", "right", "above", "below"):
        out = _solve(300, (side, 12.7))
        k = 0 if side in ("left", "right") else 1
        near = out["H"][k] + (-_HALF["H"][k] if side in ("left", "above") else _HALF["H"][k])
        edges = [out[r][k] + (-_HALF[r][k] if side in ("left", "above") else _HALF[r][k])
                 for r in ("A", "B", "C")]
        if side in ("left", "above"):
            assert near < min(edges), (side, near, edges)
        else:
            assert near > max(edges), (side, near, edges)


def test_the_frozen_line_is_taken_from_the_seeds_not_the_live_population():
    """What makes the feedback loop impossible: the target cannot be moved by
    the body it constrains."""
    axis, line, side = _target()
    assert (axis, side) == (0, "left")
    # seeds: nearest other left edge is A at 40.0 - 5.0 = 35.0; minus pad 2.54,
    # gap 12.7 and H's own half 6.0
    assert abs(line - (35.0 - 2.54 - 12.7 - 6.0)) < 1e-9, line


def test_no_rigid_rule_is_unchanged():
    assert solve_layout(_nodes(), _EDGES, []) == solve_layout(_nodes(), _EDGES, [], rigid=[])


def test_a_real_fixture_solves_on_sheet(monkeypatch):
    """The carrier that exposed it: ``bq25622_charger`` with a sheet-left
    ``place`` solved its IC to x=-3122 (seeded at 20). The recentre hid that
    in the shipped file, which is why no gate noticed — so assert the RAW
    solver output, where the runaway actually lives."""
    import copy
    import json
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd import glue

    roots = [Path(__file__).parent / "datasets" / d
             for d in ("corpus", "held_out", "hand_authored_references")]
    path = next(r / "bq25622_charger" / "spec.json" for r in roots
                if (r / "bq25622_charger" / "spec.json").is_file())
    spec = json.loads(path.read_text())
    spec["draw"] = [{"place": "U1", "relative_to": "sheet", "side": "left",
                     "gap_mm": 76.2}]

    seen: dict = {}
    original = glue.solve_layout

    def capture(nodes, edges, flow, **kw):
        out = original(nodes, edges, flow, **kw)
        seen.update(out)
        return out

    from tests.util.rebind import rebind_everywhere

    # SR-1669: placement moved into glue_stages_place, which binds solve_layout itself.
    patched = rebind_everywhere(monkeypatch, glue, "solve_layout", capture)
    assert glue.__name__ + "_stages_place" in patched, patched
    glue._run_once(copy.deepcopy(spec))

    assert seen, "solve_layout was never called"
    worst = max(max(abs(x), abs(y)) for x, y in seen.values())
    assert worst < 1000.0, f"solve ran away to {worst:.1f} mm: {seen}"
