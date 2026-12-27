"""#220: the krt arm consumes a routing intent's soft costs, net order and via cost.

``route_with_intent`` turns :func:`silkrein.route.intent_krt.intent_krt_active`
on for a krt arm; every KRT ``route.py`` run in that context gets
``--soft-costs <file>`` (corridors / soft keep-outs), ``--ordering original``
with the ordered nets listed first (KRT's direct-first pass and its plan of all
nets off), and ``--via-cost``. These tests pin the arguments on the backend's real
command line without running KRT; the last one runs it.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
from silkrein.route import intent_krt as ik
from silkrein.route.autorouter import routability_backend
from silkrein.route.autorouter.krt_run import KrtRun
from silkrein.route.autorouter.routability import KiCadRoutingToolsBackend
from silkrein.route.intent import validate_intent
from silkrein.route.intent_route import route_with_intent

from tests.conftest import require_krt

INTENT = {
    "corridors": [{"name": "lane", "layer": "B.Cu", "nets": ["SDA", "SCL"], "cost": 0.5,
                   "polygon_mm": [[0, 0], [4, 0], [4, 2], [0, 2]]}],
    "keepouts": [{"name": "quiet", "layer": "*", "nets": ["CLK"], "cost": 2.0,
                  "polygon_mm": [[5, 5], [6, 5], [6, 6]]}],
    "net_order": ["CLK", "SDA"],
    "objective": {"vias": 3.0, "length": 1.0},
}
BOARD_NETS = ["GND", "SDA", "SCL", "CLK", "VCC"]


def _compiled(d=INTENT):
    it, errors = validate_intent(d)
    assert errors == [], errors
    krt, _ = ik.compile_intent_krt(it, board_nets=BOARD_NETS)
    return krt


def _flag_values(cmd: list[str], flag: str) -> list[str]:
    i = cmd.index(flag) + 1
    j = next((k for k in range(i, len(cmd)) if cmd[k].startswith("--")), len(cmd))
    return cmd[i:j]


def test_inert_outside_an_intent():
    assert ik.krt_route_args("/x/r.kicad_pcb", None, lambda f: True) is None


def test_args_pin_soft_costs_order_and_via_cost(tmp_path):
    out = tmp_path / "r.kicad_pcb"
    with ik.intent_krt_active(_compiled()) as log:
        a = ik.krt_route_args(out, None, lambda f: True)
    assert a["flags"] == ["--soft-costs", str(out.with_suffix(".intent_soft_costs.json")),
                          "--via-cost", "225",
                          "--ordering", "original"]
    assert a["nets"] == ["CLK", "SDA", "*"]          # ordered names first, then the rest
    assert a["env"] == {ik.DIRECT_FIRST_ENV: "0", ik.PLAN_TOGETHER_ENV: "0"}
    assert log == [a] and a["ignored"] == []
    doc = json.loads(out.with_suffix(".intent_soft_costs.json").read_text())
    (lane, quiet) = doc["regions"]
    assert lane["kind"] == "corridor" and lane["owners"] == ["SDA", "SCL"]
    assert lane["layers"] == ["B.Cu"] and lane["cost_mm"] == 0.5
    assert quiet["kind"] == "keepout" and quiet["applies_to"] == ["CLK"]
    assert quiet["layers"] == ["*"]
    # the region shape is the one py_router/intent_costs.py reads
    assert set(lane) == {"name", "kind", "layers", "polygon_mm", "cost_mm", "owners",
                         "applies_to"}


def test_a_scoped_run_keeps_its_scope():
    """A finish run over some nets only: the order is cut to that scope and the
    scope's own patterns follow the ordered names."""
    with ik.intent_krt_active(_compiled()):
        a = ik.krt_route_args("/nowhere/r.kicad_pcb", ["S*", "!SCL"],
                              lambda f: f != "--soft-costs")
    assert a["nets"] == ["SDA", "S*", "!SCL"]        # CLK is out of scope
    assert "--soft-costs" not in a["flags"]
    (miss,) = a["ignored"]
    assert miss["target"] == "krt" and "--soft-costs" in miss["reason"]


def test_no_order_leaves_the_nets_and_the_ordering_alone():
    d = {k: v for k, v in INTENT.items() if k != "net_order"}
    with ik.intent_krt_active(_compiled(d)):
        a = ik.krt_route_args("/nowhere/r.kicad_pcb", ["VCC"], lambda f: f != "--soft-costs")
    assert a["nets"] is None and "--ordering" not in a["flags"] and a["env"] == {}


