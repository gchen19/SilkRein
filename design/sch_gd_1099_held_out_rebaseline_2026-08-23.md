# Held-out SCORECARD re-baseline — SR-1099 (2026-08-23)

`tests/datasets/held_out/SCORECARD.md` is the only artifact that answers "does
the sch_gd motif solver generalize past its tuning corpus?", and it had been
regenerated exactly once — **2026-07-16, main `404ce2f9`** — with nothing
re-deriving it since. 1069 commits later (SR-987's engine flip, SR-1032/SR-1038
multi-unit emission, SR-878's floor re-frame, SR-984's scorer) it still reported
July's numbers.

This session re-measured all six boards at `f6bdaf93` and recorded the delta.
**It did not land the ratchet** SR-1099 proposed as step 2: the corpus regressed,
and SR-1099's own instruction is not to bless a regression as a baseline. What
the ratchet should look like when it *is* allowed to land is §"The ratchet,
deferred".

Headline: **the emitter got prettier and less correct.** On an apples-to-apples
frame four of six boards improved their legibility lex — and three of six no
longer emit the netlist their spec describes. That is filed as **SR-1125**
(`bug`, `schematic`, `priority:high`).

## Method

Same generator, same entry mode, same inputs as July:

    .venv/bin/python scripts/pcb_to_spec.py validate \
        tests/datasets/held_out/<board>/spec.json \
        --timeout 10800 --entry single --render <board>/render

Four boards at a time on the shared Linux box (load 30-49 from other sessions
throughout), driven by the script's own `_validate_in_subprocess`, so a
hang/OOM on one board would have been a data point rather than a kill of the
run. Total ≈ 2h37m wall, `kit` alone 9410 s.

Three things were pinned before any number was believed.

**1. Tree.** The venv is an editable install pointing at `~/SilkRoute`,
and its finder loses to `sys.path[0]` — which means `import kicad_mcp` from a
worktree ROOT silently resolves submodules out of the *main* checkout. The
driver asserts `kicad_mcp.authoring.sch_gd.glue.__file__` is inside the
worktree before it starts. (`pcb_to_spec.py` self-corrects via
`sys.path.insert(0, _KM_ROOT)`; the guard is what makes that checkable rather
than assumed. The old-scorer control carries the mirror-image assertion — that
the import resolved into the *old* tree — and it fired the first time, which is
the only reason this document is not wrong.)

**2. Inputs.** `git diff 404ce2f9..HEAD -- tests/datasets/held_out/` touches
**only `SCORECARD.md`**. All six `spec.json` files are byte-identical to what
July measured; the test set did not move underneath the measurement.

**3. Entry mode.** The 07-16 card says "`scripts/pcb_to_spec.py validate` per
board" without naming `--entry`. It was reproduced rather than assumed: the
`404ce2f9` tree extracted with `git archive` into a scratch dir and re-run
today with `--entry single` returns

| board | `404ce2f9` tree, today | committed 07-16 row |
|---|---|---|
| `bq25622_planes` | `[0, 0, 7, 12]`, ERC 0, `netlist_ok True` | identical |
| `esp_prog` | `[0, 7, 2, 44]`, ERC 0, `netlist_ok True` | identical |
| `sonde_u` | `[9, 7, 26, 64]`, ERC 0, `netlist_ok True` | identical |
| `interf_u` | `[4, 13, 117, 167]`, ERC 0, `netlist_ok True` | identical |

**Four for four, exactly.** The card was `--entry single`, the emitter is
deterministic, and every number below is anchored to a live re-measurement of
the baseline rather than to a 5-week-old markdown table.

### Why a bare before/after lex diff is not the answer

