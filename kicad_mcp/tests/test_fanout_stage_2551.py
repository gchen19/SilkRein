"""SR-2551 — the fanout stage: opt-in, judged by ``report_bga_escape``, via-in-pad by consent.

What is held here:

* **default off** — ``autoroute`` without ``fanout=`` never reaches the stage
  and hands the router the same arguments and writes the same bytes;
* **the oracle** — ``via_site_checker`` gives the verdict the report's own rows
  give (every row of fixture a, both sites); a via or a track the fanout tool
  places and the arithmetic refuses is not stamped, the escape hanging off it
  goes with it, and the ball's row names the binding rule and where;
* **consent** — no via lands on a ball without ``allow_via_in_pad=True``, nor
  when the fab profile rules it out;
* **the route wrapper** — the router gets a fanned COPY with locked copper, the
  routed board ships unlocked, the caller's board is never written;
* live (KRT + kicad-cli present): the real ``bga_fanout`` run on fixture a adds
  no DRC error with or without consent.

The routed A/B is a bench record
(``design/router_bench/2026-11-10-2551-bga-fanout.md``), not a test.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape, via_site_checker
from kicad_mcp.autorouter import fanout_repair, fanout_stage
from kicad_mcp.autorouter.fanout_prepass import FanoutCopper, stamp_fanout
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
from kicad_mcp.cli import find_kicad_cli
from kicad_mcp.tools import routing as routing_tools

from .test_autoroute_stages_1840 import StubBackend
from .test_autoroute_stages_1840 import board as board  # the fixture
from .test_bga_fixtures_2549 import _spec, _stock_libraries

FX = "bga100_stm32f103"
_needs_libs = pytest.mark.skipif(not _stock_libraries(),
                                 reason="KiCad stock symbol / footprint libraries not installed")


def _has_cli() -> bool:
    try:
        find_kicad_cli()
    except FileNotFoundError:
        return False
    return True


@pytest.fixture(scope="module")
def bga_board(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("fanout_2551")
    res = pb.build_project(_spec(FX), out, project_name=FX, schematic=False,
                           generate_pours=True, pour_power_planes=True, pour_thermal=False)
    assert res["ok"], res.get("error")
    return Path(res["files"]["pcb"])


def _rows(pcb: Path) -> dict[str, dict]:
    rep = report_bga_escape(pcb, fab_profile="jlcpcb_4layer")
    return {r["pad"]: r for r in rep["parts"][0]["rows"]}


def _rule(binding: dict) -> dict:
    """A binding without ``against``: two lands the same distance away tie."""
    return {k: v for k, v in binding.items() if k != "against"}


# --- default off ---------------------------------------------------------------

def test_default_autoroute_never_reaches_the_fanout_stage(board, monkeypatch):
    """No ``fanout=``: the stage is not called, the router gets the same
    arguments, and the routed board is the same bytes as with the explicit
    ``fanout=None`` — whatever ``fanout_options`` says."""
    monkeypatch.setattr(routing_tools, "FreeroutingJarBackend", StubBackend)
    board.with_suffix(".kicad_pro").write_text("{}\n")

    def boom(*a, **k):
        pytest.fail("the fanout stage ran on a call that did not ask for it")

    monkeypatch.setattr(fanout_stage, "route_fanned", boom)
    monkeypatch.setattr(fanout_stage, "fanout_board", boom)
    seen = []
    real = routing_tools._autoroute

    def spy(pcb_in, backend, **kw):
        seen.append((str(pcb_in), sorted(kw.items(), key=lambda i: i[0])))
        return real(pcb_in, backend, **kw)

    monkeypatch.setattr(routing_tools, "_autoroute", spy)
    out = []
    for kw in ({}, {"fanout": None}, {"fanout": None, "fanout_options": {"allow_via_in_pad": True}},
               {"fanout": ""}):
        r = routing_tools.autoroute(str(board), cooperative=False, **kw)
        assert r["ok"] is True and "fanout" not in r
        out.append(Path(r["pcb_out"]).read_bytes())
    assert len(set(out)) == 1
    assert len(seen) == 4 and all(s == seen[0] for s in seen)
    assert seen[0][0] == str(board)                   # the caller's board, not a copy


def test_a_bad_fanout_value_is_a_refusal_not_a_route(board, monkeypatch):
    monkeypatch.setattr(routing_tools, "FreeroutingJarBackend", StubBackend)
    board.with_suffix(".kicad_pro").write_text("{}\n")
    r = routing_tools.autoroute(str(board), fanout="dogbones")
    assert r["ok"] is False and r["stage"] == "fanout_options" and r["drc_clean"] is False
    r = routing_tools.autoroute(str(board), fanout="bga", fanout_options={"via_in_pad": True})
    assert r["ok"] is False and "via_in_pad" in r["reason"]
    assert not board.with_name("vd.routed.kicad_pcb").exists()


# --- the oracle ----------------------------------------------------------------

@_needs_libs
def test_the_site_checker_gives_the_reports_own_verdicts(bga_board):
    check, arrays = via_site_checker(bga_board)
    assert list(arrays) == ["U1"]
    rows = _rows(bga_board)
    assert len(rows) == 35
    for pad, r in rows.items():
        via, drill = {"HighCurrent_Power": (0.8, 0.4), "DiffPair_USB": (0.56, 0.3)}.get(
            r["net_class"], (0.6, 0.3))
        on = check("U1", r["net"], *r["at"], via, drill)
        assert on["in_pad"] is True and on["pad"] == pad
        assert on["margin_mm"] == r["via_in_pad"]["margin_mm"], pad
        assert _rule(on["binding"]) == _rule(r["via_in_pad"]["binding"]), pad
        gap = check("U1", r["net"], *r["dogbone"]["site"], via, drill)
        assert gap["in_pad"] is False
        assert gap["margin_mm"] == r["dogbone"]["margin_mm"], pad
        assert _rule(gap["binding"]) == _rule(r["dogbone"]["binding"]), pad
    # a via on a ball of ANOTHER net is a short, whatever its size
    a2, c1 = rows["A2"], rows["C1"]
    short = check("U1", a2["net"], *c1["at"], 0.3, 0.15)
    assert short["fits"] is False and short["binding"]["rule"] == "shorting_items"


def _fake_krt(extra_blocks: str):
    """``subprocess.run`` stand-in: the 'fanout tool' writes its input board
    plus ``extra_blocks`` to ``--output``."""
    def run(cmd, **kw):
        src, out = Path(cmd[2]), Path(cmd[cmd.index("--output") + 1])
        text = src.read_text()
        idx = text.rstrip().rfind(")")
        out.write_text(text[:idx] + extra_blocks + "\n" + text[idx:])
        run.cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout='JSON_SUMMARY: {"requested": 3, '
                                           '"escaped": 3, "failed": 0}\n', stderr="")
    run.cmds = []
    return run


def _no_repair(monkeypatch) -> None:
    """SR-3013: the stage re-plans balls the tool dropped. A stand-in tool that
    lays a few escapes drops nearly every other ball, so the tests that pin
    how the stage judges the TOOL's copper turn the planner off."""
    monkeypatch.setattr(fanout_repair, "repair", lambda *a, **k: ({}, []))


