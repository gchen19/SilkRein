"""Tests for KRT plane routing (SR-411 lane 2).

Three layers, mirroring ``test_route_diff_pairs.py``:

* **Backend CLI/stats tests** (hermetic): a fake KRT checkout + patched
  ``subprocess.run`` pin the ``route_planes.py`` /
  ``route_disconnected_planes.py`` / ``stitch_planes.py`` invocations and
  the summary → ``stats`` mappings — including the two KRT quirks the
  backend must absorb (``route_planes.py`` exits 0 on its own arg-mismatch
  error path; ``stitch_planes.py`` prints ``STITCH_SUMMARY:`` not
  ``JSON_SUMMARY:``).
* **Wrapper orchestration tests** (hermetic): a fake backend + fake KiCadCli
  drive ``autorouter.planes`` — option forwarding, failure isolation, and
  the ship-with-sidecars contract.
* **Live integration**: real KRT on tiny emitted boards. Skips cleanly when
  KRT isn't installed/built.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter import planes as pl
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
from tests.conftest import require_krt

#: SR-1615 — these fake checkouts run under the test interpreter; see the fixture.
pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")

_PLANES_SUMMARY = {"min_clearance_used": 0.2,
                   "intentional_edge_band_nets": ["GND"]}
_PLANES_STDOUT = f"Done\nJSON_SUMMARY: {json.dumps(_PLANES_SUMMARY)}\n"

_REPAIR_SUMMARY = {"total_routes": 3, "total_regions": 2,
                   "min_clearance_used": 0.2}
_REPAIR_STDOUT = f"Done\nJSON_SUMMARY: {json.dumps(_REPAIR_SUMMARY)}\n"

# stitch_planes.py prints STITCH_SUMMARY (not JSON_SUMMARY) — see its
# ``_summary`` keys.
_STITCH_SUMMARY = {"pours": 2, "plane_nets": ["GND", "VCC"], "vias": 5,
                   "traces": 4, "pads_needing_vias": 6, "escaped_pads": 1,
                   "escape_vias": 1, "pads_off_pour": {"GND": ["U1.4"]},
                   "fill_not_known": [], "total_time": 1.2}
_STITCH_STDOUT = f"Done\nSTITCH_SUMMARY: {json.dumps(_STITCH_SUMMARY)}\n"


def _fake_krt(tmp_path: Path, *, with_planes: bool = True,
              with_repair: bool = True, planes_vintage: str = "new") -> Path:
    """A directory that passes ``available()`` plus the plane entry points.

    ``planes_vintage`` seeds the route_planes.py stub with (or without) the
    ``JSON_SUMMARY`` marker so the backend's summary-required version sniff
    is exercised: ``"new"`` → 0.18.x (emits a summary; its absence at
    runtime is a failure); ``"old"`` → 0.15.x (no summary ever)."""
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "route.py").write_text("# stub\n")
    (d / "rust_router/grid_router.so").write_text("")
    if with_planes:
        marker = ('# stub print("JSON_SUMMARY: ...")\n'
                  if planes_vintage == "new" else "# stub\n")
        (d / "route_planes.py").write_text(marker)
    if with_repair:
        (d / "route_disconnected_planes.py").write_text("# stub\n")
    return d


def _backend(tmp_path: Path, **kw) -> KiCadRoutingToolsBackend:
    return KiCadRoutingToolsBackend(
        krt_dir=_fake_krt(tmp_path, **kw), python=sys.executable)


def _patch_run(monkeypatch, calls: list, stdout: str = _PLANES_STDOUT,
               returncode: int = 0):
    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")
    monkeypatch.setattr(r.subprocess, "run", fake_run)


def _src(tmp_path: Path) -> Path:
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    return src


# --- backend: route_planes ---------------------------------------------------

def test_route_planes_cmd_defaults(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_planes(_src(tmp_path), tmp_path / "out.kicad_pcb",
                         nets=["GND"], plane_layers=["In1.Cu"])
    assert res.ok
    (cmd,) = calls
    assert cmd[1].endswith("route_planes.py")
    assert "--overwrite" in cmd and "--verbose" in cmd
    assert cmd[cmd.index("--nets") + 1] == "GND"
    assert cmd[cmd.index("--plane-layers") + 1] == "In1.Cu"
    # Everything else stays opt-in — the baseline invocation lets KRT read
    # the board's own rules (no project file here → no netclass flags either).
    for absent in ("--clearance", "--track-width", "--via-size", "--via-drill",
                   "--zone-clearance", "--grid-step", "--board-edge-clearance",
                   "--skip-existing-zones", "--rip-blocker-nets",
                   "--power-nets", "--add-gnd-vias", "--add-teardrops"):
        assert absent not in cmd


def test_route_planes_cmd_full_options(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    calls: list = []
    _patch_run(monkeypatch, calls)
    b.route_planes(
        _src(tmp_path), tmp_path / "out.kicad_pcb",
        nets=["GND", "VA19|VA11"], plane_layers=["In1.Cu", "In2.Cu"],
        options={"clearance": 0.2, "track_width": 0.3, "via_size": 0.5,
                 "via_drill": 0.3, "zone_clearance": 0.25, "grid_step": 0.05,
                 "board_edge_clearance": 0.4, "skip_existing_zones": True,
                 "power_nets": ["VIN"], "power_net_widths": [0.8],
                 "add_gnd_vias": True, "gnd_via_net": "AGND",
                 "gnd_via_distance": 1.5, "add_teardrops": True})
    (cmd,) = calls
    i = cmd.index("--nets")
    assert cmd[i + 1:i + 3] == ["GND", "VA19|VA11"]
    i = cmd.index("--plane-layers")
    assert cmd[i + 1:i + 3] == ["In1.Cu", "In2.Cu"]
    assert cmd[cmd.index("--clearance") + 1] == "0.2"
    assert cmd[cmd.index("--track-width") + 1] == "0.3"
    assert cmd[cmd.index("--via-size") + 1] == "0.5"
    assert cmd[cmd.index("--via-drill") + 1] == "0.3"
    assert cmd[cmd.index("--zone-clearance") + 1] == "0.25"
    assert cmd[cmd.index("--grid-step") + 1] == "0.05"
    assert cmd[cmd.index("--board-edge-clearance") + 1] == "0.4"
    assert "--skip-existing-zones" in cmd
    assert cmd[cmd.index("--power-nets") + 1] == "VIN"
    assert cmd[cmd.index("--power-nets-widths") + 1] == "0.8"
    assert "--add-gnd-vias" in cmd
    assert cmd[cmd.index("--gnd-via-net") + 1] == "AGND"
    assert cmd[cmd.index("--gnd-via-distance") + 1] == "1.5"
    assert "--add-teardrops" in cmd


def test_route_planes_refuses_rip_blocker_nets_before_krt_runs(tmp_path, monkeypatch):
    """#1042: KRT never took names here. The stub HAS the old on/off switch, and the
    answer is the same: a name after it would be read as the output file."""
    b = _backend(tmp_path)
    script = b.dir / "route_planes.py"
    script.write_text(script.read_text() + "# --rip-blocker-nets --max-rip-nets\n")
    out = tmp_path / "out.kicad_pcb"
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_planes(_src(tmp_path), out, nets=["GND"], plane_layers=["B.Cu"],
                         options={"rip_blocker_nets": ["SIG*"], "max_rip_nets": 5})
    assert not res.ok
    assert "rip_blocker_nets=['SIG*'] cannot be served" in (res.reason or "")
    assert calls == [] and not out.exists()


def test_route_planes_rip_limits_alone_do_nothing(tmp_path, monkeypatch):
    """They only qualify a rip, and nothing is ripped: the pour runs without them."""
    b = _backend(tmp_path)
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_planes(
        _src(tmp_path), tmp_path / "out.kicad_pcb", nets=["GND"], plane_layers=["B.Cu"],
        options={"rip_blocker_nets": [], "max_rip_nets": 5, "reroute_ripped_nets": True})
    assert res.ok
    (cmd,) = calls
    assert not {"--rip-blocker-nets", "--max-rip-nets", "--reroute-ripped-nets"} & set(cmd)


#: What a caller may set for a pour that changes nothing on the pinned KRT (#1095).
_IDLE = {"max_rip_nets": 5, "reroute_ripped_nets": True,
         "power_nets": ["GND"], "power_net_widths": [0.8]}


def _pour(tmp_path, backend, **kw) -> dict:
    return pl.route_planes(_src(tmp_path), nets=["GND"], plane_layers=["B.Cu"],
                           backend=backend, cli=_FakeCli(), verify=False, **kw)


@pytest.mark.parametrize("given", [
    _IDLE, {"max_rip_nets": 0}, {"reroute_ripped_nets": True},
    {k: _IDLE[k] for k in ("power_nets", "power_net_widths")}])
def test_the_result_names_each_option_that_had_no_effect(tmp_path, monkeypatch, given):
    """#1095: a caller that asked for 0.8 mm power connections was told only ``ok``."""
    _patch_run(monkeypatch, [])
    out = _pour(tmp_path, _backend(tmp_path), **given)
    assert out["ok"]
    assert out["options_not_used"] == list(given)
    said = " ".join(out["warnings"])
    assert "had no effect" in said
    assert {k for k in _IDLE if re.search(rf"\b{k}\b", said)} == set(given)


