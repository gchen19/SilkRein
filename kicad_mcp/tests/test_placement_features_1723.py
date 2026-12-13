"""SR-1723: route-free placement features, the labelled-row log, and the ranker
evaluation's arithmetic. The measured result lives in
``design/router_bench/2026-09-27-1723-ranker.md``; this pins the instruments."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.placement_features import (
    FEATURE_NAMES,
    append_row,
    board_sha,
    placement_features,
)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import ranker_1723 as R  # noqa: E402

BOARD = HERE / "datasets/hand_authored_references/tlv70033/good_placement.kicad_pcb"


def test_every_feature_is_present_numeric_and_deterministic():
    f = placement_features(BOARD)
    assert set(FEATURE_NAMES) <= set(f)
    for n in FEATURE_NAMES:
        assert f[n] is None or isinstance(f[n], (int, float)), n
    assert f["n_pads"] > 0 and f["n_nets"] > 0 and f["hpwl_mm"] > 0
    assert 0.0 <= f["gap_min_mm"] <= f["gap_p10_mm"] <= f["gap_mean_mm"] + 1e-9
    g = placement_features(BOARD)
    assert {k: v for k, v in f.items() if k != "_secs"} == \
           {k: v for k, v in g.items() if k != "_secs"}


def test_append_row_is_self_describing_and_appends(tmp_path):
    log = tmp_path / "rows.jsonl"
    r1 = append_row(log, board="tlv70033", pcb=BOARD, outcome={"unconnected": 3, "floor": 3},
                    engine="freerouting-2.2.4", slate="tlv70033:test", member={"grid_mm": 0.5})
    append_row(log, board="tlv70033", pcb=BOARD, outcome={"unconnected": 1, "floor": 1},
               engine="freerouting-2.2.4", slate="tlv70033:test", features={"hpwl_mm": 1.0})
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(rows) == 2
    assert rows[0]["sha"] == board_sha(BOARD) == r1["sha"]
    assert rows[0]["features"]["hpwl_mm"] == r1["features"]["hpwl_mm"]
    assert rows[0]["member"] == {"grid_mm": 0.5} and rows[1]["features"] == {"hpwl_mm": 1.0}


@pytest.mark.parametrize("x,y,tau", [
    ([1, 2, 3], [1, 2, 3], 1.0),
    ([1, 2, 3], [3, 2, 1], -1.0),
    ([1, 1, 2], [1, 2, 3], 2 / math.sqrt(2 * 3)),      # a tie in x: tau-b, not tau-a
])
def test_kendall_tau_b(x, y, tau):
    assert R.kendall_tau_b(x, y) == pytest.approx(tau)


def test_random_hit_at_m_is_the_exact_hypergeometric_expectation():
    y = [3, 3, 5, 6, 7, 8]                              # two optimal of six
    got = R.random_expectation(y, ms=(1, 2, 5))
    assert got["hit@1"] == pytest.approx(2 / 6)
    assert got["hit@2"] == pytest.approx(1 - math.comb(4, 2) / math.comb(6, 2))
    assert got["hit@5"] == 1.0                          # only 4 non-optimal exist
    assert got["regret"] == pytest.approx(sum(y) / 6 - 3)


def test_metrics_rank_lower_prediction_as_better():
    y = [5, 3, 9]
    m = R.metrics([2.0, 1.0, 3.0], y, ms=(1,))
    assert m["hit@1"] == 1.0 and m["regret"] == 0.0 and m["tau"] == pytest.approx(1.0)
    m = R.metrics([1.0, 3.0, 2.0], y, ms=(1,))
    assert m["hit@1"] == 0.0 and m["regret"] == 2.0