The lex tuple moved for **two independent reasons**. `boundary_score.py` took 8
commits in the window, and one of them — SR-984 (`460b6d20`, "price label↔label
eclipses; revoke structural demotion for stacked labels") — *deliberately*
re-tiers label defects, moving mass out of `cosmetic:structural_pin_label` up
into `hard`. A board can therefore look catastrophically worse without its emit
having changed at all. `interf_u` is exactly that case: `[4, 13, 117, 167]` →
`[5, 182, 29, 64]` reads like a disaster and is in fact an improvement.

So today's emitted `.kicad_sch` files were **re-scored with the `404ce2f9`
scorer**, giving three frames:

| frame | scorer | emit | what it is |
|---|---|---|---|
| **A** | `404ce2f9` | `404ce2f9` | the committed 07-16 card |
| **B** | `404ce2f9` | today | apples-to-apples — the **emitter / generalization delta** |
| **C** | today | today | what the regenerated card reports |

`A→B` is the generalization signal; `B→C` is the scorer's own re-tiering.
`verification/netlist.py` needs no such correction — it is **byte-identical** to
`404ce2f9`, so any `netlist_ok` movement is purely the emitter.

## The numbers

### Legibility — A→B, the honest frame

| board | A (07-16) | B (new emit, old scorer) | verdict | C (new emit, new scorer) |
|---|---|---|---|---|
| `bq25622_planes` | `[0, 0, 7, 12]` | `[0, 0, 6, 9]` | **better** | `[0, 3, 5, 7]` |
| `esp_prog` | `[0, 7, 2, 44]` | `[0, 6, 0, 42]` | **better** | `[0, 6, 0, 42]` |
| `sonde_u` | `[9, 7, 26, 64]` | `[9, 10, 30, 56]` | **worse** | `[10, 46, 13, 33]` |
| `interf_u` | `[4, 13, 117, 167]` | `[3, 7, 108, 162]` | **better** (all four tiers) | `[5, 182, 29, 64]` |
| `tigard` | `[4, 26, 80, 255]` | `[3, 10, 73, 252]` | **better** (all four tiers) | `[5, 123, 16, 194]` |
| `kit` | `[29, 94, 408, 465]` | `[55, 45, 391, 470]` | **worse** — lethal 29 → 55 | `[63, 299, 272, 324]` |

Four better, two worse. `tigard` (hard 26 → 10) and `interf_u` (better on every
tier) are real wins on boards nothing was tuned against. `kit`'s lethal count
nearly doubling is the one legibility result that is unambiguously bad —
`lethal:wire_over_pin_stub` ×37 and `lethal:wire_through_body` ×11 dominate it,
the SR-200/SR-247 pierce family.

`B→C` is negative on five of six boards, all of it SR-984 doing its job.
`esp_prog` is the control that proves the point: `B` and `C` are identical
there, because it has no stacked labels to re-tier.

### Correctness — scorer-independent, and the reason nothing is ratcheted

| board | ERC err 07-16 → now | `netlist_ok` 07-16 → now | spec / emit partition | failure |
|---|---|---|---|---|
| `bq25622_planes` | 0 → 0 | True → True | — | — |
| `esp_prog` | 0 → 0 | True → True | — | — |
| `sonde_u` | 0 → 0 | True → **False** | 42 / **41** | net **MERGE** (short) |
| `interf_u` | 0 → **1** | True → **False** | 173 / **174** | net **SPLIT** (open) |
| `tigard` | 0 → 0 | True → True | — | — |
| `kit` | 0 → **1** | True → **False** | 278 / **279** | net **SPLIT** (open) |

Named, for the two boards cheap enough to re-probe:

* **`sonde_u`** — spec's 3-pin net `C4.1 R13.2 U1.11` is emitted as part of the
  23-pin ground net (`C1.2 C2.2 … U2.13`), one 26-pin union. A decoupling cap's
  live terminal shorted to ground. **ERC reports 0 errors** — netlist-exactness
  is the only signal that fires.
* **`interf_u`** — spec's 4-pin crystal node `C2.1 R1.2 U9.82 X1.1` is emitted
  as `R1.2 U9.82 X1.1` plus a **1-pin orphan `C2.1`**. The orphan is what raises
  the ERC error.

Both defects sit on a **capacitor's non-ground terminal**, which is the most
useful thing in this document for whoever bisects SR-1125.

**Not an artifact of `--entry single`.** The card runs `_run_once` for
tractability, but `sonde_u` and `interf_u` have 25 parts each — under
`_AUTO_LEVER_MAX_PARTS` (30) — so production `run_on_spec` takes the auto
lever-selection path instead. Measured on `sonde_u`:

| `--entry` | lex | ERC | `netlist_ok` | partition | wall |
|---|---|---|---|---|---|
| `single` (`_run_once`) | `[10, 46, 13, 33]` | 0 | **False** | 42 / 41 | 79.9 s |
| `auto` (`run_on_spec`, production) | `[10, 46, 13, 33]` | 0 | **False** | 42 / 41 | 5921.3 s |

Byte-identical outcome. Selection has no short-free candidate to pick, so
SR-997's short-aware accept gate has nothing to accept — **production ships the
short**. The 74x wall for an identical emit is SR-1062's cost claim reproduced on
a held-out board.

### Cost — and why the July walls are not a baseline

Same code, same board, different day: `interf_u` on the `404ce2f9` tree took
**308 s in July and 1388 s today**. The July card's own header warned its walls
were contended-box numbers; that is a 4.5x spread on an unchanged binary. Only
same-day pairs mean anything:

| board | `404ce2f9` tree today | `f6bdaf93` today | ratio |
|---|---|---|---|
| `bq25622_planes` | 17.9 s | 14.7 s | 0.82x |
| `esp_prog` | 30.1 s | 39.4 s | 1.31x |
| `sonde_u` | 58.3 s | 79.9 s | 1.37x |
| `interf_u` | 1388.5 s | 1089.8 s | 0.78x |

Emit cost is flat within noise. There is no cost regression to chase.

### What held

All six boards still **build**. Paper still resolves A4 / A4 / A4 / A2 / A1 / A0
— identical to July. **Off-sheet is 0 on every board**, so SR-287's closure of the
off-page attractor has held for five weeks and a thousand commits.

## Ship / no-ship

**Step 1 (regenerate + report the delta): shipped.** `SCORECARD.md` now carries
the current numbers, the three-frame delta, and a verdict block.

**Step 2 (the ratchet): not landed.** Two independent reasons.

**1. The numbers are a regression.** SR-1099 says it explicitly. A baseline
recorded today would encode `sonde_u`'s shorted net and `kit`'s doubled lethal
count as "expected", which is the exact failure the issue was filed to prevent.

**2. The corpus README forbids this artifact, and that conflict is a decision,
not a commit.** `tests/datasets/held_out/README.md`'s HARD RULE reads:

> Never use a held-out fixture to tune a lever, pick a threshold, or record a
> golden. **No `emit_golden`, no `selection_golden`, no score floor**, no lever
> trigger may reference anything under `held_out/`. […] Regression tests here
> may assert only *extraction* invariants (part/net counts) and may *report*
> solver behavior — they must not gate it.

A ratchet is a score floor. The rule exists because a held-out set that gates CI
gets optimized against, and the generalization signal dies the moment it does.
SR-1099 and the README are each right about their own concern and cannot both be
satisfied by the obvious implementation. That wants a `needs-decision` before
code, not after.

### The ratchet, deferred — the shape it should take

SR-986's demo-regen canary (`tests/test_demo_regen_canary.py` +
`tests/goldens/demo_regen/baseline.json`, `94ed862c`) is the working precedent
and already solves the harder half:

* netlist **partition equivalence** — pin-set partitions, never name-string
  compares — as a cell separate from the lex;
* exact-gate the clean cells (`partitions_matched`, `erc_error_count`), ratchet
  the dirty ones, and file the known-wrong ones as their own `priority:high`
  issue rather than gating them at zero (exactly how SR-1032 was handled);
* a module docstring that adjudicates every deliberate rise by naming what got
  better in exchange (SR-986's SR-1042 paragraph is the model).

Two things SR-986 did not have to solve, that this corpus does:

* **Cost.** SR-986's canary is ~2.3 s. This corpus is **2h37m at four-way
  parallelism**, and `kit` alone is 9410 s. That is a `nightly-heavy.yml` job of
  its own — never the PR lane, and probably not `nightly.yml` either (its
  `slow-regression` matrix is already ~8h35m on the single Linux box, and SR-810
  is open on that lane never completing). The tractable first slice is a
  **subset lane**: the four boards under 30 parts cost ~20 min together, and two
  of the three netlist breaks are in that subset.
* **Frame.** The card measures `--entry single`. Production ships
  `run_on_spec`, which for ≤ 30 parts runs auto lever selection instead — that
  is **four of the six boards**. Keeping `single` is right for continuity with
  July, but a *gate* should measure what users receive. SR-878 hit the same
  problem on the legibility floor and resolved it by deriving the frame at test
  time; the same answer applies here. Note the `sonde_u` measurement above shows
  the two frames agree on the netlist verdict, so the subset lane can start on
  `single` and move without invalidating itself.

## Reproducing

The scratch driver, the old-scorer control and the per-board cards are
session-local, and none of it is load-bearing: the measurement is
`scripts/pcb_to_spec.py validate` per board, and the control is
`corpus_render.diagnose` from a `git archive 404ce2f9` extraction pointed at
today's persisted `render/spec.kicad_sch`. Both are three-line scripts around
existing repo functions, which is the point — the numbers are comparable to
July's precisely because nothing new measures them.
