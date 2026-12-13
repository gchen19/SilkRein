# SR-197 S7 — sound candidate pre-filter: PHASE-1 lever proven absent, PHASE-2 skip is the one byte-safe win

Branch `feat/sch-gd-heldout-corpus`. Continues the S6 slice plan (S6-a
globals, S6-b1 registration, S6-c-exact frame memo, S6-e hygiene subset all
LANDED; S6-b2 + S6-c-locality DEFERRED). S7's charter from the kickoff:

> Reduce the ~800 `_score` calls per descent by cheaply proving a candidate
> won't improve and skipping it. Byte-identical: a skipped candidate is one
> that *would have been reverted*, so the baseline is left exactly as `_revert`
> would leave it. "A sound lower-bound pre-filter that skips provably-non-
> improving candidates keeps byte-identity. Needs a proof the bound is
> conservative."

This records the soundness analysis of both accept-gates, proves the general
(PHASE-1) pre-filter has **no cheap sound lower bound**, and identifies the one
sound, byte-safe, free sub-lever (a PHASE-2 label skip), which is staged for a
post-train leverage measurement.

## The two accept-gates (exact)

`refine_for_legibility` runs two candidate loops, each `_translate → _score() →
accept-or-_revert`. A candidate is SKIPPABLE iff it is *provably rejected* —
then skipping it is byte-identical to scoring-then-reverting it.

**PHASE 1 — cap nudge** (`legibility_refine.py:529`). Accept iff ALL of:
1. `lex1[0] <= lethal0`   (lethal held at/below frame-0)
2. `lex1[1] <= hard0`     (hard held at/below frame-0)
3. `_better(capt1, soft1, cost1)` — with the default (`_capt_active` False):
   `soft1 < cur_soft`, **or** (`soft1 == cur_soft` **and** `cost1 < cur_cost - _EPS`)
4. `not _packs_pins_into_another_cap(ref)`   (pin-inclusive non-overlap floor)
5. `cuts1 <= cur_cuts`    (hygiene gate-count held)

**PHASE 2 — label rotate/slide** (`legibility_refine.py:655`). Accept iff ALL of:
1. `lex1[0] <= lethal0`
2. `lex1[1] <= hard0`
3. `lex1[2] < cur_lex[2]`   (**strictly** fewer total SOFT)
4. `lex1[3] <= cur_lex[3]`  (never more COSMETIC)
5. `cuts1 <= cur_cuts`

To *skip* a candidate we must prove `gate_ok == False` **cheaply** (without
scoring) and **soundly** (never skip one that would pass — a false-skip is
byte-drift).

## PHASE 1 — no cheap sound pre-filter exists (the kickoff's core target)

The dominant call source on dense boards is the PHASE-1 cap loop
(≈16 candidates × n_caps × restart-iterations). Proving a cap nudge rejected
means proving `NOT _better`: `soft1 >= cur_soft` **and** (`soft1 > cur_soft`
**or** `cost1 >= cur_cost - _EPS`). The binding term is the cost tiebreak —
a nudge that leaves SOFT flat is still accepted on *any* strict cost drop, so a
sound skip must prove **`cost1 >= cur_cost - _EPS`**, i.e. a conservative
*lower bound* on the post-move cost.

`cost1 = area_weighted_legibility_cost(pool)` is a sum of area-overlap terms
over obstacle pairs (legibility.py sources (1),(2),(2b),…). A cap nudge rigidly
translates the cap body + its pins + attached wires/labels/power/nc, changing
the cap's overlap with **every** neighbor it is near. For essentially every
real nudge *some* overlap term decreases (the move is chosen precisely to open
clearance), so the bound `cost1 >= cur_cost - _EPS` is **false** for almost all
candidates. The only way to know it holds is to recompute the terms the cap
touches — which is re-scoring. **There is no lower bound cheaper than the score
itself.** This is not "hard"; it is a structural absence.

The kickoff's geometric hook — "a nudge whose moved bbox touches no other
obstacle differently cannot change lex/hygiene and can only change cost
locally" — proves lex/hygiene *invariant*, but the residual "can only change
cost locally" is exactly the accept path (a local cost drop is accepted), so it
licenses **no** skip. And the frames it *would* freeze (revert-to-baseline,
no-op geometry) are exactly the repeats **S6-c's FrameScoreMemo already replays
byte-identically** — so even that sliver is banked.

