"""opamp_differentiator motif — recognizer tests (motif-library sprint, Rank 7).

The differentiator is the integrator's topological DUAL. Its STRICT fingerprint
is a **series input CAPACITOR Cin into −IN** + a **feedback RESISTOR Rf** OUT↔−IN,
optionally ∥ a feedback **Cf** across the same node pair, with **+IN at GND**.
These tests pin that the recognizer:
  * fires exactly once on the differentiator fixture (resolving Rf/Cf/Cin by
    role + net membership), and
  * stays a NO-OP on every other op-amp fixture — with the disjointness vs its
    two nearest siblings (``opamp_integrator`` = series input RESISTOR + feedback
    CAPACITOR; ``transimpedance_amp`` = bare diode input + feedback RESISTOR)
    asserted in BOTH directions.
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_differentiator import (
    OpampDifferentiatorPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_integrator import (
    OpampIntegratorPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.transimpedance_amp import (
    TransimpedanceAmpPrimitive,
)

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"


def _ctx(fx: str) -> TemplateContext:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        spec = json.loads((_FX / fx / "spec.json").read_text())
        circuit = parse_spec(spec, strict=False)
    part_at = {p.ref: p for p in circuit.parts}
    catalog = SymbolCatalog()
    for p in circuit.parts:
        try:
            catalog.ensure(p.symbol)
        except Exception:
            pass

    def pin_world(ref, pad):
        try:
            xy = pin_world_position(part_at[ref], str(pad), catalog)
            return (xy[0], xy[1])
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=part_at,
        pin_world=pin_world,
        symbol_of=lambda r: part_at[r].symbol if r in part_at else None,
    )


def test_detects_the_differentiator():
    """Fires exactly once on opamp_differentiator, resolving the feedback Rf, the
    parallel Cf, and the series input capacitor Cin on −IN (no series Rin)."""
    if not (_FX / "opamp_differentiator" / "spec.json").exists():
        pytest.skip("corpus not available")
    matches = OpampDifferentiatorPrimitive().detect(_ctx("opamp_differentiator"))
    assert len(matches) == 1
    m = matches[0].meta
    assert m["rf_ref"] == "Rf"
    assert m["cf_ref"] == "Cf"                 # the ∥ feedback cap is resolved
    assert m["cin_ref"] == "Cin"               # the series input capacitor
    assert m["out_net"] == "OUT"
    assert m["inn_net"] == "NINV"
    assert m["in_net"] == "V_IN"               # Cin's far (signal) net
    # Rf and Cf BOTH bridge OUT↔−IN (the same node pair) — the parallel pair.
    assert m["rf_out_pad"] and m["cf_out_pad"]


@pytest.mark.parametrize("fx", [
    "opamp_integrator",    # series input RESISTOR + feedback CAP → NOT a differentiator
    "transimpedance_amp",  # bare diode input + feedback R → NOT a differentiator
    "opamp_inverting",     # series input resistor Rin on −IN
    "opamp_noninverting",  # signal on +IN, divider-to-GND on −IN
    "opamp_buffer",        # OUT≡−IN, no feedback element
    "opamp_summing",       # multiple series input resistors on −IN
    "opamp_difference",
    "instrumentation_amp",
    "opamp_sallen_key",
    "hysteresis_comparator",
])
def test_no_false_positive_on_other_opamp_fixtures(fx):
    """The series-input-CAP + feedback-R fingerprint is unique: no other op-amp
    corpus fixture trips it (keeps the recognizer safe to register)."""
    if not (_FX / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    assert OpampDifferentiatorPrimitive().detect(_ctx(fx)) == []


def test_disjoint_from_integrator_both_directions():
    """DUAL disjointness vs the integrator: neither recognizer fires on the
    other's fixture (integrator = series R + feedback C; differentiator = series
    C + feedback R)."""
    if not (_FX / "opamp_differentiator" / "spec.json").exists():
        pytest.skip("corpus not available")
    # differentiator recognizer is a NO-OP on the integrator fixture …
    assert OpampDifferentiatorPrimitive().detect(_ctx("opamp_integrator")) == []
    # … and the integrator recognizer is a NO-OP on the differentiator fixture.
    assert OpampIntegratorPrimitive().detect(_ctx("opamp_differentiator")) == []


def test_disjoint_from_tia_both_directions():
    """DUAL disjointness vs the TIA: neither recognizer fires on the other's
    fixture (TIA = bare diode input + feedback R; differentiator = series input
    CAP + feedback R)."""
    if not (_FX / "opamp_differentiator" / "spec.json").exists():
        pytest.skip("corpus not available")
    # differentiator recognizer is a NO-OP on the TIA fixture …
    assert OpampDifferentiatorPrimitive().detect(_ctx("transimpedance_amp")) == []
    # … and the TIA recognizer is a NO-OP on the differentiator fixture.
    assert TransimpedanceAmpPrimitive().detect(_ctx("opamp_differentiator")) == []
