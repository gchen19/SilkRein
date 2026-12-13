"""SR-2886 — the consumers SR-2554 left on their own copper / dielectric numbers now
read the board's stackup.

Each test builds a board whose stackup is NOT the default and checks the number
the consumer reports against the arithmetic on that stackup; on main the same
call returned the default-stack number.
"""
from __future__ import annotations

from kicad_mcp.analysis.layout_rules_classes import _width_tier
from kicad_mcp.analysis.pdn import trace_min_width_mm
from kicad_mcp.authoring import _board_net_settings
from kicad_mcp.authoring.pcb_writer import parse_spec

# --- item 1: current-driven net-class width reads the board's copper ----------


def _current_spec(board: dict):
    return parse_spec({
        "parts": [{"ref": "U1", "value": "reg", "footprint": "SOIC-8"},
                  {"ref": "J1", "value": "in", "footprint": "0805"}],
        "nets": [{"name": "+VSOLAR_IN", "nodes": [["J1", "1"], ["U1", "1"]],
                  "current_a": 5.0},
                 {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"]]}],
        "board": board,
    })


def _current_class_width(board: dict) -> float:
    ns = _board_net_settings(_current_spec(board))
    pat = next(p for p in ns["netclass_patterns"] if p["pattern"] == "+VSOLAR_IN")
    cls = next(c for c in ns["classes"] if c["name"] == pat["netclass"])
    return cls["track_width"]


def test_two_oz_board_sizes_current_width_on_two_oz():
    """5 A at ΔT ≤ 10 °C on an outer layer: IPC-2221 needs a cross-section of
    (I / (k ΔT^0.44))^(1/0.725) mil², so the width scales as 1/thickness —
    2 oz (70 µm) copper needs half the 1 oz width. Main sized every board on
    35 µm, so a 2 oz board got the 1 oz width."""
    w_1oz = trace_min_width_mm(5.0, copper_thickness_m=35e-6, external=True)
    w_2oz = trace_min_width_mm(5.0, copper_thickness_m=70e-6, external=True)
    assert abs(w_2oz - w_1oz / 2) < 1e-9, (w_1oz, w_2oz)
    want_2oz = _width_tier(w_2oz)
    want_1oz = _width_tier(w_1oz)
    assert want_2oz < want_1oz               # the tiers do separate them
    got = _current_class_width({"size_mm": [40.0, 30.0], "copper_weight_oz": 2})
    assert abs(got - want_2oz) < 1e-9, (got, want_2oz, want_1oz)


def test_default_board_current_width_unchanged():
    """1 oz board ⇒ exactly the width derived on the old 35e-6 constant."""
    want = _width_tier(trace_min_width_mm(5.0, copper_thickness_m=35e-6,
                                          external=True))
    assert abs(_current_class_width({"size_mm": [40.0, 30.0]}) - want) < 1e-9


# --- item 2 (+ acceptance item 10): openEMS microstrip height per signal layer --

_ASYM_STACKUP = """\t(setup
\t\t(stackup
\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))
\t\t\t(layer "dielectric 1" (type "prepreg") (thickness 0.2) (material "FR4")
\t\t\t\t(epsilon_r 3.5) (loss_tangent 0.02))
\t\t\t(layer "In1.Cu" (type "copper") (thickness 0.035))
\t\t\t(layer "dielectric 2" (type "core") (thickness 1.0) (material "FR4")
\t\t\t\t(epsilon_r 4.2) (loss_tangent 0.02))
\t\t\t(layer "In2.Cu" (type "copper") (thickness 0.035))
\t\t\t(layer "dielectric 3" (type "prepreg") (thickness 0.36) (material "FR4")
\t\t\t\t(epsilon_r 3.8) (loss_tangent 0.02))
\t\t\t(layer "B.Cu" (type "copper") (thickness 0.07))
\t\t)
\t)
"""


def _asym_board(path, signal_layer: str):
    """4 copper layers, an asymmetric stack: 0.2 mm εr 3.5 under F.Cu, 0.36 mm
    εr 3.8 over B.Cu (2 oz), and one straight SIG trace on ``signal_layer``."""
    text = (
        '(kicad_pcb\n\t(version 20241229)\n\t(generator "t")\n'
        "\t(general (thickness 1.77))\n\t(paper \"A4\")\n"
        '\t(layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) '
        '(2 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
        + _ASYM_STACKUP
        + '\t(net 0 "")\n\t(net 1 "GND")\n\t(net 2 "SIG")\n'
          '\t(net 3 "DP")\n\t(net 4 "DN")\n'
        + "".join(
            f'\t(segment (start 100 {y}) (end 120 {y}) (width 0.3) '
            f'(layer "{signal_layer}") (net {n}) '
            f'(uuid "00000000-0000-0000-0000-00000000000{n}"))\n'
            for n, y in ((2, 60), (3, 45), (4, 45.6)))
        + '\t(gr_rect (start 90 40) (end 130 70) (layer "Edge.Cuts") '
          '(uuid "00000000-0000-0000-0000-000000000005"))\n'
        + ")\n")
    path.write_text(text)
    return path


def _impedance_geometry(pcb):
    from kicad_mcp.analysis.impedance import analyze_impedance
    sig = next(n for n in analyze_impedance(pcb)["nets"] if n["net"] == "SIG")
    return sig["eps_r"], sig["height_mm"]


def test_openems_bottom_layer_microstrip_uses_its_own_dielectric(tmp_path):
    """A B.Cu strip sits over the 0.36 mm εr 3.8 prepreg next to it. Main took
    the thinnest dielectric anywhere — the 0.2 mm εr 3.5 prepreg under F.Cu, on
    the other side of the board — and the top (1 oz) copper for a 2 oz layer."""
    from kicad_mcp.openems.run_board import _copper_thickness_mm, _extract_microstrip
    pcb = _asym_board(tmp_path / "b.kicad_pcb", "B.Cu")
    geom = _extract_microstrip(pcb, "SIG")
    assert geom["signal_layer"] == "B.Cu"
    assert (geom["eps_r"], geom["h_mm"]) == (3.8, 0.36)
    assert _copper_thickness_mm(pcb, "B.Cu") == 0.07
    # acceptance (SR-2886 item 10): openEMS and analyze_impedance agree
    assert (geom["eps_r"], geom["h_mm"]) == _impedance_geometry(pcb)


def test_openems_top_layer_microstrip_on_four_layers_agrees(tmp_path):
    from kicad_mcp.openems.run_board import _copper_thickness_mm, _extract_microstrip
    pcb = _asym_board(tmp_path / "f.kicad_pcb", "F.Cu")
    geom = _extract_microstrip(pcb, "SIG")
    assert (geom["eps_r"], geom["h_mm"]) == (3.5, 0.2) == _impedance_geometry(pcb)
    assert _copper_thickness_mm(pcb, "F.Cu") == 0.035


def test_dielectric_gap_without_a_layer_keeps_the_thinnest_rule(tmp_path):
    from kicad_mcp.openems.run_board import _dielectric_gap
    pcb = _asym_board(tmp_path / "b.kicad_pcb", "B.Cu")
    assert _dielectric_gap(pcb) == (3.5, 0.2)
    assert _dielectric_gap(pcb, "In1.Cu") == (3.5, 0.2)   # buried: not a microstrip


def test_openems_coupled_pair_on_bottom_layer_uses_its_own_dielectric(tmp_path):
    from kicad_mcp.openems.run_coupled import _extract_coupled_lines
    geom = _extract_coupled_lines(_asym_board(tmp_path / "b.kicad_pcb", "B.Cu"))
    assert geom["kind"] == "microstrip" and geom["signal_layer"] == "B.Cu"
    assert (geom["eps_r"], geom["h_mm"]) == (3.8, 0.36)
