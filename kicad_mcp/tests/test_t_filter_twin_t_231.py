"""#231 — t_filter must not claim a twin-T notch's outer nets.

A twin-T is two tees in parallel between NOTCH_IN and NOTCH_OUT: R1-C3-R2 and
C1-R3-C2. t_filter used to match the R-C-R tee and claim BOTH outer nets while
wiring only its own three parts, so C1 on NOTCH_IN and C2 on NOTCH_OUT were
never connected (Layer 1 skips a claimed net) and the netlist check refused the
build at defaults. Guard (f) declines when an outer net carries anything the
motif does not draw. The ordinary T filter (``test_t_filter_recognizer``) still
engages.
"""
from __future__ import annotations

import shutil

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.verification import golden


def _part(ref, symbol, value, at, footprint="0402", **extra):
    return {"ref": ref, "symbol": symbol, "value": value, "footprint": footprint,
            "subsystem": "analog", "sheet": "main", "at_mm": list(at), **extra}


def _twin_t_spec() -> dict:
    """The twin-T notch + unity-gain buffer of
    ``design/motif_gap_review/twin_t_notch/spec.json`` (purposes dropped)."""
    return {
        "parts": [
            _part("R1", "Device:R", "10k", (90, 70), rotation_deg=90.0),
            _part("R2", "Device:R", "10k", (110, 70), rotation_deg=90.0),
            _part("C3", "Device:C", "33nF", (100, 78), role="filter"),
            _part("C1", "Device:C", "16nF", (90, 90), rotation_deg=90.0, role="filter"),
            _part("C2", "Device:C", "16nF", (110, 90), rotation_deg=90.0, role="filter"),
            _part("R3", "Device:R", "4.99k", (100, 98), rotation_deg=0.0),
            _part("U1", "Amplifier_Operational:OPA197xD", "OPA197x", (135, 85),
                  "SOIC-8"),
            _part("Cvp", "Device:C", "100nF", (150, 80), role="decoupling"),
            _part("Cvn", "Device:C", "100nF", (150, 92), role="decoupling"),
        ],
        "nets": [
            {"name": "NOTCH_IN", "nodes": [["R1", "1"], ["C1", "1"]]},
            {"name": "TA", "nodes": [["R1", "2"], ["R2", "1"], ["C3", "1"]]},
            {"name": "TB", "nodes": [["C1", "2"], ["C2", "1"], ["R3", "1"]]},
            {"name": "NOTCH_OUT", "nodes": [["R2", "2"], ["C2", "2"], ["U1", "3"]]},
            {"name": "VOUT", "nodes": [["U1", "6"], ["U1", "2"]]},
            {"name": "GND", "nodes": [["C3", "2"], ["R3", "2"], ["Cvp", "2"],
                                      ["Cvn", "2"]]},
            {"name": "+12V", "nodes": [["U1", "7"], ["Cvp", "1"]]},
            {"name": "-12V", "nodes": [["U1", "4"], ["Cvn", "1"]]},
        ],
    }


def _ctx(spec):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    res = cached_run_once(spec, None)
    parts, catalog = res.parts, res.catalog

    def pin_world(ref, pad):
        p = parts.get(ref)
        return None if p is None else pin_world_position(p, pad, catalog)

    return TemplateContext(
        circuit=parse_spec(spec, strict=False), catalog=catalog, part_at=parts,
        pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None)


def test_twin_t_tee_is_declined():
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive

    assert TFilterPrimitive().detect(_ctx(_twin_t_spec())) == []


def test_extra_member_on_either_outer_net_declines():
    """One extra pin on IN, or one on OUT besides the consumer, is enough."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive

    base = golden.load_spec("t_filter")
    assert len(TFilterPrimitive().detect(_ctx(base))) == 1  # control: still engages
    for net in ("V_IN", "AOUT"):
        spec = {**base, "parts": [*base["parts"],
                                  _part("RX", "Device:R", "1k", (40, 40))],
                "nets": [{**n, "nodes": [*n["nodes"], ["RX", "1"]]}
                         if n["name"] == net else n for n in base["nets"]]
                + [{"name": "GND_X", "nodes": [["RX", "2"]]}]}
        assert TFilterPrimitive().detect(_ctx(spec)) == [], net


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_twin_t_notch_builds_at_defaults(tmp_path):
    r = build_project(_twin_t_spec(), tmp_path, project_name="twin_t_notch")
    assert r["ok"] is True
    assert r["netlist_partition"]["checked"] is True
    assert r["netlist_partition"]["ok"] is True
    engaged = (r.get("layer2") or {}).get("engaged") or []
    assert not any("t_filter" in str(e) for e in engaged), engaged
