"""Return-path check alongside the hard keepin corridor."""
from __future__ import annotations

import math
from pathlib import Path

import pytest
from silkrein.analysis.analysis.pdn_reference_plane import (
    find_reference_plane_crossings,
)
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.route.autorouter.return_path import check_return_path
from silkrein.server.tools import routing
from silkrein.server.tools.routing_guide import route_in_corridor

REPO = Path(__file__).resolve().parents[2]


def _board(path: Path, body: str, *, reference: str = "GND", pour: bool = False) -> Path:
    zone = ('(zone (net 2) (layer "B.Cu")\n'
            '  (polygon (pts (xy 0 0) (xy 20 0) (xy 20 20) (xy 0 20))))\n') if pour else ''
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "test")\n'
        '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
        f'  (net 0 "") (net 1 "SIG") (net 2 "{reference}")\n'
        + body + zone + ')\n', encoding="utf-8")
    return path


def _via(x, y, net):
    return (f'\t(via (at {x} {y}) (size 0.6) (drill 0.3) '
            f'(layers "F.Cu" "B.Cu") (net {net}))\n')


def test_return_path_passes_with_a_stitching_via_within_200_mil(tmp_path):
    pcb = _board(tmp_path / "ok.kicad_pcb",
                 _via(10, 10, 1) + _via(13, 10, 2))
    got = check_return_path(pcb, ["SIG"], check_plane_crossings=False)
    assert got["status"] == "pass" and got["checked"] == 1
    assert got["vias"][0]["nearest_reference_via_mm"] == 3.0
    assert got["radius_mm"] == 5.08


def test_return_path_flags_a_missing_or_distant_stitching_via(tmp_path):
    near = _board(tmp_path / "far.kicad_pcb",
                  _via(10, 10, 1) + _via(16, 10, 2))
    got = check_return_path(near, ["SIG"], check_plane_crossings=False)
    assert got["status"] == "findings" and len(got["findings"]) == 1
    assert got["vias"][0]["nearest_reference_via_mm"] == 6.0
    assert "200 mil" in got["findings"][0]["why"]

    none = _board(tmp_path / "none.kicad_pcb", _via(10, 10, 1))
    got = check_return_path(none, ["SIG"], check_plane_crossings=False)
    assert got["status"] == "findings"
    assert got["vias"][0]["nearest_reference_via_mm"] is None


def test_return_path_check_reports_not_checked_without_transition_vias(tmp_path):
    pcb = _board(tmp_path / "flat.kicad_pcb",
                 '\t(segment (start 0 0) (end 10 0) (width 0.2) '
                 '(layer "F.Cu") (net 1))\n')
    got = check_return_path(pcb, ["SIG"], check_plane_crossings=False)
    assert got["status"] == "not_checked" and got["checked"] == 0
    assert any("no transition vias" in n["why"] for n in got["not_checked"])


def test_return_path_reports_unknown_net_and_rejects_bad_radius(tmp_path):
    pcb = _board(tmp_path / "ok.kicad_pcb",
                 _via(10, 10, 1) + _via(12, 10, 2))
    got = check_return_path(pcb, ["SIG", "NOPE"], check_plane_crossings=False)
    assert got["status"] == "not_checked"
    assert any("NOPE" in n["why"] for n in got["not_checked"])
    with pytest.raises(ValueError, match="must be positive"):
        check_return_path(pcb, ["SIG"], stitch_via_radius_mm=0,
                          check_plane_crossings=False)


def test_return_path_no_reference_net_is_not_checked(tmp_path):
    pcb = _board(tmp_path / "vss.kicad_pcb",
                 _via(10, 10, 1) + _via(12, 10, 2), reference="VSS")
    got = check_return_path(pcb, ["SIG"], check_plane_crossings=False)
    assert got["status"] == "not_checked" and got["checked"] == 0
    assert got["findings"] == []
    assert got["vias"][0]["ok"] is None
    assert any("no reference net" in n["why"] for n in got["not_checked"])


def test_return_path_surfaces_injected_plane_grader(tmp_path):
    pcb = _board(tmp_path / "ok.kicad_pcb",
                 _via(10, 10, 1) + _via(12, 10, 2))
    def grader(*_a, **_kw):
        return {"crossings": [{"net": "SIG", "kind": "gap", "severity": "high",
                               "detour_mm": 2.0}],
                "no_crossings": None, "not_checked": [], "warnings": []}
    got = check_return_path(pcb, ["SIG"], plane_grader=grader)
    assert got["status"] == "findings"
    assert got["plane_crossings"]["crossings"][0]["kind"] == "gap"


