# Phase 19 kickoff — KRT-assisted layout closure

**Session brief.** Written 2026-06-13 at the Phase 18 merge (PR SR-58 → main
`88ba505`). Read top-to-bottom before touching code. Phase 18 proved the last
airwire is *placement-bound*; this phase brings a second tool — KiCadRoutingTools
(KRT), via the `autorouter-bench-krt` work — to bear on that proven root cause,
to finish the datasheet board (or prove floor-1 is the 4-layer optimum).

## Mission and calibration

The bar is datasheet-equivalence ([[feedback_datasheet_equivalence_is_the_bar]]):
every connection closed AND the datasheet's copper strategy realized. After
Phase 18 the BQ25622 golden board is **one airwire short** (PMID pad 17) with
the datasheet Fig 11-2 top layer realized (local power pours shipped). The
remaining distance is that single residue — and Phase 18 proved it is a
**placement / interior-via-packing limit**, not a routing or copper-surgery
problem.

The user's steer for this phase: *"autorouter-bench-krt is being developed to
enable connection to KiCadRoutingTools — which might be helpful as another tool
to complete this process."* So: use KRT where it is **measured strong**
(diagnostics + cheap placement scoring), as a complement to Freerouting, to
attack the placement root cause.

## What Phase 18 established (the starting facts — do not re-derive)

1. **The floor-1 residue is a proven slot economy.** VBUS(18) / PMID(17) /
   SW(16) are physically adjacent on U1's north edge at fixed 0.4 mm pitch;
   the corridor between the pin row and the caps holds ~2 inner-link via slots.
   SW must inner-link; exactly one of {VBUS, PMID} takes the other slot; the
   loser can't be rescued by FR. Baseline picks VBUS-in / PMID-out → floor 1
   (the optimum); flipping starves VBUS and cascades to BAT → floor 2.
   (Measured: `gnd_stitch_vias` 2→1 neutral; dropping VBUS `inner_link` closes
   PMID but opens VBUS+BAT.) **Floor 0 needs to change *which pins compete* for
   that corridor — a topology/rotation/layer/fab change, not a copper patch.**
2. **Placement micro-levers are exhausted on the routed-trace path.** P1
   lateral alignment NO-GO (zero floor upside + regressions); P2 tight gap
   neutral/floor-cliffing (channel 0.25 is the routability floor — 0.15→0 gives
   floor 5); P3 local pours shipped (the *look*, not the airwire).
3. **Local power pours are the datasheet top layer, and they're declarative.**
   `LayoutRecipe.local_power_pours` → `hot_loop.local_power_pour_specs`; capstone
   `test_local_power_pours_datasheet_top_layer`. Generalizable to other recipes.

## The KRT lever — what's measured, and what to (not) reach for

KRT (`github.com/gchen19/KiCadRoutingTools`, our private fork, branch
`silkroute`, pin `cc96f8e`, binary v0.15.11) was benched head-to-head against
Freerouting (ledger on `autorouter-bench-krt`:
`design/autorouter_bench_krt_2026-06-12.md`; memory
[[project_autorouter_landscape_20260612]]). The verdict is sharp:

**STRONG — use these:**
- **`diagnose_routability(pcb)`** (read-only; MCP tool +
  `kicad_mcp.autorouter.diagnose_routability`): per failed net → blocking nets +
  **placement / congestion / unknown** classification; `placement_bound` is the
  actionable list of boxed-in pads. **1–2 s/run vs FR's 15–30 s** — fast enough
  to live inside a placement loop. It independently named our exact residue pads
  (U1.15/17/9). This is the prize.
- **KRT as a placement-search FITNESS FUNCTION** (~100× cheaper than FR-scored
  search). The bench branch already started this (`oracle-as-selector
  place→score loop`, `bounded oracle-scored placement search`).

