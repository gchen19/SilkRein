"""SR-3033: the fanout lays no escape copper on a layer the board declares ``power``.

The routers keep track copper off an inner layer the board's layer table types
``power`` (SR-1824, ``plane_layers``). The fanout stage took its forbidden layers
from the report's POURED layers only, so on ``bga216_stm32f429_sdram`` with
In3 / In4 retyped ``power`` KRT laid 131 + 73 locked escape segments on them.
Found by SR-3014, whose commit 40251998 the fix and the unit test come from.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.autorouter import fanout_repair, fanout_stage
from kicad_mcp.autorouter.plane_layers import segments_by_layer

from .conftest import requires_krt
from .test_bga_fixtures_2549 import _spec, _stock_libraries
from .test_fanout_stage_2551 import _fake_krt, _has_cli

FX = "bga216_stm32f429_sdram"
_LAYERS = """(kicad_pcb
\t(layers
\t\t(0 "F.Cu" {outer})
\t\t(4 "In1.Cu" signal)
\t\t(6 "In2.Cu" signal)
\t\t(8 "In3.Cu" {t3})
\t\t(10 "In4.Cu" {t4})
\t\t(2 "B.Cu" signal)
\t\t(25 "Edge.Cuts" user)
\t)
)
"""
_needs_libs = pytest.mark.skipif(not _stock_libraries(),
                                 reason="KiCad stock symbol / footprint libraries not installed")


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("declared_power_3033")
    res = pb.build_project(_spec(FX), out, project_name=FX, schematic=False,
                           generate_pours=True, pour_power_planes=True, pour_thermal=False)
    assert res["ok"], res.get("error")
    return Path(res["files"]["pcb"])


@pytest.fixture
def declared(built) -> Path:
    """The built board with In3 / In4, which nothing pours, typed ``power``."""
    text = built.read_text()
    for ly in ("In3.Cu", "In4.Cu"):
        text, n = re.subn(rf'(\(\d+ "{re.escape(ly)}" )signal\)', r"\1power)", text)
        assert n == 1, ly
    pcb = built.with_name("declared.kicad_pcb")
    pcb.write_text(text)
    fanout_stage.stage_design_rules(pcb, rules_from=built, exts=(".kicad_pro", ".kicad_dru"))
    return pcb


def _array(r: dict) -> dict:
    (part,) = [p for p in r["parts"] if p["kind"] == "area_array"]
    return part


def test_the_forbidden_layers_are_the_poured_and_the_declared_power_ones(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"

    def layers(poured, outer="signal", t3="signal", t4="signal"):
        pcb.write_text(_LAYERS.format(outer=outer, t3=t3, t4=t4))
        return fanout_stage._no_escape_layers(pcb, {"board": {"plane_layers": poured}})

    assert layers(["In1.Cu", "In2.Cu"], t3="power") == ["In1.Cu", "In2.Cu", "In3.Cu"]
    # a board that declares none gets the report's own list
    assert layers(["In1.Cu", "In2.Cu"]) == ["In1.Cu", "In2.Cu"]
    # a poured layer that is also declared power is listed once
    assert layers(["In1.Cu", "In3.Cu"], t3="power", t4="power") == ["In1.Cu", "In3.Cu", "In4.Cu"]
    # nothing poured
    assert layers([], t4="power") == ["In4.Cu"]
    # the routers' rule: an outer layer is never a plane layer
    assert layers([], outer="power") == []


@_needs_libs
def test_the_tool_and_the_planner_are_both_kept_off_a_declared_power_layer(
        declared, tmp_path, monkeypatch):
    """Without KRT: the cost each layer is passed to ``bga_fanout`` with, and
    the layers ``fanout_repair``'s planner may lay an escape on."""
    cmds: list[list[str]] = []
    planned: list[list[str]] = []
    fake, real = _fake_krt(""), subprocess.run

    def run(cmd, **kw):
        if "--output" in cmd and "--component" in cmd:
            cmds.append(list(cmd))
            return fake(cmd, **kw)
        return real(cmd, **kw)

    def repair(make_planner, dropped, vip, vias_at):
        planned.append(make_planner(set()).layers)
        return {}, []

    monkeypatch.setattr(fanout_stage.subprocess, "run", run)
    monkeypatch.setattr(fanout_stage, "_find_krt_dir", lambda: Path("/nonexistent/krt"))
    monkeypatch.setattr(fanout_stage, "_resolve_script", lambda d, n: Path("/nonexistent") / n)
    monkeypatch.setattr(fanout_stage, "_find_krt_python", lambda d: "python-not-run")
    monkeypatch.setattr(fanout_repair, "repair", repair)

    r = fanout_stage.fanout_board(declared, tmp_path / "fan" / declared.name,
                                  allow_via_in_pad=True, verify=False)
    (cmd,) = cmds
    i, j = cmd.index("--layers"), cmd.index("--layer-costs")
    cost = dict(zip(cmd[i + 1:j], cmd[j + 1:j + 7], strict=True))
    assert cost == {"F.Cu": "1.0", "In1.Cu": "-1", "In2.Cu": "-1", "In3.Cu": "-1",
                    "In4.Cu": "-1", "B.Cu": "1.0"}
    assert planned == [["B.Cu"]]
    part = _array(r)
    assert part["no_escape_layers"] == ["In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu"]
    # the plane plan stays the poured layers: a declared one has no zone to drop to
    assert {ly for lys in part["plane_net_layers"].values() for ly in lys} == {"In1.Cu", "In2.Cu"}


@_needs_libs
@pytest.mark.skipif(not _has_cli(), reason="kicad-cli not on PATH")
@requires_krt
def test_live_bga216_fanout_keeps_off_the_declared_power_layers(declared, tmp_path):
    out = tmp_path / "fan" / declared.name
    r = fanout_stage.fanout_board(declared, out, allow_via_in_pad=True, timeout_s=600,
                                  verify=False)
    part = _array(r)
    assert part["ok"], part.get("reason")
    assert set(segments_by_layer(out)) == {"F.Cu", "B.Cu"}, segments_by_layer(out)
    assert part["escaped"] >= 97          # of 100; 100 with In3 / In4 open to escapes
