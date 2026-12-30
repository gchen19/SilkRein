"""SR-2802 — confirm a pour-served net with a thin trace before relying on the plane.

SR-2723 counts a pour net that KRT's plane finalize closed as routed. The owner
asked for a thin confirming trace first: copper that joins the net's pads with
the zone fills stripped, so the net does not depend on the fill alone.

Hermetic tests pin the text surgery, the per-net DRC attribution and the
census policy; the live tests (KRT + kicad-cli) route a real confirming trace
on a toy whose only P connection is an F.Cu pour, and show the trace refused
where the board's own keep-out forbids tracks (the bq25622 SW case).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.autorouter import pour_confirm as pc
from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter import routability_finalize as rf
from tests.conftest import require_krt
from tests.test_diagnose_census_2572 import STDOUT, _fake_krt, ufbga81_board  # noqa: F401

BOARD = """(kicad_pcb
\t(net 0 "")
\t(net 1 "P")
\t(net 2 "Q")
\t(segment
\t\t(start 1 1)
\t\t(end 2 1)
\t\t(width 0.2)
\t\t(layer "F.Cu")
\t\t(net 2)
\t\t(uuid "a")
\t)
\t(zone
\t\t(net 1)
\t\t(net_name "P")
\t\t(layer "F.Cu")
\t\t(polygon
\t\t\t(pts (xy 0 0) (xy 9 0) (xy 9 9))
\t\t)
\t\t(filled_polygon
\t\t\t(layer "F.Cu")
\t\t\t(pts (xy 0 0) (xy 9 0) (xy 9 9))
\t\t)
\t)
\t(zone
\t\t(net 0)
\t\t(net_name "")
\t\t(layers "F.Cu" "B.Cu")
\t\t(keepout
\t\t\t(tracks not_allowed)
\t\t)
\t\t(polygon
\t\t\t(pts (xy 5 5) (xy 6 5) (xy 6 6))
\t\t)
\t)
)
"""


# --- text surgery ----------------------------------------------------------------

def test_zone_nets_skips_keepouts():
    assert pc.zone_nets(BOARD) == {"P"}


def test_strip_fills_drops_every_fill_and_only_the_named_zones():
    s = pc.strip_fills(BOARD)
    assert "filled_polygon" not in s and s.count("\t(zone") == 2
    s = pc.strip_fills(BOARD, drop_zone_nets=["P"])
    assert s.count("\t(zone") == 1 and "keepout" in s and "(segment" in s


def test_new_copper_matches_on_geometry_not_uuid():
    """KRT may reissue uuids and write the other net dialect: an item already on
    the board is not new copper."""
    after = BOARD.replace('(uuid "a")', '(uuid "b")').replace("(net 2)\n", '(net "Q")\n', 1)
    seg = ('\t(segment\n\t\t(start 2 1)\n\t\t(end 3 2)\n\t\t(width 0.15)\n'
           '\t\t(layer "F.Cu")\n\t\t(net 1)\n\t)\n')
    after = after.replace("\t(zone", seg + "\t(zone", 1)
    assert pc.new_copper(BOARD, after, ["Q"]) == []
    got = pc.new_copper(BOARD, after, ["P"])
    assert len(got) == 1 and got[0][0] == "segment"
    assert pc._trace_stats(got) == {"segments": 1, "vias": 0, "length_mm": 1.414,
                                     "widths_mm": [0.15]}


def test_stamp_copper_writes_the_destination_net_dialect():
    """Copper copied from a board that names its nets lands on a board with a
    net table as the table's id (SR-1905's trap: a bare id on a table-less board
    loads on the wrong net, so the dialect must follow the DESTINATION)."""
    block = ("segment", '\t(segment\n\t\t(start 2 1)\n\t\t(end 3 2)\n\t\t(net "P")\n\t)')
    out = pc.stamp_copper(BOARD, [block], '(kicad_pcb (net "P"))')
    assert "(start 2 1)" in out and out.rstrip().endswith(")")
    stamped = out[out.index("(start 2 1)") - 20:]
    assert "(net 1)" in stamped


def test_added_errors_are_attributed_to_the_net_they_name():
    before = [("clearance", ("Pad 1 [Q] of R1", "Track [VBUS] on F.Cu"))]
    after = [*before,
             ("hole_clearance", ("Via [GND] on F.Cu - B.Cu", "Via [PE8] on F.Cu - B.Cu")),
             ("clearance", ("Track [P] on F.Cu", "Pad 2 [Q] of R1"))]
    added = pc.added_errors(before, after)
    assert len(added) == 2
    assert pc._blamed("GND", added) == {"hole_clearance": 1}
    assert pc._blamed("P", added) == {"clearance": 1}
    assert pc._blamed("VBUS", added) == {}


def test_board_min_track_width_reads_the_project(tmp_path):
    (tmp_path / "b.kicad_pro").write_text(json.dumps(
        {"board": {"design_settings": {"rules": {"min_track_width": 0.127}}}}))
    assert pc.board_min_track_width(tmp_path / "b.kicad_pcb") == 0.127
    assert pc.board_min_track_width(tmp_path / "none.kicad_pcb") is None


# --- census policy -----------------------------------------------------------------

SUMMARY = {"routed_single": ["A", "SW", "GND"], "failed_single": ["C"],
           "failed_multipoint": [], "successful": 3, "failed": 1}


def _fake_confirm(monkeypatch, record):
    seen = {}

    def fake(probe_out, nets, **kw):
        seen.update(nets=nets, **kw)
        return dict(record)
    monkeypatch.setattr(pc, "confirm_pour_nets", fake)
    return seen


def _probe_board(tmp_path) -> Path:
    p = tmp_path / "discarded.kicad_pcb"
    p.write_text(BOARD.replace('"P"', '"SW"'))
    return p


def test_require_withholds_an_unconfirmed_net(monkeypatch, tmp_path):
    seen = _fake_confirm(monkeypatch, {"checked": True, "confirmed": [],
                                       "unconfirmed": ["SW"], "track_complete": []})
    out, block = rf.confirm_pour_census(SUMMARY, _probe_board(tmp_path),
                                        tmp_path / "in.kicad_pcb", mode="require")
    assert seen["nets"] == ["SW"]             # routed AND owns a zone; GND has none here
    assert seen["rules_from"] == tmp_path / "in.kicad_pcb"
    assert block["withheld"] == ["SW"] and block["mode"] == "require"
    assert out["routed_single"] == ["A", "GND"] and out["failed_single"] == ["C", "SW"]
    assert (out["successful"], out["failed"]) == (2, 2)
    assert SUMMARY["routed_single"] == ["A", "SW", "GND"]       # input untouched


def test_report_leaves_the_census_alone(monkeypatch, tmp_path):
    _fake_confirm(monkeypatch, {"checked": True, "confirmed": [],
                                "unconfirmed": ["SW"], "track_complete": []})
    out, block = rf.confirm_pour_census(SUMMARY, _probe_board(tmp_path),
                                        tmp_path / "in.kicad_pcb", mode="report")
    assert out is SUMMARY and block["withheld"] == [] and block["unconfirmed"] == ["SW"]


def test_require_credits_nothing_away_when_the_check_did_not_run(monkeypatch, tmp_path):
    """A confirmation that could not run (no KRT, no kicad-cli) is no evidence
    against the net: nothing is withheld."""
    _fake_confirm(monkeypatch, {"checked": False, "confirmed": [], "unconfirmed": ["SW"],
                                "reason": "KRT unavailable"})
    out, block = rf.confirm_pour_census(SUMMARY, _probe_board(tmp_path),
                                        tmp_path / "in.kicad_pcb", mode="require")
    assert out is SUMMARY and block["withheld"] == []


def test_no_probe_board_is_reported_not_guessed(tmp_path):
    out, block = rf.confirm_pour_census(SUMMARY, tmp_path / "missing.kicad_pcb",
                                        tmp_path / "in.kicad_pcb", mode="require")
    assert out is SUMMARY
    assert block == {"mode": "require", "checked": False, "withheld": [],
                     "reason": "the probe wrote no board to confirm on"}


def test_unknown_mode_is_refused_before_krt_runs():
    with pytest.raises(ValueError, match="confirm_pour"):
        r.diagnose_routability("/nonexistent.kicad_pcb", confirm_pour="always")


def test_diagnose_off_by_default_and_reported_when_asked(ufbga81_board, tmp_path,  # noqa: F811
                                                         monkeypatch):
    """Through ``diagnose_routability`` with KRT faked: off by default (no
    ``pour_confirm`` key, the SR-2723 census byte-identical); on request the block
    rides on the result — here ``checked: False``, because a faked KRT writes no
    probe board — and the census is unchanged."""
    _fake_krt(monkeypatch, tmp_path, STDOUT)
    plain = r.diagnose_routability(ufbga81_board)
    assert "pour_confirm" not in plain
    asked = r.diagnose_routability(ufbga81_board, confirm_pour="require")
    assert asked["pour_confirm"]["checked"] is False
    assert asked["routed_nets"] == plain["routed_nets"]
    assert asked["failed"] == plain["failed"]


# --- live: KRT + kicad-cli ------------------------------------------------------------

_ZONE = """\t(zone
\t\t(net 1)
\t\t(net_name "P")
\t\t(layer "F.Cu")
\t\t(uuid "0b3a7c52-0000-4000-8000-000000002802")
\t\t(hatch edge 0.5)
\t\t(connect_pads yes
\t\t\t(clearance 0.2)
\t\t)
\t\t(min_thickness 0.2)
\t\t(fill yes
\t\t\t(thermal_gap 0.3)
\t\t\t(thermal_bridge_width 0.3)
\t\t)
\t\t(polygon
\t\t\t(pts
\t\t\t\t(xy 0.5 0.5) (xy 19.5 0.5) (xy 19.5 11.5) (xy 0.5 11.5)
\t\t\t)
\t\t)
\t)
"""
#: The bq25622 golden's ``switcher_ko_L1``: tracks not allowed, every layer —
#: here over R2's P pad, so no track may reach it and only the pour joins it.
_KEEPOUT = """\t(zone
\t\t(net 0)
\t\t(net_name "")
\t\t(layers "F.Cu" "B.Cu")
\t\t(uuid "0b3a7c52-0000-4000-8000-000000002803")
\t\t(name "switcher_ko_toy")
\t\t(hatch edge 0.5)
\t\t(keepout
\t\t\t(tracks not_allowed)
\t\t\t(vias allowed)
\t\t\t(pads allowed)
\t\t\t(copperpour allowed)
\t\t\t(footprints allowed)
\t\t)
\t\t(polygon
\t\t\t(pts
\t\t\t\t(xy 13.5 2.5) (xy 17 2.5) (xy 17 5.5) (xy 13.5 5.5)
\t\t\t)
\t\t)
\t)
"""


def _toy(out: Path, *extra: str) -> Path:
    """Two 0603s, net P on pin 1 of each, joined ONLY by a refilled F.Cu pour."""
    from kicad_mcp.authoring import project_builder as pb
    from kicad_mcp.cli import KiCadCli
    spec = {"board": {"design_rules": {"default_clearance_mm": 0.2,
                                       "default_track_width_mm": 0.25,
                                       "min_clearance_mm": 0.15,
                                       "min_track_width_mm": 0.15},
                      "layers": 2, "size_mm": [20.0, 12.0]},
            "nets": [{"name": "P", "nodes": [["R1", "1"], ["R2", "1"]]},
                     {"name": "Q", "nodes": [["R1", "2"], ["R2", "2"]]}],
            "parts": [{"ref": "R1", "value": "1k", "footprint": "0603",
                       "pcb_at_mm": [4.0, 4.0], "pcb_rotation_deg": 0},
                      {"ref": "R2", "value": "1k", "footprint": "0603",
                       "pcb_at_mm": [16.0, 4.0], "pcb_rotation_deg": 0}]}
    res = pb.build_project(spec, out, project_name="toy", schematic=False)
    assert res.get("ok"), res.get("error")
    p = Path(res["files"]["pcb"])
    t = p.read_text()
    i = t.rstrip().rfind(")")
    p.write_text(t[:i] + _ZONE + "".join(extra) + t[i:])
    KiCadCli().refill_zones(p)
    assert "filled_polygon" in p.read_text()
    return p


def _live():
    require_krt()
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not installed")


@pytest.mark.krt
def test_live_a_pour_only_net_gets_a_confirming_trace_that_stays(tmp_path):
    """Before: P is complete only through the fill (one open link with the
    fills stripped). After: a 0.15 mm trace (the board's min_track_width)
    joins R1.1 and R2.1, written onto the output board, and KiCad's DRC with
    the zone fills stripped finds P complete and no new error."""
    _live()
    from kicad_mcp.cli import KiCadCli
    cli = KiCadCli()
    board = _toy(tmp_path / "toy")
    bare = tmp_path / "bare.kicad_pcb"
    bare.write_text(pc.strip_fills(board.read_text()))
    pc._stage_rules(board, bare)
    assert pc.stripped_drc(bare, cli)["open"].get("P") == 1         # the fill is all it has

    out = tmp_path / "confirmed.kicad_pcb"
    res = pc.confirm_pour_nets(board, out_pcb=out, cli=cli)
    assert res["checked"] is True and res["confirmed"] == ["P"], res
    rec = res["nets"]["P"]
    assert rec["status"] == "confirmed" and rec["open_stripped"] == 1
    assert rec["segments"] >= 1 and rec["widths_mm"] == [0.15] and res["width_mm"] == 0.15

    check = tmp_path / "check.kicad_pcb"
    check.write_text(pc.strip_fills(out.read_text()))
    pc._stage_rules(board, check)
    after = pc.stripped_drc(check, cli)
    assert "P" not in after["open"], after
    assert after["errors"] == [], after
    assert board.read_text().count("(segment") == 0              # the input is untouched


@pytest.mark.krt
def test_live_a_trace_the_boards_keepout_forbids_is_reported_not_credited(tmp_path):
    """The bq25622 SW case in miniature: a tracks-not-allowed keep-out over a
    pad means only the pour can reach it. No trace is laid, the net comes back
    ``unconfirmed`` with the reason, and the output board carries no new copper."""
    _live()
    board = _toy(tmp_path / "toy", _KEEPOUT)
    out = tmp_path / "confirmed.kicad_pcb"
    res = pc.confirm_pour_nets(board, out_pcb=out)
    assert res["checked"] is True and res["unconfirmed"] == ["P"], res
    rec = res["nets"]["P"]
    assert rec["status"] == "unconfirmed" and rec["open_after"] == 1
    assert "still open with the zone fills stripped" in rec["reason"]
    assert out.read_text().count("(segment") == 0
