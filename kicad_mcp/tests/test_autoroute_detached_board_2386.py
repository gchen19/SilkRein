"""SR-2386 — ``autoroute`` refuses a board with no project beside it.

The router hands ``rules_from=pcb_in`` to every DRC / refill it runs. When the
input is itself detached (a renamed copy, ``in.kicad_pcb``, no ``in.kicad_pro``)
that ``rules_from`` supplies nothing, and :func:`kicad_mcp.drc._no_rules` treats a
non-``None`` ``rules_from`` as an opt-in to built-in rules: it WARNS and grades.
Round 7 of SR-1792 shipped two boards routed and graded that way (one at 856 DRC
violations against its own project's netclasses). The MCP tool now refuses before
anything is routed or written, unless ``rules_from=`` names the project or
``allow_builtin_rules=True``.

Default suite: the refusals never reach a router, and the "rules_from routes"
case stubs the Freerouting arm. The one real route (netclass width honoured on a
renamed copy) is ``@freerouting``.
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
import warnings
from pathlib import Path

import pytest

from kicad_mcp.drc import (
    BuiltinDesignRulesWarning,
    DetachedBoardError,
    require_design_rules,
)
from kicad_mcp.tools import routing as routing_tools

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/phase_4a/voltage_divider.kicad_pcb"
SCRIPT = (Path(__file__).resolve().parents[2]
          / "experiments/authoring_ab_1792/harness/route_serial.py")
KICAD5_HEAD = "(kicad_pcb (version 20171130) (host pcbnew 5.1.9)\n)\n"


@pytest.fixture
def home(tmp_path):
    """The project as ``build_project`` leaves it: board + same-stem sidecars."""
    d = tmp_path / "home"
    d.mkdir()
    pcb = d / "vd.kicad_pcb"
    shutil.copy(EXAMPLE, pcb)
    pcb.with_suffix(".kicad_pro").write_text('{"board": {}}\n')
    pcb.with_suffix(".kicad_dru").write_text("(version 1)\n")
    return pcb


@pytest.fixture
def copy(tmp_path, home):
    """The round-7 move: the board copied and renamed, its sidecars left behind."""
    d = tmp_path / "work"
    d.mkdir()
    dst = d / "in.kicad_pcb"
    shutil.copy(home, dst)
    return dst


@pytest.fixture
def no_router(monkeypatch):
    """Any route attempt fails the test: a refusal must come before routing."""
    def boom(*a, **k):
        pytest.fail("autoroute reached a router on a board it should have refused")
    monkeypatch.setattr(routing_tools, "_autoroute", boom)
    monkeypatch.setattr(routing_tools, "FreeroutingJarBackend", boom)
    import kicad_mcp.autorouter.engines as engines
    monkeypatch.setattr(engines, "route_with_engine", boom)


# --- the helper --------------------------------------------------------------


def test_a_detached_board_with_no_origin_is_refused(copy):
    with pytest.raises(DetachedBoardError) as exc:
        require_design_rules(copy)
    msg = str(exc.value)
    assert "in.kicad_pro" in msg and "SR-1202" not in msg
    assert "rules_from" in msg and "allow_builtin_rules" in msg


def test_a_rules_from_that_supplies_no_project_is_refused_too(copy):
    """THE DEFECT: ``rules_from=pcb_in`` on a detached input. ``run_drc`` warns
    here (the board is no more detached than its origin); a router must not."""
    with pytest.raises(DetachedBoardError) as exc:
        require_design_rules(copy, rules_from=copy)
    assert f"none at {copy}" in str(exc.value)


def test_a_refusal_leaves_no_staged_sidecar_behind(copy, tmp_path):
    """An origin with only a .kicad_dru still leaves the board under built-ins;
    the lone .kicad_dru it staged is taken away again."""
    origin = tmp_path / "half" / "in.kicad_pcb"
    origin.parent.mkdir()
    shutil.copy(copy, origin)
    origin.with_suffix(".kicad_dru").write_text("(version 1)\n")
    with pytest.raises(DetachedBoardError):
        require_design_rules(copy, rules_from=origin)
    assert not copy.with_suffix(".kicad_dru").exists()


def test_rules_from_the_origin_stages_its_sidecars_and_leaves_them(copy, home):
    staged = require_design_rules(copy, rules_from=home)
    assert sorted(p.suffix for p in staged) == [".kicad_dru", ".kicad_pro"]
    assert copy.with_suffix(".kicad_pro").read_text() == home.with_suffix(".kicad_pro").read_text()
    # durable: the routed board downstream must still be a project
    assert copy.with_suffix(".kicad_pro").is_file()
    # a board already at home stages nothing and passes
    assert require_design_rules(home) == []


def test_allow_builtin_rules_warns_instead(copy):
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        assert require_design_rules(copy, allow_builtin_rules=True) == []
    assert any(issubclass(w.category, BuiltinDesignRulesWarning) for w in seen)


def test_a_kicad5_board_carries_its_rules_and_passes(tmp_path):
    """SR-2296: a pre-KiCad-6 board's rules are in the file — no refusal."""
    pcb = tmp_path / "old.kicad_pcb"
    pcb.write_text(KICAD5_HEAD)
    assert require_design_rules(pcb) == []


# --- the MCP tool ------------------------------------------------------------


