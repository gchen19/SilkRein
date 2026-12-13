# SR-1870 — adopting the caption ruler in the EYEBALL/diagnose lens

Step 2 of SR-1802. `detect_wire_through_caption` (SR-1289) is now ON in the two
places that define the eyeball lens, and OFF nowhere else:

* `kicad_mcp/kicad_mcp/schematic_inspect.py` `EYEBALL_SCORE_KWARGS`
* `kicad_mcp/kicad_mcp/authoring/sch_gd/verification/corpus_render.py` `diagnose`

`tests/test_schematic_inspect_lens_1439.py::test_eyeball_kwargs_are_exactly_what_diagnose_passes`
ties the two together and asserts every value is `True`; it passes unchanged.

## Method

RE-SCORE, never re-emit. The 101 routine goldens emitted at their recorded
combos (the SR-1781 sheets) were re-scored with `scripts/census_1870.py`, which
imports the eyeball kwargs from `schematic_inspect.EYEBALL_SCORE_KWARGS` rather
than hand-listing them — so the census reads whatever the shipped lens actually
is. Three rows per fixture:

| row | lens |
|---|---|
| `default` | `score_schematic(sheet, spec=spec)` — the production/selector frame |
| `before` | the shipped eyeball kwargs **minus** `detect_wire_through_caption` |
| `after` | the shipped eyeball kwargs **with** it |

Digest = sha256 over the whole violation list (tier, kind, sorted item uuids,
area and location to 1e-6, description), so it moves if any verdict moves, not
merely if the lex tuple does.

The base is `origin/main` @ `d053bdbe` **plus the cherry-picked SR-1802 detector
fix** `04e5d79a` (PR SR-1818), which this work depends on: without it the ruler
was 62 % phantom and adoption would have labelled 30 readable captions HARD.

## Result — the eyeball census

Corpus lex sum over all 101 fixtures:

| frame | lethal | hard | soft | cosmetic |
|---|---|---|---|---|
| eyeball, flag OFF (`origin/main`) | 6 | 45 | 210 | 556 |
| eyeball, flag OFF (base = + SR-1802) | 6 | 45 | 205 | 561 |
| **eyeball, flag ON (this PR)** | **6** | **49** | **222** | **540** |
| production/default (all three, unchanged) | 6 | 44 | 477 | 513 |

The flag's own effect is **+4 HARD, +17 SOFT, −21 cosmetic** — exactly 21
`label_over_annotation` findings promoted out of cosmetic, across **19 of 101
fixtures**. Zero phantoms at HARD (SR-1802 step 1's SVG-ink oracle).

The 4 HARD are the four real horizontal strike-throughs, described as
*"strikes through 100 % of its glyphs"*:

| fixture | caption | mm² |
|---|---|---|
| instrumentation_amp | `[Value] 10k` | 0.354 |
| lm2662 | `[Value] 10uF` | 0.447 |
| opamp_difference | `[Value] 10k` | 0.354 |
| tps546c25 | `[Value] 1uF` | 0.354 |

The 17 SOFT all read *"crosses … at right angles (N % of the glyph band, one
character column)"*. Per-finding detail is in `caption_findings_after.csv`;
per-fixture lex, digests and move flags in `census_eyeball.csv`.

### Per-fixture eyeball lex, the 19 that move

| fixture | before | after |
|---|---|---|
| bjt_current_mirror | [0, 0, 0, 1] | [0, 0, 1, 0] |
| bq25622 | [0, 0, 2, 14] | [0, 0, 4, 12] |
| bq25622_charger | [0, 1, 0, 12] | [0, 1, 1, 11] |
| bus_with_third_consumer | [0, 0, 0, 7] | [0, 0, 1, 6] |
| diff_pair_mirror | [0, 0, 0, 7] | [0, 0, 1, 6] |
| flasher_astable | [0, 0, 0, 4] | [0, 0, 1, 3] |
| four_sided_chip | [0, 0, 0, 3] | [0, 0, 1, 2] |
| instrumentation_amp | [0, 0, 3, 16] | [0, **1**, 3, 15] |
| lm2662 | [0, 2, 1, 4] | [0, **3**, 1, 3] |
| lt3045 | [1, 1, 5, 14] | [1, 1, 6, 13] |
| mcu_dec_bank | [0, 0, 2, 6] | [0, 0, 3, 5] |
| opamp_difference | [0, 1, 0, 9] | [0, **2**, 0, 8] |
| opamp_noninverting | [0, 0, 0, 7] | [0, 0, 1, 6] |
| push_pull_output | [0, 0, 0, 2] | [0, 0, 2, 0] |
| rc_snubber | [0, 0, 0, 2] | [0, 0, 1, 1] |
| signal_bus_crossing | [0, 0, 0, 4] | [0, 0, 1, 3] |
| source_follower | [0, 0, 0, 3] | [0, 0, 1, 2] |
| timer_555_pwm | [0, 3, 6, 8] | [0, 3, 7, 7] |
| tps546c25 | [0, 3, 14, 14] | [0, **4**, 14, 13] |

### The other 5 movers, which are SR-1802's and not this flag's

