# Placement portfolio — the measurement behind SR-1453 (2026-09-06)

**Question.** `refine_seed` never produced a second placement on any fast gold
(the mechanism split is on SR-1453: an empty move set, a search that converges from
any seed, or a search that accepts nothing). Does a *portfolio* — seeded legal
perturbations of the emitted placement, deduplicated, pruned to a diverse slate,
grade-floored, probe-routed — give a selector anything to choose from, and is
the choice worth its cost? (The issue's step 3.)

**Instrument.** `kicad_mcp.authoring.pcb.placement_portfolio.build_portfolio`
(this branch), `k=8`, `seed=0`, `oversample=3` (24 proposals), jitter cap 1.0 mm on a
0.1 mm grid, 90° turns of two-pad parts, same-footprint swaps; the recipe's IC
locked; legality = `kicad-cli pcb drc` in place adds no ERROR the input did not
carry; grade floor = `placement_mean` ≥ input − 0.02; probe = KRT 0.22.0
(`--escalation board`, refilled, DRC in place) → M5 key `(unconnected, DRC
errors, vias, track mm)`. Boards: the `build_project` output of each gold from the
morning bench's work dir (`design/router_bench/2026-09-06.md` §2 step 1), i.e. the
placed board with its recipe copper stamped, before escapes. **Rows:**
`placement_portfolio_1453_2026-09-06.jsonl` (both passes: pad-count locks only,
then the recipe IC locked — the second is the one reported).

## Result (IC locked)

| board | movable | generated | legal | unique poses | slate | router-separated | input key | best key | grade input → best | secs |
|---|---|---|---|---|---|---|---|---|---|---|
| lmr33630 | 9 (U1 locked) | 24 | 8 | **10** | 8 | **8** | (0u, 0e, 21v, 44.42 mm) | input | 0.987 → 0.987 | 111.5 |
| tps25810 | 5 (U1 locked) | 24 | 10 | **10** | 8 | **8** | (0u, 0e, 25v, 25.08 mm) | **(0u, 0e, 23v, 31.62 mm)** | 1.0 → 1.0 | 98.4 |
| max38641 | 6 (U1 locked) | 24 | 9 | **11** | 8 | **7** | (0u, 0e, 10v, 31.35 mm) | **(0u, 0e, 7v, 43.27 mm)** | 0.9529 → 0.9529 | 95.4 |
| tps61235 | 7 (U1 locked) | 24 | 10 | **11** | 8 | **5** | (0u, 4e, 13v, 44.06 mm) | **(0u, 0e, 10v, 55.22 mm)** | 0.9644 → 0.9786 | 193.3 |

Where seeds 0–2 gave **one** pose per board, the portfolio gives 10–11 unique
legal ones from 24 proposals (8–10 survive legality; the rest are caught by
KiCad's DRC — clearance and copper-to-hole grazes from a jittered cap, pad
shorts from a swap), and the router **separates** 5–8 of each 8-slate.

- **tps61235 — a real win.** The input routes with 4 DRC errors (3 `hole_clearance`
  + 1 pre-existing `clearance`) on 13 vias; candidate 2 routes with **0 errors on
  10 vias**, and its recipe grade is *higher* (0.9644 → 0.9786). Cost: +11 mm of
  track. This is the board the June and September benches both flagged for KRT's
  copper-to-hole grazes (SR-1455) — a 1 mm nudge of a passive removes them entirely.
- **tps25810, max38641 — vias, not floor.** Every candidate routes clean; the pick
  saves 2 and 3 vias for 6.5 and 12 mm more track (the M5 key's own tie-break
  order — vias before length — which is the SR-1045 ledger's convention). Whether that
  trade is wanted is a key-design question, not a portfolio one.
- **lmr33630 — the input is already best.** 8 distinct keys on the slate, all
  floor 0; the input has the fewest vias. "Keep what I have" won, as a first-class
  outcome.

Cost: 24 DRC legality checks (~1–2 s each) + 8 KRT probes (5–35 s each) ≈ 2–4 min
per board here (`secs` above, under a loaded box), against the seed sweep's
`n_seeds` full builds that produced one placement.

## Decision (step 3)

Selection is worth its cost **when the key it selects on is one the caller
wants**: on the M5 key it removed every DRC error on the one board that had
any, and traded track for vias on two. It ships **opt-in** —
`place_best_by_rules(portfolio_k=8)` runs the pass over the seed winner and
adopts a candidate only on a strictly lower M5 key, recording the pass
(`best.portfolio`) either way — because the vias-for-track trade is not
obviously right for every board, and because the probe is KRT's route (the
production engine for a `krt`/`best` autoroute, not for a plain-FR one; the
oracle is router-specific, `design/routing_placement_strategy_2026-09-06.md` §3).

## What was NOT measured

- Freerouting on the slate (the shared FR slot; the KRT key is the ranking).
- `k` and the jitter cap were not swept; 24 proposals is one point.
- Boards with recipe copper attached to movable parts (hot-loop wiring) were
  perturbed with that copper left in place; KiCad's legality DRC caught the
  shorts that made, which is why `legal` < `generated`.
- The tps61235 "zero accepted moves" mechanism (SR-1453 case 3) is still
  unexplained; the portfolio sidesteps it rather than diagnosing it.

## Correction (#1028, 2026-12-28)

The candidates above that turned a part, or swapped two parts of different rotation, were
written with the pads at their old angle: the pads' positions turned, their outlines did
not. So those candidates were checked, graded and routed with pads the part does not have,
and the winner could be one of them. The writer now turns pads and texts as KiCad does.
The table above is left as it was measured; its input boards are not in the repository, so
it cannot be corrected.

What the fault was worth, on today's builds: the same proposals (`k=8`, `seed=0`, U1 locked)
written the old way and the new way, routed by KRT 0.25.2. The boards are
`build_project(schematic=False, place_board=True, generate_pours=True)`, so their keys are not
comparable with the ones above. tps25810 needs a vendor symbol that is not in this
repository and was not run.

| board | candidates checked | with a wrong outline before | legal, old → new | keys that moved (of 7 routed besides the input) | best, old and new |
|---|---|---|---|---|---|
| lmr33630 | 20 | 6 | 10 → 10 | L1 turned: (**2u**, 0e, 29v, 29.57 mm) → (**0u**, 0e, 29v, 34.46 mm); R2 and R1 swapped: 39.51 → 39.55 mm | R2 turned |
| max38641 | 18 | 8 | 9 → 9 | none | C3 turned |
| tps61235 | 21 | 7 | 8 → 8 | R7 turned: 55.59 → 55.64 mm | R1 and R7 swapped |

No legality verdict, grade or winner moved. Most of the pads concerned are 0.54 x 0.64 mm or
1.2 x 1.4 mm, so the wrong outline was off by 0.05 to 0.1 mm a side; the inductor's are
1.25 x 1.8 mm, and there it cost two nets. On lmr33630 and max38641 the winner itself had a
wrong outline before.

## Re-run

```bash
cd kicad_mcp   # from a worktree with the KRT submodule built
PYTHONPATH=$PWD .venv/bin/python - <<'PY'
from kicad_mcp.authoring.pcb.placement_portfolio import build_portfolio
r = build_portfolio("<placed>.kicad_pcb", spec_dict, "tps61235", k=8, seed=0, lock_refs=["U1"])
print(r.unique_poses, r.router_separated, r.slate, [c.m5_key for c in r.candidates if c.m5_key])
PY
```
