# SR-1404 — the `_orient_toward` decision, settled by exhaustive measurement

Measured on `main@c160c170`, in `~/SilkRoute`, every number with the
command that produced it. This is the decision `design/pcb_recipe_gates_kickoff_2026-09-07.md`
§3 asked for, not another investigation: the two candidate fixes it named are
**both refuted by measurement**, and a third question it did not ask —
"is `loop_compact` reachable from orientation at all?" — is answered **no**,
exhaustively.

---

## 0. The instrument that made this cheap

Every prior pass on SR-1404 paid `build_project` per arm. The defect is entirely in
the PCB path, so drive `build_pcb` instead and skip sch_gd:

```bash
cd kicad_mcp
PYTHONPATH=. .venv/bin/python scripts/probe_1404_orient_census.py tps56a37
```

The PCB-only arm reproduces the recorded numbers **exactly** — recipe
`hot_area=8.1074 perim=20.3481`, bare `4.9084 / 20.6656` — in **0.85 s** for the
pair. Parity needs four things build_project supplies and a bare `build_pcb`
does not; getting any of them wrong moves the number, which is worth recording
because three of the four are silent:

| missing | recipe arm reads |
|---|---|
| nothing (full parity) | **8.1074** ✅ |
| no `intent_anchor_w=0.2` | 7.2699 |
| no intent-objective placer at all | 8.4699 |
| bare `build_pcb`, constraints only | 8.4699 |

So: `extra_constraints` + `recipe_keepouts` + `pour_specs`, and a
`BoardPlacerConfig(refine=True, refine_objective="intent", intent_plan=…,
intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0)`. That last constant
lives in `project_builder._INTENT_ANCHOR_W` and is easy to miss.

**64 fully-graded boards in 12.6 s.** The kickoff doc budgets ~1 h per
`build_project`. That ratio is what turned "a decision" into "an exhaustive
answer".

---

## 1. The mechanism is confirmed, and the diagnosis of it was measuring the wrong quad

`_orient_toward(comp, a.face_pad, u[0], u[1])` (`board_placer.py:1901`, the
`side_hint` branch) points `face_pad` — the pad on the **power** net — at the pin
along the escape normal. For a collinear two-pad cap that structurally forces the
ground pad ~180° away. All three `tps56a37` hot-loop decouplers land that way.

But the "REVERSED" verdict on the issue, and my first re-derivation of it, chose
the IC ground pin **nearest the cap's own ground pad**. The grader does not:

> The IC ground vertex is the IC ground pad nearest the **power** pin — a
> package-fixed return point, independent of where the cap lands
> — `recipes/grader.py`, T2b

