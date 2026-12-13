"""SR-2577 — three legality columns join the fab veto from round 8; rounds 1-7 stay as recorded.

What is asserted:

* the cut-over is by round number, and the round has no default: rounds 1-7 read exact
  netlist + DRC only, round 8 onward also ``fab.violations``, ``placement.pad_conflicts``
  and the confirmed courtyard overlaps; an unmeasured column is not a pass;
* re-deciding every recorded PCB pair of every round from the committed ``eval_summary.json``
  under the round-7 rule gives the recorded veto (so an old round re-run reproduces itself),
  and the frozen ``analyze*.py`` of rounds 1-7 do not read the new module;
* an ``analyze_r<N>.py`` for N >= 8 must take its rule from ``fab_veto``;
* the JLC via-hole floor is the published one, and what the emitter writes did not move;
* the committed sweep (``judging/veto_2577``) is what ``veto_sweep.py report`` makes of its
  rows, and the two findings SR-2577 named are measured, not asserted: with kicad-cli, the
  round-7 Opus rp2040_min "overlaps" are bounding-box artefacts KiCad's exact test rejects.

No API, no router.
"""

import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
AB = REPO / "experiments" / "authoring_ab_1792"
HARNESS = AB / "harness"
OUT = AB / "judging" / "veto_2577"

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def load_module(path, name):
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(path.parent))


FV = load_module(HARNESS / "fab_veto.py", "fab_veto")
sweep = load_module(HARNESS / "veto_sweep.py", "veto_sweep_2577")

CLEAN = {
    "netlist_exact": True,
    "drc_errors": 0,
    "unconnected": 0,
    "layout_columns": {
        "fab.violations": 0,
        "placement.courtyard_overlaps": 0,
        "placement.pad_conflicts": 0,
    },
}


def with_cols(**cols):
    return {**CLEAN, "layout_columns": {**CLEAN["layout_columns"], **cols}}


def old_rule(m):
    """The rule every analyze*.py of rounds 1-7 carries inline, verbatim."""
    return (
        bool(m.get("netlist_exact"))
        and m.get("drc_errors", 1) == 0
        and m.get("unconnected", 1) == 0
    )


# ----------------------------------------------------------------------------- the cut-over
def test_the_cut_over_round_is_eight():
    assert FV.EXTENDED_FROM_ROUND == 8
    assert set(FV.LEGALITY_COLUMNS) == {
        "fab.violations",
        "placement.courtyard_overlaps",
        "placement.pad_conflicts",
    }


@pytest.mark.parametrize("col", FV.LEGALITY_COLUMNS)
def test_a_legality_column_vetoes_from_round_8_and_not_before(col):
    bad = with_cols(**{col: 2})
    for rnd in range(1, 8):
        assert FV.fab_legal(bad, rnd), (col, rnd)
        assert FV.veto(bad, CLEAN, rnd) is None
    for rnd in (8, 9, 20):
        assert not FV.fab_legal(bad, rnd), (col, rnd)
        assert FV.failed_checks(bad, rnd) == [f"{col} 2"]
        assert FV.veto(bad, CLEAN, rnd) == "right" and FV.veto(CLEAN, bad, rnd) == "left"
    assert FV.veto(bad, bad, 8) is None and FV.veto(CLEAN, CLEAN, 8) is None


def test_the_drc_rule_is_still_in_the_extended_veto():
    for broken in (
        {**CLEAN, "drc_errors": 1},
        {**CLEAN, "unconnected": 3},
        {**CLEAN, "netlist_exact": False},
        {},
    ):
        for rnd in (7, 8):
            assert not FV.fab_legal(broken, rnd), (broken, rnd)


def test_an_unmeasured_column_is_not_a_pass_from_round_8():
    no_rulers = {k: v for k, v in CLEAN.items() if k != "layout_columns"}
    assert FV.fab_legal(no_rulers, 7)
    assert FV.failed_checks(no_rulers, 8) == [f"{c} not measured" for c in FV.LEGALITY_COLUMNS]
    assert FV.failed_checks(with_cols(**{"fab.violations": None}), 8) == [
        "fab.violations not measured"
    ]
    # a ruler that raised leaves no scalar column at all
    assert not FV.fab_legal(
        {**CLEAN, "layout_columns": {"placement.pad_conflicts": 0, "fab.violations": 0}}, 8
    )


@pytest.mark.parametrize("rnd", [None, 0, -1, "8", 7.0, True])
def test_the_round_is_required_and_must_be_a_round(rnd):
    with pytest.raises(ValueError):
        FV.fab_legal(CLEAN, rnd)
    with pytest.raises(TypeError):
        FV.fab_legal(CLEAN)  # no default round


