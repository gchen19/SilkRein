# VLM-in-the-loop (epic SR-1555) — kickoff, 2026-09-12

Two lanes of the epic are done: **SR-1553** shipped the instrument (`calibrate_scorer`,
merged as PR SR-1561) and **SR-1559** flipped the first rule it quantified (PR SR-1573,
all CI green, awaiting review). Everything below is measured, with the command that
produced it. Numbers are from `c1e84bd1` (the SR-1573 head) unless stated otherwise.

The epic's ordering is load-bearing and unchanged: **calibrate the ruler → adopt it
in the selector → let a judge steer repairs.** A VLM steering the solver against a
ruler that misprices overlaps just re-discovers the ruler's gaps.

---

## 0. Read this before anything else

State as of 2026-09-12 (`gh issue view <n> --json state`):

| issue | state | note |
|---|---|---|
| SR-1553 instrument | **CLOSED** (PR SR-1561, squash-merged) | `calibrate_scorer` + ledger + ratchet are on `main` |
| SR-1559 text-eclipse default | OPEN → **PR SR-1573 green** | needs review/merge; do not re-measure until it lands |
| SR-1556 draw v3 `place` | **CLOSED** | Tier 3's spec-side half already exists |
| SR-1547, SR-1552, SR-1560, SR-1571 | OPEN | scorer-rule gaps the calibration has now **quantified** — see §3 |
| SR-1548 adopt-in-selector | OPEN, `priority:high` | the big one; §3E |
| SR-1554, SR-126, SR-1550 | OPEN | §3F |
| SR-1537 symbol-move seam | OPEN, `blocked` | Tier 3 |
| SR-1572 known-red | OPEN | `test_registry_selects_recorded_combo[lmr33630]` fails on `main`; §3G |

**Do not trust a train red before controlling it on `main`.** §5 trap 3.

---

## 1. The instrument, and how to run it

`kicad_mcp/scripts/calibrate_scorer.py` (from `kicad_mcp/`):

```bash
# census + verdicts + crops -> judgments.jsonl  (hand refs only: add --no-corpus)
python scripts/calibrate_scorer.py sheet --out <dir> \
    --prev tests/goldens/calibrate_scorer/judgments.jsonl
# --no-render reuses <dir>/sheets, so a re-score is ~5 s instead of ~5 min

# hand the crops to a judge BLIND (crop + neutral pair text, no scorer verdict)
python scripts/calibrate_scorer.py judge <dir>/judgments.jsonl --export --batch 50
python scripts/calibrate_scorer.py judge <dir>/judgments.jsonl --ingest <dir>/batches/answers_*.jsonl

# per-lens confusion matrix, band agreement, ranked disagreement classes
python scripts/calibrate_scorer.py report <dir>/judgments.jsonl \
    --lens production,eyeball,selector [--second-judge <answers>] [--assert-agreement N]

# re-write the committed ledger so its recorded verdicts match the tree
python scripts/calibrate_scorer.py ledger <dir>/judgments.jsonl
```

Key contracts (all pinned by `tests/test_calibrate_scorer.py`, 16 tests, ~2.5 s):

* **Judgments carry by GEOMETRY, not by verdict.** The judge only ever saw the crop.
  A scorer rule edit therefore re-judges *nothing* — the verdicts change, the
  judgments stay, and the agreement number moves. That is the readout. Pairs whose
  verdict moved are flagged `verdict_moved` and `report` prints their agreement
  before/after. `--rejudge-moved` restores the literal "re-judge moved" behaviour.
* **Twins fold.** `good_placement` / `_wip` and corpus sheets equal to their
  reference share a `twin` key: 1380 pairs → **994 crops** judged once, answers fanned out.
* **The ratchet.** `AGREEMENT_FLOOR = {production 0.71, eyeball 0.71, selector 0.35}`
  over the 796 hand-reference pairs, recomputed from the tree (no emit, no render).
  It selects on any scorer/pool/lens edit because the test imports
  `boundary_score` / `obstacle_pool*` / `schematic_inspect` by dotted path.

**No `ANTHROPIC_API_KEY` on this box.** The judge was 10 background agents reading
crops (50 per batch, ~7 min each). `judge --export` is what keeps them blind.
`_judge_api` exists for a box that does have a key.

Crops for the 2026-09-09 pass live in
`.claude/worktrees/wt1553/kicad_mcp/renders/schematic/2026-09-09/1553-calibrate-scorer/`
(gitignored; regenerate with `sheet` at 600 dpi, ~5 min). That worktree can be
removed once you no longer want the PNGs.

---

## 2. The measured state

1380 judged overlap pairs: 101 corpus fixtures at their recorded combos + 74
hand-authored references.