Measured on the real eyeball lens (not the reduced two-flag lens SR-1802's own
identity file used), `origin/main` → base moves exactly the 5 fixtures SR-1818
reported, each losing one SOFT `annotation_over_annotation` to a cosmetic
graze because a caption inside a subsystem title's `text_box` **frame** no
longer prices as text-on-text:

| fixture | origin/main | base (+SR-1802) |
|---|---|---|
| diff_pair_mirror | [0, 0, 1, 6] | [0, 0, 0, 7] |
| opamp_noninverting | [0, 0, 1, 6] | [0, 0, 0, 7] |
| opamp_sallen_key | [0, 0, 1, 6] | [0, 0, 0, 7] |
| opamp_summing | [0, 0, 1, 7] | [0, 0, 0, 8] |
| usb_front_end_c | [0, 6, 14, 13] | [0, 6, 13, 14] |

So a recorded eyeball baseline re-recorded on this branch carries **22**
fixture moves against `origin/main`: these 5 plus the 19 above, overlapping on
diff_pair_mirror and opamp_noninverting.

## Production/selector lens — unmoved

`production_lens_identity.txt`: **101/101 byte-identical** at every step
(`origin/main` → base → tip, 0 moved each time). `score_schematic`'s own
default for `detect_wire_through_caption` stays `False`; only the two eyeball
kwarg dicts changed. The selector flip is out of scope and waits for SR-1781 —
`label_over_annotation` is ratcheted at zero in
`legibility_floor.LEGIBILITY_KINDS` at tier `hard`, so 4 HARDs would fail the
floor on 4 fixtures instantly and move lever picks.

## The kind split (the floor's real fix)

The first cut of this work adopted the flag and **blessed 6 floor fixtures**. That
was wrong, and the fix is upstream of the floor: after SR-1802, one kind name named
**two different defects**.

* a wire **struck through** every glyph — "10uF" with a line through it, 4 of 4
  carrying real ink under the SVG oracle;
* a wire crossing the glyph band **between two characters** — 7 of 18 carry ink,
  11 carry none, and the renders read them perfectly.

`legibility_floor` keys on the kind NAME, and `label_over_annotation` is in its
`LEGIBILITY_KINDS` at a statically-mapped `hard` tier ratcheted toward zero. So
adopting the honest ruler in the eyeball lens — the lens the floor measures
through — walked 4 benign grazes into a hard-tier floor.

**SR-1870 therefore gives the benign half its own kind**,
`wire_crosses_annotation_band` (`ViolationKind`, `boundary_score.py`).
`label_over_annotation` keeps only the strike-through.

* **Scorer tiers do not change.** That branch has reported SOFT since SR-1802. The
  101-fixture eyeball lex is `(6, 49, 222, 540)` before and after the split,
  identical per fixture; the default-lens digests are identical too. Verified by
  re-running the census.
* `label_over_annotation` now carries exactly the **4 HARD** (instrumentation_amp,
  lm2662, opamp_difference, tps546c25); the new kind carries the **17 SOFT**.
