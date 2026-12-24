"""#548 — small holes in a footprint's own pads against the fab's drill minimum.

The stock ESP32-S3-WROOM-1 has 12 plated 0.2 mm holes in its ground pad. JLCPCB
drills 0.2 mm on 2 layers, so a JLC board gets a pad-only ``hole_size`` rule and
DRC is clean; a profile that does not drill it names the part and the way out,
before the build and in it. ``kicad-cli pcb drc`` is the oracle.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.core.authoring.pad_hole_rule import (
    PadHoles,
    apply_pad_hole_rule,
    pad_hole_conflicts,
    pad_hole_dru_rule,
    pad_hole_floor,
    read_pad_holes,
    scan_board_pad_holes,
)
from silkrein.parts.authoring.library_footprint import resolve_library_footprint_path

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.board_spec import parse_board_spec
from kicad_mcp.authoring.board_spec_fabs import FAB_PROFILES
from kicad_mcp.cli import KiCadCli

_ESP = "RF_Module:ESP32-S3-WROOM-1"
_QFN = "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm_ThermalVias"


def _pad(kind: str, drill: str, num: str = "1") -> str:
    return f'(pad "{num}" {kind} circle (at 0 0) (size 0.6 0.6) (drill {drill}) (layers "*.Cu"))'


def _fp(ref: str, *pads: str, name: str = "x:y") -> str:
    return (f'(footprint "{name}" (layer "F.Cu")\n\t(property "Reference" "{ref}" (at 0 0 0))\n\t'
            + "\n\t".join(pads) + "\n)\n")


def _board(profile="jlcpcb_2layer", layers=2, **rules):
    raw = {"layers": layers, "fab_profile": profile}
    if rules:
        raw["design_rules"] = rules
    return parse_board_spec(raw)


def _write(tmp_path: Path, *fps: str) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb\n" + "".join(fps) + ")\n")
    return pcb


def test_the_recorded_minimums():
    for key in ("jlcpcb_2layer", "jlcpcb_4layer", "jlcpcb_6layer", "jlcpcb_multilayer"):
        assert pad_hole_floor(FAB_PROFILES[key]) == 0.20
        assert FAB_PROFILES[key].min_hole_mm == 0.30     # still what sizes a via
    assert pad_hole_floor(FAB_PROFILES["generic_2layer"]) == 0.30
    assert pad_hole_floor(FAB_PROFILES["oshpark_2layer"]) == 0.254
    assert pad_hole_floor(FAB_PROFILES["jlcpcb_hdi_6layer"]) == 0.15


def test_reading_holes_slots_and_kinds():
    text = _fp("U1", _pad("thru_hole", "0.2"), _pad("thru_hole", "0.2"),
               _pad("thru_hole", "oval 1.2 0.25"), _pad("np_thru_hole", "0.2"),
               _pad("thru_hole", "0.3"),
               '(pad "2" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))',
               '(pad "3" thru_hole circle (at 0 0) (size 1 1) (drill (offset 0.1 0)))')
    assert read_pad_holes(text, below_mm=0.3) == [
        PadHoles("U1", "x:y", True, 0.2, 2), PadHoles("U1", "x:y", True, 0.25, 1),
        PadHoles("U1", "x:y", False, 0.2, 1)]


def test_the_rule_is_added_once_and_keeps_the_users_rules(tmp_path):
    pcb = _write(tmp_path, _fp("U1", _pad("thru_hole", "0.2")),
                 _fp("U2", _pad("thru_hole", "0.8")))
    dru = pcb.with_suffix(".kicad_dru")
    mine = '(version 1)\n(rule "mine"\n\t(constraint clearance (min 0.3mm)))'
    dru.write_text(mine)
    rule, warnings = apply_pad_hole_rule(pcb, _board())
    assert warnings == [] and rule == {"min_mm": 0.2, "refs": ["U1"], "dru": str(dru),
                                       "action": "appended"}
    text = dru.read_text()
    assert text == mine + "\n" + pad_hole_dru_rule(0.2) + "\n"
    assert apply_pad_hole_rule(pcb, _board())[0]["action"] == "kept_existing"
    assert dru.read_text() == text


def test_a_board_that_no_longer_qualifies_loses_the_rule(tmp_path):
    small = _write(tmp_path, _fp("U1", _pad("thru_hole", "0.2")))
    dru = small.with_suffix(".kicad_dru")
    mine = '(version 1)\n(rule "mine"\n\t(constraint clearance (min 0.3mm)))\n'
    dru.write_text(mine)
    for other in (_board("oshpark_2layer"), _board("generic_2layer"), _board(min_hole_mm=0.35)):
        apply_pad_hole_rule(small, _board())
        assert "pad_hole_size" in dru.read_text()
        assert apply_pad_hole_rule(small, other)[0] is None
        assert dru.read_text() == mine
    apply_pad_hole_rule(small, _board())      # the part is swapped for one without holes
    _write(tmp_path, _fp("U1", _pad("thru_hole", "1.0")))
    assert apply_pad_hole_rule(small, _board()) == (None, [])
    assert dru.read_text() == mine


def test_another_minimum_is_rewritten_and_a_users_own_rule_is_not(tmp_path):
    pcb = _write(tmp_path, _fp("U1", _pad("thru_hole", "0.2")))
    dru = pcb.with_suffix(".kicad_dru")
    dru.write_text("(version 1)\n" + pad_hole_dru_rule(0.15) + "\n")
    assert apply_pad_hole_rule(pcb, _board())[0]["action"] == "rewritten"
    assert dru.read_text() == "(version 1)\n" + pad_hole_dru_rule(0.2) + "\n"
    theirs = ('(version 1)\n(rule "pad_hole_size"\n\t(constraint hole_size (min 0.1mm))\n'
              '\t(condition "A.Reference == \'U1\'"))\n')
    dru.write_text(theirs)
    assert apply_pad_hole_rule(pcb, _board())[0]["action"] == "kept_existing"
    apply_pad_hole_rule(pcb, _board("generic_2layer"))
    assert dru.read_text() == theirs


@pytest.mark.parametrize("board", [_board("generic_2layer"), None,
                                   _board(min_hole_mm=0.35)])
def test_no_rule_where_the_fab_or_the_spec_says_no(tmp_path, board):
    pcb = _write(tmp_path, _fp("U1", _pad("thru_hole", "0.2")))
    rule, warnings = apply_pad_hole_rule(pcb, board)
    assert rule is None and len(warnings) == 1 and "U1" in warnings[0]
    assert not pcb.with_suffix(".kicad_dru").exists()


def test_an_ordinary_board_gets_neither(tmp_path):
    pcb = _write(tmp_path, _fp("J1", _pad("thru_hole", "1.0")))
    assert apply_pad_hole_rule(pcb, _board()) == (None, [])
    assert not pcb.with_suffix(".kicad_dru").exists()


def test_a_conflict_names_the_parts_and_a_choice_that_works():
    hole = PadHoles("U1", _ESP, True, 0.2, 12)
    twin = PadHoles("U2", _ESP, True, 0.2, 12)
    (c,) = pad_hole_conflicts([hole, twin], _board("generic_2layer"))
    assert c["refs"] == ["U1", "U2"] and c["profiles"] == ["jlcpcb_2layer"]
    assert (c["requested"], c["minimum"], c["severity"]) == (0.2, 0.3, "warning")
    assert "at 2 layers: jlcpcb_2layer" in c["message"]
    # following the advice clears it
    assert pad_hole_conflicts([hole], _board(c["profiles"][0])) == []
    # the spec's own number is the cause: say so rather than send them elsewhere
    (own,) = pad_hole_conflicts([hole], _board(min_hole_mm=0.35))
    assert "drop board.design_rules.min_hole_mm" in own["message"]
    # nothing drills 0.15 on 2 layers in the catalog, and the message says that
    (hdi,) = pad_hole_conflicts([PadHoles("U3", "a:b_ThermalVias", True, 0.15, 1)], _board())
    assert "only at another layer count: jlcpcb_hdi_6layer" in hdi["message"]
    assert "without _ThermalVias" in hdi["message"]


def test_an_unknown_layer_count_is_not_called_another_one():
    text = "(kicad_pcb\n" + _fp("U1", _pad("thru_hole", "0.2")) + ")"
    (v,) = scan_board_pad_holes(text, FAB_PROFILES["generic_2layer"], None)
    assert "another layer count" not in v["message"] and "jlcpcb_2layer" in v["message"]


def test_the_relaxed_floor_is_for_plated_holes_only():
    npth = PadHoles("U1", "a:b", False, 0.2, 1)
    (c,) = pad_hole_conflicts([npth], _board())
    assert c["minimum"] == 0.3 and "non-plated" in c["message"]


def test_a_written_board_is_graded_as_an_error():
    text = "(kicad_pcb\n" + _fp("U1", _pad("thru_hole", "0.2")) + ")"
    (v,) = scan_board_pad_holes(text, FAB_PROFILES["generic_2layer"], 2)
    assert v["severity"] == "error" and v["rule"] == "pad hole"
    assert scan_board_pad_holes(text, FAB_PROFILES["jlcpcb_2layer"], 2) == []


_needs_stock = pytest.mark.skipif(
    shutil.which("kicad-cli") is None or resolve_library_footprint_path(_ESP)[0] is None,
    reason="kicad-cli or KiCad's stock footprints not installed")


def _spec(profile: str, footprint: str = _ESP) -> dict:
    return {"parts": [{"ref": "U1", "symbol": _ESP, "value": "ESP32-S3-WROOM-1",
                       "footprint": footprint, "pcb_at_mm": [30, 30]}],
            "nets": [{"name": "GND", "nodes": [["U1", "1"]]}],
            "board": {"layers": 2, "outline_mm": [60, 60], "fab_profile": profile}}


def _drill_errors(pcb: Path, out: Path) -> list[str]:
    drc = KiCadCli().drc(pcb, report_path=out, schematic_parity=False).report
    return [i["description"] for v in drc["violations"]
            if v["type"] == "drill_out_of_range" for i in v["items"]]


@_needs_stock
def test_the_esp32_module_is_clean_on_jlc_2_layer_and_a_small_via_is_not(tmp_path):
    res = pb.build_project(_spec("jlcpcb_2layer"), tmp_path, project_name="b", schematic=False)
    pcb = Path(res["files"]["pcb"])
    assert not [w for w in res["warnings"] if "pad hole" in w]
    assert _drill_errors(pcb, tmp_path / "a.json") == []
    pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    assert pro["board"]["design_settings"]["rules"]["min_through_hole_diameter"] == 0.3

    text = pcb.read_text().rstrip()
    pcb.write_text(text[:-1] + '(via (at 50 50) (size 0.6) (drill 0.2) '
                               '(layers "F.Cu" "B.Cu") (net 1))\n)\n')
    (via,) = _drill_errors(pcb, tmp_path / "b.json")
    assert via.startswith("Via")
    # the control: without the rule the 12 pad holes are back
    pcb.with_suffix(".kicad_dru").write_text("(version 1)\n")
    assert len(_drill_errors(pcb, tmp_path / "c.json")) == 13


@_needs_stock
def test_the_generic_build_names_the_conflict_the_first_time(tmp_path):
    res = pb.build_project(_spec("generic_2layer"), tmp_path, project_name="b", schematic=False)
    (w,) = [w for w in res["warnings"] if "pad hole" in w]
    assert "U1" in w and "jlcpcb_2layer" in w
    assert len(_drill_errors(Path(res["files"]["pcb"]), tmp_path / "a.json")) == 12


@_needs_stock
def test_a_rebuild_on_another_fab_drops_the_rule(tmp_path):
    """The rule a JLC build wrote must not hide the holes from the next fab's DRC."""
    counts = []
    for profile in ("jlcpcb_2layer", "generic_2layer", "oshpark_2layer", "jlcpcb_2layer"):
        res = pb.build_project(_spec(profile), tmp_path, project_name="b", schematic=False)
        counts.append(len(_drill_errors(Path(res["files"]["pcb"]), tmp_path / "a.json")))
    assert counts == [0, 12, 12, 0]


