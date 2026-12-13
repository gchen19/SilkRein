# Next-session kickoff — greenfield motif-blocks (forward from session 14)

**Branch:** `greenfield-sch-motifs` · **HEAD:** `1c029591` (PUSHED) · **PR SR-82** open → `main`.
Sandbox `experiments/greenfield_sch/`, worktree `~/SilkRoute-greenfield`.
**Eval:** `cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/_eval_corpus.py [oracle|diag]`
**Annotated review:** `python experiments/greenfield_sch/_render_annotated.py` (see `annotate-defects` skill).
**Floors (run before committing scorer/placer changes):** `erc_floor.py`, `oracle_floor.py`, `clutter_floor.py`.

## Corpus state — CLEAN (oracle, `score_schematic` + `detect_overlay_short`)

| cluster | lex (oracle) | notes |
|---|---|---|
| toy | (0,0,18,4) | — |
| U2  | (0,0,1,5)   | clean |
| U3  | (0,0,6,7)   | C2/C3 PMID autonet bank (2 endorsed `critical_attach_far`) |
| U4  | (0,0,2,9)   | output node bonded (session 14) |
| U5  | (0,0,10,17) | +5V input comb (session 14); 2 endorsed banked `critical_attach_far` |

**Corpus oracle total: lethal 0 / hard 0, every cluster netlist-whole.** No structural HARD class
remains corpus-wide (W6 closed). The only residual SOFTs are the user-endorsed bank-proximity trades
and a few label/pin-text grazes.

## Session 14 — what shipped (all PUSHED)

1. **U4 output node bonded** (`e9dd4676`) — `+3V0` rail no longer fragments into `{L3.2,U4.5}` +
   `{C21,C22,TP6}`. The full-bridge rail leg now names the bridge node when it wires (crowded buck).
   Default netlist-whole; was the root cause of the "oracle picks a 1-lethal strategy" symptom.
   Doc `U4_OUTPUT_NODE_BOND_2026-06-28.md`.
2. **W6 `cluster_bbox_overlap`** — verified ALREADY closed by session-10 cluster-title merge
   (`a14b8fb`); the "×4 remaining" was stale. `cluster_bbox_overlap = 0` for all clusters.
3. **U5 +5V input comb** (`d6785cd6`) — staircase → clean named-rail comb (tie-leg autonet-only,
   `_bond_edge_pins`, `array_origin="band"`, segmented bus). U2/U3/U4 byte-identical. Doc
   `U5_INPUT_CAP_BANK_2026-06-28.md`.
4. **Decap-motif review** (full corpus) — U2/U4 clean; U5 was the gap (fixed); single-cap stranding
   investigated → congestion-bound (see NEXT).

## OPEN DECISION (needs user)

**U5 named-rail bank exemption.** Shipping the clean +5V comb relies on extending the U3-precedented
bank exemption (drop banked caps' `critical_attach_far` from the oracle's RANKING, reported honestly)
to NAMED rails (`_bank_refs` now covers all arrays). Reported lex `(0,0,10,17)` is +2 soft / −2
clutter vs the staircase `(0,0,8,19)` — the +2 soft is banked-cap proximity (a PCB-layout concern,
not schematic readability). If the user prefers per-cap proximity, revert the `_bank_refs` named-rail
extension + the `array_origin="band"` strategy in `_eval_corpus.py` (the foundation fixes in
`motif_blocks.py` — tie-leg gating, `_bond_edge_pins`, segmented bus — stay; byte-identical for
shipping). **Default assumption: keep the comb (the user asked to fix the staircase).**

## NEXT ITEMS

### A. U3 C2/C3 bank proximity — INVESTIGATED 2026-06-29 → CONGESTION-BOUND, deferred
**Closed: the pin-adjacent bank is impossible without a net-worse board.** PMID is pin 17, a right-edge
pin in the MIDDLE of a dense 9-pin column (pins 10–18, 2.54 mm pitch), with the buck inductor L1 + R8
abutting it outboard. An exhaustive oracle sweep of every clear comb origin within C3's 20 mm decoupler
threshold: the best clean spot is `(0,3,6,15)` — trades the 2 banked SOFT for **3 HARD** (wires rake
L1 + the pin-stub column); every closer spot is ≥1 lethal. Strictly worse than the outboard winner
`(0,0,6,7)`. Prototype (`array_origin="pin_adjacent"`) reverted, corpus byte-identical. The
user-endorsed `critical_attach_far` exemption is correct. Same class as item B. Full evidence in
`U3_PMID_BANK_PIN_ADJACENT_2026-06-29.md`. A real fix would need a different cap motif or relocating L1
(disturbs the buck output stage) — not worth it against the exemption.

