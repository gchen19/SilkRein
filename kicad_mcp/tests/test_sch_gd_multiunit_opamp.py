"""Multi-unit op-amp emission through the FULL sch_gd pipeline.

``tests/test_multiunit_emit.py`` proves the low-level ``emit_part_symbol`` can
render a chosen ``(unit N)``. THIS test proves the gap above it: a real LM358
declared ONCE in a spec (the gate, unit 1) must flow through ``run_on_spec`` and
emit BOTH the gate unit AND its shared V± supply unit (unit 3) — so the V+/V-
pins actually render and connect — without dropping phantom no-connects / pins
from the unused gate B (unit 2), and the production scorer must see ONE op-amp
body, not a coincident pile.

Library-dependent: skips cleanly when the KiCad stock op-amp symbols aren't
installed (matching the corpus's other live-library tests).
"""
from __future__ import annotations

import re

import pytest

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

LM358 = "Amplifier_Operational:LM358"


def _lib_present() -> bool:
    try:
        SymbolCatalog().ensure(LM358)
        return True
    except SymbolNotFound:
        return False


pytestmark = pytest.mark.skipif(
    not _lib_present(), reason="KiCad Amplifier_Operational library not installed")


# A minimal LM358 voltage follower: gate unit 1 (1=OUT, 2=−IN, 3=+IN), shared
# supply unit 3 (8=V+, 4=V-). Declared as ONE part — the pipeline must expand the
# supply unit. (Independent of the opamp_buffer motif: this is the prerequisite.)
SPEC = {
    "_lib_symbols": {},
    "parts": [
        {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
         "subsystem": "amp", "sheet": "main", "at_mm": [110.0, 90.0]},
        {"ref": "Cvp", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
         "role": "decoupling", "subsystem": "amp", "sheet": "main", "at_mm": [124.0, 84.0]},
        {"ref": "Cvn", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
         "role": "decoupling", "subsystem": "amp", "sheet": "main", "at_mm": [124.0, 96.0]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "3"]]},
        {"name": "VOUT", "nodes": [["U1", "1"], ["U1", "2"]]},
        {"name": "V+", "nodes": [["U1", "8"], ["Cvp", "1"]]},
        {"name": "V-", "nodes": [["U1", "4"], ["Cvn", "1"]]},
        {"name": "GND", "nodes": [["Cvp", "2"], ["Cvn", "2"]]},
    ],
}


def _emit() -> str:
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification import golden
    res = run_on_spec(SPEC)
    return serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW,
              # SR-2314's ship-only PWR_FLAG turn, as the public writer and the
              # golden harness serialize (SR-2059: the eyeball lens now prices a
              # flag drawn back into the op-amp's V± pin, which this turn clears).
              turn_flags_off_own_pin=True)


def test_both_units_emitted():
    """U1 emits a (unit 1) gate symbol AND a (unit 3) supply symbol — both
    sharing reference "U1" — through the full pipeline."""
    text = _emit()
    # Symbol-level unit declarations (one per placed (symbol …) block).
    sym_units = [int(u) for u in re.findall(r"\n\t\t\(unit (\d)\)", text)]
    assert 1 in sym_units, "gate unit (1) not emitted"
    assert 3 in sym_units, "shared V± supply unit (3) not emitted"
    # The supply unit (3) is U1's alone — the caps/GND/flags are unit 1 — so a
    # single coincident supply block is emitted (symbol-level + its instances line).
    assert text.count("\n\t\t(unit 3)") == 1
    # Both U1 blocks reference U1.
    assert text.count('(reference "U1")') >= 2


def test_supply_pins_render_and_no_phantom_gate_b():
    """The V+ (8) and V- (4) pins render; the UNUSED gate-B unit (pins 5/6/7) is
    NOT emitted (it would draw a phantom second triangle)."""
    text = _emit()
    present = set(re.findall(r'\(pin "(\d)" \(uuid', text))
    assert {"1", "2", "3", "4", "8"} <= present, f"missing emitted pins: {present}"
    assert not ({"5", "6", "7"} & present), f"unused gate-B pins emitted: {present}"


def test_scorer_sees_one_opamp_body_no_pile():
    """The production scorer must NOT phantom-flag the coincident supply unit as a
    second overlapping body / a doubled pin-text pile (the multi-unit scorer gap):
    no lethal, no HARD."""
    import tempfile
    from pathlib import Path
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    text = _emit()
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "mu.kicad_sch"
        p.write_text(text)
        lex = tuple(diagnose(p, parse_spec(SPEC, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"multi-unit op-amp carries lethal/HARD: {lex}"


def test_erc_clean():
    """kicad-cli ERC reports ZERO errors (PWR_FLAGs satisfy power_pin_not_driven /
    pin_not_driven; unused-gate-B warnings are acceptable)."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not installed")
    text = _emit()
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "mu.kicad_sch"
        p.write_text(text)
        rpt = Path(td) / "erc.rpt"
        r = subprocess.run(["kicad-cli", "sch", "erc", str(p), "-o", str(rpt)],
                           capture_output=True, text=True)
        report = rpt.read_text() if rpt.exists() else ""
    # SR-931: this used to discard `r` entirely, so a kicad-cli that never ran
    # presented as "no ERC summary parsed:" with an EMPTY report and the cause
    # thrown away — the 08-10 nightly failure said nothing about why. ERC
    # returns non-zero when it FINDS violations too, so a bad returncode is only
    # decisive when no report was produced; report both either way.
    tool = f"kicad-cli rc={r.returncode}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"
    m = re.search(r"Errors (\d+)", report)
    assert m is not None, f"no ERC summary parsed:\n{report}\n{tool}"
    assert int(m.group(1)) == 0, f"ERC errors:\n{report}\n{tool}"