def test_only_a_confirmed_courtyard_overlap_vetoes():
    raw = with_cols(**{"placement.courtyard_overlaps": 2})
    assert not FV.fab_legal(raw, 8), "with no confirmation record the raw column stands"
    artefact = {
        **raw,
        "fab_veto": {"courtyard_overlaps": {"real": 0, "bbox_artefact": 2, "not_assessable": 0}},
    }
    assert FV.fab_legal(artefact, 8)
    real = {
        **raw,
        "fab_veto": {"courtyard_overlaps": {"real": 1, "bbox_artefact": 1, "not_assessable": 0}},
    }
    assert FV.failed_checks(real, 8) == ["placement.courtyard_overlaps 1"]
    # KiCad names a pair the bounding-box pass did not list
    missed = {**CLEAN, "fab_veto": {"courtyard_overlaps": {"real": 1}}}
    assert FV.failed_checks(missed, 8) == ["placement.courtyard_overlaps 1"]
    # the record cannot stand in for a column that was never measured
    unmeasured = {
        **with_cols(**{"placement.courtyard_overlaps": None}),
        "fab_veto": {"courtyard_overlaps": {"real": 0}},
    }
    assert FV.failed_checks(unmeasured, 8) == ["placement.courtyard_overlaps not measured"]


def test_classify_overlap():
    assert FV.classify_overlap(["U1", "C7"], ["file", "file"], [["C7", "U1"]]) == "real"
    assert FV.classify_overlap(["C7", "U1"], ["file", "envelope"], []) == "bbox_artefact"
    assert FV.classify_overlap(["C7", "U1"], ["pads", "file"], [["C7", "U1"]]) == "not_assessable"


# ----------------------------------------------------------------------------- old rounds reproduce
def summaries():
    return {
        p.parent.relative_to(AB).as_posix(): json.loads(p.read_text())
        for p in sorted(AB.glob("runs*/*/*/eval_summary.json"))
    }


def test_rounds_1_to_7_are_the_inline_rule_on_every_committed_summary():
    got = summaries()
    assert len(got) >= 60
    for k, m in got.items():
        for rnd in range(1, 8):
            assert FV.fab_legal(m, rnd) == old_rule(m), (k, rnd)
    assert FV.fab_legal({}, 7) == old_rule({}) is False


def test_every_recorded_pcb_verdict_is_reproduced_under_the_round_7_rule():
    """From the committed eval_summary.json alone (no sweep rows): the recorded final on every
    pair, and the recorded veto winner wherever the round wrote one down."""
    got = summaries()
    pairs = sweep.recorded_pairs()
    assert {lab: sum(p["round"] == lab for p in pairs) for lab, _ in sweep.ROUNDS} == {
        "r1": 12,
        "r2 (D2)": 2,
        "r3": 28,
        "r3 supp": 9,
        "r4": 19,
        "r5": 18,
        "r6": 18,
        "r7": 18,
    }
    wrong = {}
    for p in pairs:
        side = {"left": p["left"], "right": p["right"], None: None}
        v = side[FV.veto(got[p["a"]], got[p["b"]], 7)]
        if (v or p["panel"]) != p["final"] or (p["veto_recorded"] and v != p["veto"]):
            wrong[f"{p['round']} {p['pair']}"] = (p["veto"], p["final"], v)
    assert wrong == {}
    assert sum(1 for p in pairs if p["veto"]) >= 40, "the veto was exercised"


def test_the_frozen_round_scripts_do_not_read_the_new_rule():
    old = [
        p
        for p in HARNESS.glob("analyze*.py")
        if not (m := re.fullmatch(r"analyze_r(\d+)\.py", p.name))
        or int(m.group(1)) < FV.EXTENDED_FROM_ROUND
    ]
    assert len(old) >= 8 and {"analyze.py", "analyze_r7.py"} <= {p.name for p in old}
    for p in old:
        assert not re.search(r"import fab_veto|from fab_veto|fab_veto\.", p.read_text()), p.name


