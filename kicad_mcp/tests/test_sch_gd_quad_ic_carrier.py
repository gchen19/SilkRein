"""SR-396 quad_ic_carrier — per-side companion assignment for a multi-side IC.

Ships as FOUNDATION with the pose DEFERRED (the SR-402 shape): the recognizer,
the per-side assignment, the occupancy-aware pose and the ``placed_so_far``
seam are here, but nothing registers the lever in ``registry.LEVERS``, so the
selector can never pick it and every emission is byte-identical.

These tests pin: the OPT-IN contract, the ≥3-side gate (which is what keeps
single-edge ICs with ``lane_arbiter``, by that lever's own design), the
companion scope (2-pin non-caps on strict two-node nets to a rail/GND), the
additive ``placed_so_far`` seam, and — the thing most worth locking down —
**SR-396's acceptance criterion is partly unsatisfiable as written**, because
only one corpus fixture actually has pins on ≥3 sides.
"""
from __future__ import annotations

import copy
import json

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

FX = "four_sided_chip"


def _ctx(spec: dict, **flags):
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
        symbol_of=lambda r: parts[r].symbol if r in parts else None, **flags)


def _prim():
    from kicad_mcp.authoring.sch_gd.layer2_templates.quad_ic_carrier import (
        QuadIcCarrierPrimitive,
    )
    return QuadIcCarrierPrimitive()


def _detect(spec, on=True):
    return _prim().detect(_ctx(spec, use_quad_ic_carrier=on))


# ---------------------------------------------------------------------------
# the OPT-IN contract
# ---------------------------------------------------------------------------

def test_declines_when_the_flag_is_off():
    """The default context must produce no matches at all — this is what makes
    every pre-SR-396 emission byte-identical."""
    assert _detect(golden.load_spec(FX), on=False) == []


def test_not_registered_as_a_selector_lever():
    """POSE DEFERRED: the selector must not be able to reach this. If a future
    arc registers the lever, that is a deliberate act and this test should be
    updated in the same commit as the measurement that justifies it."""
    from kicad_mcp.authoring.sch_gd import registry
    assert "quad_ic_carrier" not in {lev.name for lev in registry.LEVERS}


def test_is_registered_as_a_primitive():
    from kicad_mcp.authoring.sch_gd.layer2_templates import primitive
    assert any(p.name == "quad_ic_carrier" for p in primitive.PRIMITIVES)


# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------

def test_fires_on_the_four_sided_qfn():
    """``four_sided_chip``'s QFN16 has 4 pins per side; both GPIO pull-ups
    anchor on pads 1 and 4, i.e. the BOTTOM side."""
    (m,) = _detect(golden.load_spec(FX))
    assert m.meta["ic_ref"] == "U1"
    assert set(m.member_refs) == {"R1", "R2"}
    comps = {c["ref"]: c for c in m.meta["companions"]}
    assert comps["R1"]["ic_pad"] == "1" and comps["R2"]["ic_pad"] == "4"
    # Both on the bottom side (+Y outward), which is the whole point: the
    # generic placer flings them wide with L-shaped IO1/IO2 runs instead.
    assert comps["R1"]["side"] == (0.0, 1.0)
    assert comps["R2"]["side"] == (0.0, 1.0)
    assert {comps["R1"]["net"], comps["R2"]["net"]} == {"IO1", "IO2"}


