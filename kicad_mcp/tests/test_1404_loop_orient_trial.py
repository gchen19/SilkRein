"""SR-1404 — the finished-board orientation trial for hot-loop decouplers.

``_orient_toward`` aims a companion's ``face_pad`` — the pad on the POWER net —
at its anchor pin along the escape normal. For a collinear two-pad cap that
structurally throws the GROUND pad ~180° away from the IC's ground pin, which is
verbatim the reversed-decoupler geometry the grader's T2b quad exists to
penalise: on ``tps56a37`` the recipe arm encloses 65 % MORE hot-loop area than a
build with **no recipe at all**.

No seed-time rule fixes it. Three were built and measured on SR-1404 — the ground
return leg, the grader's own quad at the pin-local seed, and the same under a
row-span budget — and every one made the finished board worse (8.83 and
12.16 mm² against a base of 8.11), because the row packer, ``rank_wrap_overflow``
and the intent refine all move the cap after the angle is chosen. The rotation
that IS a strict win on ``tps56a37`` costs 1.06 mm of *seed* anchor gap, which any
band-based guard refuses, and the refine then gives that gap back.

So the trial re-PLACES the board per candidate rotation and keeps one only when
the finished hot loop is strictly better. These tests pin the three properties
that make that safe: it is off by default, the forced angle genuinely reaches the
placement, and an accepted move is conjunctively better — never area bought with
pin→cap run.
"""
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb.board_placer import (
    _LOOP_ORIENT_PLC_TOL_PCT,
    BoardPlacerConfig,
    _loop_orient_candidates,
    _loop_orient_metrics,
    _relative_anchors,
    place_board,
)
from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import library_recipe
from kicad_mcp.authoring.recipes.compiler import compile_recipes
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests._tps56a37_assets import register_turned_land
from tests.conftest import seeded_footprints

_FIX = Path(__file__).parent / "datasets" / "hand_authored_references"
_NAME = "tps56a37"


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("VQFN-HR-10_TPS56A37"):
        register_turned_land()  # the board where a rotation wins; see its docstring
        yield


def _register(name):
    for mod in sorted((_FIX / name / "footprints").glob("*.kicad_mod")):
        if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
            entry, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
            pcb_writer.FOOTPRINT_CATALOG[mod.stem] = entry