def _via(net, at, uid, size=0.6, drill=0.3):
    return (f'\t(via\n\t\t(at {at[0]} {at[1]})\n\t\t(size {size})\n\t\t(drill {drill})\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n\t\t(net "{net}")\n'
            f'\t\t(uuid "00000000-0000-4000-8000-{uid:012d}")\n\t)\n')


def _seg(net, a, b, uid, layer="F.Cu", width=0.2):
    return (f'\t(segment\n\t\t(start {a[0]} {a[1]})\n\t\t(end {b[0]} {b[1]})\n'
            f'\t\t(width {width})\n\t\t(layer "{layer}")\n\t\t(net "{net}")\n'
            f'\t\t(uuid "00000000-0000-4000-8000-{uid:012d}")\n\t)\n')


@pytest.fixture
def planted(bga_board, monkeypatch):
    """A fanout tool that places four escapes on fixture a:

    * G3 (PA4, ring 2): a via on the ball and a B.Cu stub — legal, needs consent;
    * H3 (PA5, ring 2): a dogbone via at the report's own best site — does not
      fit (0.0157 mm of copper against 0.15);
    * G2 (PA0, ring 1): an F.Cu track out between F1 and G1 — 0.05 mm from a land;
    * K2 (PA3, ring 0): an F.Cu stub straight out of the field — legal.
    """
    rows = _rows(bga_board)
    g3, h3, g2, k2 = (rows[p] for p in ("G3", "H3", "G2", "K2"))
    x, y = g3["at"]
    blocks = _via("PA4", (x, y), 1) + _seg("PA4", (x, y), (x, y + 0.4), 2, layer="B.Cu")
    sx, sy = h3["dogbone"]["site"]
    blocks += _via("PA5", (sx, sy), 3) + _seg("PA5", tuple(h3["at"]), (sx, sy), 4)
    gx, gy = g2["at"]
    blocks += (_seg("PA0", (gx, gy), (gx - 0.4, gy - 0.4), 5)
               + _seg("PA0", (gx - 0.4, gy - 0.4), (gx - 1.7, gy - 0.4), 6))
    kx, ky = k2["at"]
    blocks += _seg("PA3", (kx, ky), (kx, ky + 1.2), 7)
    fake = _fake_krt(blocks)
    _no_repair(monkeypatch)
    monkeypatch.setattr(fanout_stage.subprocess, "run", fake)
    monkeypatch.setattr(fanout_stage, "_find_krt_dir", lambda: Path("/nonexistent/krt"))
    monkeypatch.setattr(fanout_stage, "_resolve_script", lambda d, n: Path("/nonexistent") / n)
    monkeypatch.setattr(fanout_stage, "_find_krt_python", lambda d: "python-not-run")
    return fake


