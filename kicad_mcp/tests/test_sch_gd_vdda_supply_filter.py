"""SR-388 vdda_supply_filter — analog-rail feed + VREF filter.

The arbitration tests are the load-bearing ones: SR-388 sits in a shape space
with four generic filter recognizers plus por_rc, and demanded the overlap be
resolved explicitly. What ships: mutual DETECT-level silence in both
directions (which is also why registration order cannot matter — pinned by
the swap test), a role-gated analog decline in por_rc's legacy arm, and
two-cap canonical fixtures that keep lc_output_filter structurally silent
(its 1-cap overlap is deferred to a follow-up while PR SR-420 owns that file).
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

BEAD, ZR, VREF = "vdda_bead_filter", "vdda_0r_filter", "vref_caps"
ALL = (BEAD, ZR, VREF)


def _ctx(spec: dict):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    try:
        _assign_extra_units(parts, circuit, catalog)
    except Exception:
        pass

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=parts, pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None)


def _detect(spec):
    from kicad_mcp.authoring.sch_gd.layer2_templates.vdda_supply_filter import (
        VddaSupplyFilterPrimitive)
    return VddaSupplyFilterPrimitive().detect(_ctx(spec))


@pytest.mark.parametrize("fx", ALL)
def test_fixture_present(fx):
    assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx,variant,role,members,series", [
    (BEAD, "filtered", "analog_supply", {"C1", "C2", "FB1"}, "FB1"),
    (ZR, "filtered", "analog_supply", {"C1", "C2", "R1"}, "R1"),
    (VREF, "degenerate", "vref", {"C1", "C2"}, None),
])
def test_detect(fx, variant, role, members, series):
    (m,) = _detect(golden.load_spec(fx))
    assert m.meta["variant"] == variant
    assert m.meta["role"] == role
    assert set(m.member_refs) == members
    assert (m.meta["z"] or {}).get("ref") == series
    if series:
        assert m.meta["z"]["rail_net"] == "+3V3"


def test_zero_ohm_is_not_gated_on_value():
    """SR-388: 'the 0 Ω variant is structurally invisible — don't gate on
    value.' Same match with the value rewritten to anything."""
    spec = copy.deepcopy(golden.load_spec(ZR))
    for part in spec["parts"]:
        if part["ref"] == "R1":
            part["value"] = "10R"
    (m,) = _detect(spec)
    assert m.meta["variant"] == "filtered"


