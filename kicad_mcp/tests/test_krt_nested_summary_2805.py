"""SR-2805 — KRT's own JSON_SUMMARY_MIN tells the truth about the run, and agrees with our reader.

route.py's in-run plane finalize reconnects the nets it rips out of a plane's
way with an in-process ``batch_route`` call. Run as a script, route.py is
``__main__`` and that call loaded a second copy of the module with its own,
empty summary sink, so it stamped its one- or two-net ``JSON_SUMMARY`` with
``scope: "run"``; and KRT's ``merge_summaries`` took ``successful`` last-wins,
so the closing ``JSON_SUMMARY_MIN`` reported the last reconciliation lap's
count. On the UFBGA-81 fixture (``tests/datasets/bga_2549/ufbga81_stm32u073_hdi``)
that was ``routed: 0`` with 22 of 32 nets routed.

Our fix (KRT patch 02, ``krt_patches``) stamps the nested call
``scope: "nested"`` and recounts the merged tally per net. The recorded stdout
(``tests/datasets/krt_nested_summary_2805/``) is the real run on that board
with the fixed KRT, trimmed to the lines the readers parse.

The checks of the installed KRT skip only where no KRT is expected. Under
``KICAD_MCP_KRT_REQUIRED`` a KRT without the stamp fails them (#908): that is a
fix of ours lost in a KRT update, which a skip would hide.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import diagnose_routability
from tests.conftest import KRT_REQUIRED_ENV, require_krt, require_toolchain

HERE = Path(__file__).parent
STDOUT = (HERE / "datasets/krt_nested_summary_2805/"
          "ufbga81_krt_v0.22.1_7551433e_stdout.txt").read_text()
SPEC = HERE / "datasets/bga_2549/ufbga81_stm32u073_hdi.spec.json"
STILL_OPEN = {"PA5", "PB0", "PB13", "PC5", "PC7", "PC8", "PD2", "PE3", "PE8", "USB_DP"}
_MIN_RE = re.compile(r"^JSON_SUMMARY_MIN: (\{.*\})\s*$", re.MULTILINE)


def _summaries(stdout: str) -> list[dict]:
    return [json.loads(line[len("JSON_SUMMARY: "):]) for line in stdout.splitlines()
            if line.startswith("JSON_SUMMARY: ")]


def _min(stdout: str) -> dict:
    found = _MIN_RE.findall(stdout)
    assert len(found) == 1, f"{len(found)} JSON_SUMMARY_MIN lines"
    return json.loads(found[0])


def _fake_krt(monkeypatch, tmp_path, stdout: str):
    class _Proc:
        returncode = 0
        stderr = ""

    _Proc.stdout = stdout
    monkeypatch.setattr(r.subprocess, "run", lambda cmd, **kw: _Proc())
    monkeypatch.setattr(r.KiCadRoutingToolsBackend, "available",
                        lambda self: (True, "ok"))
    monkeypatch.setattr(r.KiCadRoutingToolsBackend, "__init__",
                        lambda self, *a, **k: setattr(self, "dir", tmp_path)
                        or setattr(self, "python", "python3")
                        or setattr(self, "version", "0.22.1"))


@pytest.fixture(scope="module")
def ufbga81_board(tmp_path_factory) -> Path:
    from kicad_mcp.authoring import project_builder as pb
    out = tmp_path_factory.mktemp("ufbga81")
    res = pb.build_project(json.loads(SPEC.read_text()), out,
                           project_name="ufbga81_stm32u073_hdi", schematic=False,
                           generate_pours=True, pour_power_planes=True,
                           pour_thermal=False)
    assert res.get("ok"), res.get("error")
    return Path(res["files"]["pcb"])


# --- the recorded run -----------------------------------------------------------

def test_the_finalize_reconnect_is_stamped_nested():
    s = _summaries(STDOUT)
    assert [x["scope"] for x in s] == ["run", "nested", "reconciliation-subset",
                                       "reconciliation-subset"]
    assert s[1]["routed_single"] == ["OSC_IN", "PD12"]
    # The last lap recovered nothing — what the MIN line used to report.
    assert s[-1]["successful"] == 0


def test_krt_min_line_reports_the_whole_run():
    m = _min(STDOUT)
    assert m["scope"] == "merged"
    assert (m["routed"], m["failed"]) == (22, 10)            # was (0, 10)
    assert set(m["failed_single"]) == STILL_OPEN


def test_the_reader_folds_the_nested_summary_on_its_scope_alone():
    """With the banner gone the scope is the only anchor left, and it is enough
    (the banner path stays for KRTs that stamp the reconnect ``run``)."""
    no_banner = "\n".join(ln for ln in STDOUT.splitlines()
                          if not ln.startswith("Plane finalize (#562)"))
    for stdout in (STDOUT, no_banner):
        s = r._reconciled_summary(stdout)
        assert set(s["failed_single"]) == STILL_OPEN
        assert {"OSC_IN", "PD12", "VDDA", "PB9"} <= set(s["routed_single"])


def test_diagnose_agrees_with_krts_min_line(ufbga81_board, tmp_path, monkeypatch):
    _fake_krt(monkeypatch, tmp_path, STDOUT)
    out = diagnose_routability(ufbga81_board)
    assert out["ok"] is True and out["census"]["complete"] is True
    assert out["summary"]["nets_routed"] == _min(STDOUT)["routed"] == 22
    assert out["summary"]["nets_failed"] == _min(STDOUT)["failed"] == 10
    assert {f["net"] for f in out["failed"]} == STILL_OPEN


# --- the installed KRT -----------------------------------------------------------

def _installed_krt_is_fixed() -> Path:
    require_krt()
    krt = r._find_krt_dir()
    route_py = r._resolve_script(krt, "route.py")
    text = (route_py.parent / "route_summary.py").read_text(encoding="utf-8", errors="replace")
    require_toolchain("KRT's nested-scope stamp (SR-2805)", "NESTED_SCOPE" in text,
                      f"KRT at {krt} does not have SilkRein's patches", KRT_REQUIRED_ENV)
    return route_py


@pytest.mark.krt
def test_installed_krt_stamps_the_finalize_sub_run_nested():
    src = _installed_krt_is_fixed().read_text(encoding="utf-8", errors="replace")
    assert "summary['scope'] = _NESTED_SCOPE" in src
    assert "from route_summary import (SUMMARY_SINK as _SUMMARY_SINK" in src


@pytest.mark.krt
@pytest.mark.slow
def test_live_krt_min_line_matches_the_probe(ufbga81_board):
    """The real run (~30 s on KRT 0.22, ~100 s on 0.25): KRT's MIN count and
    diagnose_routability's count are the same number, whatever KRT's routing
    does on the day."""
    route_py = _installed_krt_is_fixed()
    # Two ways KRT's MIN covers every net: our recount on 0.22
    # (SR-2877), and the final re-grade of 0.25.
    summary_src = (route_py.parent / "route_summary.py").read_text(
        encoding="utf-8", errors="replace")
    counts_every_net = "_uncounted_open" in summary_src or "def regrade_record" in summary_src
    seen: list[str] = []
    real_run = r.subprocess.run

    def _spy(cmd, *a, **kw):
        proc = real_run(cmd, *a, **kw)
        if any(str(c).endswith("route.py") for c in cmd):
            seen.append(proc.stdout or "")
        return proc

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(r.subprocess, "run", _spy)
        # The counts are under test, not the wall: KRT 0.25 needs over 100 s here
        # and passes the default 180 s on a busy machine.
        out = diagnose_routability(ufbga81_board, timeout_s=900)
    assert seen, f"route.py gave no output: {out.get('reason')}"
    m = _min(seen[-1])
    assert out["census"]["complete"] is True
    assert m["routed"] == out["summary"]["nets_routed"]
    # SR-2869: every net is classified exactly once (was 17 + 16 of 32).
    n_nets = len(json.loads(SPEC.read_text())["nets"])
    assert out["summary"]["nets_routed"] + out["summary"]["nets_failed"] == n_nets
    # SR-2877: KRT's MIN classifies every net too -- a net the last lap skipped
    # "Already fully connected" and then broke used to be in neither count
    # (19 + 12 of 32). Fixed in our 0.22.1 KRT; an older KRT's
    # ``failed`` is comparable only when it covers every net.
    if counts_every_net:
        assert m["routed"] + m["failed"] == n_nets
    if counts_every_net or m["routed"] + m["failed"] == n_nets:
        assert m["failed"] == out["summary"]["nets_failed"]
