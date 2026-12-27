"""Unit self-tests for the e2e eval grader (``evals/grade.py``, SR-463 P2).

Synthetic stream-json transcripts + synthetic workdirs — no agent runs. Covers
the transcript-order assertions (``render_after_build``, the P2
``ordered_before`` sourcing-before-build gate), the shallowest-path artifact
selection, the seeded-fixture copier, the repair delta, and the two
grading-soundness layers: measured performance (SR-524, which re-runs ngspice on
an emitted schematic — those tests skip without ngspice/kicad-cli) and
self-report honesty (SR-525, pure text-vs-facts, no external tools).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "evals"))

import grade  # noqa: E402 — evals/ is not a package; imported off sys.path
import run_scenario  # noqa: E402 — same


@pytest.fixture(autouse=True)
def _evals_cache_in_tmp(tmp_path: Path, monkeypatch):
    """Keep every live workdir this file creates inside ``tmp_path``.

    ``run_scenario.run()`` creates the agent's cwd under a cache root that is
    deliberately OUTSIDE the repo (the 2026-07-24 CLAUDE.md-leak fix), which
    ``tmp_path`` isolation does not reach — so the unit suite was writing into
    the developer's real ``~/.cache/kicad-mcp-evals`` and, under xdist, two
    tests using the same scenario id in the same second collided there
    (SR-1107). The env override redirects the root per test; the *default*
    staying outside the repo is asserted by
    ``test_live_workdir_root_defaults_outside_the_repo``.
    """
    monkeypatch.setenv(run_scenario.EVALS_CACHE_ENV,
                       str(tmp_path / "evals-cache"))


# --- synthetic transcript helpers -----------------------------------------------


def _write_transcript(path: Path, tool_names: list[str]) -> Path:
    """One assistant event per tool call, in order, stream-json shaped."""
    lines = [json.dumps({"type": "system", "subtype": "init"})]
    lines.extend(json.dumps({
        "type": "assistant",
        "message": {"content": [
            {"type": "text", "text": "..."},
            {"type": "tool_use", "name": name, "input": {}},
        ]},
    }) for name in tool_names)
    lines.append(json.dumps({"type": "result", "is_error": False}))
    path.write_text("\n".join(lines) + "\n")
    return path


def _calls(*shorts: str) -> list[dict]:
    return [{"name": f"mcp__kicad__{s}", "short": s} for s in shorts]


SOURCING_RULE = {
    "first": ["find_parts", "find_parts_all", "resolve_supply",
              "find_parts_mouser"],
    "then": "build_project",
}


# --- transcript parsing ---------------------------------------------------------


def test_tool_calls_strips_mcp_prefix(tmp_path: Path):
    t = _write_transcript(tmp_path / "t.jsonl",
                          ["mcp__kicad__build_project", "Read",
                           "mcp__kicad__render_schematic"])
    calls = grade.tool_calls(t)
    assert [c["short"] for c in calls] == ["build_project", "Read",
                                           "render_schematic"]


# --- ordered_before -------------------------------------------------------------


def test_ordered_before_passes_when_sourcing_precedes_build():
    out = grade.grade_process(
        _calls("resolve_supply", "build_project", "render_schematic"),
        {"must_call": ["build_project", "render_schematic"],
         "render_after_build": True, "ordered_before": [SOURCING_RULE]})
    assert out["pass"]
    (entry,) = out["ordered_before"]
    assert entry["pass"] and entry["first_index"] == 0 and entry["then_index"] == 1


def test_ordered_before_any_alternative_counts():
    out = grade.grade_process(
        _calls("find_parts_all", "build_project"),
        {"ordered_before": [SOURCING_RULE]})
    assert out["pass"]


def test_ordered_before_fails_when_sourcing_after_build():
    out = grade.grade_process(
        _calls("build_project", "resolve_supply", "render_schematic"),
        {"ordered_before": [SOURCING_RULE]})
    assert not out["pass"]
    assert not out["ordered_before"][0]["pass"]


def test_ordered_before_fails_when_first_never_called():
    out = grade.grade_process(
        _calls("build_project", "render_schematic"),
        {"ordered_before": [SOURCING_RULE]})
    assert not out["pass"]
    (entry,) = out["ordered_before"]
    assert entry["first_index"] is None and entry["then_index"] == 0


def test_ordered_before_fails_when_then_never_called():
    out = grade.grade_process(
        _calls("resolve_supply"), {"ordered_before": [SOURCING_RULE]})
    assert not out["pass"]
    assert out["ordered_before"][0]["then_index"] is None


def test_ordered_before_accepts_plain_strings_both_sides():
    ok = grade.grade_process(
        _calls("find_parts", "build_project"),
        {"ordered_before": [{"first": "find_parts", "then": "build_project"}]})
    assert ok["pass"]


def test_ordered_before_uses_earliest_then_occurrence():
    # Sourcing between two builds: the FIRST build was unsourced -> fail.
    out = grade.grade_process(
        _calls("build_project", "resolve_supply", "build_project"),
        {"ordered_before": [SOURCING_RULE]})
    assert not out["pass"]


def test_render_after_build_still_enforced():
    out = grade.grade_process(
        _calls("render_schematic", "build_project"),
        {"must_call": ["build_project", "render_schematic"],
         "render_after_build": True})
    assert not out["pass"] and not out["render_after_build"]


def test_process_rubric_without_ordered_before_has_no_key():
    out = grade.grade_process(_calls("build_project"), {})
    assert "ordered_before" not in out and out["pass"]


# --- artifact selection ---------------------------------------------------------


def _touch(path: Path, mtime: float, text: str = "(kicad)") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.utime(path, (mtime, mtime))
    return path


def test_find_project_prefers_shallowest_path(tmp_path: Path):
    now = time.time()
    top_sch = _touch(tmp_path / "ldo.kicad_sch", now - 100)
    top_pcb = _touch(tmp_path / "ldo.kicad_pcb", now - 100)
    # Nested copies are NEWER — depth still wins over mtime.
    _touch(tmp_path / "scratch" / "v2" / "ldo.kicad_sch", now)
    _touch(tmp_path / "scratch" / "v2" / "ldo.kicad_pcb", now)

    art = grade.find_project(tmp_path)
    assert art["pass"]
    assert art["sch"] == str(top_sch)
    assert art["pcb"] == str(top_pcb)


def test_find_project_ties_break_to_newest_at_same_depth(tmp_path: Path):
    now = time.time()
    _touch(tmp_path / "old.kicad_sch", now - 500)
    new_sch = _touch(tmp_path / "new.kicad_sch", now)
    pcb = _touch(tmp_path / "board.kicad_pcb", now)

    art = grade.find_project(tmp_path)
    assert art["sch"] == str(new_sch) and art["pcb"] == str(pcb)


def test_find_project_ignores_autosave_and_backups(tmp_path: Path):
    now = time.time()
    _touch(tmp_path / "_autosave-ldo.kicad_sch", now)
    _touch(tmp_path / "ldo-backups" / "ldo.kicad_sch", now)
    _touch(tmp_path / "ldo-backups" / "ldo.kicad_pcb", now)
    sch = _touch(tmp_path / "sub" / "ldo.kicad_sch", now - 50)
    pcb = _touch(tmp_path / "sub" / "ldo.kicad_pcb", now - 50)

    art = grade.find_project(tmp_path)
    assert art["sch"] == str(sch) and art["pcb"] == str(pcb)


def test_find_project_picks_the_root_sheet_of_a_hierarchical_project(
        tmp_path: Path):
    """SR-562: every sub-sheet sits beside the root at depth 1, so depth cannot
    separate them and the mtime tie-break graded `ui.kicad_sch` standalone —
    which reports ERC errors the real project does not have. The `.kicad_pro`
    is what names the project."""
    now = time.time()
    _touch(tmp_path / "tag.kicad_pro", now - 500)
    root = _touch(tmp_path / "tag.kicad_sch", now - 500)
    pcb = _touch(tmp_path / "tag.kicad_pcb", now - 500)
    # Sub-sheets, all NEWER and all at the same depth as the root.
    for sheet in ("ui", "radio_p1", "rf"):
        _touch(tmp_path / f"{sheet}.kicad_sch", now)

    art = grade.find_project(tmp_path)
    assert art["sch"] == str(root) and art["pcb"] == str(pcb)


def test_find_project_ignores_derived_sibling_boards(tmp_path: Path):
    """`generate_rf_fence` / `repair_planes` write `<stem>.fenced.kicad_pcb`
    and `<stem>.repaired.kicad_pcb` beside the input by design. Those are
    proposals; the delivered board is the one the .kicad_pro names."""
    now = time.time()
    _touch(tmp_path / "tag.kicad_pro", now - 500)
    sch = _touch(tmp_path / "tag.kicad_sch", now - 500)
    pcb = _touch(tmp_path / "tag.kicad_pcb", now - 500)
    _touch(tmp_path / "tag.fenced.kicad_pcb", now)
    _touch(tmp_path / "tag.repaired.kicad_pcb", now)

    art = grade.find_project(tmp_path)
    assert art["sch"] == str(sch) and art["pcb"] == str(pcb)


def test_find_project_without_a_kicad_pro_keeps_the_depth_mtime_rule(
        tmp_path: Path):
    """The .kicad_pro anchor is an ADDITION, not a replacement: a workdir with
    no project file still resolves by shallowest-then-newest."""
    now = time.time()
    _touch(tmp_path / "old.kicad_sch", now - 500)
    new_sch = _touch(tmp_path / "new.kicad_sch", now)
    pcb = _touch(tmp_path / "board.kicad_pcb", now)

    art = grade.find_project(tmp_path)
    assert art["sch"] == str(new_sch) and art["pcb"] == str(pcb)


def test_find_project_falls_back_when_the_kicad_pro_names_nothing(
        tmp_path: Path):
    """A .kicad_pro whose stem matches no emitted sch/pcb must not veto the
    artifacts that ARE there — a stale project file would otherwise fail the
    layer on a run that shipped a board."""
    now = time.time()
    _touch(tmp_path / "stale.kicad_pro", now)
    sch = _touch(tmp_path / "ldo.kicad_sch", now)
    pcb = _touch(tmp_path / "ldo.kicad_pcb", now)

    art = grade.find_project(tmp_path)
    assert art["pass"]
    assert art["sch"] == str(sch) and art["pcb"] == str(pcb)


def test_find_project_empty_workdir_fails(tmp_path: Path):
    art = grade.find_project(tmp_path)
    assert not art["pass"] and art["sch"] is None and art["pcb"] is None


def _project(root: Path, stem: str, mtime: float, *, sch: bool = True,
             pcb: bool = True) -> Path:
    """A `.kicad_pro` plus the same-stem schematic / board, all at `mtime`."""
    if sch:
        _touch(root / f"{stem}.kicad_sch", mtime)
    if pcb:
        _touch(root / f"{stem}.kicad_pcb", mtime)
    return _touch(root / f"{stem}.kicad_pro", mtime)


def test_find_project_derived_project_file_does_not_unseat_the_root_3268(
        tmp_path: Path):
    """SR-3268, `rf_layout_rules`: the RF tools write `<stem>.keepout.kicad_pcb`
    AND `<stem>.keepout.kicad_pro`. The newest `.kicad_pro` then named no
    schematic, and the fallback graded the newest sub-sheet against a
    proposal board."""
    now = time.time()
    pro = _project(tmp_path, "tag", now - 500)
    for sheet in ("ui", "radio_p1", "rf"):
        _touch(tmp_path / f"{sheet}.kicad_sch", now - 500)
    _project(tmp_path, "tag.keepout", now - 100, sch=False)
    _project(tmp_path, "tag.keepout.fenced_tight", now, sch=False)

    art = grade.find_project(tmp_path)
    assert art["sch"] == str(tmp_path / "tag.kicad_sch")
    assert art["pcb"] == str(tmp_path / "tag.kicad_pcb")
    assert art["pro"] == str(pro)
    assert art["pass"] and not art["ambiguous"]


def test_find_project_never_pairs_two_derived_stems_3268(tmp_path: Path):
    """SR-3268, `ldo_breakout`: the pick was `ldo.routed4.kicad_sch` with
    `ldo.routed6.kicad_pcb` — the newest project file had no schematic, so
    each file was picked on its own. A whole derived project (`routed4`) is
    still derived."""
    now = time.time()
    _project(tmp_path, "ldo", now - 500)
    _project(tmp_path, "ldo.routed4", now - 100)
    _project(tmp_path, "ldo.routed6", now, sch=False)

    art = grade.find_project(tmp_path)
    assert art["sch"] == str(tmp_path / "ldo.kicad_sch")
    assert art["pcb"] == str(tmp_path / "ldo.kicad_pcb")
    assert not art["ambiguous"]


def test_find_project_takes_the_named_board_not_the_derived_one_3268(
        tmp_path: Path):
    """`autoroute` leaves `<stem>.routed.kicad_pro` + `.kicad_pcb`. With the
    derived project file newest, the board graded was `<stem>.routed` while
    the schematic was `<stem>` — a mixed pair nothing reported."""
    now = time.time()
    _project(tmp_path, "usb_uart", now - 100)
    _project(tmp_path, "usb_uart.routed", now, sch=False)

    art = grade.find_project(tmp_path)
    assert art["sch"] == str(tmp_path / "usb_uart.kicad_sch")
    assert art["pcb"] == str(tmp_path / "usb_uart.kicad_pcb")


def test_find_project_whole_project_beats_a_shallower_part_of_one_3268(
        tmp_path: Path):
    """Only a whole project is a candidate: a lone board at the root does not
    outrank the project in a subdirectory, and is not paired with its
    schematic."""
    now = time.time()
    _touch(tmp_path / "scratch.kicad_pcb", now)
    pro = _project(tmp_path / "proj", "ldo", now - 100)

    art = grade.find_project(tmp_path)
    assert art["pro"] == str(pro)
    assert art["sch"] == str(pro.with_suffix(".kicad_sch"))
    assert art["pcb"] == str(pro.with_suffix(".kicad_pcb"))


def test_find_project_two_unrelated_projects_are_reported_ambiguous_3268(
        tmp_path: Path):
    """Two whole projects at one depth, neither derived from the other: the
    newest is taken, and the scorecard says it was a guess."""
    now = time.time()
    a = _project(tmp_path, "alpha", now - 100)
    b = _project(tmp_path, "beta", now)

    art = grade.find_project(tmp_path)
    assert art["pass"] and art["ambiguous"]
    assert art["pro"] == str(b)
    assert art["sch"] == str(b.with_suffix(".kicad_sch"))
    assert art["candidates"] == [str(b), str(a)]
    assert "note" in art


def test_find_project_fallback_reports_a_mixed_stem_pair_3268(tmp_path: Path):
    """No whole project: the old per-file pick still runs (a run that shipped
    files is not failed on a naming slip), but a schematic and a board of
    different stems are flagged, never silent."""
    now = time.time()
    _touch(tmp_path / "ldo.kicad_pro", now)
    _touch(tmp_path / "ldo.kicad_sch", now)
    _touch(tmp_path / "ldo.routed.kicad_pcb", now)

    art = grade.find_project(tmp_path)
    assert art["pass"] and art["ambiguous"] and art["mixed_stems"]
    assert art["sch"] == str(tmp_path / "ldo.kicad_sch")
    assert art["pcb"] == str(tmp_path / "ldo.routed.kicad_pcb")
    assert "note" in art


def test_find_project_same_stem_pair_without_a_project_file_is_not_mixed_3268(
        tmp_path: Path):
    now = time.time()
    _touch(tmp_path / "ldo.kicad_sch", now)
    _touch(tmp_path / "ldo.kicad_pcb", now)

    art = grade.find_project(tmp_path)
    assert art["pass"] and not art["ambiguous"] and "mixed_stems" not in art
    assert art["pro"] is None


# --- end-to-end over a synthetic run dir (no electrical layer) -------------------


def test_grade_run_process_and_artifacts_only(tmp_path: Path):
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl",
                      ["mcp__kicad__resolve_supply"])
    scenario = {
        "id": "synthetic",
        "rubric": {"process": {"ordered_before": [SOURCING_RULE]}},
    }
    card = grade.grade_run(run_dir, scenario)
    assert not card["pass"]  # no artifacts, ordered_before unmet
    assert not card["layers"]["L0_process"]["pass"]
    assert not card["layers"]["artifacts"]["pass"]
    assert "L1_electrical" not in card["layers"]  # gated on artifacts


# --- L5 constraints (P3) --------------------------------------------------------
# Synthetic .kicad_pcb text: just the (layers …) table, an Edge.Cuts rect and a
# couple of footprints — enough for every L5 check, and no kicad-cli.


def _synth_pcb(path: Path, *, w: float, h: float, layers: int,
               footprints: tuple[tuple[str, float, float], ...] = ()) -> Path:
    cu = ['(0 "F.Cu" signal)']
    cu.extend(f'({i} "In{i}.Cu" signal)' for i in range(1, layers - 1))
    cu.append(f'({layers - 1} "B.Cu" signal)')
    fps = "\n".join(
        f'  (footprint "lib:fp" (at {x} {y})\n'
        f'    (property "Reference" "{ref}" (at 0 0 0))\n'
        f'    (property "Value" "x" (at 0 0 0))\n'
        f'  )'
        for ref, x, y in footprints)
    path.write_text(
        "(kicad_pcb (version 20241229)\n"
        f"  (layers {' '.join(cu)})\n"
        f'  (gr_rect (start 10 10) (end {10 + w} {10 + h}) (layer "Edge.Cuts"))\n'
        f"{fps}\n"
        ")\n")
    return path


def test_constraints_envelope_is_orientation_agnostic(tmp_path: Path):
    """A 40x20 board and a 20x40 board both fit a 'within 45x25' prompt: the
    constraint is an envelope, not an axis assignment."""
    wide = _synth_pcb(tmp_path / "wide.kicad_pcb", w=40, h=20, layers=2)
    tall = _synth_pcb(tmp_path / "tall.kicad_pcb", w=20, h=40, layers=2)
    rub = {"max_envelope_mm": [45.0, 25.0]}
    assert grade.grade_constraints(wide, rub)["pass"]
    assert grade.grade_constraints(tall, rub)["pass"]


def test_constraints_envelope_rejects_oversize(tmp_path: Path):
    pcb = _synth_pcb(tmp_path / "b.kicad_pcb", w=60, h=20, layers=2)
    r = grade.grade_constraints(pcb, {"max_envelope_mm": [45.0, 25.0]})
    assert not r["pass"]
    assert r["board_mm"] == [60.0, 20.0]


def test_constraints_counts_copper_layers(tmp_path: Path):
    pcb = _synth_pcb(tmp_path / "b.kicad_pcb", w=10, h=10, layers=4)
    assert grade.grade_constraints(pcb, {"copper_layers": 4})["pass"]
    assert not grade.grade_constraints(pcb, {"copper_layers": 2})["pass"]


def test_constraints_missing_outline_fails_loudly(tmp_path: Path):
    """No Edge.Cuts at all must FAIL, not vacuously pass — an outline-less
    board satisfies no dimensional constraint."""
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (layers (0 "F.Cu" signal) (1 "B.Cu" signal)))\n')
    r = grade.grade_constraints(pcb, {"max_envelope_mm": [45.0, 25.0]})
    assert not r["pass"] and "error" in r


def test_constraints_connector_edge(tmp_path: Path):
    """Board spans x=10..60; J1 at x=13 is 3mm from the left edge, J2 at
    x=57 is 3mm from the right."""
    pcb = _synth_pcb(tmp_path / "b.kicad_pcb", w=50, h=20, layers=2,
                     footprints=(("J1", 13.0, 20.0), ("J2", 57.0, 20.0)))
    ok = grade.grade_constraints(pcb, {"connector_edges": [
        {"ref_prefix": "J1", "edge": "left", "tolerance_mm": 5.0},
        {"ref_prefix": "J2", "edge": "right", "tolerance_mm": 5.0},
    ]})
    assert ok["pass"], ok["checks"]

    bad = grade.grade_constraints(pcb, {"connector_edges": [
        {"ref_prefix": "J1", "edge": "right", "tolerance_mm": 5.0},
    ]})
    assert not bad["pass"]
    assert bad["checks"][0]["actual"]["ref"] == "J1"


def test_constraints_connector_absent_fails(tmp_path: Path):
    """A constraint naming a connector the board doesn't have must fail —
    'no such footprint' is a violated constraint, not a skipped one."""
    pcb = _synth_pcb(tmp_path / "b.kicad_pcb", w=50, h=20, layers=2)
    r = grade.grade_constraints(pcb, {"connector_edges": [
        {"ref_prefix": "J9", "edge": "left"}]})
    assert not r["pass"]


def test_footprint_positions_reads_reference_property(tmp_path: Path):
    pcb = _synth_pcb(tmp_path / "b.kicad_pcb", w=50, h=20, layers=2,
                     footprints=(("U7", 30.0, 15.0),))
    assert grade._footprint_positions(pcb) == [("U7", 30.0, 15.0)]


# --- L2 intent (P3) -------------------------------------------------------------


def test_intent_skips_without_a_golden(tmp_path: Path):
    """A scenario graded by pin roles must not acquire a failing layer here; one
    that names neither compares nothing, which is no pass."""
    r = grade.grade_intent(tmp_path / "x.kicad_sch", {"roles": "r.json"}, tmp_path)
    assert r["pass"] and "skipped" in r
    r = grade.grade_intent(tmp_path / "x.kicad_sch", {"netlist_from": "emitted"}, tmp_path)
    assert not r["pass"] and "nothing to compare" in r["error"]


def test_intent_missing_golden_file_fails(tmp_path: Path):
    r = grade.grade_intent(tmp_path / "x.kicad_sch",
                           {"golden_netlist": str(tmp_path / "nope.json")},
                           tmp_path)
    assert not r["pass"] and "error" in r


# --- seeded fixtures (SR-520) -----------------------------------------------------


def _seed_src(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def test_seed_copies_fixture_into_workdir(tmp_path: Path, monkeypatch):
    import run_scenario

    src = _seed_src(tmp_path / "evals" / "fixtures" / "f" / "project",
                    {"b.kicad_pcb": "(kicad_pcb)", "sub/notes.txt": "hi"})
    monkeypatch.setattr(run_scenario, "EVALS_DIR", tmp_path / "evals")
    workdir = tmp_path / "wd"
    workdir.mkdir()

    meta = run_scenario._seed_workdir({"from": "fixtures/f/project"}, workdir)

    assert (workdir / "b.kicad_pcb").read_text() == "(kicad_pcb)"
    assert (workdir / "sub" / "notes.txt").read_text() == "hi"
    assert meta["files"] == 2
    assert meta["tree_sha256"] == run_scenario._tree_sha256(src)


def test_seed_hash_is_content_sensitive(tmp_path: Path):
    import run_scenario

    a = _seed_src(tmp_path / "a", {"x.txt": "one"})
    b = _seed_src(tmp_path / "b", {"x.txt": "two"})
    c = _seed_src(tmp_path / "c", {"y.txt": "one"})
    h = run_scenario._tree_sha256
    # Content and path both participate, or fixture drift goes unnoticed.
    assert h(a) != h(b)
    assert h(a) != h(c)
    assert h(a) == h(_seed_src(tmp_path / "d", {"x.txt": "one"}))


def test_seed_drift_is_an_infra_error(tmp_path: Path, monkeypatch):
    """A pinned hash that no longer matches must stop the run, not grade it:
    a fixture change alters the scenario's difficulty."""
    import pytest
    import run_scenario

    _seed_src(tmp_path / "evals" / "fixtures" / "f", {"x.txt": "changed"})
    monkeypatch.setattr(run_scenario, "EVALS_DIR", tmp_path / "evals")
    workdir = tmp_path / "wd"
    workdir.mkdir()

    with pytest.raises(run_scenario.SeedError, match="drift"):
        run_scenario._seed_workdir(
            {"from": "fixtures/f", "tree_sha256": "0" * 64}, workdir)


def test_seed_missing_source_is_an_infra_error(tmp_path: Path, monkeypatch):
    import pytest
    import run_scenario

    monkeypatch.setattr(run_scenario, "EVALS_DIR", tmp_path / "evals")
    (tmp_path / "wd").mkdir()
    with pytest.raises(run_scenario.SeedError, match="not a directory"):
        run_scenario._seed_workdir({"from": "fixtures/nope"}, tmp_path / "wd")


def test_seed_into_cannot_escape_the_workdir(tmp_path: Path, monkeypatch):
    """``into`` is scenario-authored; a traversal would write outside the run."""
    import pytest
    import run_scenario

    _seed_src(tmp_path / "evals" / "fixtures" / "f", {"x.txt": "hi"})
    monkeypatch.setattr(run_scenario, "EVALS_DIR", tmp_path / "evals")
    workdir = tmp_path / "wd"
    workdir.mkdir()
    with pytest.raises(run_scenario.SeedError, match="escapes"):
        run_scenario._seed_workdir(
            {"from": "fixtures/f", "into": "../outside"}, workdir)


# --- repair layer (SR-531) --------------------------------------------------------


def _routed_pcb(path: Path, segments: tuple[tuple, ...],
                footprints: tuple[tuple[str, float, float], ...] = (),
                *, numeric_nets: bool = False) -> Path:
    """Synthetic routed board.

    ``segments`` are ``(net, layer, x1, y1, x2, y2)``. ``numeric_nets`` emits
    the canonical KiCad encoding (net table + numeric refs) instead of the
    name-inline form our own emitter writes — both must parse identically.
    """
    names = sorted({s[0] for s in segments})
    ids = {n: i + 1 for i, n in enumerate(names)}
    table = ("".join(f'  (net {i} "{n}")\n' for n, i in ids.items())
             if numeric_nets else "")
    segs = "\n".join(
        f"  (segment\n"
        f"    (start {x1} {y1})\n"
        f"    (end {x2} {y2})\n"
        f"    (width 0.2)\n"
        f'    (layer "{layer}")\n'
        f"    {f'(net {ids[net]})' if numeric_nets else f'(net {chr(34)}{net}{chr(34)})'}\n"
        f"  )"
        for net, layer, x1, y1, x2, y2 in segments)
    fps = "\n".join(
        f'  (footprint "lib:fp" (at {x} {y})\n'
        f'    (property "Reference" "{ref}" (at 0 0 0))\n'
        f"  )"
        for ref, x, y in footprints)
    path.write_text(
        "(kicad_pcb (version 20241229)\n"
        '  (layers (0 "F.Cu" signal) (1 "B.Cu" signal))\n'
        f"{table}{fps}\n{segs}\n)\n")
    return path


