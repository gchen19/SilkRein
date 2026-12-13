"""SR-2572 — diagnose_routability's census must cover the board, or say it does not.

On the UFBGA-81 fixture (``tests/datasets/bga_2549/ufbga81_stm32u073_hdi``)
the probe came back ``ok: true`` with a census of 13 of 32 nets and 3 of 81
pads; on the TFBGA-216 one, 9 of 64 and 0 pads. The cause was in the reader of
KRT's stdout, not in KRT's routing: route.py's in-run plane finalize rips a
signal net out of a plane's way and reconnects it with a NESTED
``batch_route`` call, which prints a whole ``JSON_SUMMARY`` of its own
(``scope: "run"``, one net). ``_reconciled_summary`` took that line for the
run, then took the first reconciliation lap for the run too (it overlapped
none of the one-net tally's open nets), and returned the laps.

The captured stdout (``tests/datasets/diagnose_census_2572/``, KRT v0.22.1,
trimmed to the lines the reader parses) is the real run on that board.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import diagnose_routability
from kicad_mcp.autorouter.routability_census import _selected, probe_census

HERE = Path(__file__).parent
STDOUT = (HERE / "datasets/diagnose_census_2572/ufbga81_krt_v0.22.1_stdout.txt").read_text()
SPEC = HERE / "datasets/bga_2549/ufbga81_stm32u073_hdi.spec.json"
_FINALIZE_BANNER_PREFIX = "Plane finalize (#562): repairing"
_FINALIZE_BANNER = (f"{_FINALIZE_BANNER_PREFIX} 1 zone net(s) in-run "
                    "(rip authority over blockers): GND")
FAILED_AT_THE_END = {"PB9", "PA5", "PD2", "PE8", "PB0", "PC8", "USB_DP", "PD3",
                     "PA1", "PC5", "SWCLK", "PC7"}


def _summaries(stdout: str) -> list[dict]:
    return [json.loads(line[len("JSON_SUMMARY: "):]) for line in stdout.splitlines()
            if line.startswith("JSON_SUMMARY: ")]


def _census_nets(s: dict) -> set:
    return (set(s["routed_single"]) | set(s["failed_single"])
            | set(s.get("open_single") or [])
            | {m["net_name"] for m in s["failed_multipoint"]})


@pytest.fixture(scope="module")
def ufbga81_board(tmp_path_factory) -> Path:
    """The fixture board, built board-only (1-2 s) exactly as SR-2549's bench did."""
    from kicad_mcp.authoring import project_builder as pb
    out = tmp_path_factory.mktemp("ufbga81")
    res = pb.build_project(json.loads(SPEC.read_text()), out,
                           project_name="ufbga81_stm32u073_hdi", schematic=False,
                           generate_pours=True, pour_power_planes=True,
                           pour_thermal=False)
    assert res.get("ok"), res.get("error")
    return Path(res["files"]["pcb"])


# --- the reader ---------------------------------------------------------------

def test_the_fixture_has_the_shape_that_broke_the_reader():
    """Four summaries: the main pass (32 nets), the plane finalize's nested
    one-net reconnect stamped ``run``, then two reconciliation laps."""
    s = _summaries(STDOUT)
    assert [x["scope"] for x in s] == ["run", "run", "reconciliation-subset",
                                       "reconciliation-subset"]
    assert len(_census_nets(s[0])) == 32
    assert s[1]["routed_single"] == ["PE3"] and _census_nets(s[1]) == {"PE3"}


def test_the_nested_reconnect_does_not_replace_the_main_pass():
    s = r._reconciled_summary(STDOUT)
    nets = _census_nets(s)
    assert len(nets) == 32                     # was 13 (the reconciliation laps)
    assert set(s["failed_single"]) == FAILED_AT_THE_END
    assert set(s["routed_single"]).isdisjoint(FAILED_AT_THE_END)
    assert len(s["routed_single"]) == 18
    # The plane nets the main pass left open stay failures: the reconciliation
    # did not retry them (their pours came out of the finalize complete), and
    # that implicit closure is deliberately not read as a route.
    assert {m["net_name"] for m in s["failed_multipoint"]} == {"GND", "+3V3"}
    # The main pass's pad tally, not the laps' 3 (or the nested run's 0).
    assert s["multipoint_pads_total"] == 81
    # The counters move with the lists.
    assert (s["successful"], s["failed"]) == (18, 14)


def test_nets_the_reconciliation_skipped_as_connected_are_recoveries():
    """VBUS / USB_CONN_DM were open in the main pass, retried, and skipped
    "Already fully connected" by lap 1; OSC_IN, routed by lap 1, is re-skipped
    by lap 2 and must not be counted twice."""
    s = r._reconciled_summary(STDOUT)
    assert {"VBUS", "USB_CONN_DM", "OSC_IN"} <= set(s["routed_single"])
    assert s["routed_single"].count("OSC_IN") == 1


def test_a_nested_run_that_fails_a_net_reopens_it():
    main = {"routed_single": ["A", "B", "C"], "failed_single": ["D"],
            "failed_multipoint": [], "successful": 3, "failed": 1, "scope": "run"}
    nested = {"routed_single": [], "failed_single": ["B"], "failed_multipoint": [],
              "successful": 0, "failed": 1, "scope": "run"}
    stdout = "\n".join([f"JSON_SUMMARY: {json.dumps(main)}", _FINALIZE_BANNER,
                        f"JSON_SUMMARY: {json.dumps(nested)}"])
    s = r._reconciled_summary(stdout)
    assert s["routed_single"] == ["A", "C"]
    assert set(s["failed_single"]) == {"D", "B"}
    assert s["successful"] == 3                # the main pass's counters stand


