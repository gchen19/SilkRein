#!/usr/bin/env python3
"""Generate ``tests/datasets/draw_corpus/`` — one small fixture per ``draw``
verb, geometry and failure mode (SR-1204, epic SR-1203).

Each fixture directory holds ``spec.json`` (with its ``draw`` list) and
``expected.json``: the decision the pose must reach (``posed`` / ``declined``),
the nets it must claim, and whether the netlist must be exact. The test
(``tests/test_draw_corpus.py``) checks those plus the invariants every fixture
shares: posed parts ship at 0 drift, two in-process emits are byte-identical,
and the emit with ``draw`` stripped equals a fresh no-draw emit.

Regenerate with ``.venv/bin/python scripts/build_draw_corpus.py`` — the
fixtures are DERIVED; edit this file, not the JSON.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

_KM = Path(__file__).resolve().parents[1]
OUT = _KM / "tests" / "datasets" / "draw_corpus"


def _pin(kind, x, y, rot, name, num):
    return (f'\t\t\t(pin {kind} line (at {x} {y} {rot}) (length 2.54) '
            f'(name "{name}" (effects (font (size 1.27 1.27)))) '
            f'(number "{num}" (effects (font (size 1.27 1.27)))))\n')


def _symbol(lib_id: str, pins: list[tuple]) -> str:
    name = lib_id.split(":")[1]
    body = (f'\t(symbol "{lib_id}" (pin_names (offset 1.016)) (exclude_from_sim no) '
            '(in_bom yes) (on_board yes)\n'
            f'\t\t(property "Reference" "U" (at 0 7.62 0) (effects (font (size 1.27 1.27))))\n'
            f'\t\t(property "Value" "{name}" (at 0 -7.62 0) (effects (font (size 1.27 1.27))))\n'
            '\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
            '\t\t(property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
            f'\t\t(symbol "{name}_0_1" (rectangle (start -5.08 5.08) (end 5.08 -5.08) '
            '(stroke (width 0.254) (type default)) (fill (type background))))\n'
            f'\t\t(symbol "{name}_1_1"\n')
    for p in pins:
        body += _pin(*p)
    return body + '\t\t)\n\t)\n'


# A 4-pin consumer: IN left, VDD left, OUT right, GND right.
CONS4 = _symbol("TOY:CONS4", [("input", -7.62, 2.54, 0, "IN", "1"),
                              ("power_in", -7.62, -2.54, 0, "VDD", "2"),
                              ("output", 7.62, 2.54, 180, "OUT", "3"),
                              ("power_in", 7.62, -2.54, 180, "GND", "4")])
# The same with a TOP pin (vertical entry) — the decline carrier.
CONS5 = _symbol("TOY:CONS5", [("input", -7.62, 2.54, 0, "IN", "1"),
                              ("power_in", -7.62, -2.54, 0, "VDD", "2"),
                              ("output", 7.62, 2.54, 180, "OUT", "3"),
                              ("power_in", 7.62, -2.54, 180, "GND", "4"),
                              ("output", 0, 7.62, 270, "TOP", "5")])

_FP = {"R": "Resistor_SMD:R_0402_1005Metric", "C": "Capacitor_SMD:C_0402_1005Metric",
       "D": "Diode_SMD:D_SOD-123", "L": "Inductor_SMD:L_0603_1608Metric",
       "J": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
       "U": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"}


def part(ref, symbol, value="", fp=None):
    return {"ref": ref, "symbol": symbol, "value": value, "footprint": fp or _FP[ref[0]]}


def base(name, *, cons="TOY:CONS4"):
    return {"board": {"name": name},
            "_lib_symbols": {"TOY:CONS4": CONS4, "TOY:CONS5": CONS5},
            "parts": [part("U1", cons, cons.split(":")[1]),
                      part("J1", "Connector_Generic:Conn_01x02", "J")],
            "nets": [{"name": "VDD", "nodes": [["U1", "2"]]}]}


FIXTURES: dict[str, tuple[dict, dict]] = {}


def fx(name, spec, draw, expected):
    spec["draw"] = draw
    FIXTURES[name] = (spec, expected)


# --- verbs ---------------------------------------------------------------
s = base("series_only"); s["parts"] += [part("R1", "Device:R", "100")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]}]
fx("series_only", s, [{"anchor": "U1.3", "chain": [{"series": "R1"}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True})

s = base("shunt_down_only"); s["parts"] += [part("C1", "Device:C", "100n")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["C1", "1"], ["J1", "1"]]}]
fx("shunt_down_only", s, [{"anchor": "U1.3", "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}]}],
   {"decision": "posed", "claimed": [], "netlist_ok": True})   # MID has J1.1 too → router's

s = base("shunt_up"); s["parts"] += [part("R1", "Device:R", "10k")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "2"], ["J1", "1"]]},
              {"name": "VDD", "nodes": [["U1", "2"], ["R1", "1"]]}]
s["nets"] = [n for n in s["nets"] if not (n["name"] == "VDD" and len(n["nodes"]) == 1)]
fx("shunt_up", s, [{"anchor": "U1.3", "chain": [{"gap_mm": 7.62}, {"shunt_up": "R1"}]}],
   {"decision": "posed", "claimed": [], "netlist_ok": True})

s = base("rc_leg_canonical"); s["parts"] += [part("R1", "Device:R", "100"), part("C1", "Device:C", "100p")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"], ["C1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]}]
fx("rc_leg_canonical", s,
   [{"anchor": "U1.3", "override": True,
     "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}, {"series": "R1"}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True, "retracts": ["rc_lowpass"]})

# SR-1205: the same pose WITHOUT override — rc_lowpass already draws it → declined.
import copy as _copy
fx("over_recognizer_declines", _copy.deepcopy(s),
   [{"anchor": "U1.3", "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}, {"series": "R1"}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True})

s = base("label_end_fanout"); s["parts"] += [part("R1", "Device:R", "100")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["J1", "1"], ["R1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["U1", "3"]]}]
fx("label_end_fanout", s, [{"anchor": "J1.1", "chain": [{"series": "R1"}, {"label": True}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True, "label_nets": ["SIG"]})

# SR-1857: a ``label`` on a net the chain DREW. Before, the step was dropped when
# the net was claimed (a drawn rail could not carry its name) and, when the net
# had a member the chain never reached, the drawn run was thrown away and every
# pin got its own label.
s = base("label_on_claimed_run_1857"); s["parts"] += [part("C1", "Device:C", "100n")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["C1", "1"]]}]
fx("label_on_claimed_run_1857", s,
   [{"anchor": "U1.3", "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"},
                                 {"gap_mm": 5.08}, {"label": True}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True})

s = base("label_partial_claim_1857"); s["parts"] += [part("C1", "Device:C", "100n")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["C1", "1"], ["J1", "1"]]}]
fx("label_partial_claim_1857", s,
   [{"anchor": "U1.3", "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"},
                                 {"gap_mm": 5.08}, {"label": True}]}],
   {"decision": "posed", "claimed": [], "netlist_ok": True, "label_nets": ["MID"]})

s = base("branch_node"); s["parts"] += [part("R1", "Device:R", "100"), part("C1", "Device:C", "100p")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"], ["C1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]}]
fx("branch_node", s,
   [{"anchor": "U1.3", "override": True,
     "chain": [{"gap_mm": 7.62}, {"branch": [[{"series": "R1"}], [{"shunt_down": "C1"}]]}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True})

s = base("label_not_last_declines"); s["parts"] += [part("R1", "Device:R", "100")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["J1", "1"], ["R1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["U1", "3"]]}]
fx("label_not_last_declines", s, [{"anchor": "J1.1", "chain": [{"label": True}, {"series": "R1"}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True})

# SR-1192 carrier: pose 1 claims TWO nets through a series chain; pose 2 re-poses
# only the second part. The first pose must be PARTIALLY retracted: MID (only
# R1's net) survives as drawn, MID2 (touches the re-posed R2) falls to the
# router, R1 stays where pose 1 put it.
s = base("partial_retraction_1192"); s["parts"] += [part("R1", "Device:R", "100"), part("R2", "Device:R", "1k")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"]]},
              {"name": "MID2", "nodes": [["R1", "2"], ["R2", "1"]]},
              {"name": "SIG", "nodes": [["R2", "2"], ["U1", "1"]]}]
fx("partial_retraction_1192", s,
   [{"anchor": "U1.3", "chain": [{"series": "R1"}, {"series": "R2"}]},
    {"anchor": "U1.1", "override": True, "chain": [{"gap_mm": 12.7}, {"series": "R2"}]}],
   {"decision": "posed", "poses": 2, "claimed": ["MID", "SIG"], "netlist_ok": True,
    "partially_retracts": ["user_pose"], "not_template": ["MID2"]})

# SR-1218 carrier: TWO chains off one power-header pin. VCC is unclaimable (a
# member the pose never wires), so the second chain's long axis gap is a
# PHANTOM wire — it must not decline against the first chain's parts.
s = base("phantom_gap_not_checked"); s["parts"] += [
    part("D1", "Device:LED", "red", "LED_SMD:LED_0805_2012Metric"),
    part("D2", "Device:LED", "green", "LED_SMD:LED_0805_2012Metric"),
    part("R1", "Device:R", "470"), part("R2", "Device:R", "470")]
s["nets"] = [{"name": "VCC", "nodes": [["U1", "2"], ["J1", "1"], ["D1", "2"], ["D2", "2"]]},
             {"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
             {"name": "K1", "nodes": [["D1", "1"], ["R1", "1"]]},
             {"name": "K2", "nodes": [["D2", "1"], ["R2", "1"]]},
             {"name": "S1", "nodes": [["R1", "2"], ["U1", "1"]]},
             {"name": "S2", "nodes": [["R2", "2"], ["U1", "3"]]}]
fx("phantom_gap_not_checked", s,
   [{"anchor": "J1.1", "override": True, "chain": [{"gap_mm": 5.08}, {"series": "D1"}, {"series": "R1"}, {"label": True}]},
    {"anchor": "J1.1", "override": True, "chain": [{"gap_mm": 38.1}, {"series": "D2"}, {"series": "R2"}, {"label": True}]}],
   {"decision": "posed", "poses": 2, "claimed": ["K1", "K2"], "netlist_ok": True,
    "label_nets": ["S1", "S2"]})

# --- SR-1237: the 'to' terminal, and mirror/face ------------------------------
# A chain that ENDS ON A PIN instead of on a name: SIG's far member is the
# connector, so the pose claims it as a wire and freezes (adopts) J1.
s = base("to_pin_end"); s["parts"] += [part("R1", "Device:R", "100")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]}]
fx("to_pin_end", s, [{"anchor": "U1.3", "chain": [{"series": "R1"}, {"to": "J1.1"}]}],
   {"decision": "posed", "claimed": ["MID", "SIG"], "netlist_ok": True,
    "adopted": ["J1"]})

# The same run said with an explicit knee AND a jog: three legs, same claim.
fx("to_jog_three_legs", _copy.deepcopy(s),
   [{"anchor": "U1.3",
     "chain": [{"series": "R1"}, {"to": "J1.1", "corner": "hv", "jog_mm": -6.35}]}],
   {"decision": "posed", "claimed": ["MID", "SIG"], "netlist_ok": True,
    "adopted": ["J1"]})

# 'to' a pin that is NOT on the chain's net — a short if it were drawn.
fx("to_wrong_net_declines", _copy.deepcopy(s),
   [{"anchor": "U1.3", "chain": [{"series": "R1"}, {"to": "J1.2"}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True,
    "decline_reason": "the chain is on"})

# 'to' is a TERMINAL — a step after it is a shape error, not a silent drop.
fx("to_not_last_declines", _copy.deepcopy(s),
   [{"anchor": "U1.3", "chain": [{"to": "U1.1"}, {"series": "R1"}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True,
    "decline_reason": "must be the last step"})

# 'face' flips the ANCHOR: U1.1 points −X, so "right" mirrors U1 and the whole
# chain walks +X off the mirrored pin (axis +1 — compare left_anchor_mirror,
# the same anchor without the flip, which walks −1).
s = base("entry_face_flips_axis"); s["parts"] += [part("R1", "Device:R", "100"),
                                                  part("C1", "Device:C", "100p")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "1"], ["R1", "1"], ["C1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"], ["U1", "3"]]}]
fx("entry_face_flips_axis", s,
   [{"anchor": "U1.1", "override": True, "face": "right",
     "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}, {"series": "R1"}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True, "axis": 1,
    "mirrored": {"U1": "y"}})

# 'face' the way the pin ALREADY points is a no-op, not a flip.
fx("entry_face_noop", _copy.deepcopy(s),
   [{"anchor": "U1.1", "override": True, "face": "left",
     "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}, {"series": "R1"}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True, "axis": -1,
    "mirrored": {}})

# A mirror on the STEP flips that part instead (the LED's cathode bar turns
# around); the pads do not move, so the claim and the netlist are untouched.
s = base("step_mirror_flips_part"); s["parts"] += [
    part("D1", "Device:LED", "red", "LED_SMD:LED_0805_2012Metric")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["D1", "2"]]},
              {"name": "SIG", "nodes": [["D1", "1"], ["J1", "1"]]}]
fx("step_mirror_flips_part", s,
   [{"anchor": "U1.3", "chain": [{"series": "D1", "mirror": "x"}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True,
    "mirrored": {"D1": "x"}, "along_axis": ["D1"]})

fx("mirror_bad_value_declines", _copy.deepcopy(s),
   [{"anchor": "U1.3", "chain": [{"series": "D1", "mirror": "sideways"}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True,
    "decline_reason": "must be"})

fx("face_and_mirror_conflict_declines", _copy.deepcopy(s),
   [{"anchor": "U1.3", "face": "left", "mirror": "y", "chain": [{"series": "D1"}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True,
    "decline_reason": "pick one"})


# --- geometry --------------------------------------------------------------
s = base("left_anchor_mirror"); s["parts"] += [part("R1", "Device:R", "100"), part("C1", "Device:C", "100p")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "1"], ["R1", "1"], ["C1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"], ["U1", "3"]]}]
fx("left_anchor_mirror", s,
   [{"anchor": "U1.1", "override": True, "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}, {"series": "R1"}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True, "axis": -1})

s = base("series_diode_native_horizontal"); s["parts"] += [part("D1", "Device:D", "BAT54")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["D1", "2"]]},
              {"name": "SIG", "nodes": [["D1", "1"], ["J1", "1"]]}]
fx("series_diode_native_horizontal", s, [{"anchor": "U1.3", "chain": [{"series": "D1"}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True, "along_axis": ["D1"]})

s = base("small_span_parts"); s["parts"] += [part("R1", "Device:R_Small", "100"), part("C1", "Device:C_Small", "1n")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"], ["C1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]}]
fx("small_span_parts", s,
   [{"anchor": "U1.3", "override": True, "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}, {"series": "R1"}]}],
   {"decision": "posed", "claimed": ["MID"], "netlist_ok": True})

s = base("two_legs_one_part"); s["parts"] += [part("R1", "Device:R", "100"), part("R2", "Device:R", "100")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"]]},
              {"name": "MIN", "nodes": [["U1", "1"], ["R2", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]},
              {"name": "SIN", "nodes": [["R2", "2"], ["J1", "2"]]}]
s["nets"] = [n for n in s["nets"] if n["name"] != "GND"] + [{"name": "GND", "nodes": [["U1", "4"]]}]
fx("two_legs_one_part", s, [{"anchor": "U1.3", "chain": [{"series": "R1"}]},
                            {"anchor": "U1.1", "chain": [{"series": "R2"}]}],
   {"decision": "posed", "claimed": ["MID", "MIN"], "netlist_ok": True, "poses": 2})

# --- failure modes -------------------------------------------------------------
s = base("vertical_entry_declines", cons="TOY:CONS5"); s["parts"] += [part("R1", "Device:R", "100")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "5"], ["R1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]}]
fx("vertical_entry_declines", s, [{"anchor": "U1.5", "chain": [{"series": "R1"}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True})

s = base("unknown_part_declines"); s["parts"] += [part("R1", "Device:R", "100")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]}]
fx("unknown_part_declines", s, [{"anchor": "U1.3", "chain": [{"series": "R9"}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True})

s = base("wrong_net_part_declines"); s["parts"] += [part("R1", "Device:R", "100"), part("R2", "Device:R", "1k")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"], ["R2", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"], ["R2", "1"]]}]
fx("wrong_net_part_declines", s, [{"anchor": "U1.3", "chain": [{"series": "R2"}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True})

s = base("power_anchor_not_claimed"); s["parts"] += [part("C1", "Device:C", "100n")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "SIG", "nodes": [["U1", "3"], ["J1", "1"]]}]
s["nets"][0] = {"name": "VDD", "nodes": [["U1", "2"], ["C1", "1"]]}
fx("power_anchor_not_claimed", s, [{"anchor": "U1.2", "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}]}],
   {"decision": "posed", "claimed": ["VDD"], "netlist_ok": True})

# SR-1191 carrier: two legs 5.08 mm apart with equal gaps — the second leg's
# shunt cap (7.62 tall) hangs straight across the first leg's axis wire. The first leg poses; the
# second DECLINES on the occupancy self-check (the netlist stays exact).
s = base("leg_collision_1191"); s["parts"] += [part("C1", "Device:C", "100p"), part("R1", "Device:R", "100"),
                                              part("R2", "Device:R", "100")]
s["nets"] = [{"name": "VDD", "nodes": [["U1", "2"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
             {"name": "MID", "nodes": [["U1", "1"], ["C1", "1"], ["R1", "1"]]},
             {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]},
             {"name": "SUP", "nodes": [["R2", "2"], ["U1", "3"]]}]
fx("leg_collision_1191", s,
   [{"anchor": "U1.2", "chain": [{"gap_mm": 7.62}, {"series": "R2"}]},
    {"anchor": "U1.1", "override": True,
     "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}, {"series": "R1"}]}],
   {"decision": "posed", "claimed": ["VDD"], "netlist_ok": True, "poses": 1, "declined": 1,
    "decline_reason": "foreign wire"})


# --- SR-1955: two shunts off one node with drop_mm short of the half-span -------
# straddle the run and stack pad on pad — a merge no foreign-geometry test
# sees, because both owners are this entry's (the SR-1814 pilot shipped GND,
# MGT_0V85 and a feedback node as one net this way, ok: True). Must decline.
s = base("shunt_pair_straddle_declines_1955"); s["parts"] += [part("R1", "Device:R", "10k"),
                                                             part("R2", "Device:R", "1k")]
s["nets"] = [{"name": "GND", "nodes": [["U1", "4"], ["J1", "2"], ["R2", "2"]]},
             {"name": "MID", "nodes": [["U1", "3"], ["R1", "2"], ["R2", "1"], ["J1", "1"]]},
             {"name": "VDD", "nodes": [["U1", "2"], ["R1", "1"]]}]
fx("shunt_pair_straddle_declines_1955", s,
   [{"anchor": "U1.3", "override": True,
     "chain": [{"gap_mm": 10.16},
               {"branch": [[{"shunt_down": "R2", "drop_mm": 0, "mirror": "x"}],
                           [{"shunt_up": "R1", "drop_mm": 0}]]}]}],
   {"decision": "declined", "claimed": [], "netlist_ok": True,
    "decline_reason": "lands on posed pad"})

# --- SR-1556: 'place' — pose a MULTI-PIN part --------------------------------
# Two toy ICs in a signal chain: J1 → U1 → U2. U2 is the part the entry
# places; U1 stays where the placer puts it.
def two_ic(name):
    s = base(name)
    s["parts"] += [part("U2", "TOY:CONS4", "CONS4")]
    s["nets"] = [{"name": "VDD", "nodes": [["U1", "2"], ["U2", "2"]]},
                 {"name": "GND", "nodes": [["U1", "4"], ["U2", "4"], ["J1", "2"]]},
                 {"name": "SIG", "nodes": [["J1", "1"], ["U1", "1"]]},
                 {"name": "LINK", "nodes": [["U1", "3"], ["U2", "1"]]}]
    return s


for _side in ("right", "left", "below"):
    fx(f"place_{_side}_of", two_ic(f"place_{_side}_of"),
       [{"place": "U2", "relative_to": "U1", "side": _side, "gap_mm": 12.7}],
       {"decision": "posed", "claimed": [], "netlist_ok": True,
        "place": {"U2": {"relative_to": "U1", "side": _side, "gap_mm": 12.7}}})

# 'align' puts one pin pair on a row — the fan-out case (U1's OUT level with
# U2's IN), which a centre-aligned box does not (the pins sit off-centre).
fx("place_align_pin_pair", two_ic("place_align_pin_pair"),
   [{"place": "U2", "relative_to": "U1", "side": "right", "gap_mm": 7.62,
     "align": "pin:U1.3=U2.1"}],
   {"decision": "posed", "claimed": [], "netlist_ok": True,
    "place": {"U2": {"relative_to": "U1", "side": "right", "gap_mm": 7.62,
                     "align": [["U1", "3"], ["U2", "1"]]}}})

fx("place_rotated", two_ic("place_rotated"),
   [{"place": "U2", "relative_to": "U1", "side": "below", "rotation": 90}],
   {"decision": "posed", "claimed": [], "netlist_ok": True,
    "place": {"U2": {"relative_to": "U1", "side": "below", "gap_mm": 12.7,
                     "rotation": 90}}})

fx("place_mirrored", two_ic("place_mirrored"),
   [{"place": "U2", "relative_to": "U1", "side": "right", "mirror": "y"}],
   {"decision": "posed", "claimed": [], "netlist_ok": True, "mirrored": {"U2": "y"},
    "place": {"U2": {"relative_to": "U1", "side": "right", "gap_mm": 12.7}}})

# The sheet as the reference: J1 outboard of everything, turned upright.
fx("place_sheet_left", two_ic("place_sheet_left"),
   [{"place": "J1", "relative_to": "sheet", "side": "left", "rotation": 90}],
   {"decision": "posed", "claimed": [], "netlist_ok": True,
    "place": {"J1": {"relative_to": "sheet", "side": "left", "gap_mm": 12.7,
                     "rotation": 90}}})

# A chain whose anchor is on a placed part reads the PLACED frame: R1 hangs
# off U2.3 where U2 now stands, not where the placer had it.
s = two_ic("place_then_chain"); s["parts"] += [part("R1", "Device:R", "100")]
s["nets"] += [{"name": "OUT", "nodes": [["U2", "3"], ["R1", "1"]]},
              {"name": "TAIL", "nodes": [["R1", "2"], ["J1", "1"]]}]
s["nets"] = [n if n["name"] != "SIG" else {"name": "SIG", "nodes": [["U1", "1"]]}
             for n in s["nets"]]
fx("place_then_chain", s,
   [{"anchor": "U2.3", "chain": [{"series": "R1"}]},
    {"place": "U2", "relative_to": "U1", "side": "right", "gap_mm": 12.7}],
   {"decision": "posed", "poses": 2, "claimed": ["OUT"], "netlist_ok": True,
    "place": {"U2": {"relative_to": "U1", "side": "right", "gap_mm": 12.7}}})

# Two placed parts, the second relative to the first (listed first): the
# entries resolve leader-first whatever order they are written in.
fx("place_chained_references", two_ic("place_chained_references"),
   [{"place": "J1", "relative_to": "U2", "side": "right", "gap_mm": 7.62},
    {"place": "U2", "relative_to": "U1", "side": "below", "gap_mm": 7.62}],
   {"decision": "posed", "poses": 2, "claimed": [], "netlist_ok": True,
    "place": {"U2": {"relative_to": "U1", "side": "below", "gap_mm": 7.62},
              "J1": {"relative_to": "U2", "side": "right", "gap_mm": 7.62}}})

# SR-1205 for a placement: rc_lowpass already draws R1 — placing it declines
# unless the entry overrides, and the override retracts rc_lowpass's nets.
s = base("place_over_recognizer_declines")
s["parts"] += [part("R1", "Device:R", "100"), part("C1", "Device:C", "100p")]
s["nets"] += [{"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
              {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"], ["C1", "1"]]},
              {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]}]
fx("place_over_recognizer_declines", s,
   [{"place": "R1", "relative_to": "U1", "side": "below"}],
   {"decision": "declined", "claimed": [], "netlist_ok": True,
    "decline_reason": "already draw"})
fx("place_over_recognizer_override", _copy.deepcopy(s),
   [{"place": "R1", "relative_to": "U1", "side": "below", "override": True}],
   {"decision": "posed", "claimed": [], "netlist_ok": True,
    "partially_retracts": ["rc_lowpass"],
    "place": {"R1": {"relative_to": "U1", "side": "below", "gap_mm": 12.7}}})

# Shape errors decline loudly and change nothing.
fx("place_bad_side_declines", two_ic("place_bad_side_declines"),
   [{"place": "U2", "relative_to": "U1", "side": "north"}],
   {"decision": "declined", "claimed": [], "netlist_ok": True,
    "decline_reason": "'side' must be"})
fx("place_align_wrong_part_declines", two_ic("place_align_wrong_part_declines"),
   [{"place": "U2", "relative_to": "U1", "side": "right", "align": "pin:J1.1=U2.1"}],
   {"decision": "declined", "claimed": [], "netlist_ok": True,
    "decline_reason": "must pair a pin of U1"})
fx("place_cycle_declines", two_ic("place_cycle_declines"),
   [{"place": "U2", "relative_to": "J1", "side": "right"},
    {"place": "J1", "relative_to": "U2", "side": "left"}],
   {"decision": "declined", "claimed": [], "netlist_ok": True, "declined": 2,
    "decline_reason": "cycle"})


# SR-1821: a ``place`` whose aligned pin pair, at gap 0, puts two FOREIGN pin
# tips (GND, VDD) on one point. Both owners are placed ⇒ frozen, so the SR-1125
# declash gate could not nudge either and shipped the short (rp2040 arm-E
# Haiku: J3.3 on U1.37 fused GPIO2/GPIO25). The later ``place`` is declined.
fx("place_shorts_pin_tips_1821", two_ic("place_shorts_pin_tips_1821"),
   [{"place": "U1", "relative_to": "sheet", "side": "left"},
    {"place": "U2", "relative_to": "U1", "side": "right", "gap_mm": 0,
     "align": "pin:U1.4=U2.2"}],
   {"decision": "posed", "poses": 1, "declined": 1, "claimed": [], "netlist_ok": True,
    "decline_reason": "a short (SR-1821)",
    "place": {"U1": {"relative_to": "sheet", "side": "left", "gap_mm": 12.7}}})

# --- SR-1853: a posed decap is frozen against the decoupler movers ----------
# C1 is posed on the GND (right) side of U1, but it bypasses VDD on the LEFT
# edge, so the pin-field eviction read it as "inside U1's pin field" and jumped
# it 17.8 mm back across the chip (the rp2040/afe4ch/daq_node arm-E caps moved
# 89-192 mm the same way). U1 needs >= 3 connected pins to resolve as C1's
# consumer, and >= 2 decap candidates arm the spread/evict pass — hence J2, C2.
s = base("decap_posed_held_1853")
s["parts"] += [part("C1", "Device:C", "100n"), part("C2", "Device:C", "100n"),
               part("J2", "Connector_Generic:Conn_01x02", "J")]
s["nets"] = [{"name": "VDD", "nodes": [["U1", "2"], ["C1", "1"], ["C2", "1"], ["J1", "1"]]},
             {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["C2", "2"], ["J1", "2"]]},
             {"name": "SIG_IN", "nodes": [["U1", "1"], ["J2", "1"]]},
             {"name": "SIG_OUT", "nodes": [["U1", "3"], ["J2", "2"]]}]
fx("decap_posed_held_1853", s,
   [{"anchor": "U1.4", "chain": [{"gap_mm": 7.62}, {"shunt_up": "C1"}]}],
   {"decision": "posed", "claimed": [], "netlist_ok": True})


# --- SR-1861: a per-unit multi-unit part models only the pads it renders -----
# MCP6004 in per-unit form (gates U1#u1..u4, supply U1#u5). Every pose
# occupancy check modelled ALL 14 pads at each unit's pose, so a ``to`` into
# U1#u2.6 (gate B IN-) found U1#u2.13 — gate D's IN-, congruent — on its own
# endpoint and declined; V+/V- haunted every gate's top and bottom too.
_OPA = {"value": "MCP6004", "symbol": "Amplifier_Operational:MCP6004",
        "footprint": "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm"}
s = {"board": {"name": "to_gate_unit_pin_1861"},
     "parts": [{"ref": "U1", **_OPA, "unit": u} for u in range(1, 6)]
              + [part("R1", "Device:R", "10k"),
                 {"ref": "J1", "symbol": "Connector_Generic:Conn_01x04", "value": "J",
                  "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"}],
     "nets": [{"name": "OUTA", "nodes": [["U1", "1"], ["R1", "2"], ["J1", "1"]]},
              {"name": "INNB", "nodes": [["U1", "6"], ["R1", "1"]]},
              {"name": "INPA", "nodes": [["U1", "3"], ["J1", "2"]]},
              {"name": "VCC", "nodes": [["U1", "4"], ["J1", "3"]]},
              {"name": "GND", "nodes": [["U1", "11"], ["J1", "4"]]}]}
fx("to_gate_unit_pin_1861", s,
   [{"place": "U1#u2", "relative_to": "U1#u1", "side": "below", "gap_mm": 5.08},
    {"anchor": "U1#u1.1", "chain": [{"gap_mm": 2.54}, {"series": "R1"},
                                    {"to": "U1#u2.6", "corner": "vh"}]}],
   # no "netlist_ok": the in-process netlist cannot read a per-unit spec (it
   # fails on this spec with ``draw`` stripped too); kicad-cli's netlist is
   # asserted exact in tests/test_multi_unit_pose_pads_1861.py instead.
   {"decision": "posed", "poses": 2, "claimed": ["INNB"],
    "adopted": ["U1#u2"],
    "place": {"U1#u2": {"relative_to": "U1#u1", "side": "below", "gap_mm": 5.08}}})


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (spec, expected) in FIXTURES.items():
        d = OUT / name
        d.mkdir(exist_ok=True)
        (d / "spec.json").write_text(json.dumps(spec, indent=1) + "\n")
        (d / "expected.json").write_text(json.dumps(expected, indent=1) + "\n")
    (OUT / "README.md").write_text(
        "# draw corpus (SR-1204)\n\nDERIVED fixtures — regenerate with "
        "`scripts/build_draw_corpus.py`; never hand-edit. One fixture per `draw` "
        "verb / geometry / failure mode; `expected.json` records the decision, the "
        "claimed nets and the netlist expectation. Consumed by "
        "`tests/test_draw_corpus.py`.\n\n" +
        "\n".join(f"- `{n}`" for n in FIXTURES) + "\n")
    print(f"wrote {len(FIXTURES)} fixtures under {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