def _by_pad(result):
    (part,) = [p for p in result["parts"] if p["kind"] == "area_array"]
    return part, {r["pad"]: r for r in part["rows"]}


@_needs_libs
def test_without_consent_no_via_lands_on_a_ball(bga_board, planted, tmp_path):
    before = bga_board.read_bytes()
    out = tmp_path / "noconsent" / bga_board.name
    r = fanout_stage.public(fanout_stage.fanout_board(bga_board, out, verify=False))
    assert r["ok"] is True and bga_board.read_bytes() == before
    cmd = planted.cmds[0]
    assert cmd[cmd.index("--same-net-pad-clearance") + 1] == "0.15"   # KRT told: no via in pad
    assert cmd[cmd.index("--via-size") + 1] == "0.6" and cmd[cmd.index("--escalation") + 1] == "off"
    assert cmd[cmd.index("--layer-costs") + 1:][:4] == ["1.0", "-1", "-1", "1.0"]
    plan = cmd[cmd.index("--plane-net-layers") + 1:][:2]
    assert sorted(plan) == ["+3V3:In2.Cu", "GND:In1.Cu"]              # by pour, not by name
    part, rows = _by_pad(r)
    assert r["copper"] == {"vias": 0, "segments": 1, "locked": True, "track_mm": 1.2}
    assert r["via_in_pad"]["stamped"] == 0 and r["via_in_pad"]["consented"] is False
    g3 = rows["G3"]
    assert (g3["escaped"], g3["refused"]) == (False, True)
    assert g3["why"]["reason"] == "via_in_pad_not_consented" and g3["why"]["via_at"] == g3["at"]
    k2 = rows["K2"]
    assert (k2["escaped"], k2["method"], k2["layers"], k2["via"]) == (True, "top_layer",
                                                                     ["F.Cu"], None)
    # the stamped file: one locked track, no via
    text = out.read_text()
    assert text.count("(locked yes)") == 1 and "(via" not in text[len(before.decode()) - 2:]
    assert any("can only be escaped by a via in the pad" in w for w in r["warnings"])
    # every ball that must escape has an escape, a named refusal, or is the router's
    for row in part["rows"]:
        assert row["at"] and (row["escaped"] or row["why"]["reason"]), row
    assert part["escaped"] + part["refused"] + part["left_to_router"] == 35


