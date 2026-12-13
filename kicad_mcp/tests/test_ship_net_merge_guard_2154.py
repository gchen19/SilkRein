"""SR-2154 — the ship guard never ships a sheet whose KiCad netlist merges spec nets.

tps59124 under ``{pin_anchor, port_labels, power_glyph_avoid_pierce}`` (the pick
SR-2154's honest pass-2 gate made the selector take) lays R1's TRIP1 stub collinear
on the V5FILT trunk: kicad-cli merges TRIP1 + V5FILT, ``build_project`` refuses
the build (``strict_net_merge``), and no scorer kind fires — the merged component
carries one label. ``ship_lethal_guard`` now counts kicad-cli's merges as the
pseudo-kind ``spec_net_merge``, and a net-clean incumbent ships instead, whatever
it trades on the ink kinds (SR-2375 tracks the placement that draws the short).
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd import ship_lethal_guard as slg

M = slg.SPEC_NET_MERGE


def _scripted(monkeypatch, lethal_of):
    monkeypatch.setattr(slg, "shipped_lethal_kinds",
                        lambda spec, res, circuit=None: lethal_of[res])
    monkeypatch.setattr("kicad_mcp.authoring.pcb.spec_parse.parse_spec",
                        lambda spec, strict=False: None)
    calls = []

    def ship(c):
        k = "+".join(sorted(c)) or "{}"
        calls.append(k)
        return k
    return calls, ship


def test_a_net_clean_incumbent_ships_even_when_it_trades_an_ink_lethal(monkeypatch):
    _calls, ship = _scripted(monkeypatch, {"x": {M: 1},
                                           "y": {"power_glyph_on_label": 1}})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({"y": True},),
                          ship=ship) == ({"y": True}, "y")


def test_an_incumbent_that_also_merges_is_not_taken_on_the_short_alone(monkeypatch):
    _calls, ship = _scripted(monkeypatch, {"x": {M: 1}, "{}": {M: 1, "wire_on_body": 1}})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({},), ship=ship)[0] == {"x": True}


def test_an_unmeasurable_incumbent_is_not_taken_on_the_short_alone(monkeypatch):
    _calls, ship = _scripted(monkeypatch, {"x": {M: 1}, "{}": None})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({},), ship=ship)[0] == {"x": True}


def test_shipped_net_merges_reads_kicad_cli(monkeypatch, tmp_path):
    """The count is kicad-cli's ``merged`` list; an unchecked report (no
    kicad-cli) counts 0 — the oracle's absence keeps the pick."""
    import kicad_mcp.authoring.netlist_partition as np_
    spec = {"nets": [{"name": "A", "nodes": [["R1", "1"]]},
                     {"name": "B", "nodes": [["R2", "1"]]}]}
    seen = {}

    def fake(path, nets):
        seen["nets"] = [(n, list(map(tuple, nodes))) for n, nodes in nets]
        return {"checked": True, "merged": [{"spec_nets": ["A", "B"]}]}
    monkeypatch.setattr(np_, "check_netlist_partition", fake)
    assert slg.shipped_net_merges(spec, tmp_path / "s.kicad_sch") == 1
    assert seen["nets"] == [("A", [("R1", "1")]), ("B", [("R2", "1")])]
    monkeypatch.setattr(np_, "check_netlist_partition",
                        lambda p, n: {"checked": False, "reason": "no cli"})
    assert slg.shipped_net_merges(spec, tmp_path / "s.kicad_sch") == 0