@pytest.fixture
def krt_cmd(monkeypatch):
    """A KRT backend whose ``route.py`` is never run; ``runs`` gets each
    ``(argv, env_extra)``."""
    runs: list = []
    krt = KiCadRoutingToolsBackend()
    monkeypatch.setattr(krt, "available", lambda: (True, None))
    monkeypatch.setattr(krt, "script", lambda name: Path("/krt") / name)
    monkeypatch.setattr(krt, "_script_speaks", lambda script, token: True)

    def fake_run(cmd, timeout_s, pcb_out, env_extra=None, **_):
        runs.append(([str(c) for c in cmd], dict(env_extra or {})))
        krt.pth_layers_normalized = 0
        return KrtRun(returncode=0, stdout="", stderr="", seconds=0.0)

    monkeypatch.setattr(krt, "_run_krt_streamed", fake_run)
    monkeypatch.setattr(routability_backend, "_has_zones", lambda p: False)
    monkeypatch.setattr(routability_backend, "hole_clearance_risk", lambda out, src: None)
    return krt, runs


def _toy_board(tmp_path: Path) -> Path:
    pcb = tmp_path / "in.kicad_pcb"
    pcb.write_text("(kicad_pcb (version 20241229)\n"
                   + "".join(f'  (net {i} "{n}")\n' for i, n in enumerate(["", *BOARD_NETS]))
                   + ")\n")
    return pcb


def test_backend_command_line_carries_the_intent(tmp_path, krt_cmd):
    krt, runs = krt_cmd
    pcb = _toy_board(tmp_path)
    out = tmp_path / "out" / "r.kicad_pcb"
    with ik.intent_krt_active(_compiled()) as log:
        krt.route_pcb(pcb, out, options={"krt_env": {"KICAD_X": "1"}})
    ((cmd, env),) = runs
    assert _flag_values(cmd, "--soft-costs") == [str(out.with_suffix(".intent_soft_costs.json"))]
    assert _flag_values(cmd, "--via-cost") == ["225"]
    assert _flag_values(cmd, "--ordering") == ["original"]
    assert _flag_values(cmd, "--nets") == ["CLK", "SDA", "*"]
    assert cmd.count("--nets") == 1
    assert env == {ik.DIRECT_FIRST_ENV: "0", ik.PLAN_TOGETHER_ENV: "0",
                   "KICAD_X": "1"}                            # the caller's knobs kept
    assert len(log) == 1


def test_backend_without_an_intent_is_unchanged(tmp_path, krt_cmd):
    krt, runs = krt_cmd
    pcb = _toy_board(tmp_path)
    krt.route_pcb(pcb, tmp_path / "o" / "r.kicad_pcb", nets=["SDA"])
    ((cmd, env),) = runs
    for flag in ("--soft-costs", "--via-cost", "--ordering"):
        assert flag not in cmd
    assert _flag_values(cmd, "--nets") == ["SDA"] and env == {}


def test_route_with_intent_reports_each_krt_run(tmp_path, krt_cmd):
    """The krt arm end to end through route_with_intent, with the backend as
    the route function: intent_applied["krt"] has the run's flags."""
    krt, runs = krt_cmd
    pcb = _toy_board(tmp_path)

    def route_fn(staged, *, out_pcb, engine, best_arms, **kw):
        r = krt.route_pcb(Path(staged), Path(out_pcb))
        return {"ok": r.ok, "pcb_out": out_pcb}

    res = route_with_intent(str(pcb), INTENT, route_fn=route_fn, engine="krt",
                            out_pcb=str(tmp_path / "o" / "r.kicad_pcb"))
    (run,) = res["intent_applied"]["krt"]
    assert run["flags"][:1] == ["--soft-costs"] and run["nets"] == ["CLK", "SDA", "*"]
    krt_ign = {e["field"] for e in res["intent_ignored"] if e["target"] == "krt"}
    assert not {"corridors[0]", "keepouts[0]", "net_order", "objective.vias"} & krt_ign
    assert len(runs) == 1


@pytest.mark.krt
def test_the_installed_krt_routes_the_nets_in_the_order_given(tmp_path):
    """With its plan of all nets on, KRT 0.25.2 routes the planned nets first (#992)."""
    require_krt()
    krt = KiCadRoutingToolsBackend()
    board = Path(krt.dir) / "kicad_files" / "lvds_converter_dualclk_gnd.kicad_pcb"
    order = ["/CLK_N", "/Q1", "/DATA"]
    compiled = ik.krt_intent_from_dict({"net_order": order})
    with ik.intent_krt_active(compiled):
        got = ik.krt_route_args(tmp_path / "o.kicad_pcb", None, lambda _flag: True)
    r = subprocess.run([str(krt.python), str(krt.script("route.py")), str(board),
                        str(tmp_path / "o.kicad_pcb"), *got["flags"], "--nets", *got["nets"],
                        "--escalation", "off"],
                       cwd=krt.dir, env={**os.environ, **got["env"]}, capture_output=True,
                       text=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    routed = re.findall(r"^\[\d+/\d+.*?\] Routing (\S+)", r.stdout, re.MULTILINE)
    assert routed[:3] == order, r.stdout[-2000:] + r.stderr[-1000:]
