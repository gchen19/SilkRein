# Next-session kickoff — ref-des silk de-overlap shipped; resolve the @freerouting verdict, then per-channel spoke placement

**Branch:** pcb-pipeline-dev. **Supersedes:** `placer_next_session_kickoff_2026-06-28-clearance.md`.
**Read first:** this + `design/ref_silk_deoverlap_2026-06-28.md` + `design/cluster_clearance_2026-06-28.md`.

## ⚠ Branch / push state (READ before committing or pushing)
**origin = `f3a2f9d8`**; locally we are **4 ahead**, ALL UNPUSHED (newest first):
| commit | mine? | what |
|---|---|---|
| `88a2c297` feat(pcb_writer): ref-des silk de-overlap | **yes** | this session |
| `e1d4fedb` docs(kickoff): cluster-clearance shipped | yes | prior-session doc |
| `ddbd057d` feat(placer): cluster-clearance nudge | **yes** | needs @freerouting verify |
| `acebf7c7` docs(placer): device-pin tightening | no (PARALLEL session) | coordinate |

Pushing my work also pushes the parallel session's `acebf7c7` — **coordinate first.**
Untracked / not mine, leave alone: `kicad_mcp/scratchpad_gatetrain.log`,
`solar_charger/Components/tps22917.pdf`. Also a stray `references/KiCadRoutingTools`
submodule-pointer dirty bit appeared (a build/route touched it) — `git submodule
update` or ignore; do NOT commit a KRT bump without the two-step co-dev flow.

