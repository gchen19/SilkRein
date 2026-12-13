"""SR-1149 — ``mosfet_high_side_switch`` must not claim a net it cannot draw.

The template returns ``handled_nets={gate_net, drain_net}``, which is a promise
to draw ALL of both nets: ``glue`` marks a handled net ``"template"`` and skips
it entirely, so it never reaches the generic router — and the generic router is
the only thing that owns the body-obstacle machinery.

That promise holds only while the drain net is the switch's own internal
switch→load node. The pre-SR-1149 guard rejected a rail **by NAME**
(``power_symbol_for(drain_net)``), which a CUSTOM-named switched rail walks
straight past. On ``pic_programmer`` the drain net is ``pic_sockets_VCC_PIC`` —
a switched VCC feeding **11 nodes across 10 refs** (C6, C7, JP1, P2, P3, Q3,
R21, U1, U5, U6) — while the template owns four (C7, Q3, R19, R20). It claimed
the net anyway and drew unrouted trunks to parts it knows nothing about: three
pierced the 40-pin ``SUPP40`` socket and one the ``PIC12C508A`` body, for **4
LETHAL ``wire_through_body``**.

The fix declines on COVERAGE rather than on the name — the same discipline as
``fb_divider``'s multi_channel decline. Measured at ``main@1d9c7167``:

  pic_programmer per-unit, sch_gd, through ``build_project``
    lex        (4, 7, 53, 39) -> (0, 9, 38, 42)
    kinds      wire_through_body 4 -> 0, wire_over_pin_text 15 -> 0,
               label_inside_body 3 -> 4, label_over_pin_text 3 -> 4
    partitions 34/34 matched, 0 extra   (EXACT, both arms)
    ERC        0 errors                 (both arms)

Corpus impact is two fixtures and both are **byte-identical**: the
``mosfet_high_side_switch`` fixture still engages (its DRAIN net really is the
internal node), and ``source_follower`` — the only other detector hit — emits
the same bytes with the template engaged or declined.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

FIX = Path(__file__).resolve().parent / "fixtures/demo_regen/pic_programmer"


def _prim():
    from kicad_mcp.authoring.sch_gd.layer2_templates.mosfet_high_side_switch import (
        MosfetHighSideSwitchPrimitive,
    )
    return MosfetHighSideSwitchPrimitive()


def _ctx(spec: dict):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    circuit = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circuit.parts}
    return TemplateContext(
        circuit=circuit, catalog=None, part_at=parts,
        pin_world=lambda r, p: None,
        symbol_of=lambda r: parts[r].symbol if r in parts else None)


def test_declines_the_fanned_out_switched_rail_on_pic():
    """The regression itself: on pic_programmer the template must NOT fire.

    Asserted on ``detect`` rather than on pic's lex so the test names the
    DECISION. The lex consequence is locked separately by the SR-986 canary
    baseline (``pic_programmer.per_unit.sch_gd.lex``), re-recorded to
    (0, 9, 38, 42) by this change.
    """
    spec = json.loads((FIX / "spec_units.json").read_text())
    assert _prim().detect(_ctx(spec)) == [], (
        "mosfet_high_side_switch fired on pic_programmer: it would claim "
        "pic_sockets_VCC_PIC (10 refs) while owning 4, and draw unrouted "
        "trunks through the SUPP40 and PIC bodies")


def test_the_net_it_would_have_claimed_really_does_fan_out():
    """NEGATIVE CONTROL for the test above.

    If the spec ever changes so ``pic_sockets_VCC_PIC`` stops fanning out past
    the switch's load, the decline above would start passing for the WRONG
    reason (nothing to claim) and would stop guarding anything.
    """
    spec = json.loads((FIX / "spec_units.json").read_text())
    net = next(n for n in spec["nets"] if n["name"] == "pic_sockets_VCC_PIC")
    refs = {nd[0] for nd in net["nodes"]}
    assert len(refs) >= 8, (
        f"pic_sockets_VCC_PIC now touches only {sorted(refs)} — the fan-out "
        "this issue is about is gone; re-point the test at a net that has it")
    assert {"P3", "U6"} <= refs, (
        "the SUPP40 socket (P3) and the PIC (U6) are the bodies the claimed "
        "trunks pierced; they must still be on the net for this to guard")


@pytest.mark.parametrize("fx", ["mosfet_high_side_switch", "source_follower"])
def test_corpus_carriers_keep_their_verdict(fx):
    """The two corpus fixtures the detector touches.

    ``mosfet_high_side_switch`` must STILL fire — its DRAIN net is the genuine
    internal switch→load node, and declining there would delete the template's
    whole reason to exist. ``source_follower`` declines under the coverage
    guard, and was measured byte-identical either way (see module docstring),
    so its decline costs nothing.
    """
    from kicad_mcp.authoring.sch_gd.verification import golden

    fired = bool(_prim().detect(_ctx(golden.load_spec(fx))))
    assert fired == (fx == "mosfet_high_side_switch"), (
        f"{fx}: engagement flipped — re-measure the emit before re-recording; "
        "both fixtures were byte-identical across this guard when it landed")
