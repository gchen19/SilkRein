"""SR-1455 — the copper-to-hole rule KiCad enforces and KRT does not model."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import (
    KiCadRoutingToolsBackend,
    board_hole_rules,
    hole_clearance_guard,
    hole_clearance_risk,
)

#: SR-1615 — these fake checkouts run under the test interpreter; see the fixture.
pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")


def _pro(tmp_path, rules=None, default=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    data = {"board": {"design_settings": {"rules": rules or {}}},
            "net_settings": {"classes": [dict(name="Default", **(default or {}))]}}
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(data))
    return pcb


def test_needed_clearance_covers_the_thinnest_ring_krt_may_lay(tmp_path):
    # the bench boards: 0.6/0.3 Default via (0.15 ring), floor ring 0.075,
    # KiCad default hole clearance 0.25 → KRT must stand 0.175 off copper
    pcb = _pro(tmp_path, rules={"min_via_annular_width": 0.075},
               default={"clearance": 0.15, "via_diameter": 0.6, "via_drill": 0.3})
    r = board_hole_rules(pcb)
    assert r["hole_clearance"] == 0.25 and r["annular"] == 0.15 and r["min_annular"] == 0.075
    assert r["needed_clearance"] == 0.175


def test_needed_clearance_never_drops_below_the_class_clearance(tmp_path):
    pcb = _pro(tmp_path, rules={"min_hole_clearance": 0.1},
               default={"clearance": 0.2, "via_diameter": 0.8, "via_drill": 0.4})
    assert board_hole_rules(pcb)["needed_clearance"] == 0.2


def test_project_hole_clearance_wins_over_the_kicad_default(tmp_path):
    pcb = _pro(tmp_path, rules={"min_hole_clearance": 0.3, "min_via_annular_width": 0.1},
               default={"clearance": 0.15, "via_diameter": 0.5, "via_drill": 0.3})
    r = board_hole_rules(pcb)
    assert r["hole_clearance"] == 0.3 and r["needed_clearance"] == 0.2


def test_missing_project_falls_back_to_kicad_defaults(tmp_path):
    pcb = tmp_path / "lonely.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    r = board_hole_rules(pcb)
    assert r["hole_clearance"] == 0.25 and (r["via_size"], r["via_drill"]) == (0.6, 0.3)
    assert r["needed_clearance"] == 0.2          # 0.25 − 0.15 ring = 0.10 < class 0.2



def _via(x, y, size, drill, net):
    return (f'\t(via\n\t\t(at {x} {y})\n\t\t(size {size})\n\t\t(drill {drill})\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n\t\t(net "{net}")\n\t)\n')


def test_hole_clearance_risk_names_the_thin_ring_vias(tmp_path):
    pcb = _pro(tmp_path, rules={"min_via_annular_width": 0.075},
               default={"clearance": 0.15, "via_diameter": 0.6, "via_drill": 0.3})
    routed = tmp_path / "routed.kicad_pcb"
    routed.write_text("(kicad_pcb\n" + _via(1, 1, 0.6, 0.3, "GND") + _via(2, 2, 0.45, 0.3, "VOUT")
                      + _via(3, 3, 0.5, 0.3, "VIN") + ")\n")
    r = hole_clearance_risk(routed, pcb)
    assert r["ring_needed"] == 0.1                       # 0.25 hole rule − 0.15 clearance
    assert r["vias_total"] == 3 and r["vias_at_risk"] == 1
    assert r["at_risk"][0]["net"] == "VOUT" and r["at_risk"][0]["ring"] == 0.075
    # a 0.5/0.3 via (0.10 ring) sits exactly at the edge and is NOT at risk


def test_hole_clearance_risk_survives_a_missing_board(tmp_path):
    pcb = _pro(tmp_path, default={"clearance": 0.15})
    r = hole_clearance_risk(tmp_path / "nope.kicad_pcb", pcb)
    assert r["vias_total"] == 0 and r["vias_at_risk"] == 0 and "unreadable" in r


def _fake_krt(tmp_path, *, net_clearances=True):
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "route.py").write_text("# stub add_argument('--escalation')\n"
                                + ("add_argument('--net-clearances')\n" if net_clearances else ""))
    (d / "rust_router/grid_router.so").write_text("")
    return d


def _board_with_nets(tmp_path):
    pcb = _pro(tmp_path / "b", rules={"min_via_annular_width": 0.075},
               default={"clearance": 0.15, "via_diameter": 0.6, "via_drill": 0.3})
    pcb.write_text('(kicad_pcb (net 0 "") (net 1 "GND") (net 2 "SW") (pad (net "VIN")))')
    return pcb


def _record(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stderr="",
                               stdout='JSON_SUMMARY: {"routed_single": [], "failed_single": []}\n')
    monkeypatch.setattr(r.subprocess, "run", fake_run)
    return calls, sys.executable


def test_guard_writes_a_per_net_file_at_needed_plus_grid(tmp_path):
    pcb = _board_with_nets(tmp_path)
    g = hole_clearance_guard(pcb, tmp_path, grid_step=0.05, class_clearance=0.15)
    assert g["applied"] and g["needed"] == 0.225 and g["nets"] == 3   # GND, SW, VIN; not ""
    assert json.loads(Path(g["clearance_file"]).read_text()) == {"GND": 0.225, "SW": 0.225,
                                                                  "VIN": 0.225}
    # a board whose class clearance already covers the hole rule: nothing to do
    g2 = hole_clearance_guard(pcb, tmp_path / "x", grid_step=0.05, class_clearance=0.3)
    assert not g2["applied"] and g2["clearance_file"] is None


def test_route_pcb_passes_the_guard_only_when_asked(tmp_path, monkeypatch):
    calls, py = _record(monkeypatch)
    krt = KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path), python=py)
    pcb = _board_with_nets(tmp_path)
    # ``route_pcb`` lives in ``routability_backend`` and looks the refill up THERE (SR-1686);
    # a rebind on the façade would leave the real kicad-cli refill in the call path.
    monkeypatch.setattr("kicad_mcp.autorouter.routability_backend._refill_zones_checked",
                        lambda p, **_: (True, []))
    res = krt.route_pcb(pcb, tmp_path / "out" / "o.kicad_pcb", options={"grid_step": 0.05})
    assert "--net-clearances" not in calls[-1]   # default off: bq25622 1→4 nets
    assert "--escalation" in calls[-1] and "hole_clearance_guard" not in res.stats
    res = krt.route_pcb(pcb, tmp_path / "out2" / "o.kicad_pcb",
                        options={"grid_step": 0.05, "hole_clearance_guard": True})
    cmd = calls[-1]
    i = cmd.index("--net-clearances")
    assert cmd[i + 1].endswith("hole_clearance_guard.net_clearances.json")
    assert cmd[cmd.index("--clearance") + 1] == "0.225"
    hg = res.stats["hole_clearance_guard"]
    assert hg["applied"] and hg["needed"] == 0.225
    assert "clearance_file" not in res.stats["hole_clearance_guard"]


def test_route_pcb_skips_the_guard_on_a_checkout_without_net_clearances(tmp_path, monkeypatch):
    calls, py = _record(monkeypatch)
    krt = KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path, net_clearances=False), python=py)
    # ``route_pcb`` lives in ``routability_backend`` and looks the refill up THERE (SR-1686);
    # a rebind on the façade would leave the real kicad-cli refill in the call path.
    monkeypatch.setattr("kicad_mcp.autorouter.routability_backend._refill_zones_checked",
                        lambda p, **_: (True, []))
    res = krt.route_pcb(_board_with_nets(tmp_path), tmp_path / "o.kicad_pcb",
                        options={"hole_clearance_guard": True})
    assert "--net-clearances" not in calls[-1] and "hole_clearance_guard" not in res.stats
