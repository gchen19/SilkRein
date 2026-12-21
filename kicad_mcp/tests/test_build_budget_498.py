"""#498 — ``build_project`` under a wall-clock budget (``build_budget_seconds``).

The 15-part STM32G030 board in ``tests/data/build_budget_498/`` built in 979 s on a
4-core box, 99 % of it sch_gd lever selection, and wrote no file until the end. Under
a budget the board and project files are written first and the schematic search stops
between candidate builds at a deadline (``sch_gd/build_deadline``,
``authoring/build_budget``). Measured on that board at ``build_budget_seconds=100``:
88-89 s, the sheet the best of the candidates built by then, ERC-clean.

What these hold:

* the deadline module itself (fake clock): inert when none is open;
* a budget that has already run out when the search starts builds no candidate, still
  ships a sheet, says so (``build_budget``, ``lever_selection.reason``, a warning) and
  keeps the cut-short pick out of the combo memo and the reuse record;
* a budget the search never reaches emits the same files as no budget at all;
* (``slow``) the issue's board returns inside its budget through the MCP tool.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from silkroute.authoring.authoring import build_budget
from silkroute.schematic.authoring.sch_gd import build_deadline

_TREE = Path(__file__).resolve().parents[1]
_RC = Path(__file__).parent / "data" / "build_latency_3260" / "rc_filter_masked.json"
_G0 = Path(__file__).parent / "data" / "build_budget_498" / "g0_node.json"
_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


# -- the deadline ----------------------------------------------------------------

def test_no_deadline_open_stops_nothing():
    assert build_deadline.active() is None
    assert build_deadline.stop("lever_candidates") is False
    assert build_deadline.cut_short() is False
    with build_deadline.deadline(None) as d:
        assert d is None and build_deadline.stop("x") is False


def test_a_deadline_stops_only_once_it_has_passed(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(build_deadline, "_clock", lambda: now[0])
    with build_deadline.deadline(10) as d:
        assert build_deadline.stop("lever_candidates") is False
        assert not build_deadline.cut_short()
        now[0] = 110.0
        assert build_deadline.stop("lever_candidates") is True
        assert build_deadline.stop("open_lanes") is True
        assert build_deadline.stop("open_lanes") is True
        assert build_deadline.cut_short()
        assert build_deadline.report(d) == {
            "seconds": 10.0, "elapsed_seconds": 10.0, "hit": True,
            "stopped": ["lever_candidates", "open_lanes"]}
    assert build_deadline.active() is None


@pytest.mark.parametrize("bad", [0, -5, "soon", float("nan")])
def test_a_budget_must_be_a_positive_number(bad):
    with pytest.raises(ValueError, match="build_budget_seconds"):
        build_budget.check(bad)


def test_the_search_deadline_counts_from_the_build_start(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(build_budget, "_clock", lambda: now[0])
    scope = build_budget.BudgetScope(100)
    now[0] = 15.0                           # the board-first write took 15 s
    assert scope.search_seconds() == pytest.approx(build_budget.SEARCH_SHARE * 100 - 15)
    now[0] = 1000.0
    assert scope.search_seconds() == 0.0
    assert build_budget.BudgetScope(None).search_seconds() is None


def test_no_budget_leaves_the_result_alone():
    result = {"ok": True, "warnings": []}
    assert build_budget.stamp(build_budget.BudgetScope(None), result) is result


# -- a build whose budget is gone before the search ------------------------------

@_kicad
def test_a_spent_budget_ships_the_unselected_sheet_and_says_so(tmp_path):
    from silkroute.authoring.authoring.project_builder import build_project
    from silkroute.schematic.authoring.sch_gd import registry_select
    spec = json.loads(_RC.read_text())["spec"]
    memo_before = set(registry_select._REGISTRY_COMBO_CACHE)
    res = build_project(spec, tmp_path, project_name="rc", build_budget_seconds=1e-6)
    blk = res["build_budget"]
    assert blk["search_cut_short"] is True, blk
    assert "lever_candidates" in blk["stopped"], blk
    assert blk["board_first"] == "written", blk
    assert blk["within"] is False             # nothing builds in a microsecond
    sel = res["lever_selection"]
    assert sel["reason"] == "deadline" and sel["combo"] == {}, sel
    assert sel["deadline"]["hit"] is True, sel
    assert any("schematic search was cut short" in w for w in res["warnings"])
    for ext in ("kicad_pro", "kicad_pcb", "kicad_sch"):
        assert (tmp_path / f"rc.{ext}").is_file(), ext
    # a pick the clock cut is never served to a later caller
    assert set(registry_select._REGISTRY_COMBO_CACHE) == memo_before
    assert "deadline" in res["schematic_reuse"]["reason"], res["schematic_reuse"]
    reuse = list(tmp_path.glob("*.reuse.json"))
    assert not reuse or not json.loads(reuse[0].read_text()).get("runs"), reuse


# -- a budget the search never reaches -------------------------------------------

_CHILD = r"""
import json, sys
from kicad_mcp.tools import authoring
spec = json.load(open(sys.argv[1]))["spec"]
res = authoring.build_project(spec, sys.argv[2], project_name="rc",
                              build_budget_seconds=json.loads(sys.argv[3]))
print("RESULT " + json.dumps({"ok": res.get("ok"),
                              "build_budget": res.get("build_budget")}))
"""


def _cold(spec_path: Path, out: Path, budget) -> dict:
    """One MCP-tool build in a fresh interpreter (no memo answers for another)."""
    env = {**os.environ, "PYTHONHASHSEED": "0",
           "PYTHONPATH": os.pathsep.join(filter(None, [str(_TREE),
                                                       os.environ.get("PYTHONPATH")]))}
    proc = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", _CHILD, str(spec_path), str(out),
         json.dumps(budget)],
        capture_output=True, text=True, env=env, cwd=str(_TREE), check=False,
        stdin=subprocess.DEVNULL)
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    assert lines, proc.stderr[-2000:]
    return json.loads(lines[-1][len("RESULT "):])


@_kicad
def test_a_budget_the_search_never_reaches_changes_no_file(tmp_path):
    free = _cold(_RC, tmp_path / "free", None)
    roomy = _cold(_RC, tmp_path / "roomy", 3600)
    assert free["build_budget"] is None
    assert roomy["build_budget"]["search_cut_short"] is False, roomy
    for ext in ("kicad_sch", "kicad_pcb", "kicad_pro"):
        a = (tmp_path / "free" / f"rc.{ext}").read_bytes()
        b = (tmp_path / "roomy" / f"rc.{ext}").read_bytes()
        assert a == b, f"rc.{ext} differs under a budget the search never reached"


# -- the issue's board -------------------------------------------------------------

@_kicad
@pytest.mark.slow
def test_the_g0_board_returns_inside_its_default_budget(tmp_path):
    """979 s without a budget; the MCP tool's default (100 s) must hold. The search
    stops between candidate builds, so allow a fifth over for a loaded box."""
    case = tmp_path / "case.json"
    case.write_text(json.dumps({"spec": json.loads(_G0.read_text())}))
    t0 = time.monotonic()
    got = _cold(case, tmp_path / "out", 100)
    wall = time.monotonic() - t0
    blk = got["build_budget"]
    assert wall <= 120, (wall, blk)
    assert blk["elapsed_seconds"] <= 120, blk
    for ext in ("kicad_pro", "kicad_pcb", "kicad_sch"):
        assert (tmp_path / "out" / f"rc.{ext}").is_file(), ext