@pytest.fixture(scope="module")
def circ_cons():
    """The fixture on the path a recipe build actually takes — the intent
    objective, with ``project_builder._INTENT_ANCHOR_W``. A bare
    ``BoardPlacerConfig`` places a different board, and the dominant rotation this
    module asserts exists only on the real one."""
    _register(_NAME)
    spec = json.loads((_FIX / _NAME / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    circuit = parse_spec(spec)
    compiled = compile_recipes(circuit, [library_recipe(_NAME)])
    plans = [p for p in (build_intent_plan(b, circuit) for b in compiled.bound)
             if not p.is_empty()]
    return circuit, compiled.constraints, plans


def _place(circ_cons_plans, **cfg_kw):
    circuit, cons, plans = circ_cons_plans
    cfg = BoardPlacerConfig(
        refine=True, refine_objective="intent", intent_plan=plans,
        intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0, **cfg_kw)
    return place_board(circuit, config=cfg, constraints=cons)


def _metrics(circ_cons_plans, placement):
    circuit, cons, _plans = circ_cons_plans
    by_ref = {p.ref: p for p in circuit.parts}
    rel = _relative_anchors(cons, by_ref)
    net_of = {(str(r), str(pd)): n.name
              for n in (circuit.nets or ()) for (r, pd) in n.nodes}
    return _loop_orient_metrics(circuit, placement, rel, by_ref, net_of)


def _loop_caps(circ_cons_plans, placement=None):
    """The refs the trial will actually rotate, via the SHIPPED predicate.

    This used to re-implement the rule inline (hot-loop only). When the search
    widened to off-loop caps — a boot cap re-flows the row its hot-loop
    neighbours sit in, and on this fixture that is a strictly-dominant
    composition the old set could not reach — the duplicate went stale and the
    placement-count assertion below failed against a rule nothing shipped.
    Reading ``_loop_orient_candidates`` is the point: the count is only
    meaningful if it counts what the search counts."""
    circuit, cons, _plans = circ_cons_plans
    by_ref = {p.ref: p for p in circuit.parts}
    rel = _relative_anchors(cons, by_ref)
    place = placement if placement is not None else _place(
        circ_cons_plans, loop_orient_force={})
    refs = _loop_orient_candidates(rel, place.rotations)
    by = {a.ref: a for a in rel}
    return [by[r] for r in refs]


def test_default_off_is_byte_identical(circ_cons):
    """The trial is opt-in: nothing runs it unless the caller or the RECIPE asks.

    ⚠ Since SR-1511 this fixture's own recipe opts in, so "leave the config flag
    off" is no longer a no-trial arm here — the request lives on the anchors.
    The honest no-trial baseline is ``loop_orient_force={}``, the search's own
    recursion guard. Asserting the config default alone would now pass while
    measuring the trial, which is the vacuous-gate shape this repo keeps finding.
    """
    assert BoardPlacerConfig().loop_orient_trial is False
    assert BoardPlacerConfig().loop_orient_force is None
    a = _place(circ_cons, loop_orient_force={})
    b = _place(circ_cons, loop_orient_trial=False, loop_orient_force={})
    assert a.positions == b.positions
    assert a.rotations == b.rotations
    assert "loop_orient_trial" not in a.report


def test_forced_rotation_actually_reaches_the_placement(circ_cons):
    """``loop_orient_force`` must reach the ``side_hint`` branch, not be silently
    dropped. SR-1404's history has two fixes that changed nothing because the code
    they patched was never on the recipe's path — a lever is not a lever until a
    behavioural test shows the output move."""
    base = _place(circ_cons)
    caps = _loop_caps(circ_cons)
    assert caps, "fixture no longer carries side_hint hot-loop decouplers"
    ref = caps[0].ref
    want = (base.rotations[ref] + 90.0) % 360.0
    forced = _place(circ_cons, loop_orient_force={ref: want})
    assert forced.rotations[ref] == pytest.approx(want)
    assert forced.rotations[ref] != pytest.approx(base.rotations[ref])
    # the forced angle must drive the geometry too, not just the reported number
    assert forced.positions[ref] != base.positions[ref]


def test_trial_takes_only_a_conjunctively_better_rotation(circ_cons):
    """An accepted move lowers the enclosed area, does not raise the perimeter,
    and does not buy either with the pin→cap run.

    Area alone is degenerate (SR-1319: a sliver wins on area by stretching) and the
    area-optimal rotation on this fixture pays 18.8 % of the placement inductance
    — the exact Goodhart trade the anchor tie band exists to refuse. So the gate
    is conjunctive, and this asserts the conjunction rather than a golden number.
    """
    # SR-1511: the recipe opts in, so the baseline must disable the trial
    # explicitly (``loop_orient_force={}``) rather than just omit the flag.
    base = _place(circ_cons, loop_orient_force={})
    got = _place(circ_cons, loop_orient_trial=True)
    b_area, b_perim, b_run = _metrics(circ_cons, base)
    g_area, g_perim, g_run = _metrics(circ_cons, got)
    if got.positions == base.positions and got.rotations == base.rotations:
        pytest.fail("tps56a37 carries a known dominant rotation (C2 +180°); "
                    "the trial found none — the candidate path stopped running")
    assert g_area < b_area
    assert g_perim <= b_perim + 1e-9
    assert (g_run - b_run) / b_run * 100.0 <= _LOOP_ORIENT_PLC_TOL_PCT
    rep = got.report.get("loop_orient_trial")
    assert rep and rep["taken"], rep
    assert rep["placements"] == 1 + 3 * len(_loop_caps(circ_cons, base))


def test_the_land_as_ti_draws_it_needs_no_rotation(circ_cons):
    """On the committed land (the board layout page's view) the recipe's side hints
    already face the right edges: the seed's hot loop is a third of the turned land's or
    less, and the trial, with candidates to try, takes nothing."""
    turned_area, _, _ = _metrics(circ_cons, _place(circ_cons, loop_orient_force={}))
    with seeded_footprints("VQFN-HR-10_TPS56A37"):
        pcb_writer.FOOTPRINT_CATALOG.pop("VQFN-HR-10_TPS56A37", None)
        _register(_NAME)
        circuit = parse_spec(json.loads((_FIX / _NAME / "spec.json").read_text()))
        compiled = compile_recipes(circuit, [library_recipe(_NAME)])
        plans = [p for p in (build_intent_plan(b, circuit) for b in compiled.bound)
                 if not p.is_empty()]
        drawn = (circuit, compiled.constraints, plans)
        base = _place(drawn, loop_orient_force={})
        got = _place(drawn, loop_orient_trial=True)
        assert _loop_caps(drawn, base)
        assert _metrics(drawn, base)[0] < turned_area / 3
    assert (got.positions, got.rotations) == (base.positions, base.rotations)


def test_trial_reports_what_it_did(circ_cons):
    """The decision must be legible in the report — which refs moved, and the
    before/after of each metric it gated on."""
    rep = _place(circ_cons, loop_orient_trial=True).report["loop_orient_trial"]
    for key in ("taken", "candidates", "area_mm2", "perimeter_mm",
                "pin_to_cap_mm", "placements"):
        assert key in rep, (key, rep)
    assert rep["area_mm2"][1] < rep["area_mm2"][0]
    assert rep["perimeter_mm"][1] <= rep["perimeter_mm"][0] + 1e-9


def test_build_project_forwards_the_trial_to_the_recipe_placer(monkeypatch, tmp_path):
    """The recipe path builds its OWN ``BoardPlacerConfig`` (the intent objective)
    and discards a caller's ``placer``, so a knob that lives only on the dataclass
    is unreachable exactly where it matters. SR-1440's lesson: a library knob is not
    a feature until the calling layer forwards it.

    Intercepts the config at construction — which happens well before the
    schematic is emitted — so this costs a recipe compile, not a full build.
    """
    from kicad_mcp.authoring.pcb import board_placer as bp

    class _Stop(Exception):
        pass

    seen = {}

    def _spy(**kw):
        seen.update(kw)
        raise _Stop

    monkeypatch.setattr(bp, "BoardPlacerConfig", _spy)
    _register(_NAME)
    spec = json.loads((_FIX / _NAME / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    from kicad_mcp.authoring import project_builder
    for want in (False, True):
        seen.clear()
        with pytest.raises(_Stop):
            project_builder.build_project(
                spec, tmp_path / f"out-{want}", project_name="p",
                place_board=True, layout_recipes=[_NAME],
                loop_orient_trial=want)
        assert "loop_orient_trial" in seen, sorted(seen)
        assert seen["loop_orient_trial"] is want
