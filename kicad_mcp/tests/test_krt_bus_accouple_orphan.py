"""Tests for KRT lanes 3-5 (SR-411): bus routing, AC-couple matching, orphan-stub
prune.

Same three-layer shape as ``test_route_diff_pairs.py``, and the same central
claim: these are **opt-in** pass-throughs, so with the options off the emitted
command must be byte-identical to the pre-lane baseline. A wire-up that
silently changes the default invocation would re-tune every routed board in the
corpus without anyone asking for it.

The capability flags for these three are *sniffed* from the resolved checkout
rather than hardcoded True (unlike lanes 1-2), because an env-pointed
``KICAD_ROUTING_TOOLS_DIR`` can legitimately be older than the pinned submodule
— measured on this box: the default ``~/.local/opt/KiCadRoutingTools`` speaks
``--bus`` but has neither ``--ac-couple-match`` nor ``prune_orphan_stubs.py``.

KRT 0.25 still takes ``--bus`` and does nothing with it (#908), so bus routing
counts as served only where ``--bus-attraction-radius`` is there too.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend, _version_tuple

#: SR-1615 — these fake checkouts run under the test interpreter; see the fixture.
pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")


#: The bus flags a script declares: KRT 0.22 routes with them, 0.25 only takes them.
_BUS_ROUTES = "add_argument('--bus')\nadd_argument('--bus-attraction-radius')\n"
_BUS_RETIRED = "add_argument('--bus', help='taken and not used')\n"


def _fake_krt(tmp_path: Path, *, bus: str = _BUS_ROUTES, ac_couple: bool = True,
              prune: bool = True) -> Path:
    """A checkout that passes ``available()``, with each lane-3/4/5 surface
    independently present or absent so the sniffers can be exercised."""
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "route.py").write_text(
        "# stub\n" + bus)
    (d / "route_diff.py").write_text(
        "# stub add_argument('--polarity-swap-nets')\n"
        + bus
        + ("add_argument('--ac-couple-match')\n" if ac_couple else ""))
    if prune:
        (d / "prune_orphan_stubs.py").write_text("# stub\n")
    (d / "rust_router/grid_router.so").write_text("")
    return d


def _backend(tmp_path: Path, **kw) -> KiCadRoutingToolsBackend:
    return KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path, **kw),
                                    python=sys.executable)


def _patch_run(monkeypatch, calls: list, stdout: str = "", returncode: int = 0):
    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")
    monkeypatch.setattr(r.subprocess, "run", fake_run)


def _board(tmp_path: Path) -> Path:
    p = tmp_path / "in.kicad_pcb"
    p.write_text("(kicad_pcb)")
    return p


# --- capability sniffing ----------------------------------------------------

def test_capabilities_sniff_each_lane_independently(tmp_path):
    """Each flag reflects what the RESOLVED checkout actually speaks."""
    full = _backend(tmp_path).capabilities()
    assert (full.bus_routing, full.ac_couple_match,
            full.orphan_stub_prune) == (True, True, True)

    old = KiCadRoutingToolsBackend(
        krt_dir=_fake_krt(tmp_path / "old", bus="", ac_couple=False,
                          prune=False),
        python=sys.executable).capabilities()
    assert (old.bus_routing, old.ac_couple_match,
            old.orphan_stub_prune) == (False, False, False)
    # Lanes 1-2 are unconditional and must not regress with the new flags.
    assert old.teardrops is True and old.plane_stitch is True


# --- lane 3: bus routing ----------------------------------------------------

def test_bus_flags_absent_by_default(tmp_path, monkeypatch):
    """The whole point: options off ⇒ byte-identical baseline command."""
    calls: list = []
    _patch_run(monkeypatch, calls)
    b = _backend(tmp_path)
    b.route_pcb(_board(tmp_path), tmp_path / "out.kicad_pcb")
    (cmd,) = calls
    for absent in ("--bus", "--bus-detection-radius", "--bus-attraction-radius",
                   "--bus-attraction-bonus", "--bus-min-nets"):
        assert absent not in cmd


def test_bus_knobs_ride_only_with_the_bus_flag(tmp_path, monkeypatch):
    """Knobs without ``bus`` emit nothing — KRT has argparse defaults for them,
    so emitting them bare would drift the command for no behavioural gain."""
    calls: list = []
    _patch_run(monkeypatch, calls)
    b = _backend(tmp_path)
    b.route_pcb(_board(tmp_path), tmp_path / "out.kicad_pcb",
                options={"bus_min_nets": 4, "bus_attraction_bonus": 5000})
    (cmd,) = calls
    assert "--bus" not in cmd
    assert "--bus-min-nets" not in cmd


def test_route_pcb_emits_bus_flags(tmp_path, monkeypatch):
    calls: list = []
    _patch_run(monkeypatch, calls)
    b = _backend(tmp_path)
    b.route_pcb(_board(tmp_path), tmp_path / "out.kicad_pcb",
                options={"bus": True, "bus_detection_radius": 5.0,
                         "bus_attraction_radius": 1.0,
                         "bus_attraction_bonus": 5000, "bus_min_nets": 3})
    (cmd,) = calls
    assert "--bus" in cmd
    assert cmd[cmd.index("--bus-detection-radius") + 1] == "5.0"
    assert cmd[cmd.index("--bus-attraction-radius") + 1] == "1.0"
    assert cmd[cmd.index("--bus-attraction-bonus") + 1] == "5000"
    assert cmd[cmd.index("--bus-min-nets") + 1] == "3"


def test_route_diff_pairs_emits_bus_flags(tmp_path, monkeypatch):
    calls: list = []
    _patch_run(monkeypatch, calls)
    b = _backend(tmp_path)
    b.route_diff_pairs(_board(tmp_path), tmp_path / "out.kicad_pcb",
                       options={"bus": True, "bus_min_nets": 2})
    (cmd,) = calls
    assert "--bus" in cmd
    assert cmd[cmd.index("--bus-min-nets") + 1] == "2"


def test_bus_on_old_checkout_refuses_by_name(tmp_path, monkeypatch):
    """A named refusal, not an argparse crash surfaced in ``reason`` — the
    version-guard gap flagged in the lane-1 review."""
    calls: list = []
    _patch_run(monkeypatch, calls)
    b = KiCadRoutingToolsBackend(
        krt_dir=_fake_krt(tmp_path, bus=""), python=sys.executable)
    out = tmp_path / "out.kicad_pcb"
    res = b.route_pcb(_board(tmp_path), out, options={"bus": True})
    assert res.ok is False
    assert "--bus" in res.reason and "predates" in res.reason
    # Refused BEFORE the copy: no half-made board left at the output path.
    assert not out.exists()
    assert calls == []


@pytest.mark.parametrize("method", ["route_pcb", "route_diff_pairs"])
def test_a_bus_flag_that_does_nothing_is_not_bus_routing(tmp_path, monkeypatch, method):
    """#908: KRT 0.25 takes ``--bus`` and ignores it. A plain ``bus=True`` run
    came back ok with nothing routed as a bus, and with an attraction radius it
    died on an unknown flag. Both must be refused by name before anything runs."""
    calls: list = []
    _patch_run(monkeypatch, calls)
    b = _backend(tmp_path, bus=_BUS_RETIRED)
    assert b.capabilities().bus_routing is False
    out = tmp_path / "out.kicad_pcb"
    for options in ({"bus": True}, {"bus": True, "bus_attraction_radius": 1.0}):
        res = getattr(b, method)(_board(tmp_path), out, options=options)
        assert res.ok is False
        assert "takes --bus and does nothing with it" in res.reason
        assert "options['bus']" in res.reason
    assert not out.exists()
    assert calls == []


# --- lane 4: AC-coupled matching --------------------------------------------

def test_ac_couple_match_is_opt_in(tmp_path, monkeypatch):
    calls: list = []
    _patch_run(monkeypatch, calls)
    b = _backend(tmp_path)
    b.route_diff_pairs(_board(tmp_path), tmp_path / "out.kicad_pcb")
    assert "--ac-couple-match" not in calls[0]

    calls.clear()
    b.route_diff_pairs(_board(tmp_path), tmp_path / "out2.kicad_pcb",
                       options={"ac_couple_match": True})
    assert "--ac-couple-match" in calls[0]


def test_ac_couple_on_old_checkout_refuses_by_name(tmp_path):
    b = KiCadRoutingToolsBackend(
        krt_dir=_fake_krt(tmp_path, ac_couple=False), python=sys.executable)
    res = b.route_diff_pairs(_board(tmp_path), tmp_path / "out.kicad_pcb",
                             options={"ac_couple_match": True})
    assert res.ok is False
    assert "--ac-couple-match" in res.reason


# --- lane 5: orphan-stub prune ----------------------------------------------

_PRUNE_STDOUT = """Loading b.kicad_pcb...

