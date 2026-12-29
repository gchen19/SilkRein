"""SR-544 / SR-546 — a declared impedance width must reach the router and DRC.

``board.impedance_targets`` back-solved the stackup and was then dropped.
Freerouting routed the one net whose width was explicitly specified at the
board default:

    (segment (start 32.66 8.9) (end 29.5 8.9) (width 0.25) … (net "RF_FEED"))

0.25 mm where 0.90 mm was declared — roughly 116 Ω into a 50 Ω antenna, on a
feed ~λ/4 at 2.45 GHz in FR4 — and the board still reported 0 DRC errors
because no rule checked width against the impedance intent.

SR-546 is the geometry that makes the width usable: 0.90 mm can never leave a
0.65 mm-pitch pad, so a neck at the escape must be legal without being a
licence to route the whole net narrow.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.analysis.layout_rules import (
    ImpedanceWidthRule,
    check_impedance_widths,
    impedance_rules_from_dru,
    impedance_width_dru_rules,
    impedance_width_rules_from_board,
    render_kicad_dru,
)
from kicad_mcp.authoring import build_project
from kicad_mcp.autorouter.dsn_si import augment_dsn_text


_RULE = ImpedanceWidthRule(net="RF_FEED", z0_ohm=50.0, width_mm=0.90,
                           pad_width_mm=0.30, taper_len_mm=1.20)


def test_dru_min_is_the_neck_and_max_is_the_target():
    """SR-546: the ``min`` must be the neck, or a legal pad escape is flagged as
    a width violation; the ``max`` must be the target, or a default-width
    route passes silently — which is SR-544."""
    (block,) = impedance_width_dru_rules([_RULE])
    assert "A.NetName == 'RF_FEED'" in block
    assert "(min 0.3mm)" in block
    assert "(opt 0.9mm)" in block
    assert "(max 0.9mm)" in block


def test_no_neck_declared_means_no_taper_allowed():
    (block,) = impedance_width_dru_rules(
        [ImpedanceWidthRule(net="CLK", z0_ohm=50.0, width_mm=0.2)])
    assert "(min 0.2mm)" in block


def test_dru_round_trips(tmp_path):
    """The DRU is the board's durable record of routing intent — a tool handed
    only a .kicad_pcb has to be able to recover it."""
    dru = tmp_path / "b.kicad_dru"
    dru.write_text(render_kicad_dru(impedance_width_dru_rules([_RULE])))
    (back,) = impedance_rules_from_dru(dru)
    assert back.net == "RF_FEED"
    assert back.width_mm == pytest.approx(0.90)
    assert back.pad_width_mm == pytest.approx(0.30)


def test_missing_dru_is_not_an_error(tmp_path):
    assert impedance_rules_from_dru(tmp_path / "nope.kicad_dru") == []


def test_dsn_gets_a_per_net_class_at_the_declared_width():
    dsn = (
        '(pcb board (resolution um 10) (unit um)\n'
        '  (structure (via "Via[0-1]_600:300_um")\n'
        '    (rule (width 250) (clearance 150)))\n'
        '  (network (class kicad_default "" RF_FEED GND\n'
        '      (rule (width 250) (clearance 150))))\n'
        '  (wiring ))\n'
    )
    out = augment_dsn_text(dsn, impedance_widths=[_RULE])
    # 0.90 mm at (resolution um) = 900.
    assert "(rule (width 900)" in out
    assert "(class z_RF_FEED RF_FEED" in out
    # A Specctra net belongs to exactly one class — leaving RF_FEED in
    # kicad_default means the router keeps the default width and the injected
    # rule is never consulted.
    default_line = next(ln for ln in out.splitlines()
                        if "(class kicad_default" in ln)
    assert "RF_FEED" not in default_line
    assert "GND" in default_line


def test_dsn_default_off_is_byte_identical():
    dsn = "(pcb board (structure ) (network ) (wiring ))\n"
    assert augment_dsn_text(dsn) == dsn
    assert augment_dsn_text(dsn, impedance_widths=[]) == dsn


def test_post_route_check_catches_the_default_width(tmp_path):
    """The audit that would have caught the original failure."""
    pcb = tmp_path / "b.kicad_pcb"
    pcb.with_suffix(".kicad_dru").write_text(
        render_kicad_dru(impedance_width_dru_rules([_RULE])))
    pcb.write_text(
        '(net 3 "RF_FEED")\n'
        # what Freerouting actually produced: the board default
        '(segment (start 32.66 8.9) (end 29.5 8.9) (width 0.25) '
        '(layer "F.Cu") (net 3))\n'
    )
    res = check_impedance_widths(pcb)
    assert res["ok"] is False
    assert res["mismatched_nets"] == ["RF_FEED"]
    assert res["nets"][0]["off_target_widths_mm"] == [0.25]


def test_post_route_check_accepts_target_and_neck(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.with_suffix(".kicad_dru").write_text(
        render_kicad_dru(impedance_width_dru_rules([_RULE])))
    pcb.write_text(
        '(net 3 "RF_FEED")\n'
        '(segment (start 32.66 8.9) (end 31.5 8.9) (width 0.3) '
        '(layer "F.Cu") (net 3))\n'          # the SR-546 pad escape
        '(segment (start 31.5 8.9) (end 20.0 8.9) (width 0.9) '
        '(layer "F.Cu") (net 3))\n'          # the 50 ohm run
    )
    res = check_impedance_widths(pcb)
    assert res["ok"] is True, res["nets"]


def test_unrouted_net_is_reported_but_not_a_mismatch(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.with_suffix(".kicad_dru").write_text(
        render_kicad_dru(impedance_width_dru_rules([_RULE])))
    pcb.write_text('(net 3 "RF_FEED")\n')
    res = check_impedance_widths(pcb)
    assert res["ok"] is True
    assert res["nets"][0]["segments"] == 0


def test_neck_is_derived_from_pad_geometry_when_not_declared():
    """SR-546's default: the pad is right there, so the author shouldn't have to
    compute the neck by hand."""
    class _Board:
        controlled_impedance = True
        impedance_targets = [{"net": "RF_FEED", "z0": 50, "width_mm": 0.90}]

    # 0402's narrow pad dimension is 0.54 mm — narrower than the 0.90 target.
    rules = impedance_width_rules_from_board(
        _Board(), None, pad_neck_for=lambda net: 0.54)
    assert rules[0].pad_width_mm == pytest.approx(0.54)
    assert rules[0].min_width_mm == pytest.approx(0.54)

    # A pad WIDER than the trace needs no taper.
    rules = impedance_width_rules_from_board(
        _Board(), None, pad_neck_for=lambda net: 1.5)
    assert rules[0].pad_width_mm is None


_IMPEDANCE_SPEC = {
    "parts": [
        {"ref": "U1", "value": "MOD", "footprint": "QFN-16",
         "at_mm": [120, 100]},
        {"ref": "E1", "value": "ANT", "footprint": "0402",
         "at_mm": [140, 100]},
    ],
    "nets": [
        {"name": "RF_FEED", "nodes": [["U1", "1"], ["E1", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["E1", "2"]]},
    ],
    "board": {
        "layers": 2, "size_mm": [40, 30],
        "controlled_impedance": True,
        "target_thickness_mm": 0.6,
        "impedance_targets": [
            {"net": "RF_FEED", "z0": 50, "width_mm": 0.90,
             "pad_width_mm": 0.30, "taper_len_mm": 1.20},
        ],
    },
}


def test_build_project_emits_the_netclass_and_the_dru(tmp_path):
    """End to end: the emitted project must carry the width in BOTH places —
    the net class (which is what KiCad's DSN export hands the router) and the
    DRU (which is what kicad-cli DRC enforces)."""
    res = build_project(spec=_IMPEDANCE_SPEC, out_dir=str(tmp_path),
                        project_name="rf")
    pro = json.loads((tmp_path / "rf.kicad_pro").read_text())
    classes = {c["name"]: c for c in pro["net_settings"]["classes"]}
    imp = [n for n in classes if n.startswith("Z50")]
    assert imp, f"no impedance net class emitted; got {sorted(classes)}"
    # 0.96 mm is 50 ohm on this stackup; the 0.90 mm asked for is not used (#831)
    assert classes[imp[0]]["track_width"] == pytest.approx(0.96)
    assert any("width_mm 0.9 is not used" in w for w in res["warnings"])
    patterns = {p["pattern"]: p["netclass"]
                for p in pro["net_settings"]["netclass_patterns"]}
    assert patterns.get("RF_FEED") == imp[0], (
        "RF_FEED must match exactly one class or the width is ambiguous"
    )

    dru = res["files"].get("dru")
    assert dru, "impedance targets must emit a .kicad_dru even with no SI rules"
    recovered = {r.net: r for r in impedance_rules_from_dru(dru)}
    assert recovered["RF_FEED"].width_mm == pytest.approx(0.96)
    assert recovered["RF_FEED"].pad_width_mm == pytest.approx(0.30)
