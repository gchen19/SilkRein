"""Detect/emit + clean-lex + no-false-trigger for the lc_output_filter motif.

The lc_output_filter Primitive recognizes a STANDALONE LC output filter (a 2-pin
power ``Device:L`` between two non-GND nets, with a shunt ``Device:C`` to GND on
exactly ONE side and NO regulator IC on the other) and draws it idiomatically
(research note design/greenfield/motif_library/research/rc_rlc_filters.md §5).
These tests assert it (1) fires on its own fixture with the right roles, (2)
claims only the internal VOUT signal node — never GND, (3) emits a clean
(0,0,*,*) serialized lex, and (4) does NOT false-trigger on the adjacent motifs
the research note names: the ferrite-bead pi (a bead, not a power L), the rc
low-pass (a series R, not an L), the two other ``Device:L`` corpus fixtures
(``rc_snubber``/``mosfet_low_side_switch`` — an inductor with NO shunt-C-to-GND),
and the regulator subsystems (the standalone gate). The corpus-wide byte-identity
guard lives in test_golden_harness.py.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "lc_output_filter"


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.lc_output_filter import (
        LcOutputFilterPrimitive)

    matches = LcOutputFilterPrimitive().detect(_ctx_for(FIXTURE))
    assert len(matches) == 1, f"expected one lc-output-filter match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"L1", "C1"}
    # Roles resolved by net role: VSW is the (switch/input) side, VOUT the signal
    # OUTPUT node carrying the shunt cap + the consumer, GND never an endpoint.
    assert m.meta["in_net"] == "VSW"
    assert m.meta["out_net"] == "VOUT"
    assert m.meta["gnd_net"] == "GND"
    assert m.meta["consumer_ref"] == "U1"


def test_emit_claims_vout_never_gnd():
    """A Primitive must claim the internal OUTPUT node AND the input rail node
    (VSW) — never GND (the power-symbol router owns GND, per decoupler.py;
    claiming it regresses ERC power_pin_not_driven). The motif now emits VSW's
    own naming label at the inductor's input pin (rotation 180 + justify right so
    the text grows OUTWARD, clear of the L body) and claims VSW so the generic
    router does not stub a second, rotation-0 label whose text runs over the
    inductor."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.lc_output_filter import (
        LcOutputFilterPrimitive)

    prim = LcOutputFilterPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"VOUT", "VSW"})
    assert "GND" not in local.handled_nets
    assert set(local.placed_parts) == {"L1", "C1"}
    # Every emitted wire carries the claimed OUTPUT node (no GND / input wires).
    assert all(w.net == "VOUT" for w in local.wires)
    # The input rail label is emitted by the motif, pointing OUTWARD (rot 180).
    vsw_labels = [l for l in local.labels if l.net == "VSW"]
    assert len(vsw_labels) == 1
    assert int(vsw_labels[0].rotation) % 360 == 180
    assert vsw_labels[0].justify == "right"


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
    """The recognizer must stay silent on the look-alikes the research note flags:
      - ferrite_bead_pi: a series BEAD (not a power Device:L).
      - rc_lowpass / rc_highpass / rc_snubber-as-filter: a series R (not an L).
      - rc_snubber / mosfet_low_side_switch: a Device:L with NO shunt-C-to-GND on
        either inductor net (guard (d): exactly one side must carry a shunt cap).
      - every tps*/lmr*/lt* regulator: the standalone gate (guard (c)) — and none
        of them even uses a Device:L, so this is a double no-op.
    """
    from kicad_mcp.authoring.sch_gd.layer2_templates.lc_output_filter import (
        LcOutputFilterPrimitive)

    prim = LcOutputFilterPrimitive()
    for fixture in ("ferrite_bead_pi", "rc_lowpass", "rc_highpass", "rc_snubber",
                    "mosfet_low_side_switch", "regulator_with_fb_and_indicator",
                    "lmr33630", "lt8640", "tps546c23", "signal_chain_3block"):
        if not (golden.CORPUS / fixture / "spec.json").exists():
            continue
        assert prim.detect(_ctx_for(fixture)) == [], \
            f"lc_output_filter false-triggered on {fixture}"
