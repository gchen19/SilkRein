# Rank-wrap: why it ships opt-in per recipe, and what default-on would take

**Issue:** SR-1372. **Measured on** `main@6d5404a4`. Raw data:
`scratchpad/census_{before,rankwrap}.json`, produced by
`scripts/recipe_margin_census.py` (the SR-1362 harness).

## The defect that started it

`tps56a37` ships a **worse** hot loop with its recipe than with no recipe at all:
placement −24.0 %, loop area −122.2 %, `loop_compact=False`. A user who supplies
the manufacturer's layout gets a worse board than one who supplies nothing, and
the recipe path reports success while doing it.

## Two wrong diagnoses, recorded so nobody re-runs them

**Wrong #1 — "the recipe's `hot_loop` declaration never reaches the placer."**
It is true that `BoundRecipe.hot_loop_nets` is consumed only by wiring, pours,
intent scoring and grading. But the fix built on it — stamping `on_hot_loop` onto
the anchor and promoting those companions in `_RANK_ROLE_PRIORITY` — was a
**measured 0/17 no-op** on the corpus, for two independent reasons:

* `_RANK_ROLE_PRIORITY` only runs under `if need > span and cfg.rank_wrap_overflow`,
  and `rank_wrap_overflow` **defaults False** with nothing in the recipe path
  enabling it. `tps56a37` takes the `elif need > span` branch ("row relaxed
  toward the pins"), which has no priority concept at all.
* Even on that path the promotion would do nothing here: the binder **fans one
  ref across every matching role**, so C1 and C2 each bind as `decouple` *and*
  `bulk`, and the compiler's `if bc.ref in fixed: continue` means the first
  binding wins — `decouple`, already rank 1. The "VIN bulk cap takes rank 4"
  story was simply false.

The patch was discarded. A control run with it stashed is **byte-identical** to
the run with it applied.

**Wrong #2 — "both `tps546c23` and `tps56a37` are losing."** `tps546c23` has
`loop_compact=True` and `perim_improved=True`: its enclosed loop is smaller *and*
shorter, so it is genuinely more compact and only loses on the shallower 1-D
mounting-loop sum. It came off the issue. (This is the SR-1319 check, cutting the
other way from SR-1319 itself.)

## Prior art: the opt-in already existed, in the wrong place

Found while implementing. `scripts/render_nogold_wiring.py` has carried a
per-recipe rank-wrap opt-in all along:

```python
if rec.get("_multi_rail_note") or rec.get("_rank_wrap_overflow"):
    build_kw["rank_wrap_overflow"] = True
```

and `adp5052.json` already declares `"_rank_wrap_overflow": true` with a note
recording that it was measured (*"12→8 unrouted, FR ×3, DRC clean, NO HDI"*).
That script's comment also states the regression independently: *"the rank-wrap
regresses the tightly-tuned single-rail bucks"* — which is the `lt8640s` result
below, arrived at from the other direction.

But the keys are `_`-prefixed, so the recipe schema ignores them and
**`build_project()` — the product path and the MCP surface — never honoured
them.** So this change is not a new lever. It promotes a proven script-level
convention into the schema, and `tps56a37` is the cost of the gap.

⚠ **Corrected 2026-09-05 (SR-1405): the previous paragraph here was wrong.**
It said `design/rank_wrapping_2026-06-29.md` — cited by that script, by
`tests/test_rank_wrap.py` and by this note's predecessors — "is not in the
repo". It **is**: added by `8aeb5d9e` (2026-06-29) and on `main` since the
2026-07-03 merge, at exactly the cited path. All four citations resolve, and
its `## Gold-safety — PROVEN by corpus hash` section carries the corpus
byte-identity evidence the test docstring points at (the four byte-identical
overflow boards, and the `b893ef0f` → `d882edeb` placement hashes).

The likely source of the error is
`design/placer_next_session_kickoff_2026-06-28-silk.md`, which described
`8aeb5d9e` as "committed NOT pushed" — true when written, stale since the
merge. That line is corrected in the same change.

So the re-measurement in this note was not forced by a missing document. It
still stands on its own — it measures per-recipe deltas the 06-29 note does not
— but "the evidence was unreadable" is not why it was needed.

## What actually moves it

The lever already exists and is switched off. Enabling `rank_wrap_overflow` —
pack an overflowing side_hint row into radial **ranks** instead of relaxing it
along the edge — fixes the part:

| `tps56a37` vs bare | default | rank-wrap |
|---|---|---|
| placement loop | −24.0 % | **+10.8 %** |
| raw loop | −11.9 % | +3.5 % |
| loop area | −122.2 % | −65.2 % |
| C2 pin→cap | 3.226 mm | **1.333 mm** |

## But it is a trade, not a win — which is why it is opt-in

Corpus census, recipe arm with `rank_wrap_overflow=True`, against the same
baseline:

| recipe | before | rank-wrap | delta |
|---|---|---|---|
| `adp5052` | −8.9 % | **+47.7 %** | **+56.6** |
| `tps56a37` | −24.0 % | **+10.8 %** | **+34.8** |
| `lt8640s` | +28.6 % | **−2.3 %** | **−30.9** |
| `mcu_decoupling_congestion` | +61.3 % | +50.9 % | −10.4 |
| `ams1117`, `lm2662`, `lmr33630`, `lt3045`, `lt8640`, `max38641`, `tlv70033` | — | unchanged | 0 |

**Coverage: 13 of 21 recipes.** The rank-wrap census was stopped on
`tps546c23` — with 17 companions, rank-packing ran >1 h on that single row
against ~1 min on the default path (which is finding 4 below). `tps56a37`'s
number comes from a dedicated single-part run, not the census. The remaining six
are unmeasured, and that does not change the decision: a default flip needs
**zero** regressions, and two are already established. More measurement can only
add regressions or fail to remove the ones found.

Two recipes fixed, two regressed — and `lt8640s` is pushed from **winning to
losing**, which is the same defect this issue exists to remove, just relocated.
A global default flip would therefore trade one broken part for another.

So: **per-recipe opt-in**, mirroring `tight_decaps`.

## Shape of the opt-in

`LayoutRecipe.rank_wrap_overflow` → read in the compiler beside `_tight_decaps` →
stamped on `Constraint.rank_wrap` → the placer gates on
`cfg.rank_wrap_overflow or any(c["a"].rank_wrap for c in hin)`.

The flag rides the **constraint**, not a board parameter, deliberately.
`edge_groups` is keyed by IC ref, so this is genuinely **per-IC**: a board
carrying both a `tps56a37` (wants rank-wrap) and an `lt8640s` (regresses under
it) packs each correctly. A board-global OR would let one recipe's opt-in
silently repack another IC's row — the multi-IC version of the bug being fixed.

The pre-existing board-wide `rank_wrap_overflow=` parameter is untouched, so
every current caller behaves exactly as before.

## What the opt-in actually buys, and what it does not

`tps56a37` through `build_project` with only the library recipe (no explicit
flag), i.e. the shipped path:

| vs bare | before | after |
|---|---|---|
| placement loop | −24.0 % | **+10.8 %** |
| raw loop | −11.9 % | **+3.5 %** |
| loop perimeter | worse | **`perim_improved=True`** |
| `companions_within_budget` | 0/7 | **1/7** (`or_floor` 0 → 2) |
| C2 pin→cap | 3.226 mm | **1.333 mm** (now in budget) |
| **loop area** | −122.2 % | **−65.2 %** |

The defect this issue was filed for is fixed: the recipe no longer ships a worse
hot loop than no recipe. **But the loop AREA is still worse than the bare build
and `loop_compact` is still False** — the recipe wins the 1-D loop and the
perimeter, and loses the enclosed area. So it is *not* strictly dominant, and
whoever picks up the area gap should know the opt-in did not close it.

## An implementation trap worth recording

The placer does not consume `Constraint` directly — `_relative_anchors()`
converts each into a `_RelAnchor`, copying fields explicitly. A new
`Constraint` field therefore reaches the placer as `False` **silently** unless
it is also added to `_RelAnchor` and to that copy. The first version of this
change hit exactly that and was a no-op until
`test_per_recipe_opt_in_wraps_without_the_board_flag` failed and pointed at it —
the same silent-no-op failure mode as the discarded `on_hot_loop` patch, twice in
one issue. Write the behavioural test before believing the wiring.

## What default-on would take

Not "more recipes win than lose". The bar is that **no recipe regresses**, and
getting there needs, in order:

1. **A mechanism for the regressions.** `lt8640s` −30.9 pts is the blocker.
   Rank-wrap trades edge length for radial depth; the hypothesis is that a part
   with few companions on a short edge does better relaxed along the edge than
   stacked outboard. That is only a hypothesis — the same kind that was
   disproven twice above — so it needs the per-companion dump
   (`scratchpad/probe_1372.py` shape) on `lt8640s` before anyone believes it.
2. **A gating predicate computable at placement time.** If the regressions
   correlate with something the placer already knows — companion count, overflow
   magnitude (`need - span`), courtyard aspect ratio, rank count — then the
   choice can be made per edge group automatically and the flag disappears.
   **This is the only version of "default" worth shipping**, and it would also
   subsume the opt-in.
3. **A routed check on the winners.** Every number here is route-free.
   `adp5052` gaining 56 points while growing board depth could cost routability;
   SR-1082 is the precedent where an edge-ring change bought a placement metric and
   cost unconnected nets. Run `autoroute` and count DRC by type on both arms.
4. **A cost measurement.** Rank-wrap is materially slower on large companion
   sets: `tps546c23` (17 companions) ran >8 min under rank-wrap against ~1 min
   on the default path in the same harness. A default that multiplies placement
   time on the biggest recipes needs that number stated, not discovered.
5. **Re-census with the predicate on**, requiring zero regressions.

## Reproduce

```bash
cd kicad_mcp
CENSUS_OUT=before.json .venv/bin/python -u scripts/recipe_margin_census.py
# ... apply the candidate ...
CENSUS_OUT=after.json  .venv/bin/python -u scripts/recipe_margin_census.py
.venv/bin/python scratchpad/diff_census.py before.json after.json
```

`scripts/recipe_margin_census.py` seeds each fixture's own `footprints/*.kicad_mod`;
4 of 21 recipes still fail to build (`bq25622`, `tps25810`, `tps61235` need land
patterns their sibling test modules seed; `ltm4644` raises
`MultiUnitEmissionError`). Those are harness gaps, not recipe defects.