* The new kind is mapped `soft` in `KIND_TIER` and is in **neither**
  `LEGIBILITY_KINDS` nor `RESCUE_KINDS`, so the entry is inert today. Out of the
  floor because an 39 %-precision predicate has no business in a set ratcheted to
  zero (SR-1705's lesson). Out of `RESCUE_KINDS` for a load-bearing reason:
  `registry_rescue._final_frame_legibility` filters on it and scores through
  `diagnose` — an **emission-deciding** path. Keeping the kind out restores the
  rescue ladder's pre-SR-1870 blindness to these grazes, so no rung starts trading
  real geometry to clear something no reader can see.

Result: the floor rises on **2** fixtures, not 6 — the two real strike-throughs.

## Recorded baselines — what moved, and what did not

Every committed file whose numbers come from the eyeball lens was checked. Five
carry eyeball numbers; three of them moved.

| baseline | eyeball numbers | moved? | action |
|---|---|---|---|
| `tests/goldens/sch_gd_emit/legibility_floor_baseline.json` | yes — `diagnose` violations filtered to `LEGIBILITY_KINDS` | **2 fixtures** | **blessed up** (below) |
| `tests/goldens/demo_regen/baseline.json` | yes — `diagnose(...)["lex"]` | **2 cells** | re-recorded with `note_1870` |
| `tests/goldens/hand_reference_scores.json` | yes — `_lens_kwargs("eyeball")` | **17 of 43** | re-recorded via `scripts/score_hand_references.py --update` |
| `tests/goldens/calibrate_scorer/judgments.jsonl` | yes — `scorer.eyeball`, carry-forward only | 1 extra row's verdict | **not** re-recorded — see below |
| `tests/goldens/audit_selector_vlm/baseline.jsonl` | yes — `lex.*.eyeball`, 143 rows | unmeasured | **not** re-recorded — see below |

### The floor was the surprise

SR-1870 and SR-1802 both state that the floor is at risk only from the
**production/selector** flip. That is wrong: `legibility_floor.legibility_measure`
scores through `corpus_render.diagnose`, i.e. **the eyeball lens**, so adopting
the flag there moves the floor directly. `KIND_TIER` maps `label_over_annotation`
to `hard` statically, so a scorer-**SOFT** finding still counts in the floor's
hard tier — which is why 6 fixtures rise, not just the 2 that are HARD.

Attribution is clean: re-running `gen_legib_baseline.py` on `origin/main`
@ `d053bdbe` reports **33/33 entries unchanged**, so every rise is this flag.
And the emit is byte-identical (`test_golden_harness` 103 passed), which matters
because `glue_stages_refine`'s de-rake and power-glyph accept gates read
`diagnose` and could in principle have moved picks — they did not.

| fixture | floor tier (lethal, hard, soft) | scorer tier | caption |
|---|---|---|---|
| lm2662 | (0,0,0) → (0,1,0) | **HARD, strike-through** | `[Value] 10uF` |
| tps546c25 | (0,0,1) → (0,1,1) | **HARD, strike-through** | `[Value] 1uF` |

Before the split, four more rose on the benign kind — bq25622_charger
(`[Value] 10K`), crystal_rotated (`[Value] 100nF`), lt3045 (`[Value] 100k`),
signal_bus_crossing (`[Value] 100`). They no longer appear in the floor at all.

`--bless-up` rather than `--hold`: a `--hold` keeps the committed entry and
leaves the floor RED on those two, which would need a `ci_deselect` entry and a
declared red on `main`; SR-1802's own sequencing says landing the adoption and a
red together is what must not happen. `label_over_annotation` was also already
non-zero in this baseline (`tps65263: 1`), so this is not breaking a
ratcheted-at-zero kind — it is widening a population SR-1781 owns driving down.

Per the SR-878 bar, the blessed rises carry a render and a named cause. Renders:
`kicad_mcp/renders/schematic/2026-10-03/1870-floor-bless/` (gitignored). Both
HARD cases were eyeballed on a 4-5× crop and are unambiguous: lm2662's C2 GND
wire and tps546c25's C11 wire each run horizontally through the middle of the
value text. `crystal_rotated` was eyeballed as a SOFT control — the wire passes
between two characters of a rotated `100nF` and the text still reads. Each
entry's cause now lives in a `note_1870` key **in the baseline file**; the
regen script was taught to carry `note_*` keys forward, which it previously
dropped (so a justification could not survive one re-record).

### demo_regen

| cell | recorded | origin/main measures | this branch | delta |
|---|---|---|---|---|
| ecc83 per_unit sch_gd | [0,0,5,6] | [0,0,5,6] | **[0,0,6,5]** | +1 SOFT (`[Value] ECC83`), −1 cosmetic |
| pic_programmer per_unit sch_gd | [3,5,38,38] | **[3,4,20,41]** | **[3,4,21,40]** | main's cell was stale-high; this flag adds +1 SOFT (`[Value] 62K`) |

ecc83's move is entirely this change (main measures the recorded value exactly).
pic_programmer's recorded cell was stale-high on `main` — HARD 5→4 and SOFT
38→20 had already fallen and the `<=` ratchet never surfaced it, the same shape
as the legacy cells' `note_1547`. Both are re-recorded at the measured value so
the ratchet carries main's improvement instead of 17 SOFTs of slack.

### The two deliberately left alone

* **`calibrate_scorer/judgments.jsonl`.** Its `scorer.*` fields are a
  carry-forward record; the gate recomputes every verdict from the tree and
  asserts `AGREEMENT_FLOOR`. Measured: eyeball band agreement **0.8078 on
  `origin/main` → 0.8090 here**, against a 0.80 floor — it moved the right way,
  and `test_calibrate_scorer.py` is 16/16 green. Re-recording the ledger would
  also sweep in a **pre-existing** 8-pair judging gap (`8 need judging` on
  `origin/main` too) that belongs to another lane, so the committed file is left
  as it is.
* **`audit_selector_vlm/baseline.jsonl`.** 143 rows carry `lex.*.eyeball`, and
  nothing in the test suite asserts them; regenerating needs the full
  `sheet` → `judge` → `ledger` pipeline including a VLM judging pass. Flagged as
  stale on the eyeball column rather than regenerated.

## Files

* `floor_findings.json` — the 6 legibility-floor fixtures that rise, each with
  its shipped combo, the emitted sheet's eyeball lex, and the finding's tier,
  area, location and description.
* `census_eyeball.csv` — 101 rows: eyeball lex on `origin/main` / before /
  after, default lex, both move flags, per-fixture HARD/SOFT
  `label_over_annotation` counts, before/after digests (12 hex chars).
* `caption_findings_after.csv` — the 21 `label_over_annotation` findings the
  flag adds, with tier, item, area and the scorer's description.
* `production_lens_identity.txt` — the default-lens identity proof.
* `scripts/census_1870.py` — the re-score harness.

Per-finding geometry (both bboxes, ink bbox, clearance, across-fraction) is
**not** duplicated here; it is already in `design/data/sch_gd_1802/` with the
SVG-ink oracle that classified each one. Keeping this directory small was
deliberate.