| lens | corpus+hand | hand refs only (the ratchet) |
|---|---|---|
| production — floors, MCP score/refine, scorecard | **0.654** | **0.715** |
| eyeball — `diagnose` | 0.719 | 0.719 |
| selector — what emission optimises | **0.443** | **0.354** |
| *inter-judge ceiling* (100 pairs, second judge) | *0.86* | |

The ceiling is the number that matters: a scorer cannot be expected to agree with a
judge more often than two judges agree with each other. Production is within ~0.15
of it; **the selector is not even close**, and that is SR-1548's lane.

What SR-1559 bought: production 0.615 → 0.654 (corpus+hand), 0.649 → 0.715 (hand
refs). 66 pairs moved verdict — **5 agreed with the judge before, 57 after**.
Selector unchanged at 0.443 (the no-leak proof). Emission byte-identical: 129
emit-golden tests.

**Residual disagreement classes** (`report --lens production`, corpus+hand):

| count | dir | pair | scorer kind | band | owner |
|---|---|---|---|---|---|
| 101 | OVER | label × pin_text | `label_over_pin_text` | soft → ok | **by design** (SR-1439: production models pin text as a keepout, not ink) |
| 57 | UNDER | glyph × glyph | `same_net_power_symbol_overlap` | ok → soft | rubric ambiguity — judges split cosmetic/soft; **not filed** |
| 46 | UNDER | body × label | `structural_pin_label` | ok → soft | **SR-1552** |
| 30 | UNDER | label × glyph | *unpriced* | ok → **fix** | **SR-1547** |
| 28 | OVER | free_text × label | `label_over_annotation` | fix → soft | **SR-1560** |
| 26 | UNDER | pin_text × pin_text | *unpriced* | ok → soft | unfiled (judge-shaky) |

Weakest per-class agreement: `label × pin_text` 0.27, `pin_text × pin_text` 0.41,
`body × free_text` 0.41, `glyph × glyph` 0.51, `free_text × free_text` 0.47.

---

## 3. The lanes, ranked by measured residual

### A. SR-1547 — label × power-symbol is unpriced under EVERY lens. **Do this first.**
205 pairs, all unpriced. The judge: **29 lethal**, 1 hard, 20 soft, 154 none. The
29 are a GND/VCC glyph drawn onto a labelled wire, so the sheet reads as a short
(lt8640 ×2, tps546c23 ×2, tps56a37 ×2, adp5052 SW3, lt3045 PGFB, tps59124 TRIP2,
lm2662/tps61088 VOUT, timer_555 TIMING, lmr33630 BOOT). I checked five: none is
priced through any other pair either — no wire × glyph LETHAL, only
`sub_threshold_graze` / `dense_anchor_cluster`.

Two things the rule must get right: **price by ink** (154 of 205 are boxes-only —
the glyph bbox carries its net-name text zone), and the severe case is **LETHAL**,
not "like LABEL×LABEL". Suggested tiering is in the issue comment.

### B. SR-1552 — the connector-idiom exemption. Premise partly wrong; re-read the comment.
`structural_pin_label` against the judge:

| body | pairs | lethal | hard | soft | ok |
|---|---|---|---|---|---|
| `Connector*` | 85 | 5 | 21 | 54 | 5 |
| `Amplifier_Operational:LM358` | 21 | – | – | – | 21 |
| `Device:LED` | 7 | – | 1 | – | 6 |
| `Device:FerriteBead`, `Device:R` | 3 | – | 1 | – | 2 |

80 of 85 `Connector*` pairs are under-priced; the exemption is **right** on op-amps
and LEDs (27 of 28 `none`). So the discriminator is neither aspect ratio nor pin
text — it is whether the label/glyph INK enters the strip. 🚨The issue's "label ×
pin-text 24" rows are **phantom**: tps65263's U1 hides pin names, and the default
pool (`drop_hidden_pin_names=True` since SR-1290) has **0** PIN_TEXT obstacles there.

### C. SR-1560 — `label_over_annotation` is a flat HARD on bbox overlap.
107 pairs, all on hand references (the corpus never produces the pair, which
matters because the references are the "good" side of `beats_reference`). Judge:
hard 41, soft 39, **none 27**. Three sub-cases: a bordered text box counted as solid
ink (group frames `analog`/`core`/`reg`/`receiver`, 7 of 7 `none`), a power-glyph
bbox margin (17 `none`), and touching-but-readable (28 soft — the soft/hard boundary
where two judges also disagree most).