def test_an_option_that_was_not_set_is_not_named(tmp_path, monkeypatch):
    _patch_run(monkeypatch, [])
    b = _backend(tmp_path)
    for kw in ({}, {"power_nets": [], "power_net_widths": [], "clearance_mm": 0.2,
                    "add_gnd_vias": True, "add_teardrops": True}):
        out = _pour(tmp_path, b, **kw)
        assert out["ok"] and "options_not_used" not in out and "warnings" not in out


def test_an_option_is_named_when_the_pour_fails_too(tmp_path, monkeypatch):
    _patch_run(monkeypatch, [], stdout="ERROR: something\n", returncode=1)
    out = _pour(tmp_path, _backend(tmp_path), **_IDLE)
    assert not out["ok"] and out["options_not_used"] == list(_IDLE)


def _time_out(monkeypatch):
    def run(cmd, **kw):         # bytes even with text=True, as the real one has them
        raise subprocess.TimeoutExpired(cmd, kw["timeout"], output=b"pouring GND\n", stderr=b"")
    monkeypatch.setattr(r.subprocess, "run", run)


def test_an_option_is_named_when_the_pour_times_out(tmp_path, monkeypatch):
    """#1113: the list was made after KRT returned, so a timeout named nothing."""
    _time_out(monkeypatch)
    b = _backend(tmp_path)
    out = _pour(tmp_path, b, timeout_s=7.0, **_IDLE)
    assert not out["ok"] and "timed out after 7.0s" in out["reason"]
    assert "pouring GND" in out["backend_result"]["log"]
    assert out["options_not_used"] == list(_IDLE)
    assert "max_rip_nets" in out["warnings"][0] and "power_nets" in out["warnings"][1]
    plain = _pour(tmp_path, b, timeout_s=7.0)
    assert not plain["ok"] and "options_not_used" not in plain and "warnings" not in plain


