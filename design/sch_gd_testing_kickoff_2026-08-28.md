# sch_gd testing — kickoff, 2026-08-28

> ⚠️ **SUPERSEDED (2026-09-05).** §A, §B, §C and both §D findings are merged.
> Read `design/sch_gd_testing_kickoff_2026-09-05.md` instead — it carries what
> this arc measured, the two framings it REFUTED (the "two scorers disagree"
> premise was arithmetically impossible; §B's nightly-lane cost estimate was off
> by 10×), and the lanes that replace these. This file is kept for the trail.

Written after SR-1237 (draw surface v2) and SR-1251 (`cross_coupled_pair`) closed
the flasher lane. Everything below is **measured on this tree**, with the
command that produced it, so the next session can re-run rather than re-argue.

Predecessors: `design/sch_gd_693_draw_surface_and_ruler_2026-08-25.md` (the
draw surface), the SR-1006 aesthetics lanes, `PHASES.md` for phase status.

---

## 1. What is CLOSED — do not re-open these

**Lethal/HARD against the hand golds is at parity or better on every scored
fixture.** 16 corpus fixtures carry a hand-drawn reference; the machine's
production emit is now never worse than the human's on the two tiers that
matter, and beats it on 9 of 16:

```
.venv/bin/python -m pytest tests/test_sch_gd_scorecard.py -q -k does_not_regress
```

| | fixtures |
|---|---|
| machine lethal/HARD **better** than gold | 9 (crystal_load_caps, crystal_rotated, dual_ic_star_ground, mcu_quad_decoupling, regulator_with_fb_and_indicator, diff_pair_mirror, flasher_astable, indicator_not_anchored, same_net_doubled_wire) |
| **parity** at (0,0) | 7 |
| machine **worse** | **0** |

