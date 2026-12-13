# Next-session kickoff — 2-D leg router + collision-aware comb placement

**Read `MOTIF_BLOCKS.md` first (STATUS + session log).** This doc scopes the ONE remaining hard piece
that blocks three separate residuals. Tracked in **GitHub issue SR-79**.

## Goal (one sentence)

Give the placer a **2-D leg router** (route a wire around obstacles) + **collision-aware block
placement** (drop a block in a spot scored clear), so the three open residuals close — and wire the
result into the existing oracle so it's measured, not hand-tuned.

## Why now / what's already built (don't rebuild these)

- **Oracle solver** (`experiments/greenfield_sch/_oracle.py`): `score_placement(geom,parts,cat,spec)`
  scores a built geom on wire-on-wire + glyph clutter IN MEMORY (~0.2 s, no kicad-cli);
  `best_strategy(build, strategies, …)` searches + picks the lowest. Already reproduces divider-deepest
  and selects the decap array for u2 / fan for u5. **Use this as the fitness function** — the router
  doesn't need its own scorer.
- **Decap-array motif** (`motif_blocks.py::synth_decap_array`, gated by `strategy={"decap_array":True}`):
  draws the clean comb, ties into the rail partition with a leg, netlist-correct. The OPEN part is purely
  WHERE the comb + its tie-leg go.
- **Corpus harness** (`experiments/greenfield_sch/_eval_corpus.py`): `oracle` arg searches strategies;
  `diag` prints per-cluster gaps. `.venv/bin/python ../experiments/greenfield_sch/_eval_corpus.py oracle`.

## The three residuals (all the SAME 2-D class)

| # | Residual | Root cause | What the router must do |
|---|---|---|---|
| R1 | u5 +5V comb tie crosses +3V0 (C19) | the tie-leg `bus→nearest pin` is a plain L; C19's net sits across it | route the leg AROUND C19's wire/body |
| R2 | u2 comb GND-glyph graze | an EXTERNAL cluster wire passes where the glyph lands | place the glyph (or the whole comb) in a spot scored clear |
| R3 | u2 `cluster_bbox_overlap` | the comb-cluster bbox overlaps the IC-cluster bbox (persists at any margin) | place the comb where its bbox is disjoint from the IC's |
| (R0) | the ORIGINAL u3 divider-tap cuts R1's body (`(7,1,5,13)` residual) | same 1-D-leg-can't-dodge-a-body | same router solves it |

R0 (issue SR-79 Part A) and R1 are the SAME problem (a leg must dodge an obstacle); R2/R3 are placement.
Closing the router closes all four.

## Scoped tasks

**S1 — obstacle-aware leg router (`_route_leg_2d`).** A function `route(pin, port, obstacles) → segs`
that returns an axis-aligned path from pin to port that does NOT cross any obstacle (bodies = bboxes,
foreign wires = segments, foreign pins = points). Start from the REVERTED `_route_leg_2d` machinery
documented in the session-3 log (it already had `_seg_hits_box` / `_path_hits_hazards` /
`_path_shorts_wires` + a channel-thread guard — they're in the git history on this branch, commit before
the divider-deepest revert) — those helpers are the obstacle tests; what's missing is a real track/lane
assignment instead of the single-detour heuristic. ACCEPTANCE: u3 divider-tap leg (R0) routes clear →
u3 left-edge `wire_through_body` = 0, no new short; gate `_eval_corpus.py` U3 stays netlist-whole.

**S2 — use S1 for the decap-array tie (R1).** Replace `synth_decap_array`'s `_l_wire(pT, bus_end, …)`
tie with `route(...)` against the placed obstacles. ACCEPTANCE: u5 `decap_array=True` tie no longer
crosses +3V0; `score_placement` for u5-array drops BELOW the fan (currently 16.25 vs 15.60) so the
ORACLE FLIPS u5 to the array. Verify: `_eval_corpus.py oracle` shows U5 picking the array, netlist-whole.

**S3 — collision-aware comb origin (R2, R3).** Make `_clear_array_origin` propose a FEW candidate
origins (below / left-outboard / right-outboard / further out) and have the BUILD score each via
`score_placement`, keeping the lowest — i.e. fold the origin into the oracle search (a sub-search, or
add origin as a strategy dimension). ACCEPTANCE: u2 comb `cluster_bbox_overlap` + GND-glyph graze = 0;
u2 oracle lex hard back to ≤1; corpus oracle hard ≤ 7 (no regression vs the current 8).

**S4 — re-validate + renders.** Run `_eval_corpus.py oracle`, confirm toy/U2/U3/U4/U5 all netlist-whole
with the array landing on u2 AND u5 cleanly; regenerate `kicad_mcp/renders/schematic/<date>/oracle-decap-
array/`; update `MOTIF_BLOCKS.md` STATUS + log; close the relevant checkboxes on issue SR-79.

## Guardrails (learned the hard way — see session-6 log)

- **Don't hand-tune placement open-loop.** Every fixed-origin / glyph-stub tweak this session backfired
  (moved a graze into another wire). The router must be SCORED (S1-S3 all close the loop via
  `score_placement`), not eyeballed.
- **Keep the default path byte-identical.** All this is behind `strategy=`/oracle mode. `build_u3_blocks.py`
  standalone (no strategy) and the non-oracle corpus MUST stay byte-identical; verify U3 sch unchanged.
- **`score_placement` is the oracle's fitness, full stop.** If a change looks good but scores worse, it
  IS worse — trust the score (it's the production detector). The wire weights + the 0.4 glyph-clutter term
  live in `_oracle.py`; tune there if a class is mis-weighted, with justification.
- **Ties keep the earlier strategy** (the default) — so a search is always improvement-or-no-op.

## One-command reproduce

```
cd kicad_mcp
.venv/bin/python ../experiments/greenfield_sch/_eval_corpus.py oracle      # the corpus + per-cluster pick
.venv/bin/python ../experiments/greenfield_sch/_eval_corpus.py diag        # per-cluster netlist gaps
```
Score a single candidate in a REPL: `import _oracle as O; O.score_placement(geom,parts,cat,parse_spec(spec))`.

## Files

`experiments/greenfield_sch/`: `motif_blocks.py` (placer + `synth_decap_array` + `_clear_array_origin`),
`_oracle.py` (scorer + search), `_eval_corpus.py` (harness), `build_u3_blocks.py` (deferred motifs +
`bind_rail_remnants`). Branch `greenfield-sch-motifs`. Commits this thread: `65759c7` (oracle), `2e12396`
(array motif), `6def849` (array landed), `2e667f7` (margin + this residual doc).