def test_without_the_finalize_anchor_an_overlapping_summary_replaces():
    """The anchor is what separates a nested reconnect from a fresh run.
    Without route.py's finalize banner, a later summary naming only nets the
    tally already has is a new run's tally (an in-process plane script's
    batch_route) and replaces it — the rule
    ``test_reconciled_summary_needs_an_anchor_to_fold_even_when_the_nets_overlap``
    pins. The real fixture without its banner falls back to that reading."""
    unanchored = STDOUT.replace(_FINALIZE_BANNER_PREFIX, "Plane step: ")
    assert unanchored != STDOUT
    assert len(_census_nets(r._reconciled_summary(unanchored))) < 32
    # ...and a reconciliation marker closes the finalize: a summary after it
    # is never read as nested.
    main = {"routed_single": ["A", "B"], "failed_single": ["C"], "failed_multipoint": []}
    later = {"routed_single": ["B"], "failed_single": [], "failed_multipoint": []}
    stdout = "\n".join([f"JSON_SUMMARY: {json.dumps(main)}", _FINALIZE_BANNER,
                        "Final reconciliation: retrying 0 incomplete net(s)",
                        f"JSON_SUMMARY: {json.dumps(later)}"])
    assert r._reconciled_summary(stdout) == later


def test_the_finalize_banner_is_krts_own():
    """Pin the anchor against the resolved KRT checkout, as
    ``test_fixture_markers_match_the_installed_krt_source`` pins the
    reconciliation strings: if KRT rewords it, this fails rather than the
    reader silently falling back to replacing the tally."""
    krt = r._find_krt_dir()
    route_py = r._resolve_script(krt, "route.py")
    if route_py is None or not route_py.exists():
        pytest.skip("no KRT checkout to pin the anchor against")
    src = route_py.read_text(encoding="utf-8", errors="replace")
    if "Plane finalize (#562)" not in src:
        pytest.skip(f"KRT at {krt} predates the in-run plane finalize (#562)")
    assert 'print(f"\\nPlane finalize (#562): repairing ' in src
    assert src.index("Plane finalize (#562): repairing") < src.index(
        "Final reconciliation: retrying")


def test_a_later_run_naming_new_nets_still_replaces():
    """Not every second route summary is nested: one that names a net the
    tally never saw is a different run, and the last-line reading stands."""
    a = {"routed_single": ["A"], "failed_single": [], "failed_multipoint": []}
    b = {"routed_single": ["A", "Z"], "failed_single": [], "failed_multipoint": []}
    stdout = "\n".join(f"JSON_SUMMARY: {json.dumps(d)}" for d in (a, b))
    assert r._reconciled_summary(stdout) == b


# --- the census -------------------------------------------------------------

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


def test_diagnose_reports_the_whole_board(ufbga81_board, tmp_path, monkeypatch):
    _fake_krt(monkeypatch, tmp_path, STDOUT)
    out = diagnose_routability(ufbga81_board)
    assert out["ok"] is True and "partial" not in out
    c = out["census"]
    assert c["complete"] is True
    assert c["nets_expected"] == c["nets_reported"] == 32
    assert c["pads_expected"] >= 81
    assert out["summary"]["nets_routed"] + out["summary"]["nets_failed"] == 32
    assert {f["net"] for f in out["failed"]} == FAILED_AT_THE_END | {"GND", "+3V3"}


def test_a_partial_census_is_not_ok(ufbga81_board, tmp_path, monkeypatch):
    """The pre-fix reading — the laps alone — must come back ``ok: False``,
    ``partial: True``, naming what is missing, never as the answer."""
    laps = [ln for ln in STDOUT.splitlines()
            if ln.startswith("JSON_SUMMARY: ")
            and '"reconciliation-subset"' in ln]
    _fake_krt(monkeypatch, tmp_path, "\n".join(laps) + "\n")
    out = diagnose_routability(ufbga81_board)
    assert out["ok"] is False and out["partial"] is True
    c = out["census"]
    assert c["complete"] is False
    assert c["nets_expected"] == 32 and c["nets_reported"] == 13
    assert "VDDA" in c["missing"] and len(c["missing"]) == 19
    assert "census incomplete" in out["reason"]
    # What the probe did see is still there.
    assert {f["net"] for f in out["failed"]} == FAILED_AT_THE_END


def test_route_nets_selection_is_honoured(ufbga81_board):
    c = probe_census(ufbga81_board, routed=[], failed=[],
                     route_nets=["*", "!GND", "!+3V3"])
    assert c["nets_expected"] == 30
    assert "GND" not in c["missing"] and "VDDA" in c["missing"]
    assert probe_census(ufbga81_board, routed=["PB9"], failed=[],
                        route_nets=["PB9"])["complete"] is True


@pytest.mark.parametrize("name,pats,want", [
    ("GND", None, True),
    ("GND", ["!GND"], False),               # exclusion-only implies '*'
    ("VCC", ["!GND"], True),
    ("unconnected-(U1-PA0)", None, False),  # out of every wildcard, as in KRT
    ("unconnected-(U1-PA0)", ["unconnected-(U1-PA0)"], True),
    ("!RESET", ["!RESET"], True),           # literal active-low net name
    ("SD_D0", ["SD_*", "!SD_D0"], False),   # applied in order
])
def test_selection_mirrors_krt(name, pats, want):
    assert _selected(name, pats, {"GND", "VCC", "!RESET", "SD_D0"}) is want
