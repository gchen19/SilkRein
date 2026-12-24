"""#685 — a declared ``nets[].current_a`` is never dropped silently.

It was, twice: a spec with no ``board`` block got no net settings at all, and a
net NAMED like half of a differential pair kept the 0.2 mm pair class whatever it
declared (``MOTOR_P`` / ``MOTOR_N`` at 3 A, while ``SPK+`` / ``SPK-`` got 1.40 mm).
"""
from __future__ import annotations

import json

import pytest
from silkrein.analysis.analysis.pdn import trace_min_width_mm
from silkrein.authoring.authoring import build_project
from silkrein.layout.authoring.declared_current import declared_current_warnings
from silkrein.layout.authoring.net_settings import _board_net_settings
from silkrein.layout.authoring.pcb.clearance_rules import for_board
from silkrein.layout.authoring.pcb_writer import build_pcb
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

PARTS = [
    {"ref": "U1", "value": "drv", "footprint": "SOIC-8", "at_mm": [100, 60]},
    {"ref": "J1", "value": "in", "footprint": "0805", "at_mm": [90, 60]},
    {"ref": "C1", "value": "10u", "footprint": "0805", "at_mm": [110, 60]},
]


def _rail(amps=None, board=None) -> dict:
    net = {"name": "+5V", "nodes": [["J1", "1"], ["U1", "1"], ["C1", "1"]]}
    return _spec([net], amps, board)


def _pair(a: str, b: str, amps=None, board=None) -> dict:
    return _spec([{"name": a, "nodes": [["J1", "1"], ["U1", "1"]]},
                  {"name": b, "nodes": [["C1", "1"], ["U1", "2"]]}], amps, board)


def _spec(nets: list[dict], amps, board) -> dict:
    if amps is not None:
        nets = [{**n, "current_a": amps} for n in nets]
    spec = {"parts": PARTS, "nets": [
        *nets, {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"], ["C1", "2"]]}]}
    return spec if board is None else {**spec, "board": board}


def _class_of(ns: dict, net: str) -> dict:
    name = next(p["netclass"] for p in ns["netclass_patterns"] if p["pattern"] == net)
    return next(c for c in ns["classes"] if c["name"] == name)


def _build(spec: dict, out) -> tuple[dict, dict]:
    """``(result, .kicad_pro)`` of a board-only build."""
    res = build_project(json.loads(json.dumps(spec)), out, project_name="b",
                        schematic=False, place_board=False)
    return res, json.loads((out / "b.kicad_pro").read_text())


def _about(result: dict, net: str) -> list[str]:
    return [w for w in result.get("warnings") or [] if w.startswith(f"net {net!r} ")]


# --- no ``board`` block ------------------------------------------------------

def test_boardless_current_sizes_the_same_class_as_a_default_board(tmp_path):
    _, bare = _build(_rail(3.0), tmp_path / "a")
    _, boarded = _build(_rail(3.0, board={"layers": 2}), tmp_path / "b")
    assert _class_of(bare["net_settings"], "+5V")["name"] == "Current_1.40mm"
    assert bare["net_settings"] == boarded["net_settings"]


def test_boardless_current_reaches_a_bare_board(tmp_path):
    build_pcb(_rail(3.0), tmp_path / "b.kicad_pcb")
    pro = json.loads((tmp_path / "b.kicad_pro").read_text())
    assert _class_of(pro["net_settings"], "+5V")["track_width"] == pytest.approx(1.4)


def test_boardless_spec_without_a_current_has_no_net_settings(tmp_path):
    _, pro = _build(_rail(), tmp_path)
    assert "net_settings" not in pro
    assert _board_net_settings(parse_spec(_rail())) is None


def test_the_placer_holds_the_rules_the_project_will_carry(tmp_path):
    """``for_board`` predicts the project ``build_pcb`` is about to write."""
    pcb = tmp_path / "b.kicad_pcb"
    predicted = for_board(pcb, parse_spec(_rail(3.0)))
    build_pcb(_rail(3.0), pcb)
    written = for_board(pcb)
    assert (predicted.source, written.source) == ("build", "project")
    assert predicted.classes == written.classes
    assert predicted.patterns == written.patterns
    assert for_board(tmp_path / "x.kicad_pcb", parse_spec(_rail())).source == "kicad_default"


# --- pair-like names ---------------------------------------------------------

@pytest.mark.parametrize("names", [("MOTOR_P", "MOTOR_N"), ("USB_D+", "USB_D-")])
def test_current_replaces_a_pair_class_too_narrow_for_it(tmp_path, names):
    res, pro = _build(_pair(*names, 3.0, board={"layers": 2}), tmp_path)
    for net in names:
        assert _class_of(pro["net_settings"], net)["name"] == "Current_1.40mm"
        (line,) = _about(res, net)
        assert "DiffPair" in line and "Current_1.40mm" in line


def test_a_pair_wide_enough_for_its_current_is_left_alone(tmp_path):
    res, small = _build(_pair("MOTOR_P", "MOTOR_N", 0.1, board={"layers": 2}), tmp_path / "a")
    _, none = _build(_pair("MOTOR_P", "MOTOR_N", board={"layers": 2}), tmp_path / "b")
    assert small == none
    assert _class_of(small["net_settings"], "MOTOR_P")["name"] == "DiffPair"
    assert not _about(res, "MOTOR_P")


def test_one_sided_current_names_the_partner_left_narrow(tmp_path):
    spec = _pair("MOTOR_P", "MOTOR_N", board={"layers": 2})
    spec["nets"][0]["current_a"] = 3.0
    res, pro = _build(spec, tmp_path)
    assert _class_of(pro["net_settings"], "MOTOR_N")["name"] == "DiffPair"
    (line,) = _about(res, "MOTOR_P")
    assert "'MOTOR_N' declares no current" in line


@pytest.mark.parametrize("target", [{"pair": ["MOTOR_P", "MOTOR_N"]}, {"netclass": "DiffPair"}])
def test_a_declared_pair_impedance_is_kept_and_warned_about(tmp_path, target):
    board = {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
             "impedance_targets": [{**target, "zdiff": 100}]}
    res, pro = _build(_pair("MOTOR_P", "MOTOR_N", 3.0, board=board), tmp_path)
    cls = _class_of(pro["net_settings"], "MOTOR_P")
    assert cls["name"] == "DiffPair"
    assert cls["track_width"] < trace_min_width_mm(3.0)
    (line,) = _about(res, "MOTOR_P")
    assert "class width was kept" in line


def test_a_power_net_tagged_as_a_pair_is_still_sized_by_its_current():
    """The pair tag alone (class ``Power``) used to drop the current too."""
    ns = _board_net_settings(parse_spec(_pair("+12V_P", "+12V_N", 3.0, board={"layers": 2})))
    assert _class_of(ns, "+12V_P")["track_width"] >= trace_min_width_mm(3.0)


def test_a_current_on_a_net_in_no_class_is_warned_about():
    """A width assigned by other means (or by nothing) still answers for the current."""
    circuit = parse_spec(_rail(3.0))
    ns = _board_net_settings(circuit)
    ns["netclass_patterns"] = [p for p in ns["netclass_patterns"] if p["pattern"] != "+5V"]
    (line,) = declared_current_warnings(circuit, ns)
    assert "'Default' is 0.2 mm" in line