@_needs_libs
def test_what_the_arithmetic_refuses_is_not_stamped_and_the_row_says_why(
        bga_board, planted, tmp_path):
    out = tmp_path / "consent" / bga_board.name
    r = fanout_stage.public(fanout_stage.fanout_board(
        bga_board, out, allow_via_in_pad=True, fab_profile="jlcpcb_4layer", verify=False))
    cmd = planted.cmds[0]
    assert cmd[cmd.index("--same-net-pad-clearance") + 1] == "-1"
    part, rows = _by_pad(r)
    g3, h3, g2 = rows["G3"], rows["H3"], rows["G2"]
    assert (g3["escaped"], g3["method"], g3["via"], g3["layers"]) == (
        True, "via_in_pad", g3["at"], ["B.Cu", "F.Cu"])
    assert g3["via_on_pad"] == "G3" and g3["planned"] == "via_in_pad"
    # the dogbone: KiCad measures 0.0157 mm there (the SR-2549 coupon); not stamped
    assert (h3["escaped"], h3["refused"]) == (False, True)
    assert h3["why"]["reason"] == "does_not_fit"
    assert h3["why"]["binding"]["rule"] == "clearance"
    assert h3["why"]["binding"]["actual_mm"] == pytest.approx(0.0157, abs=1e-4)
    assert h3["why"]["via_at"] == _rows(bga_board)["H3"]["dogbone"]["site"]
    # the track between two balls: 0.3 mm gap, 0.2 mm track
    assert g2["refused"] is True and g2["why"]["binding"] == {
        "rule": "clearance", "need_mm": 0.15, "actual_mm": 0.05, "against": "F1"}
    assert g2["why"]["track_layer"] == "F.Cu"
    assert part["vias_placed_by_tool"] == 2 and part["vias_refused_by_oracle"] == 1
    assert part["tracks_refused_by_oracle"] == 1
    assert part["refused_by_reason"]["does_not_fit"] == 2
    assert r["copper"]["vias"] == 1 and r["copper"]["segments"] == 2
    assert r["via_in_pad"] == {**r["via_in_pad"], "consented": True, "stamped": 1,
                               "fab_profile": "jlcpcb_4layer"}
    assert r["via_in_pad"]["cost"]["extra_process"].startswith("filled and capped")
    assert any("via-in-pad via(s) stamped at the caller's consent" in w for w in r["warnings"])
    text = out.read_text()
    assert text.count("(locked yes)") == 3
    sx, sy = h3["why"]["via_at"]
    assert f"(at {sx:.6f} {sy:.6f})" not in text       # the refused dogbone via is not there
    assert out.with_suffix(".kicad_pro").read_bytes() == bga_board.with_suffix(
        ".kicad_pro").read_bytes()


@_needs_libs
def test_a_fab_that_rules_via_in_pad_out_overrides_consent(bga_board, planted, tmp_path,
                                                           monkeypatch):
    import dataclasses

    from kicad_mcp.authoring import board_spec_fabs
    monkeypatch.setitem(board_spec_fabs.FAB_PROFILES, "no_vip_2551", dataclasses.replace(
        board_spec_fabs.FAB_PROFILES["jlcpcb_4layer"], supports_via_in_pad=False))
    r = fanout_stage.public(fanout_stage.fanout_board(
        bga_board, tmp_path / "x" / bga_board.name, allow_via_in_pad=True,
        fab_profile="no_vip_2551", verify=False))
    _part, rows = _by_pad(r)
    assert rows["G3"]["why"] == {"reason": "via_in_pad_not_supported_by_fab",
                                 "fab_profile": "no_vip_2551", "via_at": rows["G3"]["at"]}
    assert r["via_in_pad"]["stamped"] == 0
    cmd = planted.cmds[0]
    assert cmd[cmd.index("--same-net-pad-clearance") + 1] == "0.15"


@_needs_libs
def test_perimeter_mode_goes_to_the_dogbone_prepass_and_skips_area_arrays(
        bga_board, tmp_path, monkeypatch):
    from kicad_mcp.autorouter.fanout_prepass import FanoutResult
    calls = []

    def fake(pcb, *, components=None, exclude_nets=(), timeout_s=0.0):
        calls.append((components, exclude_nets))
        if components is None:                 # auto-detect also names the BGA
            return FanoutResult(ok=True, components=["J1", "U1"])
        cu = FanoutCopper(vias=[{"net": "CC1", "at": (10.0, 10.0), "size": 0.6, "drill": 0.3,
                                 "layers": ("F.Cu", "B.Cu")}])
        return FanoutResult(ok=True, components=list(components), copper=cu, n_dogbones=1)

    monkeypatch.setattr(fanout_stage, "generate_fanout", fake)
    r = fanout_stage.public(fanout_stage.fanout_board(
        bga_board, tmp_path / "p" / bga_board.name, mode="perimeter", verify=False))
    assert [c[0] for c in calls] == [None, ["J1"]]            # the BGA is not the pre-pass's
    assert calls[0][1] == ("+3V3", "GND")                     # the poured nets, not a name list
    (part,) = r["parts"]
    assert (part["kind"], part["components"], part["n_dogbones"]) == ("perimeter", ["J1"], 1)
    assert r["copper"]["vias"] == 1