### B. Single-cap stranding — RE-CONFIRMED congestion-bound 2026-06-29 (do NOT re-attempt)
**Re-investigated with two oracle sweeps; verdict unchanged → no fix shipped.** U3 C5's up-half stack
is genuinely full: 4 tall blocks (R1, a 20.3mm LED indicator, R9, C5) on pins 2–4 need ~67mm and fan
to y=−30, so C5 (outermost pin) overshoots to 68mm. `half_split="gravity"` brings C5 to d=19mm but
reshuffles the edge → 14 lethal; targeted `block_offsets` relocation of C5 alone hits ≥2 lethal at
every in-range spot (lands in the stack). The LED indicator is the stack inflater — a real fix needs a
structurally different fan (drain the indicator to a corner), high byte-id risk, not worth 1 soft on a
private bypass cap. Evidence: `U3_C5_SINGLE_DECAP_2026-06-29.md`. (Original analysis below.)

U5 C11 (VBUS, 42 mm) + U3 C5 (`Net-(C5-Pad1)`, 71.5 mm) strand because the L/R half-fan packs by
cumulative body REACH (outermost cap on a crowded edge-half overshoots its pin). The fan strands them
**deliberately** — pin-adjacent space is congested (pin-15 VBUS routing below C11; divider/C2-C3 bank
crowd C5's pin 2). A full-board re-snap post-pass (tried session 14, `_resnap_lone_decaps`) un-strands
them but EVERY body-clear close spot reintroduces ≥2 HARDs (GND-over-text, leg-through-own-power-body,
wire-over-value) → net-negative → oracle rejects → no-op. **Reverted.** A real fix needs source-level
fan-packing (cap the overshoot — high byte-identity risk across all builds) OR a re-place that
replicates the fan's glyph/text/leg care. C11 is only 2 mm over the 40 mm threshold; C5 is the only
egregious case. Left as a residual soft — only worth it as a deliberate fan-packing project.

### C. Production integration (bigger, separate track) — SCOPED 2026-06-29
Full scoping report: `PRODUCTION_INTEGRATION_SCOPING_2026-06-29.md`. **Headline:** `sch_gd` is the LIVE
production schematic engine (not a scaffold) and already has the sandbox's architecture — oracle ≈
`selection._auto_select_levers`/`registry`, `score_placement` ≈ `_build_candidate`/`scoring`,
`fanout_place` knobs ≈ `glue._run_once` levers, the bank ≈ `layer2_templates/comb.py`, `_bank_exempt` ≈
`registry.GuardPolicy`. So integration = **merging the motif-block post-passes into the existing lever
framework**, not a greenfield build. Proposed phasing: Phase 1 relocator (pure wire post-pass, lowest
risk) → Phase 2 glyph-reorient + lane-order → Phase 3 block-relocator (body moves) → Phase 4 bank
(HIGH golden risk + the endorsed soft-trade) → Phase 5 whole `fanout_place` (deferred).
**USER DECISIONS NEEDED before starting:** (a) base branch — do this on `pcb-pipeline-dev` where the
buck goldens exist, NOT this RED worktree (its RED is confirmed env-gap: 21 of 38 fixtures lack
committed goldens here); (b) port post-passes vs whole placer; (c) is the bank `critical_attach_far`
exemption acceptable as a scoped production gate-weakening. The gate train RED is provably env, not
regression — innocence proof = the 17 committed goldens stay byte-identical.

## Gotchas carried forward
- The production gate train is permanently RED in this worktree from pre-existing env gaps
  (uncommitted spec-fixture goldens absent on `main` + missing vendor symbol libs + stale `_HAND_GOLD`).
  Verify base-fixture scoring byte-identity to prove innocence; don't re-baseline goldens off it.
- **Validate a placement lever against the REAL detectors, not a heuristic clearance proxy** (the
  single-cap re-snap heuristic passed spots the detectors flagged). A stranded part is often stranded
  ON PURPOSE to dodge congestion.
- **Oracle in-process netlist pre-filter (`_oracle._netlist_broken`) can FALSE-POSITIVE on T-junction
  bus topology** kicad-cli accepts — make buses endpoint-connected (segments) so both agree (the U5
  bank fix). The kicad-cli backstop only verifies the WINNER, so a false-positive silently drops a
  valid candidate from the search.

See memory [[greenfield_vconf_relocation_20260627]] for the full session-by-session ledger.
