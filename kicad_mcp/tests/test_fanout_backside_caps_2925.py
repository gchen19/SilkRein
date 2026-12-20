"""SR-2925 — the BGA fanout stage is told about the decouplers placed under the array.

``board.backside_decouplers`` (SR-2564/SR-2710/SR-2924) puts caps on B.Cu inside the
ball field and names the via site each pad connects through, but stamps no
copper. ``autoroute(fanout="bga")`` now:

* **sees them** — an escape track the fanout tool lays across a cap pad of
  another net is refused, like one across a ball. Before, the track judge saw
  only the array's own lands, and on fixture b KRT's B.Cu escapes cost 17 DRC
  errors (5 ``shorting_items``) against cap pads;
* **connects them** — each cap pad gets the decoupled ball's own via when that
  via is inside the pad (``shared_via``), a straight stub to a kept via of its
  net within reach (``stub_to_shared_via``), or a via of its own
  (``own_via``) at a lattice cell centre, or — with via-in-pad consent only —
  on a ball of its net. Every new via and stub is judged by the same
  arithmetic as the rest of the stage; KiCad's DRC on the stamped board adds no
  error.

Board-only builds and a stand-in fanout tool, so seconds; one live KRT test
(skipped without the pinned checkout) and one routed Freerouting test (marker
``freerouting``). The routed A/B is a bench record
(``design/router_bench/2026-11-25-2925-backside-caps.md``).
"""
from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape
from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.autorouter import fanout_caps, fanout_stage
from kicad_mcp.cli import KiCadCli

from .test_bga_fixtures_2549 import _spec, _stock_libraries
from .test_fanout_stage_2551 import _fake_krt, _has_cli, _krt_ready, _no_repair, _seg, _via

FX = "bga100_stm32f103"
pytestmark = pytest.mark.skipif(not _stock_libraries(),
                                reason="KiCad stock symbol / footprint libraries not installed")


def _build(out: Path, backside: bool) -> tuple[Path, dict]:
    spec = _spec(FX)
    spec["board"]["backside_decouplers"] = backside
    res = pb.build_project(spec, out, project_name=FX, schematic=False,
                           generate_pours=True, pour_power_planes=True, pour_thermal=False)
    assert res["ok"], res.get("error")
    under = (res.get("placement") or {}).get("decouplers_under") or {}
    return Path(res["files"]["pcb"]), under.get("placed_refs") or {}


@pytest.fixture(scope="module")
def caps_board(tmp_path_factory) -> tuple[Path, dict]:
    pcb, placed = _build(tmp_path_factory.mktemp("caps_2925"), True)
    assert len(placed) >= 8, placed          # 10 on this fixture since SR-2710
    return pcb, placed


def _plant(monkeypatch, blocks: str = ""):
    """A stand-in fanout tool that adds ``blocks``; kicad-cli still runs."""
    fake, real = _fake_krt(blocks), subprocess.run
    _no_repair(monkeypatch)

    def run(cmd, **kw):
        return fake(cmd, **kw) if "--output" in cmd and "--component" in cmd else real(cmd, **kw)
    monkeypatch.setattr(fanout_stage.subprocess, "run", run)
    monkeypatch.setattr(fanout_stage, "_find_krt_dir", lambda: Path("/nonexistent/krt"))
    monkeypatch.setattr(fanout_stage, "_resolve_script", lambda d, n: Path("/nonexistent") / n)
    monkeypatch.setattr(fanout_stage, "_find_krt_python", lambda d: "python-not-run")
    return fake


def _array(r: dict) -> dict:
    (part,) = [p for p in r["parts"] if p["kind"] == "area_array"]
    return part


def _fan(pcb: Path, out: Path, consent: bool, verify: bool = False) -> dict:
    return fanout_stage.public(fanout_stage.fanout_board(
        pcb, out, allow_via_in_pad=consent, fab_profile="jlcpcb_4layer", verify=verify))


# --- which caps -----------------------------------------------------------------

def test_the_caps_under_the_array_are_found_from_the_board_alone(caps_board):
    pcb, placed = caps_board
    from kicad_mcp.authoring.pcb.bga_escape import via_site_checker
    board = read_placed_board(pcb)
    _check, arrays = via_site_checker(pcb, board=board)
    found = [c.ref for c in fanout_caps.backside_caps(board, arrays["U1"], 0.8)]
    assert sorted(found) == sorted(placed), (found, sorted(placed))


def test_a_board_without_backside_caps_reports_as_before(tmp_path, monkeypatch):
    pcb, placed = _build(tmp_path / "top", False)
    assert not placed
    _plant(monkeypatch)
    r = _fan(pcb, tmp_path / "out" / pcb.name, True)
    assert "backside_caps" not in _array(r)
    assert r["copper"]["vias"] == 0 and r["copper"]["segments"] == 0


