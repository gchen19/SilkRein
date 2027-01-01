"""SR-3013 — the fanout stage re-plans the balls KRT's ``bga_fanout`` drops.

On ``bga100_stm32f103`` (LFBGA-100, 0.8 mm, Default via 0.6 / 0.3) KRT
escapes 33 of 35 balls with via-in-pad consent and drops G2 (PA0) and H2
(PA1): the six signal vias G2 G3 H2 H3 J2 J3 form a 3 x 2 block, and KRT's
PA4 escape spends PA0's only exit. SR-2995 laid the block by hand, DRC-clean
(``experiments/bga_layers_2995/hand_escape.py``). The stage now re-plans a
dropped ball itself (:mod:`kicad_mcp.autorouter.fanout_repair`): a via on
the ball, a 45-degree escape on the back layer, and — when that is boxed in —
the neighbours' escapes ripped and the block re-laid, the ball with the
fewest free exits first. What it lays is judged by the stage's own oracle and
kept only when that judge escapes more balls and loses none.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.autorouter import fanout_repair, fanout_stage
from kicad_mcp.cli import find_kicad_cli

from .conftest import requires_krt
from .test_bga_fixtures_2549 import _spec, _stock_libraries
from .test_fanout_stage_2551 import _fake_krt, _has_cli, _seg, _via

FX = "bga100_stm32f103"
BLOCK = {"G2": "PA0", "G3": "PA4", "H2": "PA1", "H3": "PA5", "J2": "PA2", "J3": "PA6"}
pytestmark = pytest.mark.skipif(not _stock_libraries(),
                                reason="KiCad stock symbol / footprint libraries not installed")


@pytest.fixture(scope="module")
def board(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("block_3013")
    res = pb.build_project(_spec(FX), out, project_name=FX, schematic=False,
                           generate_pours=True, pour_power_planes=True, pour_thermal=False)
    assert res["ok"], res.get("error")
    return Path(res["files"]["pcb"])


def _array(r: dict) -> dict:
    (part,) = [p for p in r["parts"] if p["kind"] == "area_array"]
    return part


def _drc_errors(pcb: Path, tmp: Path) -> list[dict]:
    """``kicad-cli pcb drc --severity-error --refill-zones`` on a copy."""
    d = tmp / "drc"
    d.mkdir()
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        src = pcb.with_suffix(ext)
        if src.exists():
            shutil.copy(src, d / src.name)
    rpt = d / "drc.json"
    subprocess.run([find_kicad_cli(), "pcb", "drc", "--severity-error", "--refill-zones",
                    "--format", "json", "-o", str(rpt), str(d / pcb.name)],
                   stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True,
                   timeout=300)
    return json.loads(rpt.read_text())["violations"]


@pytest.mark.skipif(not _has_cli(), reason="kicad-cli not on PATH")
@requires_krt
def test_bga100_fanout_escapes_all_35_balls_drc_clean(board, tmp_path):
    out = tmp_path / "fan" / board.name
    r = fanout_stage.public(fanout_stage.fanout_board(board, out, allow_via_in_pad=True))
    assert r["ok"] is True, r
    part = _array(r)
    rows = {x["pad"]: x for x in part["rows"]}
    dropped = sorted(p for p, x in rows.items() if not x["escaped"])
    # main @ 4a13a160: 33 of 35, G2 (PA0) and H2 (PA1) fanout_tool_dropped
    assert (part["escaped"], part["balls_to_escape"], dropped) == (35, 35, []), \
        part["refused_by_reason"]
    for pad, net in BLOCK.items():
        assert rows[pad]["net"] == net and rows[pad]["method"] == "via_in_pad", rows[pad]
        assert rows[pad]["layers"] == ["B.Cu", "F.Cu"], rows[pad]
    assert part["repair"]["kept"] is True and set(part["repair"]["escaped"]) >= {"G2", "H2"}
    assert r["drc_errors_by_type"] == {}, r["drc_errors_by_type"]
    errors = _drc_errors(out, tmp_path)
    assert errors == [], [(e["type"], e["description"]) for e in errors]


def _plant_nothing(monkeypatch, blocks: str = ""):
    """A stand-in fanout tool that lays ``blocks`` (default none): every other
    via-in-pad signal ball comes back ``fanout_tool_dropped``."""
    fake, real = _fake_krt(blocks), subprocess.run

    def run(cmd, **kw):
        return fake(cmd, **kw) if "--output" in cmd and "--component" in cmd else real(cmd, **kw)
    monkeypatch.setattr(fanout_stage.subprocess, "run", run)
    monkeypatch.setattr(fanout_stage, "_find_krt_dir", lambda: Path("/nonexistent/krt"))
    monkeypatch.setattr(fanout_stage, "_resolve_script", lambda d, n: Path("/nonexistent") / n)
    monkeypatch.setattr(fanout_stage, "_find_krt_python", lambda d: "python-not-run")


@pytest.mark.skipif(not _has_cli(), reason="kicad-cli not available")
def test_planner_escapes_what_the_tool_dropped_and_adds_no_drc_error(board, tmp_path,
                                                                      monkeypatch):
    """Without KRT: the tool lays nothing, so the planner gets every signal
    via-in-pad ball of the field at once (9 on this fixture, the block among
    them) and must lay them all, judged clean by the stage's oracle and by
    KiCad's DRC."""
    _plant_nothing(monkeypatch)
    out = tmp_path / "fan" / board.name
    r = fanout_stage.public(fanout_stage.fanout_board(board, out, allow_via_in_pad=True))
    part = _array(r)
    tried = part["repair"]["tried"]
    assert set(tried) >= set(BLOCK) and part["repair"]["kept"] is True, part["repair"]
    rows = {x["pad"]: x for x in part["rows"]}
    laid = [p for p in tried if rows[p]["escaped"]]
    assert set(laid) == set(part["repair"]["escaped"]) and len(laid) == len(tried), \
        sorted(set(tried) - set(laid))
    assert all(rows[p]["escaped_by"] == "fanout_repair" and rows[p]["method"] == "via_in_pad"
               for p in laid)
    assert r["drc_errors_added_by_type"] == {}, r["drc_errors_added_by_type"]


