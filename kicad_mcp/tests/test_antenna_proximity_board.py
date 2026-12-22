"""``check_antenna_proximity``: what is too close to an antenna, and how far.

The board is an emitted 46 x 20 mm chip-antenna board with parts added at known
places. Its antenna copper is x 43.2..44.8, y 15.3..19.5 (4.2 x 1.6 mm land,
0.5 mm off the bottom edge) and its clearance x 42..46, y 13.5..20, so every
expected distance is a subtraction. The fixtures are boards whose antennas were
field-solved clean, and the asset tag, whose keep-out was measured by hand as
1.45 mm short.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest
from silkroute.core.analysis.pdn_parse import _parse_pcb
from silkroute.em.openems.antenna_proximity import (
    DEFAULT_LIMITS_MM,
    check_antenna_proximity,
)
from silkroute.em.openems.chip_antenna_static import emit_chip_antenna_board

FX = Path(__file__).parent / "fixtures"
ASSET_TAG = (Path(__file__).resolve().parents[2] / "experiments/asset_tag_ble_2026-07-25"
             / "boards/tag_pcb_antenna/tag_pcb_antenna.kicad_pcb")
AT18 = "2450AT18A0100001E"


def _part(ref, lib, value, at, half, pads="", layer="F"):
    x, y = at
    h, v = half
    return (f'\t(footprint "{lib}" (layer "{layer}.Cu") (uuid "{ref}") (at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))\n'
            f'\t\t(property "Value" "{value}" (at 0 0 0) (layer "F.Fab"))\n'
            f'\t\t(fp_rect (start {-h} {-v}) (end {h} {v}) (stroke (width 0.05) (type solid)) '
            f'(layer "{layer}.CrtYd"))\n{pads})\n')


def _pad(num, x, net, fn=None):
    name = {5: "LXN", 6: "XTAL_IN", 7: "USB_DP", 8: "VBUS"}[net]
    pin = f' (pinfunction "{fn}")' if fn else ""
    return (f'\t\t(pad "{num}" smd rect (at {x} 0) (size 0.4 0.4) (layers "F.Cu") '
            f'(net {net} "{name}"){pin})\n')


NETS = '\t(net 5 "LXN")\n\t(net 6 "XTAL_IN")\n\t(net 7 "USB_DP")\n\t(net 8 "VBUS")\n'


def _board(tmp_path, *items):
    pcb = tmp_path / "b.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    pcb.write_text(pcb.read_text().rstrip()[:-1] + NETS + "".join(items) + ")\n")
    return str(pcb)


def _kinds(r):
    assert r["ok"], r
    return {f["kind"]: f for f in r["findings"]}


def test_a_clean_board_is_clear(tmp_path):
    r = check_antenna_proximity(_board(tmp_path), "AE1")
    assert r["ok"] and r["verdict"] == "clear" and r["findings"] == []
    assert r["clearance"]["rect_mm"] == [42.0, 13.5, 46.0, 20.0]
    assert "vendor" in r["clearance"]["source"]
    assert r["antenna"]["feed_nets"] == ["ANT", "N1", "RF"]     # through the tee


def test_noise_sources_are_named_with_their_distance(tmp_path):
    r = check_antenna_proximity(_board(
        tmp_path,
        # right side of the courtyard at x 38.5: 43.2 - 38.5 = 4.7
        _part("L9", "Inductor_SMD:L_2520", "2.2uH", (37, 17), (1.5, 1.5), _pad(1, -1, 5)),
        _part("U9", "Package_SON:X", "TPS62840", (30, 17), (1, 1), _pad(1, 0, 5, "SW")),
        # x 34..36, y 7..9: dx 7.2, dy 6.3
        _part("Y1", "Crystal:Crystal_SMD_2016", "32MHz", (35, 8), (1, 1), _pad(1, 0.8, 6)),
        _part("J2", "Connector_USB:USB_C_Receptacle", "USB-C", (30, 17), (4.2, 3),
              _pad(1, 3, 7)),
    ), "AE1")
    k = _kinds(r)
    ind = k["switching_inductor"]
    assert (ind["item"], ind["distance_mm"], ind["severity"]) == ("L9", 4.7, "high")
    # J2's courtyard ends at x 34.2: 9.0 mm, inside the 10 mm limit but past half
    assert (k["hs_connector"]["distance_mm"], k["hs_connector"]["severity"]) == (9.0, "medium")
    # L9's pad, right edge x 36.2: 7.0
    assert (k["switch_node_copper"]["item"], k["switch_node_copper"]["distance_mm"]) == \
        ("LXN", 7.0)
    assert "crystal" not in k                               # beyond 5 mm: only reported
    assert r["nearest"]["crystal"] == {"item": "Y1",
                                       "distance_mm": round(math.hypot(7.2, 6.3), 2)}
    assert [f["severity"] for f in r["findings"]] == sorted(
        (f["severity"] for f in r["findings"]), key=("high", "medium", "low").index)
    assert r["verdict"] == "too_close"


def test_a_battery_behind_the_antenna_reads_zero(tmp_path):
    r = check_antenna_proximity(_board(tmp_path, _part(
        "BT1", "Battery:BatteryHolder_Keystone_3034", "CR2032", (38, 12), (10, 10),
        layer="B")), "AE1")
    f = _kinds(r)["battery"]
    assert (f["distance_mm"], f["side"], f["severity"]) == (0.0, "bottom", "high")


def test_a_screw_is_measured_to_its_courtyard_circle(tmp_path):
    hole = ('\t(footprint "MountingHole:MountingHole_2.2mm_M2" (layer "F.Cu") (uuid "h") '
            '(at 38 17)\n\t\t(property "Reference" "H1" (at 0 0 0) (layer "F.SilkS"))\n'
            '\t\t(fp_circle (center 0 0) (end 2.45 0) (stroke (width 0.05) (type solid)) '
            '(layer "F.CrtYd")))\n')
    f = _kinds(check_antenna_proximity(_board(tmp_path, hole), "AE1"))["screw"]
    assert f["distance_mm"] == pytest.approx(43.2 - 38 - 2.45, abs=0.01)


def test_a_coax_connector_on_the_feed_is_not_a_finding(tmp_path):
    """The same part on another net is: only the net tells them apart."""
    def board(net_id, name):
        pad = ('\t\t(pad "1" smd rect (at 0 0) (size 0.4 0.4) (layers "F.Cu") '
               f'(net {net_id} "{name}"))\n')
        return _board(tmp_path, _part("J3", "Connector_Coaxial:U.FL_Hirose", "U.FL",
                                      (39, 17), (1.3, 1.3), pad))

    ids = {n: i for i, n in _parse_pcb(Path(_board(tmp_path)))["net_names"].items()}
    assert "connector" not in _kinds(check_antenna_proximity(board(ids["RF"], "RF"), "AE1"))
    f = _kinds(check_antenna_proximity(board(8, "VBUS"), "AE1"))["connector"]
    assert f["distance_mm"] == 2.9                          # 43.2 - (39 + 1.3)


def test_foreign_copper_in_the_clearance_is_high_and_touching_it_is_not(tmp_path):
    track = ('\t(segment (start 30 14.2) (end {} 14.2) (width 0.2) (layer "B.Cu") (net 8) '
             '(uuid "t"))\n')
    r = check_antenna_proximity(_board(tmp_path, track.format(42.5)), "AE1")
    f = _kinds(r)["copper_in_clearance"]
    # end (42.5, 14.2) + 0.1 half width against the pad corner (43.2, 15.3)
    assert f["item"] == "VBUS" and f["severity"] == "high"
    assert f["distance_mm"] == pytest.approx(math.hypot(0.7, 1.1) - 0.1, abs=0.01)
    r = check_antenna_proximity(_board(tmp_path, track.format(41.9)), "AE1")   # ends at 42.0
    assert "copper_in_clearance" not in _kinds(r)


def test_an_unfilled_pour_with_no_keepout_is_found(tmp_path):
    pcb = Path(_board(tmp_path))
    text = pcb.read_text()
    a = text.index("\t(zone (net 0)")
    pcb.write_text(text[:a] + text[text.index("\t(gr_line", a):])
    f = _kinds(check_antenna_proximity(str(pcb), "AE1"))["copper_in_clearance"]
    assert f["item"] == "GND" and "nothing stops it" in f["why"]


def test_limits_can_be_replaced_and_scale_with_frequency(tmp_path):
    part = _part("L9", "Inductor_SMD:L_2520", "2.2uH", (37, 17), (1.5, 1.5))
    pcb = _board(tmp_path, part)
    f = _kinds(check_antenna_proximity(pcb, "AE1", limits={"switcher_mm": 6}))
    assert f["power_inductor"]["severity"] == "medium"          # 4.7 of 6
    assert not check_antenna_proximity(pcb, "AE1", limits={"switcher_mm": 4})["findings"]
    r = check_antenna_proximity(pcb, "AE1", f0_hz=868e6)
    # lambda 345.4 mm: a twelfth and a quarter
    assert r["limits"]["metal_mm"]["mm"] == pytest.approx(28.78, abs=0.01)
    assert r["limits"]["other_antenna_mm"]["mm"] == pytest.approx(86.35, abs=0.01)
    assert all("rule of thumb" in v["source"] for v in r["limits"].values())


@pytest.mark.parametrize(("kw", "word"), [
    ({"limits": {"battery": 5}}, "battery"),
    ({"limits": {"metal_mm": -1}}, "metal_mm"),
    ({"limits": {"metal_mm": True}}, "metal_mm"),
    ({"limits": [5]}, "object"),
    ({"mpn": "NOPE"}, "find_antennas"),
    ({"f0_hz": 2.45}, "Hz"),
    ({"antenna_ref": "AE7"}, "AE7"),
    ({"pcb_path": "missing.kicad_pcb"}, "does not exist"),
])
def test_bad_input_is_refused_by_name(tmp_path, kw, word):
    r = check_antenna_proximity(**{"pcb_path": _board(tmp_path), "antenna_ref": "AE1", **kw})
    assert r["ok"] is False and word in r["error"]


@pytest.mark.parametrize("board", ["openems_2442/ble_ifa", "openems_2624/lora_matched",
                                   "openems_2624/wifi5_matched"])
def test_the_field_solved_ifa_fixtures_are_clear(board):
    """Their short-circuit via and ground edge touch the clearance by design."""
    r = check_antenna_proximity(str(FX / f"{board}.kicad_pcb"), "AE1", f0_hz=2.45e9)
    assert r["verdict"] == "clear" and "footprint's own" in r["clearance"]["source"]


@pytest.mark.skipif(not ASSET_TAG.exists(), reason="asset tag board absent")
def test_the_asset_tags_short_keepout_lets_the_pour_in():
    """``test_antenna_keepout_gen`` pins the same defect as 1.45 mm short in +x:
    the area ends at x 18.6 and the vendor outline at 20.05."""
    k = _kinds(check_antenna_proximity(str(ASSET_TAG), "E1", f0_hz=2.45e9))
    f = k["copper_in_clearance"]
    assert f["item"] == "GND" and f["copper"] == "pour" and f["at_mm"][0] == 18.6
    assert k["battery"]["item"] == "BT1" and k["battery"]["side"] == "bottom"


def test_the_docstring_fits_and_names_every_limit():
    doc = check_antenna_proximity.__doc__
    assert len(doc) < 2000 and all(k in doc for k in DEFAULT_LIMITS_MM)


# --- what a review broke ------------------------------------------------------

@pytest.mark.parametrize("deg", [45, 135, 225])
def test_a_turned_courtyard_keeps_its_width(tmp_path, deg):
    """A 6 mm square on a corner reaches 3 * sqrt(2) = 4.243 from its centre at
    x 30; two opposite corners of it alone read a box with no width."""
    part = _part("L9", "Inductor_SMD:L_6060", "2.2uH", (30, 17), (3, 3)).replace(
        "(at 30 17)", f"(at 30 17 {deg})")
    f = _kinds(check_antenna_proximity(_board(tmp_path, part), "AE1",
                                       limits={"switcher_mm": 14}))["power_inductor"]
    assert f["distance_mm"] == pytest.approx(43.2 - 30 - 3 * math.sqrt(2), abs=0.01)


def test_a_supply_behind_a_bias_inductor_is_not_the_feed(tmp_path):
    """An active antenna's bias tee joins ANT to VCC: the battery on VCC and the
    supply track in the clearance were both excused as "the feed"."""
    ant = next(i for i, n in _parse_pcb(Path(_board(tmp_path)))["net_names"].items()
               if n == "ANT")

    def pad(num, x, i, net):
        return (f'\t\t(pad "{num}" smd rect (at {x} 0) (size 0.4 0.4) (layers "F.Cu") '
                f'(net {i} "{net}"))\n')
    k = _kinds(check_antenna_proximity(_board(
        tmp_path, '\t(net 9 "VDD_3V3")\n',
        _part("L5", "Inductor_SMD:L_0402", "33nH", (41, 16), (0.6, 0.3),
              pad(1, 0.4, ant, "ANT") + pad(2, -0.4, 9, "VDD_3V3")),
        _part("BT1", "Battery:X", "CR2032", (36, 17), (3, 3), pad(1, 0, 9, "VDD_3V3")),
        '\t(segment (start 30 14.2) (end 42.5 14.2) (width 0.2) (layer "B.Cu") (net 9) '
        '(uuid "t"))\n'), "AE1"))
    assert k["copper_in_clearance"]["item"] == "VDD_3V3"
    assert k["battery"]["distance_mm"] == 4.2                  # 43.2 - 39


def test_a_ground_terminals_strap_is_not_an_intruder(tmp_path):
    """TSA5NA2K2G45NS001T's pad 2 is GND, so a ground track must enter."""
    pcb = tmp_path / "g.kicad_pcb"
    b = emit_chip_antenna_board("TSA5NA2K2G45NS001T", pcb, position="edge", matching=False)
    (x, y), net = b["chip"]["centre"], next(
        i for i, n in _parse_pcb(pcb)["net_names"].items() if n == "GND")
    pcb.write_text(pcb.read_text().rstrip()[:-1] + (
        f'\t(segment (start {x} {y + 1.7}) (end {x + 4} {y + 1.7}) (width 0.3) '
        f'(layer "F.Cu") (net {net}) (uuid "g"))\n)\n'))
    r = check_antenna_proximity(str(pcb), "AE1")
    assert r["verdict"] == "clear" and "ground terminal" in r["warnings"][0]


