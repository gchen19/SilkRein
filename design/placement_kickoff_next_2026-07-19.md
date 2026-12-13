# PCB placement lane — next-session kickoff (2026-07-19)

> **Status 2026-08-22 — superseded.** The placement lane now runs under epic
> SR-1009; its live state and ranked queue are in
> `design/pcb_placement_kickoff_next_2026-08-22.md`. Lane A (SR-157) below stays
> `deferred`; lane B (hand golds) is still the highest-value data investment.

**Written after:** the 2026-07-18/19 kickoff execution
(`design/pcb_placement_next_kickoff_2026-07-18.md`). Lanes A (SR-308) and E
(SR-103) shipped and merged; lane-B seeds are in place. This doc is the ranked
queue for what's left, with the measured evidence each item stands on.

## What shipped 2026-07-18/19 (context)

- **SR-308 routability-aware selection → PR SR-321 (merged).** KRT-as-arbiter is
  **measured-dead** for candidate selection (it inverts on tps546c23, is blind
  on tps59124 — see `design/routability_selection_308_2026-07-18.md`). The
  live path is a plain-FR probe arbiter: `select_by_routability=True|"fr"` on
  `place_best_by_rules` / `place_best_by_topology` (opt-in, default OFF,
  default path byte-identical); `"krt"` kept for research only. Slice-2
  acceptance met: ×3 interleaved FR A/B, selector picks the keep arm 12/12.
- **SR-103 netlist corruption → PR SR-347 (merged, SR-103 CLOSED).** The tps59124
  V5IN↔GND short was a **label-kidnap** in `legibility_refine._translate_cap`:
  a proximity-only label drag stole a foreign pin's label onto a nudged cap's
  tip. Fixed by net-guarding the drag. tps59124 netlist-equivalence is now a
  standing gate (un-deselected).
- **Lane B seeds → PR SR-350 (merged).** All 4 frontier boards now carry
  `good_placement_wip.*` seeds ready to hand-place.

## Ranked lanes

### A. SR-157 — solar_charger net-aware placement — **START HERE (measured, direction chosen)**
The one remaining item with a fully-measured verdict and a picked direction.
`design/pcb_placement_next_kickoff_2026-07-18.md` lane D + the 2026-07-18
partition sweep (issue SR-157 comment, script attached) established:

- **Forcing `n_subsystems=2` is most of the problem.** Letting Louvain pick
  its natural K (5 sheets) — zero placer changes — cuts audit body-overlap
  pairs **18→6 (−67%)** and >100 mm net spans **61→17 (−72%)**, halving p50
  span (167→74 mm).
