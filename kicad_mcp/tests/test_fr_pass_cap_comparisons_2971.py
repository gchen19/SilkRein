"""SR-2971 — Freerouting's pass-cap memo is box-wide history, so a caller that
COMPARES two routes must not let it decide which one ran capped.

Measured (``design/router_bench/2026-11-26-2971-pass-cap-audit.md``): the same
rp2040_min board routed twice through the MCP ``autoroute`` read differently
when the second route inherited the cap the first one learned. These pin the
fixes: the ``pinned`` helper, the placement probe that ranks candidates, the
``best`` census, the eval harness's private memo, and the router bench's
explicit pass count (which is why it never needed one).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from kicad_mcp.autorouter import fr_pass_cap
from tests.test_autoroute_deadline_2700 import BGA100, stub_jar  # noqa: F401  (fixture)

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


# ------------------------------------------------------------------ the helper

@pytest.mark.parametrize("before", [None, "/box/fr_pass_caps.json"])
def test_pinned_overrides_the_environment_and_restores_it(monkeypatch, before):
    if before is None:
        monkeypatch.delenv(fr_pass_cap.ENV, raising=False)
    else:
        monkeypatch.setenv(fr_pass_cap.ENV, before)
    with fr_pass_cap.pinned() as st:
        assert st == "off" == fr_pass_cap.state()
        assert fr_pass_cap.PassCap(Path("x.dsn"), "2.5.0", (2, 5, 0), {}).key is None
    assert os.environ.get(fr_pass_cap.ENV) == before
    # restored on the way out of an error too
    with pytest.raises(RuntimeError), fr_pass_cap.pinned("/private/memo.json"):
        assert fr_pass_cap.state() == "/private/memo.json"
        raise RuntimeError
    assert os.environ.get(fr_pass_cap.ENV) == before


def test_state_names_the_default_file_when_unset(monkeypatch):
    monkeypatch.delenv(fr_pass_cap.ENV, raising=False)
    assert fr_pass_cap.state() == str(fr_pass_cap.DEFAULT_PATH)


def test_a_pinned_route_ignores_a_cap_the_box_learned(stub_jar):  # noqa: F811
    """The bug, on the stub jar: route 1 learns cap 1 in the box memo; a second
    route of the same job outside ``pinned`` is launched capped, inside it is
    not — so the two sides of a comparison run one configuration."""
    run, tmp = stub_jar
    first, _ = run(BGA100)
    assert first.stats["pass_cap"]["learned"]["cap"] == 1
    _, capped = run(BGA100)
    assert "--router.autorouter.max_passes=1" in capped
    with fr_pass_cap.pinned():
        res, argv = run(BGA100)
    assert not any("max_passes" in a for a in argv) and "pass_cap" not in res.stats
    assert json.loads((tmp / "memo.json").read_text())        # the box memo is untouched


# ----------------------------------------------------------- the placement probe

def test_the_fr_probe_ranks_every_candidate_uncapped(monkeypatch, tmp_path):
    from kicad_mcp import cli as cli_mod
    from kicad_mcp.authoring.pcb import routability_oracle as ro
    from kicad_mcp.autorouter import orchestrator
    seen = {}

    def fake_autoroute(pcb, backend, options=None, out_pcb=None, **kw):
        seen["options"] = options
        Path(out_pcb).write_text("(kicad_pcb)")
        return {"ok": True}

    class Cli:
        def refill_zones(self, *a, **k):
            pass

        def drc(self, *a, **k):
            return type("R", (), {"report": {"unconnected_items": [1, 2]}})()

    class Backend:
        def available(self):
            return True, ""

    monkeypatch.setattr(orchestrator, "autoroute", fake_autoroute)
    monkeypatch.setattr(cli_mod, "KiCadCli", Cli)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    res = ro.score_placement_fr_probe(pcb, backend=Backend())
    assert res["ok"] and res["unrouted"] == 2
    assert seen["options"].get("pass_cap") is False and res["fr_pass_caps"] == "off"


# ------------------------------------------------------------------ engine=best

def test_the_best_census_reports_each_arms_pass_cap():
    from kicad_mcp.autorouter import engines
    capped = {"ok": True, "unconnected_after": 0, "drc_errors": 0,
              "pass_cap": {"applied": 22, "reproduced": True}}
    results = {"freerouting": capped, "krt": {"ok": False, "reason": "x"}}
    _winner, census = engines.select_best(results)
    assert census["freerouting"]["pass_cap"] == {"applied": 22, "reproduced": True}
    assert census["krt"]["pass_cap"] is None


# ------------------------------------------------------------------ eval harness

def _run_scenario():
    sys.path.insert(0, str(REPO / "evals"))
    import run_scenario
    return run_scenario


def test_an_eval_run_gets_its_own_empty_memo(monkeypatch, tmp_path):
    rs = _run_scenario()
    monkeypatch.delenv(fr_pass_cap.ENV, raising=False)
    monkeypatch.delenv(rs.OLD_PASS_CAP_ENV, raising=False)
    cfg = json.loads(rs._mcp_config(tmp_path).read_text())
    env = cfg["mcpServers"]["kicad"]["env"]
    assert env[fr_pass_cap.ENV] == str(tmp_path / "fr_pass_caps.json")
    assert not (tmp_path / "fr_pass_caps.json").exists()      # starts empty
    monkeypatch.setenv(fr_pass_cap.ENV, "off")                  # an explicit choice is kept
    cfg = json.loads(rs._mcp_config(tmp_path).read_text())
    assert fr_pass_cap.ENV not in cfg["mcpServers"]["kicad"]["env"]


# --------------------------------------------------------- router bench: immune

def test_router_bench_freerouting_arms_pass_an_explicit_pass_count(monkeypatch, tmp_path):
    """An explicit ``passes`` always beats the memo (``PassCap`` keys nothing),
    and every Freerouting arm of the bench — and so the nightly lane and
    ``ensemble_ab``, which reuse its engine table — passes one. If an arm ever
    drops it, the bench starts depending on what the box routed before."""
    sys.path.insert(0, str(HERE.parent / "scripts"))
    import router_bench as RB

    from kicad_mcp.autorouter import engines
    got = []

    class FR:
        version = "2.5.0"

        def __init__(self, *a, **k):
            pass

        def available(self):
            return True, ""

    def fake_autoroute(pcb, backend, options=None, **kw):
        got.append(options)
        return {"ok": True}

    monkeypatch.setattr(RB, "FreeroutingJarBackend", FR)
    monkeypatch.setattr(RB, "autoroute", fake_autoroute)
    monkeypatch.setattr(RB, "KiCadRoutingToolsBackend", FR)
    monkeypatch.setattr(engines, "route_krt_then_fr",
                        lambda pre, *, fr_route, **kw: fr_route(pre, kw["out_pcb"], 1.0))
    ctx = {"route_nets": None}
    for fanout in (None, True, False):
        RB.route_fr(tmp_path / "pre.kicad_pcb", tmp_path / "r.kicad_pcb", ctx, 1.0, fanout=fanout)
    RB.route_krt_then_fr_arm(tmp_path / "pre.kicad_pcb", tmp_path / "r.kicad_pcb", ctx, 1.0)
    assert len(got) == 4 and all(o.get("passes") is not None for o in got)


# ------------------------------------------------------ experiment A/B drivers

AB_DRIVERS = (
    "experiments/authoring_ab_1792/harness/route_serial.py",
    "experiments/authoring_ab_1792/harness/oneshot.py",
    "experiments/mechanics_bench_1852/bench.py",
    "experiments/placement_oracle_1883/route_and_grade.py",
    "experiments/bga_baseline_2549/bench.py",
    "experiments/bga_fanout_2551/default_identity.py",
    "experiments/backside_caps_2925/route.py",
    "kicad_mcp/scripts/layout_ruler_guard.py",
)


@pytest.mark.parametrize("rel", AB_DRIVERS)
def test_every_ab_driver_that_routes_through_the_mcp_tool_pins_the_memo(rel):
    """These route via ``tools.routing.autoroute`` with default options (no
    ``passes``), so only the environment can pin the memo — and they compare
    routes (arms, commits, or the same tree twice)."""
    src = (REPO / rel).read_text(encoding="utf-8")
    assert "SILKREIN_FR_PASS_CAPS" in src and '"off"' in src, rel