**The corpus-wide lethal/HARD floor is zero** except three NAMED work items
(`tests/test_sch_gd_corpus_lethal_floor.py`): `tps65263`, `lt8640` (SR-1031),
`tps546c25` — each with the measurement of what it ships and why no lever
clears it. Those three are the whole residue, and all three are switching
regulators (SR-400's family).

So: **"close the gap to the hand golds" is a finished framing.** The golds are
no longer the target on lethal/HARD. What replaces it is §2.

---

## 2. The weaknesses, ranked by what closing them buys

### A. The whole SOFT tier is ONE defect kind, and the two scorers disagree about it

The ratchet reports SOFT/COSMETIC but never fails on them, so nothing has ever
driven them down. The gap looks enormous — machine 4–16 SOFT per fixture vs
gold 0–1 — but the composition says it is one kind:

| fixture | production scorer | `diagnose` | production SOFT composition |
|---|---|---|---|
| flasher_astable | (0,0,**13**,4) | (0,0,**0**,4) | 13 × `wire_over_pin_text` @ 0.06 mm² |
| four_sided_chip | (0,0,**10**,3) | (0,0,**0**,3) | 10 × `wire_over_pin_text` @ 0.06 mm² |
| opamp_inverter | (0,0,**6**,4) | (0,0,**0**,2) | 4 × `wire_over_pin_text` @ 0.06 mm², 2 × `label_over_pin_text` @ 3.0–3.6 mm² |

Two separate findings in that table:

1. **`score_schematic` and `diagnose` disagree on the SOFT tier by the whole
   tier.** `diagnose` is supposed to be the eyeball-truth superset (it opts
   into more detectors), yet it scores ZERO soft where production scores 13.
   Until that is adjudicated, every SOFT number in the repo means two
   different things depending on which scorer produced it — including
   `_GD_FLOOR` (production) vs the `draw_ab` card (`diagnose`).
2. **`wire_over_pin_text` at 0.06 mm² is the entire machine-vs-gold SOFT gap.**
   That is a wire hairline-crossing the pin NAME text KiCad renders inside a
   symbol body. Either it is a real defect the hand sheets avoid by
   construction (then it is one well-defined lane: route stubs clear of pin
   text), or it is a phantom at that area (then the threshold is wrong and the
   SOFT ratchet can finally be turned ON). `label_over_pin_text` at 3.6 mm² in
   the same tier is unambiguously real and is a different fix.

Filed as **SR-1260**. ✅ **ANSWERED 2026-08-29** —
`design/sch_gd_1260_soft_tier_adjudication_2026-08-29.md`. Both premises above
were wrong, and the answer changes what §B may do:

1. The scorers do **not** disagree about a tier. Every opt-in detector
   `diagnose` turns on can only ADD violations — a superset cannot subtract 13.
   The entire delta is one flag, `drop_hidden_pin_names`, which
   `faithful_pin_text` enables as a side effect (`production +
   drop_hidden_pin_names` alone == full diagnose == (0,0,0,4) on flasher).
2. `wire_over_pin_text` @ 0.06 mm² is a **phantom exactly where the library
   symbol sets `(pin_names (hide yes))`** — `Device:R`, `Device:LED`,
   `Transistor_BJT:*`, `Connector_Generic:*` render no pin-name glyph at all.
   Rendered at 600 dpi: **10 of flasher's 13 markers sit on blank canvas**.
   The discriminator is per-SYMBOL, not per-area, so it is neither a routing
   lane nor a threshold. Corpus-wide: **672 of 1102 SOFT (61 %) are phantom,
   and LETHAL/HARD move on 0 of 101 fixtures.** The **369 that survive** are
   real and are the honest lane.

The flip is filed as **SR-1290** (full train + `_GD_FLOOR` re-record: the
selector consults the whole lex tuple, so 672 phantoms are ranking candidates
today). Looking also found two defects no lex could have found — **SR-1288**
(property text on a `(mirror …)` symbol is boxed a full text-width off its
glyph, in the hand golds too) and **SR-1289** (a wire crossing a caption can
never score above COSMETIC — 0.5 mm² is unreachable for a 0.1 mm wire).

### B. The aesthetic ratchet covers 16 of 101 fixtures

`golden.list_fixtures()` returns **101**; `_HAND_GOLD` has **16**. The other 85
are gated only by "lethal/HARD == 0" (the corpus floor). Nothing stops a
fixture outside the 16 from drifting from (0,0,5,3) to (0,0,40,60) — the
regression would be invisible.

The cheap fix is not more hand golds (those cost a human). It is to **freeze
each of the 101 fixtures' current SOFT/COSMETIC as its own floor**, the way
`_GD_FLOOR` does for the 16, and ratchet down. That turns the 85 from
unmeasured into non-regressing, which is most of the value.

Cost check before committing: three fixtures cost 25–51 min per test (SR-940), so
a 101-fixture soft floor needs the emit cache and probably a nightly lane
rather than the fast train. Filed as **SR-1261**.

🛑 **The block is stronger than this section knew.** SR-1260 is answered, but
SR-1261 is now blocked on **SR-1290**, not on SR-1260: 61 % of the SOFT numbers you
would freeze are a keepout for text KiCad never draws. Freezing them writes 672
phantoms into the contract and makes the SR-1290 flip read as a mass regression.
Land SR-1290 first, then freeze.

### C. `test_legibility_floor_ratchet[tps59124]` reds every gate train (SR-1252) — ✅ CLOSED `ea32d5c7`

Pre-existing on `main`, reproduced in a clean checkout, undeclared in
`ci_deselect.py`. It says the baseline needs ratcheting DOWN — a *good* result
nobody recorded. Every `fast`/`full` train's floor group has been red because
of it for at least two days. **Fix this first**: a red that is always there
teaches the next session to ignore the floor group.

### D. Scorer blind spots of the "proxy vs artifact" class

Two landed this week and a third is open, all the same shape — the metric
prices something other than what ships:

* `wire_through_own_body` counted a wire that CONNECTS at its own pin, because
  `Device:LED`'s body box reaches 0.76 mm past the cathode pad (fixed in
  SR-1251, with a discriminator test);
* SR-1235 — no kind prices a part's OWN caption crossing its OWN body;
* SR-126 — `lex_vector` (production combo) misses a `wire_through_own_power_body`
  HARD that `corpus_render` sees;
* **SR-1288** (2026-08-29) — property text on a `(mirror x|y)` symbol is modelled
  a full text-width off its own glyph, because `_text_justify` learns about the
  flip only from a `justify … mirror` token that **no file in the repo writes**.
  20 misplaced glyphs in the machine emit, **30 in the hand references** — so
  `_HAND_GOLD` was recorded through it too;
* **SR-1289** (2026-08-29) — a wire crossing a part's caption can never score
  above COSMETIC: `WIRE_SEGMENT × FREE_TEXT` needs 0.5 mm², a 0.1 mm wire over a
  1.7 mm glyph box tops out at 0.17 mm². 230 corpus overlaps, 0 above threshold.
  Area is the wrong instrument for a 1-D object over text.

