"""SR-2081 — ``check_placement``'s ratsnest advisory, calibrated across circuits.

The SR-1924 warning fired above 5 crossings per PART, a figure read off
rp2040_min alone. The calibration behind this file
(``experiments/placement_oracle_1883/RESULTS_CROSSINGS_2081.md``) measured
every recorded placement that has a routed outcome — 48, four circuits — and
found crossings per ratsnest EDGE the steadier normaliser. These tests pin:

* the arithmetic and the shape of the ``advisory`` block on a toy board;
* that it fires on automatic placements and not on agent ones, on the real
  boards of three circuits (committed SR-1792 arm boards and the SR-1883 builds);
* the calibration itself, against the committed measurement rows — so a change
  to the threshold or to the counter that breaks the separation fails here;
* that it stays advisory: it never makes a board illegal.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.placement_check import (
    RATSNEST_CROSSINGS_PER_EDGE,
    check_placement,
)

from . import placement_1892_boards as boards

REPO = Path(__file__).resolve().parents[2]
AB = REPO / "experiments" / "authoring_ab_1792"
ROWS = REPO / "experiments" / "placement_oracle_1883" / "data" / "crossings_calibration.jsonl"
KEYS = {"name", "value", "norm", "warn_above", "far_above_norm", "advisory",
        "calibrated_on", "extrapolated", "note"}


def _one(ref, x, y, net):
    return {"ref": ref, "at": (x, y, 0), "crt": None, "pads": [("1", 0, 0, 0.5, 0.5, net)]}


def _toy(tmp_path, parts, dialect="table"):
    pcb = tmp_path / f"toy_{dialect}_{len(parts)}.kicad_pcb"
    pcb.write_text(boards.toy_board(parts, dialect=dialect, outline=(0, 0, 60, 60)))
    return check_placement(pcb, run_drc=False)["ratsnest"]


def _fan(n: int, crossed: bool) -> list[dict]:
    """``n`` two-pad nets between a left and a right column: in order (no
    crossing) or with the right column reversed (every pair crosses)."""
    out = []
    for i in range(n):
        out.append(_one(f"L{i}", 5, 2 + 2 * i, f"N{i}"))
        out.append(_one(f"R{i}", 55, 2 + 2 * (n - 1 - i if crossed else i), f"N{i}"))
    return out


# --- the block itself -----------------------------------------------------

@pytest.mark.parametrize("dialect", ("table", "kicad10"))
def test_advisory_is_crossings_over_ratsnest_edges(tmp_path, dialect):
    rn = _toy(tmp_path, _fan(24, crossed=True), dialect)
    adv = rn["advisory"]
    assert set(adv) == KEYS
    assert rn["edges"] == 24 and rn["crossings"] == 24 * 23 // 2 == 276
    assert adv["name"] == "ratsnest_crossings_per_edge"
    assert adv["value"] == pytest.approx(276 / 24)
    assert adv["warn_above"] == RATSNEST_CROSSINGS_PER_EDGE
    assert adv["far_above_norm"] is True and adv["advisory"] is True
    assert adv["norm"] == {"capable_typical": 0.8, "capable_highest": 1.7, "automatic_lowest": 3.1}
    assert adv["norm"]["capable_highest"] < adv["warn_above"] < adv["norm"]["automatic_lowest"]
    assert adv["extrapolated"] is True                 # 24 edges; measured boards have 63–174
    assert "does NOT rank reasonable placements" in adv["note"]
    assert "not a route prediction" in adv["note"]


def test_the_same_nets_in_order_are_quiet(tmp_path):
    adv = _toy(tmp_path, _fan(24, crossed=False))["advisory"]
    assert adv["value"] == 0.0 and adv["far_above_norm"] is False


def test_a_handful_of_links_never_fires(tmp_path):
    """Six nets all crossing is 2.5 per edge — above the threshold, and not a
    floorplan anybody can judge by it."""
    rn = _toy(tmp_path, _fan(6, crossed=True))
    assert rn["edges"] == 6 and rn["advisory"]["value"] == 2.5 > RATSNEST_CROSSINGS_PER_EDGE
    assert rn["advisory"]["far_above_norm"] is False


def test_a_board_with_no_signal_net_has_no_value(tmp_path):
    rn = _toy(tmp_path, [_one("G1", 5, 5, "GND"), _one("G2", 9, 9, "GND")])
    assert rn["edges"] == 0 and rn["advisory"]["value"] is None
    assert rn["advisory"]["far_above_norm"] is False


def test_poured_nets_leave_both_the_count_and_the_edges(tmp_path):
    parts = [*_fan(24, crossed=True), _one("G1", 30, 0.5, "GND"), _one("G2", 30, 59, "GND")]
    rn = _toy(tmp_path, parts)
    assert rn["excluded_nets"] == ["GND"] and rn["edges"] == 24 and rn["crossings"] == 276


def test_the_advisory_never_makes_a_board_illegal(tmp_path):
    pcb = tmp_path / "t.kicad_pcb"
    pcb.write_text(boards.toy_board(_fan(24, crossed=True), outline=(0, 0, 60, 60)))
    res = check_placement(pcb, run_drc=False)
    assert res["ratsnest"]["advisory"]["far_above_norm"] is True
    assert res["errors"] == 0 and res["counts"] == {
        "courtyard_overlaps": 0, "pad_conflicts": 0, "outside_outline": 0,
        "pth_in_courtyard": 0, "footprints_in_keepout": 0, "drc_errors": 0,
        "drc_footprint_internal": 0}


# --- real boards, three circuits ------------------------------------------

@pytest.mark.parametrize("arm", boards.ARMS)
def test_the_1883_agent_boards_are_far_below_it(arm):
    rn = check_placement(boards.arm_board(arm), spec=boards.spec(), run_drc=False)["ratsnest"]
    adv = rn["advisory"]
    assert rn["edges"] == 103 and adv["extrapolated"] is False
    assert 0.6 <= adv["value"] <= 0.9 and adv["far_above_norm"] is False
    assert rn["warning"] is False                       # the SR-1924 rule agrees


def test_place_board_s_shelf_pack_is_far_above_it():
    rn = check_placement(boards.tool_board(), spec=boards.spec(), run_drc=False)["ratsnest"]
    assert rn["advisory"]["value"] > 2 * RATSNEST_CROSSINGS_PER_EDGE      # 5.69 measured
    assert rn["advisory"]["far_above_norm"] is True and rn["warning"] is True


# circuit, arm directory, board file, who placed it, value measured
RECORDED = (
    ("afe4ch", "runs_r3/afe4ch/A_opus", "afe4ch_placed.kicad_pcb", "agent", 0.27),
    ("afe4ch", "runs_r4/afe4ch/E_sonnet", "afe4ch.kicad_pcb", "agent", 1.02),
    ("afe4ch", "runs/afe4ch/B_retry", "afe4ch.kicad_pcb", "automatic", 4.62),
    ("daq_node", "runs_r3/daq_node/A", "daq_node_placed.kicad_pcb", "agent", 0.97),
    ("daq_node", "runs_r3/daq_node/E", "daq_node.unrouted.kicad_pcb", "agent", 1.44),
    ("daq_node", "runs_r3/daq_node/Br", "daq_node.kicad_pcb", "automatic", 10.11),
    ("rp2040_min", "runs_r4/rp2040_min/E_sonnet", "rp2040_min.kicad_pcb", "agent", 1.66),
    ("rp2040_min", "runs/rp2040_min/C", "rp2040_min.kicad_pcb", "automatic", 3.13),
    ("rs485_node", "runs_r5_example/rs485_node/E_opus", "rs485_node_unrouted.kicad_pcb",
     "agent", 0.39),
)


@pytest.mark.parametrize("circuit, arm_dir, name, who, value", RECORDED,
                         ids=[r[1].split("/", 1)[1] for r in RECORDED])
def test_recorded_boards_of_every_circuit_land_on_their_side(circuit, arm_dir, name, who, value):
    """The boards nearest the threshold from each side, per circuit, read off
    the committed files — several of them saved by KiCad (no net table)."""
    res = check_placement(AB / arm_dir / name, run_drc=False)
    assert res["ok"] is True
    adv = res["ratsnest"]["advisory"]
    assert adv["value"] == pytest.approx(value, abs=0.005)
    assert adv["far_above_norm"] is (who == "automatic")
    assert adv["extrapolated"] is False


def test_a_poured_rail_changes_the_edges_with_the_count():
    """daq_node arm A's placement and its D2 re-route are the same poses; D2
    pours +3V3 and +5V. Per part the reading drops by a third; per edge it
    moves 9 %."""
    daq = AB / "runs_r3" / "daq_node"
    a = check_placement(daq / "A" / "daq_node_placed.kicad_pcb", run_drc=False)["ratsnest"]
    d2 = check_placement(daq / "D2" / "daq_node.kicad_pcb", run_drc=False)["ratsnest"]
    assert a["excluded_nets"] == ["GND"] and d2["excluded_nets"] == ["+3V3", "+5V", "GND"]
    assert (a["crossings"], a["edges"]) == (169, 174)
    assert (d2["crossings"], d2["edges"]) == (112, 127)
    assert d2["crossings"] / a["crossings"] < 0.67
    assert 0.90 < d2["advisory"]["value"] / a["advisory"]["value"] < 0.92


# --- the calibration, against the committed rows --------------------------

def _rows() -> list[dict]:
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "crossings_calibration_2081", ROWS.parents[1] / "crossings_calibration.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return [r for r in mod.load(ROWS) if r["class"] in ("agent", "automatic")]


def test_the_threshold_separates_the_recorded_placements():
    rows = _rows()
    agent = [r["crossings"] / r["edges"] for r in rows if r["class"] == "agent"]
    auto = sorted(r["crossings"] / r["edges"] for r in rows if r["class"] == "automatic")
    assert (len(agent), len(auto)) == (38, 10)
    assert len({r["circuit"] for r in rows}) == 4
    assert max(agent) == pytest.approx(1.66, abs=0.005)
    assert sum(v > RATSNEST_CROSSINGS_PER_EDGE for v in agent) == 0
    # one automatic board is below it: place_board since SR-1917 (pin order), 1.02
    assert sum(v > RATSNEST_CROSSINGS_PER_EDGE for v in auto) == 9
    assert auto[0] == pytest.approx(1.02, abs=0.005) and auto[1] == pytest.approx(3.13, abs=0.005)
    assert (max(agent) * auto[1]) ** 0.5 == pytest.approx(RATSNEST_CROSSINGS_PER_EDGE, abs=0.03)


def test_it_is_not_a_route_prediction_and_the_rows_say_so():
    """The numbers the note quotes. A change that makes them better or worse
    should change the note."""
    rows = _rows()
    fired = [r for r in rows if r["crossings"] / r["edges"] > RATSNEST_CROSSINGS_PER_EDGE]
    bad = [r for r in rows if r["primary"] >= 10]
    assert len(bad) == 12 and sum(r in fired for r in bad) == 7
    assert sorted(r["primary"] for r in fired if r["primary"] < 10) == [0, 2]


def test_the_per_part_rule_agrees_on_every_recorded_placement():
    for r in _rows():
        per_part = r["crossings"] > 5.0 * r["parts"]
        per_edge = r["crossings"] / r["edges"] > RATSNEST_CROSSINGS_PER_EDGE
        assert per_part is per_edge, (r["circuit"], r["arm"])


# --- the MCP seam ----------------------------------------------------------

def test_mcp_seam_carries_the_advisory(tmp_path):
    import kicad_mcp.server as server
    pcb = tmp_path / "t.kicad_pcb"
    pcb.write_text(boards.toy_board(_fan(24, crossed=True), outline=(0, 0, 60, 60)))
    res = asyncio.run(server.mcp._tool_manager.call_tool(
        "check_placement", {"pcb_path": str(pcb), "run_drc": False}))
    adv = res["ratsnest"]["advisory"]
    assert set(adv) == KEYS and adv["advisory"] is True and adv["far_above_norm"] is True
    json.dumps(res)
    tool = server.mcp._tool_manager.get_tool("check_placement")
    assert "ratsnest_crossings_per_edge" in tool.description


# --- the SR-1883 report prototype, now a front for the shipped tools ---------

def _report_module():
    import importlib.util
    path = REPO / "experiments" / "placement_oracle_1883" / "placement_report.py"
    spec = importlib.util.spec_from_file_location("placement_report_2081", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_report_forwards_fields_the_probe_actually_returns():
    """It forwarded ``blockers`` / ``blocker_kind`` / ``hint`` and none of the
    located fields. Every key it names must be one ``FailedNet`` emits."""
    from kicad_mcp.autorouter.routability_summary import FailedNet
    mod = _report_module()
    emitted = set(FailedNet(net="N", multipoint=False).to_dict())
    assert set(mod.PROBE_FAILED_KEYS) <= emitted
    assert {"failed_pads", "stuck_at", "blocking_objects", "placement_bound",
            "placement_bound_reason", "boxed_by"} <= set(mod.PROBE_FAILED_KEYS)
    assert not {"blockers", "blocker_kind", "hint"} & set(mod.PROBE_FAILED_KEYS)


def test_the_report_probe_section_is_the_located_one(monkeypatch, tmp_path):
    import kicad_mcp.autorouter as autorouter
    from kicad_mcp.autorouter.routability_summary import FailedNet
    mod = _report_module()
    failure = FailedNet(net="SIG", multipoint=False).to_dict()
    failure.update(failed_pads=[{"component": "U1", "pad": "3", "pos_mm": [1.0, 2.0]}],
                   placement_bound=None, placement_bound_reason="nothing named", hint="h")
    seen = {}

    def fake(pcb, **kw):
        seen.update(kw)
        return {"ok": True, "router": "KRT test", "summary": {"nets_routed": 4, "nets_failed": 1},
                "failed": [failure], "placement_bound": [], "undetermined": ["SIG"],
                "stability": {"checked": True}}
    monkeypatch.setattr(autorouter, "diagnose_routability", fake)
    out = mod.probe(tmp_path / "b.kicad_pcb", check_stability=True)
    assert seen["check_stability"] is True and seen["route_nets"] == ["*", "!GND"]
    assert out["nets_failed"] == 1 and out["undetermined"] == ["SIG"]
    assert out["placement_bound"] == [] and out["stability"] == {"checked": True}
    row = out["failed"][0]
    assert set(row) == set(mod.PROBE_FAILED_KEYS)
    assert row["failed_pads"][0]["pos_mm"] == [1.0, 2.0] and row["placement_bound"] is None
    monkeypatch.setattr(autorouter, "diagnose_routability",
                        lambda pcb, **kw: {"ok": False, "reason": "KRT missing"})
    assert mod.probe(tmp_path / "b.kicad_pcb") == {"ok": False, "reason": "KRT missing"}


def test_the_report_has_no_totals_and_no_what_if(tmp_path):
    mod = _report_module()
    pcb = tmp_path / "t.kicad_pcb"
    pcb.write_text(boards.toy_board(_fan(24, crossed=True), outline=(0, 0, 60, 60)))
    out = mod.report(pcb)
    assert set(out) == {"ok", "legality", "channels", "gross_quality", "secs"}
    gross = out["gross_quality"]
    assert gross["far_above_norm"] is True and gross["advisory"] is True
    assert out["legality"]["legal"] is not None and out["channels"]["ok"] is True
    assert "ratsnest" not in out["legality"]          # the raw count is not offered as a target
    json.dumps(out)
    missing = mod.report(tmp_path / "nope.kicad_pcb")
    assert missing["ok"] is False and missing["reason"]


def test_the_harness_imports_still_work(tmp_path):
    """``step1_route_free.py`` and ``crossings_collect.py`` import these two."""
    mod = _report_module()
    pcb = tmp_path / "t.kicad_pcb"
    pcb.write_text(boards.toy_board(_fan(24, crossed=True), outline=(0, 0, 60, 60)))
    pads, origin, _fp = mod.load(pcb)
    assert len(pads) == 48 and len(origin) == 48
    assert mod.analyse(pads)[1] == 276
