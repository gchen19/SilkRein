"""SR-3165 — count a reroute's crossings on the line it draws, not its vertices.

``resolve_wire_crossings`` scores a candidate by ``_crossings_of_segs``, a
strict-interior test on both segments. A candidate that runs the SAME straight
line as the run it replaces, but with an extra vertex exactly where the line
crosses a foreign wire, therefore scores 0 crossings: each half merely ends on
the foreign wire. The pass took that as a resolution and drew the lead as two
collinear segments meeting on the other net's wire — the ``split_wire_crossing``
shape (SR-3140). Every routine instance on main a0c3b823d came from here, from a
pin-escape candidate whose escape vertex lands on the foreign riser in front of
the pin (lm2662 VIN/VOUT across N_CAPM, bus_with_third_consumer D0_T across
D1_T, tlv70033 VOUT across EN, timer_555_pwm CV across OUT).

:func:`ink_key` is the polyline with its collinear pass-through vertices
dropped — the same pixels, with no vertex for a crossing to hide on. The pass
counts crossings on it, for the run, its candidates and the other runs.
"""
from __future__ import annotations

_XY = tuple[float, float]
_EPS = 1e-3

#: The switch for the uncross pass (``resolve_wire_crossings``). ``False`` counts
#: on the vertices as before SR-3165 — a crossing can then hide on a vertex.
#:
#: First measured OFF, on SR-3245's branch (2026-12-08, production ``select_combo`` on
#: the 101 routine fixtures with this ON): the four sheets SR-3245 names keep
#: main's picks and no net goes from wires to labels, but lt8640 loses
#: ``port_labels`` — the lever is judged once, against a frame that now shows
#: the crossing, and never re-offered (SR-3365) — and ships without the names
#: BIAS / INTVCC / RT (blind judge: base, both orders). Turn it on with SR-3365.
#:
#: Still OFF after SR-3365 and SR-3378. Measured again on SR-3378 (2026-12-10, main
#: b082fbd69 plus the wires-win pass, same sweep): 98 of 101 sheets are main's;
#: lt8640 and tps56a37 select main's picks; lm2662 moves in geometry only. Two
#: sheets fail the acceptance: tps61088 puts COMP and ILIM on labels (SR-3493)
#: and tps546c25 gains a HARD in the ink lens (``label_struck_by_own_wire``
#: 2 -> 3).
#:
#: Still OFF after SR-3493. Measured once more (2026-12-10, main add2c056e plus
#: the family rescue's wire guard, which this flag arms — see
#: ``lever_wire_first.family_guard_armed``; same sweep): 98 of 101 sheets are
#: main's and no net goes from wires to labels. lm2662 still moves in geometry
#: only (blind judge: tie). Two sheets fail the acceptance, and the judge
#: prefers main's sheet on both, in both orders: tps61088 keeps COMP and ILIM
#: wired, and the lane search then seats R4 on U1's pin names to wire FSW
#: (SR-3516); tps546c25 takes ``comb_planner``, which stacks C10 on C11 and
#: strikes VDRV's name with its own wire (SR-3496 — main declines that comb only
#: for a dangling wire end the run-based count leaves).
#:
#: Still OFF after SR-3516 (2026-12-10, main 560016909 plus ``seat_text`` and
#: ``lead_clear``; same sweep, 98 of 101 main's, no sheet moves with the count
#: off). tps61088 now seats R4 clear of the pin names and keeps FSW, COMP and
#: ILIM wired. tps546c25 no longer takes the stacked comb, but one sheet still
#: fails the acceptance: its lane search keeps C11 one lane LEFT (with the
#: count off that trial draws a crossing and C11 goes one lane down), VCC is
#: then drawn as two glyphs with no wire, and MSEL2's name beside the one at
#: U1 lands along its own pin line — ``label_struck_by_own_wire`` 2 -> 3 in
#: the ink lens (SR-3496).
#:
#: Still OFF after the second slice of SR-3516 (2026-12-11, main 1d2c2c94e plus
#: one name per pin in the de-rake conversion and the lane step's hold on a
#: bystander's rail wire; same sweep, 98 of 101 main's once tps546c25's doubled
#: PHASE name is gone in both modes). tps546c25 now passes: the lane search
#: refuses C11 one lane left (it cost C10's VCC wire) and keeps the move main
#: keeps, no HARD gained, and the blind judge prefers the new sheet. lm2662:
#: geometry only, tie. One sheet still fails, on the judge alone: tps61088
#: keeps FSW, COMP and ILIM wired, drops no name, gains no LETHAL or HARD
#: (cosmetic 8 -> 10 in the ink lens), and main's sheet is preferred in both
#: orders. What is left there is the seat's side effect on the label slide:
#: R4's move makes 13 slides, one over the per-label salvage cap, so the whole
#: pass reverts and the labels of R1, R4 and L1 stay on their pin tips (SR-3516).
#:
#: ON since SR-3535 (2026-12-11, main 8f5e23a17 plus ``slide_salvage``; same
#: sweep, heavy rows included). 98 of 101 sheets are main's, no net goes from
#: wires to labels, no LETHAL or HARD is gained in the selector, ink or
#: production lens, no port name is dropped. tps61088 takes the per-label
#: salvage past the cap: FSW, COMP and ILIM wired, COMP / ILIM / SS named, the
#: labels of R1 and L1 off their pins, every lens at main's lex (blind judge:
#: the new sheet, both orders). lm2662 moves in geometry only (tie) and
#: tps546c25 drops ``derake_uncross`` from its pick (tie). The history above is
#: what each earlier attempt failed on.
COUNT_ON_DRAWN_LINE = True


def uncross_key(run: list[_XY]):
    """What the uncross pass counts a run's crossings on."""
    return ink_key(run) if COUNT_ON_DRAWN_LINE else run


def _between(p: _XY, v: _XY, q: _XY) -> bool:
    """``v`` is a pass-through vertex: ``p``-``v``-``q`` collinear on one axis
    and ``v`` strictly between them."""
    if abs(p[0] - v[0]) <= _EPS and abs(q[0] - v[0]) <= _EPS:
        return (p[1] - v[1]) * (q[1] - v[1]) < 0
    if abs(p[1] - v[1]) <= _EPS and abs(q[1] - v[1]) <= _EPS:
        return (p[0] - v[0]) * (q[0] - v[0]) < 0
    return False


def ink_key(run: list[_XY]) -> tuple[_XY, ...]:
    """``run`` rounded to 1 um, without repeated points or collinear
    pass-through vertices."""
    pts: list[_XY] = []
    for p in run:
        r = (round(p[0], 3), round(p[1], 3))
        if not pts or pts[-1] != r:
            pts.append(r)
    out: list[_XY] = []
    for p in pts:
        while len(out) >= 2 and _between(out[-2], out[-1], p):
            out.pop()
        out.append(p)
    return tuple(out)