Both of the last two came from LOOKING, not from a lex — they are cases where
the model and the ink are in **different places**, which no lex can report.

**The lane is an audit, not a fix:** for each `ViolationKind`, name the frame it
measures (selector score-frame / ship frame / diagnose) and whether a defect
visible in the shipped PNG can hide from it. That audit is also the honest way
to answer §A.1.

### E. The three named lethal carriers are one family

`tps65263`, `lt8640`, `tps546c25` — all switching regulators, all documented as
"no candidate combo clears it". SR-400 tracks the family; SR-1031 is lt8640's. Each
entry's deletion is its own definition of done, and each names the missing
mechanism (a de-rake rung for a HARD body-edge rake; a glyph decrowd that does
not need pin adjacency; a VIN rail with per-cap stubs). These are the last
lethal/HARD residue in the whole corpus.

### F. Motifs place, but only the ones that exist

SR-1251 proved the shape works: a recognizer that PLACES a group beat the human's
own drawing on its carrier. SR-687 ("invert Layer 2 — motifs should PLACE, not
correct an already-solved layout") is the general form of that result, and
SR-384/SR-400/SR-396 are the family trackers. The SR-1251 experience adds two concrete
lessons for the next motif:

* build the figure as a PURE function of a candidate anchor and SEARCH the
  anchor — the downstream declash only separates coincident pin tips, so an
  unowned part sitting in your figure silently costs you a net (measured: J1's
  GND pin on the flasher's base node → the SR-271 fuse gate gave B2 back to
  labels);
* the claim rule is decided BEFORE emitting: if a node carries a pin the figure
  does not wire, decline the whole pair rather than claim a net you half-draw.

---

## 3. The retest loop

Nothing here is trustworthy without re-measuring. Per change:

```bash
cd kicad_mcp
# 1. the fixture you touched, both frames
.venv/bin/python -m pytest tests/test_sch_gd_scorecard.py -q -k <fixture>
# 2. does anything else move? (byte-identity over 103 golden cases)
.venv/bin/python -m pytest tests/test_golden_harness.py tests/test_sch_gd_corpus_lethal_floor.py -q
# 3. LOOK at it — the aesthetic gates cannot see what the lex does not price
#    (render + .claude/skills/annotate-defects overlay)
# 4. the canonical train before committing
scripts/sch_gd_gate_train.sh fast          # ~25 min main / ~16 min floor on this box
../.github/lint_ratchet.py --vs-base origin/main
```

For a `draw`-surface or motif change, the A/B card is the accept gate:
`scripts/draw_ab.py <spec.json> [--draw sidecar.json]` — REFUSED / WORSE /
IMPROVED / NEUTRAL, with ERC + netlist as a hard gate above the lex.

**Known trap:** a pose over a fired recognizer DECLINES by design (SR-1205). After
SR-1251 both flasher sidecars decline and their cards read NEUTRAL — that is the
system working, not a regression. Check `net_render` before concluding a pose
did nothing.

---

## 4. Suggested order

1. ~~**SR-1252** — clear the standing floor red.~~ ✅ merged `ea32d5c7`.
2. ~~**§A / SR-1260** — adjudicate `wire_over_pin_text` / the two-scorer
   divergence.~~ ✅ answered 2026-08-29; it was a modelling error, not a
   disagreement. See §A.
3. **SR-1290** — make `drop_hidden_pin_names` the production default (full train +
   `_GD_FLOOR` re-record). This is now the gating item: §B cannot start until it
   lands.
4. **§B / SR-1261** — freeze a soft/cosmetic floor for all 101 fixtures (nightly
   lane), **after** SR-1290.
5. **SR-1288** — the mirrored-caption bbox. Cheap to state, needs a full train
   because it moves the hand golds; do it before any caption work.
6. **§E** — one of the three switching-regulator carriers, ideally lt8640
   (SR-1031, the best-documented).
7. **§D** — the ViolationKind frame audit. SR-1288/SR-1289 are two of its answers
   already; the method that produced both was overlaying the modelled obstacle
   boxes on the render and looking for boxes that miss their ink.

Lanes owned elsewhere / do not pick up blind: SR-1006 (aesthetics tracking),
SR-400/SR-384 (motif families), SR-815 (ci_deselect ledger), SR-1084/SR-1148/SR-999/SR-1001
(undeclared reds already filed).
