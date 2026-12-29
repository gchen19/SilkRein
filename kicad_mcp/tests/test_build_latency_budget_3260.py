"""SR-3260 — a latency budget on ``build_project`` for three small paid-panel specs.

In the paid agent panel ``build_project`` was 76 % of all tool time, and nothing in
the suite went red when a build got slower. These are three specs an agent actually
sent (``tests/data/build_latency_3260/``, cut from the run transcripts): a 4-part RC
filter, a 5-part LDO pod and the 9-part NE555 PWM board that took 65 s in the panel.

Each is built COLD — a fresh interpreter, so no combo memo or emit cache from an
earlier test answers for it — through the MCP tool function, with the options the
agent passed. Two budgets:

* **work**, which does not depend on the box: how many times the sch_gd pipeline ran
  (``pipeline_runs``) and how many candidate builds lever selection paid for
  (``work_bound.stages.lever_candidates``). Both were the same number in every run
  measured, at load 4 and at load 40, and the same the panel's own results reported.
  The ceilings are 1.5x that, so a few more guard builds pass and a second sweep
  does not.
* **CPU seconds** (user+sys of the child and the kicad-cli processes it ran), not wall:
  a loaded box stretches wall time without limit. CPU time stretches too — the NE555
  build is 39 CPU s at load 6 and 103 at load 36 on this 12-core box — so the ceiling
  is about 8x the quiet figure, 3x the loaded one. It catches a build that got several
  times slower, not one that got 30 % slower; the work counts are the tight half.

The NE555 row is ``slow`` (about a minute of CPU): it runs in the nightly slow tier.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_DATA = Path(__file__).parent / "data" / "build_latency_3260"
_TREE = Path(__file__).resolve().parents[1]

#: spec -> (pipeline_runs ceiling, lever-candidate ceiling, CPU-second ceiling).
#: Measured cold (experiments/build_latency_3260/README.md), runs / candidates / CPU s
#: at load 15 and at load 40:
#:   rc_filter_masked    6 /  5 /  5.8 and   7.3
#:   oos_reroute        14 / 13 /  8.4 and  12.3
#:   ne555_pwm_tht      42 / 36 / 55   and 103   (39 at load 6)
#: SR-3535 (``same_ink.COUNT_ON_DRAWN_LINE`` on, which also arms the lever-family
#: rescue guard) took ne555_pwm_tht's lever candidates 36 -> 56 (pipeline runs
#: 42 -> 43, CPU 64 -> 79 s on a quiet 4-core box); its candidate ceiling is
#: 1.5x the new count.
_BUDGET = {
    "rc_filter_masked": (9, 8, 30.0),
    "oos_reroute": (21, 20, 50.0),
    "ne555_pwm_tht": (63, 84, 320.0),
}

_CHILD = r"""
import json, os, sys
from kicad_mcp.tools import authoring
case = json.load(open(sys.argv[1]))
res = authoring.build_project(case["spec"], sys.argv[2], sheet_layout="search",
                              **case["kwargs"])   # #366: the budget is the search engine's
t = os.times()
stages = (res.get("work_bound") or {}).get("stages") or {}
print("RESULT " + json.dumps({
    "ok": res.get("ok"), "cpu_s": t[0] + t[1] + t[2] + t[3],
    "pipeline_runs": res.get("pipeline_runs"),
    "lever_candidates": (stages.get("lever_candidates") or {}).get("count", 0),
    "work_bound_ok": (res.get("work_bound") or {}).get("ok"),
    "reason": res.get("reason"), "board_verdict_first": res.get("board_verdict_first"),
    "files": res.get("files"), "outline_ok": res.get("outline_ok")}))
"""


def cold_build(name: str | Path, out: Path) -> dict:
    """Build one panel spec (a name under ``tests/data/build_latency_3260/``, or a
    case file's path) in a fresh interpreter; its result summary and CPU time."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(_TREE), *filter(None, [env.get("PYTHONPATH")])])
    env["PYTHONHASHSEED"] = "0"
    case = name if isinstance(name, Path) else _DATA / f"{name}.json"
    proc = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", _CHILD, str(case), str(out)],
        capture_output=True, text=True, env=env, cwd=str(_TREE), check=False)
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    assert lines, f"{name}: the build printed no result\n{proc.stderr[-2000:]}"
    return json.loads(lines[-1][len("RESULT "):])


def _params():
    for name in _BUDGET:
        marks = [pytest.mark.slow] if name == "ne555_pwm_tht" else []
        yield pytest.param(name, marks=marks, id=name)


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")
@pytest.mark.parametrize("name", list(_params()))
def test_a_small_panel_build_stays_inside_its_budget(name, tmp_path):
    max_runs, max_candidates, max_cpu_s = _BUDGET[name]
    got = cold_build(name, tmp_path / "out")
    assert got["ok"] is True, got
    assert got["work_bound_ok"] is True, got            # no stage ran into its bound
    assert 0 < got["pipeline_runs"] <= max_runs, (
        f"{name}: the sch_gd pipeline ran {got['pipeline_runs']} times, budget {max_runs}")
    assert got["lever_candidates"] <= max_candidates, (
        f"{name}: lever selection built {got['lever_candidates']} candidates, "
        f"budget {max_candidates}")
    assert got["cpu_s"] <= max_cpu_s, (
        f"{name}: {got['cpu_s']:.0f} CPU s, budget {max_cpu_s:.0f} "
        f"(load {os.getloadavg()[0]:.0f}); pipeline_runs {got['pipeline_runs']}, "
        f"candidates {got['lever_candidates']}")


def test_every_budgeted_spec_is_on_disk():
    assert {p.stem for p in _DATA.glob("*.json")} == set(_BUDGET)


#: SR-3447 — an outline the placement cannot fit is refused before the schematic search.
#: The 4-part RC filter of the budget above, its 30 x 20 mm outline cut to 6 x 4: the
#: refusal is the board tail alone (measured 1.3 s wall at load 48), and NO sch_gd pass
#: runs. Before SR-3447 the same refusal came after the whole schematic stage — on
#: ``soc_bringup_straps`` (SR-3260) about 180 s, twice.
_NO_FIT_CPU_S = 15.0


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")
def test_an_outline_that_cannot_fit_is_refused_before_the_schematic(tmp_path):
    case = json.loads((_DATA / "rc_filter_masked.json").read_text())
    case["spec"]["board"]["size_mm"] = [6, 4]
    path = tmp_path / "rc_filter_no_fit.json"
    path.write_text(json.dumps(case))
    got = cold_build(path, tmp_path / "out")
    assert got["ok"] is False and got["outline_ok"] is False, got
    assert got["board_verdict_first"] is True, got
    # the late verdict's own reason text, unchanged — only sooner
    assert got["reason"].startswith(
        "placement does not fit the requested 6 x 4 mm outline: "), got["reason"]
    assert got["reason"].endswith(
        " — the files were written; see outline_fit and warnings"), got["reason"]
    assert not got["pipeline_runs"], got              # no schematic pass at all
    assert got["files"]["sch"] is None and got["files"]["pcb"], got
    assert not list((tmp_path / "out").glob("*.kicad_sch"))
    assert got["cpu_s"] <= _NO_FIT_CPU_S, (
        f"a refused outline took {got['cpu_s']:.0f} CPU s, budget {_NO_FIT_CPU_S:.0f} "
        f"(load {os.getloadavg()[0]:.0f})")