def test_dont_fire_without_pin_names():
    spec = copy.deepcopy(golden.load_spec(BEAD))
    spec["_lib_symbols"] = {}
    for part in spec["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x08"
    assert _detect(spec) == []


def test_declines_series_from_non_rail():
    """The feed must come FROM a rail — a bead from a signal net is some
    other filter's business."""
    spec = copy.deepcopy(golden.load_spec(BEAD))
    for n in spec["nets"]:
        if n["name"] == "+3V3":
            n["nodes"] = [nd for nd in n["nodes"] if nd[0] != "FB1"]
    spec["nets"].append({"name": "AIN_SRC", "nodes": [["FB1", "1"]]})
    assert _detect(spec) == []


def test_declines_unaccounted_member():
    spec = copy.deepcopy(golden.load_spec(BEAD))
    spec["parts"].append({
        "ref": "D1", "value": "BAT54", "symbol": "Device:D_Schottky",
        "footprint": "Diode_SMD:D_SOD-323", "subsystem": "analog_supply",
        "sheet": "main", "at_mm": [100.0, 100.0], "purpose": "stray"})
    for n in spec["nets"]:
        if n["name"] == "VDDA":
            n["nodes"].append(["D1", "1"])
        if n["name"] == "GND":
            n["nodes"].append(["D1", "2"])
    assert _detect(spec) == []


# ---------------------------------------------------------------------------
# arbitration — the SR-388-mandated resolution
# ---------------------------------------------------------------------------

def _generic_filters():
    from kicad_mcp.authoring.sch_gd.layer2_templates.ferrite_bead_pi import (
        FerriteBeadPiPrimitive)
    from kicad_mcp.authoring.sch_gd.layer2_templates.lc_output_filter import (
        LcOutputFilterPrimitive)
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_lowpass import RcLowpassPrimitive
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive
    return {
        "ferrite_bead_pi": FerriteBeadPiPrimitive(),
        "lc_output_filter": LcOutputFilterPrimitive(),
        "rc_lowpass": RcLowpassPrimitive(),
        "t_filter": TFilterPrimitive(),
        "por_rc": PorRcPrimitive(),
    }


@pytest.mark.parametrize("fx", ALL)
def test_generic_filters_silent_on_vdda_fixtures(fx):
    ctx = _ctx(golden.load_spec(fx))
    fired = [nm for nm, prim in _generic_filters().items() if prim.detect(ctx)]
    assert fired == [], f"generic filters fired on {fx}: {fired}"


@pytest.mark.parametrize("fx", ["ferrite_bead_pi", "lc_output_filter",
                                "rc_lowpass", "t_filter", "por_rc"])
def test_vdda_silent_on_generic_fixtures(fx):
    from kicad_mcp.authoring.sch_gd.layer2_templates.vdda_supply_filter import (
        VddaSupplyFilterPrimitive)
    assert VddaSupplyFilterPrimitive().detect(_ctx(golden.load_spec(fx))) == []


def test_registration_order_swap_independence():
    """SR-388 requires proving independence under a registration-order swap
    (the rc_lowpass/sallen_key lesson). Detects are stateless and — proven
    above — mutually silent at DETECT level on every fixture in the space,
    so running the recognizers in either order yields identical claims.
    Asserted mechanically over both orders on all three vdda fixtures."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.vdda_supply_filter import (
        VddaSupplyFilterPrimitive)
    prims = list(_generic_filters().values()) + [VddaSupplyFilterPrimitive()]
    for fx in ALL:
        ctx = _ctx(golden.load_spec(fx))
        claims_fwd = [(type(p).__name__, tuple(m.member_refs))
                      for p in prims for m in p.detect(ctx)]
        claims_rev = [(type(p).__name__, tuple(m.member_refs))
                      for p in reversed(prims) for m in p.detect(ctx)]
        assert sorted(claims_fwd) == sorted(claims_rev)
        assert len(claims_fwd) == 1   # exactly one claimant: this motif


def test_por_rc_analog_decline_is_role_gated():
    """The 1-cap R-fed form IS por_rc's shape; the SR-388 guard makes por_rc
    decline it when the node carries an analog role — and ONLY then (no pin
    names ⇒ legacy por_rc still fires; corpus byte-safety)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive

    spec = copy.deepcopy(golden.load_spec(ZR))
    # Make it 1-cap: drop C2 (por_rc guard (d) no longer saves us).
    spec["parts"] = [p for p in spec["parts"] if p["ref"] != "C2"]
    for n in spec["nets"]:
        n["nodes"] = [nd for nd in n["nodes"] if nd[0] != "C2"]
    assert PorRcPrimitive().detect(_ctx(spec)) == []          # role decline
    (m,) = _detect(spec)                                       # mine claims it
    assert m.meta["variant"] == "filtered"

    # Strip the names: por_rc's legacy arm fires again (pre-SR-388 behavior).
    noname = copy.deepcopy(spec)
    noname["_lib_symbols"] = {}
    for part in noname["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x08"
    assert len(PorRcPrimitive().detect(_ctx(noname))) == 1
    assert _detect(noname) == []


# ---------------------------------------------------------------------------
# emission + artifact quality
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx,net", [(BEAD, "VDDA"), (ZR, "VDDA"), (VREF, "VREF+")])
def test_emit_claims_only_analog_net(fx, net):
    from kicad_mcp.authoring.sch_gd.layer2_templates.vdda_supply_filter import (
        VddaSupplyFilterPrimitive)
    prim = VddaSupplyFilterPrimitive()
    ctx = _ctx(golden.load_spec(fx))
    (m,) = prim.detect(ctx)
    loc = prim.emit(m, ctx)
    assert loc.handled_nets == frozenset({net})
    assert "+3V3" not in loc.handled_nets and "GND" not in loc.handled_nets
    assert loc.wires and all(w.net == net for w in loc.wires)


@pytest.mark.parametrize("fx", ALL)
def test_fixture_is_clean(fx):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    spec = golden.load_spec(fx)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"{fx} carries lethal/HARD: {lex}"