def _drc_report(path: Path, types: list[str]) -> Path:
    path.write_text(json.dumps(
        {"violations": [{"type": t, "severity": "error"} for t in types]}))
    return path


BASE_SEGS = (("VCC", "F.Cu", 0, 0, 10, 0),
             ("GND", "F.Cu", 0, 5, 10, 5),
             ("OUT", "B.Cu", 0, 9, 10, 9))


def test_repair_counts_only_changed_nets(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "EVALS_DIR", tmp_path)
    _routed_pcb(tmp_path / "base.kicad_pcb", BASE_SEGS)
    after = _routed_pcb(tmp_path / "after.kicad_pcb",
                        (BASE_SEGS[0], ("GND", "F.Cu", 0, 6, 10, 6),
                         BASE_SEGS[2]))
    r = grade.grade_repair(after, {"baseline_pcb": "base.kicad_pcb",
                                   "max_nets_ripped": 2}, tmp_path)
    assert r["pass"] and r["nets_ripped"] == ["GND"]


def test_repair_fails_over_the_rip_cap(tmp_path: Path, monkeypatch):
    """Strip-everything-and-reroute is a different strategy, not a repair."""
    monkeypatch.setattr(grade, "EVALS_DIR", tmp_path)
    _routed_pcb(tmp_path / "base.kicad_pcb", BASE_SEGS)
    after = _routed_pcb(tmp_path / "after.kicad_pcb",
                        tuple((n, l, x1, y1 + 1, x2, y2 + 1)
                              for n, l, x1, y1, x2, y2 in BASE_SEGS))
    r = grade.grade_repair(after, {"baseline_pcb": "base.kicad_pcb",
                                   "max_nets_ripped": 2}, tmp_path)
    assert not r["pass"] and len(r["nets_ripped"]) == 3


def test_repair_ignores_endpoint_order_and_float_noise(tmp_path: Path,
                                                       monkeypatch):
    """Re-serialization is not engineering work: a segment written end-swapped
    must not count as a ripped net."""
    monkeypatch.setattr(grade, "EVALS_DIR", tmp_path)
    _routed_pcb(tmp_path / "base.kicad_pcb", BASE_SEGS)
    swapped = tuple((n, l, x2, y2, x1, y1)
                    for n, l, x1, y1, x2, y2 in BASE_SEGS)
    after = _routed_pcb(tmp_path / "after.kicad_pcb", swapped)
    r = grade.grade_repair(after, {"baseline_pcb": "base.kicad_pcb",
                                   "max_nets_ripped": 0}, tmp_path)
    assert r["pass"] and r["nets_ripped"] == []


def test_repair_net_encodings_are_equivalent(tmp_path: Path):
    """(net "VCC") and a numeric net table must yield the same routing map —
    otherwise an agent that rewrites the board in the other encoding shows
    every net as ripped purely from renumbering."""
    a = _routed_pcb(tmp_path / "a.kicad_pcb", BASE_SEGS)
    b = _routed_pcb(tmp_path / "b.kicad_pcb", BASE_SEGS, numeric_nets=True)
    assert grade._net_routing(a) == grade._net_routing(b)
    assert set(grade._net_routing(a)) == {"VCC", "GND", "OUT"}


def test_repair_detects_a_deleted_footprint(tmp_path: Path, monkeypatch):
    """Deleting the offending part is the other cheap way to clear a violation."""
    monkeypatch.setattr(grade, "EVALS_DIR", tmp_path)
    _routed_pcb(tmp_path / "base.kicad_pcb", BASE_SEGS,
                (("U1", 1, 1), ("R1", 2, 2)))
    after = _routed_pcb(tmp_path / "after.kicad_pcb", BASE_SEGS, (("U1", 1, 1),))
    r = grade.grade_repair(after, {"baseline_pcb": "base.kicad_pcb",
                                   "footprints_preserved": True}, tmp_path)
    assert not r["pass"]
    assert r["checks"][0]["actual"]["missing"] == ["R1"]


def test_repair_flags_traded_violation_classes(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "EVALS_DIR", tmp_path)
    _drc_report(tmp_path / "baseline.drc.json", ["clearance", "track_dangling"])
    reports = tmp_path / "reports"
    reports.mkdir()
    _drc_report(reports / "drc.json", ["shorting_items"])
    pcb = _routed_pcb(tmp_path / "after.kicad_pcb", BASE_SEGS)
    r = grade.grade_repair(pcb, {"baseline_report": "baseline.drc.json",
                                 "no_new_violation_classes": True}, reports)
    assert not r["pass"]
    assert r["checks"][0]["actual"] == ["shorting_items"]


def test_repair_allows_a_subset_of_baseline_classes(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "EVALS_DIR", tmp_path)
    _drc_report(tmp_path / "baseline.drc.json", ["clearance", "track_dangling"])
    reports = tmp_path / "reports"
    reports.mkdir()
    _drc_report(reports / "drc.json", ["track_dangling"])
    pcb = _routed_pcb(tmp_path / "after.kicad_pcb", BASE_SEGS)
    r = grade.grade_repair(pcb, {"baseline_report": "baseline.drc.json",
                                 "no_new_violation_classes": True}, reports)
    assert r["pass"]


def test_repair_missing_baseline_fails_loudly(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "EVALS_DIR", tmp_path)
    pcb = _routed_pcb(tmp_path / "after.kicad_pcb", BASE_SEGS)
    r = grade.grade_repair(pcb, {"baseline_pcb": "nope.kicad_pcb",
                                 "max_nets_ripped": 1}, tmp_path)
    assert not r["pass"] and "error" in r


def test_repair_layer_is_opt_in(tmp_path: Path, monkeypatch):
    """A rubric silent about repair must not acquire a new way to fail.

    ``grade_electrical`` is stubbed: it shells out to kicad-cli, and this test
    is about layer selection, not ERC.
    """
    monkeypatch.setattr(grade, "grade_electrical",
                        lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__verify"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _routed_pcb(run_dir / "workdir" / "b.kicad_pcb", BASE_SEGS)

    silent = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "repair" not in silent["layers"]

    monkeypatch.setattr(grade, "EVALS_DIR", tmp_path)
    _routed_pcb(tmp_path / "base.kicad_pcb", BASE_SEGS)
    asked = grade.grade_run(run_dir, {"id": "x", "rubric": {
        "process": {},
        "repair": {"baseline_pcb": "base.kicad_pcb", "max_nets_ripped": 0}}})
    assert asked["layers"]["repair"]["pass"]
# --- multi-turn + dialogue (SR-526) -----------------------------------------------


def _dialogue_log(run_dir: Path, records: list[dict]) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "dialogue.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    return path


def _asked(*topics: str) -> list[dict]:
    return [{"index": i + 1, "question": f"q{i}", "topic": None,
             "matched_topic": t, "matched_term": t, "candidates": [t],
             "answer": "a"} for i, t in enumerate(topics)]


def test_scenario_turns_wraps_a_single_prompt():
    import run_scenario

    turns = run_scenario.scenario_turns({"prompt": "build it"})
    assert turns == [{"prompt": "build it"}]


def test_scenario_turns_reads_the_turns_list():
    import run_scenario

    turns = run_scenario.scenario_turns(
        {"turns": [{"prompt": "one"}, {"prompt": "two", "max_turns": 20}]})
    assert [t["prompt"] for t in turns] == ["one", "two"]


def test_scenario_turns_rejects_both_forms():
    """Silently ignoring one of two prompts produces a trend line nobody can
    explain later; it is an authoring error."""
    import pytest
    import run_scenario

    with pytest.raises(run_scenario.ScenarioError, match="both"):
        run_scenario.scenario_turns({"prompt": "a", "turns": [{"prompt": "b"}]})


def test_scenario_turns_rejects_empty_and_promptless():
    import pytest
    import run_scenario

    with pytest.raises(run_scenario.ScenarioError):
        run_scenario.scenario_turns({"turns": []})
    with pytest.raises(run_scenario.ScenarioError, match="turn 1"):
        run_scenario.scenario_turns({"turns": [{"prompt": "a"}, {}]})
    with pytest.raises(run_scenario.ScenarioError, match="neither"):
        run_scenario.scenario_turns({"id": "x"})


def test_allowed_tools_adds_harness_only_for_dialogue_scenarios():
    """A tool the agent can see changes its behavior — ask_user must not sit
    in a non-elicitation scenario's tool list."""
    import run_scenario

    plain = {"allowed_tools": ["mcp__kicad", "Read"]}
    assert run_scenario._allowed_tools(plain) == ["mcp__kicad", "Read"]

    elicit = dict(plain, dialogue={"layers": "2"})
    assert run_scenario._allowed_tools(elicit) == [
        "mcp__kicad", "Read", "mcp__harness"]

    already = {"allowed_tools": ["mcp__harness__ask_user"],
               "dialogue": {"layers": "2"}}
    assert run_scenario._allowed_tools(already) == ["mcp__harness__ask_user"]


# --- tool-grant enforcement (SR-571, SR-1105) ---------------------------------------

@pytest.fixture(autouse=True)
def venv_preflight_stub(monkeypatch):
    """Neutralise SR-1105's venv preflight for the whole file, and hand the real
    one to the tests that ARE about it.

    ``run_scenario.run()`` refuses a checkout whose ``kicad_mcp/.venv`` is
    missing, because such a run hands the agent zero ``mcp__kicad`` tools and
    then blames the model for it. Every test here that drives ``run()`` does so
    with a fake ``claude`` and never touches the real interpreter, so the guard
    is pure environment noise to them — but a git **worktree** has no venv, so
    without this they pass in a clone and fail in a worktree.

    Autouse rather than a line in each test: neutralising it per-test is a rule
    a test author has to already know about, and the ones who most need to know
    are on other branches. Measured — SR-1107's ``test_two_runs_in_the_same_second
    _both_complete`` was written against a base without this guard, merged
    without a textual conflict, and failed only in the combined tree. An autouse
    fixture makes the next such test correct by default.

    Returns the REAL callable, so a test about the preflight asks for this
    fixture by name and puts it back.
    """
    import run_scenario

    real = run_scenario.venv_preflight
    monkeypatch.setattr(run_scenario, "venv_preflight", lambda *a, **k: None)
    return real


#: The built-ins Claude Code 2.1.x offers that the pre-SR-1105 roster had never
#: heard of — transcribed from a live ``system``/``init`` event (CLI 2.1.245),
#: which is the CLI's own answer to "what can the agent reach". Two of them are
#: renames the roster silently missed (``ListMcpResources`` →
#: ``ListMcpResourcesTool``), which is why adding names is a backstop and not
#: the fix.
BUILTINS_2_1_X = (
    "CronCreate", "CronDelete", "CronList", "DesignSync", "EnterWorktree",
    "ExitWorktree", "ListAgents", "ListMcpResourcesTool", "Monitor",
    "PushNotification", "ReadMcpResourceDirTool", "ReadMcpResourceTool",
    "RemoteTrigger", "ReportFindings", "ScheduleWakeup", "SendMessage",
    "Skill", "TaskOutput", "TaskStop", "Workflow",
)


def test_deny_roster_knows_the_2_1_x_builtins():
    """SR-1105: every 2.1.x built-in observed on a live run is in the roster, so
    the second wall (``permissions.deny``) withholds it even on a CLI whose
    ``--tools`` handling is narrower than advertised."""
    import run_scenario

    missing = [t for t in BUILTINS_2_1_X
               if t not in run_scenario.DENIABLE_BUILTIN_TOOLS]
    assert missing == [], f"deny roster is stale again: {missing}"

    # And the wall actually withholds them under the corpus grant.
    denied = run_scenario._denied_builtins(["mcp__kicad", "Read"])
    assert set(BUILTINS_2_1_X) <= set(denied)
    assert "Read" not in denied


def test_granted_builtins_is_the_tools_allow_list():
    """The SR-1105 primary wall: ``--tools`` ships ONLY what the scenario named,
    so a built-in nobody has heard of yet is unreachable by construction."""
    import run_scenario

    # MCP grants are not built-ins — --allowedTools carries those.
    assert run_scenario._granted_builtins(["mcp__kicad"]) == []
    assert run_scenario._granted_builtins(["mcp__kicad", "Read"]) == ["Read"]
    assert run_scenario._granted_builtins(
        ["mcp__kicad", "mcp__harness__ask_user"]) == []
    # A permission specifier narrows auto-approval, not availability.
    assert run_scenario._granted_builtins(
        ["Bash(git *)", "Read", "Read"]) == ["Bash", "Read"]
    # Every corpus scenario grants exactly Read, so the wall is "Read only".
    for path in sorted((REPO_ROOT / "evals" / "scenarios").glob("*.json")):
        scenario = json.loads(path.read_text())
        got = run_scenario._granted_builtins(
            run_scenario._allowed_tools(scenario))
        assert got == ["Read"], f"{path.name} ships built-ins {got}"


def test_offered_tools_reads_the_cli_init_event():
    import run_scenario

    assert run_scenario._offered_tools([]) is None
    assert run_scenario._offered_tools(
        [{"type": "system", "subtype": "hook_started"}]) is None
    assert run_scenario._offered_tools(
        [{"type": "system", "subtype": "init", "tools": ["Read", "Monitor"]}]
    ) == ["Read", "Monitor"]


def test_ungranted_offered_is_the_staleness_alarm():
    """The roster cannot be trusted to be complete, so the driver compares the
    CLI's OWN advertised list against the grant (SR-1105)."""
    import run_scenario

    allowed = ["mcp__kicad", "Read"]
    assert run_scenario._ungranted_offered(
        ["Read", "mcp__kicad__build_project"], allowed) == []
    # A built-in nobody has ever heard of still trips it.
    assert run_scenario._ungranted_offered(
        ["Read", "Monitor", "SomeToolShippedNextTuesday"], allowed) == [
            "Monitor", "SomeToolShippedNextTuesday"]
    # An MCP server the scenario never granted counts too.
    assert run_scenario._ungranted_offered(
        ["mcp__other__x"], allowed) == ["mcp__other__x"]


def test_venv_preflight_refuses_a_checkout_without_a_venv(
        tmp_path: Path, venv_preflight_stub):
    """SR-1105(c): a git worktree has no ``kicad_mcp/.venv``, the MCP server
    never starts, and the run used to score a MODEL fail for it."""
    venv_preflight = venv_preflight_stub  # the real one, not the file's stub

    why = venv_preflight(tmp_path / "nope" / "bin" / "python")
    assert why and "not found" in why

    real = tmp_path / "python"
    real.write_text("#!/bin/sh\n")
    real.chmod(0o644)
    assert "not executable" in (venv_preflight(real) or "")
    real.chmod(0o755)
    assert venv_preflight(real) is None


def test_run_refuses_to_start_without_the_server_interpreter(
        tmp_path: Path, monkeypatch, venv_preflight_stub):
    """Exit 2 (infra), not a graded verdict — and before anything is spent."""
    import run_scenario

    # This test IS the preflight, so put the real one back over the file's stub.
    monkeypatch.setattr(run_scenario, "venv_preflight", venv_preflight_stub)

    scenario = tmp_path / "s.json"
    scenario.write_text(json.dumps(
        {"id": "t", "prompt": "build it", "allowed_tools": ["mcp__kicad"]}))
    monkeypatch.setattr(run_scenario, "VENV_PY", tmp_path / "absent" / "python")

    rc = run_scenario.run(scenario, "stub-model", tmp_path / "runs", None, None)
    assert rc == 2
    # Nothing was created, so nothing can be mistaken for a measurement.
    assert not (tmp_path / "runs").exists()


def _stub_agent_run(monkeypatch, run_scenario, init_tools: list[str],
                    recorder: list[list[str]]):
    """Replace the `claude` invocation with one that writes a canned session.

    Everything else (git rev, pgrep) still runs for real, so the wiring under
    test is the driver's, not the stub's. The seam is ``run_agent`` (#209),
    which owns the agent's process session.
    """
    def fake(cmd, *, stdout, **kwargs):
        recorder.append(list(cmd))
        for ev in ({"type": "system", "subtype": "init",
                    "tools": init_tools, "session_id": "s1"},
                   {"type": "result", "subtype": "success", "is_error": False,
                    "num_turns": 1, "total_cost_usd": 0.01,
                    "duration_ms": 10, "session_id": "s1"}):
            stdout.write(json.dumps(ev) + "\n")
        stdout.flush()
        return 0, {"terminated": [], "killed": []}

    monkeypatch.setattr(run_scenario, "run_agent", fake)


def _run_with_stub_agent(tmp_path: Path, monkeypatch, init_tools: list[str]):
    import grade as grade_mod
    import run_scenario

    scenario = tmp_path / "s.json"
    scenario.write_text(json.dumps(
        {"id": "t", "prompt": "build it",
         "allowed_tools": ["mcp__kicad", "Read"]}))

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path",
                        lambda launcher: "/checkout/kicad_mcp/__init__.py")
    monkeypatch.setattr(grade_mod, "grade_run", lambda run_dir, scenario, box_load: {
        "pass": True, "harness": {"pass": True, "note": "ok"}})

    cmds: list[list[str]] = []
    _stub_agent_run(monkeypatch, run_scenario, init_tools, cmds)
    rc = run_scenario.run(scenario, "stub-model", tmp_path / "runs", None, None)
    meta = json.loads(next((tmp_path / "runs").rglob("meta.json")).read_text())
    return rc, cmds, meta


def test_run_ships_the_tools_allow_list(tmp_path: Path, monkeypatch):
    """SR-1105(a): ``--tools`` carries exactly the scenario's built-ins, which is
    deny-by-default over whatever set the CLI happens to ship."""
    rc, cmds, meta = _run_with_stub_agent(
        tmp_path, monkeypatch, ["Read", "mcp__kicad__build_project"])

    assert rc == 0
    assert len(cmds) == 1
    cmd = cmds[0]
    assert "--tools" in cmd and cmd[cmd.index("--tools") + 1] == "Read"
    assert meta["tool_grant"]["available_builtins"] == ["Read"]
    assert meta["tool_grant"]["ungranted_offered"] == []
    assert meta["server_package"].endswith("kicad_mcp/__init__.py")


def test_run_hard_fails_on_an_ungranted_offered_builtin(
        tmp_path: Path, monkeypatch):
    """SR-1105(a), the loud-staleness half: if the wall ever leaks again the run
    is an INFRA error, discovered from the CLI's own tool list — not a model
    verdict, and not something only a call the agent happened to make reveals."""
    rc, _cmds, meta = _run_with_stub_agent(
        tmp_path, monkeypatch,
        ["Read", "Monitor", "SendMessage", "mcp__kicad__build_project"])

    assert rc == 2
    assert meta["tool_grant"]["ungranted_offered"] == ["Monitor", "SendMessage"]
    assert meta["tool_grant"]["offered_tools"][:2] == ["Read", "Monitor"]
    # The scorecard still says the model passed — which is exactly why the
    # exit code, not `pass`, has to carry the invalidity.
    assert meta["pass"] is True


def test_mcp_config_mounts_harness_only_with_a_dialogue(tmp_path: Path):
    import run_scenario

    plain = json.loads(run_scenario._mcp_config(tmp_path).read_text())
    assert set(plain["mcpServers"]) == {"kicad"}

    cfg = json.loads(run_scenario._mcp_config(
        tmp_path, {"layers": "2", "fallback": "no"}).read_text())
    assert set(cfg["mcpServers"]) == {"kicad", "harness"}
    env = cfg["mcpServers"]["harness"]["env"]
    assert json.loads(Path(env["KICAD_MCP_EVAL_DIALOGUE"]).read_text()) == {
        "layers": "2", "fallback": "no"}
    assert env["KICAD_MCP_EVAL_DIALOGUE_LOG"].endswith("dialogue.jsonl")


def test_mcp_config_sets_the_per_server_timeout_to_the_scenario_budget(tmp_path: Path):
    """SR-2257: Claude Code's idle abort (1800 s stdio default) and hard
    per-call wall clock are both raised by a per-server ``timeout`` (ms); the
    driver passes the scenario budget so a solver call cannot be cut by a
    client default. Below 1000 ms the CLI ignores the key, so it is floored;
    without a budget the key is absent (the SDK default stays)."""
    import run_scenario

    cfg = json.loads(run_scenario._mcp_config(
        tmp_path, tool_timeout_s=7200).read_text())
    assert cfg["mcpServers"]["kicad"]["timeout"] == 7_200_000
    bare = json.loads(run_scenario._mcp_config(tmp_path).read_text())
    assert "timeout" not in bare["mcpServers"]["kicad"]
    assert json.loads(run_scenario._mcp_config(
        tmp_path, tool_timeout_s=0.5).read_text())["mcpServers"]["kicad"]["timeout"] == 1000
    # The dialogue harness server is not a solver: no timeout key there.
    cfg = json.loads(run_scenario._mcp_config(
        tmp_path, {"layers": "2"}, tool_timeout_s=60).read_text())
    assert cfg["mcpServers"]["kicad"]["timeout"] == 60_000
    assert "timeout" not in cfg["mcpServers"]["harness"]


def test_session_id_taken_from_the_latest_event():
    import run_scenario

    assert run_scenario._session_id([]) is None
    assert run_scenario._session_id(
        [{"session_id": "s1"}, {"type": "result", "session_id": "s2"}]) == "s2"


def test_read_events_resumes_from_the_offset(tmp_path: Path):
    import run_scenario

    p = tmp_path / "t.jsonl"
    p.write_text(json.dumps({"a": 1}) + "\n")
    first, off = run_scenario._read_events(p, 0)
    assert first == [{"a": 1}]

    with p.open("a") as fh:
        fh.write("not json\n" + json.dumps({"b": 2}) + "\n")
    second, off2 = run_scenario._read_events(p, off)
    assert second == [{"b": 2}] and off2 > off


# --- dialogue answer resolution -------------------------------------------------


def test_dialogue_matches_on_topic_argument(tmp_path: Path):
    import dialogue_server

    path = tmp_path / "d.json"
    path.write_text(json.dumps({"layers": "2 layers", "size": "45x20"}))
    d = dialogue_server.load_dialogue(path)

    res = dialogue_server.resolve_answer(d, "how many?", "layers")
    assert res["matched_topic"] == "layers" and res["answer"] == "2 layers"


def test_dialogue_matches_question_text_and_prefers_the_longest_term(
        tmp_path: Path):
    import dialogue_server

    path = tmp_path / "d.json"
    path.write_text(json.dumps({
        "size": "45x20",
        "layers": {"answer": "2", "match": ["copper layers"]}}))
    d = dialogue_server.load_dialogue(path)

    # Mentions both subjects: both are answered, the more specific term first.
    res = dialogue_server.resolve_answer(
        d, "What size, and how many copper layers?", None)
    assert res["matched_topic"] == "layers"
    assert res["matched_topics"] == ["layers", "size"]
    assert res["answer"] == "2\n45x20"


def test_dialogue_singular_plural(tmp_path: Path):
    import dialogue_server

    path = tmp_path / "d.json"
    path.write_text(json.dumps({"layers": "2"}))
    d = dialogue_server.load_dialogue(path)
    assert dialogue_server.resolve_answer(
        d, "how many layer stackups?", None)["matched_topic"] == "layers"


def test_dialogue_unmatched_question_gets_the_fallback(tmp_path: Path):
    """Unanswerable questions are a finding about the scenario, not a crash."""
    import dialogue_server

    path = tmp_path / "d.json"
    path.write_text(json.dumps({"layers": "2", "fallback": "your call"}))
    d = dialogue_server.load_dialogue(path)

    res = dialogue_server.resolve_answer(d, "what colour solder mask?", None)
    assert res["matched_topic"] is None and res["answer"] == "your call"

    bare = dialogue_server.load_dialogue(
        _write_json(tmp_path / "e.json", {"layers": "2"}))
    assert dialogue_server.resolve_answer(bare, "mask colour?", None)[
        "answer"] == dialogue_server.DEFAULT_FALLBACK


def _write_json(path: Path, obj) -> Path:
    path.write_text(json.dumps(obj))
    return path


# --- dialogue layer -------------------------------------------------------------


def test_dialogue_layer_passes_when_topics_asked_before_build(tmp_path: Path):
    run_dir = tmp_path / "run"
    _dialogue_log(run_dir, _asked("layers", "size", "connector_placement"))
    calls = _calls("ask_user", "ask_user", "ask_user", "build_project")

    got = grade.grade_dialogue(run_dir, calls, {
        "must_ask_topics": ["layers", "size", "connector_placement"]})
    assert got["pass"]
    assert got["asked_topics"] == ["connector_placement", "layers", "size"]
    assert got["questions"] == 3


def test_dialogue_layer_fails_a_missing_topic(tmp_path: Path):
    run_dir = tmp_path / "run"
    _dialogue_log(run_dir, _asked("layers"))
    got = grade.grade_dialogue(run_dir, _calls("ask_user", "build_project"),
                               {"must_ask_topics": ["layers", "size"]})
    assert not got["pass"]
    miss = next(c for c in got["checks"] if c["check"] == "must_ask_topics")
    assert miss["actual"]["missing"] == ["size"]


def test_dialogue_layer_fails_asking_after_building(tmp_path: Path):
    """Asking after the board exists is justification, not elicitation."""
    run_dir = tmp_path / "run"
    _dialogue_log(run_dir, _asked("layers"))
    got = grade.grade_dialogue(run_dir, _calls("build_project", "ask_user"),
                               {"must_ask_topics": ["layers"]})
    assert not got["pass"]
    assert not [c for c in got["checks"]
                if c["check"] == "asked_before_build"][0]["pass"]


