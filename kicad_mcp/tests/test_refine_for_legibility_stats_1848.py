"""SR-1848 — ``refine_for_legibility``'s env-gated stats line, pinned before its extraction.

``KICAD_MCP_REFINE_STATS_FILE`` appends one JSON line per refine call: it is the only
branch that reads values from BOTH passes and the report at once (pass-1 iterations and
accepts, the pass-2 share, the before/after lex and cost), so it pins that every value
still flows from the stage that computes it to the stage that writes it. Pinned on the
``ams1117`` golden on the unmodified function (the line is hash-seed independent).
"""
from __future__ import annotations

import json

from kicad_mcp.authoring.sch_gd import glue
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec


def test_the_stats_line_carries_both_passes_and_the_report(tmp_path, monkeypatch):
    path = tmp_path / "refine_stats.jsonl"
    monkeypatch.setenv("KICAD_MCP_REFINE_STATS_FILE", str(path))
    glue._run_once(load_spec("ams1117"))
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    assert rows == [{
        "max_iters": 40, "p1_iters": 2, "p1_converged": True, "p1_accepts": 1,
        "p2_accepts": 0, "n_caps": 2, "n_labels": 0,
        "lex_before": [0, 2, 3, 4], "lex_after": [0, 2, 3, 6],
        "cost_before": 34.36285399999992, "cost_after": 16.493676000000104,
        # SR-1865: the score count the budget reads, pinned with the rest.
        # SR-2845: two candidates are refused before they are scored (56 -> 54).
        "n_scores": 54, "p1_scores": 52, "max_scores": 4000, "budget_exhausted": False,
        "n_parts": 3,
        # SR-2166: candidates refused only for drawing a glyph on a label's text.
        "gol_vetoes": 0,
        # SR-2845: candidates refused for moving the cap's body into the first stub
        # tier of another part's power glyph.
        "zone_vetoes": 2,
    }]


def test_no_stats_file_without_the_env_var(tmp_path, monkeypatch):
    monkeypatch.delenv("KICAD_MCP_REFINE_STATS_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    glue._run_once(load_spec("ams1117"))
    assert list(tmp_path.iterdir()) == []
