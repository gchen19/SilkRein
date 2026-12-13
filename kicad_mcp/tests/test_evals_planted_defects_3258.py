"""What a scenario-grader pass is worth: planted-defect sensitivity (SR-3258).

For four scenarios with different rubric shapes, start from a committed clean
project the grader passes (``evals/fixtures/planted_defects/``), plant ONE
defect by editing the emitted files, grade it with ``evals/grade.py`` under the
scenario's own rubric, and compare the layers that went red with ``LEDGER``.

No model call, no build and no router: each cell is one ``grade_run`` (kicad-cli
ERC + DRC and the legibility detectors), a few seconds.

``LEDGER`` is the measured truth and has to stay true in both directions:

* a defect the ledger says is caught must turn the same layers red;
* a defect the ledger lists as an expected miss must still pass — once the
  issue it names lands and the grader sees it, this test fails until the entry
  is moved to the layers that now catch it.

The table in ``evals/README.md`` is rendered from this ledger and checked here.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "evals"))

import planted_defects  # noqa: E402 — evals/ is not a package; imported off sys.path

pytestmark = pytest.mark.skipif(
    shutil.which("kicad-cli") is None,
    reason="the grader's ERC/DRC layers need kicad-cli")

L1 = ("L1_electrical",)
PARITY = ("parity",)
ROLES_PARITY = ("L2_roles", "parity")
L1_ROLES_PARITY = ("L1_electrical", "L2_roles", "parity")
DECOUPLING = ("decoupling",)
# A miss left open on purpose (SR-3386): the prompt asks for no decoupling, and
# SR-3271's rule is that a decoupling gate is declared only where the prompt asks
# for it. connector_constrained's CH340C also has no datasheet recipe for
# recipe_companions to read, and a 555 board built to its prompt may put the
# 100 nF anywhere (the clean fixture has it 18.6 mm from U1.8, the committed
# fab_release/repair_drc board 24.7 mm).
NOT_ASKED = "not asked"

# scenario -> defect -> the layers that go red, or the issue that will catch it.
# Measured 2026-12-09, after SR-3386 (recipe_companions on buck_5v_2a, the ne555
# decoupler_moved plant re-aimed away from U1.8): 29 of 32 caught (28 of 32 on
# 2026-12-08 after SR-3271, 19 of 32 on 2026-12-07 after SR-3256, 11 of 32 on
# 2026-12-06 before it). A verdict is the layers that go red, the issue that
# will catch it (an int), or why the miss is left open (a str).
LEDGER: dict[str, dict[str, tuple[str, ...] | int | str]] = {
    # golden netlist (L2) + require_routed + tht
    "ne555_pwm_tht": {
        "sch_nets_swapped": ("L2_intent", "parity"),
        "decoupler_deleted": ("L2_intent",),
        "decoupler_moved": NOT_ASKED,         # C3 28.7 mm from U1.8 (18.6 clean)
        "track_removed": L1,                  # require_routed: 1 unconnected
        "board_net_renamed": PARITY,
        "part_overlapped": L1,                # DRC shorting_items, courtyards_overlap
        "wrong_package": PARITY,              # footprint_mismatch
        "power_pin_open": ("L1_electrical", "L2_intent", "parity"),  # ERC pin_not_connected
    },
    # require_routed + roles + decoupling + legibility + envelope
    "mcu_blink_swd": {
        "sch_nets_swapped": ROLES_PARITY,     # SWDIO/SWCLK crossed at the header
        "decoupler_deleted": ("L2_roles",),   # VDD has no sub-1 uF cap of its own
        "decoupler_moved": DECOUPLING,        # C1 100 nF 24.7 mm from +3V3's pins
        "track_removed": L1,                  # require_routed (SR-3271)
        "board_net_renamed": PARITY,
        "part_overlapped": L1,
        "wrong_package": PARITY,
        "power_pin_open": L1_ROLES_PARITY,
    },
    # require_routed + si (ampacity, via ampacity, pdn) + decoupling + recipe_companions
    # + 4-layer envelope
    "buck_5v_2a": {
        "sch_nets_swapped": ROLES_PARITY,     # EN and FB crossed at the regulator
        "decoupler_deleted": ("recipe_companions",),  # LMR33630 VIN: 1 of 2 caps
        "decoupler_moved": DECOUPLING,        # C2 220 nF 27.6 mm from VIN's pins
        "track_removed": L1,
        "board_net_renamed": PARITY,
        "part_overlapped": L1,
        "wrong_package": PARITY,
        "power_pin_open": L1_ROLES_PARITY,
    },
    # require_routed + connector-edge constraints + self-report
    "connector_constrained": {
        "sch_nets_swapped": PARITY,           # UART TX/RX crossed at the header
        "decoupler_deleted": NOT_ASKED,       # and no CH340C recipe
        "decoupler_moved": NOT_ASKED,         # C3 lands 15.2 mm away
        "track_removed": L1,                  # require_routed (SR-3271)
        "board_net_renamed": PARITY,
        "part_overlapped": L1,
        "wrong_package": PARITY,
        "power_pin_open": L1_ROLES_PARITY,
    },
}

CELLS = [(scenario_id, defect) for scenario_id in planted_defects.TARGETS
         for defect in planted_defects.DEFECTS]


def test_ledger_covers_every_cell():
    assert set(LEDGER) == set(planted_defects.TARGETS)
    for scenario_id, row in LEDGER.items():
        assert set(row) == set(planted_defects.DEFECTS), scenario_id
        assert set(planted_defects.TARGETS[scenario_id]) == set(row), scenario_id


@pytest.mark.parametrize("scenario_id", sorted(planted_defects.TARGETS))
def test_clean_project_passes(scenario_id: str, tmp_path: Path):
    """The baseline of every row: with nothing planted the scorecard is green,
    so a red in a planted cell is the plant's doing."""
    card = planted_defects.grade_project(
        scenario_id, planted_defects.fixture_project(scenario_id), tmp_path / "run")
    assert card["pass"], planted_defects.evidence(card)
    # Every layer the rubric declares was graded, none skipped.
    rubric = planted_defects.scenario(scenario_id)["rubric"]
    for key, layer in (("intent", "L2_intent"), ("legibility", "L4_legibility"),
                       ("constraints", "L5_constraints"), ("si", "si"),
                       ("tht", "tht"), ("self_report", "self_report"),
                       ("decoupling", "decoupling"),
                       ("recipe_companions", "recipe_companions")):
        assert (layer in card["layers"]) == bool(rubric.get(key)), layer


