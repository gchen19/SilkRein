"""SR-3271 — three grader blind spots the planted-defect set (SR-3258) measured.

* ``parity`` compares the board's footprint with the symbol's Footprint field
  (``footprint_mismatch``); the same name from another library is counted, not
  failed.
* ``L2_roles``' ``tied`` check takes ``value_below``: mcu_blink_swd needs a
  capacitor below 1 uF of its own on every VDD* pin, so dropping a 100 nF from
  a rail that keeps its bulk caps fails.
* the ``decoupling`` layer (``evals/decoupling.py``): every sub-1 uF capacitor
  on an IC supply net within ``max_hf_distance_mm`` of a supply pin of that net.

The planted-defect ledger (``test_evals_planted_defects_3258.py``) records which
cells these close; this file proves each piece both ways on its own.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EVALS = REPO_ROOT / "evals"
sys.path.insert(0, str(EVALS))

import board_parity  # noqa: E402 — evals/ is not a package; imported off sys.path
import decoupling  # noqa: E402 — same
import grade  # noqa: E402 — same
import intent_roles  # noqa: E402 — same
import planted_defects  # noqa: E402 — same

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")
sys.path.insert(0, str(Path(__file__).parent))
from test_evals_3256_intent_parity import NETLISTS, _drop, _root  # noqa: E402

MCU = NETLISTS["mcu_blink_swd"]
#: The values of the real Opus run the fixture netlist was taken from.
MCU_VALUES = {"C1": "100nF", "C2": "4.7uF", "C3": "10nF", "C4": "1uF", "C5": "100nF",
              "R1": "270", "R2": "10k"}
HF = "mcu_vdd_pins_each_have_a_hf_decoupler"


def _with_values(nets: dict, values: dict):
    root = _root(nets)
    for comp in root.iter("comp"):
        if comp.get("ref") in values:
            comp.append(_value(values[comp.get("ref")]))
    return root


def _value(text: str):
    import xml.etree.ElementTree as ET

    el = ET.Element("value")
    el.text = text
    return el


def _mcu(nets: dict, values: dict) -> dict:
    roles = intent_roles.load_roles("goldens/mcu_blink_swd.roles.json", EVALS)
    return intent_roles.evaluate(_with_values(nets, values), roles)


# --- value_below ------------------------------------------------------------------

@pytest.mark.parametrize(("text", "farads"), [
    ("100nF", 1e-7), ("100n", 1e-7), ("0.1uF", 1e-7), ("0.1µF", 1e-7), ("4u7", 4.7e-6),
    ("10uF 50V", 1e-5), ("100nF/16V", 1e-7), ("220nF_X7R", 2.2e-7), ("C", None), ("", None)])
def test_capacitor_values_read_from_the_first_token(text, farads):
    for read in (decoupling.farads, intent_roles._farads):
        got = read(text)
        assert got == pytest.approx(farads) if farads else got is None


def test_mcu_good_design_with_values_passes_every_assertion():
    result = _mcu(MCU, MCU_VALUES)
    assert result["failed"] == []
    assert HF in result["passed"]


def test_mcu_dropping_the_vdd_100nf_but_keeping_the_bulk_caps_fails_only_the_hf_check():
    """C1 (100 nF on VDD) gone; C2 4.7 uF, C3 10 nF, C4 1 uF stay on +3V3. The
    count-any-value check still sees 3 capacitors for 2 pins + 1 bulk."""
    result = _mcu(_drop(MCU, "C1"), MCU_VALUES)
    assert {f["id"] for f in result["failed"]} == {HF}
    failed = next(f for f in result["failed"] if f["id"] == HF)
    assert failed["parts"] == 1                 # C3, the 10 nF


def test_an_unreadable_value_counts_as_a_decoupler_and_is_reported():
    values = {**MCU_VALUES, "C2": "see BOM"}
    result = _mcu(_drop(MCU, "C1"), values)
    assert result["failed"] == []
    hf = intent_roles.run_assertion(
        intent_roles.Netlist(_with_values(_drop(MCU, "C1"), values)),
        next(a for a in intent_roles.load_roles("goldens/mcu_blink_swd.roles.json", EVALS)
             if a["id"] == HF))
    assert hf["unread_values"] == ["C2"]


def test_value_below_is_a_key_the_lint_accepts():
    assert intent_roles.lint_roles([{"check": "tied", "pin": {"kind": "ic"}, "kinds": ["capacitor"],
                                     "value_below": 1e-6}]) == []


# --- rubrics ----------------------------------------------------------------------

def _rubric(sid: str) -> dict:
    scenario = json.loads((EVALS / "scenarios" / f"{sid}.json").read_text())
    assert grade.validate_scenario(scenario) == []
    return scenario["rubric"]


@pytest.mark.parametrize("sid", ["mcu_blink_swd", "connector_constrained"])
def test_a_prompt_that_asks_for_a_drc_clean_pcb_requires_a_routed_one(sid):
    assert _rubric(sid)["electrical"]["require_routed"] is True


@pytest.mark.parametrize("sid", ["mcu_blink_swd", "buck_5v_2a"])
def test_scenarios_that_ask_for_decoupling_gate_its_distance(sid):
    assert _rubric(sid)["decoupling"] == {"max_hf_distance_mm": 15.0, "hf_below_uf": 1.0}


# --- the decoupling layer on the planted-defect boards ---------------------------

def _planted_board(tmp_path: Path, sid: str, defect: str | None) -> Path:
    work = tmp_path / "project"
    shutil.copytree(planted_defects.fixture_project(sid), work)
    sch, pcb = planted_defects._project_files(work)
    if defect:
        planted_defects.DEFECTS[defect](sch, pcb, planted_defects.TARGETS[sid][defect],
                                        planted_defects.reroutes(sid).get(defect))
    return pcb


@pytest.mark.parametrize("sid", ["mcu_blink_swd", "buck_5v_2a"])
def test_decoupling_passes_the_clean_board_and_fails_the_moved_decoupler(sid, tmp_path):
    rubric = _rubric(sid)["decoupling"]
    clean = decoupling.grade_decoupling(_planted_board(tmp_path / "a", sid, None), rubric)
    assert clean["pass"], clean
    assert clean["worst_hf_mm"] < 5.0
    moved = decoupling.grade_decoupling(
        _planted_board(tmp_path / "b", sid, "decoupler_moved"), rubric)
    assert not moved["pass"]
    target = planted_defects.TARGETS[sid]["decoupler_moved"]["ref"]
    assert [c["cap"] for c in moved["far"]] == [target]
    assert moved["far"][0]["dist_mm"] > 20.0


def test_decoupling_does_not_judge_a_bulk_capacitor(tmp_path):
    """The same 30 mm move of a 1 uF capacitor is not a finding: bulk caps at
    the supply connector are ordinary practice."""
    pcb = _planted_board(tmp_path, "mcu_blink_swd", "decoupler_moved")
    pcb.write_text(pcb.read_text().replace('"Value" "100nF"', '"Value" "1uF"'))
    got = decoupling.grade_decoupling(pcb, _rubric("mcu_blink_swd")["decoupling"])
    assert got["pass"], got["far"]
    c1 = next(c for c in got["capacitors"] if c["cap"] == "C1")
    assert c1["dist_mm"] > 20.0 and c1["farads"] == pytest.approx(1e-6)


def test_decoupling_fails_a_board_it_cannot_read(tmp_path):
    bad = tmp_path / "x.kicad_pcb"
    bad.write_text("(kicad_pcb")
    got = decoupling.grade_decoupling(bad, {"max_hf_distance_mm": 15.0})
    assert got["pass"] is False and got["checked"] is False


# --- footprint parity -------------------------------------------------------------

@needs_cli
def test_parity_names_a_footprint_the_schematic_does_not(tmp_path):
    pcb = _planted_board(tmp_path, "mcu_blink_swd", "wrong_package")
    sch = next(pcb.parent.glob("*.kicad_sch"))
    got = board_parity.grade_parity(sch, pcb)
    assert got["pass"] is False
    assert got["counts"]["footprint_mismatch"] == 1
    assert got["footprint_mismatch"][0]["ref"] == "C2"
    assert {k for k, n in got["counts"].items() if n} == {"footprint_mismatch"}


@needs_cli
def test_parity_counts_a_library_nickname_difference_without_failing(tmp_path):
    pcb = _planted_board(tmp_path, "mcu_blink_swd", None)
    sch = next(pcb.parent.glob("*.kicad_sch"))
    text = pcb.read_text()
    lib_id = text.split('\n\t(footprint "', 2)[1].split('"', 1)[0]
    renamed = "ProjectLocal:" + lib_id.rsplit(":", 1)[-1]
    pcb.write_text(text.replace(f'(footprint "{lib_id}"', f'(footprint "{renamed}"', 1))
    got = board_parity.grade_parity(sch, pcb)
    assert got["pass"] is True, got["counts"]
    assert [r["board"] for r in got["footprint_library_differs"]] == [renamed]
    assert got["footprint_mismatch"] == []
