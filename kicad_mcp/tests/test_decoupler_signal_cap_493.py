"""#493 — the decoupler motif took an RC input filter's shunt cap.

Spec: a non-inverting op-amp stage (U1, Rg R2 to GND, Rf R3, C1 bypassing +5V)
behind an RC low-pass (R1 from VIN to IN_FILT, C2 from IN_FILT to GND, IN_FILT
on U1's +IN). Before the fix the ``decoupler`` motif claimed C2 (any GND cap
qualified) and ``opamp_noninverting`` hung a PWR_FLAG on IN_FILT as if +IN were
an undriven interface input: a power glyph on a signal net, overlapping C2.

The unit tests pin each decision; the build test is the issue's "done when":
the spec builds first time with 0 ERC errors and no power glyph on IN_FILT, and
a role hint on C2 builds too.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest
from silkroute.parts.authoring.pcb.spec_parse import parse_spec
from silkroute.schematic.authoring.sch_gd._util import _catalog_for
from silkroute.schematic.authoring.sch_gd.signal_cap import (
    net_has_sheet_driver,
    signal_path_caps,
)

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_R, _C = "Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric"


def _spec(c2_role: str | None = None) -> dict:
    c2 = {"ref": "C2", "value": "1u", "symbol": "Device:C", "footprint": _C}
    if c2_role:
        c2["role"] = c2_role
    return {
        "parts": [
            {"ref": "U1", "value": "MCP6V51", "symbol": "Amplifier_Operational:MCP6001-OT",
             "footprint": "Package_TO_SOT_SMD:SOT-23-5"},
            {"ref": "R1", "value": "1.00k", "symbol": "Device:R", "footprint": _R},
            c2,
            {"ref": "R2", "value": "1.00k", "symbol": "Device:R", "footprint": _R},
            {"ref": "R3", "value": "100k", "symbol": "Device:R", "footprint": _R},
            {"ref": "C1", "value": "100n", "symbol": "Device:C", "footprint": _C},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"]]},
            {"name": "IN_FILT", "nodes": [["R1", "2"], ["C2", "1"], ["U1", "3"]]},
            {"name": "FB", "nodes": [["U1", "4"], ["R2", "1"], ["R3", "1"]]},
            {"name": "VOUT", "nodes": [["U1", "1"], ["R3", "2"]]},
            {"name": "+5V", "nodes": [["U1", "5"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"], ["C2", "2"], ["R2", "2"]]},
        ],
    }


def _circuit(spec):
    try:
        circuit = parse_spec(spec)
        catalog = _catalog_for(circuit, {})
        catalog.ensure("Amplifier_Operational:MCP6001-OT")
    except Exception as exc:  # pragma: no cover — no KiCad symbol library here
        pytest.skip(f"KiCad symbol library unavailable: {exc}")
    return circuit, catalog


# --- the decisions ------------------------------------------------------------

def test_filter_shunt_cap_is_a_signal_cap_and_the_bypass_cap_is_not():
    circuit, catalog = _circuit(_spec())
    assert signal_path_caps(circuit, catalog, ["C1", "C2"]) == {"C2"}


def test_a_pin_local_cap_is_left_to_the_decoupler():
    """A 555's CV cap reaches only the timer's pin: the bypass pose suits it."""
    spec = {"parts": [{"ref": "U1", "value": "NE555", "symbol": "Timer:NE555P",
                       "footprint": "Package_DIP:DIP-8_W7.62mm"},
                      {"ref": "C3", "value": "10n", "symbol": "Device:C", "footprint": _C}],
            "nets": [{"name": "CV", "nodes": [["U1", "5"], ["C3", "1"]]},
                     {"name": "GND", "nodes": [["U1", "1"], ["C3", "2"]]},
                     {"name": "VCC", "nodes": [["U1", "8"], ["U1", "4"]]}]}
    circuit, catalog = _circuit(spec)
    assert signal_path_caps(circuit, catalog, ["C3"]) == frozenset()


def test_an_auto_named_supply_with_a_power_pin_is_a_supply():
    """A ferrite-fed supply net with a chip's power_in pin on it, under a name
    no rail table knows, is still bypassed, not filtered."""
    spec = _spec()
    for net in spec["nets"]:
        if net["name"] == "+5V":
            net["name"] = "Net-(C1-Pad1)"
            net["nodes"].append(["R1", "2"])
        if net["name"] == "IN_FILT":
            net["nodes"] = [["C2", "1"], ["U1", "3"]]
    spec["nets"].append({"name": "X", "nodes": [["R1", "1"]]})
    spec["nets"] = [n for n in spec["nets"] if n["name"] != "VIN"]
    circuit, catalog = _circuit(spec)
    assert "C1" not in signal_path_caps(circuit, catalog, ["C1"])


def test_plus_in_driven_by_the_filter_needs_no_flag():
    circuit, catalog = _circuit(_spec())
    parts = {p.ref: p for p in circuit.parts}
    nets = {n.name: n.nodes for n in circuit.nets}
    assert net_has_sheet_driver(nets["IN_FILT"], parts, catalog, skip=(("U1", "3"),))
    # An interface input (only the +IN pin on the net) still gets its flag.
    assert not net_has_sheet_driver([("U1", "3")], parts, catalog, skip=(("U1", "3"),))


def test_the_motifs_decline_on_the_issue_spec():
    from silkroute.schematic.authoring.sch.geometry import pin_world_position
    from silkroute.schematic.authoring.sch_gd.layer2_templates.decoupler import (
        DecouplerPrimitive,
    )
    from silkroute.schematic.authoring.sch_gd.layer2_templates.opamp_noninverting import (
        OpampNoninvertingPrimitive,
    )
    from silkroute.schematic.authoring.sch_gd.layer2_templates.primitive import (
        TemplateContext,
    )
    circuit, catalog = _circuit(_spec())
    for i, p in enumerate(circuit.parts):
        p.at_mm = (50.0 + 15.0 * i, 50.0)
    parts = {p.ref: p for p in circuit.parts}

    def pw(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, catalog)
        except Exception:
            return None

    ctx = TemplateContext(circuit=circuit, catalog=catalog, part_at=parts,
                          pin_world=pw, symbol_of=lambda r: parts[r].symbol)
    took = {m.member_refs[0] for m in DecouplerPrimitive().detect(ctx)}
    assert took == {"C1"}
    (m,) = OpampNoninvertingPrimitive().detect(ctx)
    assert m.meta["in_driven"] is True
    lay = OpampNoninvertingPrimitive().emit(m, ctx)
    assert "IN_FILT" not in {ps.net for ps in lay.power_symbols}
    assert "IN_FILT" not in lay.handled_nets


# --- the build (the issue's "done when") -------------------------------------

def _erc_errors(sch, tmp_path) -> list[str]:
    out = tmp_path / "erc.json"
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "-o", str(out), str(sch)],
                   stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=300)
    data = json.loads(out.read_text())
    return [v["description"] for s in data["sheets"] for v in s["violations"]
            if v["severity"] == "error"]


@needs_kicad
@pytest.mark.parametrize("c2_role", [None, "filter"], ids=["no_hint", "filter_hint"])
def test_the_issue_spec_builds_clean_first_time(tmp_path, c2_role):
    from kicad_mcp.authoring import build_project

    res = build_project(_spec(c2_role), tmp_path, project_name="amp")
    assert res["netlist_partition"]["ok"], res["netlist_partition"]
    sch = tmp_path / "amp.kicad_sch"
    text = sch.read_text()
    glyph_values = re.findall(
        r'\(lib_id "power:[^"]+"\).*?\(property "Value" "([^"]+)"', text, re.DOTALL)
    assert "IN_FILT" not in glyph_values
    assert _erc_errors(sch, tmp_path) == []
