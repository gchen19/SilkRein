"""SR-3435 — a violation kicad-cli writes twice, byte-identical, is counted once.

kicad-cli 10.0.0 lists some violations more than once, and ``--all-track-errors``
(SR-3423) makes more of them: the hole of a via too close to a pad is written twice.
The one parse of a DRC report (``cli._load_drc_report``, behind ``_drc_raw`` and
``_refill_zones_raw``) collapses them, rewrites the file to match, and records
what it dropped on ``res.duplicate_violations`` and on the kept entry
(``silkroute_duplicates``) — collapsed, never hidden.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest
from silkroute.core import cli as cli_mod
from silkroute.core.drc_duplicates import MARK, collapse_duplicates

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _v(kind: str, desc: str, x: float, severity: str = "error") -> dict:
    return {"type": kind, "severity": severity, "description": desc,
            "items": [{"description": f"Via [E] at {x}", "pos": {"x": x, "y": 10.0},
                       "uuid": "00000000-0000-0000-0006-000000000001"},
                      {"description": "Pad 1 [A] of P1", "pos": {"x": 10.0, "y": 10.0},
                       "uuid": "00000000-0000-0000-0003-000000000001"}]}


def _report() -> dict:
    hole = _v("hole_clearance", "Hole clearance violation (0.2 mm)", 10.45)
    hole2 = _v("hole_clearance", "Hole clearance violation (0.2 mm)", 10.9)
    short = _v("shorting_items", "Items shorting two nets", 10.45)
    return {"source": "probe.kicad_pcb", "kicad_version": "10.0.0",
            "violations": [hole, copy.deepcopy(hole), short, hole2, copy.deepcopy(hole2),
                           copy.deepcopy(hole2)],
            "unconnected_items": [_v("unconnected_items", "Missing connection", 1.0),
                                  _v("unconnected_items", "Missing connection", 1.0)],
            "schematic_parity": []}


# -- the collapse itself ------------------------------------------------------------
def test_byte_identical_entries_collapse_and_are_counted():
    rep = _report()
    out = collapse_duplicates(rep)
    assert out == {"collapsed": 4, "by_list": {"violations": 3, "unconnected_items": 1},
                   "by_type": {"hole_clearance": 3, "unconnected_items": 1}}
    kinds = [(v["type"], v["items"][0]["pos"]["x"], v.get(MARK)) for v in rep["violations"]]
    # order kept: first of each run, marked with the copies dropped
    assert kinds == [("hole_clearance", 10.45, 1), ("shorting_items", 10.45, None),
                     ("hole_clearance", 10.9, 2)]
    assert len(rep["unconnected_items"]) == 1 and rep["unconnected_items"][0][MARK] == 1


def test_entries_that_differ_in_anything_stay():
    rep = _report()
    rep["violations"] = [_v("hole_clearance", "d", 10.45),
                         _v("hole_clearance", "d", 10.4501),           # position
                         _v("hole_clearance", "d2", 10.45),            # description
                         _v("hole_clearance", "d", 10.45, "warning"),  # severity
                         _v("clearance", "d", 10.45)]                  # type
    before = copy.deepcopy(rep["violations"])
    out = collapse_duplicates(rep)
    assert out["by_list"] == {"unconnected_items": 1}
    assert rep["violations"] == before


def test_key_order_does_not_make_an_entry_distinct():
    a = _v("hole_clearance", "d", 10.45)
    b = dict(reversed(list(a.items())))
    rep = {"violations": [a, b]}
    assert collapse_duplicates(rep)["collapsed"] == 1 and rep["violations"] == [{**a, MARK: 1}]


@pytest.mark.parametrize("rep", [None, {}, {"violations": []}, {"violations": "x"}])
def test_nothing_to_collapse_is_a_clean_record(rep):
    assert collapse_duplicates(rep) == {"collapsed": 0, "by_list": {}, "by_type": {}}


# -- the parse every DRC goes through -------------------------------------------------
class _Canned(cli_mod.KiCadCli):
    """Writes a canned report where kicad-cli would."""

    def __init__(self, report: dict):
        self.binary = "kicad-cli"
        self.canned = report

    def _run(self, *args: str) -> cli_mod.CliResult:
        out = Path(args[args.index("-o") + 1])
        out.write_text(json.dumps(self.canned))
        return cli_mod.CliResult(returncode=5, stdout="", stderr="", command=list(args))


@pytest.mark.parametrize("raw", ["drc", "refill"])
def test_both_raw_invocations_collapse_and_rewrite_their_file(tmp_path, raw):
    fake = _Canned(_report())
    pcb = tmp_path / "b.kicad_pcb"
    res = (fake._drc_raw(pcb, report_path=tmp_path / "r.json") if raw == "drc"
           else fake._refill_zones_raw(pcb))
    assert res.duplicate_violations["collapsed"] == 4
    assert len(res.report["violations"]) == 3
    assert json.loads(res.artifacts[0].read_text()) == res.report
    assert res.to_dict()["duplicate_violations"] == res.duplicate_violations


def test_a_report_with_no_repeat_is_left_byte_for_byte(tmp_path):
    rep = _report()
    rep["violations"] = rep["violations"][2:4]
    rep["unconnected_items"] = rep["unconnected_items"][:1]
    fake = _Canned(rep)
    res = fake._drc_raw(tmp_path / "b.kicad_pcb", report_path=tmp_path / "r.json")
    assert res.duplicate_violations == {"collapsed": 0, "by_list": {}, "by_type": {}}
    assert (tmp_path / "r.json").read_text() == json.dumps(rep)


def test_no_report_no_record(tmp_path):
    class Silent(cli_mod.KiCadCli):
        def __init__(self):
            self.binary = "kicad-cli"

        def _run(self, *args):
            return cli_mod.CliResult(returncode=1, stdout="", stderr="boom")

    res = Silent()._drc_raw(tmp_path / "b.kicad_pcb", report_path=tmp_path / "r.json")
    assert res.report is None and res.duplicate_violations is None
    assert "duplicate_violations" not in res.to_dict()


# -- through kicad-cli ------------------------------------------------------------
@needs_cli
def test_run_drc_counts_a_via_hole_once_per_pad(tmp_path):
    """The SR-3423 probe: a via between two pads. With ``--all-track-errors`` kicad-cli
    writes each of its two ``hole_clearance`` entries twice; ``run_drc`` keeps two,
    one per pad, and says it dropped two."""
    from kicad_mcp.drc import run_drc
    from tests.test_drc_all_track_errors_3423 import _project, _via_between_two_pads
    res = run_drc(_project(tmp_path, "via", _via_between_two_pads()), schematic_parity=False)
    holes = [v for v in res.report["violations"] if v["type"] == "hole_clearance"]
    keys = [json.dumps({k: v for k, v in h.items() if k != MARK}, sort_keys=True) for h in holes]
    assert len(keys) == len(set(keys)) == 2
    assert res.duplicate_violations["by_type"].get("hole_clearance") == 2
    assert all(h.get(MARK) == 1 for h in holes)
    assert json.loads(res.artifacts[0].read_text()) == res.report
