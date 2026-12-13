# SR-1260 — the SOFT tier, adjudicated

Answers the two questions `design/sch_gd_testing_kickoff_2026-08-28.md` §A left
open, and records two defects the eyeball found on the way that no lex could
have found. Every number below
was produced on `main` at `ecd529df`, ship frame (`golden.emit_fixed(fx, combo)`
at each fixture's recorded combo), with the command that produced it.

---

## The two questions

> **1. Which scorer is right about the SOFT tier?**
> **2. Is `wire_over_pin_text` at 0.06 mm² a defect?**

### Answer to 1 — the scorers do not disagree about a tier. They disagree about one obstacle.

The kickoff framed this as "`diagnose` is the eyeball-truth SUPERSET, yet it
scores ZERO soft where production scores 13". That framing is wrong in a way
that matters: **every opt-in detector `diagnose` turns on can only ADD
violations.** A superset cannot subtract 13. The subtraction has to come from
somewhere else, and it does — from `faithful_pin_text=True`, which is not a
detector at all but a change to what the obstacle pool contains.

`faithful_pin_text` bundles three behaviours. Attributing the delta term by
term on flasher_astable:

| scorer configuration | lex |
|---|---|
| production (`_GD_FLOOR`'s, bare defaults) | (0, 0, **13**, 4) |
| production + `faithful_pin_text=True` | (0, 0, **0**, 4) |
| production + `drop_hidden_pin_names=True` **only** | (0, 0, **0**, 4) |
| `diagnose` (8 opt-in detectors + faithful) | (0, 0, **0**, 4) |
| `diagnose` MINUS `faithful_pin_text` | (0, 0, **15**, 4) |

**One flag carries the whole delta**: `drop_hidden_pin_names`. The overhang trim
and the pin-number modelling contribute nothing here. And the last row is the
proof that the opt-ins really are a superset — with faithful off, `diagnose`
scores *higher* than production (+2 `pin_text_over_pin_text`), exactly as
documented.

So there is no adjudication to make between two scorers. There is a modelling
error in one of them, and `diagnose` happens to correct it as a side effect of a
flag whose docstring is about something else.

### Answer to 2 — it is a phantom where the symbol hides its pin names, and real where it does not.

`drop_hidden_pin_names` skips the PIN_TEXT keepout for symbols carrying
`(pin_names (hide yes))` — symbols for which **KiCad renders no pin-name glyph
at all**. All four carriers on flasher_astable do:

```
Connector_Generic:Conn_01x02   (pin_names … (hide yes))   → 'Pin_1', 'Pin_2'
Device:LED                     (pin_names … (hide yes))   → 'K', 'A'
Transistor_BJT:MMBT3904        (pin_names … (hide yes))   → 'B', 'E', 'C'
Device:R                       pin names are empty strings
```

Every one of the 13 SOFTs is `wire crosses pin_text '<one of those>'` at
0.0635 mm². The scorer is pricing a wire against text the sheet does not
contain.

**Rendered and looked at** (`kicad_mcp/renders/schematic/2026-08-29/1260-wire-over-pin-text/`,
600 dpi, marker at each reported location): **10 of 13 sit on plainly blank
canvas**, one clears the nearest drawn caption by 0.18 mm, and two land on a
drawn `MMBT3904` Value glyph. Not one of the 13 is the defect the scorer names —
the two with ink under them are wire-over-*caption*, a different kind, and are
discussed below.

The kickoff's dichotomy — "either it is real and the fix is to route stubs clear
of pin text, or it is a phantom and the threshold is wrong" — is a false one.
**It is neither a routing lane nor a threshold.** The discriminator is
per-symbol (does this library symbol draw its pin names?), not per-area, and the
answer is not uniform.

### Corpus scope

101 fixtures, ship frame, production vs production + `drop_hidden_pin_names`:

```
                production -> +drop_hidden_pin_names
  LETHAL             0     ->     0
  HARD               4     ->     4
  SOFT            1102     ->   430      (672 removed, 61.0 %)
  COSMETIC         616     ->   611

  SOFT composition   wire_over_pin_text    738 -> 274
                     label_over_pin_text   303 ->  95
                     critical_attach_far    60 ->  60
                     inter_net_label_ovl     1 ->   1

  fixtures whose whole SOFT tier is phantom          44
  fixtures with SOME phantom SOFT                    28
  fixtures with NO phantom SOFT                      29
  fixtures whose LETHAL/HARD slots move               0   ← on all 101
```

Two things follow.

* **61 % of the corpus SOFT tier is ink that is not on the sheet.** That is the
  "machine is 10× worse than a human on SOFT" gap, most of it.
* **369 pin-text SOFTs survive** (274 wire + 95 label). Those are on symbols
  whose names KiCad *does* draw. They are real and they are the lane. So the
  answer to "is `wire_over_pin_text` a defect" is *yes, but the corpus count is
  inflated 2.7×*, and no work should be planned against the inflated number.

Reproduce: `kicad_mcp/scripts/soft_tier_census_1260.py`.

---

## What the eyeball found that no scorer did

Two of flasher_astable's 13 markers landed on drawn ink, and a third came within
0.18 mm. None of the three is what the scorer named — all are wires over a
part's Reference/Value **caption**. Measured against the caption boxes, with
Q2's mirror-corrected by reflecting them across their anchor:

| caption | mirrored | modelled box (x) | drawn box (x) | wire × modelled | wire × drawn |
|---|---|---|---|---|---|
| Q1 `[Value] MMBT3904` | no | 169.53 … 178.47 | 169.53 … 178.47 | **0.1588 mm²** | 0.1588 mm² |
| Q2 `[Reference] Q2` | **yes** | 138.28 … 140.74 | 136.12 … 138.58 | — | — *(clears by 0.18 mm)* |
| Q2 `[Value] MMBT3904` | **yes** | 138.28 … 147.22 | 129.64 … 138.58 | — | **0.1697 mm²** |

Read the last row: a wire crosses that caption's ink, and the scorer registers
**nothing**, because it is defending a rectangle 8.6 mm to the right. Two
independent defects, one in each direction.

### Q1's caption — the crossing the scorer CAN see, and still cannot score

The collector wire runs straight through the drawn "MMBT3904" caption. The
scorer sees it: it is the ONE `WIRE_SEGMENT × FREE_TEXT` overlap in the pool,
0.1588 mm². It classifies **COSMETIC `sub_threshold_graze`**, because
`LABEL_OVER_ANNOTATION` needs 0.5 mm².

It can never reach 0.5 mm². A wire is modelled **0.1 mm** thick; a property
glyph box is **~1.7 mm** tall (`font_h*1.1` + 0.15 mm pad each side). A wire
crossing a caption at right angles tops out at **0.17 mm²** — a third of the
threshold. Corpus census: **230 wire × caption overlaps, 0 above threshold.**
Only a wire running *lengthwise underneath* a caption for ≥5 mm could trip it,
which is not the defect anyone sees.

**Area is the wrong instrument for a 1-D object over text.** The HARD branch is
unreachable for the crossing case. Pinned by
`test_a_wire_crossing_a_caption_can_never_be_scored_above_cosmetic`. Filed as
**SR-1289** — the sibling of SR-1235.

### Q2's captions — modelled a full text-width off the glyph, so the crossing is invisible

Overlaying the pool's modelled boxes on the render
(`renders/schematic/2026-08-29/1260-wire-over-pin-text/boxes_Q2_value.png`)
shows the teal FREE_TEXT rectangles sitting **entirely to the right of the
drawn glyphs**, over blank canvas, while the glyphs render leftward from the
anchor.

Q2 is `(mirror y)`. KiCad flips a mirrored symbol's field text reading
direction; the parser does not. `_text_justify` *has* a `mirror` return, but it
is set **only** from the property's own `(effects (justify … mirror))` token —
never from the parent symbol's `(mirror x|y)` flag. And:

```
$ grep -rl "(mirror " --include=*.kicad_sch tests/ solar_charger/
… 9 tracked files, 25 (mirror …) symbols, 0 (justify … mirror) tokens
```

**No file in the repo ever writes that token** — not the hand-authored golds,
not `solar_charger` (saved by KiCad itself). The mirror path is dead code, and
every visible property glyph on a mirrored symbol is boxed a full text-width
away from its ink.

Verified independently on a hand-authored file
(`renders/schematic/2026-08-29/1260-hand-mirror-control/ctrl_Q_mir_y.png`), so
this is not an emitter artefact — **it corrupts the hand-gold lex too.**

Census of the machine emit: 1542 placed symbols, 13 mirrored, **20 visible
property glyphs boxed on the wrong side, across 9 fixtures**
(`instrumentation_amp`, `bjt_current_mirror`, `diff_pair_mirror`,
`flasher_astable`, `level_shifter`, `opamp_difference`, `push_pull_output`,
`signal_bus_crossing`, `tl431_shunt_ref`).

Census of the **hand references** — the files the scorecard measures the machine
against — is worse: 1884 placed symbols, 23 mirrored, **30 misplaced glyphs
across 8 files**, `flasher_astable/hand_wired.kicad_sch` alone contributing 14.
Those `_HAND_GOLD` lex values were recorded against a model that puts a third of
their captions in the wrong place.

This is the same family as the SR-399 fix (which taught the parser to honour
`(mirror …)` for **pins**) and the EXP-E fix (right-justified/rotated property
text). Mirror was fixed for pins and left unfixed for property text.

Filed as **SR-1288**. Reproduce: `kicad_mcp/scripts/mirror_caption_census_1260.py`.

---

## Decision

1. **`drop_hidden_pin_names` should be the production default for
   `score_schematic`.** It is the one faithful behaviour SR-692 already sanctions
   for an emission-deciding gate, and the reason it gives is exactly this one:
   "a gate scoring against phantom pin text judges its own output against a
   sheet nobody receives." Measured safe on LETHAL/HARD across all 101 fixtures.

   It is **not** a drive-by. `scoring._serialized_lex` feeds the selector the
   whole lex tuple, SOFT included, so 672 phantoms are currently participating
   in candidate ranking on 72 fixtures. The flip moves selection, rewrites
   goldens, and needs the **full** train plus a `_GD_FLOOR` re-record. Filed as
   **SR-1290**. (`_HAND_GOLD` should be unchanged — the scorecard already scores
   hand references with `faithful_pin_text=True` — so any hand-gold movement
   there is a finding, not a rebaseline.)

2. **Slots 2–3 of `test_sch_gd_does_not_regress_toward_gold` must NOT be turned
   into a gate before that flip.** Ratcheting today would freeze 672 phantoms
   into the contract and make the flip look like a mass regression. This is the
   real reason SR-1261 is blocked on SR-1260, and it is a stronger block than the
   kickoff knew: not "settle the scorer question first" but "the numbers you
   would freeze are 61 % wrong."

3. **The residual 369 pin-text SOFTs are the honest lane** and the only ones any
   routing work should be planned against.

4. **Neither eyeball finding is in SR-1260's scope** — filed as **SR-1288**
   (mirrored-caption bbox) and **SR-1289** (wire×caption unreachable threshold).

## What this lane shipped

* `tests/test_boundary_score.py` — three tests pinning the adjudication:
  * `test_wire_over_pin_text_is_a_phantom_when_the_symbol_hides_pin_names`
  * `test_wire_over_pin_text_survives_when_the_pin_name_is_drawn`
  * `test_a_wire_crossing_a_caption_can_never_be_scored_above_cosmetic`
* `kicad_mcp/scripts/soft_tier_census_1260.py` — the 101-fixture census.
* `kicad_mcp/scripts/mirror_caption_census_1260.py` — the mirrored-caption census.
* Rendered evidence under `kicad_mcp/renders/schematic/2026-08-29/`.

## Method note

The kickoff was right that the first step was to render one fixture and LOOK —
but the payoff was not the one it predicted. Looking answered the stated
question in about a minute (10 markers on blank canvas), and then produced two
findings the lex could not have produced at all, because both are cases where
the scorer's model and the sheet's ink are in different places. A lex is a
statement about the model; only the render is a statement about the artifact.