def test_a_board_with_no_area_array_fans_nothing(board, tmp_path):
    out = tmp_path / "o" / board.name
    r = fanout_stage.public(fanout_stage.fanout_board(board, out, verify=False))
    assert r["ok"] is True and r["area_arrays"] == [] and r["parts"] == []
    assert r["copper"]["vias"] == r["copper"]["segments"] == 0
    assert out.read_bytes() == board.read_bytes()
    assert any("no area-array part" in w for w in r["warnings"])
    bad = fanout_stage.fanout_board(board, out, mode="everything")
    assert bad["ok"] is False and bad["stage"] == "options"
    assert fanout_stage.fanout_board(board, board)["ok"] is False      # never the input


# --- the route wrapper -----------------------------------------------------------

@_needs_libs
def test_route_fanned_hands_the_router_a_locked_copy_and_ships_it_unlocked(
        bga_board, planted, tmp_path):
    before = bga_board.read_bytes()
    seen = {}

    def route(pcb_in, out_pcb):
        seen["in"] = Path(pcb_in)
        seen["locked"] = Path(pcb_in).read_text().count("(locked yes)")
        seen["pro"] = Path(pcb_in).with_suffix(".kicad_pro").exists()
        Path(out_pcb).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(pcb_in, out_pcb)
        return {"ok": True, "pcb_out": out_pcb, "pcb_in": pcb_in, "warnings": ["w0"]}

    target = tmp_path / "routed" / "out.kicad_pcb"
    r = fanout_stage.route_fanned(
        route, bga_board, target, fanout="bga", verify=False, fr_version="2.5.0",
        fanout_options={"allow_via_in_pad": True, "fab_profile": "jlcpcb_4layer"})
    assert r["ok"] is True and r["pcb_in"] == str(bga_board.resolve())
    assert seen["in"] != bga_board and seen["in"].name == bga_board.name and seen["pro"]
    assert seen["locked"] == 3 and not seen["in"].exists()             # a temp copy, gone
    assert bga_board.read_bytes() == before
    fo = r["fanout"]
    assert (fo["copper_stamped"], fo["copper_survived"], fo["unlocked"]) == (3, 3, 3)
    assert "(locked yes)" not in target.read_text()
    assert fo["routed_board"] == "fanned copy" and not any(k.startswith("_") for k in fo)
    assert r["warnings"][0] == "w0" and len(r["warnings"]) > 1
    assert r["drc_clean"] is None                                       # verify=False
    json.dumps(r)                                                       # the tool can return it


@_needs_libs
def test_route_fanned_refuses_a_jar_that_recurses_on_locked_copper(bga_board, tmp_path):
    def route(*a):
        pytest.fail("routed on a jar that cannot take locked copper")

    r = fanout_stage.route_fanned(route, bga_board, tmp_path / "o.kicad_pcb", fanout="bga",
                                  engine="freerouting", fr_version="2.2.4")
    assert r["ok"] is False and r["stage"] == "fr_unfit_for_locked_copper"
    assert "2.3.0" in r["reason"] and r["drc_clean"] is False


def test_a_fanout_that_stamps_nothing_routes_the_callers_board(board, tmp_path):
    seen = []

    def route(pcb_in, out_pcb):
        seen.append(pcb_in)
        return {"ok": True, "pcb_out": out_pcb}

    r = fanout_stage.route_fanned(route, board, tmp_path / "o.kicad_pcb", fanout="bga",
                                  verify=False, engine="krt")
    assert seen == [str(board.resolve())]
    assert r["fanout"]["routed_board"].startswith("input")
    assert any("fanout stamped no copper" in w for w in r["warnings"])


def test_stamped_fanout_copper_is_locked_where_the_routers_read_it():
    """KRT's copper regex wants ``(locked yes)`` between the layer and the net."""
    text = '(kicad_pcb\n\t(net 1 "A")\n)\n'
    out = stamp_fanout(text, FanoutCopper(
        segments=[{"net": "A", "layer": "B.Cu", "width": 0.2, "start": (1, 1), "end": (2, 1)}],
        vias=[{"net": "A", "at": (1, 1), "size": 0.6, "drill": 0.3, "layers": ("F.Cu", "B.Cu")}]))
    assert len(re.findall(r'\(layers? [^\n]*\)\n\t\t\(locked yes\)\n\t\t\(net 1\)', out)) == 2


# --- live: the real KRT bga_fanout, graded by KiCad ------------------------------