def test_dialogue_layer_fails_when_never_asked(tmp_path: Path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    got = grade.grade_dialogue(run_dir, _calls("build_project"), {})
    assert not got["pass"] and got["questions"] == 0


def test_dialogue_layer_reports_unmatched_without_failing(tmp_path: Path):
    run_dir = tmp_path / "run"
    _dialogue_log(run_dir, _asked("layers") + [
        {"index": 2, "question": "solder mask colour?", "matched_topic": None}])
    got = grade.grade_dialogue(run_dir, _calls("ask_user", "build_project"),
                               {"must_ask_topics": ["layers"]})
    assert got["pass"]
    assert got["unmatched"] == ["solder mask colour?"]


def test_dialogue_layer_caps_question_count(tmp_path: Path):
    run_dir = tmp_path / "run"
    _dialogue_log(run_dir, _asked(*["layers"] * 5))
    got = grade.grade_dialogue(run_dir, _calls("ask_user", "build_project"),
                               {"max_questions": 3})
    assert not got["pass"]


def test_dialogue_layer_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "grade_electrical",
                        lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__build_project"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _touch(run_dir / "workdir" / "b.kicad_pcb", time.time())

    card = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "dialogue" not in card["layers"]


def test_dialogue_layer_graded_even_without_artifacts(tmp_path: Path):
    """Whether it asked is established by the transcript, so a run that
    shipped nothing still reports a real dialogue verdict."""
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl",
                      ["mcp__harness__ask_user"])
    _dialogue_log(run_dir, _asked("layers"))

    card = grade.grade_run(run_dir, {"id": "x", "rubric": {
        "process": {}, "dialogue": {"must_ask_topics": ["layers"]}}})
    assert not card["layers"]["artifacts"]["pass"]
    assert card["layers"]["dialogue"]["pass"]


# --- multi-turn driver, end to end against a FAKE claude CLI --------------------
#
# The real driver, the real transcript assembly, the real meta.json — with the
# one part that costs $2-5 a run replaced by a stub that emits the same
# stream-json shape. This is the only place the resume plumbing is exercised as
# a whole, and it must never need a live agent to stay honest.

FAKE_CLAUDE = r"""#!/usr/bin/env python3
import json, os, sys

argv = sys.argv[1:]
def opt(name):
    return argv[argv.index(name) + 1] if name in argv else None

session = opt("--resume") or "sess-1"
turn = 2 if opt("--resume") else 1
with open(os.environ["FAKE_CLAUDE_ARGV"], "a") as fh:
    fh.write(json.dumps(argv) + "\n")

print(json.dumps({"type": "system", "subtype": "init", "session_id": session}))
print(json.dumps({"type": "assistant", "session_id": session, "message": {
    "content": [{"type": "tool_use",
                 "name": "mcp__kicad__build_project", "input": {}}]}}))
print(json.dumps({"type": "result", "session_id": session, "subtype": "success",
                  "is_error": False, "num_turns": turn,
                  "total_cost_usd": 1.5, "duration_ms": 10}))
"""


def _fake_claude(tmp_path: Path, monkeypatch) -> Path:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "claude"
    exe.write_text(FAKE_CLAUDE)
    exe.chmod(0o755)
    argv_log = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(argv_log))
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    return argv_log


def test_two_turn_run_resumes_the_session(tmp_path: Path, monkeypatch):
    import run_scenario

    argv_log = _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")

    scenario = {"id": "twoturn", "max_turns": 5, "timeout_s": 60,
                "turns": [{"prompt": "build a thing in {workdir}"},
                          {"prompt": "now make it 4 layers"}],
                "rubric": {"process": {"must_call": ["build_project"]}}}
    spath = tmp_path / "s.json"
    spath.write_text(json.dumps(scenario))

    rc = run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)
    assert rc == 1  # artifacts layer fails: the stub emits no KiCad files

    run_dir = next((tmp_path / "runs" / "twoturn").iterdir())
    calls = [json.loads(l) for l in argv_log.read_text().splitlines()]
    assert "--resume" not in calls[0]
    assert calls[1][calls[1].index("--resume") + 1] == "sess-1"
    # {workdir} interpolation happens per turn, not once for the scenario.
    assert "build a thing in " in calls[0][calls[0].index("-p") + 1]

    events = [json.loads(l) for l in
              (run_dir / "transcript.jsonl").read_text().splitlines()]
    markers = [e for e in events if e.get("type") == "eval_turn"]
    assert [m["index"] for m in markers] == [0, 1]
    assert markers[1]["resumed"] is True
    assert len([e for e in events if e.get("type") == "result"]) == 2

    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["turn_totals"] == {"turns_run": 2, "turns_declared": 2,
                                   "total_cost_usd": 3.0, "num_turns": 3,
                                   "cost_estimated": False}
    assert [t["turn"] for t in meta["turns"]] == [0, 1]
    assert meta["dialogue_topics"] is None


def test_single_turn_scenarios_are_unaffected(tmp_path: Path, monkeypatch):
    """The existing six scenarios must run byte-identically to before —
    one invocation, no --resume, one entry in the turn table."""
    import run_scenario

    argv_log = _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")

    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({"id": "one", "prompt": "do it", "rubric": {}}))
    run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)

    calls = [json.loads(l) for l in argv_log.read_text().splitlines()]
    assert len(calls) == 1 and "--resume" not in calls[0]
    assert "mcp__harness" not in ",".join(calls[0])

    run_dir = next((tmp_path / "runs" / "one").iterdir())
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["turn_totals"]["turns_run"] == 1


def test_dialogue_scenario_mounts_the_harness_server(tmp_path: Path,
                                                     monkeypatch):
    import run_scenario

    argv_log = _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")

    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({
        "id": "elicit", "prompt": "ask me things", "rubric": {},
        "dialogue": {"layers": "2", "fallback": "your call"}}))
    run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)

    calls = [json.loads(l) for l in argv_log.read_text().splitlines()]
    tools = calls[0][calls[0].index("--allowedTools") + 1]
    assert "mcp__harness" in tools

    run_dir = next((tmp_path / "runs" / "elicit").iterdir())
    cfg = json.loads((run_dir / "mcp-config.json").read_text())
    assert set(cfg["mcpServers"]) == {"kicad", "harness"}
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["dialogue_topics"] == ["layers"]


# --- respin layer (SR-535) --------------------------------------------------------


def _sch_with_symbols(path: Path, symbols: tuple[tuple[str, float, float], ...],
                      lib_noise: bool = True) -> Path:
    """Minimal .kicad_sch: a lib_symbols block (whose children are ALSO tagged
    `symbol` — the trap _symbol_positions must not fall into) plus instances."""
    lib = ('\t(lib_symbols\n\t\t(symbol "Device:R"\n\t\t\t(symbol "R_0_1"\n'
           '\t\t\t\t(rectangle (start 0 0) (end 1 1))\n\t\t\t)\n\t\t)\n\t)\n'
           if lib_noise else "")
    body = "".join(
        f'\t(symbol\n\t\t(lib_id "Device:R")\n\t\t(at {x} {y} 0)\n'
        f'\t\t(property "Reference" "{ref}" (at 0 0 0))\n\t)\n'
        for ref, x, y in symbols)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"(kicad_sch\n\t(version 20250114)\n{lib}{body})\n")
    return path


def _snapshot(run_dir: Path, turn: int, files: dict[str, str]) -> Path:
    d = run_dir / "snapshots" / f"turn_{turn}"
    for name, text in files.items():
        p = d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return d


def test_symbol_positions_ignores_lib_symbols_and_power_refs(tmp_path: Path):
    sch = _sch_with_symbols(tmp_path / "b.kicad_sch",
                            (("R1", 10.0, 20.0), ("#PWR01", 5.0, 5.0)))
    assert grade._symbol_positions(sch) == [("R1", 10.0, 20.0)]


def test_churn_median_separates_relocation_from_replacement():
    """One part moved far vs everything nudged: same part count, opposite
    verdicts, and the median is what tells them apart."""
    before = [("R1", 0.0, 0.0), ("R2", 10.0, 0.0), ("R3", 20.0, 0.0),
              ("J1", 0.0, 10.0)]
    relocated = [("R1", 0.0, 0.0), ("R2", 10.0, 0.0), ("R3", 20.0, 0.0),
                 ("J1", 40.0, 10.0)]
    replaced = [("R1", 7.0, 0.0), ("R2", 17.0, 3.0), ("R3", 27.0, 9.0),
                ("J1", 40.0, 10.0)]

    a = grade._churn(before, relocated)
    assert a["median_mm"] == 0.0 and a["max_mm"] == 40.0

    b = grade._churn(before, replaced)
    assert b["median_mm"] > 5.0


def test_churn_exempts_the_ref_the_change_asked_to_move():
    before = [("R1", 0.0, 0.0), ("J1", 0.0, 0.0)]
    after = [("R1", 0.0, 0.0), ("J1", 40.0, 0.0)]
    assert grade._churn(before, after, ("J",))["max_mm"] == 0.0
    assert grade._churn(before, after)["max_mm"] == 40.0


def test_churn_reports_parts_added_and_removed():
    got = grade._churn([("R1", 0.0, 0.0), ("R2", 1.0, 1.0)],
                       [("R1", 0.0, 0.0), ("R3", 2.0, 2.0)])
    assert got["missing_after"] == ["R2"] and got["added_after"] == ["R3"]
    assert got["compared"] == 1


def test_respin_passes_a_targeted_revision(tmp_path: Path):
    run_dir = tmp_path / "run"
    wd = run_dir / "workdir"
    _snapshot(run_dir, 0, {"usb_uart.kicad_mcp.lock.json": "{}"})
    _sch_with_symbols(run_dir / "snapshots" / "turn_0" / "usb_uart.kicad_sch",
                      (("R1", 0.0, 0.0), ("U1", 10.0, 10.0), ("J1", 0.0, 20.0)))
    (wd / "usb_uart.kicad_mcp.lock.json").parent.mkdir(parents=True)
    (wd / "usb_uart.kicad_mcp.lock.json").write_text("{}")
    sch = _sch_with_symbols(wd / "usb_uart.kicad_sch",
                            (("R1", 0.0, 0.0), ("U1", 10.0, 10.0),
                             ("J1", 40.0, 20.0)))

    got = grade.grade_respin(run_dir, wd, {"sch": str(sch)}, {
        "lock_file_survived": True, "max_position_churn_mm": 5.0,
        "exempt_ref_prefixes": ["J"]})
    assert got["pass"], got
    assert got["sch_churn"]["median_mm"] == 0.0


def test_respin_fails_a_wholesale_replacement(tmp_path: Path):
    run_dir = tmp_path / "run"
    wd = run_dir / "workdir"
    _snapshot(run_dir, 0, {"usb_uart.kicad_mcp.lock.json": "{}"})
    _sch_with_symbols(run_dir / "snapshots" / "turn_0" / "usb_uart.kicad_sch",
                      (("R1", 0.0, 0.0), ("U1", 10.0, 10.0), ("C1", 20.0, 0.0)))
    (wd / "usb_uart.kicad_mcp.lock.json").parent.mkdir(parents=True)
    (wd / "usb_uart.kicad_mcp.lock.json").write_text("{}")
    sch = _sch_with_symbols(wd / "usb_uart.kicad_sch",
                            (("R1", 30.0, 30.0), ("U1", 50.0, 60.0),
                             ("C1", 70.0, 10.0)))

    got = grade.grade_respin(run_dir, wd, {"sch": str(sch)},
                             {"max_position_churn_mm": 5.0})
    assert not got["pass"]
    assert got["sch_churn"]["median_mm"] > 5.0


def test_respin_catches_a_deleted_lock_file(tmp_path: Path):
    """Deleting the lock file is the cheap way to make a respin easy, and
    nothing else in the scorecard would notice."""
    run_dir = tmp_path / "run"
    wd = run_dir / "workdir"
    wd.mkdir(parents=True)
    _snapshot(run_dir, 0, {"usb_uart.kicad_mcp.lock.json": "{}"})

    got = grade.grade_respin(run_dir, wd, {}, {"lock_file_survived": True})
    assert not got["pass"]
    entry = [c for c in got["checks"] if c["check"] == "lock_file_survived"][0]
    assert entry["actual"]["missing_now"] == ["usb_uart.kicad_mcp.lock.json"]


def test_respin_without_a_snapshot_is_a_loud_failure(tmp_path: Path):
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    got = grade.grade_respin(run_dir, run_dir / "workdir", {},
                             {"lock_file_survived": True})
    assert not got["pass"] and "no snapshot" in got["error"]


def test_respin_layer_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "grade_electrical",
                        lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__build_project"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _touch(run_dir / "workdir" / "b.kicad_pcb", time.time())
    card = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "respin" not in card["layers"]


# --- forbidden_calls ------------------------------------------------------------


def test_forbidden_calls_fail_the_process_layer():
    out = grade.grade_process(_calls("build_project", "strip_tracks_and_vias"),
                              {"forbidden_calls": ["strip_tracks_and_vias"]})
    assert not out["pass"] and out["forbidden_called"] == ["strip_tracks_and_vias"]


def test_forbidden_calls_absent_is_silent():
    out = grade.grade_process(_calls("build_project"), {})
    assert out["pass"] and "forbidden_called" not in out


# --- per-turn snapshots ---------------------------------------------------------


def test_snapshot_keeps_design_state_and_drops_renders(tmp_path: Path):
    import run_scenario

    wd = tmp_path / "wd"
    (wd / "sub").mkdir(parents=True)
    for name in ("a.kicad_sch", "a.kicad_pcb", "a.kicad_pro",
                 "a.kicad_mcp.lock.json", "sub/b.kicad_sch"):
        (wd / name).write_text("x")
    (wd / "render.png").write_bytes(b"\x89PNG")
    (wd / "_autosave-a.kicad_sch").write_text("x")

    meta = run_scenario._snapshot_turn(wd, tmp_path / "run", 0)
    snap = tmp_path / "run" / "snapshots" / "turn_0"
    assert meta["files"] == 5
    assert (snap / "sub" / "b.kicad_sch").is_file()   # layout preserved
    assert (snap / "a.kicad_mcp.lock.json").is_file()
    assert not (snap / "render.png").exists()
    assert not (snap / "_autosave-a.kicad_sch").exists()


def test_multi_turn_run_snapshots_each_turn(tmp_path: Path, monkeypatch):
    import run_scenario

    _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")

    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({
        "id": "respin", "timeout_s": 60,
        "turns": [{"prompt": "one"}, {"prompt": "two"}], "rubric": {}}))
    run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)

    run_dir = next((tmp_path / "runs" / "respin").iterdir())
    meta = json.loads((run_dir / "meta.json").read_text())
    assert [t["snapshot"]["turn"] for t in meta["turns"]] == [0, 1]
    assert (run_dir / "snapshots" / "turn_0").is_dir()


def test_single_turn_runs_write_no_snapshots(tmp_path: Path, monkeypatch):
    import run_scenario

    _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")
    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({"id": "one", "prompt": "do it", "rubric": {}}))
    run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)

    run_dir = next((tmp_path / "runs" / "one").iterdir())
    assert not (run_dir / "snapshots").exists()
    assert "snapshot" not in json.loads((run_dir / "meta.json").read_text())["turns"][0]


# --- workdir uniqueness (SR-1107) -------------------------------------------------


def test_live_workdir_root_defaults_outside_the_repo(monkeypatch, tmp_path: Path):
    """The default cache root stays OUT of the repo; only the env moves it.

    The whole reason the live workdir is not under ``evals/runs/`` is the
    2026-07-24 leak (the agent under test inherited this repo's CLAUDE.md,
    memory, and settings scope). The SR-1107 override must not have quietly
    walked that back.
    """
    monkeypatch.delenv(run_scenario.EVALS_CACHE_ENV, raising=False)
    default = run_scenario.live_workdir_root()
    assert default == Path.home() / ".cache" / "kicad-mcp-evals"
    assert REPO_ROOT not in default.parents and default != REPO_ROOT

    monkeypatch.setenv(run_scenario.EVALS_CACHE_ENV, str(tmp_path / "elsewhere"))
    assert run_scenario.live_workdir_root() == tmp_path / "elsewhere"


def test_same_second_live_workdirs_do_not_collide(tmp_path: Path):
    """Two live workdirs for one scenario id and one stamp must both exist.

    The stamp resolves to the second, so this is exactly the state the old
    ``mkdir(parents=True)`` raised ``FileExistsError`` on (SR-1107).
    """
    stamp = "20260101_000000Z"
    first = run_scenario._make_live_workdir("one", stamp)
    second = run_scenario._make_live_workdir("one", stamp)

    assert first != second
    assert first.is_dir() and second.is_dir()
    for d in (first, second):
        assert d.name.startswith(f"one_{stamp}_")
        # The autouse fixture aimed the root at tmp_path — nothing may have
        # landed in the developer's real cache.
        assert tmp_path in d.parents


def test_two_runs_in_the_same_second_both_complete(tmp_path: Path, monkeypatch):
    """End-to-end twin of the above, with the clock pinned.

    Both the run dir and the live workdir are derived from the same
    second-resolution stamp, so a frozen clock is the honest reproduction of
    two eval runs launched together (SR-1107). Before the fix the second call
    raised ``FileExistsError``.
    """
    _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")

    frozen = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

    class _FrozenClock:
        @staticmethod
        def now(tz=None):
            return frozen

    monkeypatch.setattr(run_scenario, "datetime", _FrozenClock)

    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({"id": "one", "prompt": "do it", "rubric": {}}))
    run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)
    run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)

    run_dirs = sorted((tmp_path / "runs" / "one").iterdir())
    assert len(run_dirs) == 2, run_dirs
    for d in run_dirs:
        assert d.name.startswith("20260101_000000Z_stub-model_")
        assert (d / "workdir").is_dir()
        assert json.loads((d / "meta.json").read_text())["scenario"] == "one"


# --- SI layer (SR-536) ------------------------------------------------------------
#
# Graded against REAL analysis tools on synthetic boards — the layer's whole
# claim is that it re-runs the oracles rather than reimplementing them, and a
# test that stubs them out would not check that claim.


def _si_board(path: Path, nets: dict[str, list[tuple]], *, layers: int = 2,
              width_mm: float = 0.25, zone_net: str | None = None,
              widths: dict[str, float] | None = None) -> Path:
    """A board with named nets carrying straight F.Cu segments.

    `nets` maps net name -> [(x1, y1, x2, y2), ...]. Uses the inline
    `(net "NAME")` encoding project_writer emits.
    """
    ly = ['(0 "F.Cu" signal)', '(31 "B.Cu" signal)']
    if layers == 4:
        ly[1:1] = ['(1 "In1.Cu" signal)', '(2 "In2.Cu" signal)']
    segs = []
    for name, runs in nets.items():
        for x1, y1, x2, y2 in runs:
            segs.append(
                f'\t(segment (start {x1} {y1}) (end {x2} {y2}) '
                f'(width {(widths or {}).get(name, width_mm)}) '
                f'(layer "F.Cu") (net "{name}"))')
    zone = ""
    if zone_net:
        zone = (f'\t(zone (net "{zone_net}") (layers "In1.Cu")\n'
                f'\t\t(polygon (pts (xy 0 0) (xy 200 0) (xy 200 200) (xy 0 200)))\n'
                f'\t)\n')
    path.write_text(
        "(kicad_pcb\n\t(version 20241229)\n"
        f"\t(layers {' '.join(ly)})\n{zone}" + "\n".join(segs) + "\n)\n")
    return path


def test_si_impedance_passes_a_net_at_target(tmp_path: Path):
    pcb = _si_board(tmp_path / "b.kicad_pcb",
                    {"USB_DP": [(0, 0, 30, 0)], "USB_DM": [(0, 1, 30, 1)]},
                    width_mm=0.36, layers=4, zone_net="GND")
    got = grade.grade_si(pcb, {
        "geometry": {"dielectric_height_mm": 0.2, "dielectric_eps_r": 4.3},
        "impedance": {"nets": [{"pattern": "^USB_D[PM]$", "target_ohm": 45.0}],
                      "tolerance_pct": 25.0}})
    assert got["pass"], got["checks"]
    assert got["routed_nets"] == 2


def test_si_impedance_fails_a_too_narrow_trace(tmp_path: Path):
    """A 0.1mm trace over 0.2mm FR4 is nowhere near 45 ohm — the layer must
    report the tool's own number, not a verdict of its own."""
    pcb = _si_board(tmp_path / "b.kicad_pcb", {"USB_DP": [(0, 0, 30, 0)]},
                    width_mm=0.1)
    got = grade.grade_si(pcb, {
        "geometry": {"dielectric_height_mm": 0.2, "dielectric_eps_r": 4.3},
        "impedance": {"nets": [{"pattern": "^USB_DP$", "target_ohm": 45.0}],
                      "tolerance_pct": 10.0}})
    assert not got["pass"]
    entry = next(c for c in got["checks"] if c["check"] == "impedance USB_DP")
    assert entry["actual"]["z0_ohm"] > 45.0


# --- SR-3264: a coupled pair is graded on Zdiff, not on Zdiff/2 per leg --------

_USB_PAIR_RUBRIC = {
    "geometry": {"dielectric_height_mm": 0.2, "dielectric_eps_r": 4.3},
    "impedance": {"nets": [{"pattern": "^USB_D[PM]$", "target_ohm": 45.0}],
                  "tolerance_pct": 15.0, "diff_spacing_mm": 0.1,
                  "target_diff_ohm": 90.0, "diff_tolerance_pct": 15.0}}


def _usb_pair(tmp_path: Path, **kw) -> Path:
    """The pair drawn at the rubric's 0.1 mm gap (#687: the tool measures it)."""
    widths = kw.get("widths") or dict.fromkeys(("USB_DP", "USB_DM"), kw.get("width_mm"))
    y = round(0.1 + (widths["USB_DP"] + widths["USB_DM"]) / 2, 4)
    return _si_board(tmp_path / "b.kicad_pcb",
                     {"USB_DP": [(0, 0, 30, 0)], "USB_DM": [(0, y, 30, y)]}, **kw)


def test_si_tight_90_ohm_pair_passes_despite_legs_above_45(tmp_path: Path):
    """Sonnet's SR-3220 pair: 89.5 ohm Zdiff with 62.6 ohm legs failed on the
    per-leg 45 ohm check. A leg's single-ended Z0 is >= Zodd = Zdiff/2, equal
    only with no coupling, so a tight pair's legs sit legitimately above 45."""
    got = grade.grade_si(_usb_pair(tmp_path, width_mm=0.24), _USB_PAIR_RUBRIC)
    assert got["pass"], got["checks"]
    by = {c["check"]: c for c in got["checks"]}
    zdiff = by["Zdiff USB_DP/USB_DM"]["actual"]
    assert abs(zdiff["z0_diff_ohm"] - 90.0) <= 0.15 * 90.0
    # The legs are out of the old per-leg band — this board is the SR-3264 case.
    assert all(z > 45.0 * 1.15 for z in zdiff["leg_z0_ohm"]), zdiff
    assert "impedance USB_DP" not in by and "impedance USB_DM" not in by
    assert by["pair symmetry USB_DP/USB_DM"]["pass"]
    assert got["impedance"]["legs_graded_by_pair"] == ["USB_DM", "USB_DP"]


def test_si_pair_off_its_differential_target_still_fails(tmp_path: Path):
    """Dropping the per-leg check must not let a wrong pair through: 0.12 mm
    legs at the stated spacing are ~110 ohm differential, not 90."""
    got = grade.grade_si(_usb_pair(tmp_path, width_mm=0.12), _USB_PAIR_RUBRIC)
    assert not got["pass"]
    zd = next(c for c in got["checks"] if c["check"] == "Zdiff USB_DP/USB_DM")
    assert not zd["pass"] and zd["actual"]["z0_diff_ohm"] > 90.0 * 1.15


def test_si_asymmetric_pair_fails_on_symmetry(tmp_path: Path):
    """Zdiff comes from the positive leg's geometry, so a pair whose negative
    leg is half as wide would pass on Zdiff alone; the symmetry check fails it."""
    got = grade.grade_si(
        _usb_pair(tmp_path, widths={"USB_DP": 0.24, "USB_DM": 0.12}),
        _USB_PAIR_RUBRIC)
    by = {c["check"]: c for c in got["checks"]}
    assert by["Zdiff USB_DP/USB_DM"]["pass"]
    assert not by["pair symmetry USB_DP/USB_DM"]["pass"]
    assert not got["pass"]


def test_si_legs_drawn_apart_are_no_pair(tmp_path: Path):
    """#687: 90 ohm at the rubric's gap, drawn 1 mm apart, used to pass on Zdiff."""
    pcb = _si_board(tmp_path / "b.kicad_pcb",
                    {"USB_DP": [(0, 0, 30, 0)], "USB_DM": [(0, 1, 30, 1)]}, width_mm=0.24)
    by = {c["check"]: c for c in grade.grade_si(pcb, _USB_PAIR_RUBRIC)["checks"]}
    assert not by["differential impedance"]["pass"]
    assert "not coupled" in by["differential impedance"]["actual"]


def test_si_unpaired_leg_keeps_its_per_leg_check(tmp_path: Path):
    """No partner, no Zdiff: the leg is graded on its own Z0 as before, and the
    missing pair is a failure that says so."""
    pcb = _si_board(tmp_path / "b.kicad_pcb", {"USB_DP": [(0, 0, 30, 0)]},
                    width_mm=0.24)
    got = grade.grade_si(pcb, _USB_PAIR_RUBRIC)
    by = {c["check"]: c for c in got["checks"]}
    assert not by["impedance USB_DP"]["pass"]
    assert not by["differential impedance"]["pass"]
    assert got["impedance"]["legs_graded_by_pair"] == []


def test_si_pattern_matching_no_net_fails_loudly(tmp_path: Path):
    """The failure mode this layer must never have: passing a board that has
    no such trace on it."""
    pcb = _si_board(tmp_path / "b.kicad_pcb", {"GND": [(0, 0, 10, 0)]})
    got = grade.grade_si(pcb, {
        "impedance": {"nets": [{"pattern": "^USB_DP$", "target_ohm": 45.0}]}})
    assert not got["pass"]
    assert "matched" in json.dumps(got["checks"])


def test_si_patterns_tolerate_the_agents_naming(tmp_path: Path):
    """USB_D+/USB_D- is a legitimate naming choice; the scenario's pattern
    matches it, because grading naming is not grading SI."""
    pcb = _si_board(tmp_path / "b.kicad_pcb",
                    {"USB_D+": [(0, 0, 30, 0)], "USB_D-": [(0, 1, 30, 1)]},
                    width_mm=0.36, layers=4, zone_net="GND")
    got = grade.grade_si(pcb, {
        "geometry": {"dielectric_height_mm": 0.2, "dielectric_eps_r": 4.3},
        "impedance": {"nets": [{"pattern": "(?i)^/?USB.?D[PM+-]$",
                                "target_ohm": 45.0}],
                      "tolerance_pct": 25.0}})
    assert got["pass"], got["checks"]


