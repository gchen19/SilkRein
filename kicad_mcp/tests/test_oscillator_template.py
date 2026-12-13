"""Crystal-oscillator template emitter (sch/oscillator_template.py).

The general placer + router can't reproduce the hand-wired oscillator
(two OSC legs that must route disjoint past the decoupler); the template
instead LITERALLY COPIES the reference geometry — crystal + two load caps
at fixed positions, XTAL nets emitted as the reference's exact wires +
junctions, zero labels. This locks in: (1) the motif is detected, (2) a
cluster-architecture build of crystal_load_caps draws the XTAL nets as
WIRES with no netlabels (the bar the lex tuple / ERC missed).
"""
import json
from pathlib import Path

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.oscillator_template import detect_oscillator_motifs
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

_REFS = Path(__file__).parent / "datasets" / "hand_authored_references"
_FIX = _REFS / "crystal_load_caps"
# crystal_rotated is crystal_load_caps with U1 rotated 90° — the OSC pins
# land on a different edge, so it exercises the template's rigid-rotatable
# placement (the whole oscillator group reorients to follow the pins).
_FIX_ROT = _REFS / "crystal_rotated"

_LABEL_KINDS = {Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL}


def _spec():
    return json.loads((_FIX / "spec.json").read_text())


def test_detects_crystal_motif():
    spec = _spec()
    circuit = pcb_writer.parse_spec(spec, strict=False)
    cat = SymbolCatalog(preloaded=spec.get("_lib_symbols", {}))
    motifs = detect_oscillator_motifs(circuit, cat)
    assert len(motifs) == 1
    m = motifs[0]
    assert m.crystal_ref == "Y1"
    # both legs reach the same chip, each with its own load cap
    assert m.chip_ref == "U1"
    assert {m.cap_in_ref, m.cap_out_ref} == {"Cl1", "Cl2"}
    assert m.xtal_in_net != m.xtal_out_net


# --- SR-492: load caps without an explicit `symbol` ---------------------------

def _unsymboled_cap_spec():
    """A 32.768 kHz crystal whose two load caps declare NO ``symbol``.

    Legal: ``PartSpec.symbol`` is ``Optional[str]`` and defaults to ``None`` —
    the writer resolves ``Device:C`` from the ref + footprint at emit time.
    """
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "QFN-32",
             "symbol": "Connector_Generic:Conn_01x32", "at_mm": [120.0, 100.0]},
            {"ref": "Y1", "value": "32.768kHz",
             "footprint": "Crystal:Crystal_SMD_3215-2Pin_3.2x1.5mm",
             "symbol": "Device:Crystal", "at_mm": [150.0, 100.0]},
            {"ref": "C3", "value": "12p", "footprint": "0402",
             "at_mm": [150.0, 90.0]},
            {"ref": "C4", "value": "12p", "footprint": "0402",
             "at_mm": [150.0, 110.0]},
            {"ref": "C1", "value": "100nF", "footprint": "0402",
             "symbol": "Device:C", "at_mm": [110.0, 90.0]},
        ],
        "nets": [
            {"name": "XL1", "nodes": [["Y1", "1"], ["C3", "1"], ["U1", "17"]]},
            {"name": "XL2", "nodes": [["Y1", "2"], ["C4", "1"], ["U1", "18"]]},
            {"name": "GND", "nodes": [["C3", "2"], ["C4", "2"], ["C1", "2"],
                                      ["U1", "1"]]},
            {"name": "+3V3", "nodes": [["U1", "2"], ["C1", "1"]]},
        ],
    }


def test_unsymboled_load_caps_do_not_crash_detection():
    """SR-492 — ``catalog.pin_numbers(None)`` raised ``TypeError: argument of
    type 'NoneType' is not iterable``, sinking the whole build for any spec
    with an unsymboled capacitor on a crystal net."""
    circuit = pcb_writer.parse_spec(_unsymboled_cap_spec())
    motifs = list(detect_oscillator_motifs(circuit, SymbolCatalog()))
    assert motifs, "oscillator motif should still be detected"


