"""SR-1522 — the placer must be DETERMINISTIC, and a small land change must not be free.

This is the control the sensitivity survey rests on. SR-1522 reports that growing
one footprint's courtyard by 0.6 x 0.6 mm reshuffles the whole tps546c23 board.
That claim is only meaningful if two placements of the SAME spec agree: if the
placer wandered on its own, the survey would be measuring its mood rather than
the footprint change.

Measured 2026-09-07 with ``scripts/placement_sensitivity.py``: the null control
is **0.000 mm** on every board tried, and the perturbation moves a part >2 mm on
6 of 8 boards whose largest catalogued land is a real IC (median max displacement
18.63 mm; tps65263 reshuffles harder than tps546c23 does). So the fragility is a
property of the placement search, not of one fixture — see
``design/placement_sensitivity_1522_2026-09-07.md``.

Kept cheap on purpose: these boards place in well under a second each, so the
determinism half runs per-PR. The corpus survey lives in the script, not here.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_SCRIPT = _REPO / "scripts" / "placement_sensitivity.py"
_CORPUS = _REPO / "tests/datasets/hand_authored_references"


def _load():
    spec = importlib.util.spec_from_file_location("placement_sensitivity", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["placement_sensitivity"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ps():
    return _load()


# Small boards — the point is the invariant, not coverage.
_SMALL = ["lm2662", "lt3045", "ams1117"]


@pytest.mark.parametrize("board", _SMALL)
def test_placement_is_deterministic(ps, tmp_path, board):
    """Same spec, same land, twice -> identical part positions.

    If this ever goes red, every placement gate on this corpus becomes flaky and
    the SR-1522 survey's numbers stop meaning anything — fix this before reading
    any displacement figure.
    """
    spec = _CORPUS / board / "spec.json"
    if not spec.exists():
        pytest.skip(f"{board}: no spec.json")
    res = ps.null_control(board, spec, tmp_path)
    assert res["parts"] > 0, f"{board}: placed no parts — vacuous control"
    assert res["max"] == 0.0, f"{board}: placer is NONDETERMINISTIC ({res})"


def test_perturbation_actually_grows_the_land(ps):
    """``perturb_pads`` must move side pads outward and leave a centred pad alone.

    A perturbation that silently did nothing would make the whole survey report
    "no sensitivity" — the same vacuous-green failure mode as a control that
    never fires.
    """
    pads = [("1", (-2.0, -1.0), (0.6, 0.25)),   # left side  -> x more negative
            ("2", (2.0, -1.0), (0.6, 0.25)),    # right side -> x more positive
            ("3", (0.5, 3.0), (0.25, 0.6)),     # bottom     -> y outward
            ("EP", (0.0, 0.0), (3.0, 3.0))]     # centred    -> unmoved
    got = {n: xy for n, xy, _wh in ps.perturb_pads(pads)}
    assert got["1"] == (-2.3, -1.0)
    assert got["2"] == (2.3, -1.0)
    assert got["3"] == (0.5, 3.3)
    assert got["EP"] == (0.0, 0.0)


def test_a_real_land_change_moves_at_least_one_part(ps, tmp_path):
    """The survey's positive control: growing SOIC-8 by 0.6 mm is not a no-op.

    lm2662 is the calmest board in the corpus and still moves its three caps
    0.50 mm. If even this reports 0.0 the harness has stopped perturbing.
    """
    spec = _CORPUS / "lm2662" / "spec.json"
    if not spec.exists():
        pytest.skip("lm2662: no spec.json")
    res = ps.study("lm2662", spec, tmp_path)
    assert res.get("fp") == "SOIC-8", res
    assert res["max"] > 0.0, f"perturbation was a no-op: {json.dumps(res)}"