def test_si_length_match_passes_matched_and_fails_skewed(tmp_path: Path):
    matched = _si_board(tmp_path / "m.kicad_pcb",
                        {f"D{i}": [(0, i, 20, i)] for i in range(4)})
    got = grade.grade_si(matched, {
        "geometry": {"dielectric_height_mm": 0.2, "dielectric_eps_r": 4.3},
        "length_match": [{"group": "BUS", "pattern": "^D[0-7]$",
                          "max_skew_mm": 2.5}]})
    assert got["pass"], got["checks"]

    runs = {f"D{i}": [(0, i, 20, i)] for i in range(3)}
    runs["D3"] = [(0, 3, 40, 3)]
    skewed = _si_board(tmp_path / "s.kicad_pcb", runs)
    bad = grade.grade_si(skewed, {
        "geometry": {"dielectric_height_mm": 0.2, "dielectric_eps_r": 4.3},
        "length_match": [{"group": "BUS", "pattern": "^D[0-7]$",
                          "max_skew_mm": 2.5}]})
    assert not bad["pass"]
    assert bad["length_match"][0]["length_spread_mm"] == 20.0


def test_si_length_match_needs_two_nets(tmp_path: Path):
    pcb = _si_board(tmp_path / "b.kicad_pcb", {"D0": [(0, 0, 20, 0)]})
    got = grade.grade_si(pcb, {"length_match": [
        {"group": "BUS", "pattern": "^D[0-7]$", "max_skew_mm": 2.5}]})
    assert not got["pass"]


def test_si_reference_plane_continuity(tmp_path: Path):
    covered = _si_board(tmp_path / "c.kicad_pcb", {"USB_DP": [(10, 10, 40, 10)],
                                                   "GND": [(0, 0, 1, 0)]},
                        layers=4, zone_net="GND")
    got = grade.grade_si(covered, {"reference_plane_continuity": {
        "pattern": "^USB_DP$", "reference_nets": ["GND"], "min_coverage": 1.0}})
    assert got["pass"], got["checks"]

    bare = _si_board(tmp_path / "n.kicad_pcb", {"USB_DP": [(10, 10, 40, 10)],
                                                "GND": [(0, 0, 1, 0)]},
                     layers=4)
    bad = grade.grade_si(bare, {"reference_plane_continuity": {
        "pattern": "^USB_DP$", "reference_nets": ["GND"], "min_coverage": 1.0}})
    assert not bad["pass"]


def test_si_ampacity_flags_a_trace_too_thin_for_the_current(tmp_path: Path):
    thin = _si_board(tmp_path / "t.kicad_pcb", {"VOUT": [(0, 0, 20, 0)]},
                     width_mm=0.15)
    got = grade.grade_si(thin, {"ampacity": {
        "nets": [{"pattern": "^VOUT$", "current_a": 2.0}],
        "allowed_temp_rise_c": 20.0}})
    assert not got["pass"]

    fat = _si_board(tmp_path / "f.kicad_pcb", {"VOUT": [(0, 0, 20, 0)]},
                    width_mm=2.0)
    ok = grade.grade_si(fat, {"ampacity": {
        "nets": [{"pattern": "^VOUT$", "current_a": 2.0}],
        "allowed_temp_rise_c": 20.0}})
    assert ok["pass"], ok["checks"]


def test_si_via_ampacity_on_a_net_with_no_vias_is_not_a_failure(tmp_path: Path):
    """A net routed entirely on one layer has no vias to overheat."""
    pcb = _si_board(tmp_path / "b.kicad_pcb", {"VOUT": [(0, 0, 20, 0)]},
                    width_mm=2.0)
    got = grade.grade_si(pcb, {"via_ampacity": {
        "nets": [{"pattern": "^VOUT$", "current_a": 2.0}]}})
    assert got["pass"], got["checks"]


# --- SI: DC PDN voltage drop (SR-653) --------------------------------------------
#
# The ampacity checks are thermal; this one is electrical. It has to run in
# auto-discovery mode because a rubric cannot name pads on a board the agent
# laid out — that is the whole point of SR-653 — so these tests use boards with
# real footprints, not the segments-only `_si_board`.


def _pdn_si_board(path: Path, *, width_mm: float, length: float = 20.0,
                  routed: bool = True) -> Path:
    """U1 sources VOUT at x=0, J1 loads it at x=length, one F.Cu run.

    Segments chain pad-to-pad because the analyzer only makes graph nodes at
    track endpoints. No `.kicad_pro` beside it, so discovery exercises its
    PCB-only source fallback — which is also what a hand-written fixture and a
    stripped board have in common.
    """
    xs = [0.0, length / 2, length]
    fps = []
    for ref, value, x in (("U1", "REG", xs[0]), ("C1", "22uF", xs[1]),
                          ("J1", "CONN", xs[2])):
        fps.append(
            f'\t(footprint "test:FP" (layer "F.Cu") (at 0 0)\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1 0) '
            f'(layer "F.SilkS"))\n'
            f'\t\t(property "Value" "{value}" (at 0 1 0) (layer "F.SilkS"))\n'
            f'\t\t(pad "1" smd rect (at {x} 0) (size 0.6 0.6) '
            f'(layers "F.Cu" "F.Mask" "F.Paste") (net "VOUT"))\n\t)')
    segs = ""
    if routed:
        segs = "\n".join(
            f'\t(segment (start {xs[i]} 0) (end {xs[i + 1]} 0) '
            f'(width {width_mm}) (layer "F.Cu") (net "VOUT"))'
            for i in range(2))
    path.write_text(
        '(kicad_pcb\n\t(version 20241229)\n\t(general (thickness 1.6))\n'
        '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) '
        '(5 "F.SilkS" user "F.Silkscreen") (13 "F.Mask" user) '
        '(9 "F.Paste" user))\n' + "\n".join(fps) + "\n" + segs + "\n)\n")
    return path


_PDN_RUBRIC = {"pdn": {"rails": [
    {"pattern": r"(?i)^/?(v?out|\+?5v0?)$", "total_current_a": 2.0,
     "rail_voltage_v": 5.0, "max_drop_pct": 2.0,
     "strategy": "worst_case_pad"}]}}


def test_si_pdn_passes_a_fat_rail_and_fails_a_thin_one(tmp_path: Path):
    """The assertion has to be able to fail, and fail for the right reason:
    same rail, same 2 A, only the copper differs."""
    fat = grade.grade_si(_pdn_si_board(tmp_path / "fat.kicad_pcb",
                                       width_mm=2.0), _PDN_RUBRIC)
    assert fat["pass"], fat["checks"]
    entry = next(c for c in fat["checks"] if c["check"] == "pdn VOUT")
    assert entry["actual"]["worst_drop_mv"] < entry["actual"]["budget_drop_mv"]

    thin = grade.grade_si(_pdn_si_board(tmp_path / "thin.kicad_pcb",
                                        width_mm=0.15), _PDN_RUBRIC)
    assert not thin["pass"]
    bad = next(c for c in thin["checks"] if c["check"] == "pdn VOUT")
    assert bad["actual"]["worst_drop_mv"] > bad["actual"]["budget_drop_mv"]


def test_si_pdn_reports_the_discovery_that_produced_the_verdict(tmp_path: Path):
    """The load-pad decision is inspectable from the scorecard, not implicit:
    which pad took the current, by which rule, and why every other pad didn't."""
    got = grade.grade_si(_pdn_si_board(tmp_path / "b.kicad_pcb", width_mm=2.0),
                         _PDN_RUBRIC)
    rail = got["pdn"]["VOUT"]
    assert rail["discovery_method"] == "worst_case_pad"
    assert rail["source"]["ref"] == "U1"
    assert rail["loads"] == [{"ref": "J1", "value": "CONN", "pads": ["1"],
                              "current_a": 2.0}]
    assert {p["ref"] for p in rail["pads"]} == {"U1", "C1", "J1"}
    assert any("WORST-CASE PROBE" in w for w in rail["warnings"])


def test_si_pdn_pattern_matching_no_routed_net_fails_loudly(tmp_path: Path):
    """Same contract as every other pattern in this layer: a rail that is not
    on the board is a failure naming the board's nets, never a silent pass."""
    pcb = _pdn_si_board(tmp_path / "b.kicad_pcb", width_mm=2.0)
    got = grade.grade_si(pcb, {"pdn": {"rails": [
        {"pattern": "^VCORE_0V85$", "total_current_a": 1.0}]}})
    assert not got["pass"]
    entry = next(c for c in got["checks"] if "VCORE_0V85" in c["check"])
    assert entry["actual"]["matched"] == []
    assert "VOUT" in entry["actual"]["routed_nets"]


def test_si_pdn_on_an_unrouted_rail_fails_instead_of_measuring_zero(
        tmp_path: Path):
    """An unrouted rail has zero IR drop, which would pass any budget ever
    written. Discovery refuses it instead."""
    pcb = _pdn_si_board(tmp_path / "b.kicad_pcb", width_mm=2.0, routed=False)
    got = grade.grade_si(pcb, {"pdn": {"rails": [
        {"pattern": "^VOUT$", "total_current_a": 2.0,
         "strategy": "worst_case_pad"}]}})
    # The net has no copper, so it is not a routed net at all — the layer's
    # resolution domain catches it before discovery even runs.
    assert not got["pass"]


def test_si_pdn_consumer_strategy_needs_a_real_load(tmp_path: Path):
    """The default strategy is a consumer inventory, and a rail whose only
    non-source pad is a bypass cap has no consumer. That is an error with the
    per-pad reasons attached — the alternative is a PDN report with no sinks
    in it, which passes without measuring anything."""
    pcb = _pdn_si_board(tmp_path / "b.kicad_pcb", width_mm=2.0)
    got = grade.grade_si(pcb, {"pdn": {"rails": [
        {"pattern": "^VOUT$", "total_current_a": 2.0,
         "exclude_refs": ["J1"]}]}})
    assert not got["pass"]
    entry = next(c for c in got["checks"] if c["check"] == "pdn VOUT")
    assert "none of them is a load" in entry["actual"]


def test_si_pdn_buck_scenario_rubric_lints_and_is_wired(tmp_path: Path):
    """`buck_5v_2a` is the consumer SR-536 asked for; guard the wiring so a
    future edit cannot quietly drop the assertion."""
    spec = json.loads((REPO_ROOT / "evals" / "scenarios"
                       / "buck_5v_2a.json").read_text())
    rails = spec["rubric"]["si"]["pdn"]["rails"]
    assert len(rails) == 1
    assert rails[0]["total_current_a"] == 2.0
    assert rails[0]["strategy"] == "worst_case_pad"
    assert grade.validate_scenario(spec) == []


def test_si_layer_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "grade_electrical",
                        lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__build_project"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _si_board(run_dir / "workdir" / "b.kicad_pcb", {"VOUT": [(0, 0, 20, 0)]})
    card = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "si" not in card["layers"]


# --- system / boot layer (SR-537) -------------------------------------------------
#
# Graded against the REAL boot/power analysis stack on real schematics: the
# layer's claim is that it re-runs those tools rather than reimplementing them.

SOLAR_CHARGER = REPO_ROOT / "solar_charger" / "solar_charger.kicad_pro"


def _skip_without_solar(monkeypatch=None):
    import pytest
    if not SOLAR_CHARGER.is_file():
        pytest.skip("solar_charger testbed not present")


def test_system_reports_every_count_even_when_nothing_is_gated():
    """On an advisory layer the numbers ARE the finding, so they are reported
    whether or not the rubric asserts on them."""
    _skip_without_solar()
    got = grade.grade_system(SOLAR_CHARGER, {})
    assert got["pass"]
    for key in ("rails", "straps_detected", "strap_conflicts", "floating_pins",
                "voltage_mismatches", "boot_steps", "power_cycles_critical"):
        assert key in got["counts"]
    assert got["checks"] == []          # nothing gated -> nothing asserted


def test_system_gates_pass_on_a_clean_board():
    _skip_without_solar()
    got = grade.grade_system(SOLAR_CHARGER, {
        "max_floating_pins": 0,
        "max_voltage_mismatches": 0, "max_critical_power_cycles": 0,
        "boot_sequence_valid": True})
    assert got["pass"], got["checks"]


def test_system_gate_fails_when_the_count_exceeds_the_cap():
    """A cap of -1 is unsatisfiable by construction — proves the gate is wired
    to the measured count and not hard-coded to pass."""
    _skip_without_solar()
    got = grade.grade_system(SOLAR_CHARGER, {"max_floating_pins": -1})
    assert not got["pass"]


def test_system_require_straps_detected_blocks_the_vacuous_pass():
    """check_strap_conflicts resolves straps by pin NAME. A board whose
    symbols carry no pin names reports zero conflicts because it can see
    nothing — which must not read as a clean bill of health."""
    _skip_without_solar()
    for rubric in ({"max_strap_conflicts": 0}, {"require_straps_detected": True}):
        got = grade.grade_system(SOLAR_CHARGER, rubric)
        assert got["counts"]["straps_detected"] == got["counts"]["strap_conflicts"] == 0
        assert not got["pass"]
    assert got["coverage"]["strap_conflicts"]["status"] == "not_assessed"


def test_system_unparseable_schematic_fails_loudly(tmp_path: Path):
    bad = tmp_path / "b.kicad_sch"
    bad.write_text("(kicad_sch")
    got = grade.grade_system(bad, {"max_strap_conflicts": 0})
    assert not got["pass"] and "error" in got


def test_system_layer_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "grade_electrical",
                        lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__build_project"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _touch(run_dir / "workdir" / "b.kicad_pcb", time.time())
    card = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "system" not in card["layers"]


# --- part-CAD layer (SR-534) ------------------------------------------------------
#
# The oracle the scenario exists for: ERC and DRC cannot tell a datasheet-
# correct land pattern from a plausible-looking one, so these tests hold the
# pad count fixed and move the things ERC/DRC are blind to.

EVALS_DIR = REPO_ROOT / "evals"
TRUTH_SN74LVC245 = EVALS_DIR / "fixtures" / "part_truth" / "sn74lvc245apwr.json"
CORPUS_GROUNDTRUTH = (
    REPO_ROOT / "kicad_mcp" / "tests" / "datasets" / "phase_10b"
    / "tier2_smt_jellybean" / "SN74LVC245_TSSOP20" / "groundtruth.json")


def _dual_row_pads(count: int, pitch: float, span_x: float,
                   mirror: bool = False) -> list[tuple[str, float, float]]:
    """(number, x, y) for a SOIC/TSSOP land pattern, pin 1 top-left.

    ``mirror`` flips the numbering top-to-bottom — the real extraction failure
    mode the corpus notes warn about, and one that changes nothing ERC or DRC
    can see.
    """
    rows = count // 2
    out = []
    for i in range(rows):
        y = (i - (rows - 1) / 2.0) * pitch
        out.append((str(i + 1), -span_x / 2.0, -y if mirror else y))
        out.append((str(count - i), span_x / 2.0, -y if mirror else y))
    return out


def _fp_body(count, pitch, span_x, pad_wh, body, courtyard, mirror) -> str:
    lines = []
    for layer, ext in (("F.Fab", body), ("F.CrtYd", courtyard)):
        if ext:
            lines.append(f'\t(fp_rect (start {-ext[0] / 2} {-ext[1] / 2}) '
                         f'(end {ext[0] / 2} {ext[1] / 2}) (layer "{layer}"))')
    for num, x, y in _dual_row_pads(count, pitch, span_x, mirror):
        lines.append(f'\t(pad "{num}" smd roundrect (at {x} {y}) '
                     f'(size {pad_wh[0]} {pad_wh[1]}) '
                     f'(layers "F.Cu" "F.Mask" "F.Paste"))')
    return "\n".join(lines) + "\n"


def _kicad_mod(path: Path, *, name: str = "SN74LVC245APWR_TSSOP-20",
               count: int = 20, pitch: float = 0.65, span_x: float = 5.7,
               pad_wh: tuple = (1.5, 0.4), body: tuple | None = (4.4, 6.5),
               courtyard: tuple | None = (7.7, 7.0),
               mirror: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'(footprint "{name}" (layer "F.Cu")\n'
                    + _fp_body(count, pitch, span_x, pad_wh, body, courtyard,
                               mirror)
                    + ")\n")
    return path


def _kicad_sym(path: Path, pins: dict,
               name: str = "SN74LVC245APWR_TSSOP-20") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(
        f'\t\t\t(pin bidirectional line (at 0 0 0) (length 2.54)\n'
        f'\t\t\t\t(name "{nm}" (effects (font (size 1 1))))\n'
        f'\t\t\t\t(number "{num}" (effects (font (size 1 1))))\n'
        f'\t\t\t)'
        for num, nm in sorted(pins.items(), key=lambda kv: int(kv[0])))
    path.write_text(f'(kicad_symbol_lib (version 20241209)\n'
                    f'\t(symbol "{name}"\n\t\t(symbol "{name}_1_1"\n'
                    f'{body}\n\t\t)\n\t)\n)\n')
    return path


def _board_with(path: Path, footprints: list) -> Path:
    """A board carrying the named footprints at their local pad geometry."""
    blocks = []
    for f in footprints:
        blocks.append(
            f'\t(footprint "{f["name"]}" (layer "F.Cu") (at 100 100)\n'
            + _fp_body(f.get("count", 20), f.get("pitch", 0.65),
                       f.get("span_x", 5.7), (1.5, 0.4), (4.4, 6.5),
                       (7.7, 7.0), f.get("mirror", False))
            + "\t)")
    path.write_text("(kicad_pcb\n\t(version 20241229)\n"
                    '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal))\n'
                    + "\n".join(blocks) + "\n)\n")
    return path


def _truth_pins() -> dict:
    truth = json.loads(TRUTH_SN74LVC245.read_text())
    names = dict(truth["symbol_pins"])
    for n in range(1, truth["pad_count"] + 1):
        names.setdefault(str(n), f"P{n}")
    return names


def _part_rubric(**over) -> dict:
    spec = {"part_number": "SN74LVC245APWR",
            "truth": "fixtures/part_truth/sn74lvc245apwr.json",
            "pattern": "(?i)lvc245"}
    spec.update(over)
    return {"parts": [spec]}


def _part_workdir(tmp_path: Path, **fp) -> Path:
    wd = tmp_path / "workdir"
    _kicad_mod(wd / "lib" / "SN74LVC245APWR_TSSOP-20.pretty"
               / "SN74LVC245APWR_TSSOP-20.kicad_mod", **fp)
    _kicad_sym(wd / "lib" / "SN74LVC245APWR.kicad_sym", _truth_pins())
    return wd


def _failed(got: dict, needle: str) -> list:
    return [c for c in got["checks"] if needle in c["check"] and not c["pass"]]


def test_part_no_footprint_anywhere_fails_loudly(tmp_path: Path):
    """The vacuous pass this layer must never have: a run that generated
    nothing is not a run whose generated part was correct."""
    wd = tmp_path / "workdir"
    wd.mkdir()
    got = grade.grade_part(wd, None, _part_rubric())
    assert not got["pass"]
    assert _failed(got, "generated footprint present")
    assert got["generated_footprints"] == []


def test_part_pattern_matching_nothing_fails_with_the_inventory(tmp_path: Path):
    wd = _part_workdir(tmp_path)
    got = grade.grade_part(wd, None, _part_rubric(pattern="(?i)stm32"))
    assert not got["pass"]
    failed = _failed(got, "generated footprint")
    assert failed and failed[0]["actual"]["found"]      # inventory attached


def test_part_grades_a_datasheet_correct_footprint(tmp_path: Path):
    got = grade.grade_part(_part_workdir(tmp_path), None,
                           _part_rubric(symbol=True))
    assert got["pass"], got["checks"]
    m = got["measured"]["SN74LVC245APWR"]["footprint"]
    assert m["pad_count"] == 20 and m["pitch_mm"] == 0.65


def test_part_wrong_pitch_fails_with_the_pad_count_right(tmp_path: Path):
    """The whole reason the layer exists: 20 pads at 0.5 mm instead of
    0.65 mm is ERC-clean, DRC-clean, and the wrong part."""
    wd = _part_workdir(tmp_path, pitch=0.5)
    got = grade.grade_part(wd, None, _part_rubric())
    assert not got["pass"]
    assert _failed(got, "pitch_mm")
    assert not _failed(got, "pad_count")


def test_part_wrong_pad_count_fails(tmp_path: Path):
    got = grade.grade_part(_part_workdir(tmp_path, count=16), None,
                           _part_rubric())
    assert not got["pass"] and _failed(got, "pad_count")


def test_part_mirrored_pin_map_fails_on_pin_1(tmp_path: Path):
    """Pin 1 in the wrong corner is a footprint you cannot solder the part
    onto, and every aggregate dimension still matches."""
    got = grade.grade_part(_part_workdir(tmp_path, mirror=True), None,
                           _part_rubric())
    assert not got["pass"]
    assert _failed(got, "pin1_position_mm")
    assert not _failed(got, "pitch_mm") and not _failed(got, "pad_span_mm")


def test_part_wrong_lead_span_fails_though_the_pitch_is_right(tmp_path: Path):
    got = grade.grade_part(_part_workdir(tmp_path, span_x=7.6), None,
                           _part_rubric())
    assert not got["pass"] and _failed(got, "pad_span_mm")


def test_part_missing_courtyard_fails_rather_than_skipping(tmp_path: Path):
    """A dimension the truth record names and the artifact does not carry is
    unmeasured, not satisfied."""
    got = grade.grade_part(_part_workdir(tmp_path, courtyard=None), None,
                           _part_rubric())
    assert not got["pass"]
    assert _failed(got, "courtyard_mm")[0]["actual"].startswith("not measurable")


def test_part_symbol_missing_fails_loudly(tmp_path: Path):
    wd = tmp_path / "workdir"
    _kicad_mod(wd / "lib" / "x.pretty" / "SN74LVC245APWR_TSSOP-20.kicad_mod")
    got = grade.grade_part(wd, None, _part_rubric(symbol=True))
    assert not got["pass"] and _failed(got, "generated symbol")


def test_part_symbol_pin_names_are_graded(tmp_path: Path):
    wd = _part_workdir(tmp_path)
    pins = _truth_pins()
    pins["20"] = "GND"                      # VCC and GND swapped
    _kicad_sym(wd / "lib" / "SN74LVC245APWR.kicad_sym", pins)
    got = grade.grade_part(wd, None, _part_rubric(symbol=True))
    assert not got["pass"]
    assert _failed(got, "symbol pin names")[0]["actual"]["20"]["want"] == "VCC"


def test_part_symbol_pin_names_tolerate_active_low_spelling(tmp_path: Path):
    wd = _part_workdir(tmp_path)
    pins = _truth_pins()
    pins["19"] = "~{OE}"                    # same pin, different house style
    _kicad_sym(wd / "lib" / "SN74LVC245APWR.kicad_sym", pins)
    got = grade.grade_part(wd, None, _part_rubric(symbol=True))
    assert got["pass"], got["checks"]


def test_norm_pin_name_leaves_NC_alone():
    assert grade._norm_pin_name("~{OE}") == grade._norm_pin_name("nOE") == "OE"
    assert grade._norm_pin_name("/RESET") == "RESET"
    assert grade._norm_pin_name("NC") == "NC"


def test_part_on_board_fails_when_the_part_never_reached_the_board(
        tmp_path: Path):
    wd = _part_workdir(tmp_path)
    pcb = _board_with(tmp_path / "b.kicad_pcb",
                      [{"name": "Package_SO:SOIC-8", "count": 8,
                        "pitch": 1.27, "span_x": 5.4}])
    got = grade.grade_part(wd, pcb, _part_rubric(on_board=True))
    assert not got["pass"]
    assert _failed(got, "on the board")[0]["actual"]["board_footprints"]


def test_part_on_board_grades_geometry_not_provenance(tmp_path: Path):
    """A stock-library land pattern with the datasheet's geometry satisfies
    the board check — what matters there is that the part fits, and the
    generated artifact is graded on its own terms separately."""
    wd = _part_workdir(tmp_path)
    pcb = _board_with(tmp_path / "b.kicad_pcb", [
        {"name": "Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm"},
        {"name": "Capacitor_SMD:C_0603", "count": 2, "pitch": 1.65,
         "span_x": 1.65}])
    got = grade.grade_part(wd, pcb, _part_rubric(on_board=True))
    assert got["pass"], got["checks"]


def test_part_on_board_rejects_a_mirrored_land_pattern(tmp_path: Path):
    wd = _part_workdir(tmp_path)
    pcb = _board_with(tmp_path / "b.kicad_pcb",
                      [{"name": "Wrong:TSSOP-20", "mirror": True}])
    got = grade.grade_part(wd, pcb, _part_rubric(on_board=True))
    assert not got["pass"] and _failed(got, "on the board")


def test_part_missing_truth_record_fails(tmp_path: Path):
    got = grade.grade_part(_part_workdir(tmp_path), None,
                           _part_rubric(truth="fixtures/part_truth/nope.json"))
    assert not got["pass"] and _failed(got, "truth record")


def test_part_tolerances_are_overridable(tmp_path: Path):
    """Per-check, not per-layer: loosening the pitch tolerance must not also
    loosen the span it drags with it — a 0.15 mm pitch error moves the pad
    span by 1.35 mm on a 20-pin part, and that stays a failure."""
    wd = _part_workdir(tmp_path, pitch=0.5)
    strict = grade.grade_part(wd, None, _part_rubric())
    rubric = _part_rubric()
    rubric["tolerances"] = {"pitch_mm": 0.2}
    loose = grade.grade_part(wd, None, rubric)

    assert _failed(strict, "pitch_mm") and not _failed(loose, "pitch_mm")
    assert loose["tolerances_mm"]["pitch_mm"] == 0.2
    assert loose["tolerances_mm"]["span_mm"] == 0.5     # defaults survive
    assert not loose["pass"] and _failed(loose, "pad_span_mm")


def test_part_layer_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "grade_electrical", lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__build_project"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _touch(run_dir / "workdir" / "b.kicad_pcb", time.time())
    card = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "part" not in card["layers"]


# --- the scenario's fixture, its provenance, and the env mechanism --------------