### D. SR-1571 — the text-zone eclipse. **A lever re-record lane, not a scorer edit.**
Implemented and measured in SR-1559, then reverted: it clears 6 pad-strip false HARDs
with 0 true positives demoted and lifts hand-ref production 0.715 → 0.719, **but**
`glue.py`'s SR-985 rung passes `detect_text_eclipse=bool(label_eclipse_slides)` into
the lever's own accept gate, so re-measuring moves the slide decision and re-records
the goldens of the two fixtures that enrol it (`tps546c25`, `tps546c23`).
`test_emit_golden_fast[tps546c25]` fails with R6 moving `109.2200 → 106.6800`.
The patch is in SR-1573's history (commit `bb3e24f6`, reverted by `c1e84bd1`).
Landing it means adjudicating the moved sheets **on a render**, then regenerating
two canon goldens through the gate train.

### E. SR-1548 — adopt the calibrated ruler in the SELECTOR. The big one.
The blind frame is not merely blind, it is **wrong in both directions**: 228 pairs
priced HARD that the judge calls `none` (198 of them phantom `label_inside_body` on
the label's 2.54 mm pad strip, which has no ink), while the real overlaps stay
cosmetic. So the solver spends lever budget clearing overlaps that are not there.
That also explains the measured cost of a naive flip (13/101 sheets worse): part of
it is trading phantom HARDs for real ones on a lex that counted the phantoms.
`AGREEMENT_FLOOR["selector"] = 0.35` is the number this lane should move; the
`report --lens selector` disagreement table names the pairs.

### F. Then: SR-1554 (pairwise VLM audit of picks, nightly), SR-126 (HARD-only guard, ON after the adopted ruler), SR-1550 (legacy PWR_FLAG on pin trunks), SR-1537 (symbol-move seam, `blocked`).

### G. SR-1572 — declare or fix the registry red before the next full train.
`test_registry_selects_recorded_combo[lmr33630]`: the selector composes an extra
`bootstrap_cap` lever onto the recorded combo. Fails identically on `origin/main`
(`2330818b`) and at `ecb2be04` (before SR-1556), so it predates both. Until it is
deselected or the combo is deliberately regenerated, **every full train's registry
group reads red for everyone** — and that group costs 6 h 24 m, so nobody can tell
their own selection move from this one.

---

## 4. Session hygiene at handoff

* `wt1559` (branch `fix/1559-…`) is held open until PR SR-1573 merges; claim released.
* `wt1553` is stale (its PR merged) — keep only if you want the crop PNGs (§1).
* Ledger `kicad_mcp/tests/goldens/calibrate_scorer/judgments.jsonl` (1380 rows,
  744 KB) + `second_judge.jsonl` (the 100-pair inter-judge sample) are committed.
* After ANY scorer rule edit: `sheet --prev <ledger>` → `report` → raise
  `AGREEMENT_FLOOR` in the same PR → `ledger <sheet>` to re-record verdicts.

---

## 5. Traps this session paid for

1. **A flag an emission-path LEVER gate consumes is not a reader-only flag.**
   Pinning every *unconditional* `score_schematic(` call site (15 of them) was not
   enough: one site passes the flag as its lever toggle (§3D). Grep for
   lever-valued call sites, not just omitted ones.
2. **The ink (text-zone) refinement is not symmetric between the eclipse branches.**
   `_bbox_eclipse_fraction` divides by the **smaller** box, so trimming the label's
   pad strip *raises* the fraction on label × pin-text — it minted 8 HARDs the judge
   calls none/soft and took corpus `ltm4644` from 2 HARD to 9. Rejected on merit and
   pinned by a test; the same change on label × label is a genuine win.
3. **Control a train red on `main` before triaging it as yours.** One detached
   worktree (`git worktree add --detach <dir> origin/main`) and the single node id
   is ~3 min, against 6 h 24 m for the registry group (§3G).
4. **A squash-merged base breaks a stacked branch.** SR-1561 landed squashed, so the
   two base commits were not ancestors of `main`; `git rebase --onto origin/main
   <last-base-commit>` replayed only the new work. Check `merge-base --is-ancestor`
   before assuming a stack still stacks.
5. **Parallel Bash calls share ONE shell cwd.** A `cd` in one call clobbers
   another's — it silently made a `sed` read the wrong tree and made a background
   gate-train launch fail with "No such file or directory". Use absolute paths.
6. **`gh run view --log` returns 0 lines on this repo's runners.** Use
   `gh api repos/<owner>/<repo>/actions/jobs/<job_id>/logs`. That is how the smoke
   lane's selection was verified non-vacuous (124 files, 1927 passed). Also:
   `pgrep -f pytest` matches OTHER agents' worktrees on this box — check the
   process's own worktree path before signalling it.
7. **A frozen number taken under a blind ruler is a re-record, not a regression.**
   SR-1559 moved six (5 `_GD_FLOOR[:2]` + 1 `_CEILINGS`); every HARD rise was matched
   by an equal SOFT/COSMETIC fall, i.e. the flip re-tiers violations rather than
   inventing them. Confirm each on the pre-change tree first, and move only the
   asserted slots (the report-only slots were already stale on `main`).
