"""#576: a fetched footprint reaches the board whole. Only its numbered pads used
to be copied, so a connector lost its pegs, slots, silkscreen and keepouts."""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.layout.authoring import pcb_writer
from silkrein.parts.authoring import footprint_resolver as fr

from .conftest import seeded_footprints
from .test_database_sources_576 import sym
from .test_phase11d_real_footprints import FakeResult

CONNECTOR = """(footprint "USB_X"
  (version 20241229) (generator "t") (layer "F.Cu") (attr smd)
  (property "Reference" "REF**" (at 0 -4 0) (layer "F.SilkS")
    (effects (font (size 1 1) (thickness 0.15))))
  (property "Value" "USB_X" (at 0 4 0) (layer "F.Fab")
    (effects (font (size 1 1) (thickness 0.15))))
  (fp_line (start -5 -3) (end 5 -3) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))
  (fp_rect (start -6 -5) (end 6 5) (stroke (width 0.05) (type solid)) (fill no) (layer "F.CrtYd"))
  (pad "1" smd rect (at -1 0) (size 0.6 1.2) (layers "F.Cu" "F.Mask" "F.Paste"))
  (pad "2" smd rect (at 1 0) (size 0.6 1.2) (layers "F.Cu" "F.Mask" "F.Paste"))
  (pad "" np_thru_hole circle (at -3 1) (size 0.65 0.65) (drill 0.65) (layers "*.Cu" "*.Mask"))
  (pad "SH" thru_hole oval (at 4 0) (size 1.2 2.2) (drill oval 0.6 1.7) (layers "*.Cu" "*.Mask"))
  (zone (net 0) (net_name "") (layers "F.Cu") (hatch full 0.5) (connect_pads (clearance 0))
    (min_thickness 0.25)
    (keepout (tracks not_allowed) (vias not_allowed) (pads allowed) (copperpour not_allowed)
      (footprints allowed))
    (fill (thermal_gap 0.5) (thermal_bridge_width 0.5))
    (polygon (pts (xy -2 2) (xy 2 2) (xy 2 3) (xy -2 3)))))
"""


@pytest.fixture(scope="module", autouse=True)
def _catalog_as_it_was():
    with seeded_footprints("11d:USBX"):
        yield


def _resolve(tmp_path: Path, text: str, *, symbol: str | None = None, **part):
    kmod = tmp_path / "USB_X.kicad_mod"
    kmod.write_text(text)
    result = FakeResult(kmod)
    result.symbol_path = None
    if symbol:
        result.symbol_path = tmp_path / "s.kicad_sym"
        result.symbol_path.write_text(symbol)
    circuit = {"parts": [{"ref": "J1", "type": "connector", "mpn": "USBX", **part}]}
    return fr.resolve_circuit_footprints(
        circuit, tmp_path / "lib.pretty",
        fetch_fn=lambda _mpn, _dir, manufacturer=None: result)


def _board_text(circuit: dict, out: Path) -> str:
    part = pcb_writer.PartSpec(
        ref="J1", value="USBX", symbol="Device:R",
        footprint=circuit["parts"][0]["footprint"], at_mm=(50, 50))
    pcb_writer.build_pcb(pcb_writer.CircuitSpec(parts=[part], nets=[]), out)
    return out.read_text()


def test_holes_slots_silk_and_keepouts_reach_the_board(tmp_path):
    circuit, report = _resolve(tmp_path, CONNECTOR)
    assert report.ok and report.resolved, report.fallback
    board = "".join(_board_text(circuit, tmp_path / "b.kicad_pcb").split())
    assert "np_thru_holecircle" in board
    assert "(drilloval0.61.7)" in board
    assert '(end5-3)(stroke(width0.12)(typesolid))(layer"F.SilkS")' in board
    assert "(keepout(tracksnot_allowed)" in board


def test_a_legacy_file_keeps_its_pads_and_says_what_is_missing(tmp_path):
    legacy = ('(module USB_X (layer F.Cu) (attr smd)'
              ' (pad 1 smd rect (at -1 0) (size 0.6 1.2) (layers F.Cu F.Mask F.Paste))'
              ' (pad 2 smd rect (at 1 0) (size 0.6 1.2) (layers F.Cu F.Mask F.Paste)))')
    circuit, report = _resolve(tmp_path, legacy)
    assert report.resolved, report.fallback
    assert "only its numbered pads reach the board" in str(report.to_dict())
    assert pcb_writer.FOOTPRINT_CATALOG[circuit["parts"][0]["footprint"]]["pads"]


@pytest.mark.parametrize(("pins", "ok"), [(("1", "2"), True), (("1", "9"), False)])
def test_the_fetched_symbol_checks_the_fetched_footprint(tmp_path, pins, ok):
    text = sym("USBX").replace('(number "2")', f'(number "{pins[1]}")')
    _circuit, report = _resolve(tmp_path, CONNECTOR, symbol=text)
    assert bool(report.resolved) is ok
    if not ok:
        assert "no pad for pins 9" in report.fallback[0]["reason"]
