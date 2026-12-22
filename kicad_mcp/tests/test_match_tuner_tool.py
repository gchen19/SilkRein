"""The matching tools as an agent calls them: the bench loop on a u.FL board,
the reference plane, the verdicts, and what is refused."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
import pytest
from silkroute.analysis.authoring.touchstone import read_touchstone, write_touchstone, z_to_s
from silkroute.em.openems import match_tuner as mt
from silkroute.em.openems.antenna_gate import write_zin_sidecar
from silkroute.em.openems.match_tool import (
    antenna_to_touchstone,
    apply_antenna_match,
    find_match_network,
    tune_antenna_match,
)

BLE = [[2.4e9, 2.4835e9]]
F = np.linspace(2.0e9, 3.0e9, 201)


def rlc(r, q, f_res, f=F):
    return r + 1j * r * q * (f / f_res - f_res / f)


def as_sweep(z, f=F):
    return {"freq_hz": f.tolist(), "re": z.real.tolist(), "im": z.imag.tolist()}


def _fp(ref, value, pads, attr="\t\t(attr smd)\n", props=""):
    rows = "".join(f'\t\t(pad "{n}" smd rect (at {k} 0) (size 0.5 0.5) (layers "F.Cu")'
                   + (f' (net "{net}")' if net else "") + ")\n"
                   for k, (n, net) in enumerate(pads))
    return (f'\t(footprint "lib:{ref}"\n\t\t(layer "F.Cu")\n\t\t(at 10 10)\n'
            f'\t\t(property "Reference" "{ref}"\n\t\t\t(at 0 0 0)\n\t\t)\n'
            f'\t\t(property "Value" "{value}"\n\t\t\t(at 0 1 0)\n\t\t)\n{props}{attr}{rows}\t)\n')


def ufl_board(tmp_path, *extra, c1="DNP", l1="0R", c2="DNP", attr="\t\t(attr smd)\n", props=""):
    """U1 → pi (C1, L1, C2) → J1, in KiCad 10's own net dialect."""
    text = ('(kicad_pcb\n\t(version 20241229)\n\t(generator "pcbnew")\n'
            '\t(layers\n\t\t(0 "F.Cu" signal)\n\t\t(2 "B.Cu" signal)\n\t)\n'
            + _fp("U1", "radio", [("1", "RF"), ("2", "GND"), ("3", "VDD")])
            + _fp("C1", c1, [("1", "RF"), ("2", "GND")], attr, props)
            + _fp("L1", l1, [("1", "RF"), ("2", "ANT")], attr)
            + _fp("C2", c2, [("1", "ANT"), ("2", "GND")], attr)
            + _fp("J1", "U.FL", [("1", "ANT"), ("2", "GND"), ("2", "GND")])
            + "".join(extra) + ")\n")
    path = tmp_path / "ufl.kicad_pcb"
    path.write_text(text)
    return path


# --- the bench loop -------------------------------------------------------------

def test_measure_find_tune_apply_and_measure_again(tmp_path):
    pcb = ufl_board(tmp_path)
    found = find_match_network(str(pcb), "J1")
    assert found["topology"] == "pi" and found["source"] == {"net": "RF", "parts": ["U1"]}
    assert {s: r["ref"] for s, r in found["slots"].items()} == {
        "shunt_source": "C1", "series": "L1", "shunt_antenna": "C2"}
    s1p = tmp_path / "ant.s1p"
    write_touchstone(s1p, F, z_to_s(rlc(18.0, 9.0, 2.62e9), 50.0), fmt="DB", unit="MHZ")

    out = tune_antenna_match(str(s1p), BLE, pcb_path=str(pcb), antenna_ref="J1",
                             out_s1p=str(tmp_path / "want.s1p"))
    assert out["ok"], out
    assert out["verdict"] == "match_meets_bar" and out["topology"] == "pi"
    assert out["bypass"]["s11_worst_db"] > -10 >= out["best"]["s11_worst_db"]
    assert out["improvement_db"] > 0.5 and out["wall_s"] < 5.0
    assert out["best"]["refs"] == {"shunt_source": "C1", "series": "L1", "shunt_antenna": "C2"}

    done = apply_antenna_match(str(pcb), out["best"]["values"], antenna_ref="J1")
    assert done["ok"] and "schematic still has the old values" in done["warnings"][0]
    again = find_match_network(done["path"], "J1")
    assert again["installed"] == out["best"]["values"]

    # Measuring the fitted board and telling the tool what is on it gives the
    # antenna back, so the same answer.
    second = tune_antenna_match(str(tmp_path / "want.s1p"), BLE, pcb_path=done["path"],
                                antenna_ref="J1", installed="board")
    assert second["best"]["values"] == out["best"]["values"]
    assert second["antenna"]["z_at_band_centres_ohm"][0] == pytest.approx(
        out["antenna"]["z_at_band_centres_ohm"][0], abs=0.02)


