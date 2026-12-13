"""Recognizer tests for the three-op-amp instrumentation-amp composite.

The detector keys on the strict fingerprint {two non-inverting input buffers
sharing one Rg between their −IN nodes + a difference stage fed by both buffer
outputs}. It must fire on the ``instrumentation_amp`` fixture and stay silent on
every other op-amp / comparator fixture (no false positives) — the Tier-B lever's
trigger depends on this precision.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates.instrumentation_amp import (
    detect_instrumentation_amp,
)

CORPUS = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"


def _detect(fx):
    spec = json.loads((CORPUS / fx / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    part_at = {p.ref: p for p in circuit.parts}
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    return detect_instrumentation_amp(part_at, circuit, catalog)


def test_fires_on_instrumentation_amp():
    m = _detect("instrumentation_amp")
    assert m is not None, "detector must fire on the 3-op-amp in-amp"
    # two distinct input buffers, one difference stage, one shared Rg.
    assert m.buf_a != m.buf_b and m.diff not in (m.buf_a, m.buf_b)
    assert {m.buf_a, m.buf_b, m.diff} == {"U1", "U2", "U3"}
    assert m.rg == "Rg"
    assert {m.rf_a, m.rf_b} == {"Rf1", "Rf2"}
    # the difference stage is fed from both buffer outputs + has its own feedback.
    assert set(m.bridge) == {"R1", "R3", "Rf"}


# every other op-amp / comparator fixture must NOT trip the composite trigger.
_DECOYS = [
    "opamp_difference",
    "opamp_noninverting",
    "opamp_buffer",
    "opamp_summing",
    "opamp_inverting",
    "opamp_integrator",
    "opamp_sallen_key",
    "hysteresis_comparator",
    "window_comparator",
]


@pytest.mark.parametrize("fx", _DECOYS)
def test_no_false_positive(fx):
    if not (CORPUS / fx / "spec.json").exists():
        pytest.skip(f"{fx} fixture not present")
    assert _detect(fx) is None, f"in-amp trigger over-fired on {fx}"