# --- the track judge sees the cap pads ------------------------------------------

def test_an_escape_track_across_a_cap_pad_of_another_net_is_refused(caps_board, tmp_path,
                                                                     monkeypatch):
    """Fails before SR-2925: the track judge checked the array's own lands only,
    so a B.Cu escape through a cap pad was stamped — a short KiCad reports."""
    pcb, placed = caps_board
    board = read_placed_board(pcb)
    rows = {r["pad"]: r for r in report_bga_escape(pcb, fab_profile="jlcpcb_4layer")
            ["parts"][0]["rows"]}
    cap_pads = [p for ref in placed for p in board.parts[ref].pads if p.net]
    # a signal ball that is not under a cap pad, and the nearest cap pad to it
    best = None
    for num, row in rows.items():
        if row["net"] in ("GND", "+3V3", "VDDA") or row["plane_net"] \
                or row["method"] == "top_layer":
            continue
        if any(fanout_caps._pad_gap(p, *row["at"]) <= 0.3 for p in cap_pads):
            continue
        pad = min(cap_pads, key=lambda p: math.dist(p.at, row["at"]))
        d = math.dist(pad.at, row["at"])
        if best is None or d < best[0]:
            best = (d, num, row, pad)
    _d, num, row, pad = best
    at = tuple(row["at"])
    _plant(monkeypatch, _via(row["net"], at, 1) + _seg(row["net"], at, pad.at, 2, layer="B.Cu"))
    out = tmp_path / "planted" / pcb.name
    r = _fan(pcb, out, True)
    got = {x["pad"]: x for x in _array(r)["rows"]}[num]
    assert got["escaped"] is False and got["refused"] is True, got
    assert got["why"]["binding"]["against"] == pad.name, got["why"]
    assert got["why"]["track_layer"] == "B.Cu"
    assert f"(start {at[0]:.6f} {at[1]:.6f})" not in out.read_text()


# --- the caps are connected -------------------------------------------------------

def test_a_cap_under_its_balls_via_shares_it(caps_board, tmp_path, monkeypatch):
    """The decoupled ball's via-in-pad lies under the cap's supply pad: the cap
    uses that via and nothing else is stamped for that pad."""
    pcb, placed = caps_board
    board = read_placed_board(pcb)
    u1 = board.parts["U1"]
    ball_at = {p.num: p.at for p in u1.pads}
    _ref, info = next((r, i) for r, i in sorted(placed.items())
                     if i["vias"]["supply"].get("shares_pad")
                     and i["vias"]["supply"].get("method") == "via_in_pad")
    ball = info["ball"]
    net = next(p.net for p in u1.pads if p.num == ball)
    _plant(monkeypatch, _via(net, ball_at[ball], 1))
    r = _fan(pcb, tmp_path / "share" / pcb.name, True)
    caps = _array(r)["backside_caps"]
    row = {x["pad"]: x for x in caps["rows"]}[info["vias"]["supply"]["pad"]]
    assert row["connected"] == "shared_via" and row["stub_mm"] == 0.0, row
    assert row["via"] == [round(c, 4) for c in ball_at[ball]]


def test_without_consent_no_cap_via_lands_on_a_ball_or_a_cap_pad(caps_board, tmp_path,
                                                                  monkeypatch):
    pcb, _placed = caps_board
    _plant(monkeypatch)
    r = _fan(pcb, tmp_path / "noconsent" / pcb.name, False)
    caps = _array(r)["backside_caps"]
    assert caps["pads"] == 2 * len(caps["caps"])
    for row in caps["rows"]:
        assert row.get("new_via_on") in (None, "cell"), row
        assert row["connected"] or row["why"], row
    # at 0.8 mm / 0.50 mm lands the 0.6 mm via fits no cell centre: nothing stamped
    assert r["copper"]["vias"] == 0