@pytest.mark.skipif(not _has_cli(), reason="kicad-cli not available")
def test_a_plan_the_oracle_refuses_is_not_kept(board, tmp_path, monkeypatch):
    """The plan is a proposal: a track across another net's land is refused
    by the stage's judge, and the stage keeps the tool's copper as it was."""
    _plant_nothing(monkeypatch)

    def bad(make_planner, dropped, vip, vias_at):
        planner = make_planner(set())
        g2 = next(b for b in dropped if b.num == "G2")
        g3 = next(b for b in planner.arr["balls"] if b.num == "G3")
        part = planner.arr["part"]
        seg = {"net": g2.net, "layer": "F.Cu", "width": 0.2,
               "start": part.to_world(*g2.local_at), "end": part.to_world(*g3.local_at)}
        return {"G2": [seg]}, []
    monkeypatch.setattr(fanout_repair, "repair", bad)
    out = tmp_path / "fan" / board.name
    r = fanout_stage.public(fanout_stage.fanout_board(board, out, allow_via_in_pad=True,
                                                      verify=False))
    part = _array(r)
    assert part["repair"]["kept"] is False and part["repair"]["escaped_by_plan"] == ["G2"]
    assert r["copper"]["vias"] == 0 and r["copper"]["segments"] == 0
    g2 = next(x for x in part["rows"] if x["pad"] == "G2")
    assert g2["escaped"] is False and g2["why"]["reason"] == "fanout_tool_dropped"


@pytest.mark.skipif(not _has_cli(), reason="kicad-cli not available")
def test_a_ball_the_oracle_refused_keeps_its_row(board, tmp_path, monkeypatch):
    """The planner takes only balls the tool dropped. H3 (PA5) gets a dogbone
    via at the report's own site, which does not fit: its row still names
    the oracle's refusal after the plan re-judges the part."""
    from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape
    rows = {r["pad"]: r for r in report_bga_escape(board)["parts"][0]["rows"]}
    h3 = rows["H3"]
    site = tuple(h3["dogbone"]["site"])
    _plant_nothing(monkeypatch, _via("PA5", site, 1) + _seg("PA5", tuple(h3["at"]), site, 2))
    r = fanout_stage.public(fanout_stage.fanout_board(board, tmp_path / "f" / board.name,
                                                      allow_via_in_pad=True, verify=False))
    part = _array(r)
    got = {x["pad"]: x for x in part["rows"]}
    assert part["repair"]["kept"] is True and "H3" not in part["repair"]["tried"]
    assert got["H3"]["escaped"] is False and got["H3"]["why"]["reason"] == "does_not_fit"
    assert part["refused_by_reason"].get("does_not_fit") == 1, part["refused_by_reason"]
    assert part["escaped"] + part["refused"] + part["left_to_router"] == 35


@pytest.mark.skipif(not _has_cli(), reason="kicad-cli not available")
def test_no_consent_no_plan(board, tmp_path, monkeypatch):
    """Without via-in-pad consent the planner never runs (it only lays vias
    on balls), so the stage's output is the tool's alone."""
    _plant_nothing(monkeypatch)
    called = []
    monkeypatch.setattr(fanout_repair, "repair", lambda *a, **k: called.append(a) or ({}, []))
    r = fanout_stage.public(fanout_stage.fanout_board(board, tmp_path / "f" / board.name,
                                                      verify=False))
    assert called == [] and "repair" not in _array(r)
