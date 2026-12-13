# Why sch_gd output is still miserable — review, 2026-09-14

Measured on `origin/main` @ `7bb620d6`. Renders: 10 corpus goldens re-emitted at their
recorded combos (`emit_fixed`), 200 dpi, plus the hand references for lmr33630 / lt3045.
Scratch worktree: `scratchpad/main`; renders under `scratchpad/renders/{real,hand,census}`.

## 1. What the eye sees (lmr33630, tps546c23, timer_555_pwm, lt3045, opamp_sallen_key)

* Wires take 15 mm detours around the whole circuit (timer_555: VCC loops from J1 around
  under the IC; sallen_key: feedback loops below the sheet frame; lmr33630: the FB return
  drawn as a rectangle under U1).
* Parts are scattered with no signal flow (lt3045: R2/R3/C3/R5 in a random cloud; C1
  "4.7uF" sits on a wire).
* Text piles up: value on value ("VOUT" twice on C6/R1), value on body ("16k" on R2,
  "100nF" on Cvp), rotated labels along resistor bodies ("PGFB", "VOUT" on lt3045).
* Big ICs are a single-column strip with pin names hidden and a net label pasted on
  every pin (tps546c23: 30-pin strip, four PWR_FLAGs stacked at the VIN pins).
* Parts land outside the subsystem frame (sallen_key: Cvn below the "filter" box).

## 2. Six root causes, in order of leverage

### A. The scorer is a collision census, not a layout objective.
`score_schematic_report` prices bbox/ink overlaps by tier. It has NO term for wire length,
bend count, detour, part scatter, flow direction, alignment, or whitespace. The selector
(`registry._family`) ranks on `(lethal, hard, short-family)` only; `hpwl` /
`regularity_metrics` exist in `scorecard.py` but are referenced 0 times in
`registry.py` / `selection.py`. So a sheet with a 200 mm loop and a sheet with a
10 mm wire score identically; nothing in the pipeline is ever asked to prefer the second.

### B. Placement is a point-mass spring solver with no pin sides and no text.
`solve_layout`: ideal spring 25.4 mm, k=0.10, 300 iters, bodies as boxes with a 2.54 mm pad.
Parts are points; ORIENTATION is not a solver variable (a separate opt-in lever,
`connection_aware_orient`, used by 14/101 combos). Which side a pin is on never enters
placement, so the router inherits geometry where the pin faces away from its partner.
Body half-extents (`keepout_half_extents` / `label_aware_half_extents`) reserve pin-stub +
label room but NOT Reference/Value text; those are placed afterwards by fixed offsets
(`text_layout.property_offsets`: 3 mm clearance, 5.08 mm stack) with no collision check.
Flow constraints (`_flow_constraints`) need a net `driver` field — present in 17/104 specs.

### C. The router is 12 fixed shapes, not a search.
`routing._candidates`: straight, HV, VH, then a fan of Z-routes at mid and at ±15.0 mm.
`_is_clear` tests only body bboxes + foreign pin keepouts; other nets' WIRES are not
obstacles at route time (crossings are patched later by `route_off_foreign_tracks` and the
score-gated reroute passes). A multi-pin net is routed pin[i]→pin[i+1] in SPEC NODE ORDER
(`net_wire_pins`), no MST/Steiner ordering. That is where the loops come from: the first
blocked HV/VH candidate falls through to a 15 mm detour, and a 3-pin net whose middle node
is far away drags the wire across the sheet.

### D. 41 of 101 fixtures draw the IC as a generic connector.
48 of 120 `U` references use `Connector_Generic:Conn_01x*` (one pin column, names
hidden). Every net has to enter from one side, the emitter drops a net label on each pin,
and a 30-pin part becomes a 76 mm wall. No placer or router can make that legible; the
catalog gap is upstream of everything else.

### E. The pipeline is one 4,200-line function of score-gated patches.
`glue._run_once` (lines 1263-5490): placement → route → then ~25 opt-in actors (label
slide, crossing reroute, legibility refine, wire hygiene, glyph refine, port labels, pierce
clear, trunk→label conversion, bus consolidation, host nudge …), each gated on the SAME
overlap-only lex from (A) and each doing a full serialize+parse+score per trial. 18
registered levers, 21 distinct keys in recorded combos, 25/101 combos empty. This is a
greedy local search over a ruler that cannot see the defects the user names; every pass
can only move something until it stops touching something else.

