"""Tests for KRT differential-pair routing (SR-310 lane 1).

Three layers, mirroring ``test_diagnose_routability.py``:

* **Backend CLI/stats tests** (hermetic): a fake KRT checkout + patched
  ``subprocess.run`` pin the ``route_diff.py`` invocation (which flags fire
  for which options) and the ``JSON_SUMMARY`` → ``stats`` mapping. KRT's CLI
  surface is the thing most likely to drift across its releases.
* **Wrapper orchestration tests** (hermetic): a fake backend + fake KiCadCli
  drive ``autorouter.diff_pair.route_diff_pairs`` — the single-ended
  follow-up sequencing, its failure isolation, and the DRC-delta contract.
* **Integration test** (``test_route_diff_pairs_live``): real KRT on a tiny
  emitted two-pair board. Skips cleanly when KRT isn't installed/built.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter import diff_pair as dp
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

#: SR-1615 — these fake checkouts run under the test interpreter; see the fixture.
pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")

# A faithful trailing JSON_SUMMARY in route_diff.py's format (see its summary
# construction): pair-level result lists + swap reports + follow-up nets.
_DIFF_SUMMARY = {
    "routed_diff_pairs": ["USB_D", "LVDS_CLK"],
    "failed_diff_pairs": ["LVDS_D0"],
    "single_ended_diff_pairs": ["AUX"],
    "ripup_success_pairs": [],
    "rerouted_pairs": [],
    "polarity_swapped_pairs": ["USB_D"],
    "single_ended_followup_nets": ["AUX_P", "AUX_N"],
    "target_swaps": [{"pair1": "LVDS_CLK", "pair2": "LVDS_D0"}],
    "layer_swaps": 0,
    "successful": 4,
    "failed": 2,
    "total_time": 1.23,
    "total_iterations": 4567,
    "total_vias": 3,
}
_DIFF_STDOUT = (
    "Routing complete\n"
    f"JSON_SUMMARY: {json.dumps(_DIFF_SUMMARY)}\n"
)


def _fake_krt(tmp_path: Path, *, with_route_diff: bool = True,
              polarity: str = "new") -> Path:
    """A directory that passes ``available()`` (route.py + rust core).

    ``polarity`` seeds the route_diff.py stub with the version's polarity flag
    string so the backend's ``_supports_polarity_swap_nets`` detection is
    exercised: ``"new"`` → KRT ≥0.18 (``--polarity-swap-nets``); ``"old"`` →
    0.15.x (``--no-fix-polarity``)."""
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "route.py").write_text("# stub\n")
    if with_route_diff:
        flag = ("--polarity-swap-nets" if polarity == "new"
                else "--no-fix-polarity")
        (d / "route_diff.py").write_text(f"# stub add_argument({flag!r})\n")
    (d / "rust_router/grid_router.so").write_text("")
    return d


def _backend(tmp_path: Path, **kw) -> KiCadRoutingToolsBackend:
    return KiCadRoutingToolsBackend(
        krt_dir=_fake_krt(tmp_path, **kw), python=sys.executable)


def _patch_run(monkeypatch, calls: list, stdout: str = _DIFF_STDOUT,
               returncode: int = 0):
    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")
    monkeypatch.setattr(r.subprocess, "run", fake_run)


# --- backend: capabilities + CLI construction + stats -----------------------

def test_capabilities_declare_diff_pair(tmp_path):
    caps = _backend(tmp_path).capabilities()
    assert caps.diff_pair is True
    assert caps.plane_stitch is True  # route/repair/stitch_planes (SR-411 lane 2)
    assert caps.teardrops is True  # --add-teardrops pass-through (SR-411 lane 1)


def test_route_diff_pairs_cmd_defaults(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_diff_pairs(src, tmp_path / "out.kicad_pcb")
    assert res.ok
    (cmd,) = calls
    assert cmd[1].endswith("route_diff.py")
    assert "--overwrite" in cmd
    assert cmd[cmd.index("--grid-step") + 1] == "0.1"
    # No project file → the gap defaults to KiCad's built-in 0.25 (what DRC's
    # diff_pair_gap_out_of_range grades against) + the 10 µm quantization
    # margin — NOT KRT's 0.101.
    assert cmd[cmd.index("--diff-pair-gap") + 1] == "0.26"
    # Default fix_polarity=True on a ≥0.18 KRT opts INTO swaps for all pairs
    # (0.18.x default is swaps-off, so the flag is required).
    assert cmd[cmd.index("--polarity-swap-nets") + 1] == "*"
    # GND vias stay ON (no negating flag), no optional geometry flags, no net
    # restriction, and never the retired --no-fix-polarity on a new KRT.
    for absent in ("--no-fix-polarity", "--no-gnd-vias",
                   "--diff-pair-intra-match",
                   "--impedance", "--schematic-dir", "--nets",
                   # SR-411 lane 1 finish options are strictly opt-in: omitted
                   # ⇒ KRT's own defaults (board's min_copper_edge_clearance,
                   # no teardrops) — baseline invocation stays byte-identical.
                   "--add-teardrops", "--board-edge-clearance"):
        assert absent not in cmd


def test_route_diff_pairs_gap_and_width_from_netclass(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    (tmp_path / "in.kicad_pro").write_text(json.dumps({
        "net_settings": {"classes": [{
            "name": "Default", "clearance": 0.15, "track_width": 0.2,
            "diff_pair_gap": 0.18, "diff_pair_width": 0.12}]}}))
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_diff_pairs(src, tmp_path / "out.kicad_pcb")
    (cmd,) = calls
    # Pair geometry comes from the netclass diff-pair rule (+10 µm margin),
    # not the single-ended track width; clearance still from the netclass.
    assert cmd[cmd.index("--diff-pair-gap") + 1] == "0.19"
    assert cmd[cmd.index("--track-width") + 1] == "0.12"
    assert cmd[cmd.index("--clearance") + 1] == "0.15"
    assert res.stats["probe_geometry"] == {
        "clearance": 0.15, "track_width": 0.12, "gap": 0.19}


def test_route_diff_pairs_explicit_gap_is_exact(tmp_path, monkeypatch):
    # An agent-chosen gap is passed through unpadded — even one below the
    # clearance (their call; the DRC delta will say so).
    b = _backend(tmp_path)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    calls: list = []
    _patch_run(monkeypatch, calls)
    b.route_diff_pairs(src, tmp_path / "out.kicad_pcb",
                       options={"gap": 0.101})
    (cmd,) = calls
    assert cmd[cmd.index("--diff-pair-gap") + 1] == "0.101"


def test_route_diff_pairs_cmd_full_options(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    sch_dir = tmp_path / "sch"
    sch_dir.mkdir()
    calls: list = []
    _patch_run(monkeypatch, calls)
    b.route_diff_pairs(
        src, tmp_path / "out.kicad_pcb", nets=["*USB*", "LVDS_*"],
        options={"gap": 0.15, "clearance": 0.2, "track_width": 0.25,
                 "via_size": 0.5, "via_drill": 0.3, "impedance": 90.0,
                 "grid_step": 0.05, "intra_pair_match": True,
                 "fix_polarity": False, "gnd_vias": False,
                 "add_teardrops": True, "board_edge_clearance": 0.3,
                 "schematic_dir": str(sch_dir)})
    (cmd,) = calls
    assert cmd[cmd.index("--diff-pair-gap") + 1] == "0.15"
    assert cmd[cmd.index("--clearance") + 1] == "0.2"
    assert cmd[cmd.index("--track-width") + 1] == "0.25"
    assert cmd[cmd.index("--via-size") + 1] == "0.5"
    assert cmd[cmd.index("--via-drill") + 1] == "0.3"
    assert cmd[cmd.index("--impedance") + 1] == "90.0"
    assert cmd[cmd.index("--grid-step") + 1] == "0.05"
    assert "--diff-pair-intra-match" in cmd
    # fix_polarity=False on a ≥0.18 KRT → simply omit (swaps default off);
    # the retired --no-fix-polarity is never emitted.
    assert "--no-fix-polarity" not in cmd
    assert "--polarity-swap-nets" not in cmd
    assert "--no-gnd-vias" in cmd
    # SR-411 lane 1 (KRT 0.18.2): the finish options pass straight through.
    assert "--add-teardrops" in cmd
    assert cmd[cmd.index("--board-edge-clearance") + 1] == "0.3"
    # schematic_dir is resolved to an ABSOLUTE path — the subprocess runs
    # with cwd=<KRT checkout>, where a relative path would silently miss.
    assert cmd[cmd.index("--schematic-dir") + 1] == str(sch_dir.resolve())
    i = cmd.index("--nets")
    assert cmd[i + 1:i + 3] == ["*USB*", "LVDS_*"]


# --- polarity flag mapping across KRT versions (SR-310 0.18.2 drift) ----------

def _run_diff(b, tmp_path, monkeypatch, **options):
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    calls: list = []
    _patch_run(monkeypatch, calls)
    b.route_diff_pairs(src, tmp_path / "out.kicad_pcb", options=options)
    return calls[0]


def test_polarity_new_krt_enables_swaps_by_default(tmp_path, monkeypatch):
    # ≥0.18 swaps default OFF, so fix_polarity=True must OPT IN.
    cmd = _run_diff(_backend(tmp_path, polarity="new"), tmp_path, monkeypatch)
    assert cmd[cmd.index("--polarity-swap-nets") + 1] == "*"
    assert "--no-fix-polarity" not in cmd


def test_polarity_new_krt_disable_omits(tmp_path, monkeypatch):
    cmd = _run_diff(_backend(tmp_path, polarity="new"), tmp_path, monkeypatch,
                    fix_polarity=False)
    assert "--polarity-swap-nets" not in cmd
    assert "--no-fix-polarity" not in cmd


def test_polarity_new_krt_custom_patterns(tmp_path, monkeypatch):
    cmd = _run_diff(_backend(tmp_path, polarity="new"), tmp_path, monkeypatch,
                    polarity_swap_nets=["USB*", "LVDS_*"])
    i = cmd.index("--polarity-swap-nets")
    assert cmd[i + 1:i + 3] == ["USB*", "LVDS_*"]


def test_polarity_old_krt_maps_to_no_fix_polarity(tmp_path, monkeypatch):
    # 0.15.x swaps default ON: fix_polarity=True omits, False disables with
    # the legacy flag — and the new flag is never emitted to an old KRT.
    b = _backend(tmp_path, polarity="old")
    on = _run_diff(b, tmp_path, monkeypatch)
    assert "--no-fix-polarity" not in on and "--polarity-swap-nets" not in on
    off = _run_diff(b, tmp_path, monkeypatch, fix_polarity=False)
    assert "--no-fix-polarity" in off and "--polarity-swap-nets" not in off


def test_route_diff_pairs_missing_schematic_dir_fails_before_copy(tmp_path):
    b = _backend(tmp_path)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    out = tmp_path / "out.kicad_pcb"
    res = b.route_diff_pairs(src, out,
                             options={"schematic_dir": str(tmp_path / "nope")})
    assert not res.ok
    assert "does not exist" in (res.reason or "")
    # The early failure must not leave a board at the output path.
    assert not out.exists()


def test_route_diff_pairs_stats_from_summary(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    _patch_run(monkeypatch, [])
    res = b.route_diff_pairs(src, tmp_path / "out.kicad_pcb")
    assert res.stats["routed_diff_pairs"] == ["USB_D", "LVDS_CLK"]
    assert res.stats["failed_diff_pairs"] == ["LVDS_D0"]
    assert res.stats["single_ended_diff_pairs"] == ["AUX"]
    assert res.stats["polarity_swapped_pairs"] == ["USB_D"]
    assert res.stats["single_ended_followup_nets"] == ["AUX_P", "AUX_N"]
    assert res.stats["target_swaps"] == [
        {"pair1": "LVDS_CLK", "pair2": "LVDS_D0"}]
    assert res.stats["total_vias"] == 3
    assert res.stats["summary"]["total_iterations"] == 4567


def test_route_diff_pairs_missing_script_fails_cleanly(tmp_path):
    b = _backend(tmp_path, with_route_diff=False)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    res = b.route_diff_pairs(src, tmp_path / "out.kicad_pcb")
    assert not res.ok
    assert "route_diff.py missing" in (res.reason or "")


def test_route_diff_pairs_nonzero_exit_is_failure(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    _patch_run(monkeypatch, [], stdout="boom\n", returncode=2)
    res = b.route_diff_pairs(src, tmp_path / "out.kicad_pcb")
    assert not res.ok
    assert res.stats["routed_diff_pairs"] == []


# --- wrapper orchestration (fake backend + fake cli) ------------------------

class _FakeBackend:
    """Scriptable backend: records calls, writes marker boards."""

    name = "fake-krt"

    def __init__(self, *, available=(True, ""), diff_ok=True,
                 followup_nets=(), followup_ok=True):
        self._available = available
        self._diff_ok = diff_ok
        self._followup_nets = list(followup_nets)
        self._followup_ok = followup_ok
        self.diff_calls: list = []
        self.single_calls: list = []

    def available(self):
        return self._available

    def route_diff_pairs(self, pcb_in, pcb_out, *, nets=None, options=None,
                         timeout_s=0):
        self.diff_calls.append({"nets": nets, "options": options})
        Path(pcb_out).write_text("(kicad_pcb diff-routed)")
        stats = {
            "routed_diff_pairs": ["USB_D"], "failed_diff_pairs": [],
            "single_ended_diff_pairs": [], "polarity_swapped_pairs": [],
            "target_swaps": [],
            "single_ended_followup_nets": self._followup_nets,
            # What the backend resolved (explicit-or-netclass) — the wrapper
            # must hand exactly this to the single-ended follow-up.
            "probe_geometry": {"clearance": 0.15, "track_width": 0.4,
                               "gap": 0.26},
        }
        from kicad_mcp.autorouter.base import AutorouterResult
        return AutorouterResult(
            ok=self._diff_ok, backend=self.name, pcb_out=Path(pcb_out),
            stats=stats, reason=None if self._diff_ok else "diff route failed")

    def route_pcb(self, pcb_in, pcb_out, *, nets=None, locked_nets=None,
                  options=None, timeout_s=0):
        self.single_calls.append({"nets": nets})
        if self._followup_ok:
            Path(pcb_out).write_text("(kicad_pcb followup-routed)")
        from kicad_mcp.autorouter.base import AutorouterResult
        return AutorouterResult(
            ok=self._followup_ok, backend=self.name, pcb_out=Path(pcb_out),
            stats={"routed_single": list(nets or []), "failed_single": []},
            reason=None if self._followup_ok else "followup failed")


class _FakeCli:
    def __init__(self, erc_counts=(0, 0)):
        self.drc_calls: list = []
        self.erc_calls: list = []
        self._erc_counts = list(erc_counts)

    def drc(self, pcb, report_path=None, schematic_parity=True, **_kw):
        self.drc_calls.append(Path(pcb))
        return SimpleNamespace(report={"violations": [],
                                       "unconnected_items": []})

    def erc(self, sch, report_path=None, severity="all"):
        self.erc_calls.append(Path(sch))
        n = self._erc_counts[min(len(self.erc_calls) - 1,
                                 len(self._erc_counts) - 1)]
        return SimpleNamespace(report={"sheets": [{"violations": [{}] * n}]})

    def refill_zones(self, pcb, **_kw):  # pragma: no cover - pour-less fixtures
        raise AssertionError("refill on a pour-less board")


def _board(tmp_path: Path) -> Path:
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    return pcb


def test_wrapper_unavailable_backend_short_circuits(tmp_path):
    out = dp.route_diff_pairs(
        _board(tmp_path), backend=_FakeBackend(available=(False, "no krt")),
        cli=_FakeCli())
    assert out == {"ok": False, "backend": "fake-krt", "reason": "no krt"}


def test_wrapper_failure_returns_reason_without_drc(tmp_path):
    cli = _FakeCli()
    out = dp.route_diff_pairs(
        _board(tmp_path), backend=_FakeBackend(diff_ok=False), cli=cli)
    assert not out["ok"]
    assert out["reason"] == "diff route failed"
    assert cli.drc_calls == []  # no verify on a failed route
    assert "pcb_out" not in out


def test_wrapper_success_ships_board_and_drc_delta(tmp_path):
    cli = _FakeCli()
    b = _FakeBackend()
    out = dp.route_diff_pairs(_board(tmp_path), backend=b, cli=cli)
    assert out["ok"]
    assert out["diff_pairs"]["routed"] == ["USB_D"]
    routed = Path(out["pcb_out"])
    assert routed.name == "board.diff_routed.kicad_pcb"
    assert routed.read_text() == "(kicad_pcb diff-routed)"
    assert out["drc_delta"]["totals"]["net"] == 0
    # before-DRC on the ORIGINAL, after-DRC on the routed copy
    assert cli.drc_calls[0].name == "board.kicad_pcb"
    assert b.single_calls == []  # no follow-up nets → no second pass


def test_wrapper_routes_single_ended_followup(tmp_path):
    b = _FakeBackend(followup_nets=["AUX_P", "AUX_N"])
    out = dp.route_diff_pairs(_board(tmp_path), backend=b, cli=_FakeCli())
    assert b.single_calls == [{"nets": ["AUX_P", "AUX_N"]}]
    assert out["followup"] == {"nets": ["AUX_P", "AUX_N"], "ok": True,
                               "routed": ["AUX_P", "AUX_N"], "failed": []}
    # The follow-up board is the one shipped.
    assert Path(out["pcb_out"]).read_text() == "(kicad_pcb followup-routed)"


def test_wrapper_followup_inherits_resolved_geometry(tmp_path):
    # The routed copy lives in a bare tempdir (no .kicad_pro sibling), so the
    # follow-up must be handed the geometry the coupled pass RESOLVED
    # (probe_geometry) — not None, which would silently mean KRT defaults.
    class _RecordingBackend(_FakeBackend):
        def route_pcb(self, pcb_in, pcb_out, **kw):
            self.followup_options = kw.get("options")
            return super().route_pcb(pcb_in, pcb_out, **kw)

    b = _RecordingBackend(followup_nets=["AUX_P"])
    dp.route_diff_pairs(_board(tmp_path), backend=b, cli=_FakeCli())
    assert b.followup_options["clearance"] == 0.15    # from probe_geometry
    assert b.followup_options["track_width"] == 0.4


def test_wrapper_forwards_teardrops_and_edge_clearance(tmp_path):
    # SR-411 lane 1: the finish options ride the options dict to the coupled
    # pass AND the single-ended follow-up (the follow-up board is the one
    # shipped, so it must keep the same edge guard / teardrop request).
    class _RecordingBackend(_FakeBackend):
        def route_pcb(self, pcb_in, pcb_out, **kw):
            self.followup_options = kw.get("options")
            return super().route_pcb(pcb_in, pcb_out, **kw)

    b = _RecordingBackend(followup_nets=["AUX_P"])
    dp.route_diff_pairs(_board(tmp_path), backend=b, cli=_FakeCli(),
                        add_teardrops=True, board_edge_clearance_mm=0.3)
    assert b.diff_calls[0]["options"]["add_teardrops"] is True
    assert b.diff_calls[0]["options"]["board_edge_clearance"] == 0.3
    assert b.followup_options["add_teardrops"] is True
    assert b.followup_options["board_edge_clearance"] == 0.3


def test_wrapper_finish_options_default_off(tmp_path):
    b = _FakeBackend()
    dp.route_diff_pairs(_board(tmp_path), backend=b, cli=_FakeCli())
    opts = b.diff_calls[0]["options"]
    assert opts["add_teardrops"] is False
    assert opts["board_edge_clearance"] is None  # None ⇒ flag never emitted


def test_wrapper_ships_both_rule_sidecars(tmp_path):
    pcb = _board(tmp_path)
    pcb.with_suffix(".kicad_pro").write_text("{}")
    pcb.with_suffix(".kicad_dru").write_text("(version 1)")
    out = dp.route_diff_pairs(pcb, backend=_FakeBackend(), cli=_FakeCli(),
                              verify=False)
    routed = Path(out["pcb_out"])
    # Both design-rule sidecars travel with the board, so a caller-run DRC
    # reproduces the reported drc_after (not just the .kicad_pro).
    assert Path(out["pro_out"]) == routed.with_suffix(".kicad_pro")
    assert Path(out["dru_out"]) == routed.with_suffix(".kicad_dru")
    assert routed.with_suffix(".kicad_dru").read_text() == "(version 1)"


def test_wrapper_schematic_mutation_ships_erc_delta(tmp_path):
    pcb = _board(tmp_path)
    sch_dir = tmp_path / "sch"
    sch_dir.mkdir()
    (sch_dir / "board.kicad_sch").write_text("(kicad_sch)")  # stem-matched
    cli = _FakeCli(erc_counts=(1, 3))
    out = dp.route_diff_pairs(pcb, backend=_FakeBackend(), cli=cli,
                              schematic_dir=str(sch_dir))
    # ERC ran before AND after the mutation, on the stem-matched root sheet,
    # and the delta ships with the result (the CLAUDE.md schematic signal).
    assert [p.name for p in cli.erc_calls] == ["board.kicad_sch"] * 2
    assert out["erc_delta"] == {"sch": str((sch_dir / "board.kicad_sch")),
                                "before_count": 1, "after_count": 3, "net": 2}


def test_wrapper_ambiguous_schematic_root_warns(tmp_path):
    pcb = _board(tmp_path)
    sch_dir = tmp_path / "sch"
    sch_dir.mkdir()
    (sch_dir / "a.kicad_sch").write_text("(kicad_sch)")
    (sch_dir / "b.kicad_sch").write_text("(kicad_sch)")   # ambiguous, no stem
    cli = _FakeCli()
    out = dp.route_diff_pairs(pcb, backend=_FakeBackend(), cli=cli,
                              schematic_dir=str(sch_dir))
    assert cli.erc_calls == []
    assert out["erc_delta"] is None
    assert any("WITHOUT an ERC delta" in w for w in out["warnings"])


def test_schematic_dir_is_a_confined_path_arg():
    # The SR-240 workspace confinement must cover schematic_dir — it is a WRITE
    # surface (KRT rewrites .kicad_sch files in that directory in place).
    from kicad_mcp import server
    assert "schematic_dir" in server._PATH_ARG_NAMES


def test_wrapper_followup_failure_keeps_diff_board(tmp_path):
    b = _FakeBackend(followup_nets=["AUX_P"], followup_ok=False)
    out = dp.route_diff_pairs(_board(tmp_path), backend=b, cli=_FakeCli())
    assert out["ok"]  # the diff-pair result stands
    assert out["followup"]["ok"] is False
    assert Path(out["pcb_out"]).read_text() == "(kicad_pcb diff-routed)"


def test_wrapper_followup_opt_out(tmp_path):
    b = _FakeBackend(followup_nets=["AUX_P"])
    out = dp.route_diff_pairs(
        _board(tmp_path), backend=b, cli=_FakeCli(),
        followup_single_ended=False)
    assert b.single_calls == []
    assert out["followup"]["skipped"] == "followup_single_ended=False"


def test_wrapper_verify_off_skips_drc(tmp_path):
    cli = _FakeCli()
    out = dp.route_diff_pairs(
        _board(tmp_path), backend=_FakeBackend(), cli=cli, verify=False)
    assert out["ok"] and "drc_delta" not in out
    assert cli.drc_calls == []


# --- live integration (real KRT; skips when absent) -------------------------

def test_route_diff_pairs_live(tmp_path):
    backend = KiCadRoutingToolsBackend()
    ok, reason = backend.available()
    if not ok:
        pytest.skip(f"KRT not available: {reason}")
    # SR-1567 item 3: layout-aware lookup — at the pinned 0.22.0 the script lives
    # in py_router/, and the flat check skipped this gate there as "predates".
    if backend.script("route_diff.py") is None:
        pytest.skip(f"KRT {backend.version} ships no route_diff.py")
    from kicad_mcp.authoring.pcb_writer import build_pcb

    # Two 4-pad headers face to face; D_P/D_N between them pair by suffix.
    spec = {
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "0603"},
            {"ref": "R2", "value": "1k", "footprint": "0603"},
            {"ref": "R3", "value": "1k", "footprint": "0603"},
            {"ref": "R4", "value": "1k", "footprint": "0603"},
        ],
        "nets": [
            {"name": "D_P", "nodes": [["R1", "1"], ["R3", "1"]]},
            {"name": "D_N", "nodes": [["R2", "1"], ["R4", "1"]]},
        ],
    }
    pcb = tmp_path / "pair.kicad_pcb"
    built = build_pcb(spec, pcb, place_board=True)
    assert built["ok"]

    out = dp.route_diff_pairs(pcb, nets=["D_*"], verify=False,
                              backend=backend, timeout_s=180.0)
    assert out["ok"], out.get("reason")
    assert Path(out["pcb_out"]).exists()
    pairs = out["diff_pairs"]
    # The pair either routes coupled or is (legitimately) peeled to
    # single-ended on so tiny a board — but it must not FAIL.
    assert pairs["failed"] == []
    assert pairs["routed"] or pairs["single_ended"] or out.get("followup")
