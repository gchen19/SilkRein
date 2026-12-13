"""Detect/emit + clean-lex + no-false-trigger for the t_filter motif.

The t_filter Primitive recognizes a T filter (series-shunt-series: two series
``Device:L``/``Device:R`` elements sharing a midpoint node, with one shunt
``Device:C`` from that midpoint to GND) and draws it idiomatically. These tests
assert it (1) fires on its own fixture, (2) emits a clean (0,0,*,*) lex claiming
only the internal signal nodes (never GND), and (3) does NOT false-trigger on the
adjacent motifs — most importantly the ferrite_bead_pi (Pi = shunt-series-shunt,
the topological DUAL). The DISJOINTNESS between T and Pi is asserted in BOTH
directions (neither recognizer may steal the other's match). The corpus-wide
byte-identity no-op guard lives in test_golden_harness.py.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "t_filter"


def _spec():
    return golden.load_spec(FIXTURE)


def _ctx_for(fixture: str):
    """Build a post-placement TemplateContext for ``fixture`` (mirrors glue.py's
    ctx construction, using the final placed parts + catalog)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    spec = golden.load_spec(fixture)
    res = cached_run_once(spec, None)
    parts = res.parts
    catalog = res.catalog

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=parse_spec(spec, strict=False),
        catalog=catalog,
        part_at=parts,
        pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
    )


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_fires():
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive

    matches = TFilterPrimitive().detect(_ctx_for(FIXTURE))
    assert len(matches) == 1, f"expected one T-filter match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"L1", "L2", "C1"}
    assert m.meta["mid_net"] == "FILT"
    assert m.meta["in_net"] == "V_IN"
    assert m.meta["out_net"] == "AOUT"
    assert m.meta["gnd_net"] == "GND"
    assert m.meta["consumer_ref"] == "U1"
    # The OUTPUT-side series is the one whose outer net carries the consumer.
    assert m.meta["out_series"] == "L2"
    assert m.meta["in_series"] == "L1"


def test_emit_claims_internal_signal_nodes_never_gnd():
    """A Primitive must claim the internal signal nodes it fully wires (MID + the
    consumer-bearing OUT) AND the input interface node (V_IN) — never GND (the
    power-symbol router owns GND, per decoupler.py; claiming it regresses ERC
    power_pin_not_driven). The motif now emits V_IN's own naming label at the
    input series element's IN pin (rotation 180 + justify right so the text grows
    OUTWARD, clear of the series body) and claims V_IN so the generic router does
    not stub a second, rotation-0 label whose text runs over that body."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive

    prim = TFilterPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"FILT", "AOUT", "V_IN"})
    assert "GND" not in local.handled_nets
    assert set(local.placed_parts) == {"L1", "L2", "C1"}
    # Every emitted wire carries an internal signal net (the series/shunt legs).
    assert all(w.net in {"FILT", "AOUT"} for w in local.wires)
    # The input interface label is emitted by the motif, pointing OUTWARD (rot 180).
    vin_labels = [l for l in local.labels if l.net == "V_IN"]
    assert len(vin_labels) == 1
    assert int(vin_labels[0].rotation) % 360 == 180
    assert vin_labels[0].justify == "right"


def test_fixture_is_clean():
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    res = cached_run_once(_spec(), None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(_spec(), strict=False))["lex"])
    assert lex[:2] == (0, 0), f"motif fixture carries lethal/HARD: {lex}"


def test_no_false_trigger_on_adjacent_motifs():
    """The recognizer must stay silent on the motifs the research note flags as
    look-alikes: the ferrite-bead Pi (shunt-series-shunt — the DUAL), a first-order
    RC low-pass (one series + one shunt), a decap chain (caps on power rails), and
    an FB divider (R-R, no clean 2-series-plus-shunt midpoint)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive

    prim = TFilterPrimitive()
    for fixture in ("ferrite_bead_pi", "rc_lowpass", "rc_highpass",
                    "regulator_with_fb_and_indicator", "mcu_quad_decoupling"):
        assert prim.detect(_ctx_for(fixture)) == [], \
            f"t_filter false-triggered on {fixture}"


