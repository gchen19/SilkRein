# SR-1015 — power-flow anchors: measured, shipped OPT-IN, default unchanged

**Date:** 2026-08-23 · **Issue:** SR-1015 (lane F of epic SR-1009) ·
**Predecessor:** `design/pack_order_sweep_1013_2026-08-21.md`

## The gap

Both placement kickoffs name the same residual as *structural*: which-IC-edge /
which-end-is-upstream arrangement. The `datasheet_ref` figure-anchor path was
the attempt to supply it, and it supplies it to **1 of 29** library recipes —
which SR-1011 then measured firing on **0**, because `intent_ref` preempts it.

The circuit carries the same information on every board. This lane derives it.

## Negative finding first: `build_power_tree` cannot be the source

The obvious source is `analysis/power_tree.py`. Measured on the 21
hand-authored corpus specs, it is **degenerate on the authoring path**:

* it keys everything off `graph.pin_function(ref, pin)`, and an authored
  `CircuitSpec` has no pin-function metadata — `circuit_to_netgraph` writes
  `pinfunction=None` by construction. On **0 of 21** corpus boards does any
  detected regulator carry a single `power_in`/`power_out` pin, so no rail ever
  gets a `source_component` and on **21 of 21** boards *every* power rail is
  reported as a top-level source — i.e. the tree has no ordering at all;
* its `REGULATOR_VALUE_PATTERNS` also misses the corpus's own parts —
  `LMR33630` (`LM\d{3,}` wants digits straight after `LM`), `TPS59124` (only
  TPS2/6/7/22/25 listed), `ADP5052` (`AP\d{4,}`). **11 of 21** corpus boards
  detect 0 regulators at all.

A second dead signal found on the way: the cascade already has a signal-flow
ordering (`_cluster_order`), but it needs `net.direction == "out"` + `net.driver`,
and **no corpus spec carries either** — so it is a no-op on 24/24 boards. It is
doubly dead, because `_group_clusters` puts every corpus board in **one**
cluster (`misc`), so there is nothing for it to order.

That last fact is what picked the seam.

## The seam

On a single-cluster board the *global* arrangement decision is the shelf-pack
**sequence** in `_pack_cluster` — the knob SR-1013 already parameterised as
`pack_order`. So the lever is a sixth key:

```python
BoardPlacerConfig(pack_order="power_flow")
```

`kicad_mcp/authoring/pcb/power_flow.py` derives a per-part **flow rank** in
`[0, 1]` from net names + the non-ground bipartite topology
(`rank = d_src / (d_src + d_snk)`, hop distances to the nearest source / sink
rail). The shelf pack fills left→right, so an *ascending* rank lays the board
out upstream→downstream; height breaks ties inside one flow depth. The same
rank orders the force-directed grid seed (`_grid_init`), so one knob means one
thing on both placement strategies (issue slice 2).

No recipe, no figure, no hand reference is read (`test_derivation_reads_no_recipe_and_no_figure`).
A circuit with no derivable flow reports `ok=False` **with the reason** and
falls back to `height` — coordinates unchanged, not reordered on a guess.

The rank reads correctly electrically: on lmr33630, `C1 0.25 < U1 0.33 <
L1 0.67 < C5 0.75` — input cap, IC, inductor, output caps.

## Result 1 — wirelength: uniform, large, no losses

