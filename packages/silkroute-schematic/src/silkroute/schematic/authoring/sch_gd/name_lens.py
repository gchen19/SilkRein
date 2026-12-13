"""SR-1661 — the NAME lens' two predicates, kept out of ``registry`` (SR-1663 size gate).

A schematic that does not name a net is missing information no lex term counts, so
when the selector declines the lever that supplies a net's ONLY name, the reason has
to be checked against the artifact rather than the sweep's candidate frame. These are
the two questions ``Lever.accept`` asks to do that; the policy (which levers, which
dimensions) stays in ``registry`` with the rest of the acceptance contract.

**Why it exists.** Under SR-1548's adopted ink ruler the selector drops ``port_labels``
from 5 of 7 moved picks — 9 net names, measured with ``_dropped_port_nets`` rather
than a judge (tps7h4012 five, max38641 SW, i2c_bidir_ports SCL, same_net_doubled_wire
A, mcu_decoupling_congestion IO3). Traced, the veto is not the label's ink: on
i2c_bidir_ports the name-recovering candidate is refused on a ``wire_over_power_glyph``
LETHAL, a same-net ``label_over_label`` HARD and an overlay short that exist ONLY in
the sweep's candidate frame — a crossing stub the final emit's
``relocate_crossing_stubs`` removes — while the two combos' final emits are identical.
On same_net_doubled_wire the declined candidate's final frame is strictly better.

**The shape.** The SR-734/SR-954 final-frame lenses, one tier up: the never-declinable
tiers are re-judged on the artifact, never relaxed. A candidate whose FINAL emit
carries the defect is still declined, and an unmeasurable frame keeps the incumbent.
All three dimensions move together because one phantom trips all three — a lens that
re-framed only lethal+HARD never opened (measured).

**What it does not fix.** lm2662 still loses three names: its trace shows the lens
refusing and accepting correctly, and the empty pick coming from the FLOOR RESCUE,
whose diag-lex comparison has no term for a name either (SR-1698).

Full write-up: ``design/sch_gd_1661_name_lens_2026-09-20.md``.
"""
from __future__ import annotations

from .layer3_judgment.detectors import _dropped_port_nets


def final_frame_holds(ctx, cand, chosen, *, diag_lex_final, final_frame_overlay) -> bool:
    """SR-1661 — does the ARTIFACT hold where the candidate frame said it did not?
    The lens re-judges the three dimensions one phantom trips (lethal, HARD and
    the overlay short) on the final emits of both combos. Unmeasurable on either
    side keeps the incumbent, like every other lens here."""
    cs = diag_lex_final(ctx.spec, cand[0])
    hs = diag_lex_final(ctx.spec, chosen[0])
    if cs is None or hs is None or cs[:3] > hs[:3]:
        return False
    co = final_frame_overlay(ctx.spec, cand[0])
    ho = final_frame_overlay(ctx.spec, chosen[0])
    return not (co is None or ho is None or co > ho)


def recovers_a_name(ctx, cand, chosen) -> bool:
    """Does ``cand`` name an external-interface net that ``chosen`` leaves
    unnamed? The SR-1661 lens turns on exactly this: a label that is a net's ONLY
    name is information the lex has no term for, so the selector will trade it
    away for a phantom unless the trade is checked here. Unmeasurable → False
    (the lens does not open)."""
    try:
        return bool(_dropped_port_nets(chosen[1], ctx.circuit)
                    - _dropped_port_nets(cand[1], ctx.circuit))
    except Exception:  # a lens that cannot measure stays shut
        return False




def lens_opens(guard, ctx, cand, chosen, *, dc_replace) -> bool:
    """Does the lens apply to THIS decline? Only when the lever declares it, the
    adopted ink ruler is on (under the pinned frame the lens is inert, so no pick
    can move before SR-1548's half lands), the case against the candidate is the
    dimensions one phantom trips — lethal, HARD, the overlay short — with every
    other guarded dimension holding, and the candidate recovers a net's only name."""
    from . import scoring
    return bool(
        guard.lethal_final_frame
        and scoring.SELECTOR_INK_RULER
        and (cand[3][0] > chosen[3][0] or cand[3][1] > chosen[3][1]
             or (guard.overlay and cand[5] > chosen[5]))
        and dc_replace(guard, overlay=False).holds(ctx, cand, chosen,
                                                   lethal=False, hard=False)
        and recovers_a_name(ctx, cand, chosen))
