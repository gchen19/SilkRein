"""SR-1511 — `loop_orient_trial` is a PER-RECIPE opt-in, not a global default.

SR-1404 shipped the finished-board orientation trial opt-in and left the
default-ON question open. SR-1511 measured it across the corpus and **rejected**
the global flip: the trial buys 11.6–48.4 % of enclosed hot-loop area on 9 of 21
recipes, but costs datasheet-side agreement on 5 of those 9 — and on
``tps25810`` it breaks the pinned ``>= 1.0`` side-fidelity floor (1.0 → 0.9).
A global default would take ``tps25810``'s and ``adp5052``'s losses to buy
``lt8640s``'s win.

So a recipe asks for it on its own companions, the way SR-1372's ``rank_wrap``
does. These tests pin the three properties that makes safe:

* a recipe that does not ask is byte-identical to no trial at all;
* a recipe that asks gets it with **no board-wide flag set**;
* the trial's own re-entry does not re-trigger on the per-recipe flag.

That last one is a bug this design actually introduced: the flag lives on the
ANCHORS, which the inner ``place_board`` call re-reads, so clearing
``loop_orient_trial`` — sufficient while the config flag was the only way in —
recursed until ``RecursionError``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb.board_placer import (
    BoardPlacerConfig,
    _loop_orient_requested,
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
# tps56a37 opts IN (SR-1404's own fixture); tps25810 deliberately does NOT — it is
# the board whose pinned >= 1.0 side-fidelity floor the trial breaks.
_IN, _OUT = "tps56a37", "tps25810"


# Some fixtures' land patterns do not live beside them (tps25810's RVC0020A is
# under tests/datasets/phase17_tps25810/). Without these the recipe dies on
# UnregisteredFootprintError, which is a HARNESS gap and not a product defect.
_EXTRA_LANDS = tuple(sorted(
    (Path(__file__).parent / "datasets").glob("phase17_*/footprints.pretty")))


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("VQFN-HR-10_TPS56A37", "RVC0020A", "WQFN-HR18__RYK_TEX", "RWL0009A"):
        register_turned_land()  # the board where a rotation wins; see its docstring
        yield


def _register(name):
    for d in (_FIX / name / "footprints", *_EXTRA_LANDS):
        for mod in sorted(d.glob("*.kicad_mod")):
            if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
                entry, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
                pcb_writer.FOOTPRINT_CATALOG[mod.stem] = entry


def _setup(name):
    _register(name)
    spec = json.loads((_FIX / name / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    circuit = parse_spec(spec)
    compiled = compile_recipes(circuit, [library_recipe(name)])
    plans = [p for p in (build_intent_plan(b, circuit) for b in compiled.bound)
             if not p.is_empty()]
    return circuit, compiled.constraints, plans


def _place(circuit, cons, plans, **kw):
    cfg = BoardPlacerConfig(
        refine=True, refine_objective="intent", intent_plan=plans,
        intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0, **kw)
    return place_board(circuit, config=cfg, constraints=cons)


def test_the_library_split_is_the_measured_one():
    """The opt-in list is a MEASURED decision, not a preference — pin it so a
    later edit has to restate the measurement (design/loop_orient_default_on…).

    ⚠ SR-1557 removed ``mcu_decoupling_congestion`` from the ON side. SR-1511 had
    licensed it on ``placement_bound`` 0 -> 0, but that was measured on the
    recipe's DEFAULT 4-layer board; ``test_route_feedback.py`` builds a 2-layer
    15x15 economy variant of the same recipe and there the extra rotation
    re-boxes ``+3V3``, regressing SR-1050. Bisected: passes at ``e6513f83``, fails
    at ``d082c03e`` (SR-1511), passes with the opt-in removed. Re-enabling it needs
    a measurement that covers the board VARIANTS the gates build, not just each
    recipe's own spec.
    """
    opted = {n for n in ("lt8640", "lt8640s", "mcu_decoupling_congestion",
                         "tps56a37", "tps546c25", "tps25810", "adp5052",
                         "tps65263", "tps7h4012")
             if getattr(library_recipe(n), "loop_orient_trial", False)}
    assert opted == {"lt8640", "lt8640s", "tps56a37", "tps546c25"}, opted
    # deliberately left off, each for a recorded reason
    for name in ("tps25810", "adp5052", "tps65263", "tps7h4012",
                 "mcu_decoupling_congestion"):
        assert not getattr(library_recipe(name), "loop_orient_trial", False), name


def test_the_mcu_recipe_records_why_its_optin_was_removed():
    """A bare absence reads as an oversight and invites re-enabling. SR-1557's
    reason must travel with the recipe, so the next reader meets the measurement
    before the temptation."""
    import json
    from pathlib import Path

    import silkrein.layout.authoring.recipes as _recipes  # the library moved (SR-3091)
    raw = json.loads((Path(_recipes.__file__).parent
                      / "library"
                      / "mcu_decoupling_congestion.json").read_text())
    assert "loop_orient_trial" not in raw, "the SR-1557 opt-in must stay removed"
    why = raw.get("_loop_orient_trial", "")
    assert "1557" in why and "+3V3" in why, (
        f"the recipe should say WHY it is off, naming the defect; got {why[:160]!r}")


def test_a_recipe_that_asks_gets_it_with_no_board_flag():
    """The whole point: no `BoardPlacerConfig(loop_orient_trial=True)` anywhere,
    and the trial still runs because the RECIPE asked."""
    circuit, cons, plans = _setup(_IN)
    assert any(getattr(c, "loop_orient", False) for c in cons.fixed.values())
    cfg = BoardPlacerConfig()
    assert cfg.loop_orient_trial is False
    assert _loop_orient_requested(cfg, cons, circuit) is True
    got = _place(circuit, cons, plans)
    assert got.report.get("loop_orient_trial"), (
        "recipe opted in but the trial did not run")
    assert got.report["loop_orient_trial"]["taken"]


def test_a_recipe_that_does_not_ask_is_untouched():
    """tps25810 must be byte-identical to the no-trial placement — its pinned
    side-fidelity floor is 1.0 and the trial takes it to 0.9."""
    circuit, cons, plans = _setup(_OUT)
    assert not any(getattr(c, "loop_orient", False) for c in cons.fixed.values())
    assert _loop_orient_requested(BoardPlacerConfig(), cons, circuit) is False
    got = _place(circuit, cons, plans)
    assert "loop_orient_trial" not in got.report
    forced_off = _place(circuit, cons, plans, loop_orient_force={})
    assert got.positions == forced_off.positions
    assert got.rotations == forced_off.rotations


def test_the_trials_own_reentry_does_not_recurse_on_the_recipe_flag():
    """`loop_orient_force is None` is the recursion guard, NOT the cleared
    `loop_orient_trial` flag: the per-recipe opt-in lives on the anchors, which
    the inner place_board re-reads. Clearing only the flag recursed forever."""
    circuit, cons, plans = _setup(_IN)
    inner = BoardPlacerConfig(loop_orient_trial=False, loop_orient_force={})
    assert _loop_orient_requested(inner, cons, circuit) is True, (
        "the recipe still asks — so the flag alone cannot be the guard")
    # …and the guard that IS used keeps the inner call out of the search.
    got = _place(circuit, cons, plans, loop_orient_force={})
    assert "loop_orient_trial" not in got.report


def test_board_flag_still_works_for_a_caller_who_wants_it_everywhere():
    circuit, cons, plans = _setup(_OUT)          # a recipe that does NOT ask
    got = _place(circuit, cons, plans, loop_orient_trial=True)
    assert _loop_orient_requested(
        BoardPlacerConfig(loop_orient_trial=True), cons, circuit) is True
    base = _place(circuit, cons, plans)
    assert got.positions != base.positions, (
        "board-wide flag should still reach a recipe that did not opt in")