Bare `place_board`, 24 corpus + gallery boards (SR-1013's exact methodology):

| board | parts | flow | height | width (SR-1013) | power_flow | Δ HPWL | rule compliance |
|---|---:|:--:|---:|---:|---:|---:|---|
| adp5052 | 34 | yes | 550.35 | 550.35 | **329.08** | -40.2 % | 0.723 → 0.702 |
| ams1117 | 3 | yes | 26.57 | 26.57 | **23.82** | -10.3 % | 0.998 → 0.998 |
| bq25622 | 12 | yes | 160.77 | 137.48 | **92.72** | -42.3 % | 0.971 → 0.971 |
| lm2662 | 4 | yes | 29.24 | 29.24 | **26.05** | -10.9 % | 1.000 → 1.000 |
| lmr33630 | 10 | yes | 67.49 | 67.49 | **42.75** | -36.7 % | 0.987 → 0.987 |
| lt3045 | 9 | yes | 61.47 | 61.47 | **42.18** | -31.4 % | 0.798 → 0.803 |
| lt7826 | 11 | **no** | 111.81 | 111.81 | 111.81 | +0.0 % | 0.670 → 0.670 |
| lt8640 | 13 | yes | 96.40 | 96.40 | **52.15** | -45.9 % | 0.780 → 0.782 |
| lt8640s | 13 | yes | 90.76 | 90.76 | **53.99** | -40.5 % | 0.836 → 0.777 |
| ltm4644 | 14 | yes | 153.52 | 153.52 | **87.79** | -42.8 % | — |
| max38641 | 7 | yes | 52.09 | 41.26 | **32.23** | -38.1 % | 0.934 → 0.954 |
| mcu_decoupling_congestion | 17 | **no** | 103.33 | 103.33 | 103.33 | +0.0 % | — |
| stm32l451 | 8 | **no** | 30.74 | 30.74 | 30.74 | +0.0 % | 0.841 → 0.841 |
| tlv70033 | 4 | yes | 27.38 | 27.38 | **17.95** | -34.5 % | 0.887 → 0.887 |
| tps22917 | 6 | yes | 40.00 | 40.00 | **34.50** | -13.8 % | 0.625 → 0.625 |
| tps25810 | 6 | yes | 85.78 | 65.87 | **41.27** | -51.9 % | 1.000 → 1.000 |
| tps546c23 | 18 | yes | 338.30 | 338.30 | **184.40** | -45.5 % | 0.596 → 0.584 |
| tps546c25 | 23 | yes | 348.85 | 299.16 | **188.12** | -46.1 % | 0.814 → 0.829 |
| tps56a37 | 12 | yes | 105.70 | 110.99 | **55.96** | -47.1 % | 0.668 → 0.787 |
| tps59124 | 24 | yes | 333.55 | 423.85 | **233.42** | -30.0 % | 0.541 → 0.540 |
| tps61088 | 14 | yes | 144.31 | 138.20 | **92.36** | -36.0 % | 0.873 → 0.856 |
| tps61235 | 11 | yes | 59.24 | 47.36 | **35.57** | -39.9 % | 1.000 → 1.000 |
| tps65263 | 31 | yes | 510.13 | 510.13 | **370.71** | -27.3 % | 0.647 → 0.636 |
| tps7h4012 | 15 | yes | 165.04 | 165.04 | **107.46** | -34.9 % | 0.908 → 0.922 |
| **TOTAL** | | | **3692.83** | 3666.71 | **2390.34** | **−35.3 %** | |

**21 wins (−10.3 % … −51.9 %), 3 exact ties, 0 losses**, every arm clean on all
four hard tiers. The 3 ties are exactly the 3 boards with no derivable flow —
the fallback firing, not a coincidence.

It also differs from SR-1013's `width` in the way that matters: `width` is
board-dependent **with both signs** and its largest single effect is a **+27.1 %
regression on tps59124**. `power_flow` **wins −30.0 % on tps59124**.

## Result 2 — the rule gate is FLAT. The HPWL win does not translate.

Same boards through `build_project` with the recipe bound, scored by the
rule-primary gate (`score_layout_considerations`, SR-1010/SR-1014):

* **mean `placement_mean` 0.8226 → 0.8250 (+0.0024)** over 22 gradeable boards;
* **6 better, 10 tie, 6 worse**;
* best: tps56a37 **+0.1194** (3 rule misses → 2); worst: lt8640s **−0.0594**
  (0 misses → 1, a `decouple`).

The reason is structural: on a recipe build the companion anchors snap the caps
to their IC pins regardless of the pack sequence, and almost every
`layout_considerations` rule is *local* (decouple distance, loop inductance,
isolation). The pack order moves the *global* arrangement, which is the thing
HPWL measures and the rule gate does not.

**This is the PR SR-297 / SR-1013 lesson landing again**: a −35 % win in the
objective the lever optimises bought ≈0 in the gate the boards are actually
judged by.

## Result 3 — toys

| toy | | height | power_flow |
|---|---|---|---|
| T4 `which_edge` | known answer | ok | ok |
| | VIN pad → J1 | 15.044 mm | **6.205 mm** |
| | 180°-flip sabotage arm | REJECTED | REJECTED |
| T6 `chain_pack` | known answer | NO | NO (near-miss) |
| | `chain_hpwl` | 54.58 | **33.68** (−38.3 %) |
| | projection inversions | 2 | **1** |
| T1/T2/T3/T9 (recipe toys) | HPWL | — | **+4.8 … +10.5 % WORSE** |
| | rule compliance | — | **−0.014 … −0.064 WORSE** |

T4 is the kickoff's named validation target for this lane and it holds: the
IC's VIN-side pads face the input header, and the distance more than halves.
T6's derived rank is *exactly* monotone R1…R6; the single remaining 0.31 mm
projection inversion is a shelf-wrap artefact, so the toy is a near-miss, not a
pass — recorded as such rather than tuned to.

The recipe toys are the honest cost: a global flow order slightly *hurts* small
boards whose quality is entirely local.

## Default-path safety

* **19 default builds byte-identical** (9 gold-corpus recipe boards + all 10
  toys, sha256 of the emitted `.kicad_pcb`) against merge-base `03ccb136`.
  Reproduce: `scratchpad/hash1015.py` in each tree, `diff` the JSON.
* `scripts/pcb_bench.py --ratchet` green — all 10 ledger rows `ok`.
* The flow is not even *computed* unless `pack_order == "power_flow"`
  (`test_default_path_never_computes_the_flow`).

## Decision

**Ships OPT-IN. The default stays `height`.**

The issue's own acceptance says "opt-in until a separate default-ON decision",
and the standing bar for a placement lever is **FR ×3 controlled-interleaved at
FANOUT=0** — which this session did **not** run (Freerouting is a shared
resource on this box and another session may hold it; the user's standing rule
forbids concurrent FR). On the evidence that *was* gathered, the case for a
default flip is *not* made: the rule gate is flat and the recipe toys regress.

What would settle it, in order:

1. FR ×3 interleaved, FANOUT=0, on the frontier set (tps59124, tps546c23,
   tps65263, adp5052) — the boards where the HPWL delta is largest. tps59124 is
   ~51 min/run, so its A/B is ≈5 h; the other three are cheaper.
2. The issue's slice 4 — does the derived anchor reproduce `tps61235_fig39` on
   tps61235_2layer, the one board where a figure anchor also exists? **Not run**
   (that recipe has no corpus spec of its own).
3. `place_best_by_*` candidate diversity: `power_flow` is a far better
   diversity axis than `width` (uniform sign, big deltas), which is exactly
   SR-1013 slice 4 / SR-1012's selector.

## Reproduce

- HPWL sweep: `kicad_mcp/scratchpad/sweep1015.py` → `sweep1015.json`
- rule-gate A/B: `kicad_mcp/scratchpad/sweep1015_cons.py` → `sweep1015_cons.json`
- byte-identity: `kicad_mcp/scratchpad/hash1015.py` (run in both trees, diff)
- toys: `tests/test_power_flow_anchors.py`, `scripts/pcb_bench.py --ratchet`

## Deliberately unmeasured

**Every routing number.** No Freerouting arm was run, so nothing here says the
shorter boards route better — SR-1013 demonstrated a −20.8 % HPWL win buying
exactly zero FR improvement on max38641.