## What shipped (this session)
| commit | what | measured |
|---|---|---|
| `88a2c297` (UNPUSHED) | **ref-des silk de-overlap** — `pcb_writer._resolve_ref_silk_offsets` nudges colliding silk designators (default-first greedy, expanding radial-ring candidates), place_board-only, `_emit_footprint` gains `ref_at` | silk_overlap: **tps65263 15→0**, adp5052 10→1, tps59124 5→1 (= **item #2 closed**), ams1117/lmr33630 golds **1→0** |

Closes the kickoff's item #2 (cluster-clearance's +1 silk) AND item #1's *measurable*
symptom (tps65263's 15 silk_overlaps were all designator-TEXT collisions, not copper).
Moves only silk text, never part positions ⇒ `validate_placer_vs_golds` score
unaffected; no committed test byte-compares a placed gold. 7 unit tests
(`tests/test_ref_silk_deoverlap.py`) pass. The box is **calibrated to KiCad's stroke
geometry** (0.4 mm margin = the threshold for tps65263's R5/C10 pair). NOT a placement
fix — the 7 transient `via_dangling` + the edge over-stuffing are untouched.

## ✅ RESOLVED — `ddbd057d` does NOT regress the heavy boards (placement no-op proof)
The @freerouting "verdict" was a rabbit hole: 6 runs, ALL confounded by `fr_bench`
FR collisions (a KRT-session A/B stress harness fires FR baselines every ~1 min —
`bench/run_fr.py` → real Freerouting jar; see [[feedback_no_concurrent_freerouting]]).
A clean FR window was never catchable. **Answered instead at the PLACEMENT level —
where `ddbd057d` acts — with no FR at all:** instrument `_resolve_cluster_clearances`
+ `_resolve_pad_shorts` and build the boards `place_board=True`
(`scratch/_ddbd_fires_on_heavy.py`):
```
bq25622:  cluster_nudge=none | pad_short=none => NO-OP (placement == pre-ddbd057d)
tps61235: cluster_nudge=none | pad_short=none => NO-OP (placement == pre-ddbd057d)
```
Both `ddbd057d` passes are no-ops on these boards (no graze / no pad short), and they
only mutate positions at the end of `place_board` ⇒ emitted board byte-identical to
pre-`ddbd057d`. **Solar** is cleared trivially (its FR test routes the on-disk
`solar_charger.kicad_pcb`, which `board_placer` never touches; it passed run2 anyway).
So the 7 FR "failures" are **pre-existing / environmental** (FR collision + CPU
timeout), NOT a `ddbd057d` regression. The nudge is safe.
**LESSON:** verify a placement change at the PLACEMENT level (does the lever move
geometry?), don't chase a routing-level proxy through an un-winnable FR race.

The push already happened (origin = `1f4430a1`, all commits up — the parallel session
carried them). Nothing left to gate. A full quiet-box `@freerouting` baseline-refresh
(vs the stale 19/4 from 2026-06-21) is still *nice-to-have* but no longer blocks
anything — run it only when no `fr_bench`/KRT-stress harness is active.

## Next items (priority order)
1. ✅ **tps65263 per-channel spoke placement — RANK-WRAP LEVER SHIPPED**
   (`8aeb5d9e`, merged to `main` 2026-07-03; see
   `design/rank_wrapping_2026-06-29.md`). ⚠ This line read "committed NOT
   pushed" until SR-1405; that was true when written and stale afterwards, and
   it is what led a later note to record the design doc as missing from the
   repo when it was not.
   Opt-in `BoardPlacerConfig.rank_wrap_overflow` wraps an overflowing `side_hint`
   row into deeper radial RANKS instead of cramming past the corners → tps65263
   knot becomes a clean cross/spoke (silk 0, DRC 7 via_dangling unchanged).
   **GATED to the multi-rail recipe** (`_multi_rail_note`) because the un-gated
   cut regressed bq25622 side-fidelity (0.94→0.88, caps drift to corner octants)
   + introduced a tps59124 R4/U1 pad short via non-local legalizer reflow.
   Gold-safe by corpus `(at x y rot)` hash (only tps65263 changes). 4 tests.
   **NEXT (the deferred "better version"):** role-aware ranking (rank0=decap+boot,
   rank1=inductor-widest-so-nothing-escapes-past-it, rank2=output) + per-rank
   depth keyed off adjacent-rank bodies (not a global `max(u_half)`) — that would
   let the lever widen safely to the single-rail bucks (adp5052/tps59124/lt3045/
   tps546c23 still relax). Then a **quiet-box @freerouting** on tps65263 to
   confirm the spoke routes BETTER than the cram (the real signal; was not run —
   check `pgrep -af 'freerouting|fr_bench'` empty first).
2. **tps546c23 BOOT residual** — placement-bound, kickoff-sanctioned ACCEPT (2→1).
3. **local_power_pours into MAIN `orchestrator.autoroute`** — still gallery-only;
   architectural (orchestrator doesn't know recipes).
4. **Placed-board strategic-via spec mismatch** (pre-existing) — stamped vias trip
   `annular_width`/`drill_out_of_range`/`via_diameter` vs the netclass via rule.
   Out of scope for placement; fix = align stamped via specs or widen the rule.

## Standing lessons (this session)
- A correct manufacturability guard is **no-op-when-clean** → clean boards byte-id
  across runs for free; where it DOES fire it can improve even the golds (the silk
  pass cleared a real 1-overlap on ams1117 + lmr33630).
- The silk de-overlap **AABB box ≠ KiCad's stroke-polygon DRC** — calibrate the margin
  empirically against the DRC oracle (`scratch/_drc_silk_batch.py`); chasing the last
  per-board residual is whack-a-mole, stop at the floor.
- **@freerouting verdicts are worthless under box contention.** Check load FIRST;
  never co-run heavy DRC builds. A "stable modulo timestamps" gerber test also flakes
  under load (it exports an on-disk board — environmental, not a code regression).

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `_drc_silk_batch.py` — placed-board silk_overlap count for golds + 3 crowded multi-rail boards (silk ground truth).
- `_diag_silk_residual.py <part>` — the offsets the pass chose + KiCad's residual silk pairs.
- `_calib_refbox.py` / `_sim_marg.py` — offline box-margin calibration vs KiCad's known overlap set (fast, no rebuilds).
- `diag_resnap_drc.py <part>` — placed-board DRC grouped by violation type (the ground truth).