def test_disjoint_from_ferrite_bead_pi_both_directions():
    """T (series-shunt-series) and Pi (shunt-series-shunt) are topological duals;
    neither recognizer may steal the other's match, regardless of registration
    order. Pin the disjointness in BOTH directions on BOTH fixtures."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive
    from kicad_mcp.authoring.sch_gd.layer2_templates.ferrite_bead_pi import (
        FerriteBeadPiPrimitive,
    )

    t = TFilterPrimitive()
    pi = FerriteBeadPiPrimitive()

    # Each fires on its OWN fixture ...
    assert len(t.detect(_ctx_for("t_filter"))) == 1
    assert len(pi.detect(_ctx_for("ferrite_bead_pi"))) == 1
    # ... and is a strict NO-OP on the other's.
    assert t.detect(_ctx_for("ferrite_bead_pi")) == [], "T stole the Pi's match"
    assert pi.detect(_ctx_for("t_filter")) == [], "Pi stole the T's match"


# --- SR-407 seam guard -------------------------------------------------------
# These pin the REGULATOR GUARD (t_filter guard (e)). t_filter is symbol-gated,
# so on the vendor-extracted board-dialect fixtures (symbol is None) it is inert
# via a different mechanism. The guard's real job shows only when the recognizer
# seam is widened — routing symbol_of through _lib_id, the SR-407 step-4 flip. This
# builds ctx under that flip and asserts the buck output stage is NOT claimed.

def _flipped_ctx(fixture: str):
    """Post-placement ctx with symbol_of routed through _lib_id — the SR-407 step-4
    condition under which a symbol-less regulator fixture becomes classifiable."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    from kicad_mcp.authoring.sch_gd._util import _lib_id
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    spec = golden.load_spec(fixture)
    res = cached_run_once(spec, None)
    parts, catalog = res.parts, res.catalog

    def pin_world(ref, pad):
        p = parts.get(ref)
        try:
            return pin_world_position(p, pad, catalog) if p else None
        except Exception:
            return None

    return TemplateContext(
        circuit=parse_spec(spec, strict=False), catalog=catalog, part_at=parts,
        pin_world=pin_world,
        symbol_of=lambda r: _lib_id(parts[r]) if r in parts else None)


def test_regulator_guard_declines_buck_output_stage_under_the_seam_flip():
    """adp5052 wires each channel as SW -> L -> VOUT with an FB divider off VOUT.
    Under the seam flip that reads as a T (L series + R series + C to GND), and
    before guard (e) t_filter claimed all four channels — the buck output inductor
    plus the feedback divider's top leg posed as a passive filter. The guard must
    decline every one: the outer nets carry `switch`/`feedback` roles."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive
    matches = TFilterPrimitive().detect(_flipped_ctx("adp5052"))
    assert matches == [], (
        f"t_filter claimed a regulator's output stage: "
        f"{[(m.meta.get('in_net'), m.meta.get('out_net')) for m in matches]}")


def test_regulator_guard_holds_across_the_switching_corpus():
    """No switching-regulator fixture may yield a t_filter match under the flip —
    none of them contains a genuine T filter, so any match is the output-stage
    false positive guard (e) exists to reject."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive
    prim = TFilterPrimitive()
    offenders = {}
    for fx in ("adp5052", "lmr33630", "lt8640", "tps59124", "tps65263",
               "tps7h4012", "tps546c25"):
        ms = prim.detect(_flipped_ctx(fx))
        if ms:
            offenders[fx] = [(m.meta.get("in_net"), m.meta.get("out_net")) for m in ms]
    assert offenders == {}, f"t_filter false-triggered on regulators: {offenders}"