def round_script_problems(name: str, src: str) -> list[str]:
    """What is wrong with a round's analysis script, by the round in its file name."""
    m = re.fullmatch(r"analyze_r(\d+)\.py", name)
    if not m or (n := int(m.group(1))) < FV.EXTENDED_FROM_ROUND:
        return []
    out = []
    if not re.search(r"import fab_veto|from fab_veto", src):
        out.append(f"{name}: round {n} must take the veto from harness/fab_veto.py (SR-2577)")
    if re.search(r'get\("drc_errors", 1\) == 0', src):
        out.append(f"{name} carries the round-1-7 rule inline")
    if not re.search(rf"^ROUND\s*=\s*{n}\b", src, re.MULTILINE):
        out.append(f"{name} must state ROUND = {n} and pass it to fab_veto")
    return out


def test_a_round_8_or_later_script_must_take_its_rule_from_fab_veto():
    for p in HARNESS.glob("analyze_r*.py"):
        assert round_script_problems(p.name, p.read_text()) == []
    # not vacuous: round 7's script, copied as round 8's, is refused on all three counts
    r7 = (HARNESS / "analyze_r7.py").read_text()
    assert round_script_problems("analyze_r7.py", r7) == []
    assert len(round_script_problems("analyze_r8.py", r7)) == 3
    ok = (
        "import fab_veto\nROUND = 8\n\ndef fab_legal(m):\n    return fab_veto.fab_legal(m, ROUND)\n"
    )
    assert round_script_problems("analyze_r8.py", ok) == []
    assert round_script_problems("analyze_r9.py", ok) == [
        "analyze_r9.py must state ROUND = 9 and pass it to fab_veto"
    ]


# ----------------------------------------------------------------------------- the drill floor
def test_the_jlc_via_hole_floor_is_the_published_standard_price_one():
    from kicad_mcp.authoring.board_spec import FAB_PROFILES, BoardSpec, board_design_rules

    for key in ("jlcpcb_2layer", "jlcpcb_4layer", "jlcpcb_6layer", "jlcpcb_multilayer"):
        p = FAB_PROFILES[key]
        assert p.min_via_drill_mm == 0.20, key
        # 0.2 mm is only standard-price in a via of 0.45 mm or more: the diameter floor
        assert p.min_via_diameter_mm >= 0.45, key
        # what the emitter writes is governed by min_hole_mm and did not move
        assert p.min_hole_mm == 0.30, key
        rules = board_design_rules(BoardSpec(layers=p.supported_layers[0], fab_profile=key))
        assert rules["min_through_hole_diameter"] == 0.30, key


def _via_board(tmp_path, drill):
    f = tmp_path / f"v{drill}.kicad_pcb"
    f.write_text(
        '(kicad_pcb (version 20241229) (generator "t")\n'
        '  (segment (start 0 0) (end 1 0) (width 0.2) (layer "F.Cu") (net 0))\n'
        f'  (via (at 1 0) (size 0.45) (drill {drill}) (layers "F.Cu" "B.Cu") (net 0))\n)\n'
    )
    return f


def test_a_0p2_mm_via_hole_is_not_a_fab_violation_and_a_0p15_one_is(tmp_path):
    from kicad_mcp.authoring.board_spec import FAB_PROFILES
    from kicad_mcp.authoring.board_spec_validate import _scan_routed_board

    p = FAB_PROFILES["jlcpcb_4layer"]
    assert _scan_routed_board(_via_board(tmp_path, 0.2), p) == []
    got = _scan_routed_board(_via_board(tmp_path, 0.15), p)
    assert [(v["rule"], v["requested"], v["minimum"]) for v in got] == [
        ("routed via drill", 0.15, 0.2)
    ]


# ----------------------------------------------------------------------------- the committed sweep
def rows():
    return json.loads((OUT / "rows.json").read_text())


def test_the_sweep_covers_every_committed_board_and_every_recorded_side():
    r = rows()
    assert set(r) == set(sweep.boards())
    # one board cannot be read (42 footprints, no pads); its netlist is not exact, so it is
    # not fab-legal under either rule and every pair it is in is still decided
    assert [k for k, v in r.items() if "error" in v] == ["runs_r3/afe4ch/A_haiku"]
    assert not FV.fab_legal(sweep.as_summary(r["runs_r3/afe4ch/A_haiku"]), 1)
    assert {x for p in sweep.recorded_pairs() for x in (p["a"], p["b"]) if x not in r} == set()