### F. The target the pipeline is measured against is not a good schematic.
`hand_reference_metrics` calls the hand references "the authoritative what-good-looks-like".
The lmr33630 reference is a label-only sheet (every part standalone, a net label on every
pin — no inter-part wires at all). Under today's production ruler the 42 hand references
score L/H/S/C = 162/108/154/694 (22 of 42 carry a LETHAL or HARD; scored without spec, so
net-merge kinds may shift, but `inter_net_wire_crossing` ×69 is pure geometry). Either the
references are weak, or the ruler is, or both — and `beats_reference` is built on them.

## 3. The recorded goldens are already red under today's ruler

Census, all 101 routine fixtures re-emitted at their `*.combo.json`, production lens:
L/H/S/C = 16/41/494/541; 11 fixtures carry a LETHAL (`power_glyph_on_label` ×14,
`wire_over_power_glyph` ×2), 23 carry a HARD. The 09-08 kickoff quoted 0/4 for the whole
corpus; SR-1547/SR-1552 (merged 09-14) re-priced pairs the combos were selected blind to.
So the "GREEN" the gate train reports is byte-identity to a golden that the current
scorer itself rejects.

## 3b. Cost of the lever search

Bare emit vs `run_on_spec` auto-select: lmr33630 3.3 s → 161 s; timer_555_pwm 1.1 s → 45 s.
40-50× the single-emit cost, and the lmr33630 pick still carries 1 L / 4 H under today's ruler.

## 4. What would actually move the picture (ordered)

1. Put wire length / bends / crossings and a whitespace-regularity term INTO the selection
   objective (after the lex floor), and make the eyeball frame the selection frame (SR-1548).
   Until the objective can see a detour, no lever will ever be selected for removing one.
2. Replace `_candidates` with a grid A*/maze router over a shared occupancy (bodies, text
   boxes, other nets' wires) and route nets as MST/Steiner, longest-first. This is the
   single change that removes the loops.
3. Make orientation and pin-side a placement variable (rotate/mirror 2-pin parts so the
   connected pin faces the partner; place decaps by pin, not by ref).
4. Give the catalog real symbols for the 41 connector-strip ICs (multi-side, grouped
   pins), or synthesise a 4-side symbol from pin roles.
5. Re-record the 101 combos under the current ruler and re-judge the hand references;
   drop or fix references that score LETHAL.

## 5. Follow-up 2026-09-15 — epic SR-1640 filed; step 1 (router) tested and REJECTED

Issues: SR-1634 objective, SR-1635 placement, SR-1636 router, SR-1637 catalog, SR-1638 pipeline,
SR-1639 references; epic SR-1640. Maze router built (PR SR-1641, draft, opt-in). Corpus census
(101, recorded combos, production): lethal 16 → 39, 17 better / 24 worse. Verdict and the
three measured mechanisms are on SR-1640. New order: SR-1637 → SR-1635 → SR-1638 → SR-1634.

## 6. 2026-09-15 — SR-1637 catalog lane: symbol CONFIRMED, default flip REJECTED (PR SR-1650 draft)
Four-side synthesiser (`ic_symbol_synth.py`, opt-in). 41 affected fixtures: lex 7/26/94 (ctl) →
42/64/601 (recorded combos) → 26/42/579 (re-selected), ERC 0 → 2 → 4 floating pins from
`power_rail` merges. Every regression is a downstream actor assuming one-sided pins ⇒ SR-1638
gates both SR-1636 and SR-1637.

## 7. 2026-09-15 — SR-1638 pipeline lane: wire-stage contract CONFIRMED; SR-1651 filed
Connectivity guard (refine gate), unified hygiene predicate, exit repair. Synth arm ERC 2→0 at zero
lex cost; maze router reaches the sheet (timer_555 377→321 mm) but stays net-negative (42 lethal vs
16). 9/101 DEFAULT emits on main ship ERC errors; the corpus ERC gate scopes those kinds out (SR-1651).

## 8. 2026-09-16 — SR-1651 ERC lane: CONFIRMED (PR SR-1653 draft)
Control corrected: 5/101 ship-path ERC errors (9 through the golden harness, which omitted the
driven-rail set). After: 0/101 on both serializers; gate over every error kind, ledger empty; lex
+10 HARD (coincident label idiom, priced by the ruler); 18 goldens move → gate-train regen.

## 9. 2026-09-17 — SR-1634 objective lane: wire PREFERENCE CONFIRMED, wire GUARD rejected
Selector's own explored space held strictly shorter candidates it rejected on area/cosmetics
(lt3045 174→121 mm at equal L/H/S). Post-fold preference within the floor, judged on the ship
frame: 4/16 picks change, lethal 2→0, wire −9 %, bends −14 %, +2 HARD text piles. Guard on every
lever blocked a lethal-fixing lever (lmr33630) → rejected.