- **Cross-sheet nets grow 9→24** at natural K — the population that *should*
  become hierarchical/global labels (the xfail's named prereq).

**Implementation slice:**
1. Default the solar-class multi-sheet path to natural-K partitioning
   (`infer_and_partition_subsystems_to_sheets(n_subsystems=None)`), or
   sweep-and-pick by audit overlap count. The call site is
   `authoring/sch/partition.py:147`; the harness that measures it is the
   `test_solar_charger_label_drop_crosses_80pct` extraction in
   `tests/test_trace_tighten_root_rail.py`.
2. Add 2-sheet-net → hierarchical `net_style` promotion (the xfail explicitly
   names `net_style` defaulting to `"global"` as blocker (a): the root-sheet
   rail-label loop is a no-op without it).
3. Re-measure the trace-solver label drop against the issue's acceptance:
   audit reports **0 body-overlap pairs** (or a documented small residual) AND
   the label-drop goes **positive** with the netlist staying correct.
- Sweep harness for the diagnosis is reproduced in the SR-157 comment; re-run
  it per arm. Acceptance is placement + ERC (the FR gate doesn't bind — this
  is a schematic-side placer).

### B. `_remap_part_rigid` — the SR-103 twin hazard (small, high-severity, unmeasured)
`glue.py:824` `_remap_part_rigid` drags every wire/label/power-symbol at each
old pad tip onto the new tip **by proximity alone** — the exact pattern that
caused SR-103's V5IN↔GND short in `legibility_refine`. Only caller is
`glue.py:885` (a tap re-pose). It is **unfixed and unmeasured**: no board is
known to trigger a foreign-pin kidnap through it, but the mechanism is
identical. Slice: (1) find a fixture where a foreign pin stacks on a re-posed
part's tip (or prove the tap-repose geometry can't stack cross-net pins), then
(2) apply the same net-guard as the SR-103 fix (drag only labels naming the
re-posed part's own nets). Gate on the netlist-equivalence suite + the gate
train.

### C. SR-308 slice 3 — routability-gated `route_feedback` accepts (stretch)
The SR-308 issue's slice 3: gate `route_feedback`'s refine-move accepts on
not-worse routability. **Caveat from SR-308's own finding:** `route_feedback.py`
*already* uses the router itself (KRT `diagnose_routability` on the
offending-refs local moves) as its accept signal — and SR-308 proved KRT is a
poor *candidate-selection* arbiter. Route_feedback's local single-part moves
are a different regime (it's un-boxing a specific offending pad, not choosing
between whole floorplans), so KRT may still be fine there — but any change
here must be FR-validated the same way (×3 interleaved, FANOUT=0). Verify the
current accept gate is not already regressing FR before adding to it; this may
resolve to "no change needed, documented."

### D. SR-297 default-ON cost call (decision, not code)
With the SR-308 selector in the loop, `strip_unreliable_side_hints` can be
*offered* per-board and FR decides. On the two hint-systematic boards FR keeps
rejecting it (the honest outcome). The open question is whether to wire
`select_by_routability` into any default path — it prices **one FR probe per
candidate arm** (~30–60 s each). This is a cost/benefit decision for George,
not an implementation task. Recommendation: keep opt-in until a board is found
where the selector flips a real win, since the default-OFF path is
byte-identical and the frontier boards don't benefit.

### E. Lane C — floorplan representation (sequence-pair / B*-tree) — research
The named highest-ceiling rewrite (makes "which IC edge" a native legal move).
Precondition per the prior kickoff: **defer until lane B golds exist** (it
needs a tps59124 proof-of-value bar and must be FR-judged from day one — pair
with the SR-308 selector so a tighter-packing representation that routes worse is
caught). Multi-session; do not start before the frontier golds are hand-placed.

### F. Tail (low-ROI, only when the above are dry)
- **SR-120** lt7826 pivot — **unblocked** (re-verified 2026-07-18:
  `_load("lt7826", "lt7826", "lt7826_build")` binds 0-unresolved; pass the
  MODULE, not `None`). Remaining work is running the FR baseline, not
  fixturing. No corpus dir needed unless promoting lt7826 into the gold set.
- **SR-118** tps65263 last-2 (VOUT1 stub / VOUT3 layer) — explicitly low-ROI.

## Lane B — hand-authored golds (USER, highest value per hour, not agent work)

The single highest-value data investment, and it needs George's hands on the
KiCad 10 GUI. **Exact locations** — each frontier board's hand-placement seed:

```
~/SilkRoute/kicad_mcp/tests/datasets/hand_authored_references/tps59124/good_placement_wip.kicad_pro
~/SilkRoute/kicad_mcp/tests/datasets/hand_authored_references/tps546c23/good_placement_wip.kicad_pro
~/SilkRoute/kicad_mcp/tests/datasets/hand_authored_references/tps65263/good_placement_wip.kicad_pro
~/SilkRoute/kicad_mcp/tests/datasets/hand_authored_references/adp5052/good_placement_wip.kicad_pro
```

Full procedure: `design/hand_authored_pcb_golds_guide_2026-06-21.md`. In brief:
1. Open the `.kicad_pro` above → PCB editor (parts in a labeled grid, ratsnest
   shown). Drag into the datasheet-faithful arrangement — **geometry only,
   never rewire.**
2. Rename `good_placement_wip.*` → `good_placement.*` in that same dir.
3. From `kicad_mcp/`:
   `.venv/bin/python scripts/derive_pcb_gold.py <name> <recipe> --intent`
   (adds the frozen `derived_reference.json`; genuine parts also need
   `--register-module test_<name>_genuine`).
4. Add the fixture to `REFS` in `tests/test_placement_suite.py` (guide §6).

Priority order (auto-gap concentration): **tps59124 → tps546c23 → tps65263 →
adp5052**. Eyeball with `python kicad_mcp/scripts/review_board.py <board>`.

## Validation bars (standing, all measured — do not relitigate)

1. **FR ×3, controlled interleaved, FANOUT=0** for any placement/via lever
   (`scripts/fr_residual_count.py`; the FR-probe arbiter is
   `ROUTABILITY_SELECT=fr`). Never separately-run walls; **KRT diagnoses, FR
   routes** — and KRT does *not* rank candidates by FR-routability (SR-308).
2. **DRC the routed board separately** — the unconnected count is short- and
   DRC-blind.
3. **Gold corpus byte-identity** + **netlist-equivalence suite** for every
   default-path change.
4. **sch_gd work gates on the gate train** (`scripts/sch_gd_gate_train.sh
   fast`, ~35-45 min). ⚠ A fresh worktree venv (`pip install -e ".[dev]"`)
   lacks `pytest-xdist` — install it or the train dies "unrecognized -n".

## References
`design/routability_selection_308_2026-07-18.md` (SR-308 arc) ·
`design/pcb_placement_next_kickoff_2026-07-18.md` (prior kickoff, lanes A-F) ·
`design/hand_authored_pcb_golds_guide_2026-06-21.md` (gold flow) ·
issues SR-157 SR-120 SR-118 SR-308 · closed SR-103 · merged PRs SR-321 SR-347 SR-350.
