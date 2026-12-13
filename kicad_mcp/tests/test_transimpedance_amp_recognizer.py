"""transimpedance_amp motif — recognizer tests (motif-library sprint, Rank 6).

The STRICT fingerprint is a **bare current-source input on −IN** (a photodiode,
NO series input resistor) + a **feedback resistor Rf** OUT↔−IN, optionally ∥ a
feedback **Cf** across the same node pair, with **+IN at GND**. These tests pin
that the recognizer fires on the TIA fixture (resolving Rf/Cf/photodiode by
role + net membership) and stays a NO-OP on every other op-amp fixture — in
particular the inverting amp, whose −IN carries a *series input resistor* (the
one structural difference that separates the two).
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


def test_detects_the_tia():
    """Fires exactly once on transimpedance_amp, resolving the feedback Rf, the
    parallel Cf, and the bare photodiode current source on −IN (no Rin)."""
    if not (_FX / "transimpedance_amp" / "spec.json").exists():
        pytest.skip("corpus not available")
    matches = TransimpedanceAmpPrimitive().detect(_ctx("transimpedance_amp"))
    assert len(matches) == 1
    m = matches[0].meta
    assert m["rf_ref"] == "Rf"
    assert m["cf_ref"] == "Cf"                 # the ∥ feedback cap is resolved
    assert m["in_ref"] == "D1"                 # the bare current-source input
    assert m["out_net"] == "OUT"
    assert m["inn_net"] == "NINV"
    assert m["in_net"] == "GND"                # photodiode's far (return) net
    # Rf and Cf BOTH bridge OUT↔−IN (the same node pair) — the parallel pair.
    assert m["rf_out_pad"] and m["cf_out_pad"]


@pytest.mark.parametrize("fx", [
    "opamp_inverting",     # series input resistor Rin on −IN → NOT a TIA
    "opamp_integrator",    # feedback cap + series Rin, no bare current input
    "opamp_noninverting",  # signal on +IN, divider-to-GND on −IN
    "opamp_buffer",        # OUT≡−IN, no feedback element
    "opamp_summing",       # multiple series input resistors on −IN
    "opamp_difference",
    "instrumentation_amp",
    "opamp_sallen_key",
    "hysteresis_comparator",
])
def test_no_false_positive_on_other_opamp_fixtures(fx):
    """The bare-current-input + feedback-R fingerprint is unique: no other op-amp
    corpus fixture trips it (keeps the recognizer safe to register)."""
    if not (_FX / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    assert TransimpedanceAmpPrimitive().detect(_ctx(fx)) == []