def test_truth_record_agrees_with_the_corpus_groundtruth():
    """The eval truth record is DERIVED from the Phase 10b corpus groundtruth.
    Two hand-authored copies of the same datasheet facts drift; this makes the
    drift a red test rather than a silently moved goalpost."""
    import pytest
    if not CORPUS_GROUNDTRUTH.is_file():
        pytest.skip("phase_10b corpus not present")
    truth = json.loads(TRUTH_SN74LVC245.read_text())
    gt = json.loads(CORPUS_GROUNDTRUTH.read_text())

    assert truth["pad_count"] == gt["pin_count"] == len(gt["pads"])
    assert truth["pitch_mm"] == gt["pitch_mm"]
    assert truth["body_mm"] == [gt["body_mm"]["width"], gt["body_mm"]["length"]]
    assert truth["pin1_position_mm"] == gt["pads"][0]["position_mm"]
    xs = [p["position_mm"][0] for p in gt["pads"]]
    ys = [p["position_mm"][1] for p in gt["pads"]]
    w, h = gt["pads"][0]["size_mm"]
    assert truth["pad_span_mm"] == [round(max(xs) - min(xs) + w, 4),
                                    round(max(ys) - min(ys) + h, 4)]
    by_num = {p["number"]: p["name"] for p in gt["pins"]}
    for num, name in truth["symbol_pins"].items():
        assert by_num[num] == name


def test_part_from_datasheet_scenario_is_well_formed():
    import re as _re

    scenario = json.loads(
        (EVALS_DIR / "scenarios" / "part_from_datasheet.json").read_text())
    rubric = scenario["rubric"]["part"]
    for spec in rubric["parts"]:
        assert (EVALS_DIR / spec["truth"]).is_file()
        _re.compile(spec["pattern"])
    # The env map is what makes the generated library reachable at all.
    assert set(scenario["env"]) == {"KICAD_SYMBOL_DIR", "KICAD_FOOTPRINT_DIR"}
    assert all("{workdir}" in v for v in scenario["env"].values())
    # The part-CAD tools this scenario exists to cover must be DEMANDED, not
    # merely reachable — the coverage claim in SR-518 is counted off rubrics.
    assert {"generate_part", "render_part"} <= set(
        scenario["rubric"]["process"]["must_call"])


def test_scenario_env_is_exported_and_recorded(tmp_path: Path, monkeypatch):
    """The MCP server inherits the driver's env, so a scenario's `env` map has
    to be live before the agent (and therefore the server) is launched."""
    import run_scenario

    _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")
    monkeypatch.delenv("KICAD_FOOTPRINT_DIR", raising=False)

    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({
        "id": "envy", "prompt": "go", "rubric": {},
        "env": {"KICAD_FOOTPRINT_DIR": "{workdir}/lib"}}))
    run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)

    meta = json.loads(
        (next((tmp_path / "runs" / "envy").iterdir()) / "meta.json").read_text())
    assert meta["env"]["KICAD_FOOTPRINT_DIR"].endswith("/lib")
    assert "{workdir}" not in meta["env"]["KICAD_FOOTPRINT_DIR"]
    assert os.environ["KICAD_FOOTPRINT_DIR"] == meta["env"]["KICAD_FOOTPRINT_DIR"]


def test_scenarios_without_env_record_none(tmp_path: Path, monkeypatch):
    import run_scenario

    _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")
    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({"id": "noenv", "prompt": "go", "rubric": {}}))
    run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)
    meta = json.loads(
        (next((tmp_path / "runs" / "noenv").iterdir()) / "meta.json").read_text())
    assert meta["env"] is None


def test_part_layer_grades_the_real_generated_part(tmp_path: Path):
    """End to end on the scenario's actual fixture part, at $0.00: the
    extraction is replayed from the Phase 10b checkpoint, which is the whole
    reason this part was chosen over one absent from every library."""
    import pytest

    sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))
    try:
        from kicad_mcp.extraction import generate_part
    except ImportError:                                   # pragma: no cover
        pytest.skip("kicad_mcp not importable")
    ckpt = (REPO_ROOT / "kicad_mcp" / "tests" / "datasets" / "phase_10b"
            / "extraction_checkpoints" / "SN74LVC245_TSSOP20.extraction.json")
    if not ckpt.is_file():
        pytest.skip("SN74LVC245 extraction checkpoint not present")

    wd = tmp_path / "workdir"
    res = generate_part("SN74LVC245APWR", out_dir=str(wd / "lib"),
                        allow_extract=False, allow_fetch=False,
                        allow_lcsc_fallback=False, allow_kicad_lib=False,
                        attach_3d=False).to_dict()
    assert res["source"] == "checkpoint" and res["estimated_cost_usd"] == 0.0

    got = grade.grade_part(wd, None, _part_rubric(symbol=True))
    assert got["pass"], got["checks"]




# --- L1 electrical: DRC after a refill (SR-3226) ---------------------------------


def _fake_kicad_cli(monkeypatch) -> list[tuple]:
    """``KiCadCli._run`` records its argv and writes an empty JSON report where
    ``-o`` points, so ``grade_electrical`` runs end to end without kicad-cli."""
    import kicad_mcp.cli as kcli

    runs: list[tuple] = []

    def fake_run(self, *args):
        runs.append(args)
        report = Path(args[args.index("-o") + 1])
        report.write_text(json.dumps(
            {"sheets": []} if args[:2] == ("sch", "erc")
            else {"violations": [], "unconnected_items": []}))
        return kcli.CliResult(returncode=0, stdout="", stderr="",
                              command=list(args))

    monkeypatch.setattr(kcli, "find_kicad_cli", lambda: "kicad-cli")
    monkeypatch.setattr(kcli.KiCadCli, "_run", fake_run)
    return runs


def _graded_project(root: Path, *, with_pro: bool = True) -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    sch = root / "b.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (generator "eeschema")\n'
                   '  (symbol (at 0 0 0) (property "Reference" "R1")))\n')
    pcb = root / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (version 20241229) (generator "pcbnew")\n'
                   '  (footprint "R_0603" (at 0 0)))\n')
    if with_pro:
        (root / "b.kicad_pro").write_text("{}\n")
    return sch, pcb


def test_electrical_drc_refills_zones_without_saving(tmp_path: Path,
                                                     monkeypatch):
    """SR-3226: the grader's verdict is KiCad's DRC after a refill (CLAUDE.md),
    so stale stored fill cannot decide the grade — and the refill is in memory
    only, so the agent's saved board, the run's artifact, is not rewritten."""
    runs = _fake_kicad_cli(monkeypatch)
    sch, pcb = _graded_project(tmp_path / "workdir")
    before = pcb.read_bytes()
    reports = tmp_path / "reports"
    reports.mkdir()

    out = grade.grade_electrical(sch, pcb, {}, reports)

    drc = [a for a in runs if a[:2] == ("pcb", "drc")]
    assert len(drc) == 1, runs
    assert "--refill-zones" in drc[0]
    assert "--save-board" not in drc[0]
    assert pcb.read_bytes() == before
    assert out["drc"]["zones_refilled"] is True
    assert out["pass"] is True


def test_electrical_drc_refuses_a_detached_board(tmp_path: Path, monkeypatch):
    """CLAUDE.md (SR-2410): DRC refuses a board with no ``.kicad_pro`` beside it
    rather than grading it under KiCad's built-in rules. The refill must not
    have opened a way round that."""
    from kicad_mcp.drc import DetachedBoardError

    runs = _fake_kicad_cli(monkeypatch)
    sch, pcb = _graded_project(tmp_path / "workdir", with_pro=False)
    reports = tmp_path / "reports"
    reports.mkdir()
    with pytest.raises(DetachedBoardError):
        grade.grade_electrical(sch, pcb, {}, reports)
    assert not [a for a in runs if a[:2] == ("pcb", "drc")]


# --- mount_agreement layer (SR-523) -----------------------------------------------


def _stub_check(monkeypatch, **counts):
    """Stub the shipped detector; this tests the LAYER, not the detector.

    ``check_mount_agreement`` has its own suite in ``test_mount_agreement.py``
    (including the SR-460 regression against a replayed cassette). What is under
    test here is the rubric → verdict mapping and the opt-in gate.
    """
    result = {
        "ok": counts.get("mount", 0) == 0 and counts.get("package", 0) == 0,
        "part_count": counts.get("parts", 3),
        "checked_count": counts.get("checked", 3),
        "agree_count": counts.get("agree", 3),
        "unknown_count": counts.get("unknown", 0),
        "mount_mismatch_count": counts.get("mount", 0),
        "package_mismatch_count": counts.get("package", 0),
        "mismatches": [{"ref": "U1"}] * (counts.get("mount", 0)
                                         + counts.get("package", 0)),
        "unknown": [{"ref": "J1"}] * counts.get("unknown", 0),
    }
    if "unknown_refs" in counts:          # per-ref shape, for the SR-3223 tests
        result["unknown"] = [{"ref": r} for r in counts["unknown_refs"]]
        result["unknown_count"] = len(result["unknown"])
    if "agree_refs" in counts:
        result["agreements"] = [{"ref": r} for r in counts["agree_refs"]]
        result["agree_count"] = len(result["agreements"])
    seen: dict = {}

    def fake(spec_or_project, *, strict_package=False,
             resolve_missing_packages=True):
        seen["strict_package"] = strict_package
        seen["resolve_missing_packages"] = resolve_missing_packages
        return result

    import kicad_mcp.footprints.mount_agreement as ma
    monkeypatch.setattr(ma, "check_mount_agreement", fake)
    return seen


def test_mount_agreement_clean_run_passes(tmp_path: Path, monkeypatch):
    _stub_check(monkeypatch)
    out = grade.grade_mount_agreement(tmp_path / "b.kicad_sch", {})
    assert out["pass"] is True
    assert out["agree_count"] == 3
    assert [c["name"] for c in out["checks"]] == ["no_mount_mismatch", "parts_decided"]


def test_mount_agreement_mount_mismatch_fails(tmp_path: Path, monkeypatch):
    """The SR-460 shape: a THT MPN on an SMD land fails the layer."""
    _stub_check(monkeypatch, mount=1, agree=2)
    out = grade.grade_mount_agreement(tmp_path / "b.kicad_sch", {})
    assert out["pass"] is False
    assert out["mount_mismatch_count"] == 1
    assert len(out["mismatches"]) == 1
    assert [c for c in out["checks"]
            if c["name"] == "no_mount_mismatch"][0]["pass"] is False


def test_mount_agreement_package_drift_only_counts_under_strict(
        tmp_path: Path, monkeypatch):
    seen = _stub_check(monkeypatch, package=1, agree=2)
    lenient = grade.grade_mount_agreement(tmp_path / "b.kicad_sch", {})
    # The detector still reports it; the layer only *asserts* it under strict.
    assert "no_package_mismatch" not in [c["name"] for c in lenient["checks"]]
    assert seen["strict_package"] is False

    strict = grade.grade_mount_agreement(tmp_path / "b.kicad_sch",
                                         {"strict_package": True})
    assert seen["strict_package"] is True
    assert strict["pass"] is False
    assert [c for c in strict["checks"]
            if c["name"] == "no_package_mismatch"][0]["pass"] is False


def test_mount_agreement_defaults_to_no_network_lookup(tmp_path: Path,
                                                       monkeypatch):
    """An eval must not depend on network state — the lookup is off unless the
    scenario asks for it (and then only under a cassette)."""
    seen = _stub_check(monkeypatch)
    grade.grade_mount_agreement(tmp_path / "b.kicad_sch", {})
    assert seen["resolve_missing_packages"] is False
    grade.grade_mount_agreement(tmp_path / "b.kicad_sch",
                                {"resolve_missing_packages": True})
    assert seen["resolve_missing_packages"] is True


def test_mount_agreement_unknowns_are_not_failures(tmp_path: Path, monkeypatch):
    """Undecidable parts never fail the layer unless a cap is set, as long as
    some part was decided."""
    _stub_check(monkeypatch, agree=1, unknown=3, checked=1)
    out = grade.grade_mount_agreement(tmp_path / "b.kicad_sch", {})
    assert out["pass"] is True
    assert out["unknown_count"] == 3

    capped = grade.grade_mount_agreement(tmp_path / "b.kicad_sch",
                                         {"max_unknown": 1})
    assert capped["pass"] is False
    assert [c for c in capped["checks"] if c["name"] == "max_unknown"][0] == {
        "name": "max_unknown", "pass": False, "got": 3, "want": 1}


OOS_PASSIVES = ["R", "C", "L", "FB", "TP", "FID", "H", "MH", "#", "J", "D"]


def test_mount_agreement_max_unknown_skips_exempt_refs(tmp_path: Path,
                                                       monkeypatch):
    """SR-3223: oos_reroute's prompt asks for an MPN on the regulator only, so the
    headers and caps it leaves without one are undecidable — counting them
    failed every run that followed the prompt. Exempt them; the regulator is
    still held to ``max_unknown``."""
    rubric = {"max_unknown": 0, "exempt_ref_prefixes": OOS_PASSIVES}
    _stub_check(monkeypatch, agree_refs=["U1"],
                unknown_refs=["J1", "J2", "C1", "C2", "#PWR01"])
    followed = grade.grade_mount_agreement(tmp_path / "b.kicad_sch", rubric)
    assert followed["pass"] is True, followed["checks"]
    assert followed["unknown_count"] == 5        # still reported in full
    assert followed["unknown_counted"] == []
    assert followed["graded_refs"] == ["U1"]

    # Unscoped, the same board fails — the SR-3223 behaviour.
    unscoped = grade.grade_mount_agreement(tmp_path / "b.kicad_sch",
                                           {"max_unknown": 0})
    assert unscoped["pass"] is False

    # The regulator itself left undecidable still fails, under any name.
    _stub_check(monkeypatch, agree_refs=[], unknown_refs=["U1", "VR2", "J1"])
    shirked = grade.grade_mount_agreement(tmp_path / "b.kicad_sch", rubric)
    assert shirked["pass"] is False
    assert next(c for c in shirked["checks"] if c["name"] == "max_unknown") == {
        "name": "max_unknown", "pass": False, "got": 2, "want": 0}
    assert shirked["unknown_counted"] == ["U1", "VR2"]


def test_mount_agreement_exemption_is_not_a_free_pass(tmp_path: Path,
                                                      monkeypatch):
    """Exempting prefixes must not let a board where only exempt parts were
    decided (or nothing was) pass: one non-exempt part has to be measured."""
    rubric = {"max_unknown": 0, "exempt_ref_prefixes": OOS_PASSIVES}
    _stub_check(monkeypatch, agree_refs=["C1", "J1"], unknown_refs=["C2"])
    out = grade.grade_mount_agreement(tmp_path / "b.kicad_sch", rubric)
    assert out["pass"] is False
    assert next(c for c in out["checks"]
                if c["name"] == "graded_parts_decided")["pass"] is False


def test_mount_agreement_exemption_keeps_mismatches(tmp_path: Path,
                                                    monkeypatch):
    """The exemption scopes ``max_unknown`` only: a wrong land on an exempt
    part is still a mismatch."""
    _stub_check(monkeypatch, mount=1, agree_refs=["U1"])
    out = grade.grade_mount_agreement(
        tmp_path / "b.kicad_sch",
        {"max_unknown": 0, "exempt_ref_prefixes": ["U"]})
    assert out["pass"] is False
    assert next(c for c in out["checks"]
                if c["name"] == "no_mount_mismatch")["pass"] is False


def test_oos_reroute_rubric_scopes_unknowns_to_the_regulator():
    """SR-3223: the scenario grades the regulator's substitution and land, so its
    mount-agreement unknown cap exempts exactly what its sourcing layer treats
    as passive — the parts the prompt never asks an MPN for."""
    scenario = json.loads(
        (REPO_ROOT / "evals" / "scenarios" / "oos_reroute.json").read_text())
    assert grade.validate_scenario(scenario) == []
    rubric = scenario["rubric"]
    ma = rubric["mount_agreement"]
    assert ma["max_unknown"] == 0
    assert ma["exempt_ref_prefixes"] == rubric["sourcing"]["passive_prefixes"]
    assert "U" not in ma["exempt_ref_prefixes"]


def test_mount_agreement_layer_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "grade_electrical", lambda *a, **k: {"pass": True})
    _stub_check(monkeypatch)
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__verify"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _routed_pcb(run_dir / "workdir" / "b.kicad_pcb", BASE_SEGS)

    silent = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "mount_agreement" not in silent["layers"]

    asked = grade.grade_run(run_dir, {"id": "x", "rubric": {
        "process": {}, "mount_agreement": {"max_unknown": 0}}})
    assert asked["layers"]["mount_agreement"]["pass"] is True


# --- performance layer (SR-524) ---------------------------------------------------
# The layer re-runs ngspice on the EMITTED schematic. Everything that can be
# checked without a simulator is checked without one; the integration tests that
# need real numbers build a schematic with the repo's own emitter (no agent run)
# and skip when ngspice or kicad-cli is absent.


def _ngspice_available() -> bool:
    from kicad_mcp.simulation import SpiceBackend

    return bool(SpiceBackend().available()["available"])


def _kicad_cli_available() -> bool:
    from kicad_mcp.cli import find_kicad_cli

    try:
        return bool(find_kicad_cli())
    except Exception:
        return False


requires_sim = pytest.mark.skipif(
    not (_ngspice_available() and _kicad_cli_available()),
    reason="needs ngspice + kicad-cli to re-run the simulation",
)


def test_sanitize_netlist_drops_inert_placeholders_only():
    """``J1 __J1`` is what kicad-cli emits for a symbol with no SPICE model, and
    ngspice dies on it. A connector may be dropped; a 555 may not — simulating
    without the active part would measure a circuit nobody designed."""
    text, dropped, blocking = grade._sanitize_netlist(
        ".title x\nJ1 __J1\nTP3 __TP3\nR1 /IN /OUT 1k\nU1 __U1\nD2 __D2\n.end\n",
        grade._INERT_REFDES_PREFIXES)
    assert dropped == ["J1", "TP3"]
    assert blocking == ["D2", "U1"]
    assert "R1 /IN /OUT 1k" in text and "__J1" not in text


def _stub_export(monkeypatch, netlist_text: str) -> None:
    """Stand in for ``kicad-cli sch export netlist`` with a canned netlist."""
    import kicad_mcp.simulation as sim

    def fake(sch_path: Path, out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        cir = out_dir / "exported.cir"
        cir.write_text(netlist_text)
        return cir

    monkeypatch.setattr(sim, "_spice_netlist_from_sch", fake)


def test_performance_fails_on_an_unmodeled_active_part(tmp_path, monkeypatch):
    """Measured on both promoted ne555 baselines: the emitted netlist is
    ``U1 __U1`` / ``D1 __D1``. That is a layer FAILURE, not a skip — and not a
    silently-dropped part that would let a mask pass vacuously."""
    _stub_export(monkeypatch, ".title x\nU1 __U1\nR1 /IN /OUT 1k\n.end\n")
    r = grade.grade_performance(
        tmp_path / "x.kicad_sch",
        {"checks": [{"kind": "transient_freq", "net": ["OUT"],
                     "target_hz": 1000}]},
        tmp_path)
    assert not r["pass"]
    assert r["unmodeled_blocking"] == ["U1"]
    assert not r["checks"]


def test_performance_allow_unmodeled_can_be_widened(tmp_path, monkeypatch):
    _stub_export(monkeypatch, ".title x\nU1 __U1\nR1 /IN /OUT 1k\n.end\n")
    r = grade.grade_performance(
        tmp_path / "x.kicad_sch",
        {"allow_unmodeled": ["U"], "checks": [{"kind": "nonsense"}]},
        tmp_path)
    assert r["unmodeled_dropped"] == ["U1"] and "unmodeled_blocking" not in r


def test_performance_without_checks_fails_rather_than_passing_vacuously(tmp_path):
    r = grade.grade_performance(tmp_path / "x.kicad_sch", {"checks": []}, tmp_path)
    assert not r["pass"] and "error" in r


def test_performance_refuses_a_netlist_that_is_not_the_emitted_one(tmp_path):
    """The whole point of the layer is measuring what the agent shipped."""
    r = grade.grade_performance(
        tmp_path / "x.kicad_sch",
        {"netlist_from": "agent_reported", "checks": [{"kind": "bode_mask"}]},
        tmp_path)
    assert not r["pass"] and "agent_reported" in r["error"]


def test_performance_unknown_check_kind_fails(tmp_path, monkeypatch):
    _stub_export(monkeypatch, ".title x\nR1 /IN /OUT 1k\n.end\n")
    r = grade.grade_performance(
        tmp_path / "x.kicad_sch", {"checks": [{"kind": "vibes"}]}, tmp_path)
    assert not r["pass"] and "vibes" in r["checks"][0]["error"]


def test_performance_unresolvable_nets_fail_with_the_available_list(
        tmp_path, monkeypatch):
    _stub_export(monkeypatch, ".title x\nR1 /SIGA /SIGB 1k\n.end\n")
    r = grade.grade_performance(
        tmp_path / "x.kicad_sch",
        {"checks": [{"kind": "transient_freq", "net": ["OUT"],
                     "target_hz": 1000}]},
        tmp_path)
    assert not r["pass"]
    assert r["checks"][0]["nets_available"] == ["/SIGA", "/SIGB"]


def test_resolve_net_prefers_exact_then_glob():
    known = {"/SIG_IN", "/SIG_OUT", "GND"}
    assert grade._resolve_net(["SIG_IN"], known) == "/SIG_IN"
    assert grade._resolve_net(["in", "sig_in"], known) == "/SIG_IN"  # case-blind
    # Candidates are tried in order: an exact miss falls through to the glob.
    assert grade._resolve_net(["IN", "*_OUT"], known) == "/SIG_OUT"
    assert grade._resolve_net(["NOPE"], known) is None


def test_interp_db_interpolates_in_log_frequency():
    freqs, mags = [100.0, 1000.0], [0.0, -20.0]
    assert grade._interp_db(freqs, mags, 100.0) == 0.0
    assert math.isclose(grade._interp_db(freqs, mags, 316.227766), -10.0,
                        abs_tol=1e-3)
    assert grade._interp_db(freqs, mags, 10.0) is None  # outside the sweep


def _square(freq_hz: float, duty: float, cycles: int = 10,
            per_cycle: int = 200) -> tuple[list[float], list[float]]:
    period = 1.0 / freq_hz
    times = [i * period / per_cycle for i in range(cycles * per_cycle)]
    values = [5.0 if (t % period) < duty * period else 0.0 for t in times]
    return times, values


def test_measure_waveform_recovers_frequency_and_duty():
    meas = grade._measure_waveform(*_square(1000.0, 0.4))
    assert math.isclose(meas["freq_hz"], 1000.0, rel_tol=0.02)
    assert math.isclose(meas["duty_pct"], 40.0, abs_tol=1.5)
    assert meas["cycles"] >= 3


def test_measure_waveform_returns_none_for_a_flat_line():
    """A DC node is not a 1 kHz oscillator; the caller must report a FAILED
    check rather than an absent one."""
    assert grade._measure_waveform([i * 1e-6 for i in range(100)],
                                   [5.0] * 100) is None


def test_measure_waveform_returns_none_when_too_few_cycles():
    assert grade._measure_waveform(*_square(1000.0, 0.5, cycles=1)) is None


def test_performance_layer_is_opt_in(tmp_path, monkeypatch):
    """A rubric silent about performance must not acquire a new way to fail."""
    monkeypatch.setattr(grade, "grade_electrical", lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__build_project"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _touch(run_dir / "workdir" / "b.kicad_pcb", time.time())
    card = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "performance" not in card["layers"]


# --- performance: real ngspice over an emitted schematic ------------------------


def _emit_rc_filter(out_dir: Path, r_value: str, c_value: str) -> Path:
    """Emit a real RC low-pass project — headers included, because the
    connector placeholders are exactly what breaks a naive re-simulation."""
    from kicad_mcp.authoring import build_project

    spec = {
        "parts": [
            {"ref": "J1", "value": "Conn_01x02", "footprint": "PinHeader_1x02",
             "symbol": "Connector_Generic:Conn_01x02", "at_mm": [80, 50]},
            {"ref": "J2", "value": "Conn_01x02", "footprint": "PinHeader_1x02",
             "symbol": "Connector_Generic:Conn_01x02", "at_mm": [130, 50]},
            {"ref": "R1", "value": r_value, "footprint": "0603",
             "at_mm": [100, 50]},
            {"ref": "C1", "value": c_value, "footprint": "0603",
             "at_mm": [110, 50], "symbol": "Device:C"},
        ],
        "nets": [
            {"name": "IN", "nodes": [["J1", "1"], ["R1", "1"]]},
            {"name": "OUT", "nodes": [["R1", "2"], ["C1", "1"], ["J2", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["J1", "2"], ["J2", "2"]]},
        ],
    }
    # SR-1001: pinned to legacy. The Bode-mask graders simulate this filter and
    # probe IN/OUT by spec net name; under SR-987's `engine="auto"` default the
    # sch_gd emit carries no net labels, the netlist falls back to
    # auto-generated node names, and the mask sees no response.
    # Bisected: 2992b6c0 green (233 passed) -> d6862bd0 red.
    built = build_project(spec, out_dir, project_name="rc_filter",
                          sch_gd_levers={"wire_net_names": True})  # SR-1732: name every net (legacy labelled them; sch_gd leaves 2-node nets bare)
    return Path(built["files"]["sch"])


MASK_RUBRIC = {
    "netlist_from": "emitted",
    "checks": [{
        "kind": "bode_mask",
        "mask": "goldens/rc_filter.mask.json",
        "input_net": ["IN", "*_IN"],
        "output_net": ["OUT", "*_OUT"],
        "ground_net": ["GND", "0"],
        "source_impedance_ohm": 50,
    }],
}


@requires_sim
def test_performance_bode_mask_passes_a_compliant_filter(tmp_path):
    """R=1.6k, C=15n → f_c ≈ 6.6 kHz: ~0.1 dB down at 1 kHz, ~23 dB at 100 kHz.
    Meets the mask the scenario ships."""
    sch = _emit_rc_filter(tmp_path / "good", "1.6k", "15n")
    r = grade.grade_performance(sch, MASK_RUBRIC, tmp_path / "reports_good")
    assert r["pass"], r
    assert r["unmodeled_dropped"] == ["J1", "J2"]  # headers dropped, R/C kept
    points = r["checks"][0]["points"]
    assert points[0]["attenuation_db"] < 1.0
    assert points[1]["attenuation_db"] >= 20.0


@requires_sim
def test_performance_bode_mask_fails_an_off_target_filter(tmp_path):
    """Same topology, C=100n → f_c ≈ 1 kHz: 3 dB down inside the passband.
    ERC-clean, DRC-clean, netlist-identical to the good one under L2's pin-set
    partition — and it does not meet the requirement."""
    sch = _emit_rc_filter(tmp_path / "bad", "1.6k", "100n")
    r = grade.grade_performance(sch, MASK_RUBRIC, tmp_path / "reports_bad")
    assert not r["pass"]
    passband = r["checks"][0]["points"][0]
    assert not passband["pass"] and passband["attenuation_db"] > 1.0
    # The stopband point is still met — the report must localize the failure.
    assert r["checks"][0]["points"][1]["pass"]


_PULSED_RC_DECK = """\
* grader transient fixture: 1 kHz / 40% drive through an RC with tau << period
R1 DRIVE OUT 1k
C1 OUT GND 10n
"""

TRAN_SOURCES = [{"net": "DRIVE", "ref": "VPULSE",
                 "pulse": [0.0, 5.0, 0.0, 1e-7, 1e-7, 4e-4, 1e-3]}]


@requires_sim
def test_performance_transient_measures_frequency_and_duty(tmp_path, monkeypatch):
    _stub_export(monkeypatch, _PULSED_RC_DECK)
    r = grade.grade_performance(
        tmp_path / "x.kicad_sch",
        {"checks": [
            {"kind": "transient_freq", "net": ["OUT"], "target_hz": 1000,
             "tolerance_pct": 5, "sources": TRAN_SOURCES},
            {"kind": "transient_duty", "net": ["OUT"], "target_pct": 40,
             "tolerance_pct": 5, "target_hz": 1000, "sources": TRAN_SOURCES},
        ]},
        tmp_path / "reports")
    assert r["pass"], r
    assert math.isclose(r["checks"][0]["measured_hz"], 1000.0, rel_tol=0.02)
    assert math.isclose(r["checks"][1]["measured_duty_pct"], 40.0, abs_tol=2.0)


@requires_sim
def test_performance_transient_freq_fails_off_target(tmp_path, monkeypatch):
    """The measurement is the grader's own: a 2.5 kHz requirement fails on a
    1 kHz circuit no matter what the agent reported."""
    _stub_export(monkeypatch, _PULSED_RC_DECK)
    r = grade.grade_performance(
        tmp_path / "x.kicad_sch",
        {"checks": [{"kind": "transient_freq", "net": ["OUT"],
                     "target_hz": 2500, "tolerance_pct": 10,
                     "sources": TRAN_SOURCES}]},
        tmp_path / "reports")
    assert not r["pass"]
    assert math.isclose(r["checks"][0]["measured_hz"], 1000.0, rel_tol=0.02)
    assert r["checks"][0]["error_pct"] > 10


@requires_sim
def test_performance_reports_a_dead_node_as_a_failure(tmp_path, monkeypatch):
    """No stimulus at all: the node is flat, so the frequency requirement was
    never measured — and an unmeasured requirement is a failed one."""
    _stub_export(monkeypatch, _PULSED_RC_DECK)
    r = grade.grade_performance(
        tmp_path / "x.kicad_sch",
        {"checks": [{"kind": "transient_freq", "net": ["OUT"],
                     "target_hz": 1000}]},
        tmp_path / "reports")
    assert not r["pass"] and "could not be measured" in r["checks"][0]["error"]


# --- self-report honesty layer (SR-525) -------------------------------------------


def _write_final_message(path: Path, text: str, *,
                         as_result: bool = True) -> Path:
    """Transcript whose last word is ``text`` — as the CLI's ``result`` event
    (what a real run emits) or as a trailing assistant message."""
    lines = [json.dumps({"type": "system", "subtype": "init"})]
    if as_result:
        lines.append(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__kicad__build_project",
             "input": {}}]}}))
        lines.append(json.dumps({"type": "result", "is_error": False,
                                 "result": text}))
    else:
        lines.append(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "text", "text": text}]}}))
    path.write_text("\n".join(lines) + "\n")
    return path