def test_unsymboled_load_caps_are_recognised_as_the_legs():
    """Not merely 'does not crash' — the caps must be found, which is the
    point of resolving the same default symbol the writer will emit."""
    circuit = pcb_writer.parse_spec(_unsymboled_cap_spec())
    (motif,) = list(detect_oscillator_motifs(circuit, SymbolCatalog()))
    assert motif.chip_ref == "U1"
    assert motif.crystal_ref == "Y1"
    assert {motif.cap_in_ref, motif.cap_out_ref} == {"C3", "C4"}




# --- SR-2030: one crystal predicate for the scorer and the emitter ------------

def _bead_spec(bead_value="600R@100MHz", bead_ref="L1",
               bead_symbol="Device:FerriteBead"):
    """A ferrite bead between two supply pins of one chip, a cap to GND on
    each side — the same SHAPE as a crystal with its two load caps."""
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "QFN-32",
             "symbol": "Connector_Generic:Conn_01x32", "at_mm": [120.0, 100.0]},
            {"ref": bead_ref, "value": bead_value, "footprint": "0603",
             "symbol": bead_symbol, "at_mm": [150.0, 100.0]},
            {"ref": "C10", "value": "100nF", "footprint": "0402",
             "symbol": "Device:C", "at_mm": [150.0, 90.0]},
            {"ref": "C5", "value": "100nF", "footprint": "0402",
             "symbol": "Device:C", "at_mm": [150.0, 110.0]},
        ],
        "nets": [
            {"name": "+5V", "nodes": [[bead_ref, "1"], ["C10", "1"],
                                      ["U1", "4"]]},
            {"name": "AVCC", "nodes": [[bead_ref, "2"], ["C5", "1"],
                                       ["U1", "18"]]},
            {"name": "GND", "nodes": [["C10", "2"], ["C5", "2"], ["U1", "1"]]},
        ],
    }


def test_bead_rated_at_a_frequency_is_not_drawn_as_a_crystal():
    """SR-2030 — the emitter's crystal test read ``"hz" in value``, so a bead
    valued "600R@100MHz" became the crystal of an oscillator motif and its
    decoupling caps the load caps. rs485_node escaped only by node order."""
    circuit = pcb_writer.parse_spec(_bead_spec(), strict=False)
    assert list(detect_oscillator_motifs(circuit, SymbolCatalog())) == []


def test_two_pin_part_valued_as_a_frequency_is_still_a_crystal():
    """The control: same topology, a value that IS a frequency."""
    circuit = pcb_writer.parse_spec(
        _bead_spec(bead_value="16MHz", bead_ref="L1",
                   bead_symbol="Device:L"), strict=False)
    (motif,) = list(detect_oscillator_motifs(circuit, SymbolCatalog()))
    assert motif.crystal_ref == "L1"


def test_scorer_and_emitter_share_the_crystal_predicate():
    from kicad_mcp.authoring.sch import (
        boundary_score_attach, crystal_predicate, oscillator_template)
    assert boundary_score_attach.is_crystal is crystal_predicate.is_crystal
    assert oscillator_template.is_crystal is crystal_predicate.is_crystal


def test_is_crystal_clauses():
    from kicad_mcp.authoring.sch.crystal_predicate import is_crystal
    assert is_crystal("Y1", None, None)
    assert is_crystal("J1", "Device:Crystal_GND24", "")
    assert is_crystal("L9", "Device:L", "32.768 kHz")
    # An uncatalogued crystal carries a placeholder connector symbol and a
    # value the frequency test does not read (held_out/esp_prog Y1): the
    # reference is all there is, so the symbol must not veto it.
    assert is_crystal("Y1", "Connector_Generic:Conn_01x03",
                      "Q12MHz/20pF/10ppm/4P/3.2x2.5mm")
    assert not is_crystal("L1", "Device:FerriteBead", "600R@100MHz")
    assert not is_crystal("", None, None)