def test_a_recorded_solve_is_read_from_the_board_and_exported(tmp_path):
    pcb = ufl_board(tmp_path)
    z = rlc(18.0, 9.0, 2.62e9)
    assert "openems_antenna_gate" in tune_antenna_match(str(pcb), BLE, antenna_ref="J1")["error"]
    write_zin_sidecar(pcb, "J1", as_sweep(z), z0=50.0)
    out = tune_antenna_match(str(pcb), BLE, antenna_ref="J1")
    assert out["ok"] and out["topology"] == "pi"
    assert not any("changed after" in w for w in out["warnings"])
    done = antenna_to_touchstone(str(pcb), str(tmp_path / "o.s1p"), antenna_ref="J1")
    assert done["ok"] and done["n_points"] == 201
    np.testing.assert_allclose(read_touchstone(done["path"])["s"][:, 0, 0], z_to_s(z, 50.0),
                               atol=1e-5)
    pcb.write_text(pcb.read_text().replace("radio", "radio2"))
    assert any("changed after" in w for w in
               tune_antenna_match(str(pcb), BLE, antenna_ref="J1")["warnings"])


# --- the reference plane --------------------------------------------------------

def test_port_extension_removes_a_line(tmp_path):
    """50 Ω line of 100 mm at εeff 2.1 is 483.4 ps; its input impedance is
    written here with the tan(βl) formula."""
    z = rlc(18.0, 9.0, 2.62e9)
    t = np.tan(2 * np.pi * F * 100e-3 * math.sqrt(2.1) / 299792458.0)
    seen = 50 * (z + 50j * t) / (50 + 1j * z * t)
    plain = tune_antenna_match(as_sweep(z), BLE)
    for ext in ({"mm": 100, "eps_eff": 2.1}, {"ps": 1e5 * math.sqrt(2.1) / 299.792458}):
        out = tune_antenna_match(as_sweep(seen), BLE, port_extension=ext)
        assert out["antenna"]["port_extension"]["one_way_ps"] == pytest.approx(483.37, abs=0.02)
        assert out["best"] == plain["best"]
    wrong = tune_antenna_match(as_sweep(seen), BLE)
    assert wrong["best"]["values"] != plain["best"]["values"]


def test_a_part_fitted_while_measuring_is_removed():
    f, z = [2.45e9], 30 - 20j
    seen = z + 1j * 2 * math.pi * f[0] * 3.3e-9            # ideal 3.3 nH in line
    out = tune_antenna_match({"f0_hz": f[0], "r": seen.real, "x": seen.imag}, BLE,
                             parts_model="ideal",
                             installed={"shunt_source": "DNP", "series": "3.3nH",
                                        "shunt_antenna": "DNP"})
    assert out["antenna"]["z_at_band_centres_ohm"] == [[30.0, -20.0]]
    assert out["antenna"]["installed_removed"]["series"] == "3.3nH"


# --- the verdict ----------------------------------------------------------------

def test_a_matched_antenna_keeps_its_bypass():
    out = tune_antenna_match(as_sweep(rlc(48.0, 4.0, 2.44e9)), BLE, topology="any")
    assert out["verdict"] == "bypass_meets_bar" and out["best"]["n_parts"] == 0
    assert set(out["best"]["values"].values()) <= {"0R", "DNP"}


