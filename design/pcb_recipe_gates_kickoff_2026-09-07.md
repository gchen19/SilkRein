# PCB recipes, placement and the anti-Goodhart grader — kickoff, 2026-09-07

Companion to `design/sch_gd_testing_kickoff_2026-09-06.md`, which found the same
thing one day earlier on the schematic side. Everything below is measured on
`main` at `4eab24d1`/`b2c42379`, with the command that produced it.

---

## 1. The finding that should reframe the next session

**Every headline defect in this arc was a measurement artifact or a guard scoped
too narrowly. Not one was the code the issue accused.**

| issue | what it was filed as | what it actually was |
|---|---|---|
| SR-1148 ✅ | a lever regression (rescue stopped composing) | a `<=` guard passing on a TIE; SR-622 improved the BASELINE and the tie became a visible regression. Recipe arm byte-identical either side. |
| SR-1323 ✅ | a stale threshold | a RATIO gate falling because SR-1230 improved its control by 63 %. Recipe arm 3.7065 nH on both sides. |
| SR-1347 ✅ | "the recipe is 39.8 % WORSE than no recipe" | the grader charged a stitched board its MEASURED return and credited an unstitched one a 0.5 mm constant. Arms never comparable. |
| SR-1349 ❌ | (mine) "bq25622 ships a 16 % worse hot loop" | the same artifact. **Retracted**; `return_path_comparable=False`, recipe wins on the terms placement controls. |
| SR-1390 ✅ | a flag pin landing ON a foreign pin | pins 12.7 mm apart. The real merge was two power-symbol stubs sharing a vertex — and the guard against it **already existed**, gated behind a cosmetic lever. |
| SR-1463 ✅/🚩 | "2 of 4 shorts are the SW escape stub" | `TRACK shorts: 0` on current main. All four are the declared land. The escape defect is real but LATENT. |

Two lessons, both cheap to apply:

1. **A direction flipping is usually the metric lying; a magnitude falling is
   usually the gate shape.** SR-1347 and SR-1349 were both "the recipe is worse" and
   both were the grader. SR-1323 and SR-1310 were both "the margin shrank" and both
   were the control improving. Check `return_path_comparable` and the provenance
   pair *before* touching a threshold — it is the cheaper and more often correct
   diagnosis.
2. **When a guard looks missing, grep for it before writing it.** Three times in
   this arc the machinery existed and was simply unreachable: SR-1390's elbow
   behind `avoid_pin_raking`, SR-1404's tie-break behind the explicit-`offset`
   branch, SR-1323's `_orient_min_trace` behind a fixed-position assumption. The
   fix was reaching it, not writing it.

---

## 2. 🚩 SR-1463 — blocked on DATA, and nothing else will move it

`tps546c23` ships **four pad-to-pad shorts before any router runs**. Reproduce:

```bash
cd kicad_mcp && .venv/bin/python kicad_mcp/scripts/repro_tps546c23_preroute_shorts.py /tmp/out
#  PAD-TO-PAD shorts (footprint):  4    VOUT/SW, SW/VOUT, SW/GND, GND/VIN
#  TRACK shorts (the SW escape):   0
```

All four are LQFN-40_RVF corner pairs. SR-1275 did **not** leave this unfinished —
`2a5233fc` deliberately reverted its own geometry fix after measuring that the
land cannot be made manufacturable at the extracted dimensions:

    0.225 mm between the column pad EDGE and the row pad CENTRE
    clearance 0.127 mm  ->  max corner pad length 0.196 mm   (the fix used 0.45)

and its correction broke placement besides (boot-cap clip stopped firing, R8
stranded 7.8 mm). The land is declared in `_KNOWN_OVERLAPPING` with a gate
(`test_the_declared_overlap_is_still_real`) so it cannot outlive the defect.

**The only thing that closes SR-1463 is obtaining TI's land-pattern table for
LQFN-40_RVF** (or an authoritative land for the TPS546C23) and re-deriving the
four corner pads from it. Do not re-attempt the geometry from the datasheet's
numbers — that is a measured dead end, twice over.

⚠ Until then, **no routing residual measured on tps546c23 means anything**, and
that includes SR-297, SR-308 and SR-1154's FR ×3 plan.

---

## 3. 🚩 SR-1404 — the fix works; the placer's own budget forbids it. A DECISION.

