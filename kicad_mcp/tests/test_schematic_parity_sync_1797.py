"""SR-1797 — the board agrees with the schematic about symbol fields and no-connect pins.

``kicad-cli pcb drc --schematic-parity`` flagged every hinted part ("Missing symbol field
'Subsystem' in footprint") and every no-connect pin ("Pad missing net given by schematic
(unconnected-(U1-Pin_7-Pad7))"). ``schematic_parity_sync`` reads both from the netlist KiCad
exports and writes them onto the emitted board. These pin the text pass on its own, then
the whole thing through ``build_project`` and the real gate.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import schematic_parity_sync as sps

REF = Path(__file__).parent / "datasets/hand_authored_references"

_BOARD = '''(kicad_pcb
\t(net 0 "")
\t(net 1 "VIN")
\t(footprint "kicad_mcp:SOIC8"
\t\t(layer "{layer}")
\t\t(property "Reference" "U1"
\t\t\t(at 0 -1.5 0)
\t\t)
\t\t(property "Value" "10k (1%)"
\t\t\t(at 0 1.5 0)
\t\t)
\t\t(pad "1" smd roundrect
\t\t\t(net 1 "VIN")
\t\t)
\t\t(pad "7" smd roundrect
\t\t\t(net 0 "")
\t\t)
\t\t(pad "8" smd roundrect)
\t)
)
'''


def _board(layer: str = "F.Cu") -> str:
    return _BOARD.replace("{layer}", layer)


def _identity(fields=None, single=None) -> dict:
    return {"fields": fields or {}, "single_pin_nets": single or {}}


def test_nothing_to_say_leaves_the_text_untouched():
    text = _board()
    out, report = sps.sync_board_text(text, _identity())
    assert out is text
    assert report == {"fields_added": 0, "pads_named": 0}


def test_a_symbol_field_lands_hidden_on_the_footprint_after_its_own_properties():
    out, report = sps.sync_board_text(
        _board(), _identity({"U1": {"Role": "buck", "Subsystem": "pwr"}}))
    assert report["fields_added"] == 2
    assert out.index('(property "Value"') < out.index('(property "Role" "buck"') \
        < out.index('(property "Subsystem" "pwr"') < out.index('(pad "1"')
    role = out[out.index('(property "Role"'):out.index('(property "Subsystem"')]
    assert "(hide yes)" in role and '(layer "F.Fab")' in role
    assert out.count("(") == out.count(")")


def test_a_back_side_footprint_gets_the_back_fab_layer():
    out, _ = sps.sync_board_text(_board("B.Cu"), _identity({"U1": {"Role": "x"}}))
    assert '(layer "B.Fab")' in out


def test_a_field_the_footprint_already_has_is_not_written_twice():
    once, _ = sps.sync_board_text(_board(), _identity({"U1": {"Role": "x"}}))
    twice, report = sps.sync_board_text(once, _identity({"U1": {"Role": "x"}}))
    assert twice is once and report["fields_added"] == 0


def test_a_no_connect_pad_takes_the_schematics_name_and_a_new_net_id():
    name = "unconnected-(U1-Pin_7-Pad7)"
    out, report = sps.sync_board_text(_board(), _identity(single={("U1", "7"): name}))
    assert report["pads_named"] == 1
    assert f'\t(net 2 "{name}")\n' in out                      # declared after the last net
    assert out.index('\t(net 1 "VIN")\n') < out.index(f'\t(net 2 "{name}")\n')
    pad7 = out[out.index('(pad "7"'):out.index('(pad "8"')]
    assert f'(net 2 "{name}")' in pad7 and '(net 0 "")' not in pad7


def test_a_pad_with_no_net_form_at_all_is_named_too():
    """The SR-320 library pass-through writes nothing on a netless pad."""
    out, report = sps.sync_board_text(
        _board(), _identity(single={("U1", "8"): "unconnected-(U1-Pad8)"}))
    assert report["pads_named"] == 1
    assert '(net 2 "unconnected-(U1-Pad8)")' in out[out.index('(pad "8"'):]
    assert out.count("(") == out.count(")")


def test_a_net_the_board_already_carries_is_never_renamed():
    out, report = sps.sync_board_text(_board(), _identity(single={("U1", "1"): "/VIN"}))
    assert report["pads_named"] == 0 and '(net 1 "VIN")' in out and "/VIN" not in out


def test_parentheses_inside_a_quoted_value_do_not_end_the_block():
    """``"10k (1%)"`` — and worse, an unbalanced ``"(tbd"`` — is text, not structure."""
    text = _board().replace('"10k (1%)"', '"(tbd"')
    out, report = sps.sync_board_text(text, _identity({"U1": {"Role": "x"}}))
    assert report["fields_added"] == 1
    assert out.index('"(tbd"') < out.index('(property "Role"') < out.index('(pad "1"')


def test_no_schematic_is_reported_not_raised(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_board())
    rep = sps.sync_board_to_schematic(tmp_path / "b.kicad_sch", pcb)
    assert rep["synced"] is False and "no schematic" in rep["reason"]
    assert pcb.read_text() == _board()


# --- through the real gate ----------------------------------------------------------

def _parity(pcb: Path, report: Path) -> list:
    from kicad_mcp.cli import KiCadCli
    rep = KiCadCli().drc(pcb, report_path=report, schematic_parity=True).report or {}
    return rep.get("schematic_parity") or []


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.parametrize("name", ["indicator_not_anchored", "lm2662"])
def test_build_project_ships_no_field_or_no_connect_parity_item(tmp_path, name):
    """indicator_not_anchored's spec gives every part a ``subsystem``; lm2662 has a
    no-connect pin. (The field case was ``flasher_astable`` until SR-1992: its four
    ``Subsystem`` fields were the writer's grouping leaking onto parts the spec gave none,
    and with that fixed its schematic has no field for the board to be missing.)"""
    from kicad_mcp.authoring.project_builder import build_project

    spec = json.loads((REF / name / "spec.json").read_text())
    res = build_project(spec, str(tmp_path), project_name=name, place_board=True)
    pcb = Path(res["files"]["pcb"])
    items = _parity(pcb, tmp_path / "p.json")
    left = [i["description"] for i in items
            if i["type"] == "footprint_symbol_field_mismatch"
            or "unconnected-(" in i["description"]]
    assert not left, left
    sync = res["schematic_sync"]
    assert sync["synced"] and sync["fields_added"] + sync["pads_named"] > 0