def test_a_part_must_earn_its_penalty():
    ant = as_sweep(rlc(30.0, 6.0, 2.5e9))
    free = tune_antenna_match(ant, BLE, part_penalty_db=0.0)
    dear = tune_antenna_match(ant, BLE, part_penalty_db=3.0)
    assert free["best"]["n_parts"] > 0 == dear["best"]["n_parts"]
    rows = free["by_part_count"]
    assert [r["n_parts"] for r in rows] == [0, 1, 2, 3]


def test_a_high_q_antenna_is_sent_back_and_not_matched():
    """Q 120 over 3.4 %: |Γ| ≥ exp(−π/(120·0.0342)) = 0.465, −6.6 dB for a
    network of any order."""
    out = tune_antenna_match(as_sweep(rlc(20.0, 120.0, 2.44e9)), BLE)
    assert out["verdict"] == "tune_the_antenna"
    assert out["limits"][0]["antenna_q"] == pytest.approx(120, rel=0.02)
    assert out["limits"][0]["best_possible_s11_db"] == pytest.approx(-6.6, abs=0.2)
    assert any(w.startswith("TUNE THE ANTENNA, NOT THE MATCH") for w in out["warnings"])


def test_two_bands_are_ranked_on_the_worse_one():
    f = np.linspace(0.8e9, 2.6e9, 721)
    z = rlc(25.0, 3.0, 1.4e9, f)
    bands = [[2.4e9, 2.4835e9], [8.63e8, 8.70e8]]
    out = tune_antenna_match(as_sweep(z, f), bands, topology="any")
    best = out["best"]
    assert [b["band_hz"] for b in best["bands"]] == sorted(bands)
    assert best["delivered_worst_db"] == min(b["delivered_worst_db"] for b in best["bands"])
    assert out["improvement_db"] > 1.0
    alone = tune_antenna_match(as_sweep(z, f), bands[:1], topology="any")
    assert alone["best"]["delivered_worst_db"] > best["delivered_worst_db"]


def test_a_kit_limits_the_values_and_one_point_says_it_is_one():
    out = tune_antenna_match({"f0_hz": 2.45e9, "r": 20, "x": -30}, BLE,
                             kit={"L_nh": [2.7, 3.9]})
    used = set(out["best"]["values"].values()) - {"0R", "DNP"}
    assert used <= {"2.7nH", "3.9nH"} and out["best"]["n_parts"] > 0
    assert out["limits"] == [] and any("ONE POINT" in w for w in out["warnings"])


def test_the_answer_is_json():
    json.dumps(tune_antenna_match(as_sweep(rlc(18.0, 9.0, 2.62e9)), BLE, topology="l"))


# --- refusals -------------------------------------------------------------------

@pytest.mark.parametrize(("kw", "says"), [
    ({"bands_hz": [[2.4, 2.48]]}, "in Hz"),
    ({"bands_hz": [[2.48e9, 2.4e9]]}, "must ascend"),
    ({"bands_hz": [[5.1e9, 5.8e9]]}, "covers 2000-3000 MHz"),
    ({"topology": "tee"}, "pi, l, t or any"),
    ({"kit": {"C": [1]}}, "unknown key.*C;"),
    ({"kit": {"C_pf": []}}, "no values"),
    ({"kit": {"C_pf": [1e-12]}}, "in pF"), ({"kit": {"L_nh": 2.7}}, "is a list"),
    ({"stack": {"h_mm": 0.0002, "eps_r": 4.4}}, "in mm"),
    ({"tolerance": {"c_pct": 500}}, "at most 50"),
    ({"antenna_ref": "J1"}, "pass pcb"),
    ({"pcb_path": "/nowhere.kicad_pcb", "topology": "pi"}, "no board at"),
    ({"stack": {"h": 1}}, "unknown key"),
    ({"tolerance": {"c": 1}}, "unknown key"),
    ({"port_extension": {"mm": 30}}, "eps_eff"),
    ({"port_extension": {"ps": 30, "mm": 1}}, "ps, or as mm"),
    ({"port_extension": {"ps": 30, "loss_db": 9}}, "resistance is not positive"),
    ({"installed": {"series": "1nH"}}, "missing shunt_source"),
    ({"installed": {"shunt_source": "0R", "series": "0R", "shunt_antenna": "DNP"}}, "shorts"),
    ({"installed": "board"}, "together with pcb"),
    ({"parts_model": "vendor"}, "parts_model"),
    ({"parts_model": "ideal", "inductor_q": 30}, "no loss"),
    ({"bar_db": 10}, "bar_db"),
    ({"part_penalty_db": -1}, "part_penalty_db"),
    ({"out_s1p": "/nowhere/x.txt"}, "needs a .s1p"),
])
def test_bad_arguments_are_refused_by_name(kw, says):
    out = tune_antenna_match(**{"antenna": as_sweep(rlc(18.0, 9.0, 2.62e9)), "bands_hz": BLE,
                                **kw})
    assert out["ok"] is False and re.search(says, out["error"]), out["error"]