`tps56a37`'s recipe encloses more loop area than a build with **no recipe at
all**. Cause is not rank depth (the issue's hypothesis, refuted): **the recipe
places its decouplers REVERSED** — power pad nearer the IC ground pin than the
ground pad.

Three arms, measured (`kicad_mcp/scripts/probe_recipe_cap_orientation.py`, public API only):

| arm | hot_area mm² | perim mm | hot-loop caps |
|---|---|---|---|
| baseline (`main`) | 8.1074 | 20.3481 | C1 REV, C2 REV, C6 REV |
| anchor guard **ON** | 7.8111 | 20.0568 | C1 REV, C2 REV, C6 REV |
| anchor guard **OFF** | **6.0276** | 20.9317 | **all ok** |
| bare (no recipe) | 4.9084 | 20.6656 | C3 REV, C6 REV |

**The rotation that orients the ground pad correctly costs more than
`_ORIENT_BALANCE_TIE_MM` (0.3 mm) on the anchor gap.** Enforce the budget and the
flip is culled (37 tests green, caps stay reversed). Relax it and every cap
orients correctly for a 25.7 % area win — and **10 tests fail**, with parts
migrating off their datasheet edges (`C1: want N got NE`, side-fidelity floor
0.93 → 0.875).

Anchor proximity and ground-return orientation are in direct conflict on this
board, and the placer has no way to express *"flip, but stay on this edge"*.

**What needs deciding** — and it is not "widen the band"; 0.3 mm is a corpus-wide
constant with a written rationale, and fitting it to one fixture is the shape
SR-1319 and SR-1323 both warn about. The honest forms:

* a per-role band (decouplers may trade more anchor gap than a sense tap), or
* letting the flip re-seed at a lateral offset that keeps the cap on its edge.

Both are bigger than SR-1404. **Two numbers constrain whoever takes it:**

* orientation is only **~⅔** of the excess area — the residual −22.8 % is *not*
  orientation, and the rank-depth hypothesis survives for that part;
* correcting orientation makes the **perimeter worse** (20.35 → 20.93, above
  bare's 20.67), and `loop_compact` wants smaller area **and** no worse
  perimeter. An area-only fix still fails.

---

## 4. Open, smaller

* **SR-1274** — `label_outward_justify` buys 4 `label_over_pin_text` by paying 2
  `wire_over_pin`; the 2 were always in its output, SR-622 only made them visible.
  Claimed and expired once. Note for SR-247's enrollment: `legibility_measure`
  does **not** carry the wire-on-pin family, so it reads this flip as a pure win.
* **SR-1487 landed** (`4eab24d1`): the SW escape now verifies its run and declines
  when nothing clears. It was applied outside its documented scope — the
  docstring says "inductor roughly off one pad edge (boost/Fig-39)" and
  tps546c23 puts the inductor across the package, so 18 candidates are all
  blocked. Latent defect fixed; the shorting board is not.

---

## 5. Traps this arc actually paid for

* **A filed reproduction is a claim about a COMMIT.** SR-1463's "SW escape crosses
  pad 13" was true at `705233aa` and false at `beff1e7d`, two days later. Re-run
  the repro before designing against it.
* **`does NOT close #N` closes #N.** GitHub's parser reads `close SR-1463` and
  ignores the negation. SR-1463 auto-closed on the SR-1487 merge and had to be
  reopened. Write "does not resolve" / "re-scoped".
* **A probe that reads grader internals rots silently.** SR-1404's predecessor
  probe imports `_ic_pads_on_net` / `_ref_ground_net`; after SR-1347/SR-1351/SR-1319 it
  exits finding nothing and prints no error. Prefer the public API
  (`grade_recipe_compliance`, `compare_grades`, `_parse_pcb`).
* **Build once, iterate against the board.** `build_project` on tps546c23 costs
  **~1 h** (sch_gd lever selection). Regenerating just the escape against an
  existing `.kicad_pcb` costs seconds — `kicad_mcp/scripts/probe_sw_escape_clearance.py`.
* **`claim.py --adopt --force` is not enough** when a local worktree holds work:
  the *reap* keeps the record (`kept (local work: …)`) and adopt then sees it
  held. Add `--ignore-local-holders`. Preserve the holder's diff first.
* **The lint ratchet is whack-a-mole on a new helper**: B905 → RUF007 →
  PLR0915/UP037 → I001 → E731 → F821, five rounds. What resolved it was
  extracting a real function, which the code wanted anyway. Budget for it.

---

## 6. Instruments left behind

Both public-API only, both survive grader refactors:

* `escape_probe.py` — regenerate `generate_sw_escape` against any board and name
  every foreign pad its segments cross. Seconds.
* `orient1404.py` — build both arms of a recipe/bare pair, report per-cap
  ground-pad orientation and the grader's area/`loop_compact` verdict.

Committed alongside this doc, so the next session does not rebuild them:

* `kicad_mcp/scripts/probe_sw_escape_clearance.py`
* `kicad_mcp/scripts/probe_recipe_cap_orientation.py`
* `kicad_mcp/scripts/repro_tps546c23_preroute_shorts.py`
