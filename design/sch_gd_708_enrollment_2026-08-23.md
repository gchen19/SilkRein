# SR-708 — the lever budget is now REACHABLE; re-measured after SR-816/SR-817

Supersedes the *verdict* (not the methodology) of
`design/sch_gd_708_enrollment_2026-08-03.md`. Two things happened here:

1. **The gap that kept SR-708 open was reachability, not the mechanism.**
   `grep -rn lever_budget_seconds kicad_mcp/kicad_mcp/` hit only
   `sch_gd/selection.py` and `sch_gd/glue.py`. Not `build_sch`, not
   `build_project`, not the MCP tool. The knob was built and **no production
   caller could pass it**, so a >30-part design got the unselected default pass
   no matter what the caller wanted — and nothing in the result said so. Same
   defect class as SR-1009/SR-1010. This PR threads it and reports the mode.
2. **The enrollment question was re-measured**, because the 2026-08-03 refusal
   rested on two defects that are now closed and merged:
   * **SR-816** — the rank-1 `connection_aware_orient` candidate is an O(N²)
     emit-and-score but was priced like a plain pass, so a k=8 budget on
     `tps65263` overran 15× (4694 s for a stated 312.5 s). Fixed by
     per-candidate pricing (`990ae642`, PR SR-1043).
   * **SR-817** — `rescue_levers` ran *after* the budgeted search and took no
     budget at all, so it supplied 100 % of every measured gain while
     overrunning every cold k=1 row 4–12×. Fixed by metering the ladder from
     the search's remaining allowance (`b22d429f`, PR SR-1028).

## Verdict up front

**Ship the reachable knob and the mode report. Do NOT enroll a DEFAULT budget —
but the knob now has a demonstrated, correctness-grade payoff, and that is new.**

The two named blockers are genuinely fixed, and the fixes are visible in the
numbers below. The 2026-08-03 headline finding — *"the metered search never
decided anything"* — **no longer holds unconditionally.** It survives at small
budgets, and it is now falsified at k=8 on the one fixture that most needed it:

> `solar_mcu_display` (47 parts) ships **4 LETHAL** today. At a k=8 budget the
> search picks `{decap_anchor, align_decaps}` and emits
> **`(0, 8, 133, 113)`** against the unbudgeted **`(4, 11, 130, 124)`** —
> **lethal 4 → 0**, HARD 11 → 8, cosmetic 124 → 113, SOFT 130 → 133.

That is the first budgeted run in either measurement campaign to change the
emitted sheet, and it clears a defect class the 2026-08-03 doc explicitly
flagged as untouched by any budget. It cost 3712 s (62 min) for a stated
1071.2 s.

The other 6 budgeted runs (both smaller fixtures at both budgets, and
`solar_mcu_display` at k=1) still emit **byte-identical** to their own
unbudgeted baselines, all terminating `budget_exhausted` with combo `{}`.

So the shape is: **the budget buys nothing until it buys a lot, and the
threshold is around 8 candidates on a large, defect-carrying design.** That
argues for the knob being reachable and documented — which is what ships here —
and against a default, which could not reach k=8 on a large board at any budget
a caller would casually pass.

## Method