def test_return_path_plane_not_fully_checked_is_not_pass(tmp_path):
    pcb = _board(tmp_path / "nok.kicad_pcb",
                 _via(10, 10, 1) + _via(12, 10, 2))
    def grader(*_a, **_kw):
        return {"crossings": [], "no_crossings": None,
                "not_checked": [{"why": "no copper pour on the reference nets"}],
                "warnings": []}
    got = check_return_path(pcb, ["SIG"], plane_grader=grader)
    assert got["status"] == "not_checked"
    assert got["vias"][0]["ok"] is True
    assert got["plane_crossings"]["no_crossings"] is None
    assert any("no copper pour" in n["why"] for n in got["not_checked"])


def test_return_path_without_reference_pour_is_not_pass(tmp_path):
    pcb = _board(tmp_path / "nopour.kicad_pcb",
                 _via(10, 10, 1) + _via(12, 10, 2))
    got = check_return_path(pcb, ["SIG"], plane_grader=find_reference_plane_crossings)
    assert got["status"] == "not_checked"
    assert got["plane_crossings"]["no_crossings"] is None
    assert any("no copper pour" in n["why"] for n in got["not_checked"])


def test_return_path_grader_failure_is_not_checked(tmp_path):
    from silkrein.server.command.verdict import judge

    pcb = _board(tmp_path / "ok.kicad_pcb",
                 _via(10, 10, 1) + _via(12, 10, 2))
    def grader(*_a, **_kw):
        raise ValueError
    got = check_return_path(pcb, ["SIG"], plane_grader=grader)
    assert got["status"] == "not_checked"
    assert got["plane_crossings"]["no_crossings"] is None
    assert any("plane crossing grader failed" in n["why"]
               for n in got["not_checked"])
    clean = {"ok": True, "drc_clean": True,
             "corridor_check": {"status": "pass"}}
    assert judge("route_in_corridor", clean)[2] == 0
    _word, why, code = judge("route_in_corridor", {
        **clean, "return_path_check": got})
    assert code == 3 and "plane crossings" in why


def test_return_path_on_solar_charger_real_board():
    """Real board: compare reported distances with manual GND-via distances."""
    pcb = REPO / "solar_charger" / "solar_charger.kicad_pcb"
    if not pcb.is_file():
        pytest.skip("solar_charger board not present")
    net = "Net-(U1-PB2)"
    got = check_return_path(pcb, [net], plane_grader=find_reference_plane_crossings)
    parsed = _parse_pcb(pcb)
    names = parsed["net_names"]
    signal_vias = [v for v in parsed["vias"] if names.get(v.net_id) == net]
    gnd_vias = [v for v in parsed["vias"]
                if names.get(v.net_id) in ("GND", "/GND")]
    assert len(signal_vias) >= 1 and gnd_vias
    assert got["checked"] == len(signal_vias)
    assert got["plane_crossings"] is not None
    assert got["plane_crossings"].get("crossings") is not None
    for row in got["vias"]:
        manual = min(math.dist(tuple(row["at_mm"]), g.at) for g in gnd_vias)
        assert row["nearest_reference_via_mm"] == pytest.approx(
            round(manual, 3), abs=0.001)
        assert row["ok"] == (manual <= got["radius_mm"] + 1e-6)


def test_route_in_corridor_stamps_return_path_check(tmp_path, monkeypatch):
    pcb = _board(tmp_path / "routed.kicad_pcb",
                 _via(10, 10, 1) + _via(12, 10, 2)
                 + '\t(segment (start 0 0) (end 10 0) (width 0.2) '
                   '(layer "F.Cu") (net 1))\n', pour=True)
    monkeypatch.setattr(routing, "route_with_intent",
                        lambda *_a, **_kw: {"ok": True, "pcb_out": str(pcb)})
    got = route_in_corridor(str(pcb), [(0, 0), (10, 0)], ["SIG"],
                            wall_width_mm=2.0)
    assert got["corridor_check"] is not None
    rp = got["return_path_check"]
    assert rp["status"] == "pass" and rp["checked"] == 1
    assert rp["vias"][0]["nearest_reference_via_mm"] == 2.0
