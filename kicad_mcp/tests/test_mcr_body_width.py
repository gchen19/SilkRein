"""SR-402 follow-up — the congruent-block pose must slot parts by their REAL width.

The pose's collision tests used ``_SLOT_HALF_W = 3.81``, a constant calibrated
for the 2-pin passives that make up tps65263's congruent core (real half-widths
3.63-5.03). tps59124's core also contains its Q1-Q4 half-bridge FETs, and the
regulator fixtures carry no ``_lib_symbols``, so those render as a
``Connector_Generic:Conn_01x06`` placeholder measuring **hw = 16.08 mm — 4.2x the
constant**. The pose therefore tested a +-3.81 mm box, dropped a ~32 mm-wide body
across U1/Q, and the wires that then had to cross it were tps59124's three
``wire_through_body`` LETHALs (measured: serial lex (0,2,43,48) -> (3,1,50,48)).

Lane occupancy had the same blind spot from the other side: keyed by lane x, it
only ever compared items in the SAME lane, while a 32 mm body spans three of the
10.16 mm lanes.

With both tests width-aware, tps59124 can no longer slot its FETs and DECLINES
the fixture outright — which is the module's own stated rule ("a channel that
cannot be fully slotted is not posed at all") and is strictly better than posing
a colliding block the registry then has to reject.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import default_symbol_for, parse_spec
from kicad_mcp.authoring.sch.keepout import label_aware_half_extents
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates import multi_channel_repeat as M
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec

GOLDEN_DIR = Path(__file__).resolve().parent / "goldens/sch_gd_emit"


def _pose(fx: str):
    spec = load_spec(fx)
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    return M._apply_multi_channel_repeat(parts, circuit, catalog)


# --- the premise: a core part far wider than the slot constant --------------

def test_tps59124_core_contains_a_body_far_wider_than_the_slot_constant():
    """If this stops holding, the fix below is no longer load-bearing."""
    spec = load_spec("tps59124")
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    q = next(p for p in circuit.parts if p.ref.startswith("Q"))
    lib = getattr(q, "symbol", None) or default_symbol_for(
        q.ref, getattr(q, "footprint", "") or "")
    hw, _hh = label_aware_half_extents(q, lib, catalog)
    assert hw > 3 * M._SLOT_HALF_W, (
        f"{q.ref} half-width {hw:.2f} vs slot constant {M._SLOT_HALF_W}")


# --- the fix ----------------------------------------------------------------

def test_clear_of_static_defaults_to_the_constant_but_accepts_a_real_width():
    """Signature contract — callers pass the item's own extent."""
    import inspect

    src = inspect.getsource(M._apply_multi_channel_repeat)
    assert "_clear_of_static(lx, lo, hi, hw)" in src, (
        "the static-collision test is no longer called with the item's real "
        "half-width — re-read SR-402's width analysis before changing this")
    assert "_clear_of_placed(lx, lo, hi, hw)" in src, (
        "the width-aware neighbour test is gone; lane_used alone cannot see a "
        "body that straddles lanes")


@pytest.mark.slow
def test_tps59124_declines_rather_than_posing_a_colliding_block():
    """A channel that cannot be fully slotted is not posed at all. Declining is
    byte-identical; the pre-fix alternative was a pose carrying three
    wire_through_body LETHALs that the registry rejected anyway."""
    assert _pose("tps59124") == set()


@pytest.mark.slow
@pytest.mark.parametrize("fx,least", [("tps65263", 20), ("adp5052", 20)])
def test_the_passive_cored_carriers_still_pose(fx, least):
    """Their cores are 2-pin R/C/L (half-widths 3.63-5.03), so the width-aware
    tests barely move them — the pose must still fire."""
    assert len(_pose(fx)) >= least


# --- the finding worth pinning ---------------------------------------------

def test_the_pose_ships_on_no_fixture_today():
    """``multi_channel_repeat`` appears in NO recorded combo and in no floor
    baseline entry, so every change to the pose is byte-identical in production
    by construction.

    SR-734 (2026-08-06) resolved the guard half of why: the pose's ``overlay``
    0→2 was a CANDIDATE-FRAME artifact (the full ship frame carries 0), and
    ``Lever.accept`` now re-judges a sole-overlay decline on the final frame —
    measured at the decision point, ``chosen+mcr`` on tps65263 is ACCEPTED
    ((0,3,44,27) -> (0,0,50,32), all three HARD cleared). What still keeps the
    pose out of every recorded combo is the SR-708 size gate: tps65263 (31
    parts) and adp5052 (34) never run selection (``select_combo`` mirrors the
    gate — SR-826), tps59124 declines at the pose level (body width), and
    ltm4644's chosen build is (0,0) so the trigger never fires.

    When a size-gate change (or a new in-cap carrier) lets the pose actually
    ship, this test fails — which is the moment to re-record goldens and
    re-measure the floor.
    """
    shipped = [p.name for p in sorted(GOLDEN_DIR.glob("*.combo.json"))
               if "multi_channel_repeat" in p.read_text()]
    assert shipped == [], (
        f"multi_channel_repeat now ships on {shipped} — re-measure the floor and "
        "re-record goldens; see SR-402")