@_needs_stock
def test_validate_against_fab_says_so_before_any_build(tmp_path):
    from silkrein.server.tools.fab import validate_against_fab

    def pad_items(res, key="warnings"):
        return [w for w in res[key] if w["rule"] == "pad hole"]

    (w,) = pad_items(validate_against_fab(_spec("generic_2layer")))
    assert w["refs"] == ["U1"] and w["count"] == 12 and w["profiles"] == ["jlcpcb_2layer"]
    (q,) = pad_items(validate_against_fab(_spec("oshpark_2layer", _QFN)))
    assert "without _ThermalVias" in q["message"]
    assert pad_items(validate_against_fab(_spec("jlcpcb_2layer"))) == []

    pcb = Path(pb.build_project(_spec("jlcpcb_2layer"), tmp_path, project_name="b",
                                schematic=False)["files"]["pcb"])
    ok = validate_against_fab(routed_pcb=str(pcb), fab_profile="jlcpcb_2layer")
    assert pad_items(ok, "violations") == []
    bad = validate_against_fab(routed_pcb=str(pcb), fab_profile="generic_2layer")
    assert not bad["ok"] and len(pad_items(bad, "violations")) == 1


@_needs_stock
def test_build_pcb_and_ensure_project_file_ship_the_rule(tmp_path):
    from silkrein.authoring.project_file import ensure_project_file

    from kicad_mcp.authoring import build_pcb

    pcb = tmp_path / "b.kicad_pcb"
    assert build_pcb(_spec("jlcpcb_2layer"), pcb)["pad_hole_rule"]["refs"] == ["U1"]
    for ext in (".kicad_pro", ".kicad_dru"):
        pcb.with_suffix(ext).unlink()
    res = ensure_project_file(pcb, fab_profile="jlcpcb_2layer")
    assert res["pad_hole_rule"]["min_mm"] == 0.2 and "warnings" not in res
    assert _drill_errors(pcb, tmp_path / "a.json") == []
    pcb.with_suffix(".kicad_pro").unlink()
    pcb.with_suffix(".kicad_dru").unlink()
    res = ensure_project_file(pcb, fab_profile="generic_2layer")
    assert res["pad_hole_rule"] is None and "jlcpcb_2layer" in res["warnings"][0]
