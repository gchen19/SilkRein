"""build_project emit-block: surface (and optionally REFUSE) LETHAL wire-on-pin.

The emit-block scores every emitted sheet with the opt-in WIRE x PIN_STUB LETHAL
kind (a wire raking a multi-pin IC's pin stub — the "wires on pins" defect the
user directive says must never occur). It FLAGS by default (``lethal_wire_on_pin``
in the result) and REFUSES (raises) when ``strict_wire_on_pin=True``.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project

_BASE = Path(__file__).parent / "datasets" / "hand_authored_references"


def _bq_spec() -> dict:
    p = _BASE / "bq25622_charger" / "spec.json"
    if not p.exists():
        pytest.skip("hand_authored_references corpus not available")
    return json.loads(p.read_text())


def test_build_project_reports_lethal_wire_on_pin_field():
    """The result always carries ``lethal_wire_on_pin`` — the list of wire-on-pin
    rakes in the emitted sheets, each identifying the sheet + offending pin."""
    out = Path(tempfile.mkdtemp())
    r = build_project(_bq_spec(), out, project_name="bq", strict_footprints=False)
    assert "lethal_wire_on_pin" in r
    assert isinstance(r["lethal_wire_on_pin"], list)
    for v in r["lethal_wire_on_pin"]:
        assert {"sheet", "description", "location"} <= set(v)


def test_strict_wire_on_pin_refuses_a_raking_emit():
    """``strict_wire_on_pin=True`` REFUSES (raises) exactly when the emit rakes a
    pin, and otherwise returns cleanly — consistent with the flagged result.

    bq via the legacy build_sch (cluster) path does NOT get the sch_gd motif fix,
    so it routes a bus down an IC pin column (a real rake) — which makes it a live
    exercise of the refuse path."""
    out = Path(tempfile.mkdtemp())
    flagged = build_project(_bq_spec(), out, project_name="bq",
                            strict_footprints=False)
    out2 = Path(tempfile.mkdtemp())
    if flagged["lethal_wire_on_pin"]:
        with pytest.raises(ValueError, match="wire-on-pin"):
            build_project(_bq_spec(), out2, project_name="bq",
                          strict_footprints=False, strict_wire_on_pin=True)
    else:
        r = build_project(_bq_spec(), out2, project_name="bq",
                          strict_footprints=False, strict_wire_on_pin=True)
        assert r["lethal_wire_on_pin"] == [] and r["ok"] is True
