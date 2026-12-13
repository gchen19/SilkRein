"""SR-2854 — a reconciled KRT run's ``--json-out`` lists the run's routed nets, not the last lap's.

KRT's ``route_summary.merge_summaries`` recounted ``successful`` per net in
SR-2805 but kept ``routed_single`` last-wins, so on the UFBGA-81 fixture the
merged tally ``--json-out`` writes said ``successful: 22`` beside
``routed_single: []`` (the second reconciliation lap recovered nothing). The
fork fix (KRT ``silkroute-0.22.1-2854``) rebuilds the list across passes.

The recorded stdout is SR-2805's real run on that board; the merge here is the
INSTALLED KRT's, so this file goes red if the submodule is repinned to a KRT
without the fix.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from kicad_mcp.autorouter import routability as r

HERE = Path(__file__).parent
STDOUT = (HERE / "datasets/krt_nested_summary_2805/"
          "ufbga81_krt_v0.22.1_7551433e_stdout.txt").read_text()
SPEC = HERE / "datasets/bga_2549/ufbga81_stm32u073_hdi.spec.json"
STILL_OPEN = {"PA5", "PB0", "PB13", "PC5", "PC7", "PC8", "PD2", "PE3", "PE8", "USB_DP"}


def _summaries(stdout: str) -> list[dict]:
    return [json.loads(line[len("JSON_SUMMARY: "):]) for line in stdout.splitlines()
            if line.startswith("JSON_SUMMARY: ")]


def _installed_route_py() -> Path:
    krt = r._find_krt_dir()
    route_py = r._resolve_script(krt, "route.py")
    if route_py is None or not route_py.exists():
        pytest.skip("no KRT checkout")
    return route_py


def _installed_route_summary():
    path = _installed_route_py().parent / "route_summary.py"
    if "NESTED_SCOPE" not in path.read_text(encoding="utf-8", errors="replace"):
        pytest.skip(f"KRT at {path.parent} predates the SR-2805 merge")
    spec = importlib.util.spec_from_file_location("_krt_route_summary_2854", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_merged_routed_single_matches_successful():
    rs = _installed_route_summary()
    merged = rs.merge_summaries(_summaries(STDOUT))
    routed = merged["routed_single"]
    assert merged["successful"] == 22
    assert len(routed) == len(set(routed)) == merged["successful"]   # was 0
    assert not set(routed) & STILL_OPEN
    assert set(merged["failed_single"]) == STILL_OPEN
    # KRT's own MIN line counts the same run.
    assert rs.summary_min(merged)["routed"] == len(routed)


def test_merged_routed_single_agrees_with_our_reader():
    """``_reconciled_summary`` folds the per-pass lists itself; KRT's merged
    list now names the same nets (every name our reader calls routed is in it)."""
    merged = _installed_route_summary().merge_summaries(_summaries(STDOUT))
    ours = r._reconciled_summary(STDOUT)
    assert set(ours["routed_single"]) <= set(merged["routed_single"])
    assert set(ours["failed_single"]) == set(merged["failed_single"])


@pytest.mark.slow
def test_live_json_out_routed_single_matches_successful(tmp_path):
    """The real run (~30 s) with ``--json-out``: the file's list and count agree."""
    from kicad_mcp.authoring import project_builder as pb
    _installed_route_summary()
    res = pb.build_project(json.loads(SPEC.read_text()), tmp_path,
                           project_name="ufbga81_stm32u073_hdi", schematic=False,
                           generate_pours=True, pour_power_planes=True,
                           pour_thermal=False)
    assert res.get("ok"), res.get("error")
    out = tmp_path / "krt_summary.json"
    real_run = r.subprocess.run

    def _spy(cmd, *a, **kw):
        if any(str(c).endswith("route.py") for c in cmd):
            cmd = [*cmd, "--json-out", str(out)]
        return real_run(cmd, *a, **kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(r.subprocess, "run", _spy)
        r.diagnose_routability(Path(res["files"]["pcb"]))
    assert out.exists(), "route.py wrote no --json-out file"
    data = json.loads(out.read_text())
    assert len(data["routed_single"]) == data["successful"]
