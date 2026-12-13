"""comparator open-drain output + pull-up motif — recognizer (Tier-B, research #3).

An LM393/LM339 output is open-collector (sinks only), so a pull-up to V+ is
mandatory. The recognizer must fire on the OPEN-DRAIN OUTPUT net (pin-type
``open_collector``) + its pull-up, and NOT on the threshold-INPUT divider (which
also puts a comparator pin on a rail-fed net) or a plain EN/signal pull-up.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import _open_drain_pullup

_FX = Path(__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"


def _cpc(fx):
    spec = json.loads((_FX / fx / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circuit.parts}
    return circuit, parts, _catalog_for(circuit, spec.get("_lib_symbols", {}))


def test_fires_on_comparator_open_drain_output():
    if not (_FX / "hysteresis_comparator" / "spec.json").exists():
        pytest.skip("corpus not available")
    circuit, parts, cat = _cpc("hysteresis_comparator")
    hits = _open_drain_pullup(circuit, parts, cat)
    # exactly the OUT net + its pull-up — NOT the THR input divider
    assert hits == [("U1", "OUT", "Rpu")]


def test_fires_on_wired_and_output():
    if not (_FX / "window_comparator" / "spec.json").exists():
        pytest.skip("corpus not available")
    circuit, parts, cat = _cpc("window_comparator")
    hits = _open_drain_pullup(circuit, parts, cat)
    assert hits and all(r == "Rpu" for _c, _n, r in hits)


@pytest.mark.parametrize("fx", [
    "opamp_inverting", "opamp_noninverting", "indicator_not_anchored",
    "bjt_current_mirror",
])
def test_no_false_positive_without_a_comparator_open_drain(fx):
    if not (_FX / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    circuit, parts, cat = _cpc(fx)
    assert _open_drain_pullup(circuit, parts, cat) == []
