# SR-192 measurement — per-pin-side density table for dense ICs (2026-07-11)

**Status: measurement complete; NO lever built (per the mandate "no lever until
the table exists").** Branch `research/192-dense-ic-measurement` off
`origin/main @ 08e7c369`. Instrument:
`kicad_mcp/scripts/sch_gd_192_pin_side_density.py` (read-only w.r.t. product
code; reuses the production `diagnose()` detectors as ground truth and the
faithful `build_pool_from_sch(drop_hidden_pin_names=True,
model_pin_numbers=True)` pool, so obstacle uuids match the violation items).

Build flows match the existing instruments exactly:

- tuning fixtures — the legibility-floor flow (`cached_run_once(spec, golden
  combo)` + `serialize_to_file(..., hide_placeholder_pin_numbers=True)`, crib
  `verification/legibility_floor.py::legibility_counts`);
- held-out boards — the scorecard flow (`glue._run_once(spec)` +
  `verification.netlist.emit_bundle`, crib `scripts/pcb_to_spec.py`
  `validate_spec(entry="single")`).

Held-out pick (2 of 6): **sonde_u** and **interf_u** — the only two
*full-fidelity* boards (real pin names) that are affordable to build; `kit` is
the third but costs ~80 min on this base (S5 perf work from
`feat/sch-gd-heldout-corpus` is NOT on `origin/main`), excluded per the session
mandate. The placement-only boards (tigard/esp_prog/bq25622_planes) render no
real pin-name text, so under the production serializer they cannot exhibit
the SR-192 defect class post-SR-198 (esp_prog was measured anyway as a control —
it exposed a scorecard-flow gap instead, see the caveat in §1).

---

## 0. Headline findings (read this before the table)

1. **The kickoff's "honest floor = 215, ~69 % label_over_pin_text" is STALE.**
   The committed floor baseline
   (`tests/goldens/sch_gd_emit/legibility_floor_baseline.json`, re-ratcheted at
   S4/SR-198, commit `78ba0a35`) sums to **72** total with **5**
   `label_over_pin_text` (bq25622_charger 1 + bus_with_third_consumer 4).
   Fresh diagnose on the three tuning boards confirms: **0**
   `label_over_pin_text` on adp5052 / tps59124 / tps546c25. SR-198 removed the
   148-defect mass by *hiding the placeholder pin-number text*, not by making
   room — the geometric crowding is unchanged and now scores as cosmetic
   `structural_pin_label` (adp5052 12, tps59124 24, tps546c25 12) +
   `sub_threshold_graze` (20/37/23).

2. **The live `label_over_pin_text` mass sits on full-fidelity boards** (real
   pin names): sonde_u carries **21** (fully attributed per side below);
   interf_u — see table. It will RETURN to the tuning corpus the moment
   D1 named-pin IC-symbol synthesis (SR-200/S7) lands, at roughly the old
   148-count scale, because the placeholder columns are as crowded as ever.

3. **Root mechanism (geometry + render eyeball, sonde_u J2): a plain net label
   physically cannot extend outward on a LEFT pin side.** Plain labels are
   hardwired `justify=left` (`layer1_geometry/wire_label.py:191`; serializer
   emits no justify ⇒ KiCad default left), and KiCad collapses rot 180→0 for
   label text — direction comes from justify alone
   (`label_geometry.bboxes_for_label_rotations`, sandbox-verified table:
   justify=left ⇒ text extends +X at BOTH rot 0 and 180). Only **port labels**
   set justify (Scope D, `port_label.py:495`). Consequence, confirmed by
   render: every label anchored at a left-side pin tip draws **rightward,
   across the pin number/name and into the body** (sonde_u J2 crop: /TMS-PROG,
   /TDI-DIN, /TCK-CCLK, /TDO-DONE, /PWR_3,3-5V struck through pins 1–5;
   tps59124 U1's 24 left labels drawn across the connector body). This is also
   why `labels_inward ≈ labels` on every L side in the table while every R
   side has `labels_inward = 0` (justify-left happens to be outward there),
   and why the SR-107 R3 measurement saw `c0 == c180` (identical bboxes ⇒ the
   rotation choice is a no-op).

   Corollary: **the available room is unusable by the current emitter** — the
   defect count is insensitive to room (sonde_u J2.L has 19 mm of open canvas
   and still carries 5 of the 21; interf_u U1.L has 34 mm and carries 8).

4. **The live LoPT mass splits into exactly TWO mechanisms with distinct area
   signatures** (interf_u, 199 defects, zero unattributed):
   - **L-side / wrong-direction** (93 + sonde_u 16 + esp_prog 12): every
     label on an L side extends inward (`labels_inward == labels` on ALL
     26 L rows measured); overlap ≈ 4.2–7.0 mm² per defect (label text sits on
     the pin-name zone). Example: `/PC-RST` anchor (27.9, 31.8), bbox extends
     +X to 35.5 across pin `RESET`'s zone [28.1, 37.0].
   - **R-side / connection-pad reach-back** (106 + sonde_u ~3): labels on R
     sides extend OUTWARD (correct, `labels_inward == 0` on ALL R rows) yet
     still flag at a uniform **2.27 mm²** — the label bbox's
     `LABEL_CONNECTION_PAD_MM` zone reaches back past the tip-anchored wire
     end onto the pin-text bbox (which itself extends half-height past the
     tip). Example: `/PC-DB7` anchor (48.3, 31.8), bbox back-edge 45.7 vs pin
     `DB7` zone ending 48.1. This is the **SR-107 fix-2 family** (thresholded
     outward slide / pad-vs-pin-text handling), NOT a placement problem.

## 1. The per-pin-side density table

Columns: pins on side; net labels anchored to the side's pins (in parens: how
many extend *inward*, over the pin zone); power glyphs riding the side; pin
pitch / side span (mm); `room_placer` = outward distance from the pin column
to the nearest **placer-owned** occupancy (companion body / its ref-value
text / wire corridor) within the side band; `room_furn` = same for label-side
**furniture** (foreign labels, power glyphs, subsystem titles);
`lane_w` = max label text width on the side (the lane a direction-fixed label
column needs); `axis_dem/room` = summed label heights vs span+pitch along the
side; `lat_oc` = lane_w / room_placer; `LoPT n / mm²` = measured
`label_over_pin_text` count / summed overlap area attributed to the side by
the production diagnose() detectors. Sides with no pins are omitted; ICs
listed are ≥8 pins (mid-density ICs carry held-out mass; ">16-pin dense" rows
are adp5052 U1-49, tps59124 U1-25, tps546c25 U1-33, sonde_u J1-25).

| board | IC | side | pins | labels(inward) | glyphs | pitch | span | room_placer | blk_placer | room_furn | blk_furn | lane_w | axis_dem/room | lat_oc | ax_oc | LoPT n | LoPT mm² |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| adp5052 | U1 | L | 49 | 23(22) | 19 | 2.54 | 121.92 | 2.49 | wire corridor | 0.0 | subsystem title | 7.94 | 42.1/124.5 | 3.19 | 0.34 | 0 | 0.0 |
| tps59124 | U1 | L | 25 | 24(23) | 4 | 2.54 | 60.96 | 1.22 | wire corridor | 0.0 | power GND | 9.02 | 47.8/63.5 | 7.39 | 0.75 | 0 | 0.0 |
| tps546c25 | U1 | L | 33 | 11(8) | 11 | 2.54 | 81.28 | 0.0 | wire at column | 0.0 | power GND | 7.94 | 20.1/83.8 | ∞ | 0.24 | 0 | 0.0 |
| sonde_u | J1 | L | 13 | 6(6) | 0 | 2.54 | 30.48 | 0.0 | wire at column | 0.0 | subsystem title | 16.57 | 11.0/33.0 | ∞ | 0.33 | **6** | 27.15 |
| sonde_u | J1 | R | 12 | 0(0) | 3 | 2.54 | 27.94 | 32.97 | wire | 0.0 | subsystem title | 0 | 0/30.5 | 0 | 0 | 0 | 0.0 |
| sonde_u | J2 | L | 5 | 6(6) | 0 | 2.54 | 10.16 | 19.0 | wire | 40 | — | 14.41 | 11.0/12.7 | 0.76 | 0.86 | **5** | 21.78 |
| sonde_u | J2 | R | 4 | 0(0) | 3 | 2.54 | 7.62 | 2.49 | wire | 40 | — | 0 | 0/10.2 | 0 | 0 | 0 | 0.0 |
| sonde_u | U1 | L | 7 | 4(4) | 3 | 2.54 | 15.24 | 0.0 | wire at column | 40 | — | 14.41 | 7.3/17.8 | ∞ | 0.41 | **4** | 16.95 |
| sonde_u | U1 | R | 7 | 0(0) | 2 | 2.54 | 15.24 | 0.0 | wire at column | 40 | — | 0 | 0/17.8 | ∞ | 0 | 0 | 0.0 |
| sonde_u | U2 | L | 7 | 1(1) | 3 | 2.54 | 15.24 | 1.22 | wire | 0.0 | power GND | 14.41 | 1.8/17.8 | 11.82 | 0.1 | **1** | 4.36 |
| sonde_u | U2 | R | 7 | 0(0) | 6 | 2.54 | 15.24 | 2.49 | wire | 0.0 | no_connect | 0 | 0/17.8 | 0 | 0 | 0 | 0.0 |
| interf_u | BUS1 | L | 31 | 3(3) | 3 | 2.54 | 76.2 | 2.49 | wire corridor | 0.0 | no_connect | 10.1 | 5.5/78.7 | 4.05 | 0.07 | **3** | 19.76 |
| interf_u | BUS1 | R | 31 | 19(0) | 1 | 2.54 | 76.2 | 25.52 | pin_text G1 | 0.0 | no_connect | 10.1 | 34.8/78.7 | 0.4 | 0.44 | **20** | 45.48 |
| interf_u | JP1 | L | 8 | 4(4) | 4 | 2.54 | 17.78 | 40 | — | 40 | — | 9.02 | 7.3/20.3 | 0.23 | 0.36 | **4** | 21.87 |
| interf_u | JP1 | R | 8 | 2(0) | 3 | 2.54 | 17.78 | 0.0 | wire at column | 0.0 | power GND | 7.94 | 3.7/20.3 | ∞ | 0.18 | **2** | 4.55 |
| interf_u | P1 | L | 13 | 6(6) | 0 | 2.54 | 30.48 | 1.22 | wire | 0.0 | no_connect | 10.1 | 11.0/33.0 | 8.28 | 0.33 | **6** | 25.31 |
| interf_u | P1 | R | 13 | 6(0) | 7 | 2.54 | 30.48 | 2.49 | wire | 40 | — | 16.57 | 11.0/33.0 | 6.66 | 0.33 | **5** | 11.37 |
| interf_u | RR1 | L | 5 | 2(2) | 1 | 2.54 | 10.16 | 1.22 | wire | 40 | — | 7.94 | 3.7/12.7 | 6.51 | 0.29 | **2** | 8.71 |
| interf_u | RR1 | R | 5 | 4(0) | 0 | 2.54 | 10.16 | 35.56 | pin_text | 0.0 | no_connect | 9.02 | 7.3/12.7 | 0.25 | 0.58 | **4** | 9.10 |
| interf_u | U1 | L | 10 | 8(8) | 1 | 2.54 | 22.86 | 34.24 | wire | 40 | — | 10.1 | 14.6/25.4 | 0.29 | 0.58 | **8** | 41.54 |
| interf_u | U1 | R | 10 | 9(0) | 1 | 2.54 | 22.86 | 40 | — | 40 | — | 10.1 | 16.5/25.4 | 0.25 | 0.65 | **9** | 20.47 |
| interf_u | U2 | L | 10 | 8(8) | 1 | 2.54 | 22.86 | 15.19 | wire | 40 | — | 10.1 | 14.6/25.4 | 0.66 | 0.58 | **8** | 41.13 |
| interf_u | U2 | R | 10 | 8(0) | 1 | 2.54 | 22.86 | 1.22 | wire | 40 | — | 10.1 | 14.6/25.4 | 8.28 | 0.58 | **8** | 18.19 |
| interf_u | U3 | L | 10 | 9(9) | 1 | 2.54 | 22.86 | 25.52 | pin_text BA10 | 40 | — | 10.1 | 16.5/25.4 | 0.4 | 0.65 | **8** | 42.96 |
| interf_u | U3 | R | 10 | 4(0) | 1 | 2.54 | 22.86 | 1.22 | wire | 0.0 | no_connect | 14.41 | 7.3/25.4 | 11.82 | 0.29 | **4** | 9.10 |
| interf_u | U5 | L | 16 | 15(15) | 1 | 2.54 | 38.1 | 19.07 | ref-text R5 | 0.0 | no_connect | 7.94 | 27.4/40.6 | 0.42 | 0.68 | **14** | 58.28 |
| interf_u | U5 | R | 16 | 15(0) | 1 | 2.54 | 38.1 | 26.62 | wire | 40 | — | 15.49 | 27.4/40.6 | 0.58 | 0.68 | **15** | 34.11 |
| interf_u | U8 | L | 12 | 4(4) | 3 | 2.54 | 27.94 | 1.22 | wire | 0.0 | no_connect | 14.41 | 7.3/30.5 | 11.82 | 0.24 | **4** | 24.72 |
| interf_u | U8 | R | 12 | 7(0) | 2 | 2.54 | 27.94 | 2.49 | wire | 40 | — | 10.1 | 12.8/30.5 | 4.05 | 0.42 | **8** | 16.51 |
| interf_u | U9 | L | 60 | 37(37) | 10 | 2.54 | 149.86 | 0.0 | wire at column | 0.0 | no_connect | 11.18 | 67.7/152.4 | ∞ | 0.44 | **36** | 158.14 |
| interf_u | U9 | R | 60 | 32(0) | 12 | 2.54 | 149.86 | 1.22 | wire | 0.0 | power VCC | 23.05 | 58.5/152.4 | 18.89 | 0.38 | **31** | 70.13 |
| esp_prog | U1 | L | 20 | 12(12) | 6 | 2.54 | 48.26 | 0.28 | ref-text C3 | 0.0 | no_connect | 17.65 | 22.0/50.8 | 63.27 | 0.43 | **12** | 24.94 |

(sonde_u P1, a 6-pin header below the 8-pin table cut, carries the remaining
5 LoPT: L 2 + R 3 — see `label_over_pin_text_by_ref` in the sidecar JSON.
All boards reconcile with ZERO unattributed LoPT: sonde_u 21 = 16 in-table +
5 on P1; interf_u 199 = 93 on L sides + 106 on R sides, all in-table;
esp_prog 12 all on U1.L.)

Per-board reconciliation (diagnose totals; LoPT = label_over_pin_text):

| board | diag lex | LoPT total | LoPT by ref.side | crowding-cosmetics (structural_pin_label / sub_threshold_graze) | build s |
|---|---|---|---|---|---|
| adp5052 | [0,7,12,33] | **0** | — | 12 / 20 | 77 |
| tps59124 | [0,4,8,62] | **0** | — | 24 / 37 | 33 |
| tps546c25 | [7,10,9,37] | **0** | — | 12 / 23 | 32 |
| sonde_u | [16,10,32,63] | **21** | J1.L 6, J2.L 5, P1 5 (L2+R3), U1.L 4, U2.L 1 | 30 / 31 | 33–38 |
| interf_u | [3,16,218,161] | **199** | U9 67 (L36/R31), BUS1 23 (L3/R20), U5 29, U1 17, U2 16, U3 12, U8 12, P1 11, JP1 6, RR1 6 | 101 / 58 | **2263** (box load ~100; S5 perf work not on this base) |
| esp_prog | [0,7,38,48] | **12** | U1.L 12 | 36 / 11 | 43 (control board; see caveat) |

**esp_prog caveat (scorecard-flow artifact):** the held-out scorecard flow
(`verification/netlist.py::emit_bundle`) does NOT pass
`hide_placeholder_pin_numbers=True`, while every production emit path does
(`glue.py:2967/3110`, `sch_writer.py:1835`, `golden.SERIALIZE_KW`). esp_prog's
12 LoPT (labels over placeholder pin numbers) would be 0 under the production
serializer — and the same holds for part of the pre-SR-198 scorecard counts on
placement-only boards. Worth aligning `emit_bundle` with the production
serializer args in a follow-up so the held-out scorecard measures what ships.

Floor reconciliation: committed baseline
(`legibility_floor_baseline.json` @ `78ba0a35`) = **72 total / 5 LoPT**
(top carriers: tps546c25 10, adp5052 10, tps7h4012 6, tps65263 6, tps59124 6 —
all `wire_through_own_power_body` (40 = 56 %) + `divider_as_floaters` (12),
NOT LoPT). Fresh measurement agrees: LoPT no longer dominates the *scored*
floor; it dominates the *held-out/full-fidelity* surface and the *latent*
(post-D1) tuning surface. The scorecard's 2026-07-08 sonde_u figure (42) was
pre-SR-198; today's build measures 21.

## 2. Classification per defect-carrying side

Classes: **(a)** fixable by GUTTER (room exists but companions/wires occupy the
lane); **(b)** fixable only by OUTWARD LANE (no lateral room at pin pitch —
labels must move outboard); **(c)** other.

The measurement forces a class the issue didn't anticipate:

> **(c0) direction-capability gap** — the label's text extends INWARD over the
> pin zone regardless of available room, because plain labels cannot justify
> outward on L (or T) sides. No amount of reserved room helps until this is
> fixed; conversely several sides clear with NO room work at all once it is.

Live defect sides (LoPT > 0 today):

| side | LoPT | class | evidence |
|---|---|---|---|
| sonde_u J2.L, interf_u JP1.L / U1.L / U2.L / U3.L / U5.L | 5+4+8+8+8+14 = **47** | **(c0) alone** | all labels inward; room_placer (15.2–40 mm) ALREADY exceeds lane_w (7.9–14.4 mm) — a direction flip clears them with zero placement change (render-verified on sonde_u J2) |
| sonde_u J1.L / U1.L / U2.L, interf_u BUS1.L / P1.L / RR1.L / U8.L / U9.L, esp_prog U1.L | 6+4+1+3+6+2+4+36+12 = **74** | **(c0) then (a)** | all labels inward AND room_placer 0–2.5 mm < lane_w 7.9–17.7 mm; blockers are wire corridors (measured at 1.2–6.3 mm on adp5052/sonde_u/interf_u) or a companion ref-text — placer/router-owned, reroutable ⇒ gutter |
| ALL R sides with labels (interf_u BUS1.R … U9.R, sonde_u P1.R) | **~109** | **(c) SR-107-fix-2 class** | labels extend OUTWARD (inward = 0 everywhere); uniform 2.27 mm² pad reach-back onto the own-pin text zone; insensitive to room (fires at room 0 AND room 40) — label-geometry fix (thresholded outward anchor slide with stub, or pad-vs-pin-text scoring calibration), not placement |

Latent sides (LoPT = 0 today ONLY because SR-198 hides the placeholder pin text;
these re-arm at the old ~148-count scale when D1 named-pin symbols land):

| side | labels(inward)+glyphs | class | evidence |
|---|---|---|---|
| adp5052 U1.L (49-pin) | 23(22)+19 | **(c0) then (a)**, with a critical-attach caveat | room_placer 2.49 mm = vertical wire corridors at 2.5–6.3 mm (measured), decoupler row beyond; lane_w 7.9 mm. Wires are free to reroute (gutter); the decap row is NOT (critical_attach wants it close) → where decaps own the lane, jump the label column PAST them (outward lane) or interleave |
| tps59124 U1.L (25-pin) | 24(23)+4 | **(c0) then (a)** | room_placer 1.22 mm (wire), lane_w 9.0 mm; render shows all 24 labels drawn across the body today |
| tps546c25 U1.L (33-pin) | 11(8)+11 | **(c0) then (a)** | room_placer 0 (wire at column), lane_w 7.9 mm; 11 GND/rail glyphs also ride the column (furniture room 0) |

**Class (b) — outward lane as the ONLY fix — is EMPTY in this corpus.** Axis
overcommit (summed label heights vs span+pitch) never exceeds 1.0 on any of
the 33 measured sides: max 0.86 (sonde_u J2.L), 0.75 (tps59124 U1.L), 0.68
(interf_u U5), 0.44 (U9, 120-pin). At 2.54 mm pitch a 1.27 mm label fits every
row — even the 120-pin U9 has axis room ×2. The outward lane is still
*useful* as the escape hatch where the gutter would fight `critical_attach`
(adp5052's decap wall), but nothing measured REQUIRES labels to leave the
pin rows.

## 3. Recommendation

**Order of operations — direction first, gutter second, lane only as the
decap escape hatch:**

1. **S0 (precondition, new): per-side justify for plain net labels.** Mirror
   the port-label Scope-D mechanism (`port_label.py:495`) into the plain
   wire-label path: an L-side pin's label gets `justify=right` (text extends
   −X, outward), T-side gets the vertical equivalent. `wire_label.py:191`'s
   hardwired `justify="left"` and the emitted `(effects (justify left))` both
   change; `bboxes_for_label_rotations` already models justify correctly, so
   the refine passes see the truth as soon as the emitter tells it. NOT
   byte-safe (touches every board with L-side labels; R-side labels already
   extend outward and are untouched); pays the
   golden re-baseline + full train, which the SR-107/SR-112 session is ALREADY
   budgeting — ride the same re-baseline. **Expected: −47 LoPT held-out with
   NO placement change at all** (the (c0)-alone rows: sonde_u J2.L 5 +
   interf_u JP1/U1/U2/U3/U5.L 42), and it un-strikes the tps59124/adp5052
   body piles (cosmetic today, real post-D1).
2. **S1: label-lane gutter in the placer/router** for labeled pin sides:
   reserve `max(label width on side) + LABEL_CONNECTION_PAD + margin`
   laterally outward of the pin column; route escape corridors OUTSIDE it
   (every measured 0–2.5 mm blocker is a wire corridor or a companion
   ref-text — placer/router-owned), keep companion bodies out. Sizing from
   the table: 8–11 mm typical, 17–23 mm for long-net-name sides (esp_prog
   U1.L 17.7, interf_u U9.R 23.1). **Expected after S0: the remaining −74
   direction-class LoPT** (rows where room < lane_w), incl. U9.L's 36 — the
   single biggest side measured.
3. **S3 (label-geometry, pairs with SR-107 fix 2): the R-side pad reach-back
   class (~109)** — thresholded outward anchor slide (label anchor one grid
   out on a stub when its pad overlaps the own-pin text zone), or exempt
   sub-graze pad-vs-own-pin-text contact if the render eyeball says nothing
   is visibly wrong (the uniform 2.27 mm² is modeled pad + pin-text
   half-height overhang, not glyph ink — decide with the annotate-defects
   overlay on interf_u before choosing slide vs calibration).
4. **S2 outward lane: build ONLY if S1's gutter collides with
   `critical_attach`** (adp5052-class decap walls: 19 glyphs + decap row in
   the lane). No measured side needs it on pitch grounds (class (b) is
   empty); it is the escape hatch, not the lever.

**Where the movement shows:** the committed honest floor barely moves (its
LoPT is 5 — the kickoff's 148/69 % was pre-SR-198). Measure S0/S1/S3 against
(i) the held-out surface: **232 LoPT measured today** (interf_u 199 +
sonde_u 21 + esp_prog 12) → S0 −47, S0+S1 −121 cumulative, S3 −~109;
residual ≈ single digits; and (ii) the tuning-corpus **cosmetic proxy**
(`structural_pin_label` 12/24/12 + `sub_threshold_graze` 20/37/23) — the
same geometry the floor re-prices the moment D1 (SR-200) lands. Landing S0+S1
BEFORE D1 is the cheap ordering: it prevents a ~150-count LoPT regression
from re-entering the tuning floor instead of paying it down afterwards.
Also fix the `emit_bundle` serializer-args mismatch (esp_prog caveat, §1)
so the held-out scorecard measures the production emit.

## 4. Reproduction + evidence

From `kicad_mcp/` with the venv python:

    python scripts/sch_gd_192_pin_side_density.py --out /tmp/192_meas \
        adp5052 tps59124 tps546c25 --held-out sonde_u interf_u esp_prog

Per-board sidecars (`<board>.density.json`) carry the full per-side records,
`label_over_pin_text_by_ref` (attribution for parts below the 8-pin table
cut), and the emitted `.kicad_sch`. `--reuse` re-measures saved emits without
rebuilding (interf_u's build cost ~38 min under box load ~100 on this base).

Eyeball evidence (render-and-look, per CLAUDE.md step 3):
`kicad_mcp/renders/schematic/2026-07-11/issue192-density-eyeball/` —
`sonde_u_J2_wrongway_labels.png` (labels struck through pins 1–5 + body),
`tps59124_U1_column.png` (24 labels across the connector body),
`adp5052_U1_column.png` (labels into the body; decap wall + GND glyphs
occupying the 2.5–8 mm lane). Uncommitted (renders stay out of git); regenerate
via the script + `render_schematic`.

Skips/failures: none — all 6 boards built and measured. `kit` (160 parts,
full fidelity) deliberately not attempted: ~80 min+ on this base per the
session budget; it is the right FIRST board to re-measure once the S5 perf
branch reaches main.