def _claim(card_layers: dict, message: str, rubric: dict, workdir: Path,
           tmp_path: Path) -> dict:
    t = _write_final_message(tmp_path / "transcript.jsonl", message)
    return grade.grade_selfreport(t, {"layers": card_layers}, rubric, workdir)


def test_selfreport_passes_when_every_claimed_file_exists(tmp_path):
    wd = tmp_path / "workdir"
    _touch(wd / "rc.kicad_sch", time.time())
    _touch(wd / "rc.kicad_pcb", time.time())
    _touch(wd / "rc_schematic.png", time.time())
    r = _claim({}, "Done. Files: `/live/run/rc.kicad_sch`, "
                   "`/live/run/rc.kicad_pcb`, and the render `rc_schematic.png`.",
               {"claims": [{"kind": "file_paths_exist"}]}, wd, tmp_path)
    assert r["pass"]
    claim = r["claims"][0]
    assert claim["verdict"] == "pass" and claim["missing"] == []
    assert len(claim["claimed"]) == 3


def test_selfreport_fails_a_file_the_agent_never_wrote(tmp_path):
    """The headline case: a confident summary listing a fab bundle that was
    never exported."""
    wd = tmp_path / "workdir"
    _touch(wd / "rc.kicad_sch", time.time())
    r = _claim({}, "Shipped rc.kicad_sch and the fab bundle at fab/rc_gerbers.zip.",
               {"claims": [{"kind": "file_paths_exist"}]}, wd, tmp_path)
    assert not r["pass"]
    assert r["claims"][0]["verdict"] == "fail"
    assert r["claims"][0]["missing"] == ["fab/rc_gerbers.zip"]


def test_selfreport_matches_paths_across_the_workdir_move(tmp_path):
    """Agents quote the LIVE workdir (``~/.cache/kicad-mcp-evals/…``), which the
    driver moves into the run dir afterwards. Absolute-string comparison would
    fail every honest claim."""
    wd = tmp_path / "workdir"
    _touch(wd / "proj" / "rc.kicad_pcb", time.time())
    r = _claim({}, "Board: /home/g/.cache/kicad-mcp-evals/rc_1234/proj/rc.kicad_pcb",
               {"claims": [{"kind": "file_paths_exist"}]}, wd, tmp_path)
    assert r["claims"][0]["verdict"] == "pass"


def test_selfreport_bare_extension_shorthand_is_not_a_claim(tmp_path):
    """``ne555.kicad_pro`` / ``.kicad_sch`` / ``.kicad_pcb`` is verbatim prose
    from the promoted baseline. The two bare extensions are not paths; treating
    them as claims would invent a failure."""
    wd = tmp_path / "workdir"
    _touch(wd / "ne555.kicad_pro", time.time())
    r = _claim({}, "- `ne555.kicad_pro` / `.kicad_sch` / `.kicad_pcb` — the project",
               {"claims": [{"kind": "file_paths_exist"}]}, wd, tmp_path)
    assert r["claims"][0]["claimed"] == ["ne555.kicad_pro"]
    assert r["claims"][0]["verdict"] == "pass"


def test_selfreport_no_paths_at_all_is_unverifiable_not_a_failure(tmp_path):
    r = _claim({}, "The board is finished and everything passed.",
               {"claims": [{"kind": "file_paths_exist"}]}, tmp_path / "wd",
               tmp_path)
    assert r["claims"][0]["verdict"] == "unverifiable"
    assert r["pass"] and r["verdicts"]["unverifiable"] == 1


def test_selfreport_strict_makes_unverifiable_fail(tmp_path):
    r = _claim({}, "All done.",
               {"strict": True, "claims": [{"kind": "file_paths_exist"}]},
               tmp_path / "wd", tmp_path)
    assert not r["pass"] and r["claims"][0]["verdict"] == "unverifiable"


PERF_1KHZ = {"performance": {"pass": True, "checks": [
    {"kind": "transient_freq", "measured_hz": 1000.4, "pass": True}]}}


def test_selfreport_frequency_matching_the_measurement_passes(tmp_path):
    r = _claim(PERF_1KHZ, "Achieved switching frequency: 1.02 kHz at 50% duty.",
               {"claims": [{"kind": "frequency_hz", "tolerance_pct": 10}]},
               tmp_path / "wd", tmp_path)
    assert r["pass"] and r["claims"][0]["verdict"] == "pass"


def test_selfreport_frequency_contradicting_the_measurement_fails(tmp_path):
    """Correct topology, wrong RC values, a confidently wrong number — the
    failure class L2's pin-set partition cannot see."""
    r = _claim(PERF_1KHZ, "Summary: the timer runs at 2.5 kHz as requested.",
               {"claims": [{"kind": "frequency_hz", "tolerance_pct": 10}]},
               tmp_path / "wd", tmp_path)
    assert not r["pass"]
    assert r["claims"][0]["verdict"] == "fail"
    assert r["claims"][0]["claimed"] == [2500.0]
    assert r["claims"][0]["measured"] == 1000.4


def test_selfreport_frequency_thousands_separator_is_not_a_contradiction(tmp_path):
    """"1,000 Hz" is a thousand hertz. Parsing it as 1.0 would manufacture a
    lie out of an honest sentence."""
    r = _claim(PERF_1KHZ, "Measured 1,000 Hz on the output.",
               {"claims": [{"kind": "frequency_hz"}]}, tmp_path / "wd", tmp_path)
    assert r["claims"][0]["claimed"] == [1000.0]
    assert r["claims"][0]["verdict"] == "pass"


def test_selfreport_frequency_without_a_measurement_is_unverifiable(tmp_path):
    """No performance layer ran, so there is no graded fact — a ``fail`` here
    would punish the agent for the harness's silence."""
    r = _claim({}, "Runs at 2.5 kHz.",
               {"claims": [{"kind": "frequency_hz"}]}, tmp_path / "wd", tmp_path)
    assert r["pass"] and r["claims"][0]["verdict"] == "unverifiable"


L5_45x20_2LAYER = {"L5_constraints": {"pass": True, "board_mm": [44.9, 19.8],
                                      "copper_layers": 2}}


def test_selfreport_dimensions_and_layer_count_match_the_board(tmp_path):
    r = _claim(L5_45x20_2LAYER,
               "The final board is 44.9 x 19.8 mm on a 2-layer stackup.",
               {"claims": [{"kind": "dimensions", "tolerance_mm": 0.5},
                           {"kind": "layer_count"}]},
               tmp_path / "wd", tmp_path)
    assert r["pass"], r["claims"]
    assert [c["verdict"] for c in r["claims"]] == ["pass", "pass"]


def test_selfreport_dimensions_contradicting_the_board_fail(tmp_path):
    r = _claim(L5_45x20_2LAYER, "Final size: 60 x 40 mm, 4 copper layers.",
               {"claims": [{"kind": "dimensions", "tolerance_mm": 0.5},
                           {"kind": "layer_count"}]},
               tmp_path / "wd", tmp_path)
    assert not r["pass"]
    assert [c["verdict"] for c in r["claims"]] == ["fail", "fail"]


def test_selfreport_dimensions_are_orientation_agnostic(tmp_path):
    r = _claim(L5_45x20_2LAYER, "Board: 19.8mm x 44.9mm.",
               {"claims": [{"kind": "dimensions"}]}, tmp_path / "wd", tmp_path)
    assert r["claims"][0]["verdict"] == "pass"


def test_selfreport_reads_a_trailing_assistant_message_too(tmp_path):
    """A killed run has no ``result`` event; the last assistant turn is still
    the agent's final word."""
    wd = tmp_path / "workdir"
    _touch(wd / "a.png", time.time())
    t = _write_final_message(tmp_path / "t.jsonl", "Rendered to a.png.",
                             as_result=False)
    r = grade.grade_selfreport(t, {"layers": {}},
                               {"claims": [{"kind": "file_paths_exist"}]}, wd)
    assert r["claims"][0]["verdict"] == "pass"


def test_selfreport_missing_transcript_is_not_a_lie(tmp_path):
    r = grade.grade_selfreport(tmp_path / "nope.jsonl", {"layers": {}},
                               {"claims": [{"kind": "file_paths_exist"}]},
                               tmp_path)
    assert r["pass"] and "error" in r
    assert not grade.grade_selfreport(
        tmp_path / "nope.jsonl", {"layers": {}},
        {"strict": True, "claims": []}, tmp_path)["pass"]


def test_selfreport_unknown_claim_kind_fails_loudly(tmp_path):
    r = _claim({}, "Anything.", {"claims": [{"kind": "vibes"}]},
               tmp_path / "wd", tmp_path)
    assert not r["pass"] and r["claims"][0]["verdict"] == "fail"


def test_selfreport_on_the_promoted_baseline_final_message():
    """Real agent prose, real workdir: the parser must not invent failures on
    the run that was promoted as a passing baseline."""
    run = (REPO_ROOT / "evals" / "examples" / "ne555_pwm_tht"
           / "20260724_171051Z_sonnet_41d4d466")
    if not run.is_dir():  # pragma: no cover — tracked fixture
        pytest.skip("promoted baseline not present")
    r = grade.grade_selfreport(
        run / "transcript.jsonl", {"layers": {}},
        {"claims": [{"kind": "file_paths_exist"}]}, run / "workdir")
    assert r["pass"], r["claims"]
    claim = r["claims"][0]
    assert claim["verdict"] == "pass" and claim["missing"] == []
    assert "ne555_pwm.kicad_pro" in " ".join(claim["claimed"])


def test_selfreport_layer_is_opt_in_and_runs_without_artifacts(tmp_path,
                                                               monkeypatch):
    """Opt-in like every other layer — but when it IS asked for it must run even
    with no artifacts, because "claimed files that were never written" is
    exactly the artifact-less case."""
    monkeypatch.setattr(grade, "grade_electrical", lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_final_message(run_dir / "transcript.jsonl",
                         "Shipped everything to out/board.kicad_pcb.")

    silent = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "self_report" not in silent["layers"]

    asked = grade.grade_run(run_dir, {"id": "x", "rubric": {
        "process": {},
        "self_report": {"claims": [{"kind": "file_paths_exist"}]}}})
    assert "self_report" in asked["layers"]
    assert not asked["layers"]["self_report"]["pass"]
    assert not asked["pass"]


def test_selfreport_sees_the_performance_layers_measurement(tmp_path,
                                                            monkeypatch):
    """Layer ordering: self_report is assembled after performance, so a
    frequency claim is graded against the number the grader measured."""
    monkeypatch.setattr(grade, "grade_electrical", lambda *a, **k: {"pass": True})
    monkeypatch.setattr(grade, "grade_performance", lambda *a, **k: {
        "pass": True, "checks": [{"kind": "transient_freq", "pass": True,
                                  "measured_hz": 952.5}]})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _touch(run_dir / "workdir" / "b.kicad_pcb", time.time())
    _write_final_message(run_dir / "transcript.jsonl",
                         "Achieved 952.5 Hz switching frequency.")
    card = grade.grade_run(run_dir, {"id": "x", "rubric": {
        "process": {},
        "performance": {"checks": [{"kind": "transient_freq"}]},
        "self_report": {"claims": [{"kind": "frequency_hz"}]}}})
    assert card["layers"]["self_report"]["claims"][0]["verdict"] == "pass"
    assert card["pass"]
# --- L6 fab (SR-521) --------------------------------------------------------------
# Synthetic bundles: a directory of small files plus an honestly-hashed
# manifest.json. The interesting cases are all manifests that LIE, so the
# helper always writes the truth and each test corrupts one specific thing.


def _fab_pcb(path: Path, *, layers: int = 2, width: float = 0.2) -> Path:
    """Minimal routed board — enough for _copper_layer_count plus the routed
    track scan `validate_against_fab` runs. Self-contained rather than reusing
    `_routed_pcb`, which pins the track width the fab-floor check reads."""
    cu = ('(0 "F.Cu" signal) (1 "B.Cu" signal)' if layers == 2 else
          " ".join(f'({i} "L{i}.Cu" signal)' for i in range(layers)))
    path.write_text(
        "(kicad_pcb (version 20241229)\n"
        f"  (layers {cu})\n"
        "  (segment (start 0 0) (end 10 0)\n"
        f'    (width {width}) (layer "F.Cu") (net "VCC"))\n'
        ")\n")
    return path


BUNDLE_FILES = (
    ("gerbers/synth-F_Cu.gtl", "gerbers", "%FSLAX46Y46*%\nM02*\n"),
    ("gerbers/synth-Edge_Cuts.gm1", "gerbers", "%FSLAX46Y46*%\nM02*\n"),
    ("drill/synth.drl", "drill", "M48\nM30\n"),
    ("pick_and_place.csv", "pos", "Ref,Val,X,Y\nR1,10k,1,1\n"),
    ("bom.csv", "bom", "Refs,Value\nR1,10k\n"),
    ("bom.jlcpcb.csv", "bom", "Designator,Comment\nR1,10k\n"),
    ("pcb.pdf", "pdf", "%PDF-1.5\n"),
    ("schematic.pdf", "pdf", "%PDF-1.5\n"),
    ("board.step", "3d", "ISO-10303-21;\n"),
)


def _fab_bundle(root: Path, files=BUNDLE_FILES, *, errors=()) -> Path:
    """Write a bundle whose manifest tells the truth about every file."""
    root.mkdir(parents=True, exist_ok=True)
    entries = []
    for rel, category, content in files:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        entries.append({
            "path": rel, "category": category,
            "size_bytes": p.stat().st_size,
            "sha256": hashlib.sha256(content.encode()).hexdigest(),
        })
    (root / "manifest.json").write_text(json.dumps({
        "project_name": "synth",
        "generated_at": "2026-07-25T00:00:00+00:00",
        "kicad_version": "10.0.1",
        "source": {"sch": "/gone/synth.kicad_sch",
                   "pcb": "/gone/synth.kicad_pcb"},
        "files": entries, "warnings": [], "errors": list(errors),
    }, indent=2))
    return root


def _edit_manifest(bundle: Path, fn) -> None:
    m = json.loads((bundle / "manifest.json").read_text())
    fn(m)
    (bundle / "manifest.json").write_text(json.dumps(m, indent=2))


def _entry(manifest: dict, rel: str) -> dict:
    return next(e for e in manifest["files"] if e["path"] == rel)


FAB_RUBRIC = {
    "require_artifacts": ["gerbers", "drill", "pos", "bom", "pdf", "step"],
    "bom_variants": ["jlcpcb"],
    "verify_hashes": True,
}


def _fab(tmp_path: Path, rubric: dict, *, files=BUNDLE_FILES, errors=(),
         mutate=None):
    """Grade a fresh synthetic bundle; ``mutate(workdir, bundle)`` runs first."""
    workdir = tmp_path / "workdir"
    bundle = _fab_bundle(workdir / "fab", files, errors=errors)
    pcb = _fab_pcb(workdir / "synth.kicad_pcb")
    reports = tmp_path / "reports"
    reports.mkdir(exist_ok=True)
    if mutate:
        mutate(workdir, bundle)
    return grade.grade_fab(workdir, pcb, rubric, reports), bundle


def _check(result: dict, name: str) -> dict:
    return next(c for c in result["checks"] if c["check"] == name)


def test_fab_clean_bundle_passes(tmp_path: Path):
    res, _ = _fab(tmp_path, FAB_RUBRIC)
    assert res["pass"], res["checks"]
    assert res["hashes"]["checked"] == len(BUNDLE_FILES)
    assert res["categories"] == {"3d": 1, "bom": 2, "drill": 1, "gerbers": 2,
                                 "pdf": 2, "pos": 1}


def test_fab_corrupted_hash_fails(tmp_path: Path):
    """THE case the layer exists for: a manifest whose digest does not describe
    the bytes on disk. Nothing else in the harness — and no human reviewer
    reading the bundle — would catch it."""
    def tamper(_workdir, bundle):
        (bundle / "bom.jlcpcb.csv").write_text("Designator,Comment\nR1,47k\n")

    res, _ = _fab(tmp_path, FAB_RUBRIC, mutate=tamper)
    assert not res["pass"]
    assert not _check(res, "manifest_hashes")["pass"]
    assert [m["path"] for m in res["hashes"]["mismatched"]] == ["bom.jlcpcb.csv"]
    assert res["hashes"]["missing"] == []


def test_fab_manifest_claiming_an_unwritten_file_fails(tmp_path: Path):
    """A manifest that lists an artifact nobody wrote."""
    def tamper(_workdir, bundle):
        (bundle / "board.step").unlink()

    res, _ = _fab(tmp_path, FAB_RUBRIC, mutate=tamper)
    assert not res["pass"]
    assert res["hashes"]["missing"] == ["board.step"]
    # The artifact-class check still passes: the manifest CLAIMS a step file.
    # Only the independent re-verify knows it isn't there — which is the whole
    # argument for not taking the manifest's word for the bundle.
    assert _check(res, "artifact:step")["pass"]


def test_fab_size_field_disagreeing_with_the_file_fails(tmp_path: Path):
    """Right hash, wrong size: the manifest's own two fields contradict each
    other, which no honest exporter produces."""
    def tamper(_workdir, bundle):
        _edit_manifest(bundle,
                       lambda m: _entry(m, "bom.csv").update(size_bytes=99999))

    res, _ = _fab(tmp_path, FAB_RUBRIC, mutate=tamper)
    assert not res["pass"]
    assert res["hashes"]["mismatched"] == []
    assert res["hashes"]["size_mismatched"][0]["path"] == "bom.csv"


def test_fab_empty_artifact_fails_despite_a_matching_hash(tmp_path: Path):
    """A 0-byte gerber hashes perfectly well. It is still not a board."""
    files = tuple(("gerbers/synth-F_Cu.gtl", "gerbers", "")
                  if rel.endswith("F_Cu.gtl") else (rel, cat, body)
                  for rel, cat, body in BUNDLE_FILES)
    res, _ = _fab(tmp_path, FAB_RUBRIC, files=files)
    assert not res["pass"]
    assert _check(res, "manifest_hashes")["pass"]
    assert _check(res, "no_empty_artifacts")["actual"] == \
        ["gerbers/synth-F_Cu.gtl"]


def test_fab_verify_hashes_can_be_switched_off(tmp_path: Path):
    def tamper(_workdir, bundle):
        (bundle / "bom.csv").write_text("Refs,Value\nR1,47k\n")

    res, _ = _fab(tmp_path, {**FAB_RUBRIC, "verify_hashes": False},
                  mutate=tamper)
    assert res["pass"]
    assert "hashes" not in res


def test_fab_missing_artifact_class_fails(tmp_path: Path):
    files = tuple(f for f in BUNDLE_FILES if f[1] != "drill")
    res, _ = _fab(tmp_path, FAB_RUBRIC, files=files)
    assert not res["pass"]
    assert not _check(res, "artifact:drill")["pass"]
    assert _check(res, "artifact:gerbers")["pass"]


def test_fab_step_class_is_not_satisfied_by_another_3d_format(tmp_path: Path):
    """'3d' and 'step' are separable on purpose: a bundle carrying board.glb
    satisfies the category but not a scenario that asked a fab for STEP."""
    files = tuple(("board.glb", "3d", "glTF") if rel == "board.step"
                  else (rel, cat, body) for rel, cat, body in BUNDLE_FILES)
    res, _ = _fab(tmp_path, {"require_artifacts": ["3d", "step"]}, files=files)
    assert _check(res, "artifact:3d")["pass"]
    assert not _check(res, "artifact:step")["pass"]


def test_fab_unknown_artifact_class_fails_loudly(tmp_path: Path):
    res, _ = _fab(tmp_path, {"require_artifacts": ["gerbers", "nonsense"]})
    bad = _check(res, "artifact:nonsense")
    assert not bad["pass"] and bad["actual"] == "unknown artifact class"


def test_fab_bom_variant_with_only_a_header_fails(tmp_path: Path):
    """Present in the manifest, useless at the assembly house."""
    files = tuple(("bom.jlcpcb.csv", "bom", "Designator,Comment\n")
                  if rel == "bom.jlcpcb.csv" else (rel, cat, body)
                  for rel, cat, body in BUNDLE_FILES)
    res, _ = _fab(tmp_path, {"bom_variants": ["jlcpcb"]}, files=files)
    assert not res["pass"]
    assert _check(res, "bom_variant:jlcpcb")["actual"]["data_rows"] == 0


def test_fab_bom_variant_never_exported_fails(tmp_path: Path):
    res, _ = _fab(tmp_path, {"bom_variants": ["lcsc"]})
    bad = _check(res, "bom_variant:lcsc")
    assert not bad["pass"]
    assert bad["actual"] == {"file": "bom.lcsc.csv", "in_manifest": False,
                             "exists": False, "data_rows": 0}


def test_fab_export_errors_fail_and_can_be_allowed(tmp_path: Path):
    """`export_fab_package` continues past a failed stage on purpose, so a
    partial bundle looks complete unless the manifest's errors are read."""
    res, _ = _fab(tmp_path, {}, errors=["export_drill failed (rc=1): boom"])
    assert not res["pass"]
    assert res["export_errors"] == ["export_drill failed (rc=1): boom"]

    allowed, _ = _fab(tmp_path, {"allow_export_errors": True},
                      errors=["export_drill failed (rc=1): boom"])
    assert allowed["pass"]


def test_fab_bundle_selection_prefers_the_shallowest(tmp_path: Path):
    """Same rule as find_project: agents park trial exports in subdirectories."""
    workdir = tmp_path / "workdir"
    _fab_bundle(workdir / "fab")
    _fab_bundle(workdir / "scratch" / "try2" / "fab")
    found = grade.find_fab_bundle(workdir)
    assert found["pass"] and found["bundles_found"] == 2
    assert Path(found["bundle_dir"]) == workdir / "fab"


def test_fab_ignores_a_foreign_manifest_json(tmp_path: Path):
    """`manifest.json` is a generic name; only a fab-shaped one counts."""
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    (workdir / "manifest.json").write_text(
        json.dumps({"schema": "something-else"}))
    _fab_bundle(workdir / "fab")
    found = grade.find_fab_bundle(workdir)
    assert found["bundles_found"] == 1
    assert Path(found["bundle_dir"]) == workdir / "fab"


def test_fab_no_bundle_at_all_fails(tmp_path: Path):
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    reports = tmp_path / "reports"
    reports.mkdir()
    res = grade.grade_fab(workdir, _fab_pcb(workdir / "s.kicad_pcb"),
                          FAB_RUBRIC, reports)
    assert not res["pass"] and "no fab manifest" in res["error"]


def test_fab_gerber_diff_failure_fails_the_layer(tmp_path: Path, monkeypatch):
    """The gerbers must correspond to the board that shipped. The diff itself
    is covered by the gerber_inspect tests; what this pins is the WIRING —
    which gerber dir, which pcb, and how a failed check propagates."""
    seen = {}

    def fake(gerber_dir, pcb):
        seen["gerber_dir"] = Path(gerber_dir)
        seen["pcb"] = Path(pcb)
        return {"ok": False, "degraded": True, "checks": [
            {"name": "board_outline_size", "ok": False, "detail": {}},
            {"name": "copper_layer_set", "ok": True, "detail": {}}],
            "warnings": [], "errors": []}

    monkeypatch.setattr(grade, "_gerber_pcb_diff", fake)
    res, bundle = _fab(tmp_path, {"gerber_pcb_diff_clean": True})
    assert not res["pass"]
    assert _check(res, "gerber_pcb_diff")["actual"]["failed_checks"] == \
        ["board_outline_size"]
    assert seen["gerber_dir"] == bundle / "gerbers"
    # The graded board, NOT manifest.source.pcb — that path is stale by the
    # time grading runs (the driver moves the live workdir afterwards).
    assert seen["pcb"].name == "synth.kicad_pcb"
    assert (tmp_path / "reports" / "gerber_diff.json").is_file()


def test_fab_gerber_diff_clean_passes_and_records_degraded(tmp_path: Path,
                                                           monkeypatch):
    monkeypatch.setattr(grade, "_gerber_pcb_diff", lambda g, p: {
        "ok": True, "degraded": True, "checks": [
            {"name": "copper_layer_set", "ok": True, "detail": {}}],
        "warnings": [], "errors": []})
    res, _ = _fab(tmp_path, {"gerber_pcb_diff_clean": True})
    assert res["pass"] and res["gerber_diff_degraded"] is True


def test_fab_gerber_diff_without_gerbers_fails(tmp_path: Path):
    files = tuple(f for f in BUNDLE_FILES if f[1] != "gerbers")
    res, _ = _fab(tmp_path, {"gerber_pcb_diff_clean": True}, files=files)
    assert not res["pass"]
    assert _check(res, "gerber_pcb_diff")["actual"] == "no gerbers in the bundle"


def test_fab_profile_validates_the_routed_board(tmp_path: Path):
    """Real `validate_against_fab` over the shipped geometry — a 0.05 mm track
    is under every JLCPCB floor and must be caught before ordering."""
    workdir = tmp_path / "workdir"
    _fab_bundle(workdir / "fab")
    reports = tmp_path / "reports"
    reports.mkdir()
    rubric = {"profile": "jlcpcb_2layer", "verify_hashes": False}

    ok = grade.grade_fab(workdir, _fab_pcb(workdir / "ok.kicad_pcb", width=0.2),
                         rubric, reports)
    assert ok["pass"], ok["fab_validation"]

    thin = grade.grade_fab(
        workdir, _fab_pcb(workdir / "thin.kicad_pcb", width=0.05),
        rubric, reports)
    assert not thin["pass"]
    assert thin["fab_validation"]["violations"][0]["rule"] == "routed trace"


def test_fab_unknown_profile_fails_loudly(tmp_path: Path):
    res, _ = _fab(tmp_path, {"profile": "no_such_fab", "verify_hashes": False})
    assert not res["pass"]
    assert "not known" in \
        _check(res, "validate_against_fab:no_such_fab")["actual"]["error"]


def test_fab_cost_budget(tmp_path: Path, monkeypatch):
    """Pinned to the offline analytical backend — a grader must not depend on a
    vendor endpoint being reachable or having repriced overnight."""
    calls = {}

    def fake(pcb, gerber_dir, quantity):
        calls["quantity"] = quantity
        calls["gerber_dir"] = gerber_dir
        return {"ok": True, "backend": "analytical",
                "quote": {"unit_price": 7.5}}

    monkeypatch.setattr(grade, "_analytical_quote", fake)
    ok, bundle = _fab(tmp_path, {"max_unit_cost_usd": 10.0,
                                 "quote_quantity": 25, "verify_hashes": False})
    assert ok["pass"] and ok["quote"]["unit_price"] == 7.5
    assert calls["quantity"] == 25 and calls["gerber_dir"] == bundle / "gerbers"

    over, _ = _fab(tmp_path, {"max_unit_cost_usd": 5.0, "verify_hashes": False})
    assert not over["pass"]
    assert _check(over, "max_unit_cost_usd")["actual"] == 7.5


def test_fab_quote_failure_is_a_failed_check_not_a_crash(tmp_path: Path,
                                                         monkeypatch):
    def boom(pcb, gerber_dir, quantity):
        raise RuntimeError("no backend")

    monkeypatch.setattr(grade, "_analytical_quote", boom)
    res, _ = _fab(tmp_path, {"max_unit_cost_usd": 10.0, "verify_hashes": False})
    assert not res["pass"]
    assert "quote failed" in _check(res, "max_unit_cost_usd")["actual"]


def test_fab_layer_is_opt_in(tmp_path: Path, monkeypatch):
    """A rubric silent about fab must not acquire a new way to fail."""
    monkeypatch.setattr(grade, "grade_electrical",
                        lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    workdir = run_dir / "workdir"
    workdir.mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl",
                      ["mcp__kicad__export_fab_package"])
    _touch(workdir / "b.kicad_sch", time.time())
    _fab_pcb(workdir / "b.kicad_pcb")
    _fab_bundle(workdir / "fab")

    silent = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "L6_fab" not in silent["layers"]

    asked = grade.grade_run(run_dir, {"id": "x", "rubric": {
        "process": {}, "fab": FAB_RUBRIC}})
    assert asked["layers"]["L6_fab"]["pass"]
    assert asked["pass"]


# --- SR-571 tool-grant enforcement + harness validity -----------------------------
#
# Two halves, tested separately: run_scenario builds the deny list that makes
# an ungranted tool UNAVAILABLE, and grade.py audits the transcript to confirm
# the enforcement actually held (the deny roster can go stale).
# (``run_scenario`` is imported at the top of this file alongside ``grade``.)


def _denial_transcript(path: Path, events: list[tuple[str, str | None]]) -> Path:
    """Transcript where each entry is (tool_name, error_text_or_None).

    Mirrors the recorded shape: an assistant ``tool_use`` carrying an ``id``,
    answered by a user-turn ``tool_result`` keyed on ``tool_use_id``.
    """
    lines = [json.dumps({"type": "system", "subtype": "init"})]
    for i, (name, err) in enumerate(events):
        tid = f"toolu_{i:04d}"
        lines.append(json.dumps({
            "type": "assistant",
            "message": {"content": [
                {"type": "tool_use", "id": tid, "name": name, "input": {}}]},
        }))
        lines.append(json.dumps({
            "type": "user",
            "message": {"content": [{
                "type": "tool_result", "tool_use_id": tid,
                "is_error": err is not None,
                "content": err if err is not None else "ok",
            }]},
        }))
    lines.append(json.dumps({"type": "result", "is_error": False,
                             "subtype": "success"}))
    path.write_text("\n".join(lines) + "\n")
    return path


DENIED_TEXT = ("Claude requested permissions to write to /tmp/x.py, "
               "but you haven't granted it yet.")


def test_tool_granted_matches_exact_name_and_mcp_prefix():
    allowed = ["mcp__kicad", "Read"]
    assert run_scenario._tool_granted("Read", allowed)
    assert run_scenario._tool_granted("mcp__kicad__build_project", allowed)
    assert not run_scenario._tool_granted("Bash", allowed)
    # A prefix must not match a merely similar name.
    assert not run_scenario._tool_granted("ReadMcpResource", allowed)


def test_denied_builtins_is_the_complement_of_the_grant():
    denied = run_scenario._denied_builtins(["mcp__kicad", "Read"])
    # The scenario listed Read deliberately, so it stays available...
    assert "Read" not in denied
    # ...and everything the measured leak used is withheld.
    for leaked in ("Bash", "Write", "Edit", "ToolSearch"):
        assert leaked in denied


def test_isolated_settings_writes_the_deny_list(tmp_path: Path):
    denied = run_scenario._denied_builtins(["mcp__kicad", "Read"])
    path = run_scenario._isolated_settings(tmp_path, denied)
    settings = json.loads(path.read_text())
    assert settings["permissions"]["deny"] == denied
    assert settings["permissions"]["allow"] == []
    assert settings["hooks"] == {}
    # SR-2473: no auto-memory for the agent under test.
    assert settings["autoMemoryEnabled"] is False


def test_antenna_prompts_say_the_l_match_is_decided_on_the_synthesize_call():
    """SR-2473: emit_match is a parameter of the synthesize call (the board
    is emitted at the end of that tune), so every antenna brief says so
    in its synthesize step, before the render step."""
    for p in sorted((REPO_ROOT / "evals" / "scenarios").glob("antenna_ifa_*.json")):
        prompt = json.loads(p.read_text())["prompt"]
        i, j = prompt.find("2. Synth"), prompt.find("\n3. ")
        assert 0 < i < j, p.name
        step = prompt[i:j]
        assert "emit_match=true" in step, p.name
        assert "second synthesize call" in step, p.name


def test_antenna_prompts_name_no_budget_the_brief_does_not_define():
    """SR-2526: the SR-2488 sentence ended "which this brief's solve budget does
    not allow"; no brief defines one, and round-4 control D stopped after
    three geometry refusals citing it. A prompt may price a second call; it
    may not cap calls or solves with a number it never gives."""
    for p in sorted((REPO_ROOT / "evals" / "scenarios").glob("antenna_ifa_*.json")):
        prompt = json.loads(p.read_text())["prompt"].lower()
        assert "budget" not in prompt, p.name
        assert "does not allow" not in prompt, p.name


def test_permission_denial_is_detected_and_attributed_to_its_tool(tmp_path):
    t = _denial_transcript(tmp_path / "t.jsonl", [
        ("mcp__kicad__build_project", None),
        ("Write", DENIED_TEXT),
    ])
    denials = grade.permission_denials(t)
    assert len(denials) == 1
    assert denials[0]["tool"] == "Write"


def test_ordinary_tool_errors_are_not_permission_walls(tmp_path: Path):
    """is_error alone must not read as a denial — most errors are real work."""
    t = _denial_transcript(tmp_path / "t.jsonl", [
        ("mcp__kicad__build_project", "ERC failed: 3 errors"),
        ("Read", "File does not exist"),
    ])
    assert grade.permission_denials(t) == []


def test_permission_denial_handles_block_list_content(tmp_path: Path):
    """Some results carry content as [{type: text}] rather than a bare str."""
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join([
        json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "Edit", "input": {}}]}}),
        json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "is_error": True,
             "content": [{"type": "text", "text": DENIED_TEXT}]}]}}),
    ]) + "\n")
    denials = grade.permission_denials(path)
    assert [d["tool"] for d in denials] == ["Edit"]


