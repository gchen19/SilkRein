"""Phase 12d V1 — switching-regulator keep-out guidance.

Closes the deliberate "no switcher-keep-out zones" non-goal in PHASES.md by
adding a *structural* heuristic: a switching converter is a regulator IC with
a high-dV/dt SW/LX/PH switch pin whose net also lands on an inductor. LDOs and
load switches (no switch pin / no inductor) must NOT be flagged.

Offline / CI-safe: loads the same solar_charger fixture as ``test_analysis.py``
(``parents[2]`` repo root → ``solar_charger/solar_charger.kicad_pro``). The
synthetic discrimination + negative cases need no fixture at all.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis import NetGraph, annotate
from kicad_mcp.analysis.layout_rules import (
    SwitcherKeepout,
    derive_layout_rules,
    derive_layout_rules_with_keepouts,
    derive_switcher_keepouts,
    render_rules_report,
)
from kicad_mcp.schematic import describe_project

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "solar_charger" / "solar_charger.kicad_pro"


@pytest.fixture(scope="module")
def graph() -> NetGraph:
    g = NetGraph.from_describe(describe_project(PROJECT))
    annotate(g)
    return g


# --- synthetic helpers ------------------------------------------------------


def _buck_with_inductor() -> NetGraph:
    """A minimal switching buck: U1.SW → L1 → output, plus FB divider."""
    synth = {
        "components": [
            {"ref": "U1", "value": "TPS62840"},   # TI buck
            {"ref": "L1", "value": "2.2uH"},
            {"ref": "C1", "value": "10uF"},
            {"ref": "R1", "value": "100k"},        # FB top
        ],
        "nets": [
            {"name": "+5V", "code": "1", "nodes": [
                {"ref": "U1", "pin": "1", "pinfunction": "VIN", "pintype": "power_in"},
            ]},
            {"name": "SW_NODE", "code": "2", "nodes": [
                {"ref": "U1", "pin": "2", "pinfunction": "SW", "pintype": "output"},
                {"ref": "L1", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "+3V3", "code": "3", "nodes": [
                {"ref": "L1", "pin": "2", "pinfunction": None, "pintype": None},
                {"ref": "C1", "pin": "1", "pinfunction": None, "pintype": None},
                {"ref": "R1", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "FB_NET", "code": "4", "nodes": [
                {"ref": "U1", "pin": "3", "pinfunction": "FB", "pintype": "input"},
                {"ref": "R1", "pin": "2", "pinfunction": None, "pintype": None},
            ]},
            {"name": "GND", "code": "5", "nodes": [
                {"ref": "U1", "pin": "4", "pinfunction": "GND", "pintype": "power_in"},
                {"ref": "C1", "pin": "2", "pinfunction": None, "pintype": None},
            ]},
        ],
    }
    g = NetGraph.from_describe(synth)
    annotate(g)
    return g


def _ldo_no_inductor() -> NetGraph:
    """A pure LDO: regulator-pattern value but no SW/LX pin and no inductor."""
    synth = {
        "components": [
            {"ref": "U1", "value": "TPS73533"},   # TI LDO (TPS7xxxx)
            {"ref": "C1", "value": "1uF"},
            {"ref": "C2", "value": "1uF"},
        ],
        "nets": [
            {"name": "+5V", "code": "1", "nodes": [
                {"ref": "U1", "pin": "1", "pinfunction": "IN", "pintype": "power_in"},
                {"ref": "C1", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "+3V3", "code": "2", "nodes": [
                {"ref": "U1", "pin": "5", "pinfunction": "OUT", "pintype": "power_out"},
                {"ref": "C2", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "GND", "code": "3", "nodes": [
                {"ref": "U1", "pin": "2", "pinfunction": "GND", "pintype": "power_in"},
                {"ref": "C1", "pin": "2", "pinfunction": None, "pintype": None},
                {"ref": "C2", "pin": "2", "pinfunction": None, "pintype": None},
            ]},
        ],
    }
    g = NetGraph.from_describe(synth)
    annotate(g)
    return g


def _no_regulators() -> NetGraph:
    """A passive-only design — no regulator, no switcher."""
    synth = {
        "components": [
            {"ref": "R1", "value": "10k"},
            {"ref": "C1", "value": "100nF"},
        ],
        "nets": [
            {"name": "+5V", "code": "1", "nodes": [
                {"ref": "R1", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "SIG", "code": "2", "nodes": [
                {"ref": "R1", "pin": "2", "pinfunction": None, "pintype": None},
                {"ref": "C1", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "GND", "code": "3", "nodes": [
                {"ref": "C1", "pin": "2", "pinfunction": None, "pintype": None},
            ]},
        ],
    }
    g = NetGraph.from_describe(synth)
    annotate(g)
    return g


# --- discrimination: switcher vs. LDO ---------------------------------------


def test_buck_with_inductor_is_flagged():
    """A regulator with a SW pin → inductor is a switcher."""
    ks = derive_switcher_keepouts(_buck_with_inductor())
    assert len(ks) == 1
    k = ks[0]
    assert k.ref == "U1"
    assert k.switch_nets == ["SW_NODE"]
    assert k.inductors == ["L1"]
    # Loop must include the IC and its inductor.
    assert "U1" in k.loop_components and "L1" in k.loop_components
    # The converter's own FB net must be surfaced as sensitive (first).
    assert "FB_NET" in k.sensitive_nets
    assert k.sensitive_nets[0] == "FB_NET"


def test_ldo_is_not_flagged():
    """A pure LDO (no SW/LX pin, no inductor) must NOT be flagged — even
    though its value matches the regulator-detection pattern."""
    ks = derive_switcher_keepouts(_ldo_no_inductor())
    assert ks == []


def test_switch_pin_without_inductor_not_flagged():
    """Conservatism: a SW-named pin with no inductor on the net is not a
    confirmed switch node (guards against odd symbol pin naming)."""
    synth = {
        "components": [
            {"ref": "U1", "value": "TPS62840"},
            {"ref": "C1", "value": "1uF"},
        ],
        "nets": [
            {"name": "+5V", "code": "1", "nodes": [
                {"ref": "U1", "pin": "1", "pinfunction": "VIN", "pintype": "power_in"},
            ]},
            # SW pin present but only a cap on the net — no inductor.
            {"name": "SW_NODE", "code": "2", "nodes": [
                {"ref": "U1", "pin": "2", "pinfunction": "SW", "pintype": "output"},
                {"ref": "C1", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "GND", "code": "3", "nodes": [
                {"ref": "U1", "pin": "4", "pinfunction": "GND", "pintype": "power_in"},
                {"ref": "C1", "pin": "2", "pinfunction": None, "pintype": None},
            ]},
        ],
    }
    g = NetGraph.from_describe(synth)
    annotate(g)
    assert derive_switcher_keepouts(g) == []


# --- negative case: no switcher → empty ------------------------------------


def test_no_regulators_yields_empty():
    assert derive_switcher_keepouts(_no_regulators()) == []


# --- solar_charger ground truth ---------------------------------------------


def test_solar_charger_switchers_detected(graph: NetGraph):
    """solar_charger has 3 real switchers: U2 (boost), U3 (charger), and U4
    (MAX38641 — buck despite its 'ldo' value string, it has an LX pin +
    inductor). The LDO-style USB power controller U5 and the load switch U7
    must NOT be flagged."""
    ks = derive_switcher_keepouts(graph)
    refs = {k.ref for k in ks}
    assert refs == {"U2", "U3", "U4"}, f"unexpected switcher set: {sorted(refs)}"
    # U5 (TPS25810 usb_power) and U7 (TPS22917 load switch) are not switchers.
    assert "U5" not in refs
    assert "U7" not in refs


def test_solar_charger_boost_switch_node_and_inductor(graph: NetGraph):
    """U2 boost: switch node TPS61235P_SW → L2; FB sits on +5V (its output)."""
    ks = {k.ref: k for k in derive_switcher_keepouts(graph)}
    u2 = ks["U2"]
    assert u2.kind == "boost"
    assert u2.switch_nets == ["/charge_and_usb_pd/TPS61235P_SW"]
    assert u2.inductors == ["L2"]
    # TPS61235's FB pin lands on +5V — surfaced as a sensitive net to keep clear.
    assert "+5V" in u2.sensitive_nets


def test_solar_charger_charger_switch_node_and_inductor(graph: NetGraph):
    """U3 charger: switch node BQ25622_SW → L1, with a BTST bootstrap net."""
    ks = {k.ref: k for k in derive_switcher_keepouts(graph)}
    u3 = ks["U3"]
    assert u3.kind == "charger"
    assert u3.switch_nets == ["/charge_and_usb_pd/BQ25622_SW"]
    assert u3.inductors == ["L1"]
    assert u3.bootstrap_nets == ["Net-(U3-BTST)"]
    # Charger gets the widest suggested quiet zone.
    assert u3.keepout_radius_mm == 5.0


def test_solar_charger_mislabeled_ldo_caught_structurally(graph: NetGraph):
    """U4 (MAX38641) reads 'ldo' by value heuristic but is actually a buck:
    it has an LX pin → L3. Structure, not the name, must decide."""
    ks = {k.ref: k for k in derive_switcher_keepouts(graph)}
    u4 = ks["U4"]
    assert u4.switch_nets == ["Net-(U4-LX)"]
    assert u4.inductors == ["L3"]


def test_solar_charger_feedback_and_reset_surfaced(graph: NetGraph):
    """Sensitive nets must include board-wide reset / high-Z nets so they get
    routed away from the switching loop."""
    ks = derive_switcher_keepouts(graph)
    # At least one reset net appears across the detected switchers' sensitive
    # sets (solar_charger has several *_RESET / *_RST nets).
    all_sensitive = {n for k in ks for n in k.sensitive_nets}
    assert any("RESET" in n.upper() or "RST" in n.upper() for n in all_sensitive), (
        f"expected a reset net among sensitive nets; got {sorted(all_sensitive)}"
    )


# --- patch integration + render --------------------------------------------


def test_keepouts_ride_on_patch_and_render(graph: NetGraph):
    """The convenience entry point attaches keep-outs to the patch and they
    render through the existing report path."""
    patch = derive_layout_rules_with_keepouts(graph)
    assert len(patch.switcher_keepouts) == 3
    md = render_rules_report(patch)
    assert "Switching-regulator keep-out guidance" in md
    # Each detected switcher header shows up.
    for ref in ("U2", "U3", "U4"):
        assert f"`{ref}`" in md
    # Advisory framing must be present — this is guidance, not a zone.
    assert "Advisory only" in md or "guidance" in md.lower()


def test_plain_derive_layout_rules_has_no_keepouts_by_default(graph: NetGraph):
    """``derive_layout_rules`` keeps its original shape — switcher keep-outs
    are opt-in via the with-keepouts entry point, so existing callers and the
    idempotency/byte-canary tests are unaffected."""
    patch = derive_layout_rules(graph)
    assert patch.switcher_keepouts == []


def test_keepout_to_dict_marks_guidance(graph: NetGraph):
    """JSON projection must flag enforcement as advisory, never a zone."""
    ks = derive_switcher_keepouts(graph)
    for k in ks:
        d = k.to_dict()
        assert d["enforcement"] == "guidance"
        assert set(d) >= {
            "ref", "value", "kind", "switch_nets", "inductors",
            "loop_components", "sensitive_nets", "keepout_radius_mm", "rationale",
        }


def test_render_no_keepout_section_when_empty():
    """A design with no switchers renders no keep-out section (clean report)."""
    patch = derive_layout_rules_with_keepouts(_no_regulators())
    assert patch.switcher_keepouts == []
    md = render_rules_report(patch)
    assert "Switching-regulator keep-out guidance" not in md
    # Sanity: report still renders the summary line.
    assert "_Summary:" in md


def test_isinstance_switcherkeepout(graph: NetGraph):
    ks = derive_switcher_keepouts(graph)
    assert ks and all(isinstance(k, SwitcherKeepout) for k in ks)