@pytest.mark.parametrize(("antenna", "says"), [
    ({"freq_hz": [2e9, 3e9], "re": [50], "im": [0]}, "one length"),
    ({"freq_hz": [2e9, 3e9], "re": [50, 50], "im": [0, 0]}, "too coarse"),
    ({"freq_hz": [], "re": [], "im": []}, "must be a list"),
    ({"f0_hz": 2.45e9, "r": 20}, "antenna.x"),
    ({"f0_hz": 2.45e9, "r": 20, "x": 0, "z": 1}, "unknown key.*z"),
    ({"f0_hz": 5e9, "r": 20, "x": 0}, "must lie in it"),
    ({"f0_hz": 2.45e9, "r": -2, "x": 0}, "antenna.r"),
    ("nowhere.s1p", "nowhere"), ("a.csv", "not .s1p"), (5, "antenna is a")])
def test_bad_antennas_are_refused(antenna, says):
    out = tune_antenna_match(antenna, BLE)
    assert out["ok"] is False and re.search(says, out["error"]), out["error"]


def test_a_two_port_file_needs_its_port(tmp_path):
    z = rlc(18.0, 9.0, 2.62e9)
    s = np.zeros((F.size, 2, 2), complex)
    s[:, 1, 1] = z_to_s(z, 50.0)
    path = write_touchstone(tmp_path / "a.s2p", F, s)
    assert "2-port file" in tune_antenna_match(str(path), BLE)["error"]
    got = tune_antenna_match({"path": str(path), "port": 2}, BLE)
    assert got["best"] == tune_antenna_match(as_sweep(z), BLE)["best"]


def test_a_dc_row_is_skipped_and_the_port_is_checked(tmp_path):
    """A simulator's sweep starts at DC with S11 = 1."""
    z = rlc(18.0, 9.0, 2.62e9)
    path = write_touchstone(tmp_path / "a.s1p", [0.0, 1e9, *F], [1.0, 1.0, *z_to_s(z, 50.0)])
    out = tune_antenna_match(str(path), BLE)
    assert out["best"] == tune_antenna_match(as_sweep(z), BLE)["best"]
    assert any("1 point(s)" in w for w in out["warnings"])
    for port, says in ((0, "no port 0"), ("1", "port number"), (2, "no port 2")):
        assert says in tune_antenna_match({"path": str(path), "port": port}, BLE)["error"]


def test_a_measurement_is_never_written_over(tmp_path):
    z = rlc(18.0, 9.0, 2.62e9)
    path = write_touchstone(tmp_path / "a.s1p", F, z_to_s(z, 50.0))
    old = path.read_bytes()
    assert "another name" in tune_antenna_match(str(path), BLE, out_s1p=str(path))["error"]
    assert "another name" in antenna_to_touchstone(as_sweep(z), str(path))["error"]
    assert path.read_bytes() == old
    for _ in range(2):                                     # its own file it may replace
        assert antenna_to_touchstone(as_sweep(z), str(tmp_path / "b.s1p"))["ok"]


# --- the board ------------------------------------------------------------------

