"""SR-2854 — a reconciled KRT run's ``--json-out`` lists the run's routed nets, not the last lap's.

KRT's ``route_summary.merge_summaries`` recounted ``successful`` per net in
SR-2805 but kept ``routed_single`` last-wins, so on the UFBGA-81 fixture the
merged tally ``--json-out`` writes said ``successful: 22`` beside
``routed_single: []`` (the second reconciliation lap recovered nothing). Our
0.22.1 KRT rebuilt the list across passes.

The recorded stdout is a real run on that board; the merge here is the
INSTALLED KRT's, so this file goes red if the submodule is repinned to a KRT
without the fix — under ``KICAD_MCP_KRT_REQUIRED`` also when the stamp of our
patch 02 is gone (#908).

Each KRT is given its own log. KRT 0.25 no longer rebuilds the list from the
passes: it grades the shipped board and prints ``JSON_REGRADE``, and its merge
takes the list and the count from there. A 0.22.1 log has no such line, so
0.25 cannot merge it, and it is given a recorded 0.25.0 run (#908).
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from kicad_mcp.autorouter import routability as r
from tests.conftest import KRT_REQUIRED_ENV, require_krt, require_toolchain

HERE = Path(__file__).parent
SPEC = HERE / "datasets/bga_2549/ufbga81_stm32u073_hdi.spec.json"
#: (recorded stdout, nets it left open). 32 nets in all.
RUN_0_22 = ("krt_nested_summary_2805/ufbga81_krt_v0.22.1_7551433e_stdout.txt",
            {"PA5", "PB0", "PB13", "PC5", "PC7", "PC8", "PD2", "PE3", "PE8", "USB_DP"})
RUN_0_25 = ("krt_regrade_908/ufbga81_krt_v0.25.0_657b8f1a_stdout.txt",
            {"+3V3", "PA1", "PB0", "PD1", "PD3"})


def _summaries(stdout: str) -> list[dict]:
    return [json.loads(line[len("JSON_SUMMARY: "):]) for line in stdout.splitlines()
            if line.startswith("JSON_SUMMARY: ")]


def _installed_route_summary():
    require_krt()
    path = r._resolve_script(r._find_krt_dir(), "route.py").parent / "route_summary.py"
    require_toolchain("KRT's SR-2805 merge",
                      "NESTED_SCOPE" in path.read_text(encoding="utf-8", errors="replace"),
                      f"KRT at {path.parent} does not have SilkRein's patches",
                      KRT_REQUIRED_ENV)
    spec = importlib.util.spec_from_file_location("_krt_route_summary_2854", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _merged_run():
    """``(module, stdout, merged tally, open nets)`` of the run recorded with
    the installed KRT's own generation."""
    rs = _installed_route_summary()
    regrades = hasattr(rs, "regrade_record")
    name, still_open = RUN_0_25 if regrades else RUN_0_22
    stdout = (HERE / "datasets" / name).read_text()
    assert ("\nJSON_REGRADE: " in stdout) is regrades
    return rs, stdout, rs.merge_route_summaries(stdout), still_open


@pytest.mark.krt
def test_merged_routed_single_matches_successful():
    rs, stdout, merged, still_open = _merged_run()
    routed = merged["routed_single"]
    assert merged["successful"] == 32 - len(still_open)
    assert len(routed) == len(set(routed)) == merged["successful"]
    # ...while the last lap's own list, what the merge used to give, is short.
    assert len(_summaries(stdout)[-1]["routed_single"]) <= 1
    assert not set(routed) & still_open
    assert set(merged["failed_single"]) == still_open
    # KRT's own MIN line counts the same run.
    assert rs.summary_min(merged)["routed"] == len(routed)


@pytest.mark.krt
def test_merged_routed_single_agrees_with_our_reader():
    """``_reconciled_summary`` folds the per-pass lists itself; KRT's merged
    list now names the same nets (every name our reader calls routed is in it)."""
    _, stdout, merged, _ = _merged_run()
    ours = r._reconciled_summary(stdout)
    assert set(ours["routed_single"]) <= set(merged["routed_single"])
    assert set(ours["failed_single"]) == set(merged["failed_single"])


@pytest.mark.krt
@pytest.mark.slow
def test_live_json_out_routed_single_matches_successful(tmp_path):
    """The real run with ``--json-out``: the file's list and count agree."""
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
        # The file is under test, not the wall (see the live test of SR-2805).
        r.diagnose_routability(Path(res["files"]["pcb"]), timeout_s=900)
    assert out.exists(), "route.py wrote no --json-out file"
    data = json.loads(out.read_text())
    assert len(data["routed_single"]) == data["successful"]
