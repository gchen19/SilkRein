"""SR-1657 — a forced rotation must reach the board or be reported where it drops.

``_maybe_bridge_to_gnd`` rebinds a tight decap to a between-pins bridge DURING
placement, and the between-pins branch derives the cap's angle from the straddle.
It never read ``cluster_rot_force`` / ``loop_orient_force``, so a forced angle
silently vanished: ams1117 and lm2662 came out byte-identical with the SR-596 search
on, which read as "the search declined" when the force never reached them.

The fix has two halves, and both are pinned here:

* **honour** — a ref the caller forced is not auto-bridged; it takes the
  single-pin path, which applies the force (ams1117 C1/C2);
* **report** — a RECIPE bridge (``between`` → ``pin2``) still owns its angle, so a
  force on one lands in ``report["between_pins_notes"]`` at the point of the drop,
  for every caller, not only the SR-596 search (tps25810 R1).

Forces are unset on every default build, so neither half changes a shipped board.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import library_recipe
from kicad_mcp.authoring.recipes.compiler import compile_recipes
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))   # the corpus registrar modules
_FIX = Path(__file__).parent / "datasets" / "hand_authored_references"


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RVC0020A"):
        yield


def _ams1117():
    import test_bq25622_genuine  # noqa: F401  (keeps the corpus path importable)
    circ = parse_spec(json.loads((_FIX / "ams1117" / "spec.json").read_text()))
    return circ, compile_recipes(circ, [library_recipe("ams1117")]).constraints


def _same_angle(a: float, b: float) -> bool:
    d = (a - b) % 360.0
    return min(d, 360.0 - d) < 1e-6


def test_a_forced_auto_bridge_cap_takes_the_forced_angle():
    circ, cons = _ams1117()
    base = place_board(circ, constraints=cons)
    # Guard the premise: C1/C2 really are the caps the auto-bridge takes.
    assert {"C1", "C2"} <= set(base.rotations)
    for delta in (90.0, 270.0):
        force = {r: (base.rotations[r] + delta) % 360.0 for r in ("C1", "C2")}
        got = place_board(circ, constraints=cons,
                          config=BoardPlacerConfig(cluster_rot_force=force))
        for r, want in force.items():
            assert _same_angle(got.rotations[r], want), (
                f"{r}: forced {want}, finished at {got.rotations[r]} — the "
                f"auto-bridge dropped the force (SR-1657)")
        assert not got.report.get("between_pins_notes"), got.report


def test_the_loop_orient_force_is_honoured_too():
    circ, cons = _ams1117()
    base = place_board(circ, constraints=cons)
    want = (base.rotations["C1"] + 90.0) % 360.0
    got = place_board(circ, constraints=cons,
                      config=BoardPlacerConfig(loop_orient_force={"C1": want}))
    assert _same_angle(got.rotations["C1"], want)


def test_an_empty_force_leaves_the_bridge_byte_identical():
    """``{}`` is the in-trial "force nothing" value; it must not change the board."""
    circ, cons = _ams1117()
    base = place_board(circ, constraints=cons)
    got = place_board(circ, constraints=cons,
                      config=BoardPlacerConfig(cluster_rot_force={},
                                               loop_orient_force={}))
    assert got.positions == base.positions
    assert got.rotations == base.rotations


# --- the report half: a recipe-declared bridge keeps its own angle ----------

def _tps25810():
    from . import test_tps25810_genuine as t25
    t25._register()
    spec = json.loads((_FIX / "tps25810" / "spec.json").read_text())
    rec = json.loads((Path(__file__).parent.parent / ("../packages/silkroute-layout/src/"
                                                      "silkroute/layout/authoring/recipes")
                      / "library" / "tps25810.json").read_text())
    circ = parse_spec(spec, strict=True)
    return circ, compile_recipes(circ, [rec], hard_anchors=True).constraints


def test_a_force_on_a_recipe_bridge_is_reported_at_the_drop():
    circ, cons = _tps25810()
    base = place_board(circ, constraints=cons)
    assert base.report.get("between_pins_notes", []) == []   # the bridge is kept
    want = (base.rotations["R1"] + 90.0) % 360.0
    got = place_board(circ, constraints=cons,
                      config=BoardPlacerConfig(cluster_rot_force={"R1": want}))
    notes = [n for n in got.report.get("between_pins_notes", []) if "forced rotation" in n]
    assert len(notes) == 1 and notes[0].startswith("R1:"), got.report
    # Reported, not applied: the bridge's own angle stands.
    assert _same_angle(got.rotations["R1"], base.rotations["R1"])