def _krt_ready() -> bool:
    try:
        return bool(KiCadRoutingToolsBackend().available()[0]) and _has_cli()
    except Exception:
        return False


@_needs_libs
@pytest.mark.skipif(not _krt_ready(), reason="pinned KRT checkout or kicad-cli not available")
@pytest.mark.parametrize(("renamed", "declared", "left_out"), [
    ({"+3V3": "-SOLAR"}, ["GND"], "-SOLAR"),
    ({"+3V3": "-12V"}, ["-12V", "GND"], None),
    ({"+3V3": "-SOLAR", "GND": "-BAT"}, ["-BAT"], "-SOLAR"),
])
def test_live_fanout_of_a_board_with_a_dashed_pour(bga_board, tmp_path, renamed, declared,
                                                    left_out):
    """#1036: ``--plane-net-layers -SOLAR:In2.Cu`` ended ``bga_fanout`` with status 2."""
    pcb = tmp_path / "in" / bga_board.name
    pcb.parent.mkdir()
    text = bga_board.read_text()
    for old, new in renamed.items():
        assert f'"{old}"' in text
        text = text.replace(f'"{old}"', f'"{new}"')
    pcb.write_text(text)
    fanout_stage.stage_design_rules(pcb, rules_from=bga_board)
    r = fanout_stage.public(fanout_stage.fanout_board(pcb, tmp_path / "out" / pcb.name,
                                                      verify=False))
    (part,) = [p for p in r["parts"] if p["kind"] == "area_array"]
    assert part["ok"] is True, part
    assert sorted(part["plane_net_layers"]) == declared
    said = [w for w in r["warnings"] if "not declared to KRT" in w]
    assert [f"net(s) {left_out} not" in w for w in said] == ([True] if left_out else [])


@_needs_libs
@pytest.mark.skipif(not _krt_ready(), reason="pinned KRT checkout or kicad-cli not available")
@pytest.mark.parametrize("consent", [False, True])
def test_live_fanout_of_fixture_a_adds_no_drc_error(bga_board, tmp_path, consent):
    out = tmp_path / "live" / bga_board.name
    r = fanout_stage.public(fanout_stage.fanout_board(
        bga_board, out, allow_via_in_pad=consent, fab_profile="jlcpcb_4layer"))
    assert r["ok"] is True, r
    part, rows = _by_pad(r)
    assert part["ok"] is True, part
    assert r["drc_errors_added_by_type"] == {}, r["drc_errors_added_by_type"]
    in_pad = [x for x in rows.values() if x["method"] == "via_in_pad"]
    if consent:
        # measured 2026-11-09 at the KRT pin: 32 of 35 escaped, 19 vias on balls
        assert part["escaped"] >= 30 and len(in_pad) >= 15
        assert r["via_in_pad"]["stamped"] >= 15
    else:
        assert not in_pad and r["via_in_pad"]["stamped"] == 0 and r["copper"]["vias"] == 0
        # Every ball the report plans as via-in-pad is refused without consent:
        # 20 on fixture a, before and after SR-2879. WHICH reason each gets
        # depends on the placement around U1 — "does_not_fit" when KRT offered
        # a top-layer track that fails clearance (to a neighbour cap or ball),
        # else "via_in_pad_not_consented" — and SR-2879 (crystal at its OSC
        # pins) moved U1 and its caps, turning 14/6 into 6/14. Assert the
        # set, not the split.
        # SR-3024: KRT no longer offers top-layer runs that graze its own balls,
        # so its under-pad engine now wins here and gives some planned balls a
        # clean TOP-LAYER escape (no via): 6 -> 16 escaped at the c52f53b6 pin.
        # A planned ball either escapes with no via or is refused.
        planned = [x for x in rows.values() if x.get("planned") == "via_in_pad"]
        assert len(planned) >= 9, part["refused_by_reason"]
        refused_planned = [x for x in planned if not x["escaped"]]
        assert all(x["method"] != "via_in_pad" and not x.get("via")
                   for x in planned if x["escaped"]), planned
        assert all(x["why"]["reason"] in ("via_in_pad_not_consented", "does_not_fit")
                   for x in refused_planned), refused_planned
        refused = part["refused_by_reason"]
        assert refused.get("via_in_pad_not_consented", 0) + refused.get("does_not_fit", 0) \
            == len(refused_planned), refused
    for row in rows.values():
        assert row["escaped"] or row["why"]["reason"], row