One **cold process per (fixture, budget)** row — the `_BUILD_CACHE` /
`_RESCUE_COMBO_CACHE` make every later row in a process a lie about cost
(2026-08-03's own trap). Comparison lens is the serialized emit SHA-256 plus
the production `_serialized_lex`, exactly as before. Rows are
`run_on_spec(spec)` vs `run_on_spec(spec, lever_budget_seconds=B)`.

⚠ **Anchored at `origin/main` = `f6bdaf93`, on a heavily CONTENDED box** —
load average ranged 20–85 on 24 cores throughout (other agents), vs the
2026-08-03 run's idle 0.7–2.4. Absolute walls here are inflated roughly 2.5–4×
against that run and are **not** comparable to it. What IS comparable, and is
the decision-relevant part, is (a) the emit hashes and combos, which are
load-independent by construction — the budget is converted to a candidate count
from a static model and wall clock is never read at selection time — and (b)
the *ratios within this run*, budgeted vs unbudgeted, measured under the same
contention.

⚠ Trap paid for again: a probe script living outside the worktree imports the
**editable install's** tree (`~/SilkRoute`), not the worktree, because
`sys.path[0]` is the *script's* directory. The first run of this measurement was
silently against the wrong checkout. Both probe scripts now `sys.path.insert(0,
os.getcwd())` and **assert** the resolved `kicad_mcp.__file__` is under
`$EXPECT_TREE`. See `feedback_file_scripts_hit_sibling_checkout`.

## The rows

| fixture | n | budget | k | wall | emit sha256 | serial lex | combo | reason |
|---|---|---|---|---|---|---|---|---|
| `tps65263` | 31 | — | — | 185.7 s | `fea422d06d3f` | (0, 3, 43, 30) | *size-gated* | `size_gate` |
| `tps65263` | 31 | 39.1 s | 1 | 363.2 s | **`fea422d06d3f`** | (0, 3, 43, 30) | `{}` | `budget_exhausted` |
| `tps65263` | 31 | 312.5 s | 7 | 1228.0 s | **`fea422d06d3f`** | (0, 3, 43, 30) | `{}` | `budget_exhausted` |
| `adp5052` | 34 | — | — | 159.8 s | `0809f9c07743` | (0, 0, 42, 33) | *size-gated* | `size_gate` |
| `adp5052` | 34 | 51.4 s | 1 | 345.3 s | **`0809f9c07743`** | (0, 0, 42, 33) | `{}` | `budget_exhausted` |
| `adp5052` | 34 | 411.2 s | 8 | 1777.6 s | **`0809f9c07743`** | (0, 0, 42, 33) | `{}` | `budget_exhausted` |
| `solar_mcu_display` | 47 | — | — | 429.6 s | `83f126df91d1` | (4, 11, 130, 124) | *size-gated* | `size_gate` |
| `solar_mcu_display` | 47 | 133.9 s | 1 | 1059.7 s | **`83f126df91d1`** | (4, 11, 130, 124) | `{}` | `budget_exhausted` |
| `solar_mcu_display` | 47 | 1071.2 s | 8 | 3712.0 s | ⚠ `f00b1cdcbaa9` | **(0, 8, 133, 113)** | `{decap_anchor, align_decaps}` | `budget_exhausted` |

Bold sha = byte-identical to that fixture's own unbudgeted baseline. **8 of 9
rows land on 3 distinct emits — one per fixture. The 9th is the exception, and
it is the interesting one.**

### The one row where the budget decided something

`solar_mcu_display` at k=8 is the only budgeted run in either campaign to move
the emit, and the move is large and in the right direction:

| | combo | serial lex (lethal, HARD, SOFT, cosmetic) | emit |
|---|---|---|---|
| unbudgeted (ships today) | *size-gated* | (4, 11, 130, 124) | `83f126df91d1` |
| k=1 | `{}` | (4, 11, 130, 124) | `83f126df91d1` |
| **k=8** | **`{decap_anchor, align_decaps}`** | **(0, 8, 133, 113)** | `f00b1cdcbaa9` |

**Lethal 4 → 0.** HARD 11 → 8. Cosmetic 124 → 113. SOFT 130 → 133 (+3) — the
only slot that regresses, and a 3-count SOFT rise is not a trade one would
refuse against clearing four lethals.

⚠ Note this is a **serialized-lex** comparison from the final-emit frame, not
the scoring frame `_pick_best_lever_run` gates on; the picker's monotone SOFT
guard is evaluated in the cheaper frame, which is how a +3 final-frame SOFT gets
through. Worth a look if someone enrolls this for real.

⚠ Single run, single fixture. The pick itself is deterministic (the budget is a
candidate count from a static model; wall clock is never read at selection
time), so it will reproduce — but "does this generalise to `solar_charger_pd`
(68) / `solar_charger_full` (115)" is **not** answered here, and at those sizes
k=8 is 53 min / 4.2 h of *modelled* budget, so it is largely unreachable.

**Why this did not show up on 2026-08-03: SR-817.** In that campaign the unmetered
`rescue_levers` hijacked the pick at k=1 (`{power_glyph_destack}`) and the
`_RESCUE_COMBO_CACHE` then short-circuited every deeper row in the same process,
so k=2/4/8 were warm lies that returned the k=1 emit. With the rescue correctly
metered to the search's leftover — 0 builds at these budgets — the grid actually
gets swept, and the grid is where the lethal-clearing combo lives. The re-measure
was worth doing.

## What the two fixes bought — visible in the accounting

The mode report now carries the allowance ledger, and it shows both fixes
working:

**SR-816 (per-candidate pricing).** `est_orient_pass_seconds` is now
**2700 s (tps65263) / 3892 s (adp5052) / 14031 s (solar_mcu_display)** — the
orient candidate is priced at 45 min to 3.9 h, which is what it actually costs.
At k=1 the walk refuses **4** candidates as unaffordable
(`candidates_skipped_cost: 4`); at k=7/8 it refuses **2**. So the pool never
crosses into orient at any budget a caller would plausibly pass, and the cliff
is gone: `tps65263` at a stated 312.5 s cost **1228 s** here, against
**4694 s** for the same budget pre-SR-816 — and that 4694 s was measured on an
*idle* box while this 1228 s was measured at load 45–70.

**SR-817 (metered rescue).** Every budgeted row reports
`rescue_builds_used: 0`, `rescue_truncated: true`. The ladder is correctly
metered to the search's leftover, which at these budgets is zero. That makes
the slice-3 contract — *"a 1-candidate budget yields the default build"* —
**actually hold for the first time**. It did not hold on 2026-08-03: at k=1
`adp5052` picked `{derake_body_ride}` and broke its committed golden, and
`solar_mcu_display` picked `{power_glyph_destack}`. Both now pick `{}` and emit
the baseline bytes.

That is a real correctness win. It is also precisely why enrollment no longer
pays: the phase that used to supply 100 % of the delta is the phase that is now
correctly switched off when there is no budget left to run it.

## Why not enroll

1. **The payoff exists but is narrow and expensive.** 6 of 7 budgeted runs were
   byte-identical to baseline; the one that paid needed k=8 and 62 min of wall
   clock on a 47-part design. A *default* budget would have to be ≥8 modelled
   passes to reach it — 18 min stated at 47 parts, 53 min at 68, 4.2 h at 115 —
   which is not a default anyone would want applied silently.
2. **The cost is real and one-sided.** Budgeted k=1 costs ~2× the unbudgeted
   baseline (345/160, 363/186, 1060/430) because `_auto_select_levers` does the
   candidate build + serialize + score and then a fresh `_run_once`. k=7/8 costs
   7–11× baseline. All for the same sheet.
3. **The cost model makes big designs degenerate by construction.** At 68 parts
   any budget under ~13 min buys one candidate; at 115 parts, any budget under
   ~63 min. One candidate is the `{}` grid build — i.e. today's behaviour.
   More measurement cannot overturn that; it is a closed form.
4. **A naive default would change the ≤30-part path too.** `run_on_spec` routes
   to `_auto_select_levers(..., lever_budget_seconds=…)` whenever a budget is
   present, and the budgeted branch bypasses the combo memo and caps the search.
   A default budget would therefore perturb the 99 routine fixtures whose
   goldens are recorded against the unbudgeted path — for no measured gain.

So the default stays `lever_budget_seconds=None`, and `None` reaches
`run_on_spec` as a **bare call** (asserted, not assumed —
`test_default_keeps_the_run_on_spec_call_bare`), because a bare call is the only
shape that takes the unbudgeted combo memo.

## What ships instead

The knob is now reachable end to end —
MCP `build_project` → `project_builder.build_project` → `build_sch` →
`_build_sch_via_sch_gd` → `run_on_spec`, and per sub-sheet through
`build_multi_sheet_project` — and **every sch_gd build now reports which mode it
ran in**, which is the half of SR-708 that was stamped on the `RunResult` in slice
1 and then stopped there:

```
result["lever_selection"] = {"ran": false, "reason": "size_gate",
                             "parts": 47, "max_parts": 30, "combo": null}
```

Under a budget it additionally carries the allowance ledger quoted above
(`candidates_tried` / `candidates_available` / `budget_units_spent` /
`candidates_skipped_cost` / `est_orient_pass_seconds` / `rescue_builds_used` /
`rescue_truncated`). On a multi-sheet build the report is per sub-sheet, because
each sub-sheet is gated separately. On `engine="legacy"` there is no selector,
so the key is absent and a budget the caller passed is reported as ignored in
`warnings` rather than being silently inert.

## Still open, unchanged by this work

* `solar_mcu_display` (47 parts) ships **4 LETHAL** on the default path —
  `(4, 11, 130, 124)` today, against `(4, 10, 131, 122)` on 2026-08-03, so the
  HARD count has drifted up by one since. **A k=8 budget clears all four**
  (see above), which is the single strongest argument for the knob being
  reachable — but it does not clear them on the DEFAULT path, so the shipped
  47-part sheet still carries 4 lethals unless a caller asks. Whether to chase
  that combo onto the default path (e.g. by raising the ceiling for this size
  class, or by making the grid reachable without a budget) is the obvious
  follow-up and is **not** done here.
* `tps65263`'s golden/production divergence (`golden.select_combo` bypasses the
  size gate that production obeys, so the recorded combo is a sheet nobody
  receives). 2026-08-03 established that enrollment provably does not repair it;
  nothing here changes that. It needs `select_combo` to model the size gate.
* The 2026-08-03 recommendation to **un-gate the rescue on over-ceiling designs
  instead of enrolling the search** is now *less* attractive, not more: SR-817
  deliberately meters that rescue, and the picks it used to produce
  (`derake_body_ride`, `power_glyph_destack`) were the ones that broke committed
  goldens while moving the serialized lex not at all.
