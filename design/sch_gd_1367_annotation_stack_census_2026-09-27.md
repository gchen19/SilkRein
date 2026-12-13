# SR-1367: the caption-mash kind in the selection lens, measured over the whole corpus

**Verdict: do not flip it.** `scoring.SELECTOR_ANNOTATION_STACK` (default `False`)
now exists, so the greedy fold *can* rank `annotation_over_annotation` (the
issue's option 1, shaped like SR-1662's eclipse flag). Turned on, it moves
**4 picks** across 101 fixtures. None of those moves is pre-existing drift. On
two of them the new pick **drops `port_labels`**, and 3–4 port nets end up with
no visible label at all. That is the trade the issue already priced as the
wrong one. Most of what the flag charges for never reaches the page.

## What was added

* `SELECTOR_ANNOTATION_STACK = False` in `scoring.py`. When it is on,
  `selection_lens_kwargs()` adds `detect_annotation_stack=True`. When it is off,
  the key is **absent**, not `False`, so every call site that splats the lens
  passes exactly what it passed on main.
* `tests/test_selector_annotation_stack_1367.py` checks four things:
  * default off;
  * off is byte-identical;
  * on adds only this key;
  * the flag is independent of `SELECTOR_INK_RULER` in both directions, and
    `_serialized_lex` (both its selection and `emit_frame` paths) really hands
    the kwarg to `score_schematic`.
* `scripts/probe_1367_annotation_stack_census.py`: the census below.

## Method

One process per (fixture, arm), so the ON arm cannot inherit OFF's in-process
memo. The run covered all 101 fixtures that have a committed `.combo.json`,
with 0 errors.

```
python scripts/probe_1367_annotation_stack_census.py --fixture <fx> --arm off     --out rows.jsonl
python scripts/probe_1367_annotation_stack_census.py --fixture <fx> --arm on      --out rows.jsonl
python scripts/probe_1367_annotation_stack_census.py --fixture <fx> --arm control --out rows.jsonl   # movers only
python scripts/probe_1367_annotation_stack_census.py --summarize rows.jsonl
```

* **off**: build the recorded combo with the flag off. Then score that one build
  with the selector's own lex (`_serialized_lex`) twice, bare and with the flag.
  Also score the ship-frame emit (`golden.emit_fixed`) with the detector on.
* **on**: turn the flag on for the whole process. Record the recorded combo's
  emit sha (the lens is also consulted by gates *inside* `_run_once`). Then run
  `golden.select_combo` (registry plus rescue, the same two steps the goldens
  record) and compare its pick with the recorded combo.
