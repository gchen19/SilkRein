"""SR-3386 — the planted-defect cells SR-3271 left open, and the require_routed audit.

* ``recipe_companions`` (``evals/recipe_companions.py``): where the chosen IC
  has a bundled layout recipe, every net the recipe decouples carries at least
  as many capacitors to ground as the recipe lists ``decouple`` + ``bulk``
  companions on it. No recipe, no judgement.
* the ``ne555_pwm_tht`` decoupler_moved plant moves C3 away from its pin (it
  used to move it nearer).
* every scenario whose prompt says "the PCB must pass DRC with zero violations"
  grades with ``require_routed``.

The planted-defect ledger (``test_evals_planted_defects_3258.py``) records the
cells; this file proves each piece both ways on its own. None of it needs
kicad-cli: the board is read as text.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EVALS = REPO_ROOT / "evals"
sys.path.insert(0, str(EVALS))

import decoupling  # noqa: E402 — evals/ is not a package; imported off sys.path
import planted_defects  # noqa: E402 — same
import recipe_companions  # noqa: E402 — same

DRC_SENTENCE = "the PCB must pass DRC with zero violations"


def _project(tmp_path: Path, sid: str) -> tuple[Path, Path]:
    work = tmp_path / sid
    shutil.copytree(planted_defects.fixture_project(sid), work)
    return planted_defects._project_files(work)


def _scenarios() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((EVALS / "scenarios").glob("*.json"))]


# --- recipe_companions ------------------------------------------------------------

def test_the_clean_buck_board_has_every_decoupler_its_recipe_lists(tmp_path):
    _sch, pcb = _project(tmp_path, "buck_5v_2a")
    got = recipe_companions.grade_companions(pcb)
    assert got["pass"] and got["checked"], got
    rows = {row["net"]: row for row in got["rows"]}
    assert set(rows) == {"VIN", "VCC"}
    assert all(row["recipe"].startswith("LMR33630") for row in rows.values())
    assert (rows["VIN"]["want"], rows["VIN"]["got"]) == (2, 2)   # 220 nF + bulk
    assert (rows["VCC"]["want"], rows["VCC"]["got"]) == (1, 1)


def test_the_deleted_220nf_leaves_vin_one_cap_short(tmp_path):
    sch, pcb = _project(tmp_path, "buck_5v_2a")
    planted_defects.decoupler_deleted(
        sch, pcb, planted_defects.TARGETS["buck_5v_2a"]["decoupler_deleted"],
        planted_defects.reroutes("buck_5v_2a").get("decoupler_deleted"))
    got = recipe_companions.grade_companions(pcb)
    assert not got["pass"]
    assert [(r["ic"], r["net"], r["got"], r["want"]) for r in got["short"]] == [
        ("U1", "VIN", 1, 2)]


def test_an_ic_with_no_recipe_is_not_judged(tmp_path):
    """The CH340C and the AP2112K have no recipe: the decoupler SR-3258 deletes
    on connector_constrained is invisible to this layer by design."""
    sch, pcb = _project(tmp_path, "connector_constrained")
    planted_defects.decoupler_deleted(
        sch, pcb, planted_defects.TARGETS["connector_constrained"]["decoupler_deleted"],
        planted_defects.reroutes("connector_constrained").get("decoupler_deleted"))
    got = recipe_companions.grade_companions(pcb)
    assert got == {"pass": True, "checked": True, "nets_checked": 0, "short": [],
                   "rows": [], "skipped": []}


def test_a_package_that_does_not_fit_the_pin_map_is_skipped_not_failed(tmp_path):
    """Put U1's pad 1 (PGND in the HSOIC pin map) on a signal net, as another
    package's pinout would: the recipe no longer describes this part."""
    _sch, pcb = _project(tmp_path, "buck_5v_2a")

    def resignal(block: str) -> str:
        return re.sub(r'(\(pad "1" [\s\S]*?\(net )"[^"]*"', r'\1"FB"', block, count=1)

    planted_defects._on_footprint(pcb, "U1", resignal)
    got = recipe_companions.grade_companions(pcb)
    assert got["pass"] and got["nets_checked"] == 0
    assert [s["ic"] for s in got["skipped"]] == ["U1"]
    assert "not ground" in got["skipped"][0]["reason"]


def test_an_unreadable_board_fails_unchecked(tmp_path):
    pcb = tmp_path / "broken.kicad_pcb"
    pcb.write_text("(kicad_pcb (version")
    got = recipe_companions.grade_companions(pcb)
    assert got["pass"] is False and got["checked"] is False


def test_only_the_buck_scenario_asks_for_the_recipe_companions():
    """Opt-in where the prompt asks for the datasheet's companion parts."""
    asks = sorted(s["id"] for s in _scenarios() if s["rubric"].get("recipe_companions"))
    assert asks == ["buck_5v_2a"]
    buck = next(s for s in _scenarios() if s["id"] == "buck_5v_2a")
    assert "design around its datasheet: input and output capacitors" in buck["prompt"]


# --- the ne555 plant ----------------------------------------------------------------

def test_the_ne555_decoupler_plant_moves_c3_away_from_its_pin(tmp_path):
    sch, pcb = _project(tmp_path, "ne555_pwm_tht")

    def c3() -> dict:
        return next(c for c in decoupling.measure(pcb)["capacitors"] if c["cap"] == "C3")

    clean = c3()
    planted_defects.decoupler_moved(
        sch, pcb, planted_defects.TARGETS["ne555_pwm_tht"]["decoupler_moved"],
        planted_defects.reroutes("ne555_pwm_tht")["decoupler_moved"])
    moved = c3()
    assert clean["dist_mm"] == pytest.approx(18.62, abs=0.05)
    assert moved["dist_mm"] == pytest.approx(28.68, abs=0.05)
    assert moved["dist_mm"] > clean["dist_mm"] + 10


# --- require_routed ------------------------------------------------------------------

@pytest.mark.parametrize("scenario", _scenarios(), ids=lambda s: s["id"])
def test_a_prompt_that_asks_for_a_drc_clean_pcb_requires_a_routed_one(scenario):
    """KiCad's DRC reports an unconnected item at severity error, so a board
    with an open net does not pass "DRC with zero violations"."""
    text = json.dumps(scenario.get("prompt") or scenario.get("turns"))
    if DRC_SENTENCE not in text:
        pytest.skip("the prompt does not ask for a DRC-clean PCB")
    assert scenario["rubric"]["electrical"]["require_routed"] is True
