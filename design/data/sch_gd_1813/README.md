# SR-1813 — pricing the two ANNOTATION rules by drawn ink

SR-1802 measured, with a `kicad-cli sch export svg` oracle, that the scorer's
tiering of annotation overlaps was **inverted**: the readable strike-throughs
went HARD while the genuinely unreadable mash-ups sat at SOFT or cosmetic. This
lane fixes the two rules on the unreadable side. Both are behind
`detect_ink_overlaps`.

**No re-measurement.** Every oracle number below is SR-1802's, reused from
`design/data/sch_gd_1802/` (`nearmiss_body_x_caption.csv`,
`soft_annotation_over_annotation.csv`, `COLUMNS.txt`). What is new here is the
*scorer-side* ruler and its calibration against those numbers.

Base: `origin/main` @ `70ff10d6`. Method: RE-SCORE, never re-emit — the 101
routine goldens were emitted once at their recorded combos and scored by both
trees. (`main`'s five sch_gd commits since `46c5d3dc` move no corpus emit:
99/99 byte-identical, checked.)

## Rule 1 — `annotation_over_foreign_body` on the caption's GLYPH BAND

The caption's registered `bbox` is a padded keepout; `label_geometry.glyph_ink_bbox`
is the band the glyphs ink. Priced on the band against the body's footprint
(`body_caption_band_ruler.txt`):

| fixture | pair | bbox mm² | **band mm²** | SR-1802 svg ink mm² | reads |
|---|---|---|---|---|---|
| crystal_lse_32k | `[Reference] Cl1` × `Device:C` | 0.4458 | **0.0387** | 0.10154 | **unreadable** |
| crystal_damping_r | `[Reference] Cl1` × `Device:C` | 0.4458 | **0.0387** | 0.10154 | **unreadable** |
| diff_pair_mirror | `[Reference] R2` × `Device:R` | 0.2176 | **0.0000** | 0.02402 | fine |
| tps61235 | `[Value] 2.2uH` × `Device:R` | 0.0608 | **0.0000** | 0.00530 | fine |
| max38641 | `[Value] 2.2uH` × `Device:R` | 0.0304 | **0.0000** | 0.00246 | fine |

The band ruler reproduces the oracle's verdicts exactly; the bbox ruler inverts
two of them (diff_pair_mirror is its *second worst* and is perfectly legible —
the body grazes the caption's descender band, 0.176 mm clear of any glyph).

**Threshold `0.1524² = 0.02323 mm²`** — the ink one 0.1524 mm stroke makes
where another crosses it, the quantum SR-1802's own positive control measured (a
wire through "HELLO" = 0.06818 mm² ≈ 3 crossings). It is **not** fitted to the
corpus: the corpus offers one non-zero datum against three exact zeros, so any
cut in `(0, 0.0387]` gives the same five verdicts and the data cannot pin it.
The stroke font can, so it does.

Deliberately on the strict side, because the measure **under-reads**: the pool's
body bbox clips the body's graphics at their centreline, so a `Device:C` plate
inks 0.254 mm *outside* the box it is measured against (the per-element-pen
correction in SR-1802's `COLUMNS.txt` — honouring only the group style read these
3.3× thin). The crystal band penetrates just 0.0282 mm yet the real shared ink
is 0.10154 mm². A strict threshold therefore misses defects rather than
inventing them — the only acceptable direction for a kind sitting in
`legibility_floor.LEGIBILITY_KINDS` ratcheted at zero.

A caption with **no measured band** — a plain `(text …)`, a `text_box`, which
`label_geometry` explicitly declines to claim — keeps its keepout box and the
historical 0.5 mm² threshold. The low threshold is earned by the tighter
measurement, never applied without it.

## Rule 2 — `annotation_over_annotation` split by severity

SR-1802 moved this rule off the raw bbox onto the `text_box` frame ink, which
killed 5 phantoms. The frame is still a keepout for a symbol field, so the
surviving 9 were priced 1.04–4.17 mm² against **0.021–0.429 mm² of real ink** —
a 20× severity range inside one kind name, and `legibility_floor.KIND_TIER` maps
a kind to a tier *statically*. That is the SR-1870 shape, and SR-1870's answer is to
**split the kind**, not to bless the rise.

Priced on both sides' glyph bands (`stack_band_ruler.txt`), the 22
bbox-overlapping caption pairs separate with no straddlers:

