"""SR-1452 — the quench repair on the bq25622 recipe placement, against the
pinned KRT. Slow (two KRT-in-the-loop runs, ~6 min each on this box) — run via
``pytest -m slow``.

What is asserted is the INVARIANT the gate exists for, not a routing verdict:
at the default tolerance a round that closes SDA by spending recipe grade is
refused, so the output placement is the input's; with the dial opened the
loop may close SDA, and it must never hand back a board whose DRC floor rose
or whose grade fell below the dial. Which of those two happens on this board is
a KRT reading (SR-1143) and is reported, not pinned.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "scripts"))
from tests.conftest import require_krt  # noqa: E402

pytestmark = pytest.mark.slow


def _bq(tmp_path):
    from render_nogold_placements import _load
    from render_nogold_wiring import _route_plan
    from test_corpus_pipeline import GOLDS

    from kicad_mcp.authoring import build_project
    g = next(g for g in GOLDS if g["name"] == "bq25622")
    spec, _recipe, _bound, lib = _load("bq25622", g["recipe"], g["mod"])
    lib_dir = HERE.parent / ("../packages/silkrein-layout/src/"
                             "silkrein/layout/authoring/recipes/library")
    rec = json.loads((lib_dir / f"{g['recipe']}.json").read_text())
    rspec, build_kw, _ = _route_plan(spec, rec)
    res = build_project(rspec, tmp_path / "build", project_name="bq25622", place_board=True,
                        layout_recipes=[rec], extra_lib_symbols=lib, signal_taxonomy=True,
                        **build_kw)
    return Path(res["files"]["pcb"]), rspec, rec


@pytest.mark.krt
@pytest.mark.timeout(3600)
def test_default_tolerance_refuses_to_buy_a_net_with_recipe_grade(tmp_path):
    require_krt()
    from kicad_mcp.authoring.pcb.route_feedback_quench import (
        footprint_poses,
        repair_placement_quench,
    )
    pcb, spec, rec = _bq(tmp_path)
    r = repair_placement_quench(pcb, spec, rec, out_pcb=tmp_path / "out.kicad_pcb", rounds=3,
                                work_dir=tmp_path / "w")
    if not r.available:
        pytest.skip(r.reason)
    assert r.ok, r.reason
    assert r.locked_refs == ["U1"]
    assert r.baseline["placement_mean"] is not None and r.baseline["floor"] is not None
    # every accepted round satisfied the gate; every rejected one says why
    for v in r.verdicts:
        if v["accept"]:
            assert v["floor"] <= r.baseline["floor"]
            assert v["mean"] is None or v["mean"] >= r.baseline["placement_mean"] - 0.005
        else:
            assert v["exit_code"] in (3, 4, 5) and v["why"]
    # the output never regresses the input on either axis
    assert r.final["placement_mean"] >= r.baseline["placement_mean"] - 0.005 - 1e-9
    assert r.final["floor"] <= r.baseline["floor"]
    if r.stopped_because == "nothing_to_repair" or not any(v["kept"] for v in r.verdicts):
        assert r.stopped_because in ("nothing_to_repair", "no_round_accepted")
        assert footprint_poses(Path(r.out_pcb)) == footprint_poses(pcb)    # byte-identical poses


@pytest.mark.krt
@pytest.mark.timeout(3600)
def test_an_opened_dial_may_trade_grade_for_a_net_but_never_past_the_dial(tmp_path):
    require_krt()
    from kicad_mcp.authoring.pcb.route_feedback_quench import repair_placement_quench
    pcb, spec, rec = _bq(tmp_path)
    r = repair_placement_quench(pcb, spec, rec, out_pcb=tmp_path / "out.kicad_pcb", rounds=3,
                                grade_tolerance=0.05, work_dir=tmp_path / "w")
    if not r.available:
        pytest.skip(r.reason)
    assert r.ok, r.reason
    assert r.final["floor"] <= r.baseline["floor"]
    assert r.final["placement_mean"] >= r.baseline["placement_mean"] - 0.05 - 1e-9
    if r.stopped_because == "nothing_to_repair":
        # KRT routed the input clean at round 0 (bq25622 from main after SR-1463
        # does); the loop never proposed a move, and must not have made one
        assert not r.moved and not r.failed_before
    elif any(v["kept"] for v in r.verdicts):
        # `kept`, not the gate's `accept` (SR-2162): the gate also passes round 0
        # (the incumbent's self-score) and rounds KRT then reverts for not
        # beating it — measured: rounds_accepted 0, a passing round-1 verdict
        assert r.moved, "a kept round moved nothing"
        assert "U1" not in r.moved                                          # the lock held
    else:
        assert r.stopped_because == "no_round_accepted"
        assert not r.moved, f"no round was kept, yet parts moved: {sorted(r.moved)}"


@pytest.mark.krt
@pytest.mark.timeout(3600)
def test_a_crowded_board_never_comes_back_worse(tmp_path):
    """#908 — the loop on a board that needs no third-party symbol file: an MCU with
    twelve decouplers on 15 x 15 mm, where the router leaves nets open at first."""
    require_krt()
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.pcb.route_feedback_quench import (
        footprint_poses,
        repair_placement_quench,
    )
    name = "mcu_decoupling_congestion"
    spec = json.loads((HERE / "datasets/hand_authored_references" / name / "spec.json").read_text())
    spec["board"] = {**(spec.get("board") or {}), "layers": 2, "size_mm": [15, 15]}
    res = build_project(spec, tmp_path / "build", project_name="crowded", place_board=True,
                        schematic=False, layout_recipes=[name])
    pcb = Path(res["files"]["pcb"])
    before = pcb.read_bytes()
    r = repair_placement_quench(pcb, spec, name, out_pcb=tmp_path / "out.kicad_pcb", rounds=2,
                                work_dir=tmp_path / "w")
    assert r.ok, r.reason
    assert pcb.read_bytes() == before
    assert r.failed_before, "the router closed this board at once: it no longer tests the loop"
    assert r.rounds_run > 1 and "U1" not in r.moved
    kept = [v for v in r.verdicts if v["kept"]]
    assert r.final["floor"] <= r.baseline["floor"]
    if kept:
        assert r.moved and kept[-1]["score"] < r.verdicts[0]["score"]
    else:
        assert footprint_poses(Path(r.out_pcb)) == footprint_poses(pcb)