* **control**: run `select_combo` with the flag **off**, for each mover, so that
  pre-existing drift (the kind SR-1572 caused on lmr33630 in SR-1662's run) is
  never blamed on this flag.

The box was loaded (load 40–70) the whole time. The five heavy selections
(ltm4644, mcu_decoupling_congestion, tps546c25, tps59124, tps7h4012) took
2–3 hours each. The rest took seconds to minutes.

## Static: what the fold is blind to, and what actually ships

| | fixtures | instances |
|---|---|---|
| selector frame, recorded combo: the lex moves bare → flag | **34** | 55 SOFT (+ cosmetic grazes on 4) |
| ship frame, recorded combo: `annotation_over_annotation` present | **13** | 17 |
| in both | 12 | |
| selector frame only (**phantom**: the final emit splits the stack) | **22** | |
| ship frame only (the selector is blind and the flag would not help) | 1 (`crystal_damping_r`) | |

That split is the finding the issue did not have. The selector scores the cheap
legacy frame (SR-628): no `horizontal_fields`, no destack. `boundary_score` itself
records that this frame carries a "transient symbol-default stack the final emit
splits". So on 22 of the 34 fixtures, the flag charges the fold for a caption
mash **the user never receives**. This is the SR-1471 shape again, a FRAME gap
rather than a LENS gap: adding the dimension to the lens does not close it,
because the lens is reading the wrong frame.

(The 13 ship-frame fixtures agree with SR-1464's post-repair count of 12. The
difference is `tps7h4012`, which SR-1464 had not counted.)

Per-fixture static delta (selector lex bare → flag, ship-frame aoa count):

| fixture | recorded combo | selector lex bare → flag | ship aoa |
|---|---|---|---|
| adp5052 | {} | (0,0,4,33) → (0,0,7,33) | 2 |
| bus_with_third_consumer | connection_aware_orient, label_outward_justify, pin_anchor, port_labels | (0,0,0,5) → (0,0,3,5) | 0 |
| crystal_damping_r | {} | (0,0,0,3) = | 1 |
| crystal_lse_32k | {} | (0,0,4,1) → (0,0,5,1) | 0 |
| crystal_rotated | {} | (0,0,0,3) → (0,0,2,3) | 0 |
| diff_pair_mirror | coupled_mirror | (0,0,0,1) → (0,0,2,3) | 1 |
| ferrite_bead_pi | {} | (0,0,0,4) → (0,0,1,4) | 0 |
| i2c_bidir_ports | port_labels, power_glyph_avoid_pierce | (0,0,0,6) → (0,0,1,6) | 0 |
| i2c_pullup_pair | decap_anchor, decap_power_hop, label_outward_justify | (0,0,4,0) → (0,0,5,0) | 0 |
| lc_output_filter | {} | (0,0,0,3) → (0,0,1,3) | 0 |
| led_bank4 | port_labels | (0,0,6,10) → (0,0,9,10) | 1 |
| lt3045 | port_labels | (0,0,2,17) → (0,0,3,17) | 0 |
| lt8640 | decap_anchor, lane_arbiter, pin_anchor, port_labels | (0,0,0,8) → (0,0,2,8) | 0 |
| ltm4644 | {} | (0,0,76,16) → (0,0,77,16) | 0 |
| mcu_dec_bank | port_labels | (0,0,8,7) → (0,0,9,7) | 0 |
| mosfet_low_side_switch | {} | (0,0,0,0) → (0,0,1,0) | 0 |
| opamp_difference | pin_anchor, port_labels | (0,0,5,6) → (0,0,5,7) | 0 |
| opamp_integrator | port_labels | (0,0,4,4) → (0,0,7,4) | 1 |
| opamp_inverting | port_labels | (0,0,4,3) → (0,0,6,3) | 1 |
| opamp_noninverting | pin_anchor | (0,0,4,3) → (0,0,6,3) | 1 |
| opamp_sallen_key | {} | (0,0,4,4) → (0,0,6,4) | 1 |
| opamp_summing | port_labels | (0,0,4,5) → (0,0,6,5) | 1 |
| rc_highpass | {} | (0,0,0,2) → (0,0,2,2) | 0 |
| rc_lowpass | {} | (0,0,0,2) → (0,0,1,2) | 0 |
| same_net_doubled_wire | decap_power_hop, port_labels, power_avoid_wires | (0,0,1,4) → (0,0,2,4) | 0 |
| signal_bus_crossing | connection_aware_orient, coupled_mirror, pin_anchor | (0,0,0,6) → (0,0,1,6) | 0 |
| t_filter | port_labels | (0,0,0,2) → (0,0,2,2) | 0 |
| tps546c23 | derake_body_ride | (0,0,4,31) → (0,0,7,31) | 2 |
| tps546c25 | decap_anchor, label_eclipse_slides | (0,1,9,20) → (0,1,10,20) | 0 |
| tps59124 | derake_body_ride, port_labels | (0,0,2,54) → (0,0,5,56) | 2 |
| tps61088 | align_decaps, decap_anchor, derake_body_ride | (0,0,2,14) → (0,0,3,14) | 0 |
| tps65263 | {} | (0,2,4,30) → (0,2,5,30) | 0 |
| tps7h4012 | connection_aware_orient, fb_divider, pin_anchor, port_labels | (0,0,3,24) → (0,0,5,25) | 2 |
| usb_front_end_c | align_decaps, decap_anchor | (0,0,31,21) → (0,0,32,21) | 1 |
| vdda_bead_filter | {} | (0,0,3,1) → (0,0,4,1) | 0 |

The other 66 fixtures have identical selector lexes and 0 ship-frame aoa.

## Picks: flag ON vs recorded, with the flag-OFF control

| fixture | recorded | picked, flag ON | control (flag OFF) | ship lex recorded → picked | ship aoa | dropped port nets recorded → picked |
|---|---|---|---|---|---|---|
| **mcu_dec_bank** | port_labels | **{}** | stays | (0,0,8,6) → (0,0,8,5) | 0 → 0 | **0 → 4** (DEC1–DEC4) |
| **tps7h4012** | connection_aware_orient, fb_divider, pin_anchor, port_labels | **−port_labels** | stays | (0,1,12,17)¹ → (0,1,10,16) | 2¹ → 0 | **0 → 3** (LDOCAP, RT, VIN) |
| bq25622_charger | {} | {joint_power_annotation} | stays | (0,1,8,12) → (0,1,8,11) | 0 → 0 | 5 → 5 |
| lmr33630 | connection_aware_orient, pin_anchor | {pin_anchor} | stays | (1,4,1,7)¹ → (0,2,1,10) | 0 → 0 | 0 → 0 |

¹ This is the recorded combo as it ships today (flag off). With the flag on, the
*same* recorded combo already emits differently: tps7h4012 goes to (1,0,11,14),
lmr33630 to (0,2,1,10). The ship-lex column therefore compares today's sheet
with the sheet the flag would ship.

How to read the four movers:

* **mcu_dec_bank is a pure phantom.** With `port_labels` on, the recorded sheet
  carries **0** caption mashes in the ship frame. The fold is charged +1 SOFT in
  its legacy frame and pays for it by un-labelling four decoupling nets. This is
  the exact failure `port_labels`' source comment warns about.
* **tps7h4012 is the issue's motivating fixture, and the flag does what the
  issue predicted.** Ranking the kind drops `port_labels`, which removes the 2
  real caption mashes and leaves 3 ports unlabelled. The issue's table already
  rates that trade as the wrong way round.
* **bq25622_charger** moves even though its selector lex is identical, bare and
  flagged, at both the recorded and the picked combo. The move is
  path-dependent: an intermediate fold candidate re-ranked. The new sheet is one
  cosmetic better and drops no more ports than before. On its own this looks
  harmless, but it has not been adjudicated.
* **lmr33630** moves because the flag changes *emission* inside `_run_once`,
  not because of the pick. With the flag on, the recorded combo already ships
  (0,2,1,10), where today it ships (1,4,1,7), and the new pick lands on the same
  lex. It looks like an improvement, but it has not been adjudicated, and it is
  exactly the fixture whose recorded emit SR-1536's measurement warned is
  sensitive to lens changes inside `_run_once`.

Two more things are true with the flag on:

* **The emission of the recorded combo changes** on **3** fixtures (lmr33630, tps546c25, tps7h4012). The lens is
  consulted inside `_run_once` (the `emit_frame` orient gate, and the label
  slide gate in `glue`), so the flag changes emission as well as selection.
  Adopting it would therefore need emit-golden re-records even on fixtures
  whose pick does not move.
* The known-red SR-1572 drift on lmr33630 did **not** reproduce in the control
  arm: the flag-off selection returns the recorded combo. So lmr33630 is a
  genuine mover here.

## Decision

This is not flipped, and no combos are re-recorded. The census shows pick
movement, and the scope rule for this PR was "flip only on zero movement".
Beyond that rule, the moves themselves argue against the flip:

1. **mcu_dec_bank and tps7h4012 drop `port_labels`.** The selector-frame charge
   that drives this is a phantom on mcu_dec_bank, where the ship frame carries
   0 aoa with the lever. On tps7h4012 the charge is real, but it buys back 2
   caption mashes for 3 unlabelled ports. The issue's own table rates both of
   these as bad trades.
2. **22 of 34 charged fixtures are phantoms of the selector's legacy frame.**
   Ranking the kind in that frame prices text the user never sees.

The next step is a decision on the issue, not more code on this switch. The
evidence points at one of these:

* **Frame first.** Score the caption kind on the final-emit frame. That means
  either `_serialized_lex` gets destack/`horizontal_fields` for this kind only,
  or the check goes through a per-lever ship-frame re-judgment
  (`registry._diag_lex_final`, the SR-1471 / SR-734 / SR-954 precedent). The phantom
  22 drop out on their own. Then re-run this census with `--arm on`, where
  mcu_dec_bank is the canary.
* **Option 2** (a comparable unit on `Improvement` so that `dropped_ports → 0`
  weighs against `captions +2`) is still the only shape that prices
  tps7h4012's trade honestly. The frame fix alone would still let the selector
  drop its 3 ports.

Per-fixture JSONL rows reproduce with the commands above. Default-off byte
identity is carried by the gate train (fast tier green, emit goldens
included), not by this census.
