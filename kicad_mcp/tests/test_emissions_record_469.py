"""The emissions design note (#469): its ripple numbers are the ones its script gives."""
import importlib.util
import re
from pathlib import Path

import pytest

DESIGN = Path(__file__).resolve().parents[2] / "design"
NOTE = (DESIGN / "emissions_estimate_469.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def calc():
    spec = importlib.util.spec_from_file_location(
        "emissions_calc_469", DESIGN / "emissions_estimate_469" / "calc.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_null_does_not_hide_a_harmonic(calc):
    """2:1 buck: harmonic 2 is zero at D = 0.5 and 10 dB over class B average 0.02 later."""
    case = {"i": 2.0, "fs": 500e3, "c": 20e-6, "n": 2}
    assert calc.ripple(**case, duty=0.5) < 1e-12
    assert calc.dbu(calc.ripple(**case, duty=0.51)) == pytest.approx(50.05, abs=0.01)
    assert calc.dbu(calc.ripple(**case, duty=0.52)) == pytest.approx(56.05, abs=0.01)
    assert calc.dbu(calc.ripple(**case, duty=0.5, span=calc.DUTY_SPAN)) > 56


def test_the_error_table_leaves_no_harmonic_out(calc):
    """Every harmonic to 12 of the second board has a cell, and every cell is the script's."""
    head = next(x for x in NOTE.splitlines() if x.startswith("| harmonic | 1 |"))
    assert [int(x) for x in re.findall(r"\d+", head)] == list(range(1, 13))
    for name, board in calc.DM_BOARDS.items():
        row = next(x for x in NOTE.splitlines() if x.startswith(f"| {name}, "))
        cells = [c.strip() for c in row.strip("|").split("|")][1:]
        duty = board["vout"] / board["vin"]
        for n, cell in enumerate(cells, start=1):
            level = calc.dbu(calc.ripple(board["i"], board["fs"], board["c"], duty, n))
            if n in board["read"]:
                assert cell == f"{level - board['read'][n]:+.1f}", (name, n)
            elif n in board.get("floor", {}):
                assert cell == f"over +{level - board['floor'][n]:.0f}", (name, n)
            else:
                assert name == "LMZ23605" and n > 7 and cell == "", (name, n)


def test_the_error_figure_names_its_one_duty_cycle(calc):
    duties = {round(b["vout"] / b["vin"], 2) for b in calc.DM_BOARDS.values()}
    assert duties == {0.11}
    limits = (DESIGN.parent / "LIMITATIONS.md").read_text(encoding="utf-8")
    claims = [p for p in re.split(r"\n\n|\n(?=\| |- )", NOTE + "\n\n" + limits)
              if "-4 to +6 dB" in p]
    assert len(claims) >= 3
    for claim in claims:
        assert "0.11" in claim, claim