| band mm² | n | SR-1802 svg ink mm² | what the reader sees |
|---|---|---|---|
| 1.456–2.236 | 4 | 0.214–0.429 | two captions merged into one token |
| 0.075–0.239 | 5 | 0.021–0.103 | two captions overlapping at an edge |
| 0.000 | 13 | 0.000 (5 measured) | padding only — no glyph contact |

The band's ordering agrees with the oracle's on the severe half exactly: its top
four *are* the four highest inks. So the HARD line sits in the 6× gap between
0.239 and 1.456, and `DEFAULT_COSMETIC_AREA_THRESHOLD_MM2` (0.5 mm², ~half a
character cell of 1.27 mm text) already lies inside it — **no new number**. The
SOFT floor below it is rule 1's stroke-crossing quantum, which keeps the 5 edge
overlaps (all with real measured ink) SOFT and drops one 0.006 mm² sliver.

Net on the 101 goldens, eyeball lens: **9 SOFT → 4 HARD + 5 SOFT, cosmetic
count unchanged.**

The new kind `annotation_stack_illegible` is mapped `hard` in `KIND_TIER` and is
in **neither** `LEGIBILITY_KINDS` nor `RESCUE_KINDS` — see the comment there for
both reasons (a nonzero population on an enrolled fixture, and
`registry_rescue._final_frame_legibility` being emission-deciding).

## Census — 101 routine goldens, three lenses (`census_1813.csv`)