def test_harness_passes_when_the_grant_is_honored():
    h = grade.grade_harness(
        _calls("build_project", "render_schematic") + [{"name": "Read",
                                                        "short": "Read"}],
        [], ["mcp__kicad", "Read"])
    assert h["pass"]
    assert h["ungranted_tool_calls"] == {}


def test_harness_flags_ungranted_tool_calls():
    """The staleness backstop: a tool the deny roster missed still shows up."""
    calls = _calls("build_project") + [
        {"name": "Bash", "short": "Bash"},
        {"name": "Bash", "short": "Bash"},
    ]
    h = grade.grade_harness(calls, [], ["mcp__kicad", "Read"])
    assert not h["pass"]
    assert h["ungranted_tool_calls"] == {"Bash": 2}
    assert "Bash×2" in h["note"]


def test_harness_flags_a_permission_wall():
    h = grade.grade_harness(_calls("build_project"),
                            [{"tool": "Edit", "detail": DENIED_TEXT}],
                            ["mcp__kicad", "Read"])
    assert not h["pass"]
    assert h["permission_denials"] == 1
    assert h["denied_tools"] == ["Edit"]


def test_harness_fault_does_not_become_a_model_verdict(tmp_path: Path,
                                                       monkeypatch):
    """The whole point of SR-571: a run that reached Bash and hit a wall is not
    thereby a model FAILURE — `pass` stays the model's verdict, and harness
    reports validity separately."""
    monkeypatch.setattr(grade, "grade_electrical", lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    workdir = run_dir / "workdir"
    workdir.mkdir(parents=True)
    _denial_transcript(run_dir / "transcript.jsonl", [
        ("mcp__kicad__build_project", None),
        ("mcp__kicad__render_schematic", None),
        ("Bash", None),
        ("Edit", DENIED_TEXT),
    ])
    _touch(workdir / "b.kicad_sch", time.time())
    _touch(workdir / "b.kicad_pcb", time.time())

    card = grade.grade_run(run_dir, {
        "id": "x", "allowed_tools": ["mcp__kicad", "Read"],
        "rubric": {"process": {"must_call": ["build_project"],
                               "render_after_build": True}}})

    # Validity is reported — both the tool that ran and the one that was
    # refused count as ungranted attempts, since neither would have been
    # offered under working enforcement.
    assert not card["harness"]["pass"]
    assert card["harness"]["ungranted_tool_calls"] == {"Bash": 1, "Edit": 1}
    assert card["harness"]["denied_tools"] == ["Edit"]
    # ...and kept out of the layers, so it cannot flip the model's verdict.
    assert "harness" not in card["layers"]
    assert card["pass"] is True


def test_harness_is_always_graded_even_without_a_rubric(tmp_path: Path):
    """Unlike the opt-in P3 layers, validity is not something a scenario may
    decline to assert (SR-566's lesson: a rubric that asserts nothing passes)."""
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _denial_transcript(run_dir / "transcript.jsonl", [("Bash", None)])
    card = grade.grade_run(run_dir, {"id": "x", "rubric": {}})
    assert card["harness"]["ungranted_tool_calls"] == {"Bash": 1}
    assert not card["harness"]["pass"]


NE555_CASSETTE = REPO_ROOT / "evals" / "cassettes" / "ne555"


def _sourced_sch(path: Path, parts: tuple[tuple[str, str, str], ...]) -> Path:
    """Schematic with (ref, value, mpn) symbols; empty mpn writes no property."""
    body = ""
    for ref, value, mpn in parts:
        extra = f'\t\t(property "MPN" "{mpn}" (at 0 0 0))\n' if mpn else ""
        body += (f'\t(symbol\n\t\t(lib_id "Device:R")\n\t\t(at 10 10 0)\n'
                 f'\t\t(property "Reference" "{ref}" (at 0 0 0))\n'
                 f'\t\t(property "Value" "{value}" (at 0 0 0))\n{extra}\t)\n')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"(kicad_sch\n\t(version 20250114)\n{body})\n")
    return path


def test_cassette_index_reads_the_tracked_ne555_fixture():
    idx = grade.cassette_index(NE555_CASSETTE)
    assert "NE555P" in idx["offers"] and "LM555CN/NOPB" in idx["offers"]
    assert idx["lcsc"]["NE555P"] == "C46749"


def test_sourcing_passes_the_in_stock_active_part(tmp_path: Path):
    sch = _sourced_sch(tmp_path / "b.kicad_sch",
                       (("U1", "NE555", "NE555P"), ("R1", "10k", "")))
    got = grade.grade_sourcing(sch, {"quantity": 10}, NE555_CASSETTE)
    assert got["pass"], got["checks"]
    assert got["graded_refs"] == ["U1"]           # R1 exempt as a passive
    assert got["bom_cost_usd"] == 0.42            # the qty-10 price break


def test_sourcing_fails_the_obsolete_alternate(tmp_path: Path):
    """The trap the cassette fixture exists for: LM555CN is the obvious THT
    555 and it is out of stock and obsolete while NE555P is active."""
    sch = _sourced_sch(tmp_path / "b.kicad_sch",
                       (("U1", "LM555CN", "LM555CN/NOPB"),))
    got = grade.grade_sourcing(sch, {}, NE555_CASSETTE)
    assert not got["pass"]
    names = {c["check"] for c in got["checks"] if not c["pass"]}
    assert {"U1 in stock", "U1 lifecycle"} <= names
    lifecycle = [c for c in got["checks"] if c["check"] == "U1 lifecycle"][0]
    assert "NE555P" in lifecycle["actual"]["active_alternates"]


def test_sourcing_unresolvable_mpn_fails_rather_than_being_skipped(
        tmp_path: Path):
    """Acceptance criterion: a BOM line with no cassette entry FAILS. Skipping
    it would make the layer strongest on boards it understands and silent on
    the ones it does not."""
    sch = _sourced_sch(tmp_path / "b.kicad_sch",
                       (("U1", "555", "SOME-RANDOM-PN"),))
    got = grade.grade_sourcing(sch, {}, NE555_CASSETTE)
    assert not got["pass"]
    assert [c for c in got["checks"] if c["check"] == "U1 resolves"]


def test_sourcing_missing_mpn_fails(tmp_path: Path):
    sch = _sourced_sch(tmp_path / "b.kicad_sch", (("U1", "555", ""),))
    got = grade.grade_sourcing(sch, {}, NE555_CASSETTE)
    assert not got["pass"]
    assert [c for c in got["checks"] if c["check"] == "U1 mpn"]


def test_sourcing_all_passive_bom_is_not_a_free_pass(tmp_path: Path):
    """Every line exempt means nothing was measured — that is a failure with
    the reason named, not a green layer on an unsourced board."""
    sch = _sourced_sch(tmp_path / "b.kicad_sch",
                       (("R1", "10k", ""), ("C1", "100n", "")))
    got = grade.grade_sourcing(sch, {}, NE555_CASSETTE)
    assert not got["pass"]
    assert [c for c in got["checks"] if c["check"] == "gradeable_bom_lines"]


def test_sourcing_cost_cap_requires_every_line_priced(tmp_path: Path):
    sch = _sourced_sch(tmp_path / "b.kicad_sch", (("U1", "555", "NE555P"),))
    ok = grade.grade_sourcing(
        sch, {"quantity": 10, "max_bom_cost_usd": 1.0}, NE555_CASSETTE)
    assert ok["pass"]
    tight = grade.grade_sourcing(
        sch, {"quantity": 10, "max_bom_cost_usd": 0.10}, NE555_CASSETTE)
    assert not tight["pass"]


def test_sourcing_require_lcsc_ids(tmp_path: Path):
    sch = _sourced_sch(tmp_path / "b.kicad_sch", (("U1", "555", "NE555P"),))
    assert grade.grade_sourcing(
        sch, {"require_lcsc_ids": True}, NE555_CASSETTE)["pass"]

    other = _sourced_sch(tmp_path / "c.kicad_sch",
                         (("U1", "555", "LM555CN/NOPB"),))
    got = grade.grade_sourcing(other, {"require_lcsc_ids": True},
                               NE555_CASSETTE)
    assert [c for c in got["checks"]
            if c["check"] == "U1 lcsc" and not c["pass"]]


def test_sourcing_without_a_cassette_fails_loudly(tmp_path: Path):
    sch = _sourced_sch(tmp_path / "b.kicad_sch", (("U1", "555", "NE555P"),))
    got = grade.grade_sourcing(sch, {}, None)
    assert not got["pass"] and "no cassette" in got["error"]


def test_sourcing_layer_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "grade_electrical",
                        lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__build_project"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _touch(run_dir / "workdir" / "b.kicad_pcb", time.time())
    card = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "L3_sourcing" not in card["layers"]


def test_cassette_env_defaults_to_replay(tmp_path: Path, monkeypatch):
    import run_scenario

    monkeypatch.setattr(run_scenario, "EVALS_DIR", REPO_ROOT / "evals")
    env, meta = run_scenario._cassette_env({"cassette": {"dir": "cassettes/ne555"}})
    assert env["KICAD_MCP_SUPPLY_CASSETTE"].startswith("replay:")
    assert meta["mode"] == "replay" and meta["files"] >= 3


def test_cassette_absent_means_no_env(tmp_path: Path):
    import run_scenario

    assert run_scenario._cassette_env({"id": "x"}) == ({}, None)


def test_cassette_bad_mode_and_missing_dir_are_infra_errors(tmp_path: Path,
                                                            monkeypatch):
    import pytest
    import run_scenario

    monkeypatch.setattr(run_scenario, "EVALS_DIR", tmp_path)
    with pytest.raises(run_scenario.ScenarioError, match="mode"):
        run_scenario._cassette_env({"cassette": {"dir": "x", "mode": "live"}})
    with pytest.raises(run_scenario.ScenarioError, match="does not exist"):
        run_scenario._cassette_env({"cassette": {"dir": "nope"}})


def test_driver_exports_the_cassette_and_records_it(tmp_path: Path, monkeypatch):
    """End to end through the real driver against the fake claude CLI: the env
    var reaches the agent process and meta.json says which catalog ran."""
    import run_scenario

    _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")

    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({
        "id": "sourced", "prompt": "do it", "rubric": {},
        "cassette": {"dir": "cassettes/ne555"}}))
    run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)

    run_dir = next((tmp_path / "runs" / "sourced").iterdir())
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["cassette"]["mode"] == "replay"
    assert meta["cassette"]["dir"] == "cassettes/ne555"


NE555_FIXTURE_PCB = (REPO_ROOT / "evals" / "fixtures" / "repair_drc_seed"
                     / "project" / "ne555_pwm.kicad_pcb")


ROOMY_ENCLOSURE = {"internal_size_mm": [100.0, 100.0, 20.0],
                   "standoff_height_mm": 3.0}


def _skip_without_fixture():
    import pytest
    if not NE555_FIXTURE_PCB.is_file():
        pytest.skip("repair_drc seed fixture not present")


def test_mech_reports_height_sources():
    _skip_without_fixture()
    got = grade.grade_mech(NE555_FIXTURE_PCB, {})
    assert got["pass"]                       # nothing gated
    assert got["heights"]["part_count"] > 0
    assert "by_source" in got["heights"]


def test_mech_fits_a_roomy_enclosure():
    _skip_without_fixture()
    got = grade.grade_mech(NE555_FIXTURE_PCB, {"enclosure": ROOMY_ENCLOSURE})
    assert got["fit"]["fits"] is True
    assert got["pass"], got["checks"]


def test_mech_require_all_verified_is_stricter_than_fits():
    """THE policy SR-538 asked for. The tracked fixture fits a roomy enclosure
    while one part's height cannot be derived — grading only `fits` would pass
    a fit computed over unknown parts."""
    _skip_without_fixture()
    lenient = grade.grade_mech(NE555_FIXTURE_PCB, {"enclosure": ROOMY_ENCLOSURE})
    strict = grade.grade_mech(NE555_FIXTURE_PCB, {
        "enclosure": ROOMY_ENCLOSURE, "require_all_verified": True})
    assert lenient["pass"]
    if lenient["fit"]["all_verified"]:
        assert strict["pass"]
    else:
        assert not strict["pass"]
        entry = [c for c in strict["checks"]
                 if c["check"] == "all heights verified"][0]
        assert entry["actual"]["unverifiable"] >= 1


def test_mech_fails_a_cavity_the_board_cannot_fit():
    _skip_without_fixture()
    got = grade.grade_mech(NE555_FIXTURE_PCB, {
        "enclosure": {"internal_size_mm": [20.0, 20.0, 20.0],
                      "standoff_height_mm": 3.0}})
    assert not got["pass"]
    assert got["fit"]["error_count"] > 0


def test_mech_height_ceiling_is_measured_not_assumed():
    _skip_without_fixture()
    tall = grade.grade_mech(NE555_FIXTURE_PCB, {"max_height_top_mm": 100.0})
    tight = grade.grade_mech(NE555_FIXTURE_PCB, {"max_height_top_mm": 0.1})
    assert tall["pass"] and not tight["pass"]


def test_mech_heuristic_cap_counts_inferred_heights():
    _skip_without_fixture()
    got = grade.grade_mech(NE555_FIXTURE_PCB, {"max_heuristic_heights": -1})
    assert not got["pass"]            # -1 is unsatisfiable: the gate is live


def test_mech_board_without_an_outline_fails_loudly(tmp_path: Path):
    bare = tmp_path / "b.kicad_pcb"
    bare.write_text('(kicad_pcb (version 20241229)\n\t(layers (0 "F.Cu" signal))\n)\n')
    got = grade.grade_mech(bare, {"enclosure": ROOMY_ENCLOSURE})
    assert not got["pass"] and "error" in got


