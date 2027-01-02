"""Tests for KRT length/time-matched + impedance + power-neckdown routing
(SR-310 lane 2).

Same three layers as ``test_route_diff_pairs.py``: hermetic CLI-flag pins on
the extended ``route_pcb`` options, wrapper orchestration with a fake
backend/cli (including the independent ``match_report`` contract), and a live
KRT integration test that skips when KRT is absent.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter import length_match as lm
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
from tests.conftest import require_krt

#: SR-1615 — these fake checkouts run under the test interpreter; see the fixture.
pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")

_SUMMARY = {"routed_single": ["DQ0", "DQ1"], "failed_single": [],
            "successful": 2, "failed": 0, "total_time": 0.5}
_STDOUT = f"JSON_SUMMARY: {json.dumps(_SUMMARY)}\n"


def _fake_krt(tmp_path: Path) -> Path:
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "route.py").write_text("# stub\n")
    (d / "rust_router/grid_router.so").write_text("")
    return d


def _backend(tmp_path: Path) -> KiCadRoutingToolsBackend:
    return KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path),
                                    python=sys.executable)


def _patch_run(monkeypatch, calls: list, stdout: str = _STDOUT):
    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")
    monkeypatch.setattr(r.subprocess, "run", fake_run)


def _route(b, tmp_path, monkeypatch, **options):
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_pcb(src, tmp_path / "out.kicad_pcb", options=options)
    return res, calls[0]


# --- backend: extended route_pcb CLI construction ---------------------------

def test_baseline_cmd_has_no_si_flags(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    _, cmd = _route(b, tmp_path, monkeypatch)
    for absent in ("--impedance", "--power-nets", "--length-match-group",
                   "--time-matching", "--meander-amplitude",
                   "--neckdown-length", "--no-power-tap-neckdown",
                   # SR-411 lane 1 finish options are strictly opt-in: omitted
                   # ⇒ KRT's own defaults (board's min_copper_edge_clearance,
                   # no teardrops).
                   "--add-teardrops", "--board-edge-clearance"):
        assert absent not in cmd  # byte-identical baseline invocation


def test_impedance_flag(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    _, cmd = _route(b, tmp_path, monkeypatch, impedance=50.0)
    assert cmd[cmd.index("--impedance") + 1] == "50.0"


def test_teardrops_and_board_edge_clearance_flags(tmp_path, monkeypatch):
    # SR-411 lane 1 (KRT 0.18.2): --add-teardrops / --board-edge-clearance
    # pass through route_pcb's options when explicitly requested.
    b = _backend(tmp_path)
    _, cmd = _route(b, tmp_path, monkeypatch,
                    add_teardrops=True, board_edge_clearance=0.25)
    assert "--add-teardrops" in cmd
    assert cmd[cmd.index("--board-edge-clearance") + 1] == "0.25"


def test_board_edge_clearance_zero_is_an_override_not_an_omit(tmp_path, monkeypatch):
    # 0.0 is a legitimate explicit override (flush-to-edge copper); only
    # None means "let KRT read the board's min_copper_edge_clearance".
    b = _backend(tmp_path)
    _, cmd = _route(b, tmp_path, monkeypatch, board_edge_clearance=0.0)
    assert cmd[cmd.index("--board-edge-clearance") + 1] == "0.0"
    assert "--add-teardrops" not in cmd


def test_length_match_group_flags_repeat(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    _, cmd = _route(
        b, tmp_path, monkeypatch,
        length_match_groups=[["DQ0", "DQ1"], ["CLK*"]],
        length_match_tolerance=0.05, meander_amplitude=0.8)
    idxs = [i for i, t in enumerate(cmd) if t == "--length-match-group"]
    assert len(idxs) == 2
    assert cmd[idxs[0] + 1:idxs[0] + 3] == ["DQ0", "DQ1"]
    assert cmd[idxs[1] + 1] == "CLK*"
    assert cmd[cmd.index("--length-match-tolerance") + 1] == "0.05"
    assert cmd[cmd.index("--meander-amplitude") + 1] == "0.8"
    assert "--time-matching" not in cmd


def test_time_matching_flags(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    _, cmd = _route(
        b, tmp_path, monkeypatch,
        length_match_groups=[["DQ*"]], time_matching=True,
        time_match_tolerance=2.5)
    assert "--time-matching" in cmd
    assert cmd[cmd.index("--time-match-tolerance") + 1] == "2.5"


def test_time_matching_without_groups_is_inert(tmp_path, monkeypatch):
    # time_matching only makes sense per match group; without groups the
    # baseline invocation stays byte-identical.
    b = _backend(tmp_path)
    _, cmd = _route(b, tmp_path, monkeypatch, time_matching=True)
    assert "--time-matching" not in cmd


def test_power_nets_and_neckdown_flags(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    _, cmd = _route(
        b, tmp_path, monkeypatch,
        power_nets=["*VCC*", "*GND*"], power_net_widths=[1.0, 1.2],
        neckdown_length=3.0, neckdown_taper_length=0.4,
        power_tap_neckdown=False)
    i = cmd.index("--power-nets")
    assert cmd[i + 1:i + 3] == ["*VCC*", "*GND*"]
    j = cmd.index("--power-nets-widths")
    assert cmd[j + 1:j + 3] == ["1.0", "1.2"]
    assert cmd[cmd.index("--neckdown-length") + 1] == "3.0"
    assert cmd[cmd.index("--neckdown-taper-length") + 1] == "0.4"
    assert "--no-power-tap-neckdown" in cmd


def test_power_nets_width_mismatch_fails_early(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    out = tmp_path / "out.kicad_pcb"
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_pcb(src, out,
                      options={"power_nets": ["*VCC*", "*GND*"],
                               "power_net_widths": [1.0]})
    assert not res.ok
    assert "must pair one-to-one" in (res.reason or "")
    assert calls == []       # KRT never invoked on a bad request
    assert not out.exists()  # and no fake '.routed' board left at pcb_out


def test_power_widths_without_nets_rejected(tmp_path, monkeypatch):
    # Widths without nets used to be silently discarded (routed ok=True with
    # the wide-power request dropped) — both mismatch directions now error.
    b = _backend(tmp_path)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    out = tmp_path / "out.kicad_pcb"
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_pcb(src, out, options={"power_net_widths": [1.0]})
    assert not res.ok
    assert "must pair one-to-one" in (res.reason or "")
    assert calls == [] and not out.exists()


# --- wrapper orchestration ---------------------------------------------------

class _FakeBackend:
    name = "fake-krt"

    def __init__(self, *, ok=True):
        self._ok = ok
        self.calls: list = []

    def available(self):
        return (True, "")

    def route_pcb(self, pcb_in, pcb_out, *, nets=None, locked_nets=None,
                  options=None, timeout_s=0):
        self.calls.append({"nets": nets, "options": options})
        if self._ok:
            Path(pcb_out).write_text("(kicad_pcb matched)")
        return AutorouterResult(
            ok=self._ok, backend=self.name, pcb_out=Path(pcb_out),
            stats={"routed_single": ["DQ0", "DQ1"], "failed_single": []},
            reason=None if self._ok else "route failed")


class _FakeCli:
    def drc(self, pcb, report_path=None, schematic_parity=True, **_kw):
        return SimpleNamespace(report={"violations": [],
                                       "unconnected_items": []})

    def refill_zones(self, pcb, **_kw):  # pragma: no cover
        raise AssertionError("refill on a pour-less board")


def _board(tmp_path: Path) -> Path:
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    return pcb


def test_wrapper_measures_match_independently(tmp_path, monkeypatch):
    seen: dict = {}

    def fake_analyze(pcb_path, groups, *, tolerance_mm=None, tolerance_ps=None, pin_delay_ps=None):
        seen.update(pcb=Path(pcb_path), groups=groups,
                    tolerance_mm=tolerance_mm, tolerance_ps=tolerance_ps)
        return {"ok": True, "all_matched": True, "groups": [], "warnings": []}

    monkeypatch.setattr(lm, "analyze_length_match", fake_analyze)
    b = _FakeBackend()
    out = lm.route_length_matched(
        _board(tmp_path), backend=b, cli=_FakeCli(),
        length_match_groups=[["DQ0", "DQ1"]], length_match_tolerance_mm=0.05)
    assert out["ok"]
    assert out["match_report"]["all_matched"] is True
    assert out["amplitude_fallback_used"] is False
    # Measured off the ROUTED board, against the SAME tolerance requested.
    assert seen["pcb"].name == "board.matched.a1.kicad_pcb"
    assert seen["groups"] == [["DQ0", "DQ1"]]
    assert seen["tolerance_mm"] == 0.05 and seen["tolerance_ps"] is None
    # The router saw the same groups.
    assert b.calls[0]["options"]["length_match_groups"] == [["DQ0", "DQ1"]]


def test_wrapper_forwards_teardrops_and_edge_clearance(tmp_path):
    # SR-411 lane 1: the _mm kwargs land in route_pcb's options under the
    # backend's bare names; defaults stay off/None.
    b = _FakeBackend()
    lm.route_length_matched(_board(tmp_path), backend=b, cli=_FakeCli(),
                            add_teardrops=True, board_edge_clearance_mm=0.3)
    opts = b.calls[0]["options"]
    assert opts["add_teardrops"] is True
    assert opts["board_edge_clearance"] == 0.3

    b2 = _FakeBackend()
    lm.route_length_matched(_board(tmp_path), backend=b2, cli=_FakeCli())
    opts2 = b2.calls[0]["options"]
    assert opts2["add_teardrops"] is False
    assert opts2["board_edge_clearance"] is None


def test_wrapper_time_matching_grades_ps(tmp_path, monkeypatch):
    seen: dict = {}

    def fake_analyze(pcb_path, groups, *, tolerance_mm=None, tolerance_ps=None, pin_delay_ps=None):
        seen.update(tolerance_mm=tolerance_mm, tolerance_ps=tolerance_ps)
        return {"ok": True, "all_matched": False, "groups": [], "warnings": []}

    monkeypatch.setattr(lm, "analyze_length_match", fake_analyze)
    out = lm.route_length_matched(
        _board(tmp_path), backend=_FakeBackend(), cli=_FakeCli(),
        length_match_groups=[["DQ*"]], time_matching=True,
        time_match_tolerance_ps=2.0, amplitude_fallback=False)
    assert seen == {"tolerance_mm": None, "tolerance_ps": 2.0}
    assert out["match_report"]["all_matched"] is False  # honest verdict


def test_wrapper_amplitude_fallback_adopts_verified_retry(tmp_path, monkeypatch):
    verdicts = iter([False, True])  # first attempt misses, retry verifies

    def fake_analyze(pcb_path, groups, **kw):
        return {"ok": True, "all_matched": next(verdicts),
                "groups": [], "worst": {"group": "g", "length_spread_mm": 0.44,
                                        "skew_ps": 3.1},
                "warnings": []}

    monkeypatch.setattr(lm, "analyze_length_match", fake_analyze)
    b = _FakeBackend()
    out = lm.route_length_matched(
        _board(tmp_path), backend=b, cli=_FakeCli(),
        length_match_groups=[["DQ0", "DQ1"]], meander_amplitude_mm=1.0)
    # Ladder rung 1 (half amplitude — the measured winner for quantization
    # overshoots) verifies matched → adopted, ladder stops there.
    assert [c["options"]["meander_amplitude"] for c in b.calls] == [1.0, 0.5]
    assert out["amplitude_fallback_used"] is True
    assert out["meander_amplitude_used"] == 0.5
    assert out["amplitude_fallback_first_worst"]["length_spread_mm"] == 0.44
    assert out["match_report"]["all_matched"] is True


def test_wrapper_fallback_sub_bump_rung_adopts(tmp_path, monkeypatch):
    # Halving still misses (sub-bump deficit); the miss-derived rung lands.
    verdicts = iter([False, False, True])

    def fake_analyze(pcb_path, groups, **kw):
        return {"ok": True, "all_matched": next(verdicts), "groups": [],
                "worst": {"group": "g", "length_spread_mm": 0.3,
                          "skew_ps": 2.1},
                "warnings": []}

    monkeypatch.setattr(lm, "analyze_length_match", fake_analyze)
    b = _FakeBackend()
    out = lm.route_length_matched(
        _board(tmp_path), backend=b, cli=_FakeCli(),
        length_match_groups=[["DQ0", "DQ1"]], meander_amplitude_mm=1.0)
    # Rung 2 = spread/2 + 2*chamfer = 0.35 (strictly tighter than 0.5).
    assert [c["options"]["meander_amplitude"] for c in b.calls] == \
        [1.0, 0.5, 0.35]
    assert out["amplitude_fallback_used"] is True
    assert out["meander_amplitude_used"] == 0.35


def test_wrapper_amplitude_fallback_keeps_first_on_full_miss(tmp_path, monkeypatch):
    monkeypatch.setattr(
        lm, "analyze_length_match",
        lambda *a, **k: {"ok": True, "all_matched": False, "groups": [],
                        "worst": None, "warnings": []})
    b = _FakeBackend()
    out = lm.route_length_matched(
        _board(tmp_path), backend=b, cli=_FakeCli(),
        length_match_groups=[["DQ0", "DQ1"]], meander_amplitude_mm=1.0)
    # Whole ladder walked (half, then the 0.25 floor), nothing verified →
    # the first board is kept and the miss stays visible.
    assert [c["options"]["meander_amplitude"] for c in b.calls] == \
        [1.0, 0.5, 0.25]
    assert out["amplitude_fallback_used"] is False
    assert out["meander_amplitude_used"] == 1.0  # first board kept
    assert out["match_report"]["all_matched"] is False


def test_retry_amplitude_derivation():
    # Sub-bump deficit: sized so ONE bump adds ≈ the measured spread —
    # blind halving (0.5) provably overshoots a 0.3 mm deficit.
    assert lm._retry_amplitude(1.0, {"length_spread_mm": 0.3}) == 0.35
    # Large miss: halving is already the tighter bound — preserved.
    assert lm._retry_amplitude(1.0, {"length_spread_mm": 2.0}) == 0.5
    # Tiny/absent miss: floored at the smallest workable riser.
    assert lm._retry_amplitude(1.0, {"length_spread_mm": 0.02}) == 0.25
    assert lm._retry_amplitude(1.0, None) == 0.25


def test_wrapper_expands_pattern_groups_for_verification(tmp_path, monkeypatch):
    # KRT expands fnmatch patterns when routing; the independent verifier
    # must grade the SAME nets — a raw glob would resolve to nothing,
    # yield all_matched=None, and disable the fallback.
    seen: dict = {}

    def fake_analyze(pcb_path, groups, **kw):
        seen["groups"] = groups
        return {"ok": True, "all_matched": True, "groups": [], "warnings": []}

    monkeypatch.setattr(lm, "analyze_length_match", fake_analyze)
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text('(kicad_pcb (net 1 "DQ0") (net 2 "DQ1") (net 3 "CLK"))')
    out = lm.route_length_matched(
        pcb, backend=_FakeBackend(), cli=_FakeCli(),
        length_match_groups=[["DQ*"]])
    assert seen["groups"] == [["DQ0", "DQ1"]]
    assert out["match_report"]["all_matched"] is True


def test_wrapper_underexpanded_pattern_warns(tmp_path, monkeypatch):
    monkeypatch.setattr(
        lm, "analyze_length_match",
        lambda *a, **k: {"ok": True, "all_matched": None, "groups": [],
                        "warnings": []})
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text('(kicad_pcb (net 1 "DQ0"))')   # pattern matches only one
    out = lm.route_length_matched(
        pcb, backend=_FakeBackend(), cli=_FakeCli(),
        length_match_groups=[["DQ*"]])
    assert any("no skew verdict possible" in w
               for w in out["match_report"]["warnings"])


def test_wrapper_auto_group_flagged_unverifiable(tmp_path, monkeypatch):
    monkeypatch.setattr(
        lm, "analyze_length_match",
        lambda *a, **k: {"ok": True, "all_matched": True, "groups": [],
                         "warnings": []})
    out = lm.route_length_matched(
        _board(tmp_path), backend=_FakeBackend(), cli=_FakeCli(),
        length_match_groups=[["auto"]])
    assert any("not independently verified" in w
               for w in out["match_report"]["warnings"])


def test_wrapper_no_groups_no_match_report(tmp_path):
    out = lm.route_length_matched(
        _board(tmp_path), backend=_FakeBackend(), cli=_FakeCli(),
        impedance_ohms=50.0)
    assert out["ok"]
    assert "match_report" not in out
    assert out["drc_delta"]["totals"]["net"] == 0


def test_wrapper_failure_short_circuits(tmp_path):
    out = lm.route_length_matched(
        _board(tmp_path), backend=_FakeBackend(ok=False), cli=_FakeCli(),
        length_match_groups=[["DQ*"]])
    assert not out["ok"]
    assert out["reason"] == "route failed"
    assert "match_report" not in out and "pcb_out" not in out


# --- live integration (real KRT; skips when absent) -------------------------

def _fused_same_net_arms(pcb_text: str, tol: float = 1e-6) -> list[tuple]:
    """Parallel same-net segments whose centrelines sit closer than the track
    WIDTH while their spans overlap — meander arms fused into one copper blob.

    KiCad's DRC cannot see this (same-net copper never violates clearance), and
    the length reader sums centrelines, so a fused trombone "adds length" that
    does not exist electrically. SR-1567 item 3 measured exactly that on this
    test's fixture at KRT 0.15.11: DQ0's arms 0.2 mm apart at 0.3 mm width,
    reported as a 0.123 mm spread, matched — a green that was never true.
    Upstream KRT #501 fixed the pitch (2 x width); 0.22.0 refuses the run
    instead of fusing it.
    """
    import re
    nets = dict(re.findall(r'\(net (\d+) "([^"]*)"\)', pcb_text))
    by_net: dict[str, list[tuple[float, ...]]] = {}
    for m in re.finditer(
            r'\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) '
            r'([-\d.]+)\)\s+\(width ([\d.]+)\).*?\(net (\d+)\)', pcb_text, re.DOTALL):
        by_net.setdefault(nets.get(m.group(6), m.group(6)), []).append(
            tuple(map(float, m.groups()[:5])))
    fused = []
    for net, segs in by_net.items():
        for i, a in enumerate(segs):
            for b in segs[i + 1:]:
                for fixed, span in ((1, 0), (0, 1)):   # horizontal, vertical
                    if abs(a[fixed] - a[fixed + 2]) > tol or abs(b[fixed] - b[fixed + 2]) > tol:
                        continue
                    gap = abs(a[fixed] - b[fixed])
                    lo_a, hi_a = sorted((a[span], a[span + 2]))
                    lo_b, hi_b = sorted((b[span], b[span + 2]))
                    if (gap > tol and gap < max(a[4], b[4]) - tol
                            and min(hi_a, hi_b) - max(lo_a, lo_b) > tol):
                        fused.append((net, round(gap, 4), max(a[4], b[4])))
    return fused


def test_the_fused_arm_detector_sees_the_0_15_11_trombone():
    """The detector's own control, on the geometry SR-1567 measured: 0.15.11's
    DQ0 arms at y = 103.8 / 104.0 / 104.2, 0.3 mm wide (fused), against a
    2 x width pitch (honest)."""
    def seg(x1, y1, x2, y2, w):
        return (f'(segment (start {x1} {y1}) (end {x2} {y2}) (width {w}) '
                f'(layer "F.Cu") (net 1))')
    head = '(net 1 "DQ0")'
    fused = "\n".join([head, seg(146.4, 103.8, 146.7, 103.8, 0.3),
                       seg(146.4, 104.0, 147.0, 104.0, 0.3),
                       seg(146.7, 104.2, 147.0, 104.2, 0.3)])
    honest = "\n".join([head, seg(146.4, 103.8, 146.7, 103.8, 0.2),
                        seg(146.4, 104.2, 147.0, 104.2, 0.2)])
    colinear = "\n".join([head, seg(1, 1, 2, 1, 0.3), seg(2, 1, 3, 1, 0.3)])
    assert _fused_same_net_arms(fused)
    assert _fused_same_net_arms(honest) == []
    assert _fused_same_net_arms(colinear) == []


@pytest.mark.krt
def test_route_length_matched_live(tmp_path):
    require_krt()
    backend = KiCadRoutingToolsBackend()
    # SR-1567 item 3: re-recorded at the pinned 0.22.0; #908: measured on 0.25.0;
    # #1373: on 0.26.0. Those are the only versions this fixture + width was measured on.
    from tests.util.krt_calibration import krt_version_calibrated
    krt_version_calibrated({(0, 22), (0, 25), (0, 26)}, what="length-matched DQ0/DQ1 meander")
    from kicad_mcp.authoring.pcb_writer import build_pcb

    # Two nets of deliberately different pad spans → the matcher must meander
    # the shorter one. R1-R3 sit farther apart than R2-R4 after placement.
    spec = {
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "0603"},
            {"ref": "R2", "value": "1k", "footprint": "0603"},
            {"ref": "R3", "value": "1k", "footprint": "0603"},
            {"ref": "R4", "value": "1k", "footprint": "0603"},
        ],
        "nets": [
            {"name": "DQ0", "nodes": [["R1", "1"], ["R3", "1"]]},
            {"name": "DQ1", "nodes": [["R2", "1"], ["R4", "1"]]},
        ],
    }
    pcb = tmp_path / "lanes.kicad_pcb"
    built = build_pcb(spec, pcb, place_board=True)
    assert built["ok"]

    # 0.2 mm, not the board's 0.3 mm Default: KRT >= SR-501 pitches meander arms
    # at 2 x width and needs a straight run of 12 x chamfer (chamfer = width)
    # to lay one bump. At 0.3 mm both 2.05 mm runs are "too-short" and 0.22.0
    # honestly reports "Can't fit more bumps (got 0, need 1)", spread 1.325 mm.
    # Measured 2026-09-13 at 0.22.0 with 0.2 mm (the route itself differs at
    # that width): spread 0.041 mm, amplitude 1.0, 24 segments, no fused arms,
    # DRC 0 violations / 0 unconnected.
    out = lm.route_length_matched(
        pcb, out_pcb=tmp_path / "matched.kicad_pcb", nets=["DQ*"],
        length_match_groups=[["DQ0", "DQ1"]],
        length_match_tolerance_mm=0.2, track_width_mm=0.2, verify=False,
        backend=backend, timeout_s=180.0)
    assert out["ok"], out.get("reason")
    rep = out["match_report"]
    assert rep["groups"], rep  # both nets measured
    grp = rep["groups"][0]
    # The independent measurement must show the group actually matched...
    assert grp["matched"] is True, (grp, out["meander_amplitude_used"])
    # ...with length that exists as copper, not fused arms a centreline sum
    # counts and DRC cannot see.
    fused = _fused_same_net_arms((tmp_path / "matched.kicad_pcb").read_text())
    assert fused == [], fused