def test_the_three_side_gate_holds():
    """Collapse the QFN's pin geometry to one edge and the motif declines — a
    single-edge IC is ``lane_arbiter``'s by that lever's explicit design."""
    spec = copy.deepcopy(golden.load_spec(FX))
    for part in spec["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x16"
    spec["_lib_symbols"] = {}
    assert _detect(spec) == []


@pytest.mark.parametrize("fx", ["mcu_quad_decoupling", "mcu_decoupling_congestion",
                                "mcu_dec_bank"])
def test_396_acceptance_fixtures_are_not_actually_multi_side(fx):
    """**SR-396's acceptance criterion is partly unsatisfiable as written.**

    It requires ``four_sided_chip`` AND ``mcu_quad_decoupling`` to improve on
    serialized lex — but ``mcu_quad_decoupling`` models its 32-pin chip as a
    ``Conn_01x33``, a SINGLE-edge placeholder, so a ≥3-side carrier correctly
    sees nothing to do. Same for the other two dense-decap fixtures. Pinned as
    a test so the next reader does not spend the time rediscovering it.
    """
    assert _detect(golden.load_spec(fx)) == []


# ---------------------------------------------------------------------------
# companion scope
# ---------------------------------------------------------------------------

def test_caps_are_not_claimed():
    """Bypass caps are ``decoupler``'s (positions) and ``comb``'s (per-side
    teeth). SR-396 says promote comb's per-side math, don't fight it."""
    (m,) = _detect(golden.load_spec(FX))
    assert not ({"C1", "C2", "C3", "C4"} & set(m.member_refs))


def test_the_ic_itself_is_never_repositioned():
    m = _detect(golden.load_spec(FX))[0]
    ctx = _ctx(golden.load_spec(FX), use_quad_ic_carrier=True)
    local = _prim().emit(m, ctx)
    assert "U1" not in local.placed_parts
    assert set(local.placed_parts) <= {"R1", "R2"}


def test_signal_to_signal_series_r_declines():
    """The far side must be a rail or GND. A series R between two signals is a
    filter/terminator whose owner is elsewhere."""
    spec = copy.deepcopy(golden.load_spec(FX))
    for net in spec["nets"]:
        if net["name"] == "VCC":
            net["nodes"] = [n for n in net["nodes"] if n[0] != "R1"]
    spec["nets"].append({"name": "MID", "nodes": [["R1", "1"], ["U1", "5"]]})
    refs = {r for m in _detect(spec) for r in m.member_refs}
    assert "R1" not in refs, f"claimed a signal-to-signal series R: {refs}"


def test_multi_node_net_declines():
    """The anchor net must be STRICTLY {IC pin, companion pin}. A third
    consumer means the net is a bus, not a private companion leg."""
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["parts"].append({
        "ref": "R9", "value": "10K", "symbol": "Device:R",
        "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": "mcu4",
        "sheet": "main", "purpose": "second consumer on IO1"})
    for net in spec["nets"]:
        if net["name"] == "IO1":
            net["nodes"].append(["R9", "1"])
        if net["name"] == "GND":
            net["nodes"].append(["R9", "2"])
    refs = {r for m in _detect(spec) for r in m.member_refs}
    assert "R1" not in refs


# ---------------------------------------------------------------------------
# the placed_so_far seam (SR-396's enabling change)
# ---------------------------------------------------------------------------

def test_placed_so_far_defaults_empty_and_is_additive():
    ctx = _ctx(golden.load_spec(FX))
    assert ctx.placed_so_far == {}


def test_apply_templates_records_placements_for_later_motifs():
    """``apply_templates`` must fill ``placed_so_far`` as it merges, so a later
    motif can see where an earlier one put its parts. ``decoupler`` places the
    four bypass caps on this fixture, and without this the carrier's occupancy
    pool sees their PRE-decoupler seeds — the measured cause of
    ``annotation_over_annotation`` on the deferred pose."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import apply_templates
    ctx = _ctx(golden.load_spec(FX))
    apply_templates(ctx)
    assert ctx.placed_so_far, "no motif placement was recorded"
    assert {"C1", "C2", "C3", "C4"} <= set(ctx.placed_so_far)
    for pose in ctx.placed_so_far.values():
        (x, y), rot = pose
        assert isinstance(x, float) and isinstance(y, float)
        assert isinstance(rot, float)


def test_patched_ctx_moves_only_what_a_motif_placed():
    from kicad_mcp.authoring.sch_gd.layer2_templates.quad_ic_carrier import (
        QuadIcCarrierPrimitive,
    )
    ctx = _ctx(golden.load_spec(FX))
    assert QuadIcCarrierPrimitive._patched_ctx(ctx) is ctx   # nothing moved yet
    ctx.placed_so_far["C1"] = ((1.0, 2.0), 90.0)
    patched = QuadIcCarrierPrimitive._patched_ctx(ctx)
    assert patched is not ctx
    assert patched.part_at["C1"].at_mm == (1.0, 2.0)
    assert patched.part_at["C1"].rotation_deg == 90.0
    # Every other part, and the original ctx, are untouched.
    assert patched.part_at["U1"].at_mm == ctx.part_at["U1"].at_mm
    assert ctx.part_at["C1"].at_mm != (1.0, 2.0)


# ---------------------------------------------------------------------------
# the pose, recorded as MEASURED-DECLINED
# ---------------------------------------------------------------------------

def test_pose_places_companions_on_their_own_side():
    """The deferred pose does work geometrically — this pins that, so the
    foundation cannot rot while the annotation blocker is open. Both bottom-side
    companions must land BELOW the IC (greater y) and near their own pin's x."""
    spec = golden.load_spec(FX)
    ctx = _ctx(spec, use_quad_ic_carrier=True)
    (m,) = _prim().detect(ctx)
    local = _prim().emit(m, ctx)
    assert set(local.placed_parts) == {"R1", "R2"}
    assert set(local.handled_nets) == {"IO1", "IO2"}
    ic_y = ctx.part_at["U1"].at_mm[1]
    for c in m.meta["companions"]:
        (cx, cy), _rot = local.placed_parts[c["ref"]]
        pin = ctx.pin_world("U1", c["ic_pad"])
        assert cy > ic_y, f"{c['ref']} not on its own (bottom) side"
        assert abs(cx - pin[0]) <= 12.7, f"{c['ref']} not near its anchor pin"


def test_pose_never_claims_a_rail_or_gnd():
    spec = golden.load_spec(FX)
    ctx = _ctx(spec, use_quad_ic_carrier=True)
    (m,) = _prim().detect(ctx)
    local = _prim().emit(m, ctx)
    assert not (set(local.handled_nets) & {"VCC", "GND"})


def test_corpus_byte_identical_with_the_lever_off():
    """SR-396's stated acceptance criterion for a lever. The flag is off by
    default and ``placed_so_far`` is additive, so a build with the recognizer
    force-disabled must serialize identically to the shipped one.

    Scoped to the fixtures that carry a recorded combo so this stays a fast
    test; the full-corpus sweep is ``scratchpad/byteid_396.py``.
    """
    from kicad_mcp.authoring.sch_gd.layer2_templates import quad_ic_carrier as qic
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification import emit_cache

    def emit(fx, combo):
        emit_cache._RUN_CACHE.clear()
        res = emit_cache.cached_run_once(golden.load_spec(fx), combo or None)
        return serialize(res.geometry, res.parts, res.catalog,
                         **golden.SERIALIZE_KW)

    real = qic.QuadIcCarrierPrimitive.detect
    try:
        for fx in ("four_sided_chip", "mcu_quad_decoupling", "mcu_dec_bank",
                   "i2c_pullup_pair", "bq25622_charger"):
            p = golden.GOLDEN_DIR / f"{fx}.combo.json"
            combo = dict(json.loads(p.read_text())["combo"]) if p.exists() else {}
            live = emit(fx, combo)
            qic.QuadIcCarrierPrimitive.detect = lambda self, ctx: []
            silent = emit(fx, combo)
            qic.QuadIcCarrierPrimitive.detect = real
            assert live == silent, f"{fx}: emission moved with the lever OFF"
    finally:
        qic.QuadIcCarrierPrimitive.detect = real
        emit_cache._RUN_CACHE.clear()
