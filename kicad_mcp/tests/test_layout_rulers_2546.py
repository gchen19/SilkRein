"""SR-2546 — the layout rulers are in the eval scorecard.

What is asserted: ``harness/layout_rulers.py`` returns a row from every ruler on a committed
board (kicad-cli needed) and a planted defect moves the column that names it;
``harness/evaluate.py`` writes that row; the back-fill reads the committed round-6/7 verdicts
(the panel's pick before the veto), finds a committed board for every judged side, and the
committed tables are what ``report`` makes of the committed rows. No API, no router.
"""

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
AB = REPO / "experiments" / "authoring_ab_1792"
HARNESS = AB / "harness"
PLANTED = REPO / "experiments" / "judge_planted_defects_2542"
OUT = AB / "judging" / "rulers_2546"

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


rulers = load_module(HARNESS / "layout_rulers.py", "layout_rulers")
backfill = load_module(HARNESS / "backfill_rulers.py", "backfill_rulers_2546")
SECTIONS = ("veto", "placement", "craft", "recipes", "plane", "fab", "marks", "dft", "ampacity")


def spec_of(name):
    return json.loads((AB / "specs" / f"{name}.spec.json").read_text())


# ----------------------------------------------------------------------------- the row
@needs_kicad
def test_every_ruler_returns_a_row_on_a_committed_board(tmp_path):
    src = AB / "runs" / "afe4ch" / "A" / "afe4ch.kicad_pcb"
    before = src.read_bytes()
    row = rulers.measure(src, spec_of("afe4ch"), workdir=tmp_path / "w")
    assert src.read_bytes() == before, "the committed board was written to"
    assert [s for s in SECTIONS if "error" in row[s]] == [], row
    assert row["veto"] == {
        "drc_errors": 0,
        "unconnected": 0,
        "project_rules": True,
        "custom_rules": False,
    }
    assert row["placement"]["legal"] is True
    assert row["craft"]["decap_dist_mm_max"] > 0 and row["craft"]["track_mm"] > 0
    assert row["recipes"]["matched"] == ["ams1117"]
    assert 0.0 <= row["recipes"]["considerations_mean"] <= 1.0
    # Net names come from the board: this hand-built board names its signals "/SDA".
    assert row["plane"]["reference_nets"] and row["plane"]["nets_routed"] > 0
    assert (
        len(row["ampacity"]["rails"]) == 2
        and row["ampacity"]["assumed_current_a"] == rulers.ASSUMED_RAIL_CURRENT_A
    )
    flat = rulers.flat(row)
    assert set(rulers.SENSE) <= set(flat), sorted(set(rulers.SENSE) - set(flat))
    assert all(not isinstance(v, (dict, list)) for v in flat.values())


@needs_kicad
def test_a_planted_defect_moves_the_column_that_names_it(tmp_path):
    planted = load_module(PLANTED / "planted.py", "planted_2546")
    man = json.loads((PLANTED / "manifest.json").read_text())
    pro = (REPO / man["boards"]["afe4ch"]["source"]).with_suffix(".kicad_pro")
    got = {}
    for vid in ("clean", "decap_far__20mm", "extra_vias__12"):
        d = tmp_path / vid
        d.mkdir()
        (d / "afe4ch.kicad_pcb").write_text(planted.variant_text(man, "afe4ch", vid))
        shutil.copy(pro, d / "afe4ch.kicad_pro")
        got[vid] = rulers.flat(rulers.measure(d / "afe4ch.kicad_pcb", spec_of("afe4ch")))
    assert (
        got["decap_far__20mm"]["craft.decap_dist_mm_max"]
        > got["clean"]["craft.decap_dist_mm_max"] + 5
    )
    assert got["extra_vias__12"]["craft.vias"] == got["clean"]["craft.vias"] + 12
    assert (
        got["extra_vias__12"]["craft.decap_dist_mm_max"] == got["clean"]["craft.decap_dist_mm_max"]
    )


@needs_kicad
def test_a_board_with_no_project_is_refused_not_graded_under_builtin_rules(tmp_path):
    src = AB / "runs" / "afe4ch" / "A" / "afe4ch.kicad_pcb"
    bare = tmp_path / "bare" / src.name
    bare.parent.mkdir()
    shutil.copy(src, bare)
    work = tmp_path / "w"
    work.mkdir()
    # an older project in a reused work directory is not this board's project
    shutil.copy(src.with_suffix(".kicad_pro"), work)
    with pytest.raises(RuntimeError, match="no design rules"):
        rulers.refilled_copy(bare, work)