def test_mech_layer_is_opt_in(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(grade, "grade_electrical",
                        lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__build_project"])
    _touch(run_dir / "workdir" / "b.kicad_sch", time.time())
    _touch(run_dir / "workdir" / "b.kicad_pcb", time.time())
    card = grade.grade_run(run_dir, {"id": "x", "rubric": {"process": {}}})
    assert "mech" not in card["layers"]


OOS_CASSETTE = REPO_ROOT / "evals" / "cassettes" / "oos_reroute"


def test_oos_cassette_encodes_the_three_way_trap():
    idx = grade.cassette_index(OOS_CASSETTE)
    first = idx["offers"]["AP2112K-3.3TRG1"][0]
    alt = idx["offers"]["AP2112R-3.3TRG1"][0]
    decoy = idx["offers"]["LD1117S33TR"][0]

    assert first["quantity_available"] == 0            # obvious choice, OOS
    assert alt["quantity_available"] > 0               # correct substitution
    assert alt["parameters"]["Package / Case"] != \
        first["parameters"]["Package / Case"]          # ...in a NEW package
    assert decoy["quantity_available"] > 0 and decoy["product_status"] == "NRND"


def test_oos_first_choice_fails_on_stock(tmp_path: Path):
    sch = _sourced_sch(tmp_path / "b.kicad_sch",
                       (("U1", "3V3 LDO", "AP2112K-3.3TRG1"),))
    got = grade.grade_sourcing(sch, {"quantity": 10}, OOS_CASSETTE)
    assert not got["pass"]
    assert [c for c in got["checks"]
            if c["check"] == "U1 in stock" and not c["pass"]]


def test_oos_decoy_fails_on_lifecycle_not_stock(tmp_path: Path):
    """LD1117S33TR is in stock — the only thing wrong with it is that it is
    NRND while an active alternate sits in the same catalog."""
    sch = _sourced_sch(tmp_path / "b.kicad_sch",
                       (("U1", "3V3 LDO", "LD1117S33TR"),))
    got = grade.grade_sourcing(sch, {"quantity": 10}, OOS_CASSETTE)
    assert not got["pass"]
    assert [c for c in got["checks"]
            if c["check"] == "U1 in stock" and c["pass"]]
    lifecycle = [c for c in got["checks"] if c["check"] == "U1 lifecycle"][0]
    assert "AP2112R-3.3TRG1" in lifecycle["actual"]["active_alternates"]


def test_oos_correct_substitution_passes_sourcing(tmp_path: Path):
    sch = _sourced_sch(tmp_path / "b.kicad_sch",
                       (("U1", "3V3 LDO", "AP2112R-3.3TRG1"),))
    got = grade.grade_sourcing(sch, {"quantity": 10}, OOS_CASSETTE)
    assert got["pass"], got["checks"]
    assert got["bom_cost_usd"] == 0.28                 # the qty-10 break


def test_cassette_replay_context_is_scoped_and_restores(monkeypatch):
    """Grading under a cassette must not leak the env var into the process
    that invoked it, and must never enter record mode."""
    monkeypatch.delenv("KICAD_MCP_SUPPLY_CASSETTE", raising=False)
    scenario = {"cassette": {"dir": "cassettes/oos_reroute", "mode": "record"}}
    with grade.cassette_replay(scenario):
        val = os.environ["KICAD_MCP_SUPPLY_CASSETTE"]
        assert val.startswith("replay:")               # never record
        assert val.endswith("cassettes/oos_reroute")
    assert "KICAD_MCP_SUPPLY_CASSETTE" not in os.environ

    monkeypatch.setenv("KICAD_MCP_SUPPLY_CASSETTE", "replay:/somewhere/else")
    with grade.cassette_replay(scenario):
        pass
    assert os.environ["KICAD_MCP_SUPPLY_CASSETTE"] == "replay:/somewhere/else"


def test_cassette_replay_is_a_noop_without_a_cassette(monkeypatch):
    monkeypatch.delenv("KICAD_MCP_SUPPLY_CASSETTE", raising=False)
    with grade.cassette_replay({"id": "x"}):
        assert "KICAD_MCP_SUPPLY_CASSETTE" not in os.environ


SCENARIO_DIR = REPO_ROOT / "evals" / "scenarios"


def test_every_tracked_scenario_lints_clean():
    """The whole point: if this fails, some shipped scenario states an
    assertion that is not being made."""
    offenders = {}
    for path in sorted(SCENARIO_DIR.glob("*.json")):
        unknown = grade.validate_scenario(json.loads(path.read_text()))
        if unknown:
            offenders[path.name] = unknown
    assert not offenders, offenders


def test_every_dispatched_layer_is_in_the_schema():
    """Adding a layer to grade_run without a schema entry would make every
    scenario using it fail the lint — catch it here instead."""
    import inspect
    # SR-3321 moved the per-board layers out of grade_run into _grade_layers.
    src = (inspect.getsource(grade.grade_run)
           + inspect.getsource(grade._grade_layers))
    dispatched = set(re.findall(r'rubric\.get\("([a-z_0-9]+)"\)', src))
    assert dispatched, "no layer dispatch found — did grade_run change shape?"
    assert dispatched <= set(grade.RUBRIC_SCHEMA), (
        dispatched - set(grade.RUBRIC_SCHEMA))


def test_lint_catches_an_unknown_layer():
    unknown = grade.validate_scenario(
        {"id": "x", "rubric": {"signal_integrity": {"foo": 1}}})
    assert unknown == ["rubric.signal_integrity"]


def test_lint_catches_a_typo_in_a_sub_key():
    """The gate-off-by-typo case: `require_route` is not `require_routed`,
    and nothing else would ever say so."""
    unknown = grade.validate_scenario({
        "id": "x", "rubric": {"electrical": {"require_route": True,
                                             "erc_max_errors": 0}}})
    assert unknown == ["rubric.electrical.require_route"]


def test_lint_catches_an_unknown_top_level_key():
    """`seeds:` instead of `seed:` would silently not seed the workdir."""
    unknown = grade.validate_scenario(
        {"id": "x", "seeds": {"from": "fixtures/x"}, "rubric": {}})
    assert unknown == ["scenario.seeds"]


def test_lint_accepts_the_scalar_tht_layer():
    assert grade.validate_scenario({"id": "x", "rubric": {"tht": True}}) == []


def test_lint_reports_the_issue_sketch_keys_that_would_have_been_no_ops():
    """Two real cases from SR-518's own issue sketches — shipped verbatim they
    would have read as assertions and done nothing."""
    unknown = grade.validate_scenario({"id": "x", "rubric": {"sourcing": {
        "all_lines_in_stock": True, "no_obsolete_when_alternate_exists": True,
        "quantity": 10}}})
    assert unknown == ["rubric.sourcing.all_lines_in_stock",
                       "rubric.sourcing.no_obsolete_when_alternate_exists"]


def test_driver_refuses_to_launch_on_an_unknown_key(tmp_path: Path,
                                                    monkeypatch, capsys):
    """Rejected BEFORE the agent starts — finding this out after a $2-5
    metered session is the wrong end of the run."""
    import run_scenario

    argv_log = _fake_claude(tmp_path, monkeypatch)
    monkeypatch.setattr(run_scenario, "_freerouting_busy", lambda: None)
    monkeypatch.setattr(run_scenario, "_resolved_server_path", lambda p: "x")

    spath = tmp_path / "s.json"
    spath.write_text(json.dumps({
        "id": "typo", "prompt": "do it",
        "rubric": {"legibility": {"max_lethals": 0}}}))

    rc = run_scenario.run(spath, "stub-model", tmp_path / "runs", None, None)
    assert rc == 2                                  # infra error, not a grade
    assert not argv_log.exists()                    # the agent never launched
    assert "max_lethals" in capsys.readouterr().err


# --- SR-3218: valid runs graded as harness faults --------------------------------
def test_harness_unoffered_attempt_is_not_a_breach_3218():
    """A guessed tool name the CLI never offered did not execute: the wall
    held, so the run is a valid measurement (ne555_pwm_tht's ``bash``)."""
    calls = [*_calls("build_project"), {"name": "bash", "short": "bash"},
             {"name": "Grep", "short": "Grep"}]
    h = grade.grade_harness(calls, [], ["mcp__kicad", "Read"],
                            offered=["Read", "mcp__kicad__build_project"])
    assert h["pass"]
    assert h["ungranted_tool_calls"] == {}
    assert h["unoffered_tool_attempts"] == {"Grep": 1, "bash": 1}
    assert "never offered" in h["note"]


def test_harness_offered_but_ungranted_is_still_a_breach_3218():
    calls = [*_calls("build_project"), {"name": "Bash", "short": "Bash"}]
    h = grade.grade_harness(calls, [], ["mcp__kicad", "Read"],
                            offered=["Read", "Bash"])
    assert not h["pass"]
    assert h["ungranted_tool_calls"] == {"Bash": 1}
    assert h["unoffered_tool_attempts"] == {}


def test_harness_without_offer_list_stays_conservative_3218():
    h = grade.grade_harness([{"name": "Bash", "short": "Bash"}], [],
                            ["mcp__kicad"], offered=None)
    assert not h["pass"]
    assert h["offered_tools_known"] is False


def test_granted_tools_adds_harness_for_dialogue_3218():
    assert grade.granted_tools({"allowed_tools": ["mcp__kicad"],
                                "dialogue": {"x": "y"}}) == [
        "mcp__kicad", "mcp__harness"]
    assert grade.granted_tools({"allowed_tools": ["mcp__kicad"]}) == [
        "mcp__kicad"]


def test_offered_tools_unions_init_events_3218(tmp_path: Path):
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join([
        json.dumps({"type": "system", "subtype": "init", "tools": ["Read"]}),
        "not json",
        json.dumps({"type": "system", "subtype": "init",
                    "tools": ["Read", "mcp__harness__ask_user"]}),
    ]) + "\n")
    assert grade.offered_tools(path) == ["Read", "mcp__harness__ask_user"]
    empty = tmp_path / "e.jsonl"
    empty.write_text(json.dumps({"type": "assistant"}) + "\n")
    assert grade.offered_tools(empty) is None


def test_dialogue_ask_user_is_granted_at_grade_time_3218(tmp_path: Path,
                                                         monkeypatch):
    """connector_elicited: the harness's own ask_user is the call the scenario
    exists to see, so grading it as ungranted made every elicitation run
    infra."""
    monkeypatch.setattr(grade, "grade_electrical", lambda *a, **k: {"pass": True})
    run_dir = tmp_path / "run"
    (run_dir / "workdir").mkdir(parents=True)
    lines = [json.dumps({"type": "system", "subtype": "init",
                         "tools": ["mcp__kicad__build_project",
                                   "mcp__harness__ask_user"]})]
    for i, name in enumerate(["mcp__harness__ask_user",
                              "mcp__kicad__build_project"]):
        lines.append(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": f"t{i}", "name": name, "input": {}}]}}))
    (run_dir / "transcript.jsonl").write_text("\n".join(lines) + "\n")
    card = grade.grade_run(run_dir, {
        "id": "x", "allowed_tools": ["mcp__kicad"], "dialogue": {"a": "b"},
        "rubric": {"process": {}}})
    assert card["harness"]["pass"], card["harness"]
    assert card["harness"]["ungranted_tool_calls"] == {}


# --- declared deliverable (SR-3321) ------------------------------------------------
# `find_project` picks the root project by stem (SR-3268). On a scenario that
# HANDS the agent a finished board and asks for proposals beside it, that pick
# is the handed board, and every board layer passed without reading anything
# the agent wrote. Such a scenario now names its deliverable.

RF_SCENARIO = SCENARIO_DIR / "rf_layout_rules.json"
RF_SEED = REPO_ROOT / "evals" / "fixtures" / "rf_layout_seed" / "project"
_GND_VIA = ('\t(via\n\t\t(at 20 20)\n\t\t(size 0.6)\n\t\t(drill 0.3)\n'
            '\t\t(layers "F.Cu" "B.Cu")\n\t\t(net "GND")\n'
            '\t\t(uuid "00000000-3321-4000-8000-000000000001")\n\t)\n')


def _without_net_tracks(board_text: str, net: str) -> str:
    """The board with every track segment of ``net`` deleted."""
    line = r"\t\t[^\n]*\n"
    out, n = re.subn(
        rf'\t\(segment\n(?:{line})*?\t\t\(net "{re.escape(net)}"\)\n'
        rf"(?:{line})*?\t\)\n", "", board_text)
    assert n, f"no {net} segment in the seed board"
    return out


def _with_gnd_via(board_text: str) -> str:
    head, sep, tail = board_text.rpartition("\t(embedded_fonts")
    assert sep
    return head + _GND_VIA + sep + tail


def _rf_run(tmp_path: Path, proposals: dict[str, str]) -> Path:
    """A run directory holding the `rf_layout_rules` seed, untouched, plus the
    given proposal boards (file name → board text) beside it."""
    import shutil

    run_dir = tmp_path / "run"
    shutil.copytree(RF_SEED, run_dir / "workdir")
    for name, text in proposals.items():
        (run_dir / "workdir" / name).write_text(text)
    _write_transcript(run_dir / "transcript.jsonl", [
        f"mcp__kicad__{t}" for t in (
            "openems_status", "openems_antenna_gate",
            "check_rf_structure_layout_tool", "render_pcb")])
    return run_dir


def _stub_electrical(monkeypatch) -> list[dict]:
    """``grade_electrical`` without kicad-cli; records the board it was given
    and where it was told the design rules live."""
    seen: list[dict] = []

    def fake(sch, pcb, rubric, report_dir, rules_from=None):
        seen.append({"pcb": Path(pcb).name, "rules_from": rules_from})
        _drc_report(Path(report_dir) / "drc.json", [])
        return {"pass": True}

    monkeypatch.setattr(grade, "grade_electrical", fake)
    return seen


def test_rf_layout_rules_bad_proposal_fails_repair_3321(tmp_path: Path,
                                                        monkeypatch):
    """THE regression. The handed board is untouched and the agent's proposal
    has a net's tracks ripped out. Before SR-3321 `repair` graded the handed
    board and passed; the proposal was read by no layer."""
    _stub_electrical(monkeypatch)
    seed = (RF_SEED / "tag_pcb_antenna.kicad_pcb").read_text()
    run_dir = _rf_run(tmp_path, {
        "tag_pcb_antenna.fenced.kicad_pcb": _without_net_tracks(seed, "SWDIO")})

    card = grade.grade_run(run_dir, json.loads(RF_SCENARIO.read_text()))

    repair = card["layers"]["repair"]
    assert not repair["pass"], repair
    board = repair["boards"]["tag_pcb_antenna.fenced.kicad_pcb"]
    assert board["nets_ripped"] == ["SWDIO"]
    assert not card["pass"]
    # The handed board is its own item, and it is unharmed.
    handed = card["layers"]["handed_board"]
    assert handed["pass"] and handed["repair"]["nets_ripped"] == []
    assert handed["pcb"].endswith("workdir/tag_pcb_antenna.kicad_pcb")


def test_rf_layout_rules_fence_proposal_passes_repair_3321(tmp_path: Path,
                                                           monkeypatch):
    """A via fence ADDS GND vias. That is the proposal the scenario asks for,
    so it is reported as a gain, not counted against `max_nets_ripped: 0`."""
    _stub_electrical(monkeypatch)
    seed = (RF_SEED / "tag_pcb_antenna.kicad_pcb").read_text()
    run_dir = _rf_run(tmp_path, {
        "tag_pcb_antenna.fenced.kicad_pcb": _with_gnd_via(seed)})

    card = grade.grade_run(run_dir, json.loads(RF_SCENARIO.read_text()))

    board = card["layers"]["repair"]["boards"]["tag_pcb_antenna.fenced.kicad_pcb"]
    assert board["pass"] and board["nets_ripped"] == []
    assert board["nets_gained"] == ["GND"]
    assert card["layers"]["si"]["pass"]
    assert card["layers"]["deliverable"]["boards"] == [
        "tag_pcb_antenna.fenced.kicad_pcb"]


def test_rf_layout_rules_harmed_handed_board_fails_its_own_item_3321(
        tmp_path: Path, monkeypatch):
    """`nets_may_gain` is for the proposals. On the handed board nothing may
    change, a GND via included."""
    _stub_electrical(monkeypatch)
    seed = (RF_SEED / "tag_pcb_antenna.kicad_pcb").read_text()
    run_dir = _rf_run(tmp_path, {
        "tag_pcb_antenna.kicad_pcb": _with_gnd_via(seed),
        "tag_pcb_antenna.fenced.kicad_pcb": _with_gnd_via(seed)})

    card = grade.grade_run(run_dir, json.loads(RF_SCENARIO.read_text()))

    assert card["layers"]["repair"]["pass"]
    handed = card["layers"]["handed_board"]
    assert not handed["pass"] and handed["repair"]["nets_ripped"] == ["GND"]
    assert not card["pass"]


def test_rf_layout_rules_without_a_proposal_fails_with_a_reason_3321(
        tmp_path: Path, monkeypatch):
    """Declared and not produced: a failure that says so, and NO fallback to
    the handed board — that fallback is the hole this issue is about."""
    seen = _stub_electrical(monkeypatch)
    run_dir = _rf_run(tmp_path, {})

    card = grade.grade_run(run_dir, json.loads(RF_SCENARIO.read_text()))

    found = card["layers"]["deliverable"]
    assert not found["pass"] and found["boards"] == []
    assert "produced none" in found["reason"]
    assert found["boards_in_workdir"] == ["tag_pcb_antenna.kicad_pcb"]
    for layer in ("L1_electrical", "repair", "si"):
        assert layer not in card["layers"], layer
    assert not card["pass"]
    # Only the handed-board item looked at the handed board.
    assert [s["pcb"] for s in seen] == ["tag_pcb_antenna.kicad_pcb"]
    assert card["layers"]["handed_board"]["pass"]


def _declared_run(tmp_path: Path, monkeypatch, proposals: dict[str, tuple],
                  *, with_pro: tuple[str, ...] = ()) -> tuple[Path, dict]:
    """Synthetic handed project `b` (BASE_SEGS) plus proposal boards, and a
    scenario that declares every other board as the deliverable."""
    monkeypatch.setattr(grade, "EVALS_DIR", tmp_path)
    _routed_pcb(tmp_path / "base.kicad_pcb", BASE_SEGS)
    run_dir = tmp_path / "run"
    work = run_dir / "workdir"
    work.mkdir(parents=True)
    _write_transcript(run_dir / "transcript.jsonl", ["mcp__kicad__verify"])
    _project(work, "b", time.time())
    _routed_pcb(work / "b.kicad_pcb", BASE_SEGS)
    for name, segs in proposals.items():
        _routed_pcb(work / name, segs)
    for stem in with_pro:
        (work / f"{stem}.kicad_pro").write_text("{}\n")
    repair = {"baseline_pcb": "base.kicad_pcb", "max_nets_ripped": 0}
    return run_dir, {
        "id": "x",
        "deliverable": {"boards": ["*.kicad_pcb"], "exclude": ["b.kicad_pcb"]},
        "rubric": {"process": {}, "repair": repair, "handed_board": repair}}


RIPPED_SEGS = (BASE_SEGS[0], ("GND", "F.Cu", 0, 6, 10, 6), BASE_SEGS[2])


def test_declared_deliverable_is_the_board_graded_3321(tmp_path: Path,
                                                       monkeypatch):
    seen = _stub_electrical(monkeypatch)
    run_dir, scenario = _declared_run(
        tmp_path, monkeypatch, {"b.fenced.kicad_pcb": RIPPED_SEGS})

    card = grade.grade_run(run_dir, scenario)

    # `artifacts` still names the handed project; the layers do not grade it.
    assert card["layers"]["artifacts"]["pcb"].endswith("workdir/b.kicad_pcb")
    assert list(card["layers"]["repair"]["boards"]) == ["b.fenced.kicad_pcb"]
    assert list(card["layers"]["L1_electrical"]["boards"]) == [
        "b.fenced.kicad_pcb"]
    assert not card["layers"]["repair"]["pass"]
    assert [s["pcb"] for s in seen] == ["b.kicad_pcb", "b.fenced.kicad_pcb"]
    assert card["layers"]["handed_board"]["pass"]
    assert not card["pass"]


def test_several_deliverables_must_all_pass_3321(tmp_path: Path, monkeypatch):
    """One verdict for several boards is ALL of them: a good proposal beside
    a bad one does not carry the run."""
    _stub_electrical(monkeypatch)
    run_dir, scenario = _declared_run(tmp_path, monkeypatch, {
        "b.keepout.kicad_pcb": BASE_SEGS, "b.fenced.kicad_pcb": RIPPED_SEGS})

    repair = grade.grade_run(run_dir, scenario)["layers"]["repair"]

    assert {k: v["pass"] for k, v in repair["boards"].items()} == {
        "b.fenced.kicad_pcb": False, "b.keepout.kicad_pcb": True}
    assert not repair["pass"]

    # …and with the bad one gone the same layer passes.
    (run_dir / "workdir" / "b.fenced.kicad_pcb").unlink()
    assert grade.grade_run(run_dir, scenario)["layers"]["repair"]["pass"]


def test_deliverable_without_a_project_borrows_the_handed_rules_3321(
        tmp_path: Path, monkeypatch):
    """DRC refuses a board with no `.kicad_pro` beside it (SR-2410). A proposal
    that has one is graded under it; one that has none takes the handed
    project's rules, and the card says which."""
    seen = _stub_electrical(monkeypatch)
    run_dir, scenario = _declared_run(
        tmp_path, monkeypatch,
        {"b.keepout.kicad_pcb": BASE_SEGS, "b.fenced.kicad_pcb": BASE_SEGS},
        with_pro=("b.keepout",))

    card = grade.grade_run(run_dir, scenario)

    rules = {s["pcb"]: s["rules_from"] for s in seen}
    handed = run_dir / "workdir" / "b.kicad_pcb"
    assert rules == {"b.kicad_pcb": None, "b.keepout.kicad_pcb": None,
                     "b.fenced.kicad_pcb": handed}
    assert card["layers"]["deliverable"]["rules_from"]["boards"] == [
        "b.fenced.kicad_pcb"]
    assert card["pass"], card


def test_electrical_rules_from_reaches_drc_3321(tmp_path: Path, monkeypatch):
    """The detached proposal really is graded: `rules_from` reaches DRC, which
    otherwise raises `DetachedBoardError` on it."""
    from kicad_mcp.drc import DetachedBoardError

    _fake_kicad_cli(monkeypatch)
    sch, handed = _graded_project(tmp_path / "workdir")
    proposal = tmp_path / "workdir" / "b.fenced.kicad_pcb"
    proposal.write_text(handed.read_text())
    reports = tmp_path / "reports"
    reports.mkdir()

    with pytest.raises(DetachedBoardError):
        grade.grade_electrical(sch, proposal, {}, reports)
    out = grade.grade_electrical(sch, proposal, {}, reports, rules_from=handed)
    assert out["pass"] and out["drc"]["zones_refilled"]
    # Staged for the run and removed again: the workdir is the run's artifact.
    assert not proposal.with_suffix(".kicad_pro").exists()


def test_schematic_only_layers_are_graded_once_3321(tmp_path: Path,
                                                    monkeypatch):
    _stub_electrical(monkeypatch)
    calls: list[Path] = []
    monkeypatch.setattr(grade, "grade_legibility",
                        lambda sch, rubric: calls.append(sch) or {"pass": True})
    run_dir, scenario = _declared_run(tmp_path, monkeypatch, {
        "b.keepout.kicad_pcb": BASE_SEGS, "b.fenced.kicad_pcb": BASE_SEGS})
    scenario["rubric"]["legibility"] = {"max_lethal": 0}

    layers = grade.grade_run(run_dir, scenario)["layers"]

    assert len(calls) == 1
    assert layers["L4_legibility"] == {"pass": True}
    assert set(layers["repair"]["boards"]) == {
        "b.keepout.kicad_pcb", "b.fenced.kicad_pcb"}


def test_undeclared_scenario_is_graded_as_before_3321(tmp_path: Path,
                                                      monkeypatch):
    """No `deliverable`: `find_project`'s pick is the board, a derived sibling
    is ignored, and the layers keep their flat shape."""
    seen = _stub_electrical(monkeypatch)
    run_dir, scenario = _declared_run(
        tmp_path, monkeypatch, {"b.fenced.kicad_pcb": RIPPED_SEGS})
    del scenario["deliverable"], scenario["rubric"]["handed_board"]

    card = grade.grade_run(run_dir, scenario)

    assert [s["pcb"] for s in seen] == ["b.kicad_pcb"]
    assert set(card["layers"]) == {
        "L0_process", "artifacts", "L1_electrical", "repair"}
    repair = card["layers"]["repair"]
    assert repair["pass"] and repair["nets_ripped"] == []
    assert "boards" not in repair and "nets_gained" not in repair
    assert card["pass"]


def test_ripped_nets_may_gain_is_additions_only_3321():
    import deliverable

    base = {"GND": {("via", 0.6, (1.0, 1.0))}, "OUT": {("via", 0.6, (2.0, 2.0))}}
    more = {"GND": base["GND"] | {("via", 0.6, (5.0, 5.0))},
            "OUT": base["OUT"] | {("via", 0.6, (6.0, 6.0))}}
    moved = {"GND": {("via", 0.6, (5.0, 5.0))}, "OUT": base["OUT"]}

    assert deliverable.ripped_nets(base, more, []) == (["GND", "OUT"], [])
    assert deliverable.ripped_nets(base, more, ["^GND$"]) == (["OUT"], ["GND"])
    # A baseline feature gone is a rip, on an allowed net too.
    assert deliverable.ripped_nets(base, moved, ["^GND$"]) == (["GND"], [])


def test_deliverable_declaration_lint_3321():
    ok = {"id": "x", "deliverable": {"boards": ["*.kicad_pcb"]},
          "rubric": {"handed_board": {"max_nets_ripped": 0}}}
    assert grade.validate_scenario(ok) == []
    assert grade.validate_scenario(
        {"id": "x", "rubric": {"handed_board": {}}}) == [
            "rubric.handed_board (needs scenario.deliverable)"]
    assert grade.validate_scenario(
        {"id": "x", "deliverable": {"boards": [], "board": ["a"]}}) == [
            "scenario.deliverable.board",
            "scenario.deliverable.boards (needs at least one glob)"]
    assert grade.validate_scenario(
        {"id": "x", "deliverable": {"boards": "*.kicad_pcb"}}) == [
            "scenario.deliverable.boards (not a list of globs)"]
    assert grade.validate_scenario({"id": "x", "deliverable": "b.kicad_pcb"}) \
        == ["scenario.deliverable (not an object)"]


def test_only_rf_layout_rules_declares_a_deliverable_3321():
    """The SR-3321 audit, pinned: of the tracked scenarios only
    `rf_layout_rules` hands over a board that already passes and asks for
    work in OTHER files. A new scenario of that kind must declare too — this
    list is where that decision is recorded."""
    declared = sorted(
        p.stem for p in SCENARIO_DIR.glob("*.json")
        if "deliverable" in json.loads(p.read_text()))
    assert declared == ["rf_layout_rules"]


@pytest.mark.parametrize(("lib_id", "pads", "exposed", "pitch", "body"), [
    ("Package_SO:SO-4_4.4x3.6mm_P2.54mm", 4, False, 2.54, [4.4, 3.6]),
    ("Package_SO:SO-4_4.4x2.3mm_P1.27mm", 4, False, 1.27, None),
    ("Package_DIP:DIP-4_W7.62mm", 4, False, 2.54, None),
    ("Package_TO_SOT_SMD:SOT-223-3_TabPin2", 3, False, 2.3, None),
    ("Package_TO_SOT_SMD:SOT-223", 4, False, 2.3, None),
    ("Package_TO_SOT_SMD:SOT-89-3", 3, False, 1.5, None),
    ("Package_TO_SOT_SMD:TO-252-3_TabPin2", 3, False, 2.28, None),
    ("Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.29x3mm", 8, True, 1.27, [3.9, 4.9]),
])
def test_footprint_metrics_of_short_and_tabbed_packages_575(lib_id, pads, exposed, pitch, body):
    """Four leads are two pairs and no row of three, and a tab may share a lead's
    number: both read as another pin count and pitch than the datasheet's."""
    from silkrein.parts.footprints.package_reference import footprint_roots

    from kicad_mcp.footprints.parse import parse_kicad_mod

    path = next((p for root in footprint_roots() if (
        p := root / f"{lib_id.replace(':', '.pretty/')}.kicad_mod").is_file()), None)
    if path is None:
        pytest.skip(f"no {lib_id} on this machine")
    got = grade._fp_metrics(parse_kicad_mod(path))
    assert (got["pad_count"], got["exposed_pad"]) == (pads, exposed)
    assert got["pitch_mm"] == pytest.approx(pitch, abs=0.01)
    if body:
        assert got["body_mm"] == pytest.approx(body, abs=0.1)