@pytest.mark.parametrize("engine", ["freerouting", "krt", "best", "krt_then_fr"])
def test_the_tool_refuses_a_detached_board_before_routing(copy, no_router, engine):
    r = routing_tools.autoroute(str(copy), engine=engine)
    assert r["ok"] is False and r["drc_clean"] is False
    assert r["stage"] == "design_rules" and r["error"] == "detached_board"
    assert "allow_builtin_rules" in r["reason"] and "rules_from" in r["reason"]
    assert not copy.with_name("in.routed.kicad_pcb").exists(), "nothing may be written"


def test_the_tool_refuses_rules_from_the_detached_board_itself(copy, no_router):
    r = routing_tools.autoroute(str(copy), rules_from=str(copy))
    assert r["error"] == "detached_board"


def test_the_tool_routes_a_copy_given_rules_from_the_origin(copy, home, monkeypatch):
    """The fix path: the origin's sidecars land beside the copy BEFORE the
    router reads it, so the DSN, refill and verdict all see the project."""
    seen = {}

    def fake_route(pcb_in, backend, **kw):
        seen["pro_beside_input"] = Path(pcb_in).with_suffix(".kicad_pro").is_file()
        return {"ok": True, "pcb_out": kw.get("out_pcb")}

    monkeypatch.setattr(routing_tools, "_autoroute", fake_route)
    r = routing_tools.autoroute(str(copy), rules_from=str(home), cooperative=False)
    assert seen == {"pro_beside_input": True}
    assert r["ok"] is True
    assert sorted(Path(p).name for p in r["design_rules_staged"]) == [
        "in.kicad_dru", "in.kicad_pro"]


def test_route_serial_records_the_refusal(copy, no_router, monkeypatch, tmp_path, capsys):
    """The harness every SR-1792 arm routes through: a renamed copy is refused and
    the refusal is what lands in ``<out>.route.json``."""
    pytest.importorskip("fcntl")
    monkeypatch.setattr(sys, "argv", ["route_serial.py"])
    spec = importlib.util.spec_from_file_location("route_serial_2386", SCRIPT)
    rs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rs)
    monkeypatch.setattr(rs, "foreign_fr", list)
    monkeypatch.setattr(rs, "LOCK", str(tmp_path / "lock" / "fr.lock"))
    dst = tmp_path / "out" / "routed.kicad_pcb"
    dst.parent.mkdir()
    rs.main(["route_serial.py", str(copy), str(dst), "freerouting"])
    rec = json.loads(Path(str(dst) + ".route.json").read_text())
    assert rec["ok"] is False and rec["error"] == "detached_board"
    assert "REFUSED" in capsys.readouterr().err


def test_route_serial_passes_rules_from_through():
    spec = importlib.util.spec_from_file_location("route_serial_2386b", SCRIPT)
    pytest.importorskip("fcntl")
    rs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rs)
    *_, rules = rs._args(["x", "a.kicad_pcb", "b.kicad_pcb", "--rules-from", "/p/home.kicad_pcb"])
    assert rules == {"rules_from": "/p/home.kicad_pcb", "allow_builtin_rules": False}
    *_, rules = rs._args(["x", "a.kicad_pcb", "b.kicad_pcb", "best", "--allow-builtin-rules"])
    assert rules == {"rules_from": None, "allow_builtin_rules": True}


# --- the real route ----------------------------------------------------------

_SEG_WIDTH = re.compile(r"\(segment\b.*?\(width ([0-9.]+)\)", re.DOTALL)


@pytest.mark.freerouting
def test_a_renamed_copy_routes_under_the_projects_netclasses(tmp_path):
    """End to end: the project's default netclass is 0.40 mm (KiCad's built-in
    is 0.2). The renamed copy is refused bare, and given ``rules_from`` routes
    with every track at the project's width."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.autorouter import FreeroutingJarBackend
    ok, why = FreeroutingJarBackend().available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {why}")
    home_dir = tmp_path / "home"
    build_project(
        {"parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "pcb_at_mm": [100, 50]},
            {"ref": "R2", "value": "10k", "footprint": "0603", "pcb_at_mm": [110, 56]},
        ], "nets": [
            {"name": "VIN", "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["R2", "2"]]},
        ]},
        home_dir, project_name="d", schematic=False,
    )
    home = home_dir / "d.kicad_pcb"
    pro_path = home.with_suffix(".kicad_pro")
    pro = json.loads(pro_path.read_text())
    # a board-less spec emits no net_settings at all: give it a Default class
    ns = pro.setdefault("net_settings", {"meta": {"version": 4}})
    classes = ns.setdefault("classes", [])
    if not classes:
        classes.append({"name": "Default", "clearance": 0.2, "via_diameter": 0.8,
                        "via_drill": 0.4, "priority": 2147483647})
    for cls in classes:
        cls["track_width"] = 0.4
    pro_path.write_text(json.dumps(pro, indent=2))

    work = tmp_path / "work"
    work.mkdir()
    copy = work / "in.kicad_pcb"
    shutil.copy(home, copy)
    refused = routing_tools.autoroute(str(copy), cooperative=False)
    assert refused["error"] == "detached_board"

    r = routing_tools.autoroute(str(copy), rules_from=str(home), cooperative=False,
                                timeout_s=300)
    assert r["ok"] is True, r.get("reason")
    widths = [float(w) for w in _SEG_WIDTH.findall(Path(r["pcb_out"]).read_text())]
    assert widths, "nothing was routed — the width check is vacuous"
    assert min(widths) >= 0.4 - 1e-6, f"tracks below the project's 0.4 mm: {sorted(set(widths))}"