def test_a_ruler_that_raises_is_recorded_and_the_rest_still_run(tmp_path, monkeypatch):
    pcb = tmp_path / "x.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    monkeypatch.setattr(
        rulers,
        "refilled_copy",
        lambda p, w: (p, {"drc_errors": 0, "unconnected": 0, "project_rules": False}),
    )
    monkeypatch.setattr(rulers, "_craft", lambda p: {"vias": 3})
    row = rulers.measure(pcb, {"parts": [], "nets": []})
    assert row["craft"] == {"vias": 3}
    assert "nets_error" in row
    assert all("error" in row[s] for s in ("placement", "plane", "ampacity")), row
    assert rulers.flat(row)["craft.vias"] == 3


def test_evaluate_writes_the_row():
    src = (HARNESS / "evaluate.py").read_text()
    assert 'out["layout"] = layout_rulers.measure(pcb, spec' in src
    # before the summary is written, and outside the stimulus refusal's exit
    assert (
        src.index('out["layout"] =')
        < src.index("if refuse:")
        < src.index('json.dump(out, open(f"{ev}/summary.json"')
    )


# ----------------------------------------------------------------------------- the back-fill
def test_the_backfill_reads_every_round_6_and_7_pcb_pair():
    ps = backfill.pairs()
    assert len(ps) == 36
    assert {(p["round"], p["root"]) for p in ps} == {
        (r, s) for r in ("r6", "r7") for s in ("primary_pcb", "secondary_pcb")
    }
    # the panel's pick is the vote BEFORE the veto
    # (RESULTS_R7: Fable daq_node, judges E7 3-0, veto -> A)
    p = next(
        p
        for p in ps
        if p["round"] == "r7"
        and p["root"] == "primary_pcb"
        and (p["caller"], p["circuit"]) == ("fable", "daq_node")
    )
    assert (p["panel"], p["final"], p["veto"]) == ("E7", "A", True)
    for p in ps:
        for arm in (p["left"], p["right"]):
            assert (
                backfill.arm_dir(arm, p["circuit"], p["caller"]) / f"{p['circuit']}.kicad_pcb"
            ).is_file(), (arm, p)


def test_better_is_strict_and_follows_sense():
    assert backfill.better("craft.vias", 3, 5) == "a"
    assert backfill.better("plane.coverage", 0.3, 0.5) == "b"
    assert backfill.better("craft.vias", 4, 4) == "same"
    assert backfill.better("craft.vias", None, 4) is None


def test_the_committed_tables_are_the_report_of_the_committed_rows():
    rows = json.loads((OUT / "rows.json").read_text())
    assert rows["missing"] == []
    ps = backfill.pairs()
    want = {
        backfill.board_id(a, p["circuit"], p["caller"]) for p in ps for a in (p["left"], p["right"])
    }
    assert set(rows["rows"]) == want
    planted_rows = json.loads((OUT / "planted_rows.json").read_text())["rows"]
    man = json.loads((PLANTED / "manifest.json").read_text())
    assert set(planted_rows) == {
        f"{b}/{v}"
        for b, r in man["boards"].items()
        for v in ["clean"] + [x["id"] for x in r["variants"]]
    }
    assert (OUT / "tables.md").read_text() == backfill.report(rows["rows"], planted_rows)


def test_the_results_note_carries_the_committed_tables():
    assert (OUT / "tables.md").read_text() in (AB / "RESULTS_LAYOUT_RULERS_2546.md").read_text()


def test_the_backfill_reads_the_panel_stack_rejudge():
    st = backfill.pairs_stack()
    assert len(st) == 35 and sum(p["pick"] == "TIE" for p in st) == 15
    # RESULTS_STIMULUS_2541: Sonnet's daq_node E7 vs A turned to E7 under the stack
    p = next(
        p
        for p in st
        if (p["circuit"], p["left"], p["right"]) == ("daq_node", "A_sonnet", "E7_sonnet")
    )
    assert p["pick"] == "runs_r7/daq_node/E_sonnet" and p["a"] == "runs_r3/daq_node/A"
    rows = json.loads((OUT / "rows.json").read_text())["rows"]
    assert {x for p in st for x in (p["a"], p["b"])} <= set(rows)