| lens | `detect_ink_overlaps` | before | after | Δ | fixtures whose verdict list moved |
|---|---|---|---|---|---|
| selector (`scoring.selection_lens_kwargs`) | OFF | (0, 1, 424, 589) | (0, 1, 424, 589) | — | **0 / 101** |
| default (`score_schematic(p, spec=spec)` — `shipped_lex`'s ruler) | ON | (6, 44, 477, 513) | (6, **46**, 477, **511**) | +2 HARD, −2 cosmetic | 5 (2 by lex) |
| eyeball (`corpus_render.diagnose` — the FLOOR's lens) | ON | (6, 49, 235, 540) | (6, **55**, **231**, **538**) | +6 HARD, −4 SOFT, −2 cosmetic | 12 (4 by lex) |

The 3 default-lens fixtures that move without a lex change (diff_pair_mirror,
max38641, tps61235) are the demoted grazes recording the band area they were
priced on instead of the bbox area, as `_body_x_label` and the SR-1802 stack rule
already do.

### Emission cannot move — `emission_frame_identity.txt`

Every path that can change the shipped sheet pins `ink_overlaps=False`
(`registry_rescue._final_frame_legibility`, `registry_frames`, `glue_divider`,
`glue_occupancy`, `ship_guard`), and the selector lens has the ink ruler OFF
(`scoring.SELECTOR_INK_RULER = False`). Measured, not assumed: **101/101
byte-identical digests on the emission frame, and 0/101 moved on the selector
lens.**

### The legibility floor — unchanged

`scripts/gen_legib_baseline.py` re-run on the branch: **33/33 enrolled entries
unchanged**, baseline file not rewritten. The two fixtures that acquire a floor
*kind* (`annotation_over_foreign_body`, hard) are `crystal_damping_r` and
`crystal_lse_32k`, neither of which is enrolled. `annotation_stack_illegible` is
out of `LEGIBILITY_KINDS` by design, so adp5052's two do not reach the floor.

`scripts/score_hand_references.py`: the 43-reference ledger is **identical**.

### What does move: two corpus-floor carriers

`test_sch_gd_corpus_lethal_floor.py` asserts `shipped_lex[:2] == (0, 0)` corpus
wide, so the two promotions need named `KNOWN_LETHAL_CARRIERS` entries:

| fixture | shipped_lex before | after |
|---|---|---|
| crystal_damping_r | (0, 0, 0, 1) | (0, **1**, 0, **0**) |
| crystal_lse_32k | (0, 0, 4, 2) | (0, **1**, 4, **1**) |

Each is a re-tiered cosmetic — the fixture's cosmetic slot falls by exactly one.
Neither is emitter work this lane can finish: **SR-1781** built a caption-collision
pass, ran it over all 101 shipped poses, and detects *and declines* both
precisely — `Cl1` and `Y1` are inside the oscillator template's frozen set
(SR-951) and the need is 1.88 mm in x, under one grid step. The fix is **SR-1947**.

## Renders — read, not assumed

`kicad_mcp/renders/schematic/2026-10-05/1813-ink-tier/` (gitignored), 2400 dpi
crops at 3× LANCZOS, one per promoted finding and per control, `INDEX.md` is the
map. Read by eye:

* **crystal_lse_32k / crystal_damping_r `Cl1`** — the capacitor's left plate
  runs through the stem of the `l` and truncates it; the right plate's cap sits
  on the `1`'s baseline serif and continues it. `Cl1` / `C11` / `Cll` really are
  indistinguishable. HARD.
* **adp5052 `C4`+`100k`** — a `C` with a `1` inside it, then a `4` inside a `0`.
  Neither string is recoverable. HARD.
* **tps7h4012 `1uF`+`100k`** — "1001kuF": `k` and `u` overprinted into one blob.
  HARD.
* **crystal_damping_r `1k`+`12MHz`** — the `1` inside the `H`, the `k` inside
  the `z`. "1k" is gone. HARD.
* **diff_pair_mirror `R2`** (control) — sits entirely above the resistor's top
  edge with clear white between. Its box overlap is 0.2176 mm², half the
  crystal's, and the bbox ruler ranked it second worst. Correctly cosmetic.
* **tps546c23 two `10uF`** (control) — offset about half a line, interleaved but
  each string traceable. Defaced, readable. Correctly SOFT, not HARD.

## Files

* `census_1813.csv` — 101 rows, three lenses, before/after lex + moved flags +
  per-fixture legibility-floor counts.
* `emission_frame_identity.txt` — the `ink_overlaps=False` identity proof.
* `body_caption_band_ruler.txt` / `stack_band_ruler.txt` — the two rulers'
  per-pair numbers against SR-1802's oracle.
* `scripts/` — the re-score harnesses and the crop generator.

Per-finding SVG ink, both bboxes, clearance and per-element pen are **not**
duplicated here; they are in `design/data/sch_gd_1802/`, which is the oracle.

## Part 3 — should the selector see caption stacks? Not yet, and the recorded
## pick movement is not the evidence it looks like

`SELECTOR_ANNOTATION_STACK` stays `False`, and this lane does not flip it. The
reason is measured rather than cautious.

`scoring.selection_lens_kwargs()` sets `detect_ink_overlaps` from
`SELECTOR_INK_RULER`, which is `False`, and its docstring says the stack switch
"is independent of the ink switch: the ink ruler does not turn it on". That is
true of the *switch* and false of the *ruler*. With the stack on and ink off,
the selector gets neither SR-1802's frame fix nor SR-1813's band ruler — it gets the
**raw bbox** rule. Counted on the 101 goldens (`stack_band_ruler.txt`, the
`bbox` column at the 0.5 mm² gate):

| frame the selector would get | findings | of which zero glyph contact |
|---|---|---|
| ink OFF (today, if the switch flipped) | **14 SOFT** | **5 phantom**, 3.5–65.9 mm from the glyphs |
| ink ON (this branch) | 4 HARD + 5 SOFT | 0 |

So the 4/101 pick movement SR-1367 recorded was measured against a ruler that is
36 % phantom, and it is not evidence about the honest one. **The flip is coupled
to `SELECTOR_INK_RULER`** — i.e. to SR-1661/SR-1548 — and the SR-1367 census
(`scripts/probe_1367_annotation_stack_census.py`) has to be re-run on the ink
frame before the question is decidable at all. Flipping the stack switch alone
would ask the selector to avoid five overlaps that do not exist.

There is a second reason to wait even once the ruler is honest: on this branch
the severe half is HARD, so a selector that could see it would be re-ranking on
a *hard-tier* term rather than a soft one, and only the `@slow` registry
combo-lock tier observes a pick move at all. That measurement belongs with the
ink-ruler adoption, not ahead of it.

## Still open
* `annotation_stack_illegible` enrolment in `LEGIBILITY_KINDS` waits on the
  cause: `serialize._annotation_overrides` escapes colliding captions per PART
  with no global de-confliction, so two escapees can land on each other
  (tps59124's `100uF` over `26.7k` is exactly that).
* The two `Cl1` carriers are deleted when **SR-1947** teaches the oscillator
  template its captions' size.
