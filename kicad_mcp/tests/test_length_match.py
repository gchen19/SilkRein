"""Phase 16 Thread C — length / skew matching.

Diff pairs and parallel buses must route to equal length. The match becomes an
enforceable routing constraint: a KiCad ``.kicad_dru`` ``skew`` rule over the
group (KiCad ``pcb drc`` flags ``skew_out_of_range`` — verified).
``build_project(length_match=True)`` writes the rules; diff pairs auto-group from
12a's ``diff_partner``, buses from an explicit ``bus_groups``.

Caveat (validated against the propagation-delay model): a physical-length (mm)
skew budget is a *delay* budget only when the matched nets share a layer (same
εeff). Diff pairs are coupled/same-layer ⇒ mm-skew is delay-accurate; a bus that
changes layers needs the delay-accurate post-route ``analyze_length_match``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.circuit_to_netgraph import circuit_to_netgraph
from kicad_mcp.analysis.annotate import annotate
from kicad_mcp.analysis.layout_rules import (
    derive_length_match_rules, length_match_dru_rules, render_kicad_dru,
)
from kicad_mcp.analysis.impedance import (
    microstrip_eps_eff, propagation_delay_ps_per_mm,
)
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def _graph(nets, parts=None):
    parts = parts or [
        {"ref": f"R{i}", "value": "1k", "footprint": "0402", "symbol": "Device:R"}
        for i in range(1, 9)
    ]
    g = circuit_to_netgraph(parse_spec({"parts": parts, "nets": nets}))
    annotate(g)
    return g


# --- grouping --------------------------------------------------------------

def test_diff_pair_auto_grouped_once():
    g = _graph([
        {"name": "USB_DP", "nodes": [["R1", "1"], ["R2", "1"]]},
        {"name": "USB_DM", "nodes": [["R3", "1"], ["R4", "1"]]},
        {"name": "DATA0", "nodes": [["R5", "1"], ["R6", "1"]]},
    ])
    rules = derive_length_match_rules(g, diff_skew_mm=0.1)
    assert len(rules) == 1                                   # one rule per pair
    assert sorted(rules[0].nets) == ["USB_DM", "USB_DP"]
    assert rules[0].skew_mm == 0.1


def test_explicit_bus_group():
    # SR-582: one pad is on exactly one net — each bus lane gets its own
    # receiver pad instead of all four landing on R8.2.
    g = _graph([{"name": f"D{i}", "nodes": [[f"R{i+1}", "1"], [f"R{i+5}", "1"]]}
                for i in range(4)])
    rules = derive_length_match_rules(
        g, bus_groups={"DBUS": ["D0", "D1", "D2", "D3"]}, bus_skew_mm=0.5)
    bus = [r for r in rules if r.name == "bus_DBUS"]
    assert bus and bus[0].nets == ["D0", "D1", "D2", "D3"] and bus[0].skew_mm == 0.5


def test_group_of_one_skipped():
    g = _graph([{"name": "D0", "nodes": [["R1", "1"], ["R2", "1"]]}])
    assert derive_length_match_rules(g, bus_groups={"x": ["D0"]}) == []


# --- .kicad_dru rendering --------------------------------------------------

def test_length_match_dru_format():
    from kicad_mcp.analysis.layout_rules import LengthMatchRule
    blocks = length_match_dru_rules([LengthMatchRule("dp_A_B", ["A", "B"], 0.1)])
    joined = "\n".join(blocks)
    assert "A.NetName == 'A' || A.NetName == 'B'" in joined
    assert "(constraint skew (max 0.1mm))" in joined


# --- KiCad enforces the skew rule (the proof it gates routing) --------------

def _diff_board(path: Path, dm_len_mm: float):
    """USB_DP routed 20 mm; USB_DM routed ``dm_len_mm``."""
    path.write_text(
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"t\")\n"
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        "\t(layers (0 \"F.Cu\" signal) (31 \"B.Cu\" signal) (44 \"Edge.Cuts\" user))\n"
        "\t(net 0 \"\")\n\t(net 1 \"USB_DP\")\n\t(net 2 \"USB_DM\")\n"
        "\t(segment (start 5 5) (end 25 5) (width 0.2) (layer \"F.Cu\") (net 1)"
        " (uuid \"00000000-0000-0000-0000-000000000001\"))\n"
        f"\t(segment (start 5 8) (end {5 + dm_len_mm} 8) (width 0.2) (layer \"F.Cu\") (net 2)"
        " (uuid \"00000000-0000-0000-0000-000000000002\"))\n"
        "\t(gr_rect (start 0 0) (end 40 20) (stroke (width 0.1) (type solid)) (layer \"Edge.Cuts\"))\n)\n")
    return path


def _skew_dru(path: Path):
    from kicad_mcp.analysis.layout_rules import LengthMatchRule
    path.write_text(render_kicad_dru(length_match_dru_rules(
        [LengthMatchRule("dp_USB", ["USB_DP", "USB_DM"], 1.0)])))


def test_skew_rule_enforced(cli: KiCadCli, tmp_path: Path):
    pcb = _diff_board(tmp_path / "b.kicad_pcb", dm_len_mm=10.0)  # 10 mm skew
    _skew_dru(tmp_path / "b.kicad_dru")
    r = cli.drc(pcb, report_path=tmp_path / "d.json", schematic_parity=False,
                allow_builtin_rules=True)
    assert any(v["type"] == "skew_out_of_range" for v in r.report["violations"])


def test_matched_lengths_pass(cli: KiCadCli, tmp_path: Path):
    pcb = _diff_board(tmp_path / "b.kicad_pcb", dm_len_mm=20.0)  # equal length
    _skew_dru(tmp_path / "b.kicad_dru")
    r = cli.drc(pcb, report_path=tmp_path / "d.json", schematic_parity=False,
                allow_builtin_rules=True)
    assert not any(v["type"] == "skew_out_of_range" for v in r.report["violations"])


# --- the delay caveat (validated vs the propagation-delay model) ------------

def test_equal_length_is_not_equal_delay_across_layers():
    """A microstrip and a stripline of equal length have different delays
    (different εeff), so a mm-skew budget is delay-accurate only same-layer."""
    eps_r = 4.5
    ms = propagation_delay_ps_per_mm(microstrip_eps_eff(0.2, 0.2, eps_r))
    sl = propagation_delay_ps_per_mm(eps_r)            # stripline εeff = εr
    assert sl > ms                                     # buried trace is slower
    # 20 mm of each → a real delay skew despite zero length skew
    assert (sl - ms) * 20.0 > 5.0                      # > 5 ps over 20 mm


# --- build_project wiring --------------------------------------------------

# SR-1729: these builds used to pass ``parse_spec(...)`` and rode ``engine="auto"``'s SILENT
# fallback to the legacy schematic writer. Only the board side matters here, so they are
# ``schematic=False`` builds of the dict now — sub-second, no schematic engine at all.
def _spec():
    return {
        "parts": [
            {"ref": "J1", "value": "usb", "footprint": "0805", "symbol": "Device:R"},
            {"ref": "U1", "value": "mcu", "footprint": "0805", "symbol": "Device:R"},
        ],
        "nets": [
            {"name": "USB_DP", "nodes": [["J1", "1"], ["U1", "1"]]},
            {"name": "USB_DM", "nodes": [["J1", "2"], ["U1", "2"]]},
        ],
        "board": {"layers": 2, "size_mm": [30.0, 20.0]},
    }


def test_build_project_writes_length_match(tmp_path: Path):
    res = build_project(_spec(), tmp_path, project_name="amp", schematic=False,
                        length_match=True)
    dru = tmp_path / "amp.kicad_dru"
    assert dru.exists() and res["files"]["dru"] == str(dru)
    text = dru.read_text()
    assert "(constraint skew (max" in text
    assert "USB_DP" in text and "USB_DM" in text


def test_build_project_default_no_length_match(tmp_path: Path):
    build_project(_spec(), tmp_path, project_name="amp", schematic=False)
    assert not (tmp_path / "amp.kicad_dru").exists()