def test_a_call_refused_before_krt_runs_gives_only_its_reason(tmp_path, monkeypatch):
    calls: list = []
    _patch_run(monkeypatch, calls)
    out = _pour(tmp_path, _backend(tmp_path), rip_blocker_nets=["SIG*"], **_IDLE)
    assert not out["ok"] and "cannot be served" in out["reason"] and calls == []
    assert "options_not_used" not in out and "warnings" not in out


def test_an_older_krt_that_routes_with_power_nets_is_not_said_to_ignore_them(
        tmp_path, monkeypatch):
    """Up to 0.19 ``route_planes.py`` handed them to the router that reconnects the nets
    its own plane vias cut, so there they can count. The rip limits never reach KRT."""
    b = _backend(tmp_path)
    script = b.dir / "route_planes.py"
    script.write_text(script.read_text() + "# batch_route(power_nets=power_nets,)\n")
    _patch_run(monkeypatch, [])
    out = _pour(tmp_path, b, **_IDLE)
    assert out["options_not_used"] == ["max_rip_nets", "reroute_ripped_nets"]
    assert "power_net" not in " ".join(out["warnings"])


def test_route_planes_netclass_autoread(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    src = _src(tmp_path)
    (tmp_path / "in.kicad_pro").write_text(json.dumps({
        "net_settings": {"classes": [{
            "name": "Default", "clearance": 0.15, "track_width": 0.2}]}}))
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_planes(src, tmp_path / "out.kicad_pcb",
                         nets=["GND"], plane_layers=["B.Cu"])
    (cmd,) = calls
    assert cmd[cmd.index("--clearance") + 1] == "0.15"
    assert cmd[cmd.index("--track-width") + 1] == "0.2"
    assert res.stats["probe_geometry"] == {"clearance": 0.15,
                                           "track_width": 0.2}


def test_route_planes_nets_layers_mismatch_fails_before_copy(tmp_path,
                                                             monkeypatch):
    # route_planes.py's own mismatch handler is a print + exit 0 — the
    # backend must reject the pairing itself, before any file lands at
    # pcb_out and without spawning KRT at all.
    b = _backend(tmp_path)
    out = tmp_path / "out.kicad_pcb"
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_planes(_src(tmp_path), out,
                         nets=["GND", "VCC"], plane_layers=["In1.Cu"])
    assert not res.ok
    assert "pair one-to-one" in (res.reason or "")
    assert not out.exists()
    assert calls == []


def test_route_planes_empty_nets_rejected(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    out = tmp_path / "out.kicad_pcb"
    _patch_run(monkeypatch, [])
    res = b.route_planes(_src(tmp_path), out, nets=[], plane_layers=[])
    assert not res.ok
    assert not out.exists()


def test_route_planes_power_pairing_validated(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    out = tmp_path / "out.kicad_pcb"
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = b.route_planes(
        _src(tmp_path), out, nets=["GND"], plane_layers=["B.Cu"],
        options={"power_nets": ["VIN"], "power_net_widths": []})
    assert not res.ok
    assert "power_nets" in (res.reason or "")
    assert not out.exists() and calls == []


def test_route_planes_missing_summary_is_failure(tmp_path, monkeypatch):
    # On a summary-emitting checkout (0.18.x+), exit 0 without the trailing
    # JSON_SUMMARY means route_planes.py died on one of its print-and-return
    # error paths — not a successful pour.
    b = _backend(tmp_path)
    _patch_run(monkeypatch, [], stdout="ERROR: something\n", returncode=0)
    res = b.route_planes(_src(tmp_path), tmp_path / "out.kicad_pcb",
                         nets=["GND"], plane_layers=["B.Cu"])
    assert not res.ok


def test_route_planes_old_krt_needs_no_summary(tmp_path, monkeypatch):
    # 0.15.x route_planes.py never prints JSON_SUMMARY — an exit-0 run with
    # no summary line is an honest success there (version-sniffed, same
    # pattern as the diff-pair polarity CLI drift).
    b = _backend(tmp_path, planes_vintage="old")
    _patch_run(monkeypatch, [], stdout="Output written\n", returncode=0)
    res = b.route_planes(_src(tmp_path), tmp_path / "out.kicad_pcb",
                         nets=["GND"], plane_layers=["B.Cu"])
    assert res.ok
    assert res.stats["summary"] is None


def test_route_planes_stats_from_summary(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    _patch_run(monkeypatch, [])
    res = b.route_planes(_src(tmp_path), tmp_path / "out.kicad_pcb",
                         nets=["GND"], plane_layers=["B.Cu"])
    assert res.stats["min_clearance_used"] == 0.2
    assert res.stats["intentional_edge_band_nets"] == ["GND"]
    assert res.stats["nets"] == ["GND"]
    assert res.stats["plane_layers"] == ["B.Cu"]


def test_route_planes_missing_script_fails_cleanly(tmp_path):
    b = _backend(tmp_path, with_planes=False)
    res = b.route_planes(_src(tmp_path), tmp_path / "out.kicad_pcb",
                         nets=["GND"], plane_layers=["B.Cu"])
    assert not res.ok
    assert "route_planes.py missing" in (res.reason or "")


# --- backend: repair_planes --------------------------------------------------

def test_repair_planes_cmd_defaults(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    calls: list = []
    _patch_run(monkeypatch, calls, stdout=_REPAIR_STDOUT)
    res = b.repair_planes(_src(tmp_path), tmp_path / "out.kicad_pcb")
    assert res.ok
    (cmd,) = calls
    assert cmd[1].endswith("route_disconnected_planes.py")
    assert "--overwrite" in cmd and "--verbose" in cmd
    # Omitted nets/plane-layers ⇒ KRT auto-detects every net/layer with
    # zones; pad repair stays at its default (on) with no negating flag.
    for absent in ("--nets", "--plane-layers", "--no-repair-pads",
                   "--max-track-width", "--min-track-width", "--via-size",
                   "--zone-clearance", "--grid-step"):
        assert absent not in cmd
    assert res.stats["total_routes"] == 3
    assert res.stats["total_regions"] == 2


def test_repair_planes_cmd_full_options(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    calls: list = []
    _patch_run(monkeypatch, calls, stdout=_REPAIR_STDOUT)
    b.repair_planes(
        _src(tmp_path), tmp_path / "out.kicad_pcb",
        nets=["GND"], plane_layers=["In1.Cu"],
        options={"clearance": 0.2, "track_width": 0.3,
                 "max_track_width": 1.5, "min_track_width": 0.15,
                 "via_size": 0.5, "via_drill": 0.3, "zone_clearance": 0.25,
                 "grid_step": 0.05, "board_edge_clearance": 0.4,
                 "repair_pads": False})
    (cmd,) = calls
    assert cmd[cmd.index("--nets") + 1] == "GND"
    assert cmd[cmd.index("--plane-layers") + 1] == "In1.Cu"
    assert cmd[cmd.index("--max-track-width") + 1] == "1.5"
    assert cmd[cmd.index("--min-track-width") + 1] == "0.15"
    assert cmd[cmd.index("--board-edge-clearance") + 1] == "0.4"
    assert "--no-repair-pads" in cmd


def test_repair_planes_missing_script_fails_cleanly(tmp_path):
    b = _backend(tmp_path, with_repair=False)
    res = b.repair_planes(_src(tmp_path), tmp_path / "out.kicad_pcb")
    assert not res.ok
    assert "route_disconnected_planes.py missing" in (res.reason or "")


# --- backend: stitch_planes --------------------------------------------------

def test_stitch_planes_cmd_defaults(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    out = tmp_path / "out.kicad_pcb"
    calls: list = []
    _patch_run(monkeypatch, calls, stdout=_STITCH_STDOUT)
    res = b.stitch_planes(_src(tmp_path), out)
    assert res.ok
    (cmd,) = calls
    assert cmd[1].endswith("stitch_planes.py")
    # No --overwrite in stitch_planes.py's CLI: input/output positionals,
    # in == out stitches the copy in place.
    assert cmd[2] == str(out) and cmd[3] == str(out)
    assert "--overwrite" not in cmd
    assert "--verbose" in cmd
    for absent in ("--clearance", "--track-width", "--via-size", "--via-drill",
                   "--hole-to-hole-clearance", "--grid-step"):
        assert absent not in cmd


def test_stitch_planes_cmd_full_options(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    calls: list = []
    _patch_run(monkeypatch, calls, stdout=_STITCH_STDOUT)
    b.stitch_planes(
        _src(tmp_path), tmp_path / "out.kicad_pcb",
        options={"clearance": 0.15, "track_width": 0.15, "via_size": 0.45,
                 "via_drill": 0.25, "hole_to_hole_clearance": 0.3,
                 "grid_step": 0.05})
    (cmd,) = calls
    assert cmd[cmd.index("--clearance") + 1] == "0.15"
    assert cmd[cmd.index("--track-width") + 1] == "0.15"
    assert cmd[cmd.index("--via-size") + 1] == "0.45"
    assert cmd[cmd.index("--via-drill") + 1] == "0.25"
    assert cmd[cmd.index("--hole-to-hole-clearance") + 1] == "0.3"
    assert cmd[cmd.index("--grid-step") + 1] == "0.05"


def test_stitch_planes_netclass_autoread(tmp_path, monkeypatch):
    # stitch_planes.py's own CLI defaults (0.15/0.15) are NOT board-derived;
    # the backend keeps it consistent with the other methods by reading the
    # board's netclass when the caller didn't choose.
    b = _backend(tmp_path)
    src = _src(tmp_path)
    (tmp_path / "in.kicad_pro").write_text(json.dumps({
        "net_settings": {"classes": [{
            "name": "Default", "clearance": 0.2, "track_width": 0.25}]}}))
    calls: list = []
    _patch_run(monkeypatch, calls, stdout=_STITCH_STDOUT)
    b.stitch_planes(src, tmp_path / "out.kicad_pcb")
    (cmd,) = calls
    assert cmd[cmd.index("--clearance") + 1] == "0.2"
    assert cmd[cmd.index("--track-width") + 1] == "0.25"


def test_stitch_planes_parses_stitch_summary(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    _patch_run(monkeypatch, [], stdout=_STITCH_STDOUT)
    res = b.stitch_planes(_src(tmp_path), tmp_path / "out.kicad_pcb")
    assert res.stats["pours"] == 2
    assert res.stats["plane_nets"] == ["GND", "VCC"]
    assert res.stats["vias"] == 5
    assert res.stats["traces"] == 4
    assert res.stats["pads_needing_vias"] == 6
    assert res.stats["escaped_pads"] == 1
    assert res.stats["escape_vias"] == 1
    assert res.stats["pads_off_pour"] == {"GND": ["U1.4"]}
    assert res.stats["summary"]["total_time"] == 1.2


def test_stitch_planes_on_a_checkout_it_cannot_use_fails_cleanly(tmp_path):
    """The tool is SilkRein's own (#908), so it is never missing. This stub checkout has
    no engine for it, and the tool's own sentence is what comes back."""
    b = _backend(tmp_path)
    res = b.stitch_planes(_src(tmp_path), tmp_path / "out.kicad_pcb")
    assert not res.ok
    assert "stitch_planes.py: no kicad_parser.py in" in (res.reason or "")


# --- backend: route_pcb's stitch_planes option -------------------------------

def test_route_pcb_does_not_stitch_unless_asked(tmp_path, monkeypatch):
    b = _backend(tmp_path)
    calls: list = []
    _patch_run(monkeypatch, calls,
               stdout='JSON_SUMMARY: {"routed_single": [], '
                      '"failed_single": []}\n')
    res = b.route_pcb(_src(tmp_path), tmp_path / "out.kicad_pcb")
    assert calls
    assert "stitch_planes.py" not in {Path(str(cmd[1])).name for cmd in calls}
    assert "stitch_planes" not in res.stats


def test_route_pcb_keeps_the_routed_board_when_the_stitch_fails(tmp_path):
    """No engine for the stitch here (#908): the route stands and the stats say why."""
    b = _backend(tmp_path)
    routed = tmp_path / "out.kicad_pcb"
    routed.write_text("(kicad_pcb routed)")
    got = b._post_route_stitch(routed, 60.0)
    assert got["ok"] is False
    assert "no kicad_parser.py in" in got["reason"]
    assert routed.read_text() == "(kicad_pcb routed)"


def test_route_pcb_stitch_planes_runs_post_route(tmp_path, monkeypatch):
    """SR-1609: KRT's route.py has no --stitch-planes, so the option is served as a
    stitch pass after the route, by SilkRein's own tool (#908)."""
    b = _backend(tmp_path)
    calls: list = []
    _patch_run(monkeypatch, calls,
               stdout='JSON_SUMMARY: {"routed_single": [], "failed_single": []}\n'
                      'STITCH_SUMMARY: {"vias": 2, "traces": 1, "pours": 3}\n')
    res = b.route_pcb(_src(tmp_path), tmp_path / "out.kicad_pcb",
                      options={"stitch_planes": True})
    assert res.ok, res.reason
    route_cmd, stitch_cmd = calls[0], calls[1]
    assert "--stitch-planes" not in route_cmd
    assert any(str(c).endswith("stitch_planes.py") for c in stitch_cmd)
    assert "stitch_planes" in res.stats and "ok" in res.stats["stitch_planes"]


# --- wrapper orchestration (fake backend + fake cli) ------------------------

class _FakeBackend:
    """Scriptable plane backend: records calls, writes marker boards."""

    name = "fake-krt"

    def __init__(self, *, available=(True, ""), ok=True):
        self._available = available
        self._ok = ok
        self.calls: list = []

    def available(self):
        return self._available

    def _result(self, pcb_out, marker, stats):
        if self._ok:
            Path(pcb_out).write_text(marker)
        return AutorouterResult(
            ok=self._ok, backend=self.name, pcb_out=Path(pcb_out),
            stats=stats, reason=None if self._ok else "plane tool failed")

    def route_planes(self, pcb_in, pcb_out, *, nets, plane_layers,
                     options=None, timeout_s=0):
        self.calls.append({"method": "route_planes", "nets": nets,
                           "plane_layers": plane_layers, "options": options})
        return self._result(pcb_out, "(kicad_pcb poured)", {
            "nets": nets, "plane_layers": plane_layers,
            "min_clearance_used": 0.2, "intentional_edge_band_nets": []})

    def repair_planes(self, pcb_in, pcb_out, *, nets=None, plane_layers=None,
                      options=None, timeout_s=0):
        self.calls.append({"method": "repair_planes", "nets": nets,
                           "plane_layers": plane_layers, "options": options})
        return self._result(pcb_out, "(kicad_pcb repaired)", {
            "total_routes": 3, "total_regions": 2, "min_clearance_used": 0.2})

    def stitch_planes(self, pcb_in, pcb_out, *, options=None, timeout_s=0):
        self.calls.append({"method": "stitch_planes", "options": options})
        return self._result(pcb_out, "(kicad_pcb stitched)", {
            "pours": 2, "plane_nets": ["GND"], "vias": 5, "traces": 4,
            "pads_needing_vias": 6, "escaped_pads": 1, "escape_vias": 1})


class _FakeCli:
    def __init__(self):
        self.drc_calls: list = []

    def drc(self, pcb, report_path=None, schematic_parity=True, **_kw):
        self.drc_calls.append(Path(pcb))
        return SimpleNamespace(report={"violations": [],
                                       "unconnected_items": []})

    def refill_zones(self, pcb, **_kw):  # pragma: no cover - pour-less fixtures
        raise AssertionError("refill on a pour-less board")


def _board(tmp_path: Path) -> Path:
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    return pcb


def test_wrapper_unavailable_backend_short_circuits(tmp_path):
    out = pl.stitch_planes(
        _board(tmp_path), backend=_FakeBackend(available=(False, "no krt")),
        cli=_FakeCli())
    assert out == {"ok": False, "backend": "fake-krt", "reason": "no krt"}


def test_wrapper_failure_returns_reason_without_drc(tmp_path):
    cli = _FakeCli()
    out = pl.route_planes(_board(tmp_path), nets=["GND"],
                          plane_layers=["B.Cu"],
                          backend=_FakeBackend(ok=False), cli=cli)
    assert not out["ok"]
    assert out["reason"] == "plane tool failed"
    assert cli.drc_calls == []  # no verify on a failed run
    assert "pcb_out" not in out


def test_wrapper_route_planes_forwards_and_ships(tmp_path):
    cli = _FakeCli()
    b = _FakeBackend()
    out = pl.route_planes(
        _board(tmp_path), nets=["GND"], plane_layers=["In1.Cu"],
        clearance_mm=0.2, via_size_mm=0.5, add_gnd_vias=True,
        gnd_via_distance_mm=1.5, power_nets=["VIN"], power_net_widths=[0.8],
        add_teardrops=True, backend=b, cli=cli)
    assert out["ok"]
    (call,) = b.calls
    assert call["nets"] == ["GND"] and call["plane_layers"] == ["In1.Cu"]
    opts = call["options"]
    assert opts["clearance"] == 0.2
    assert opts["via_size"] == 0.5
    assert opts["add_gnd_vias"] is True
    assert opts["gnd_via_distance"] == 1.5
    assert opts["power_nets"] == ["VIN"]
    assert opts["power_net_widths"] == [0.8]
    assert opts["add_teardrops"] is True
    routed = Path(out["pcb_out"])
    assert routed.name == "board.planes.kicad_pcb"
    assert routed.read_text() == "(kicad_pcb poured)"
    assert out["planes"]["min_clearance_used"] == 0.2
    assert out["drc_delta"]["totals"]["net"] == 0
    # before-DRC on the ORIGINAL, after-DRC on the poured copy
    assert cli.drc_calls[0].name == "board.kicad_pcb"


def test_wrapper_repair_planes_autodetect_default(tmp_path):
    b = _FakeBackend()
    out = pl.repair_planes(_board(tmp_path), backend=b, cli=_FakeCli())
    assert out["ok"]
    (call,) = b.calls
    assert call["nets"] is None and call["plane_layers"] is None
    assert call["options"]["repair_pads"] is True
    assert Path(out["pcb_out"]).name == "board.plane_repair.kicad_pcb"
    assert out["plane_repair"] == {"total_routes": 3, "total_regions": 2,
                                   "min_clearance_used": 0.2}


def test_wrapper_stitch_planes_ships_stats_block(tmp_path):
    out = pl.stitch_planes(_board(tmp_path), via_size_mm=0.45,
                           backend=_FakeBackend(), cli=_FakeCli())
    assert out["ok"]
    assert Path(out["pcb_out"]).name == "board.stitched.kicad_pcb"
    assert out["stitch"]["vias"] == 5
    assert out["stitch"]["plane_nets"] == ["GND"]


def test_wrapper_verify_off_skips_drc(tmp_path):
    cli = _FakeCli()
    out = pl.stitch_planes(_board(tmp_path), backend=_FakeBackend(), cli=cli,
                           verify=False)
    assert out["ok"] and "drc_delta" not in out
    assert cli.drc_calls == []


def test_wrapper_ships_both_rule_sidecars(tmp_path):
    pcb = _board(tmp_path)
    pcb.with_suffix(".kicad_pro").write_text("{}")
    pcb.with_suffix(".kicad_dru").write_text("(version 1)")
    out = pl.stitch_planes(pcb, backend=_FakeBackend(), cli=_FakeCli(),
                           verify=False)
    routed = Path(out["pcb_out"])
    assert Path(out["pro_out"]) == routed.with_suffix(".kicad_pro")
    assert Path(out["dru_out"]) == routed.with_suffix(".kicad_dru")
    assert routed.with_suffix(".kicad_dru").read_text() == "(version 1)"


def test_wrapper_explicit_out_pcb(tmp_path):
    dst = tmp_path / "sub" / "custom.kicad_pcb"
    out = pl.stitch_planes(_board(tmp_path), out_pcb=dst,
                           backend=_FakeBackend(), cli=_FakeCli(),
                           verify=False)
    assert Path(out["pcb_out"]) == dst.resolve()
    assert dst.exists()


# --- live integration (real KRT; skips when absent) -------------------------

def _live_backend(*scripts: str) -> KiCadRoutingToolsBackend:
    require_krt()
    backend = KiCadRoutingToolsBackend()
    for s in scripts:
        # SR-1567 item 3: ask the backend (flat OR py_router/py_tools layout,
        # SR-1450), not ``dir / s`` — the flat lookup skipped these at the pinned
        # 0.22.0 as "predates", which is backwards (SR-1609: some were dropped).
        if backend.script(s) is None:
            pytest.skip(f"KRT {backend.version} at {backend.dir} ships no {s} "
                        "(flat or py_router layout) — see SR-1609")
    return backend


@pytest.mark.krt
def test_stitch_planes_live_pourless_noop(tmp_path):
    # A board with no pours must no-op clean — the property that makes the
    # stitch pass safe to run unconditionally after a route. This also
    # exercises the real stitch_planes.py CLI (flag drift shows up here,
    # not in the hermetic cmd tests).
    backend = _live_backend("stitch_planes.py")
    from kicad_mcp.authoring.pcb_writer import build_pcb

    spec = {
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "0603"},
            {"ref": "R2", "value": "1k", "footprint": "0603"},
        ],
        "nets": [{"name": "SIG", "nodes": [["R1", "1"], ["R2", "1"]]}],
    }
    pcb = tmp_path / "tiny.kicad_pcb"
    built = build_pcb(spec, pcb, place_board=True)
    assert built["ok"]

    out = pl.stitch_planes(pcb, verify=False, backend=backend,
                           timeout_s=180.0)
    assert out["ok"], out.get("reason")
    assert Path(out["pcb_out"]).exists()
    assert not out["stitch"]["pours"]  # no pours → clean no-op


def _two_resistor_board(tmp_path: Path) -> Path:
    from kicad_mcp.authoring.pcb_writer import build_pcb

    spec = {
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "0603"},
            {"ref": "R2", "value": "1k", "footprint": "0603"},
        ],
        "nets": [
            {"name": "SIG", "nodes": [["R1", "1"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]},
        ],
    }
    pcb = tmp_path / "tiny.kicad_pcb"
    built = build_pcb(spec, pcb, place_board=True)
    assert built["ok"]
    return pcb


@pytest.mark.krt
def test_route_planes_live_gnd_pour(tmp_path):
    # Pour GND on B.Cu of a tiny two-resistor board and verify the zone
    # materializes in the output — a real end-to-end route_planes.py run.
    backend = _live_backend("route_planes.py")
    pcb = _two_resistor_board(tmp_path)
    out = pl.route_planes(pcb, nets=["GND"], plane_layers=["B.Cu"],
                          verify=False, backend=backend, timeout_s=300.0)
    assert out["ok"], out.get("reason")
    routed = Path(out["pcb_out"])
    assert routed.exists()
    txt = routed.read_text()
    assert "(zone" in txt and '"GND"' in txt


@pytest.mark.krt
def test_route_planes_live_rip_blocker_nets_is_a_reason_not_a_usage_error(tmp_path):
    """#1042: on real KRT every name died in argparse (exit 2) and came back as the tail
    of its usage text."""
    require_krt()
    pcb = _two_resistor_board(tmp_path)
    out = pl.route_planes(pcb, nets=["GND"], plane_layers=["B.Cu"],
                          rip_blocker_nets=["SIG"], max_rip_nets=5,
                          reroute_ripped_nets=True, verify=False, timeout_s=300.0)
    assert not out["ok"]
    assert "rip_blocker_nets=['SIG'] cannot be served" in out["reason"]
    assert "unrecognized arguments" not in out["reason"]
    assert "pcb_out" not in out


@pytest.mark.krt
def test_route_planes_live_takes_every_option_we_send(tmp_path):
    """The hermetic command tests cannot see a flag that KRT dropped; its own parser
    can. Every option of the wrapper but the refused one, on real KRT (#1042)."""
    require_krt()
    pcb = _two_resistor_board(tmp_path)
    out = pl.route_planes(
        pcb, nets=["GND"], plane_layers=["B.Cu"], clearance_mm=0.2, track_width_mm=0.3,
        via_size_mm=0.5, via_drill_mm=0.3, zone_clearance_mm=0.25,
        board_edge_clearance_mm=0.4, grid_step_mm=0.05, skip_existing_zones=True,
        max_rip_nets=5, reroute_ripped_nets=True, power_nets=["SIG"],
        power_net_widths=[0.8], add_gnd_vias=True, gnd_via_net="GND",
        gnd_via_distance_mm=1.5, add_teardrops=True, verify=False, timeout_s=300.0)
    assert out["ok"], out.get("reason")
    assert "(zone" in Path(out["pcb_out"]).read_text()


def _copper_items(pcb: str) -> list[str]:
    """The board's copper, without the ids KRT draws anew on every run."""
    text = re.sub(r'\((?:uuid|tstamp) "?[^")]*"?\)', "", Path(pcb).read_text())
    return [text[m.start():].split("\n\t(", 1)[0]
            for m in re.finditer(r"^\s*\((?:zone|segment|via|arc)\b", text, re.MULTILINE)]


@pytest.mark.krt
def test_route_planes_live_the_options_it_names_change_no_copper(tmp_path):
    """#1095. The second half goes red on a KRT whose pour uses one of them again."""
    require_krt()
    pcb = _two_resistor_board(tmp_path)
    kw = {"nets": ["GND"], "plane_layers": ["B.Cu"], "verify": False, "timeout_s": 300.0}
    plain = pl.route_planes(pcb, out_pcb=tmp_path / "plain.kicad_pcb", **kw)
    given = pl.route_planes(pcb, out_pcb=tmp_path / "given.kicad_pcb", **kw, **_IDLE)
    assert plain["ok"] and given["ok"], (plain.get("reason"), given.get("reason"))
    assert "options_not_used" not in plain and "warnings" not in plain
    assert given["options_not_used"] == list(_IDLE)
    assert "had no effect" in " ".join(given["warnings"])
    copper = _copper_items(plain["pcb_out"])
    assert copper and _copper_items(given["pcb_out"]) == copper


@pytest.mark.krt
def test_route_planes_live_leaves_smd_pads_to_repair_planes(tmp_path):
    """What the docstrings say of the pinned KRT: the pour lays no tap to a pad on
    another layer, and ``repair_planes`` does (#1042)."""
    require_krt()
    poured = pl.route_planes(_two_resistor_board(tmp_path), nets=["GND"],
                             plane_layers=["B.Cu"], verify=False, timeout_s=300.0)
    assert poured["ok"], poured.get("reason")
    text = Path(poured["pcb_out"]).read_text()
    assert "(via" not in text and "(segment" not in text
    fixed = pl.repair_planes(poured["pcb_out"], verify=False, timeout_s=300.0)
    assert fixed["ok"], fixed.get("reason")
    assert "(via" in Path(fixed["pcb_out"]).read_text()