@pytest.mark.parametrize(("ref", "lib", "value", "kind", "severity"), [
    ("R1", "Resistor_SMD:R_0402", "CR0402-FX-1002", None, None),
    ("U3", "Package_SO:SOIC-8", "Motor driver", None, None),
    ("L9", "Inductor_SMD:L_2520", "10uH 2A", "power_inductor", "high"),
    ("L9", "Inductor_SMD:L_2520", "SRP4020-2R2M", "inductor_value_unknown", "low"),
    ("L9", "Inductor_SMD:L_0402", "3.9nH", None, None),
    ("L9", "Inductor_SMD:L_0402", "10", "inductor_value_unknown", "low"),
    ("Y2", "Crystal:Crystal_SMD_3215", "32.768k", "crystal", "low"),
    ("USB1", "easyeda2kicad:TYPE-C-SMD", "TYPE-C-31-M-12", "hs_connector", "high"),
    ("U4", "RF_Module:ESP32-C3-WROOM-02", "ESP32-C3", "rf_module", "low"),
])
def test_a_part_is_what_its_fields_say(tmp_path, ref, lib, value, kind, severity):
    r = check_antenna_proximity(
        _board(tmp_path, _part(ref, lib, value, (39, 17), (0.5, 0.5))), "AE1")
    assert [(f["kind"], f["severity"]) for f in r["findings"]] == (
        [(kind, severity)] if kind else [])