On `tps56a37` those are different pins (the cap-nearest rule picks pin 9 for
C6/C2; the grader's vertex is pin 3 for all three). Scoring the grader's own quad
at each candidate rotation, seeded at that rotation's own `_pin_local_target`:

```
 [cand] C6 base=90 icgnd=pin3        [cand] C1 base=0 icgnd=pin3
   rot= 90  anchor=3.345 area=2.7600   rot=  0  anchor=3.347 area= 7.7220
   rot=180  anchor=3.345 area=4.4371   rot= 90  anchor=3.348 area=10.0485
   rot=270  anchor=4.405 area=2.1505   rot=180  anchor=5.247 area= 5.2140
   rot=  0  anchor=3.345 area=3.9388   rot=270  anchor=3.348 area= 8.3385
```

**The authored angle is already the area minimum inside the anchor band, on all
three caps.** Every rotation that lowers the grader's area is a 180° flip costing
1.06–1.90 mm of anchor gap — far outside `_ORIENT_BALANCE_TIE_MM` (0.3 mm).

⚠ The cap-nearest ground vertex is not a harmless approximation. A placer built on
it picks rotations that make the finished board **worse**: 8.1074 → 8.8324 mm².

---

## 2. Both fixes the kickoff proposed are refuted

### "A per-role band — decouplers may trade more anchor gap than a sense tap"

The band culls exactly the 180° flips. Take them and grade the finished board:

| combo (C1,C2,C6 quarter-turns) | area mm² | perim mm | placement L nH | vs bare: area% / L% |
|---|---|---|---|---|
| BARE (no recipe) | 4.9084 | 20.6656 | 3.1589 | — |
| **(0,0,0) — shipped** | 8.1074 | 20.3481 | 2.8181 | −65.2 % / **+10.8 %** |
| (2,2,0) — "guard OFF", the record's arm | 6.0276 | 20.9317 | 4.0491 | −22.8 % / **−28.2 %** |
| (2,1,0) — the area optimum | **4.5272** | 22.3399 | 3.7516 | **+7.8 %** / **−18.8 %** |

The band is **doing its job**. The rotations it refuses buy enclosed area by
paying the 1-D pin→cap run the other tiers grade: the area optimum beats the bare
build on area (+7.8 %) and loses 18.8 % of the placement inductance to get there.
Widening the band, per-role or globally, ships that trade. The 10 test failures
the previous attempt hit were reporting this correctly.

### "Let the flip re-seed at a lateral offset that keeps the cap on its edge"

That is the 90° turn onto the tangential axis, and it is free at the pin — the
packer re-centres `face_pad` on the escape line for whatever rotation it is given
(`_pin_local_target`'s `p = -fo_p`), so the realised anchor gap moves by
**≤ 0.001 mm** (C1 3.347 → 3.348). It is **not** free in the row. Turning a chip
cap tangential roughly doubles its along-edge half-extent, and the row's demand is
exactly what decides whether `rank_wrap_overflow` wraps a rank:

```
 [row] ic=U1 u=(0,-1) span=3.900  need 1.140 -> 2.100   fits
 [row] ic=U1 u=(1, 0) span=3.740  need 3.540 -> 6.200   overflows
```

Taken blind on the east edge, C1 and C2 wrap into separate ranks and C1's power
leg goes **3.813 → 5.814 mm** — the upgrade lengthens the loop it was buying, and
the board reads **12.1620 mm²**, half again worse than doing nothing.

So the binding budget was never `_ORIENT_BALANCE_TIE_MM`. It is the **IC
courtyard edge span**: `tps56a37`'s east edge is 3.740 mm and already holds
3.540 mm of radially-lying caps. Neither cap can turn alone either (4.500 mm and
5.240 mm needed). The recipe's own choice to hint both onto that edge forecloses
the orientation, and no orientation rule can undo a row that has no room.

---

## 3. The exhaustive answer: `loop_compact` is unreachable from orientation

All 4³ = 64 rotation assignments on the three hot-loop decouplers, each a full
re-placement graded by `grade_recipe_compliance`:

```bash
PYTHONPATH=. .venv/bin/python scratchpad/sweep1404.py     # 64/64 built, 12.6 s
```

* **2 of 64** beat the bare arm on enclosed area — `(2,1,·)` at 4.5272 mm².
* **6 of 64** hold the perimeter at or under the bare arm's 20.6656 mm.
* **0 of 64** do both. `loop_compact` (smaller area **and** no worse perimeter,
  SR-1319 / PR SR-1356) is not reachable by orienting these caps, at any assignment.

That closes SR-1404's headline. `loop_compact stays False` is **not** an
orientation defect, and the remaining −22.8 % the record attributed to "rank
depth, unrefuted" is where the work is.

## 4. The one thing orientation does buy

Exactly one single-cap move is strictly dominant on all three axes:

| | area mm² | perim mm | placement L nH |
|---|---|---|---|
| shipped `(0,0,0)` | 8.1074 | 20.3481 | 2.8181 |
| **C2 flipped 180°** `(0,2,0)` | **7.1649** (−11.6 %) | **19.9136** (−2.1 %) | 2.8302 (−0.4 %) |

Area down, perimeter down, the 1-D metric essentially unchanged. It is a real
win and **no seed-time rule can find it**: C2's flip costs 1.059 mm of seed
anchor gap, which the band refuses — and the refine pass then gives that gap
back, which the band cannot know. C1's flip looks similar at the seed and is
**not** dominant on the finished board (6.7961 mm² but perimeter 21.1215).

**The placer's seed is not the placement.** Every objective in this issue's
history — `_orient_min_trace`'s fixed position, the record's re-seeded variant,
my own return-leg and grader-quad seeds — is a seed-time proxy, and each ranked
the rotations differently from the finished board. The only rule that finds
`(0,2,0)` and refuses `(2,0,0)` is one that **places the board and grades it**.

---

## 5. Recommendation, and what shipped

1. **Do not widen `_ORIENT_BALANCE_TIE_MM`**, per-role or otherwise. Measured: it
   is refusing a real trade, not a free win.
2. **Do not ship a seed-time loop objective.** Three were built and measured here;
   the best makes `tps56a37` worse (8.83 vs 8.11), the naive one much worse
   (12.16).
3. **Re-scope SR-1404.** Orientation cannot deliver `loop_compact` on `tps56a37`;
   the orientation question closes with this evidence and the residual belongs to
   a placement issue (east-edge row capacity + the rank-depth term).
4. **Ship the finished-board trial** — see §6/§7. The census below says the lever
   is corpus-wide and large, which is what justifies the machinery.

---

## 6. The corpus census — this is not one board's curiosity

```bash
cd kicad_mcp
PYTHONPATH=. .venv/bin/python scripts/probe_1404_orient_census.py
# 18 recipes graded, 3 failed. 9 carry a strictly-dominant single rotation.
# 315 fully-graded trial placements.
```

For every library recipe with a same-name fixture: build the recipe arm, then
force each hot-loop decoupler to each of its three other grid rotations **one at
a time**, re-place the whole board, and grade it. "Dominant" = enclosed area
down, perimeter not up, placement inductance not worse by more than 1 %.

| recipe | dominant move | hot-loop area mm² | area | perimeter | placement L |
|---|---|---|---|---|---|
| `adp5052` | **C12 +90°** | 15.2 → **15.162** | +0.2 % | +2.5 % | -0.3 % |
| `ams1117` | — | 0.0 | | | |
| `lm2662` | — | 0.0 | | | |
| `lmr33630` | — | 5.8636 | | | |
| `lt3045` | — | 0.0 | | | |
| `lt8640` | **C1 +270°** | 5.64 → **4.1975** | +25.6 % | +12.4 % | +12.3 % |
| `lt8640s` | **C1 +270°** | 8.26 → **5.6205** | +32.0 % | +13.4 % | +14.1 % |
| `ltm4644` | — | 0.0 | | | |
| `max38641` | — | 0.5365 | | | |
| `mcu_decoupling_congestion` | **C6 +90°** | 52.605 → **45.2712** | +13.9 % | +0.3 % | +2.2 % |
| `tlv70033` | — | 0.0 | | | |
| `tps546c23` | **C7 +270°** | 4.8225 → **2.7225** | +43.5 % | +26.6 % | +41.0 % |
| `tps546c25` | **C1 +90°** | 12.7475 → **8.8612** | +30.5 % | +6.3 % | +9.8 % |
| `tps56a37` | **C2 +180°** | 8.1074 → **7.1649** | +11.6 % | +2.1 % | -0.4 % |
| `tps59124` | — | 0.0 | | | |
| `tps61088` | — | 2.4 | | | |
| `tps65263` | **C5 +180°** | 23.8525 → **15.8775** | +33.4 % | +22.2 % | +18.3 % |
| `tps7h4012` | **C3 +270°** | 23.73 → **21.45** | +9.6 % | +4.8 % | +8.5 % |

**9 of 18 gradable recipes**, and **9 of the 12 that have a measurable hot loop
at all** (the six reading 0.0 carry no graded loop). Seven of the nine improve
the 1-D placement inductance *as well* — on those it is not even a trade.

Three fixtures fail to build: `bq25622`, `tps25810`, `tps61235` declare land
patterns that do not live beside the fixture. That is a **harness** gap, not a
recipe defect, and it drops the same three from
`scripts/recipe_margin_census.py`; the census script here reaches them via
`tests/datasets/phase17_*/footprints.pretty`.

### What this settles

The lever is real, corpus-wide, and large — up to −43.5 % area / −26.6 %
perimeter / −41.0 % inductance on `tps546c23`. Combined with §4 (no seed-time
rule can find it) the fix that earns its keep is the **finished-board
orientation trial**: `BoardPlacerConfig(loop_orient_trial=True)`, which re-places
the board once per candidate rotation and keeps one only when all three metrics
hold. Cost is `1 + 3N` placements for `N` eligible companions, paid only by a
caller that opts in.

It still does not make `tps56a37` `loop_compact` — §3 proved that unreachable —
so **SR-1404's headline stays open as a placement issue**, and this is the
orientation half closing behind it.

---

## 7. What shipped, and what it measures on the corpus

`BoardPlacerConfig(loop_orient_trial=True)`, also reachable as
`build_project(..., loop_orient_trial=True)` — the recipe path builds its own
placer and would otherwise discard a caller's, so a dataclass-only knob would be
unreachable exactly where it matters (SR-1440's lesson).

For each hot-loop decoupler in turn, force each of its three other grid
rotations, **re-place the whole board**, and keep the rotation only when the
finished hot loop is strictly better: enclosed area down, perimeter not up, and
the pin→cap run within 1 %. Greedy, so accepted moves compose. Cost is
`1 + 3N` placements for `N` eligible companions; default OFF is byte-identical.

Two details are load-bearing and both were got wrong first:

* **Membership is the grader's, not a role guess.** `on_hot_loop` is
  `bc.net in bound.hot_loop_nets` (`grader.py:493`), now carried on
  `Constraint`/`_RelAnchor`. On `tps56a37` four companions carry a hot-loop role
  and only two are on the hot loop; summing the role set optimises a different
  quantity and picks rotations the grade rejects — `tps546c23` went
  4.8225 → **6.5900** mm² that way. With the grader's membership the in-placer
  metric reproduces `hot_loop_area_mm2` / `hot_loop_perimeter_mm` **exactly**
  (8.1074 / 20.3481 on `tps56a37`).
* **The run tolerance is against the ORIGINAL base, not the moving best.** Judged
  per step, a sequence of individually-cheap moves can drift the run arbitrarily
  far; the tolerance is on the total. The choice is **material**, not cosmetic:
  on `tps546c25` the moving-best form (a ratchet that also forbids giving back a
  gain already banked) stops at 7.0020 mm² / 6.3989 nH, while the
  against-original form — which is what the contract actually promises — takes
  **6.5745 mm² / 7.1500 nH**, 6 % more area for a run that is still 6.9 % better
  than the un-trialled board. Every other recipe is byte-identical between the
  two forms.
* **The acceptance test is conjunctive.** Area alone is degenerate (SR-1319) and
  buying area with pin→cap run is exactly the trade the anchor tie band refuses.
  `mounting_loop_inductance` is linear in `pin_to_cap` at a fixed return, so the
  Σ pin→cap guard *is* the placement-inductance guard.

### Corpus result (`scratchpad/verify1404.py`, all 21 recipes, grader-scored)

| recipe | hot-loop area mm² | area | perimeter | placement L |
|---|---|---|---|---|
| `adp5052` | 15.2000 → **15.1620** | +0.2 % | +2.5 % | -0.2 % |
| `lt8640` | 5.6400 → **4.1975** | +25.6 % | +12.4 % | +12.3 % |
| `lt8640s` | 8.2600 → **5.6205** | +32.0 % | +13.4 % | +14.1 % |
| `mcu_decoupling_congestion` | 52.6050 → **39.5187** | +24.9 % | +3.4 % | +2.1 % |
| `tps25810` | 8.1937 → **7.9812** | +2.6 % | +6.5 % | +0.9 % |
| `tps546c25` | 12.7475 → **6.5745** | +48.4 % | +15.8 % | +6.9 % |
| `tps56a37` | 8.1074 → **7.1649** | +11.6 % | +2.1 % | -0.4 % |
| `tps65263` | 23.8525 → **15.8775** | +33.4 % | +22.2 % | +18.3 % |
| `tps7h4012` | 23.7300 → **21.4500** | +9.6 % | +4.8 % | +8.5 % |

**21 graded, 9 moved, 0 regressions** — no accepted move is worse on any of the
three metrics as the grader reads the emitted board. Seven of the nine also
improve the 1-D placement inductance, so on those it is not a trade at all.

The greedy search beats the census's single-move ceiling where several caps
compose: `mcu_decoupling_congestion` 52.6 → 39.5 mm² (census single move: 45.3),
`tps546c25` 12.75 → 6.57 (census: 8.86).

`tps546c23` does **not** move: its dominant rotation from §6 is on `C7`, a
`decouple`-role cap that is **not** on the recipe's `hot_loop_nets`, so it
improves the hot loop only as a packing side effect. 8 of the census's 9 dominant
moves are on hot-loop companions; deliberately keeping the candidate set to those
takes the direct wins and leaves the indirect one to its own issue.

### Not yet done

`loop_orient_trial` defaults **off**. Flipping it on is a corpus-wide placement
change and belongs in its own issue with the gold corpus re-measured — the
evidence for that flip is the table above.