**Conclusion:** the general PHASE-1 pre-filter is DEFERRED, research-grade, on a
*proof of non-existence* of a cheap sound bound — not on implementation risk.

## PHASE 2 — one sound, byte-safe, free sub-lever (label-SOFT-participation skip)

PHASE 2's gate is different: it needs a **strict** drop in *total* SOFT
(`lex1[2] < cur_lex[2]`), and cost is only a downstream tiebreak that never
gates. This makes a sound skip constructible:

**Claim.** A label move (rotation at the same anchor, or an outward slide with a
same-net stub) changes the geometry of only the label's own text box and its
*added* stub. It therefore can only *remove* a SOFT violation whose `items`
(the obstacle-UUID tuple on `Violation`) include the **label's own obstacle
UUID**. It cannot reduce a SOFT violation between two other objects (their
geometry is untouched), and the added stub only *adds* geometry (can raise SOFT,
never lowers a pre-existing one).

**Corollary (the skip).** If the label's obstacle UUID appears in **no** SOFT
violation of the current baseline scorecard, then no candidate for that label
can satisfy `lex1[2] < cur_lex[2]`. Every candidate is provably rejected → skip
the whole label. Skipping leaves the baseline exactly as reverting each
candidate would → **byte-identical**.

**Free.** The baseline scorecard is already computed — PHASE-2 entry calls
`_score()` (`legibility_refine.py:611`) and each accepted slide re-scores. Expose
that scorecard's `.soft` list; build `soft_uuids = {u for v in sc.soft for u in
v.items}` once (O(soft)); the per-label test is `lab_uuid not in soft_uuids`
(O(1)). Refresh `soft_uuids` whenever the baseline changes (on each accept).

**Byte-safe by one-directional conservatism.** The only fragile step is mapping
`geometry.labels[i]` → its pool obstacle UUID. Make it *positive-only*: skip a
label **only** when we have confidently resolved its UUID and confirmed absence
from `soft_uuids`; if the map is uncertain, do **not** skip (fall back to
scoring). Then a mapping error can only cause an *under*-skip (a wasted score),
**never** a false-skip. The worst-case failure mode is "no speedup," not
byte-drift — a strictly different, lower risk class than S6-c-locality (whose
delta could emit a *wrong score*). That is why this sub-lever is a legitimate
GO-candidate while S6-c-locality stayed DEFERRED.

## Leverage — bounded by PHASE-2's call share (the reason to measure before landing)

S7's entire ceiling is the PHASE-2 fraction of `_score` calls, because PHASE 1
has no lever. Two facts pull against each other:

- PHASE 2 targets a **handful** of crowded fixtures (bq25622 STAT_DRV,
  signal_bus D0..D3, opamp PINV). On most boards most labels-at-pins have **0**
  SOFT participation → most PHASE-2 candidates are skippable. So *within* PHASE 2
  the skip fraction is high.
- But PHASE 1 **dominates** the call count on the **dense** boards (many caps ×
  16 × iterations), and those (mcu, interf_u) are exactly the boards still short
  of T1. S7 helps the *less-dense* boards most — the same "the win isn't where
  the time is" shape that DEFERRED S6-c-locality.

**Verdict: DEFER the general pre-filter; STAGE the PHASE-2 skip behind a leverage
gate.** Land the PHASE-2 label-SOFT skip only if a measurement shows PHASE 2 is
a worthwhile share of `_score` calls. The measurement is load-INDEPENDENT (a
deterministic call count, not a wall), so it is not blocked by the busy box —
only by (a) the running gate train (product edits forbidden) and (b) needing one
descent run per board to completion.

### Post-train action list
1. Instrument (env-gated, reversible) a per-phase `_score` call counter + a
   per-label "would-skip" tally; run one descent on tps61235 (11p), mcu (17p,
   dense), bq25622, signal_bus_crossing. Record PHASE-1 vs PHASE-2 call split
   and the skippable-label fraction per board. → `scratchpad/s7_call_split.py`.
2. If PHASE-2 share × skip-fraction clears ~10% of total calls on any T1-relevant
   board → implement the positive-only label-UUID skip in `_score`'s PHASE-2
   loop; gate identical to S6-c (shadow env forcing score-anyway + assert the
   skipped candidates all reject). Else record DEFERRED with the number.
3. Either way: `fast` gate train + golden set-compare (21 known SR-194 reds,
   zero byte-drift) before commit.

## Measured leverage (probe `scratchpad/s7_call_split.py`, `KICAD_MCP_S7_COUNT=1`)

Per-candidate `_score` calls, PHASE-1 vs PHASE-2, and the PHASE-2 labels the
sound skip drops (UUID ∉ baseline SOFT set). Counts are deterministic, so a busy
box does not corrupt them.

| board | total calls | phase1 | phase2 | p2 labels | skippable | calls saved |
|---|---|---|---|---|---|---|
| tps61235 (11p) | 246 | 106 | 140 (57%) | 5 | 2 (40%) | ~56 (**23%**) |
| opamp_inverter | 88 | 32 | 56 (64%) | 2 | 1 (50%) | ~28 (**32%**) |
| bq25622_charger | 90 | 32 | 58 (64%) | 3 | 1 (33%) | ~19 (**21%**) |
| sonde_u (held-out) | 799 | 106 | 693 (87%) | 27 | 8 (30%) | ~205 (**26%**) |
| esp_prog (held-out) | 1013 | 133 | 880 (87%) | 33 | 4 (12%) | ~106 (**10%**) |
| **interf_u** (held-out, big) | **5918** | 687 | 5231 (88%) | 190 | **4 (2%)** | ~110 (**1.9%**) |
| **kit** (held-out, biggest) | **14147** | 4507 | 9640 (68%) | 401 | **32 (8%)** | ~769 (**5.4%**) |
| mcu_decoupling (17p, dense) | 1479 | 1479 | **0** | 0 | 0 | **0** |
| signal_bus_crossing | 79 | 79 | **0** | 0 | 0 | **0** |

Aggregate: **1293 of 23859 candidate calls saved ≈ 5.4%**, and the two boards
that dominate the wall (kit 14147 + interf_u 5918 = 84% of all calls) save only
**5.4%** and **1.9%**.

**The decisive structural finding: PHASE-2 dominance ≠ skippable.** The S6-b2 note
was right that interf_u is ~88% PHASE-2 — but the sound skip needs a label's UUID
*absent* from the SOFT set, and on the crowded at-scale boards nearly every
label-at-pin *is* in a SOFT violation (interf_u 2% skippable, kit 8%). Being in a
SOFT violation is exactly *why* the descent grinds on those labels — so the
sound skip structurally cannot touch the calls that cost the most. The high-%
wins (opamp 32%, sonde_u 26%, tps 23%) are on boards whose refine is already
cheap. This is the same "win isn't where the time is" shape that DEFERRED
S6-c-locality — now confirmed by measurement, not argued.

## Verdict — DEFER (byte-safe, fully designed, off-bottleneck)

**PHASE-1 pre-filter: DEFERRED** — proof of non-existence of a cheap sound cost
lower bound (the kickoff's central lever; and where mcu's 1479 + interf_u/kit's
PHASE-1 calls live).

**PHASE-2 label-SOFT skip: DEFERRED** — a real, **byte-safe**, free win, but
measured **~5% corpus-wide and only 1.9% / 5.4% on the two at-scale boards**
that dominate the wall. Landing costs a full sound slice (recompute-the-SOFT-set-
on-accept, positive-only label→UUID map, shadow gate, unit tests, ~40-min gate
train) for an off-bottleneck ~5%. Not justified now; the sound pre-filter space
is **exhausted** (PHASE-1 impossible; PHASE-2 skip off-bottleneck).

Distinct from S6-c-locality on the *risk* axis (this skip is byte-SAFE — skip
only on a positively-resolved UUID absent from SOFT; an uncertain map under-skips,
never drifts) but identical on the *leverage* axis (off the bottleneck). Risk-
safety makes it cheap to pick up later; it does not make an off-bottleneck 5%
worth a slice today. **Ready-to-land design is recorded above** — pick it up if
the corpus shifts toward small/mid label-heavy boards.

The probe instrument (`_S7_CTR`, env-gated) has been **reverted** —
`legibility_refine.py` is back to its committed state; no product code changed
for S7. The leverage probe is kept at `scratchpad/s7_call_split.py`.