def test_parts_that_are_not_slots_are_named_and_not_taken(tmp_path):
    """A DC block at the radio, a TVS at the connector: neither is the pi."""
    block = _fp("C9", "100pF", [("1", "RFIN"), ("2", "RF")])
    tvs = _fp("D1", "ESD", [("1", "ANT"), ("2", "GND")])
    pcb = ufl_board(tmp_path, block, tvs)
    out = find_match_network(str(pcb), net="ANT")
    assert out["topology"] == "pi" and out["slots"]["series"]["ref"] == "L1"
    assert [r["ref"] for r in out["chain"]] == ["C9", "C1", "L1", "C2"]
    text = " ".join(out["warnings"])
    assert "C9 sit(s) between the radio" in text and "D1 hangs on 'ANT'" in text


def test_an_ambiguous_network_is_not_guessed(tmp_path):
    pcb = ufl_board(tmp_path, _fp("C3", "1pF", [("1", "ANT"), ("2", "GND")]))
    out = find_match_network(str(pcb), "J1")
    assert out["topology"] is None and "C3" in out["warnings"][0]
    assert "could not be named" in tune_antenna_match(
        as_sweep(rlc(18.0, 9.0, 2.62e9)), BLE, pcb_path=str(pcb), antenna_ref="J1")["error"]
    pcb = ufl_board(tmp_path, _fp("L7", "1nH", [("1", "ANT"), ("2", "RF2")]))
    assert "branches on net 'ANT'" in find_match_network(str(pcb), "J1")["error"]
    for kw, says in (({}, "name the antenna"), ({"antenna_ref": "J9"}, "no footprint"),
                     ({"net": "GND"}, "reference net"), ({"net": "nope"}, "no net"),
                     ({"antenna_ref": "U1"}, "2 signal nets")):
        assert says in find_match_network(str(pcb), **kw)["error"]


def test_the_unused_branch_of_a_board_with_two_antennas_is_open(tmp_path):
    """R7 to the chip antenna is DNP, so the feed is the pi to the connector."""
    other = _fp("R7", "0R", [("1", "ANT"), ("2", "CHIP")], "\t\t(attr smd dnp)\n")
    out = find_match_network(str(ufl_board(tmp_path, other)), "J1")
    assert out["topology"] == "pi" and any(w.startswith("R7 leaves") for w in out["warnings"])


def test_a_tune_says_what_the_board_could_hide(tmp_path):
    """Parts already fitted, slots that are not 0402, and a file that is no board."""
    pcb = ufl_board(tmp_path, l1="2.7nH")
    pcb.write_text(pcb.read_text().replace('"lib:C1"', '"Capacitor_SMD:C_0603_1608Metric"')
                   .replace('"lib:C2"', '"Capacitor_SMD:C_0402_1005Metric"'))
    ant = as_sweep(rlc(18.0, 9.0, 2.62e9))
    text = " ".join(tune_antenna_match(ant, BLE, pcb_path=str(pcb), antenna_ref="J1")["warnings"])
    assert "installed='board'" in text and "C1 is 0603" in text and "C2 is" not in text
    said = tune_antenna_match(ant, BLE, pcb_path=str(pcb), antenna_ref="J1", installed="board")
    assert not any("installed='board'" in w for w in said["warnings"])
    (tmp_path / "x.kicad_pcb").write_text("hello")
    assert "not a KiCad board" in find_match_network(str(tmp_path / "x.kicad_pcb"), "J1")["error"]


@pytest.mark.parametrize("attr", ["", "\t\t(attr smd)\n", "\t\t(attr smd exclude_from_bom)\n"])
def test_values_go_in_and_come_back_byte_for_byte(tmp_path, attr):
    pcb = ufl_board(tmp_path, c1="1.0pF", l1="2n7H", c2="1.0 pF", attr=attr)
    old = pcb.read_bytes()
    done = apply_antenna_match(str(pcb), {"shunt_source": "DNP", "series": "3.3nH",
                                          "shunt_antenna": "0.8pF"}, antenna_ref="J1")
    assert pcb.read_bytes() == old and done["path"].endswith("ufl_match.kicad_pcb")
    assert done["changes"][0]["dnp"] == [False, True]
    assert find_match_network(done["path"], "J1")["slots"]["shunt_source"]["dnp"] is True
    out = Path(done["path"])
    text = out.read_text()
    assert text.count("dnp") == 1 and '"Value" "3.3nH"' in text
    back = apply_antenna_match(done["path"], {"C1": "1.0pF", "L1": "2n7H", "C2": "1.0 pF"},
                               in_place=True)
    assert back["ok"] and out.read_bytes() == old


