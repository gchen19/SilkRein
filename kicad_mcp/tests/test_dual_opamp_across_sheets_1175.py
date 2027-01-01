"""#1175 — a net drawn only as wire on a part placed per unit keeps its name when it goes on
to another sheet. The label pass looked the pins up by the part's ref, but such a part is
stored by its units' names (``U1#u2``), so the output of a dual op-amp's follower was open.
"""
from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch.gd_bridge import _gd_backfill_cross_sheet_labels, _on_own_wire
from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, WireSeg

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")

AMP = {"ref": "U1", "value": "LM358", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
       "symbol": "Amplifier_Operational:LM358", "sheet": "A"}
NETS = {"+5V": [["U1", "8"], ["C1", "1"], ["J1", "1"]],
        "GND": [["U1", "4"], ["C1", "2"], ["J1", "2"]],
        "IN": [["U1", "3"], ["J1", "3"]],
        "MID": [["U1", "1"], ["U1", "2"], ["U1", "5"], ["J1", "4"]],
        "OUT": [["U1", "7"], ["U1", "6"], ["J1", "5"]]}


def _spec(amps: list[dict]) -> dict:
    return {"parts": [*amps,
                      {"ref": "C1", "value": "100nF", "symbol": "Device:C", "sheet": "A",
                       "footprint": "Capacitor_SMD:C_0603_1608Metric"},
                      {"ref": "J1", "value": "IO", "symbol": "Connector:Conn_01x05_Pin",
                       "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical",
                       "sheet": "B"}],
            "nets": [{"name": n, "nodes": p} for n, p in NETS.items()]}


@needs_cli
@pytest.mark.parametrize("amps", [[AMP], [{**AMP, "unit": u} for u in (1, 2, 3)]],
                         ids=["listed_once", "once_per_unit"])
def test_two_followers_reach_the_other_sheet(tmp_path, amps):
    """With the default settings, which refuse a build with an open net."""
    res = build_project(_spec(amps), tmp_path, project_name="p")
    report = res["netlist_partition"]
    assert res["ok"] and report["checked"] and report["ok"], report
    assert (report["split"], report["merged"], report["renamed"]) == ([], [], [])


class _Catalog:
    """A dual gate: pins 1-3 are unit 1, 4-6 unit 2, 7 and 8 are drawn on both."""

    def is_multi_unit(self, _lib) -> bool:
        return True

    def pin_unit(self, _lib, pad: str) -> int:
        return {"1": 1, "2": 1, "3": 1, "4": 2, "5": 2, "6": 2}.get(pad, 0)


@pytest.fixture
def sheet(monkeypatch):
    """A placed dual gate whose pin ``n`` has its tip at ``(10 * n, unit)``, facing right."""
    from kicad_mcp.authoring.sch import geometry
    monkeypatch.setattr(geometry, "pin_world_position",
                        lambda part, pad, _c: (10.0 * int(pad), float(part.unit)))
    monkeypatch.setattr(geometry, "pin_outward_unit", lambda *_a: (1.0, 0.0))
    parts = {f"U1#u{u}": SimpleNamespace(ref=f"U1#u{u}", unit=u, symbol="x:dual", footprint="")
             for u in (1, 2)}
    return SimpleNamespace(parts=parts, catalog=_Catalog(), geometry=SimpleNamespace(
        labels=[], power_symbols=[], wires=[]))


def _name(sheet, nodes):
    net = SimpleNamespace(name="N", nodes=nodes)
    return _gd_backfill_cross_sheet_labels(sheet, SimpleNamespace(nets=[net]), {"N": "out"}, {})


@pytest.mark.parametrize(("pad", "at"), [("2", (20.0, 1.0)), ("5", (50.0, 2.0)),
                                         ("7", (70.0, 1.0))], ids=["unit1", "unit2", "common"])
def test_the_name_goes_on_the_unit_that_draws_the_pin(sheet, pad, at):
    assert _name(sheet, [("U1", pad)]) == ["N"]
    assert [lab.at for lab in sheet.geometry.labels] == [at]


def test_a_part_placed_whole_is_named_before_a_unit(sheet):
    """Such a sheet had its label before, and keeps it where it was."""
    sheet.parts["X1"] = SimpleNamespace(ref="X1", unit=1, symbol="x:r", footprint="")
    assert _name(sheet, [("U1", "5"), ("X1", "3")]) == ["N"]
    assert [lab.at for lab in sheet.geometry.labels] == [(30.0, 1.0)]


def test_a_pin_whose_wire_runs_under_the_text_is_passed_over(sheet):
    sheet.geometry.wires.append(WireSeg((40.0, 2.0), (45.0, 2.0), "N"))
    _name(sheet, [("U1", "4"), ("U1", "5")])
    assert [lab.at for lab in sheet.geometry.labels] == [(50.0, 2.0)]
    left = LabelGlyph(at=(40.0, 2.0), net="N", justify="right")
    assert not _on_own_wire(sheet, left)


def test_a_net_no_pin_is_found_for_is_said(sheet):
    with pytest.warns(UserWarning, match="'N' goes on to another sheet"):
        assert _name(sheet, [("U9", "1")]) == []
    assert sheet.geometry.labels == []