Safe orphan-stub prune:
  segments on board:   412
  removable stubs:     7  (across 3 net(s))
  nets rejected by gate: 2 (prune would have changed reachability)

Removed 7 segment(s) -> out.kicad_pcb
"""


def test_prune_parses_counts_from_text(tmp_path, monkeypatch):
    """prune_orphan_stubs.py emits NO JSON_SUMMARY — the counts come from its
    human-readable output."""
    calls: list = []
    _patch_run(monkeypatch, calls, stdout=_PRUNE_STDOUT)
    b = _backend(tmp_path)
    out = tmp_path / "out.kicad_pcb"
    out.write_text("(kicad_pcb)")           # the fake run writes nothing
    res = b.prune_orphan_stubs(_board(tmp_path), out)
    assert res.ok
    assert res.stats["segments_total"] == 412
    assert res.stats["removable_stubs"] == 7
    assert res.stats["nets_pruned"] == 3
    assert res.stats["nets_rejected"] == 2
    assert res.stats["removed"] == 7
    (cmd,) = calls
    assert cmd[1].endswith("prune_orphan_stubs.py")
    # Never --overwrite: pcb_in must survive untouched, like every other method.
    assert "--overwrite" not in cmd
    assert "--dry-run" not in cmd


def test_prune_dry_run_writes_nothing(tmp_path, monkeypatch):
    calls: list = []
    _patch_run(monkeypatch, calls, stdout=_PRUNE_STDOUT)
    b = _backend(tmp_path)
    res = b.prune_orphan_stubs(_board(tmp_path), tmp_path / "out.kicad_pcb",
                               dry_run=True, net="GND")
    (cmd,) = calls
    assert "--dry-run" in cmd
    assert cmd[cmd.index("--net") + 1] == "GND"
    # No output path is passed on a dry run, and none is claimed in the result.
    assert str(tmp_path / "out.kicad_pcb") not in cmd
    assert res.ok is True
    assert res.pcb_out is None
    assert res.stats["removed"] is None
    assert res.stats["dry_run"] is True


def test_prune_missing_count_is_none_not_zero(tmp_path, monkeypatch):
    """A missing line must not read as a measured zero."""
    _patch_run(monkeypatch, [], stdout="Loading...\nNothing to prune.\n")
    b = _backend(tmp_path)
    out = tmp_path / "out.kicad_pcb"
    out.write_text("(kicad_pcb)")
    res = b.prune_orphan_stubs(_board(tmp_path), out)
    assert res.stats["segments_total"] is None
    assert res.stats["removed"] is None
    # ...except the rejection gate, which is a genuine 0 when it says nothing.
    assert res.stats["nets_rejected"] == 0


def test_prune_absent_script_refuses(tmp_path):
    b = KiCadRoutingToolsBackend(
        krt_dir=_fake_krt(tmp_path, prune=False), python=sys.executable)
    res = b.prune_orphan_stubs(_board(tmp_path), tmp_path / "out.kicad_pcb")
    assert res.ok is False
    assert "prune_orphan_stubs.py" in res.reason
    assert "SR-1609" not in res.reason and "predates" not in res.reason


# --- wrapper pass-through ---------------------------------------------------

def test_wrapper_forwards_bus_and_ac_couple(tmp_path):
    """The options must reach the coupled pass, and ``bus`` must also reach the
    single-ended follow-up — that board is the one shipped, so a bus request
    that stopped at the coupled pass would silently half-apply.
    ``ac_couple_match`` deliberately does NOT ride along: route.py has no such
    flag."""
    from kicad_mcp.autorouter import diff_pair as dp
    from tests.test_route_diff_pairs import _board as _b
    from tests.test_route_diff_pairs import _FakeBackend, _FakeCli

    class _Recording(_FakeBackend):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.followup_options: dict = {}

        def route_pcb(self, pcb_in, pcb_out, **kw):
            self.followup_options = kw.get("options") or {}
            return super().route_pcb(pcb_in, pcb_out, **kw)

    b = _Recording(followup_nets=["AUX_P"])
    dp.route_diff_pairs(_b(tmp_path), backend=b, cli=_FakeCli(),
                        ac_couple_match=True, bus=True, bus_min_nets=3)
    coupled = b.diff_calls[0]["options"]
    assert coupled["ac_couple_match"] is True
    assert coupled["bus"] is True and coupled["bus_min_nets"] == 3
    assert b.followup_options["bus"] is True
    assert b.followup_options["bus_min_nets"] == 3
    assert "ac_couple_match" not in b.followup_options


def test_wrapper_defaults_leave_both_off(tmp_path):
    from kicad_mcp.autorouter import diff_pair as dp
    from tests.test_route_diff_pairs import _board as _b
    from tests.test_route_diff_pairs import _FakeBackend, _FakeCli

    b = _FakeBackend()
    dp.route_diff_pairs(_b(tmp_path), backend=b, cli=_FakeCli())
    opts = b.diff_calls[0]["options"]
    assert opts["ac_couple_match"] is False
    assert opts["bus"] is False
    assert opts["bus_min_nets"] is None


# --- integration ------------------------------------------------------------

@pytest.mark.freerouting
def test_lanes_live_against_the_real_checkout():
    """The pinned submodule must actually speak these surfaces — this is
    what turns the sniffers from plausible into verified."""
    b = KiCadRoutingToolsBackend()
    ok, why = b.available()
    if not ok:
        pytest.skip(f"KRT unavailable: {why}")
    caps = b.capabilities()
    # Bus routing left KRT with 0.25 (#908); the flag alone must not read as it.
    assert caps.bus_routing is (_version_tuple(b.version) < (0, 25))
    if not (caps.ac_couple_match and caps.orphan_stub_prune):
        pytest.skip(
            f"resolved KRT {b.dir} ({b.version}) does not serve lanes 4-5 "
            f"(an unported upstream or pre-0.18 checkout; the pinned "
            f"fork line carries them, SR-1609): ac={caps.ac_couple_match} "
            f"prune={caps.orphan_stub_prune}")
    assert b.script("prune_orphan_stubs.py") is not None