def test_apply_refuses_what_would_break_the_feed_or_a_file(tmp_path):
    pcb = str(ufl_board(tmp_path))
    for values, kw, says in (
            ({"series": "DNP"}, {"antenna_ref": "J1"}, "disconnects"),
            ({"L1": "DNP"}, {}, "L1 is in series"), ({"C1": "0R"}, {}, "shorts the feed"),
            ({"series": "1nH"}, {}, "need antenna_ref"), ({"C77": "1pF"}, {}, "0 footprints"),
            ({"L1": "2.2k"}, {}, "cannot read part value"), ({}, {}, "assignments is"),
            ({"series": "1nH", "L1": "2nH"}, {"antenna_ref": "J1"}, "twice"),
            ({"series_source": "1nH"}, {"antenna_ref": "J1"}, "no slot series_source"),
            ({"L1": "1nH"}, {"out_pcb": pcb + ".txt"}, ".kicad_pcb extension"),
            ({"L1": "1nH"}, {"out_pcb": pcb}, "in_place=True")):
        out = apply_antenna_match(pcb, values, **kw)
        assert out["ok"] is False and says in out["error"], out
    assert apply_antenna_match(pcb, {"L1": "1nH"})["ok"]
    assert "overwrite=True" in apply_antenna_match(pcb, {"L1": "1nH"})["error"]


def test_a_stale_order_number_and_the_gates_own_fields(tmp_path):
    """An MPN left behind buys the old part; the gate cascades
    ``Antenna_Match_Value_SI`` and would grade the old network."""
    from silkroute.em.openems.ifa_lumped_match import match_network_from_board
    props = "".join(f'\t\t(property "{k}" "{v}")\n' for k, v in (
        ("LCSC", "C123"), ("Antenna_Match_Of", "J1"), ("Antenna_Match_Role", "shunt"),
        ("Antenna_Match_Kind", "C"), ("Antenna_Match_Value_SI", "1e-12"),
        ("Antenna_Match_Order", "0")))
    pcb = ufl_board(tmp_path, c1="1pF", props=props)
    done = apply_antenna_match(str(pcb), {"C1": "5.6nH"})
    assert done["changes"][0]["stale_order_fields"] == {"LCSC": "C123"}
    assert "C1 still carry" in done["warnings"][1]
    assert "C1 now holds 5.6nH" in done["warnings"][2]
    # A 0R is fitted too: its stale number would buy the inductor.
    (tmp_path / "s").mkdir()
    line = ufl_board(tmp_path / "s", _fp("L9", "3.3nH", [("1", "X"), ("2", "Y")], props=props))
    jumper = apply_antenna_match(str(line), {"L9": "0R"})
    assert jumper["changes"][0]["stale_order_fields"] == {"LCSC": "C123"}
    el = match_network_from_board(done["path"], "J1")["elements"][0]
    assert (el["kind"], el["value_si"], el["label"]) == ("L", 5.6e-9, "5.6nH")
    gone = apply_antenna_match(str(pcb), {"C1": "DNP"}, overwrite=True)
    assert match_network_from_board(gone["path"], "J1") is None


def test_every_layout_has_wording_and_the_docstrings_fit():
    from silkroute.em.openems import match_tool as tool
    slots = {s for group in mt.LAYOUTS.values() for layout in group for s in layout}
    assert slots == set(tool._WHERE)
    for fn in (tune_antenna_match, find_match_network, apply_antenna_match,
               antenna_to_touchstone):
        assert len(fn.__doc__) < 2000
