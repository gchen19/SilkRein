"""SR-3257 — the scorecard's ``layout`` section: present, non-gating, survives a ruler error.

The section is the SR-2546 layout rulers on the delivered board
(``evals/layout_columns.py``). It is recorded with ``gate: false`` beside
``harness``, outside ``card["layers"]``, so no verdict, trend cell or floor can
read it. The tests that run the rulers need kicad-cli and use the committed
``fab_release_seed`` board; the rest are pure.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "evals"))

import grade  # noqa: E402 — evals/ is not a package; imported off sys.path
import layout_columns as lc  # noqa: E402
import report  # noqa: E402

SEED = REPO / "evals" / "fixtures" / "fab_release_seed" / "project"
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
HEADS = [h for h, _, _ in lc.COLUMNS]


def _paid(name: str):
    spec = importlib.util.spec_from_file_location(
        f"paid3257_{name}", REPO / "evals" / "paid" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(REPO / "evals" / "paid"))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(REPO / "evals" / "paid"))
    return mod


def _run_dir(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    shutil.copytree(SEED, run / "workdir")
    (run / "transcript.jsonl").write_text(json.dumps({"type": "system"}) + "\n")
    return run


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


SECTION = {  # the shape measure() returns, for the pure tests
    "gate": False, "veto": {"drc_errors": 0, "unconnected": 2},
    "placement": {"courtyard_overlaps": 1, "pad_conflicts": 0},
    "craft": {"power_pins_without_cap": 0, "decap_dist_mm_median": 3.25, "decap_dist_mm_max": 12.5,
              "off_angle_segments": 4, "corners_90": 7, "corners_acute": 0, "vias": 9,
              "vias_under_parts": 2, "vias_foreign_under_parts": 1, "track_mm": 166.3},
    "fill": {"board_area_mm2": 1500.0, "courtyard_fill": 0.21, "parts_span_fill": 0.6},
    "errors": {},
}


# --- on a real board ---------------------------------------------------------
@needs_kicad
def test_scorecard_carries_the_section_and_it_gates_nothing(tmp_path, monkeypatch):
    run = _run_dir(tmp_path)
    before = {p.name: _sha(p) for p in (run / "workdir").iterdir() if p.is_file()}
    scenario = {"id": "x", "rubric": {"process": {}}}

    card = grade.grade_run(run, scenario)

    lay = card["layout"]
    assert lay["gate"] is False
    assert "layout" not in card["layers"]                 # not a layer: no verdict reads it
    assert card["pass"] == all(v.get("pass") for v in card["layers"].values())
    assert lay["errors"] == {}, lay["errors"]
    cells = lc.cells(lay)
    for head in ("unconn", "drc", "crtyd", "padx", "offang", "c90", "vias", "via_u", "trk_mm",
                 "area", "fill"):
        assert isinstance(cells[head], (int, float)), (head, cells[head])
    assert 0 < cells["fill"] < 2 and cells["area"] > 0
    assert set(lay["not_measured"]) == {"recipes", "fab", "marks"}   # said, not silently dropped
    # the delivered files are read, never rewritten (L1's own kicad-cli run may add a .kicad_prl)
    assert {n: _sha(run / "workdir" / n) for n in before} == before

    # the same run with the instrument removed grades the same: the section moves no verdict
    monkeypatch.setattr(lc, "measure", lambda pcb: {"gate": False, "errors": {}})
    bare = grade.grade_run(run, scenario)
    assert bare["pass"] == card["pass"]
    assert {k: v.get("pass") for k, v in bare["layers"].items()} == \
        {k: v.get("pass") for k, v in card["layers"].items()}


@needs_kicad
def test_a_ruler_that_raises_is_recorded_and_the_others_still_run(tmp_path, monkeypatch):
    lr = lc._rulers()

    def boom(pcb):
        raise ZeroDivisionError("planted")
    monkeypatch.setattr(lr, "_craft", boom)

    work = tmp_path / "delivered"
    shutil.copytree(SEED, work)
    before = {p.name: _sha(p) for p in work.iterdir()}

    lay = lc.measure(work / "ne555_pwm.kicad_pcb")

    # the rulers ran on a refilled copy elsewhere: nothing written or added beside the board
    assert {p.name: _sha(p) for p in work.iterdir()} == before
    assert lay["gate"] is False and lay["refilled_copy"] is True
    assert lay["craft"] == {"error": "ZeroDivisionError: planted"}
    assert lay["errors"] == {"craft": "ZeroDivisionError: planted"}
    assert isinstance(lay["veto"]["unconnected"], int)
    assert isinstance(lay["placement"]["courtyard_overlaps"], int)
    assert isinstance(lay["fill"]["courtyard_fill"], float)
    cells = lc.cells(lay)
    assert cells["vias"] == "err" and cells["crtyd"] == lay["placement"]["courtyard_overlaps"]


def test_a_board_no_ruler_can_read_fails_no_grade(tmp_path):
    """Every ruler errors on an empty file; the section says so and stays a section."""
    pcb = tmp_path / "empty.kicad_pcb"
    pcb.write_text("")
    lay = lc.measure(pcb)
    assert lay["gate"] is False
    assert {"veto", "placement", "craft", "fill"} <= set(lay["errors"])
    assert all(v in ("err", None) for v in lc.cells(lay).values())


# --- attach: the hook grade_run calls ------------------------------------------
def test_attach_survives_the_instrument_itself_raising(monkeypatch):
    def boom(pcb):
        raise ImportError("no harness here")  # noqa: TRY003
    monkeypatch.setattr(lc, "measure", boom)
    card = {"layers": {"artifacts": {"pass": True, "pcb": "/nowhere/b.kicad_pcb"}}, "pass": True}

    out = lc.attach(card)

    assert out is card and card["pass"] is True
    assert card["layout"]["gate"] is False
    assert "ImportError: no harness here" in card["layout"]["error"]
    assert card["layout"]["errors"] == {"layout": card["layout"]["error"]}


def test_a_run_with_no_board_gets_no_section(tmp_path):
    run = tmp_path / "run"
    (run / "workdir").mkdir(parents=True)
    card = grade.grade_run(run, {"id": "x", "rubric": {"process": {}}})
    assert "layout" not in card and card["pass"] is False


def test_grade_run_verdict_is_decided_before_the_section(tmp_path, monkeypatch):
    """A section that says the board is terrible changes no verdict (no kicad-cli:
    the workdir has a board file and no schematic, so no artifact layer runs)."""
    run = tmp_path / "run"
    (run / "workdir").mkdir(parents=True)
    (run / "workdir" / "b.kicad_pcb").write_text("(kicad_pcb)")
    awful = {"gate": False, "veto": {"unconnected": 99, "drc_errors": 99},
             "placement": {"courtyard_overlaps": 99, "pad_conflicts": 99}, "errors": {}}
    clean = {"gate": False, "veto": {"unconnected": 0, "drc_errors": 0},
             "placement": {"courtyard_overlaps": 0, "pad_conflicts": 0}, "errors": {}}
    cards = []
    for sec in (awful, clean):
        monkeypatch.setattr(lc, "measure", lambda pcb, sec=sec: sec)
        cards.append(grade.grade_run(run, {"id": "x", "rubric": {"process": {}}}))
    assert cards[0]["layout"] == awful and cards[1]["layout"] == clean
    assert cards[0]["pass"] == cards[1]["pass"]
    assert cards[0]["layers"] == cards[1]["layers"]


# --- reading a section ----------------------------------------------------------
def test_cells_table_and_spread():
    cells = lc.cells(SECTION)
    assert list(cells) == HEADS
    assert (cells["unconn"], cells["crtyd"], cells["via_f"], cells["fill"]) == (2, 1, 1, 0.21)
    assert lc.cells(None) == dict.fromkeys(HEADS)
    other = json.loads(json.dumps(SECTION))
    other["veto"]["unconnected"] = 0
    other["craft"] = {"error": "boom"}
    md = lc.table([("a (PASS)", SECTION), ("b (FAIL)", other), ("c (FAIL)", None)], md=True)
    assert md.splitlines()[0].startswith("| run | unconn | drc |")
    assert "| a (PASS) | 2 | 0 | 1 |" in md and "err" in md.splitlines()[3]
    assert md.splitlines()[4].count("-") == len(HEADS)
    txt = lc.table([("a", SECTION)])
    assert "unconn" in txt.splitlines()[0] and "166" in txt.splitlines()[1]
    sp = lc.spread([SECTION, other])
    assert sp["varies"]["unconn"] == [0, 2, 2]
    assert sp["constant"]["drc"] == 0 and sp["errors"]["vias"] == 1


def test_delivered_board_is_found_under_the_run_dir_not_the_recorded_path(tmp_path):
    run = tmp_path / "scn" / "r1"
    (run / "workdir" / "sub").mkdir(parents=True)
    pcb = run / "workdir" / "sub" / "b.routed.kicad_pcb"
    pcb.write_text("x")
    recorded = "/home/runner/_work/x/r1/workdir/sub/b.routed.kicad_pcb"
    card = {"layers": {"artifacts": {"pcb": recorded}}}
    assert lc.delivered_board(run, card) == pcb
    assert lc.delivered_board(run, {"layers": {"artifacts": {"pcb": None}}}) is None


# --- report.py --------------------------------------------------------------------
def _scored(root: Path, label: str, layout) -> Path:
    run = root / "alpha" / label
    run.mkdir(parents=True)
    card = {"scenario": "alpha", "layers": {"L0_process": {"pass": True}}, "pass": True}
    if layout is not None:
        card["layout"] = layout
    (run / "scorecard.json").write_text(json.dumps(card))
    (run / "meta.json").write_text(json.dumps({
        "scenario": "alpha", "model": "opus", "repo_rev": "abc1234", "started_utc": label[:16]}))
    return run


def test_report_prints_the_columns_and_no_verdict_reads_them(tmp_path, capsys):
    ex = tmp_path / "examples"
    _scored(ex, "20261201_000000Z_opus_abc1234", SECTION)
    _scored(ex, "20261202_000000Z_opus_abc1234", None)          # graded before SR-3257
    broken = json.loads(json.dumps(SECTION))
    broken["craft"] = {"error": "RuntimeError: planted"}
    broken["errors"] = {"craft": "RuntimeError: planted"}
    _scored(ex, "20261203_000000Z_opus_abc1234", broken)
    runs = [report.load_run(p) for p in report.find_runs([ex])]

    assert all(r["layers"] == {"L0_process": "pass"} for r in runs)      # layout is not a layer
    floors = {"floors": {"alpha": {"layers": {"L0_process": {"verdict": "pass"}}}}}
    res = report.check_floors(runs, floors)
    assert not res["confirmed"] and not res["unconfirmed"] and not res["raise_candidates"]
    assert "layout" not in json.dumps(report.propose_floors(runs, floors))

    report.print_layout(runs)
    out = capsys.readouterr().out
    assert "gate: false" in out
    for head in HEADS:
        assert head in out
    assert "20261201_000000Z" in out and "20261202_000000Z" not in out
    assert "ruler error" in out and "craft: RuntimeError: planted" in out
    assert "2 of 3 run(s) carry the section" in out


def test_report_layout_says_so_when_no_run_has_it(tmp_path, capsys):
    _scored(tmp_path / "examples", "20261202_000000Z_opus_abc1234", None)
    report.print_layout([report.load_run(p) for p in report.find_runs([tmp_path / "examples"])])
    assert "no run carries a layout section" in capsys.readouterr().out


# --- the paid panel ------------------------------------------------------------------
def test_paid_panel_carries_and_prints_the_columns(tmp_path):
    sp, pr = _paid("scenario_panel"), _paid("paid_report")
    for name, passed, layout in (("a", True, SECTION), ("b", False, None)):
        d = tmp_path / name / "scn" / "20261202T000000Z_x"
        d.mkdir(parents=True)
        (d / "meta.json").write_text(json.dumps(
            {"harness": {"pass": True}, "turn_totals": {"total_cost_usd": 1.0}}))
        card = {"pass": passed, "layers": {"L0_process": {"pass": passed}}}
        if layout:
            card["layout"] = layout
        (d / "scorecard.json").write_text(json.dumps(card))
    rows = [{"scenario": s, "trial": 0, **sp.read_run(tmp_path / s)} for s in "ab"]

    assert [r["verdict"] for r in rows] == ["pass", "fail"]
    assert "layout" not in rows[0]["layers"]
    assert rows[0]["layout"]["unconn"] == 2 and rows[0]["layout"]["errors"] == []
    assert rows[1]["layout"] is None

    rep = sp.summarize(rows, "claude-opus-5-5", ["a", "b"], 1)
    assert (rep["passed"], rep["n"]) == (1, 2)
    row = pr.compare(pr.extract("scenarios", json.loads(json.dumps(rep))), {})
    text = pr.render([row], [])
    assert "Board layout columns (recorded, not gating; SR-3257)" in text
    assert "| a t0 pass | 2 | 0 | 1 | 0 |" in text
    assert "| b t0" not in text                          # no board, no row
    assert row["status"] == "no_baseline"                # the gate reads rate only

    bare = {**rep, "results": [{**r, "layout": None} for r in rows]}
    plain = pr.compare(pr.extract("scenarios", bare), {})
    assert "Board layout columns" not in pr.render([plain], [])
    keys = ("passed", "n", "status")
    assert [plain[k] for k in keys] == [row[k] for k in keys]
