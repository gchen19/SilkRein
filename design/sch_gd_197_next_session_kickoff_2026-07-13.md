# Next-session kickoff — SR-197 perf-at-scale is DONE; pick the next lane

Branch `feat/sch-gd-heldout-corpus`, worktree `agent-a55fa591f7e7e80a1`
(own `.venv`). Written 2026-07-13 end-of-session after the S6/S7 arc closed.

## 0. Start-here state (do these first)

- **2 unpushed doc commits** on `feat/sch-gd-heldout-corpus`
  (`0eb16481` S6 A/B resolved, `c5d4b31c` S7 DEFER + S6-e GREEN). Push them:
  `git push origin HEAD:feat/sch-gd-heldout-corpus`.
- **Product tree is CLEAN** — the S7 probe instrument was reverted; no
  uncommitted product code. `git status` shows only `scratchpad/` (untracked)
  and the KRT submodule pointer (pre-existing, leave it).
- **Gate-train state:** last `fast` train GREEN (main 478) for S6-e. Any NEW
  schematic-writer change re-gates on `kicad_mcp/scripts/sch_gd_gate_train.sh`
  (`fast` ~35-45 min; the box is shared/8-repo and load-ramps — a `/tmp` flock
  serializes trains).

## 1. What just closed — the sound-perf lane is EXHAUSTED

The SR-197 "score-performance-at-scale" work is effectively **done**. Everything
below is LANDED, gate-GREEN, and byte-identical by construction:

| slice | what | status |
|---|---|---|
| S6-a0/a | per-descent ScoreCache (connectivity globals) | LANDED |
| S6-b1 | PartRegistryCache (per-part registration memo) | LANDED |
| S6-c-exact | FrameScoreMemo (whole-frame replay on revert/no-op) | LANDED |
| S6-e | hygiene gate-subset (skip 3 scans `_score` never reads) | LANDED |
| S6-b2 | annotation-overrides invariance | NO-GO (measured) |
| S6-c-locality | pairwise incremental delta | DEFERRED (fragile) |
| S7 PHASE-1 pre-filter | skip provably-non-improving cap nudges | **IMPOSSIBLE** (proof) |
| S7 PHASE-2 skip | skip labels absent from SOFT set | DEFERRED (off-bottleneck) |

**Honest wall A/B (interf_u, quiet box, same-process ABAB) — the S6 series
validated:** S6-a **1.10×**, S6-b1 **1.13×**, S6-c **1.10×** marginal; combined
≈ **1.37×** (≈377→275 s), byte-identical every pair. Docs:
`design/sch_gd_197_s6_cd_2026-07-13.md`, `..._s7_candidate_prefilter_...md`.
Probe/A-B scripts kept in `scratchpad/s7_call_split.py`,
`s6_interfu_rewall.py`, `s6b1_interfu_ab.py`, `s6c_frame_interfu_ab.py`.

**Why the lane is closed, not paused.** The remaining T1 gap on dense boards is
bounded by the NUMBER of `_score` calls (interf_u 5918, kit **14147**) × per-call
cost, and both sound levers are spent:
- Per-call cost: caching exhausted; the only thing left is the locality delta
  (S6-c-locality), which is fragile and only 3.8–7.6 % of `_score` (`_classify_pair`).
- Call count: S7 proved PHASE-1 admits no cheap sound pre-filter, and the
  PHASE-2 skip is byte-safe but structurally off-bottleneck (the crowded
  at-scale boards' labels are almost all IN a SOFT violation — that's *why* the
  descent grinds — so "absent-from-SOFT" can't touch them: interf_u 2 %, kit 8 %).

## 2. Recommended next lane — QUALITY at scale (not more perf)

Perf was the *means* to run the solver on big boards; it now runs (~275 s on
interf_u). The open epic question (SR-188 / the held-out corpus) is **whether the
scaled solver produces GOOD layouts** — the solver was validated only ≤30-part,
and SR-217 flagged the held-out VLM verdict as *inverted* (the descent claims a
win while the shipped artifact is worse). This is the higher-value frontier now.

**Concrete first steps:**
1. Render + eyeball the held-out emits (interf_u, kit, sonde_u, esp_prog) per
   the `render-outputs` skill + CLAUDE.md step-3 loop. Do NOT trust the lex
   tuple alone (`dont_trust_lex_tuple_alone`); run the diagnose detectors
   (`run_diag_detectors_before_clean_claim`).
2. Quantify the held-out legibility floor the way the ≤30-part corpus is gated
   (lethal/HARD/SOFT + wire-hygiene), and find the top recurring defect class
   at scale (the SR-181/SR-182/SR-183 detector work found "big-IC crowding" was 69 %
   of the ≤30-part bulk — is it the same at scale, or new failure modes?).
3. If SR-217's inverted-verdict reproduces, that's the lever: the post-refine
   actors (wire_hygiene + glyph_pierce_refine) trade area-cost for lethal/HARD/
   SOFT and can ship a WORSE artifact than refine-OFF (sonde_u). The
   `legibility_refine_guard` (final-frame guard, PR SR-228) is the opt-in fix —
   measure whether it should be default-ON at scale, gated on the FULL floor
   set incl. vendor ICs (`validate_levers_over_full_floor_set` — the SR-192 S0
   flip regressed 6 vendor boards by validating on too-narrow a corpus).

## 3. Alternative lane — keep pushing perf (harder, lower value)

If perf must go further, the only remaining levers all change the call graph and
are research-grade:
- **Parallelize the per-cap candidate fan.** Byte-identical is *possible* (score
  a cap's ~16 candidates concurrently on isolated geometry copies, then take the
  first-improving in canonical order; waste≈0 on rare-accept dense boards where
  the fan is fully scanned anyway). BUT `_score` is CPU-bound Python → the GIL
  kills thread parallelism, and multiprocessing needs pickling geometry+catalog
  per candidate (catalog may not pickle). Feasibility unknown — scope a spike
  first.
- **Diagnose kit's 14147 calls.** kit needs 2.4× interf_u's calls (401 labels,
  4507 PHASE-1 + 9640 PHASE-2). Cheap first step: instrument accept/iteration
  counts — if the descent is churning near max_iters without converging, a
  convergence fix could cut calls with no quality change. Load-independent to
  measure. This is the one cheap perf probe worth running regardless of lane.
- **S6-c-locality** (the deferred pairwise delta) — only if the box is stable
  enough for the byte-identity shadow soak; fragile, small (≤7.6 %).

## 4. Recommendation

Close SR-197 (perf goal met + validated), then open the **quality-at-scale** lane
under SR-188 starting from §2.1 (render + eyeball the held-out emits). Run §3's
kit-call-count diagnostic once in passing — it's cheap and tells you whether any
perf is even left on the table. Do NOT reopen the sound-caching/pre-filter work;
that space is provably exhausted.

Measurement hygiene that bit repeatedly this arc: same-process interleaved ABAB
only cancels STEADY load — a monotonic ramp (up OR down) corrupts it; verify
per-arm walls are flat before trusting a speedup
(`controlled_interleaved_ab_not_cross_load`). The box ramps 3→69 unpredictably;
call-count probes are load-independent and should be preferred for GO/DEFER
decisions.