@pytest.mark.skipif(not _has_cli(), reason="kicad-cli not available")
def test_with_consent_every_stamped_cap_via_and_stub_is_drc_clean(caps_board, tmp_path,
                                                                    monkeypatch):
    """No fanout copper at all: the caps get vias of their own on the balls of
    their net (via-in-pad, consented) and stubs to them — and KiCad's DRC on
    the refilled stamped board adds no error."""
    pcb, placed = caps_board
    _plant(monkeypatch)
    r = _fan(pcb, tmp_path / "consent" / pcb.name, True, verify=True)
    caps = _array(r)["backside_caps"]
    assert r["drc_errors_added_by_type"] == {}, r["drc_errors_added_by_type"]
    assert caps["connected"] >= len(placed), caps["by_how"]     # at least one pad per cap
    assert r["copper"]["vias"] == sum(1 for x in caps["rows"] if x.get("new_via_on"))
    for row in caps["rows"]:
        assert row["connected"] or row["why"].get("rule") or row["why"].get("reason"), row
        if row["connected"] == "own_via":
            assert row["new_via_on"] in ("ball", "cell", "cap_pad")
    sup = [i["vias"]["supply"]["pad"] for i in placed.values()]
    joined = {x["pad"] for x in caps["rows"] if x["connected"]}
    assert sum(p in joined for p in sup) >= len(sup) - 2, (sorted(joined), sup)


# --- live: the real KRT bga_fanout ------------------------------------------------

@pytest.mark.skipif(not _krt_ready(), reason="pinned KRT checkout or kicad-cli not available")
def test_live_fanout_connects_the_caps_and_adds_no_drc_error(caps_board, tmp_path):
    """Measured 2026-11-25 at the KRT pin: before SR-2925 the stamped board added
    1 clearance error (a B.Cu escape against a cap pad) and 5 of 10 supply
    pads had a via; after, 0 errors, 15 of 20 cap pads connected."""
    pcb, _placed = caps_board
    r = _fan(pcb, tmp_path / "live" / pcb.name, True, verify=True)
    assert r["drc_errors_added_by_type"] == {}, r["drc_errors_added_by_type"]
    caps = _array(r)["backside_caps"]
    assert caps["connected"] >= 12, caps["by_how"]


# --- routed: fanout + Freerouting on fixture a ------------------------------------

@pytest.mark.freerouting
@pytest.mark.skipif(not _krt_ready(), reason="pinned KRT checkout or kicad-cli not available")
def test_routed_fixture_a_has_no_drc_error_and_every_cap_connected(caps_board, tmp_path):
    """``autoroute(engine="freerouting", fanout="bga")`` with consent on fixture a
    with ``backside_decouplers``: KiCad's DRC after refill has no error and no
    back-side cap pad is among the unconnected items. Measured 2026-11-25 with
    ``engine="best"``: 3 unconnected (PA0, PA1, PA2 balls), 0 errors, every cap
    connected, 9 of 10 supply pads through a via within one pitch of the ball."""
    from kicad_mcp.tools import routing as routing_tools
    pcb, placed = caps_board
    src = tmp_path / "route" / pcb.name
    src.parent.mkdir()
    for ext in (".kicad_pcb", ".kicad_pro"):
        if pcb.with_suffix(ext).exists():
            shutil.copy(pcb.with_suffix(ext), src.with_suffix(ext))
    res = routing_tools.autoroute(
        str(src), out_pcb=str(tmp_path / "routed.kicad_pcb"), timeout_s=600,
        engine="freerouting", fanout="bga",
        fanout_options={"allow_via_in_pad": True, "fab_profile": "jlcpcb_4layer"})
    if res.get("stage") == "fr_unfit_for_locked_copper":
        pytest.skip(res["reason"])
    assert res.get("ok"), res.get("reason")
    # #398: under the fab profile's 0.25 mm hole clearance J1's own GND pads sit
    # 0.194 mm from J1's own mounting holes — four errors on the board before
    # any copper is laid, which no route changes (``drc.footprint_internal`` in
    # check_placement, #378). The route may add none and leave no other kind.
    assert res["drc_errors_added_by_type"] == {}, res["drc_errors_added_by_type"]
    assert set(res.get("drc_errors_by_type") or {}) <= {"hole_clearance"}, (
        res.get("drc_errors_by_type"))
    assert res["fanout"]["drc_errors_added_by_type"] == {}
    cli = KiCadCli()
    graded = tmp_path / "graded.kicad_pcb"
    shutil.copy(res.get("pcb_out") or tmp_path / "routed.kicad_pcb", graded)
    shutil.copy(pcb.with_suffix(".kicad_pro"), graded.with_suffix(".kicad_pro"))
    cli.refill_zones(graded, rules_from=pcb)
    rep = cli.drc(graded, report_path=tmp_path / "drc.json", schematic_parity=False,
                  rules_from=pcb).report or {}
    errors = [v["type"] for v in rep.get("violations", []) if v.get("severity") == "error"]
    assert errors == [], errors
    open_caps = [it["description"] for u in rep.get("unconnected_items", [])
                 for it in u["items"]
                 if any(f" of {ref} " in it["description"] + " " for ref in placed)]
    assert open_caps == [], open_caps
