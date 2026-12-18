"""SR-324 — Layer-2 motif engagement report (``layer2`` block).

``build_project(engine="sch_gd")`` / ``build_sch(engine="sch_gd")`` /
``run_on_spec`` now surface WHICH Layer-2 motif recognizers engaged vs. which
refs fell back to the generic Layer-1 router::

    "layer2": {
        "engaged": [{"template", "anchor_ref", "owns_refs", "owns_nets"}, ...],
        "fell_back_to_generic": [refs...],
        "recognizers_tried": N, "recognizers_fired": N,
    }

The block is ADDITIVE and diagnostic-only — nothing reads it back for
placement/routing, and the emitted ``.kicad_sch`` bytes are unchanged (locked
corpus-wide by the emit-golden harness in ``test_sch_gd_registry.py``).

Fast tier: the glue-level tests drive ``_run_once`` directly (single fixed-combo
pass — no auto-select sweep); the engine-contract tests use a tiny inline spec.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import _run_once, parse_spec
from kicad_mcp.authoring.sch_writer import build_sch

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"

_L2_KEYS = {"engaged", "fell_back_to_generic", "recognizers_tried", "recognizers_fired",
            "audit"}
_ENTRY_KEYS = {"template", "anchor_ref", "owns_refs", "owns_nets"}


def _spec(name: str) -> dict:
    p = _FX / name / "spec.json"
    if not p.exists():
        pytest.skip("hand_authored_references corpus not available")
    return json.loads(p.read_text())


def _no_motif_spec() -> dict:
    """An IC with two plain resistors — no decouplers, no crystal, no coupled
    pair: nothing for any recognizer to claim."""
    return {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0402"},
                  {"ref": "R2", "value": "10k", "footprint": "0402"},
                  {"ref": "U1", "value": "OPA333", "footprint": "SOIC-8"}],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"], ["U1", "1"]]},
            {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"], ["U1", "5"]]},
            {"name": "GND", "nodes": [["R2", "2"], ["U1", "2"]]},
        ],
    }


def _assert_layer2_shape(layer2: dict, all_refs: set[str]) -> None:
    """Structural contract shared by every test: keys, entry shape, and the
    engaged/fell-back partition being consistent with the placed refs."""
    assert set(layer2) == _L2_KEYS
    assert isinstance(layer2["engaged"], list)
    owned: set[str] = set()
    for entry in layer2["engaged"]:
        assert set(entry) == _ENTRY_KEYS
        assert isinstance(entry["template"], str) and entry["template"]
        assert entry["owns_refs"] == sorted(entry["owns_refs"])
        assert set(entry["owns_refs"]) <= all_refs
        owned |= set(entry["owns_refs"])
    fell_back = layer2["fell_back_to_generic"]
    assert fell_back == sorted(fell_back)
    # engaged-owned and generic-fallback partition the placed refs exactly.
    assert set(fell_back) == all_refs - owned
    tried, fired = layer2["recognizers_tried"], layer2["recognizers_fired"]
    assert 0 <= fired <= tried
    # the report-only motif audit (sch_gd/motif_audit.py) ran and did not crash
    audit = layer2["audit"]
    assert "error" not in audit, audit.get("error")
    assert isinstance(audit["ok"], bool) and isinstance(audit["findings"], list)


# --- glue level (RunResult.layer2) ------------------------------------------

def test_layer2_engages_motifs_on_decoupling_fixture():
    """mcu_quad_decoupling (MCU + 4 bypass caps + bulk cap) engages at least one
    cap-bank motif; the engaged entries name the caps, and the caps are removed
    from the generic-fallback list."""
    spec = _spec("mcu_quad_decoupling")
    res = _run_once(spec)
    layer2 = res.layer2
    all_refs = set(res.parts)
    _assert_layer2_shape(layer2, all_refs)
    assert layer2["engaged"], "expected >=1 engaged motif on the decoupling fixture"
    assert layer2["recognizers_fired"] >= 1
    # The three registered primitives (decoupler / oscillator / bypass_rail) all ran.
    assert layer2["recognizers_tried"] >= 3
    owned = {r for e in layer2["engaged"] for r in e["owns_refs"]}
    caps = {"C1", "C2", "C3", "C4", "Cbulk"}
    assert owned & caps, f"expected a cap-bank motif to own bypass caps, owned={owned}"
    assert not (set(layer2["fell_back_to_generic"]) & owned)


def test_layer2_reports_generic_fallback_when_no_motif_hits():
    """A spec with no motif candidates reports engaged=[] and every ref in
    fell_back_to_generic — the recognizers ran but none fired."""
    res = _run_once(_no_motif_spec())
    layer2 = res.layer2
    all_refs = set(res.parts)
    _assert_layer2_shape(layer2, all_refs)
    assert layer2["engaged"] == []
    assert layer2["recognizers_fired"] == 0
    assert layer2["recognizers_tried"] >= 3
    assert layer2["fell_back_to_generic"] == sorted(all_refs) == ["R1", "R2", "U1"]


def test_layer2_templates_off_still_reports(tmp_path):
    """use_templates=False: the registered primitives never run, so tried counts
    only the opt-in passes (none enabled here) and everything falls back."""
    res = _run_once(_no_motif_spec(), use_templates=False)
    layer2 = res.layer2
    _assert_layer2_shape(layer2, set(res.parts))
    assert layer2["engaged"] == []
    assert layer2["recognizers_tried"] == 0
    assert layer2["recognizers_fired"] == 0


# --- engine contract (build_sch / build_project) ----------------------------

def test_build_sch_sch_gd_returns_layer2(tmp_path):
    spec = _no_motif_spec()
    out = tmp_path / "tiny.kicad_sch"
    r = build_sch(spec, out, engine="sch_gd")
    assert r["ok"] is True
    layer2 = r["layer2"]
    circuit = parse_spec(spec, strict=False)
    _assert_layer2_shape(layer2, {p.ref for p in circuit.parts})
    assert layer2["engaged"] == []
    assert set(layer2["fell_back_to_generic"]) == {p.ref for p in circuit.parts}


def test_build_project_sch_gd_returns_layer2(tmp_path):
    """The MCP-facing build_project result carries the layer2 block for
    engine='sch_gd' (the issue's consumer surface)."""
    from kicad_mcp.authoring import build_project

    spec = _spec("mcu_quad_decoupling")
    r = build_project(spec, tmp_path, project_name="mcu", engine="sch_gd")
    assert r["ok"] is True
    layer2 = r["layer2"]
    _assert_layer2_shape(layer2, set(r["placed_refs"]))
    assert layer2["engaged"], "decoupling fixture should engage a cap-bank motif"
    assert layer2["recognizers_fired"] >= 1