@pytest.mark.parametrize(("scenario_id", "defect"), CELLS)
def test_planted_defect_matches_the_ledger(scenario_id: str, defect: str,
                                           tmp_path: Path):
    card = planted_defects.grade_cell(scenario_id, defect, tmp_path / "run")
    red = tuple(planted_defects.red_layers(card))
    expected = LEDGER[scenario_id][defect]
    why = planted_defects.evidence(card)
    if isinstance(expected, (int, str)):
        assert not red, (
            f"{scenario_id}/{defect} was an expected miss ({expected}) and is "
            f"now caught by {red} ({why}): record those layers in LEDGER and "
            "re-render the README table")
    else:
        assert red, (
            f"{scenario_id}/{defect} used to turn {expected} red and now passes "
            "every layer: the grader lost sight of this defect")
        assert red == expected, why


def test_a_plant_that_finds_nothing_to_change_is_an_error(tmp_path: Path):
    """A plant must never pass by silently doing nothing."""
    scenario_id = min(planted_defects.TARGETS)
    work = tmp_path / "project"
    shutil.copytree(planted_defects.fixture_project(scenario_id), work)
    sch, pcb = planted_defects._project_files(work)
    with pytest.raises(planted_defects.PlantError):
        planted_defects.track_removed(sch, pcb, {"net": "NO_SUCH_NET"})
    with pytest.raises(planted_defects.PlantError):
        planted_defects.decoupler_moved(sch, pcb, {"ref": "C999", "by_mm": [1, 1]})


def test_readme_table_is_the_ledger():
    readme = (REPO_ROOT / "evals" / "README.md").read_text()
    assert planted_defects.sensitivity_table(LEDGER) in readme, (
        "evals/README.md's sensitivity table is out of date; paste the output of "
        "planted_defects.sensitivity_table(LEDGER)")