def test_the_extended_veto_changes_no_recorded_verdict_and_the_first_reading_changed_twelve():
    r, pairs = rows(), sweep.recorded_pairs()
    assert len(pairs) == 160
    now = [sweep.redecide(p, r) for p in pairs]
    assert all(d["measured"] for d in now)
    assert [p["pair"] for p, d in zip(pairs, now, strict=True) if sweep.not_reproduced(p, d)] == []
    assert [
        p["pair"] for p, d in zip(pairs, now, strict=True) if d["new_veto"] != d["old_veto"]
    ] == []
    first = [sweep.redecide(p, r, as_first_reported=True) for p in pairs]
    moved = [(p, d) for p, d in zip(pairs, first, strict=True) if d["new_veto"] != d["old_veto"]]
    assert len(moved) == 29 and sum(d["new_final"] != p["final"] for p, d in moved) == 12
    # every one of the 29 rests on a board the corrected checks call legal
    blamed = {
        b
        for p, d in moved
        for arm, f in d["fails"].items()
        if f
        for b in [p["a"] if arm == p["left"] else p["b"]]
    }
    cleared = {"runs_r3/daq_node/A", "runs_r3/rp2040_min/A_opus", "runs_r7/rp2040_min/E_opus"}
    assert cleared <= blamed
    for p, _ in moved:
        legal_then = {b for b in (p["a"], p["b"]) if FV.fab_legal(sweep.as_summary(r[b]), 7)}
        assert legal_then & cleared, (p["round"], p["pair"])


def test_the_committed_tables_are_the_report_of_the_committed_rows(tmp_path, capsys):
    import argparse

    sweep.cmd_report(argparse.Namespace(rows=str(OUT / "rows.json"), md=str(tmp_path / "t.md")))
    capsys.readouterr()
    assert (tmp_path / "t.md").read_text() == (OUT / "tables.md").read_text()


def test_the_two_findings_2577_named_do_not_survive():
    r = rows()
    daq = r["runs_r3/daq_node/A"]
    assert daq["fab"]["vias_size_drill"]["0.45/0.2"] == 88
    assert daq["columns"]["fab.violations"] == 0, (
        "0.2 mm in a 0.45 mm via is JLC's standard-price minimum"
    )
    opus = r["runs_r7/rp2040_min/E_opus"]
    assert opus["columns"]["placement.courtyard_overlaps"] == 2
    assert [o["class"] for o in opus["placement"]["courtyard_overlaps"]] == ["bbox_artefact"] * 2
    assert opus["kicad_courtyards"]["count"] == 0
    for k in ("runs_r3/daq_node/A", "runs_r7/rp2040_min/E_opus"):
        assert FV.fab_legal(sweep.as_summary(r[k]), 8), k


@needs_kicad
def test_record_finds_no_bbox_artefact_on_the_round_7_opus_board(tmp_path):
    """C11-U1 and C7-U1 sat in U1's courtyard notches: ``check_placement``
    listed them while it tested boxes, and the veto classed both
    ``bbox_artefact`` (the committed rows above). Since SR-2779 it tests the drawn
    outline, lists neither, and KiCad agrees."""
    src = AB / "runs_r7" / "rp2040_min" / "E_opus" / "rp2040_min.kicad_pcb"
    before = src.read_bytes()
    spec = json.loads((AB / "specs" / "rp2040_min.spec.json").read_text())
    got = FV.record(src, spec, tmp_path / "w")
    assert src.read_bytes() == before, "the committed board was written to"
    assert (got["real"], got["bbox_artefact"], got["not_assessable"]) == (0, 0, 0)
    assert got["pairs"] == []
    assert got["parts_without_drawn_courtyard"] == 0


@needs_kicad
def test_record_confirms_a_real_overlap(tmp_path):
    """C11 moved 1 mm into U1: KiCad's exact test fires, and the veto counts it."""
    src = AB / "runs_r7" / "rp2040_min" / "E_opus"
    d = tmp_path / "moved"
    d.mkdir()
    text = (src / "rp2040_min.kicad_pcb").read_text()
    assert text.count("(at 40.6 14.6)") == 1
    (d / "rp2040_min.kicad_pcb").write_text(text.replace("(at 40.6 14.6)", "(at 39.6 14.6)"))
    shutil.copy(src / "rp2040_min.kicad_pro", d)
    spec = json.loads((AB / "specs" / "rp2040_min.spec.json").read_text())
    got = FV.record(d / "rp2040_min.kicad_pcb", spec, tmp_path / "w")
    assert (
        got["real"] == 1
        and {"refs": ["C11", "U1"], "class": "real"}.items()
        <= next(x for x in got["pairs"] if x["refs"] == ["C11", "U1"]).items()
    )
    summary = {
        **with_cols(**{"placement.courtyard_overlaps": 2}),
        "fab_veto": {"courtyard_overlaps": got},
    }
    assert FV.failed_checks(summary, 8) == ["placement.courtyard_overlaps 1"]
