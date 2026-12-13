"""SR-1720 — the pure parts of ``scripts/ensemble_ab.py``: the nuisance ensemble and
the paired report. The routing half is measured, not unit-tested (see
``design/router_bench/2026-09-23-1720-ensemble.md``)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import ensemble_ab as E  # noqa: E402


def test_member_zero_is_the_default_config():
    from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
    m0 = E.members(8)[0]
    cfg = BoardPlacerConfig()
    assert m0 == {k: getattr(cfg, k) for k in E.NUISANCE}


def test_members_are_distinct_seeded_and_in_range():
    ms = E.members(8)
    assert len({tuple(sorted(m.items())) for m in ms}) == 8
    assert ms == E.members(8)                       # seeded: reproducible
    assert ms != E.members(8, seed=1)
    for m in ms:
        for knob, (base, grid) in E.NUISANCE.items():
            assert round(m[knob] - base, 6) in {round(g, 6) for g in grid}


def test_sign_test_is_two_sided_and_drops_ties():
    assert E._sign_test_p(0, 0) == 1.0
    assert E._sign_test_p(4, 4) == 1.0
    assert abs(E._sign_test_p(6, 0) - 2 / 64) < 1e-12   # adp5052's FR row: p = 0.031
    assert E._sign_test_p(0, 6) == E._sign_test_p(6, 0)


def _row(board, member, arm, floor, sha):
    return {"board": board, "member": member, "arm": arm, "lever": "pack_order",
            "engine": "fr", "pre_sha": sha, "net_new_floor": floor}


def test_report_pairs_by_member_and_flags_an_unmoved_knob(tmp_path, capsys):
    rows = [_row("b", 0, "height", 8, "a0"), _row("b", 0, "power_flow", 9, "a0"),
            _row("b", 1, "height", 5, "a1"), _row("b", 1, "power_flow", 3, "b1")]
    p = tmp_path / "rows.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert E.report(type("A", (), {"paths": [str(p)], "metric": "net_new_floor"})) == 0
    out = capsys.readouterr().out
    line = next(ln for ln in out.splitlines() if ln.startswith("| b |"))
    assert "| 1/2 |" in line               # member 0's arms share a sha: knob did not move it
    assert "[1, -2]" in line               # paired deltas, member order
    assert "| 3 / 6 |" in line             # nuisance spread per arm