**NEGATIVE — do NOT reach for (measured out, don't re-tread):**
- **KRT as the router.** FR 2.2.4 = 1/0; KRT best-tuned = 4/11 on the BQ board
  (grid-quantized clearance, no plane-net concept, obstacle-model gaps). FR
  stays the production router + final verifier.
- **KRT guide-corridors for residual routing.** `autorouter-bench-krt` commit
  7d42e75 measured this NEGATIVE (helpers kept, result not). Don't repeat it as
  a closure mechanism.

Net: KRT *diagnoses and scores placement*; FR *routes and verifies*.

## Slices (each = implement → full-loop measure → ledger → ship/NO-GO)

### S0 — land the KRT integration to main (prerequisite)
The KRT work lives on `autorouter-bench-krt` (diagnose_routability +
routability.py + 2 MCP tools + tests + the placement-oracle slices + the fork
pin). Open it as a PR and merge so the mainline has the tool. Gate: the existing
`tests/test_diagnose_routability.py` (8 hermetic + 1 KRT-gated live) green;
`diagnose_routability` degrades to `available:false` when KRT absent (CI-safe).
NOTE [[feedback_worktree_agents_stale_base]] — that branch was cut from an
older HEAD; rebase onto the Phase-18 main and re-run the capstones before merge.

### S1 — KRT-scored placement search against the slot economy (the core)
The residue is placement-bound and KRT scores placement ~100× cheaper than FR.
Build a search that **minimizes the `placement_bound` set** (specifically: is
U1.17 PMID boxed?) over placement degrees of freedom the slot economy can
actually move:
- **U1 rotation / flip** (0/90/180/270 ± mirror): changes which BOARD edge the
  VBUS/PMID/SW triplet escapes toward, and what sits across their corridor.
  The triplet stays package-adjacent, but the *neighbours* and *board-edge
  proximity* change — that may open a 3rd exit.
- **companion side reassignment** for the contended nets (move a competing
  cap/inductor off the north corridor so PMID's via slot frees) — within
  side-fidelity tolerance (the P4 grader + `test_side_fidelity` are the guard).
- **board-size / corridor-depth** knobs (the placer's `routing_channel_mm`,
  region hints) — Phase 18 showed tightening cliffs the floor; this is the
  OTHER direction (does *more* corridor depth add a slot?).
Score each candidate with `diagnose_routability` (fast); take the top few to a
**full FR loop** (build→stamp→route→pour→refill→floor) for the honest verdict.
**Accept**: an FR-verified floor 0 with no new strands AND side fidelity +
placement-fidelity floors held; OR a measured statement that no reachable
placement resolves the slot economy at 4 layers (which makes floor-1 the proven
4-layer optimum — a real result, see STOP).

### S2 — generalize the datasheet top layer to the corpus
Declare `local_power_pours` on the tps61235 + tps25810 golden recipes; verify
each pours clean (per-net parallel probe, the Phase-18 `lpp_*` pattern) and add
their `test_local_power_pours_*` capstones. Extends the Fig-11-2 look beyond BQ.
Independent of S1 — parallelizable.

### S3 — placement-fidelity grader v2 (KRT-aware)
Fold `placement_bound` into `grade_placement_fidelity` as a *routability* axis
alongside the slack + side axes — so "datasheet fidelity" includes "no pad is
boxed in", scored route-free at 1–2 s. Lock the corpus floors. This is how the
S1 search result (or the floor-1-is-optimal finding) becomes a durable number.

## Measurement discipline (carried from the arc)
- **Judge closure ONLY by the full FR loop** (build→stamp→route→pour→refill→
  top-level `unconnected_items` + severity errors). KRT diagnostics SELECT
  candidates; FR + DRC DECIDE. Never ship a floor on a KRT route (measured-worse
  output).
- **Don't chase KRT's DRC.** Its routed copper fails KiCad DRC in 3 known
  classes (grid quantization SR-70, obstacle-model gaps, no plane net) — that path
  is out of scope. Use its *diagnosis*, discard its *route*.
- One variable per round; ledger every round incl. NO-GOs; honest floors
  ratchet, never zero by fiat. Render-eyeball every shipped change; regenerate
  the comparison sheet (`renders/archive/renders-legacy-2026-06-20.zip → phase18/local-pours-2026-06-12/` is the
  template).

## Traps
- KRT env: `KICAD_ROUTING_TOOLS_DIR` (default `~/.local/opt/KiCadRoutingTools`,
  own `.venv`); pin `cc96f8e` / binary v0.15.11. Don't bump the pin as a side
  effect (rebuild + re-run `test_diagnose_routability` first).
- The KRT locked-copper parser fix is in the fork, NOT upstream — a fresh
  upstream pull would reintroduce the dropped-locked-copper bug. Stay on
  `silkroute`.
- `autorouter-bench-krt` branched from a stale HEAD — rebase before merge
  ([[feedback_worktree_agents_stale_base]]).
- Freerouting 2.2.4 needs `FREEROUTING_JAVA=~/.local/opt/jdk25`;
  `KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11` for DSN/refill.
- Run `tests/test_solar_charger_regression.py` before any placement-change
  commit ([[feedback_solar_charger_regression_check]]).

## STOP rules
- A slice that regresses a shipped capstone (floor-one, local-power-pours,
  side-fidelity, placement-fidelity) and can't be fixed in 2 measured rounds →
  NO-GO, revert, ledger, next slice.
- **If S1 confirms no reachable 4-layer placement resolves the slot economy:**
  STOP searching — that proves floor-1 is the 4-layer optimum (a publishable
  result). Then "complete the process" pivots to BREADTH: ship the floor-1
  board as the datasheet-equivalent-modulo-one-airwire capstone, generalize
  S2/S3 across the corpus, and run the full `export_fab_package` bundle on it.
- KRT must NOT become a second router or a DRC target — measured-worse,
  out of scope (the freerouting skill's "Routability diagnostics" section is the
  standing reminder).

## Links
- Phase 18 ledger: `design/phase18_placement_ledger_2026-06-12.md`
- KRT bench ledger: `design/autorouter_bench_krt_2026-06-12.md` (on
  `autorouter-bench-krt`)
- Comparison renders: `renders/archive/renders-legacy-2026-06-20.zip → phase18/local-pours-2026-06-12/`
- Memories: [[project_phase18_p1_nogo_slot_economy_20260612]],
  [[project_autorouter_landscape_20260612]],
  [[feedback_datasheet_equivalence_is_the_bar]]
- Skill: `.claude/skills/freerouting/SKILL.md` (§Routability diagnostics)