def test_a_clearance_the_board_cannot_hold_is_not_clear(tmp_path):
    """PA.710.A needs 45 x 13 mm; the board is 46 x 20 with the chip upright."""
    r = check_antenna_proximity(_board(tmp_path), "AE1", mpn="PA.710.A")
    assert r["verdict"] == "too_close"
    assert _kinds(r)["clearance_not_placed"]["severity"] == "high"
    assert any("land mismatch" in w for w in r["warnings"])


def test_the_wavelength_does_not_size_a_coils_surroundings(tmp_path):
    pcb = _board(tmp_path)
    r = check_antenna_proximity(pcb, "AE1", f0_hz=13.56e6)
    assert r["limits"]["other_antenna_mm"]["mm"] == 30.0        # not 5.5 m
    assert any("coil" in w for w in r["warnings"])
    assert any("outside the bands" in w for w in r["warnings"])


@pytest.mark.parametrize("text", ["", "not a board", "(kicad_pcb (version 1)", "(module x)"])
def test_a_file_that_is_no_board_is_refused(tmp_path, text):
    p = tmp_path / "x.kicad_pcb"
    p.write_text(text)
    r = check_antenna_proximity(str(p), "AE1")
    assert r["ok"] is False and "could not be read" in r["error"]


def test_a_module_is_not_an_antenna(tmp_path):
    pads = "".join(f'\t\t(pad "{i}" smd rect (at {i * 0.1} 0) (size 0.05 0.4) (layers "F.Cu") '
                   f'(net {20 + i} "GPIO{i}"))\n' for i in range(5))
    nets = "".join(f'\t(net {20 + i} "GPIO{i}")\n' for i in range(5))
    r = check_antenna_proximity(
        _board(tmp_path, nets, _part("U1", "M:MOD", "MOD", (20, 10), (5, 5), pads)), "U1")
    assert r["ok"] is False and "module" in r["error"]
