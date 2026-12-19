"""#246: a routed track narrower than its net's class is reported.

``netclass_floor_check`` read only the class DEFINITIONS in the ``.kicad_pro``
(is a class under the board's minimums?). A legal 0.5 mm ``HighCurrent_Power``
class whose ``+5V`` net Freerouting laid at 0.15 mm for ~10 mm (its neck retry at
``--router.neck_width_um`` = the board minimum) came back ``below_floor: []``, and
KiCad's DRC is silent too (a class ``track_width`` is a default). These run on
hand-written boards — no router.
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.autorouter import route_verdict

PRO = {
    "board": {"design_settings": {"rules": {"min_track_width": 0.15}}},
    "net_settings": {
        "classes": [
            {"name": "Default", "track_width": 0.2},
            {"name": "HighCurrent_Power", "track_width": 0.5},
            {"name": "Ground", "track_width": 0.4},
        ],
        "netclass_patterns": [{"pattern": "GND", "netclass": "Ground"},
                              {"pattern": "+5V", "netclass": "HighCurrent_Power"}],
        "netclass_assignments": None,
    },
}


def _seg(x1, y1, x2, y2, w, net, layer="F.Cu"):
    return (f'\t(segment\n\t\t(start {x1} {y1})\n\t\t(end {x2} {y2})\n\t\t(width {w})\n'
            f'\t\t(layer "{layer}")\n\t\t(net {net})\n'
            f'\t\t(uuid "00000000-0000-0000-0000-0000000000{x1:02d}")\n\t)\n')


def _board(tmp_path: Path, body: str, pro: dict = PRO, header: str = "") -> Path:
    b = tmp_path / "demo.kicad_pcb"
    b.write_text(f'(kicad_pcb\n\t(version 20241229)\n{header}{body})\n')
    b.with_suffix(".kicad_pro").write_text(json.dumps(pro))
    return b


# The issue's run: +5V mostly at 0.5, a five-segment 0.15 mm branch along the edge.
DEMO = (_seg(10, 7, 22, 7, 0.5, '"+5V"')
        + "".join(_seg(1 + i, 2 * i, 1 + i, 2 * i + 2, 0.15, '"+5V"') for i in range(5))
        + _seg(20, 9, 30, 9, 0.4, '"GND"') + _seg(30, 12, 33, 12, 0.3, '"GND"', "B.Cu")
        + _seg(40, 12, 50, 12, 0.2, '"DATA"'))


def test_a_narrow_run_on_a_classed_net_is_listed_with_its_length(tmp_path):
    b = _board(tmp_path, DEMO)
    recs = route_verdict.narrow_class_tracks(b, b)
    assert recs == [
        {"netclass": "HighCurrent_Power", "net": "+5V", "field": "routed_track_width",
         "value": 0.15, "floor": 0.5,
         "length_mm": 10.0, "segments": 5, "layers": ["F.Cu"]},
        {"netclass": "Ground", "net": "GND", "field": "routed_track_width",
         "value": 0.3, "floor": 0.4,
         "length_mm": 3.0, "segments": 1, "layers": ["B.Cu"]},
    ]


def test_numbered_nets_wildcards_assignments_and_default_class(tmp_path):
    header = '\t(net 0 "")\n\t(net 1 "VBAT_1")\n\t(net 2 "SIG")\n\t(net 3 "PWR")\n'
    pro = json.loads(json.dumps(PRO))
    pro["net_settings"]["netclass_patterns"].append({"pattern": "VBAT_*",
                                                     "netclass": "HighCurrent_Power"})
    pro["net_settings"]["netclass_assignments"] = {"PWR": "Ground"}
    b = _board(tmp_path, _seg(1, 0, 4, 4, 0.25, 1) + _seg(2, 0, 2, 1, 0.1, 2)
               + _seg(3, 0, 3, 2, 0.35, 3) + _seg(4, 0, 4, 9, 0.2, 2), pro, header)
    got = {(r["net"], r["netclass"], r["value"], r["length_mm"])
           for r in route_verdict.narrow_class_tracks(b, b)}
    assert got == {("VBAT_1", "HighCurrent_Power", 0.25, 5.0), ("SIG", "Default", 0.1, 1.0),
                   ("PWR", "Ground", 0.35, 2.0)}


def test_class_width_tracks_and_missing_files_report_nothing(tmp_path):
    b = _board(tmp_path, _seg(1, 0, 9, 0, 0.5, '"+5V"') + _seg(2, 0, 9, 0, 0.49995, '"+5V"'))
    assert route_verdict.narrow_class_tracks(b, b) == []
    assert route_verdict.narrow_class_tracks(tmp_path / "nope.kicad_pcb", b) == []
    b.with_suffix(".kicad_pro").unlink()
    assert route_verdict.narrow_class_tracks(b, b) == []


def test_the_stamp_lists_the_run_in_below_floor_warns_once_and_is_idempotent(tmp_path):
    src = _board(tmp_path, "")
    routed = tmp_path / "out" / "demo_routed.kicad_pcb"
    routed.parent.mkdir()
    routed.write_text(f"(kicad_pcb\n{DEMO})\n")
    check = route_verdict.netclass_floor_check(src)
    assert check["below_floor"] == []                  # the classes themselves are legal
    r = route_verdict.stamp_netclass_floor_check({"ok": True, "pcb_out": str(routed)}, check)
    route_verdict.stamp_routed_track_widths(r, src)
    route_verdict.stamp_routed_track_widths(r, src)
    below = r["netclass_floor_check"]["below_floor"]
    assert [(x["net"], x["value"], x["length_mm"]) for x in below] == [
        ("+5V", 0.15, 10.0), ("GND", 0.3, 3.0)]
    (w,) = r["warnings"]                               # one warning, however many runs
    assert w.startswith("routed track width: 2 run(s) on 2 net(s)")
    assert "worst: '+5V', 10 mm at 0.15 mm, class 0.5 mm" in w
    # no routed board / no project: untouched
    assert route_verdict.stamp_routed_track_widths({"ok": False}, src) == {"ok": False}
    assert route_verdict.stamp_routed_track_widths(
        {"pcb_out": str(routed)}, tmp_path / "none.kicad_pcb") == {"pcb_out": str(routed)}


def test_the_autoroute_tool_reports_a_narrow_run_the_router_left(tmp_path, monkeypatch):
    """End to end through ``tools.routing.autoroute`` with a stub router that
    hands back the input copper: the narrow +5V run reaches the result."""
    from tests import test_routing_tools_1903 as t

    b = tmp_path / "vd.kicad_pcb"
    text = t.BOARD.read_text()
    narrow = _seg(10, 100, 100, 110, 0.15, 1)      # net 1 = VIN
    b.write_text(text[:text.rstrip().rfind(")")] + narrow + ")\n")
    pro = json.loads(json.dumps(PRO))
    pro["net_settings"]["netclass_patterns"] = [{"pattern": "VIN",
                                                 "netclass": "HighCurrent_Power"}]
    b.with_suffix(".kicad_pro").write_text(json.dumps(pro))
    b.with_suffix(".kicad_dru").write_text(t.OWN_DRU)
    t.ScriptedCli.reports, t.ScriptedCli.seen = {}, []
    monkeypatch.setattr(t.coop, "diagnose_routability", lambda *a, **k: {
        "ok": True, "placement_bound": [], "failed": []})
    monkeypatch.setattr(t.orchestrator, "KiCadCli", t.ScriptedCli)
    monkeypatch.setattr(t.dsn_mod, "import_ses", lambda pcb_in, ses, pcb_out=None: {"ok": True})
    monkeypatch.setattr(t.tool, "FreeroutingJarBackend", t.StubBackend)
    out = tmp_path / "s" / "vd.routed.kicad_pcb"
    r = t.tool.autoroute(str(b), out_pcb=str(out), cooperative=False)
    (rec,) = r["netclass_floor_check"]["below_floor"]
    assert (rec["net"], rec["netclass"], rec["value"], rec["floor"], rec["segments"]) == (
        "VIN", "HighCurrent_Power", 0.15, 0.5, 1)
    assert abs(rec["length_mm"] - (90 ** 2 + 10 ** 2) ** 0.5) < 1e-3
    assert len([w for w in r["warnings"] if "'VIN'" in w]) == 1
    lib = t.orchestrator.autoroute(b, t.StubBackend(), out_pcb=out, verify=False)
    assert [x["net"] for x in lib["netclass_floor_check"]["below_floor"]] == ["VIN"]
