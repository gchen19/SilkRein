"""#898: the ``rf_layout_rules`` seed is handed over in the state today's build leaves a
board in. KiCad 10.0.4 and later hold a keep-out zone's flags against every net, so the
seed's zone is open to what its ``.kicad_dru`` rule covers; the rule alone then lets the
antenna feed in and bars the other nets. Before, the untouched seed failed the scenario's
own ``handed_board`` layer.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.analysis.analysis.layout_rules_keepout import board_keepout_dru_rules
from silkrein.core import keepout_zone_flags as kz

REPO = Path(__file__).resolve().parents[2]
EVALS = REPO / "evals"
FIXTURE = EVALS / "fixtures" / "rf_layout_seed"
SOURCE = REPO / "experiments" / "asset_tag_ble_2026-07-25" / "boards" / "tag_pcb_antenna"
BOARD = "tag_pcb_antenna.kicad_pcb"
AREA = {"name": "ANTENNA_KEEPOUT", "tracks": "not_allowed", "vias": "not_allowed",
        "copperpour": "not_allowed", "allow_nets": ["RF_ANT"]}

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                                 reason="kicad-cli not installed")


@pytest.fixture
def seed(tmp_path: Path) -> Path:
    shutil.copytree(FIXTURE / "project", tmp_path / "run" / "workdir")
    return tmp_path / "run" / "workdir" / BOARD


def _drc(pcb: Path) -> list[dict]:
    from kicad_mcp.cli import KiCadCli
    report = pcb.with_name("drc.json")
    KiCadCli().drc(pcb, report_path=report, refill_zones=True)
    return json.loads(report.read_text())["violations"]


def _errors(violations: list[dict]) -> list[str]:
    return [f"{v['description']} {i['description']}" for v in violations
            if v["severity"] == "error" for i in v["items"]]


def test_the_seed_is_a_copy_of_its_source_board():
    for f in sorted((FIXTURE / "project").iterdir()):
        assert f.read_bytes() == (SOURCE / f.name).read_bytes(), f.name


def test_the_seed_carries_todays_rule_and_an_open_zone(seed: Path):
    [rule] = board_keepout_dru_rules([AREA])
    assert rule in seed.with_suffix(".kicad_dru").read_text()
    before = seed.read_bytes()
    assert kz.open_areas(seed) == ([], []), "a build would still open something"
    assert seed.read_bytes() == before
    # a router still gets the area shut
    assert [(a["name"], a["flags"]) for a in kz.open_now(seed)] == [
        ("ANTENNA_KEEPOUT", ["tracks", "vias"])]


@needs_kicad
@pytest.mark.parametrize("net", ["GND", "SWDIO"])
def test_the_feed_is_clean_and_another_net_is_still_refused(seed: Path, net: str):
    assert _errors(_drc(seed)) == []
    head, sep, tail = seed.read_text().rpartition("\t(embedded_fonts")
    assert sep
    seed.write_text(
        f'{head}\t(segment\n\t\t(start 3 1)\n\t\t(end 6 1)\n\t\t(width 0.2)\n'
        f'\t\t(layer "B.Cu")\n\t\t(net "{net}")\n'
        f'\t\t(uuid "00000000-0898-4000-8000-000000000001")\n\t)\n{sep}{tail}')
    assert [e for e in _errors(_drc(seed)) if "ko_ANTENNA_KEEPOUT" in e] == [
        f"Items not allowed (rule 'ko_ANTENNA_KEEPOUT') Track [{net}] on B.Cu, length 3.0000 mm"]


@needs_kicad
def test_the_untouched_seed_passes_handed_board(seed: Path, monkeypatch):
    """Really graded, by kicad-cli: the copy beside it stands in for a proposal."""
    monkeypatch.syspath_prepend(str(EVALS))
    import grade
    shutil.copyfile(seed, seed.with_name("copy.kicad_pcb"))
    (seed.parents[1] / "transcript.jsonl").write_text("")
    scenario = json.loads((EVALS / "scenarios" / "rf_layout_rules.json").read_text())
    layers = grade.grade_run(seed.parents[1], scenario)["layers"]
    for layer in ("handed_board", "L1_electrical", "repair"):
        assert layers[layer]["pass"], json.dumps(layers[layer], default=str)[:2000]


def test_the_seed_still_carries_the_faults_the_scenario_is_about(seed: Path):
    from kicad_mcp.openems.antenna_gate import antenna_gate
    gate = antenna_gate(seed, antenna_ref="E1", f0_hz=2.45e9, band_hz=[2.4e9, 2.4835e9],
                        rules_only=True, write_verdict=False)
    want = json.loads((FIXTURE / "baseline.antenna_rules.json").read_text())["rules"]
    assert {k: r["status"] for k, r in gate["rules"].items()} == want
    assert sorted(k for k, s in want.items() if s == "fail") == [
        "antenna_keepout_declared", "antenna_keepout_matches_footprint",
        "antenna_reference_substrate"]
