# Default-suite triage — findings (2026-06-10)

Executes `design/default_suite_triage_kickoff_2026-06-10.md` (38 standing reds
→ 0). Branch `suite-triage-kickoff`. Every change classified per the protocol:
fix / honest re-ratchet / env-guard / quarantine-with-note; one cluster per
commit; bisect cited everywhere a floor moved.

## W0 — branch durability (done first)

- `sch-gd-streamline-phase0` (worktree p0): uncommitted Phase-3 slice-3 edits
  committed as WIP snapshot `7ce7a04` + pushed (10 stranded commits secured).
- `phase-11-datasheet-to-schematic` had DIVERGED (ahead 3 / behind 2) — local
  tip pushed to `phase-11-datasheet-to-schematic-local-20260610` instead of
  force-pushing over the remote's 2 commits. Same for `schematic-gd` →
  `schematic-gd-local-20260610`. `phase17-session6-real-parts` pushed plain.
- **Memory reconciled:** `sch-gd-taste-correctness` was NOT lost — it was
  pushed and MERGED to main via PR SR-48 (merge `41fae86`, tip `3cf5a28`), then
  deleted locally. Memory updated.

## The bisected causes (5 distinct, all intentional-change fallout + 2 genuine bugs)

| cluster | first-bad | what it was | classification |
|---|---|---|---|
| C1 hierarchical ×10 | `3b5ef78` 2026-05-19 | auto-split planner probed clusters in a fictitious 1000×1000 BSP sheet → a 2-part sheet "converged" 548 mm tall → every tiny sheet overflowed into a degenerate 1-bin split that renamed `stage_a→stage_a_p1` | **genuine bug, fixed** (probe at real paper size + 1-bin split is a no-op) |
| C2 solar floors ×13 | `95e1b33` 2026-05-14 | sandbox-calibrated bbox truth math → far more per-pin-label fallbacks on dense solar | 5 = test path bug (hardcoded `~` in roundtrip script), 1 = env (pcbnew python3.11 discovery), 9 floors re-ratcheted at measured truth |
| C3 pool_from_geometry ×4 | `a81b1eb` 2026-06-08 | port_labels lever added per-label `justify`; the direct pool builder still hardcoded `justify=left` → 1.78 mm label-bbox drift | **genuine desync, fixed** (mirror the serializer's justify) |
| C5 coupling/split ×4 | `ae21ec2` 2026-06-09 | EXP-B re-defined `shape="island"` as per-pad-cluster zones → 'solid baselines' became 3 disconnected islands | fixtures switched to `shape="plane"` (what they always meant) |
| C5 tps61235 + C5 return-vias + C3 orient (suspected) | `5bb56e0` 2026-06-09 | edge-ring packer honours side_hint → placement moved | slot: product fix (pad-safe corridor cut) + xfail for the no-corridor case; vias: re-ratchet 2×; see below |
| C6 rotated_osc | `54e1945` 2026-06-08 | Scope A2 rewrote rotated XTAL_OUT leg UNSPLIT over the crystal pin tip → LETHAL on legacy surface | **fixed**: split at pin tip like XTAL_IN; exp_g cosmetic ceiling 6→7 (double-count of same ink, documented) |
| C6 branching_signal | `d1862cb` 2026-05-19 | optimizer LETHAL+HARD safety net rolls back every improving move → optimized == baseline | xfail(strict=False); 'flaky' era = seed-dependent move selection |

## Standing product gaps surfaced (NOT fixed here, deliberately)

1. **Solar solver-on label inversion** (95e1b33 fallout): with truthful
   collision bboxes the trace solver emits MORE labels than label-only mode
   on solar (−50% "drop"), ERC 33→76, crossings 13→41. The solver needs to
   route under truthful keepouts (detour/escape upgrades) instead of
   per-pin-fallback. The re-ratcheted floors hold the line at measured truth.
2. **T5a slot vs side_hint placement** (5bb56e0): datasheet-side placement
   interleaves the analog pad group with main-GND pads on both axes — no
   straight slot can fence the analog domain. Needs a placement-aware slot or
   recipe anchors the edge-ring packer honours. (`_half_plane_outlines` now
   cuts pad-safe when a corridor exists.)
   **RESOLVED 2026-06-12** (branch `t5a-bay-slot`): `_slot_outlines` picks the
   severance pad-aware — straight corridor cut on either axis, else an
   edge-anchored BAY notch around the isolate group, else warned bisector.
   On the real RWL0009A a straight cut is impossible for ANY placement (U1.1
   PGND is on the IC itself, inside the analog x-span); the bay couples 59.6%
   less than solid (old headline ~49%). tps61235 headline un-quarantined.
   Also wired the C5 pad-safe `iso_pts`/`main_pts` params into the production
   call site — they were added to `_half_plane_outlines` but never passed.
3. **Optimizer safe-move search** (d1862cb): try-then-rollback yields zero
   improvement on fixtures where every greedy move trips the safety net.
4. **macOS-era hardcodes**: `test_phase_6b_autoroute.py`, `test_manufacturing.py`,
   `test_phase_10b_{scorer,corpus}.py`, `test_trace_tighten_overlap_crossing.py`
   still hardcode `~/SilkRoute` and silently skip on this box —
   same one-line fix as the roundtrip script when someone wants the coverage back.
   **RESOLVED 2026-06-12** (branch `t5a-bay-slot`): all five derive the repo
   root from `__file__` now; the silently-skipped coverage runs again.

## Techniques worth remembering

- **Pre-migration bisects on this box**: code before `a0e470c` (2026-05-24)
  only knows macOS + `/usr/share/kicad` symbol paths AND can't parse KiCad
  10's `.kicad_symdir` split format. Recipe: merge `power.kicad_symdir/*` into
  a single tab-indented `power.kicad_sym` under `/tmp/kicad_syms_shim`, then
  bisect with a sed that rewrites `/usr/share/kicad/symbols` → the shim dir
  (script pattern in `/tmp/bisect_c2.sh`).
- The scaffold hash-seed determinism test was failing by **TimeoutExpired**,
  not nondeterminism — one helper run is now ~18 min. Rewritten to run the 3
  seed subprocesses concurrently with a 2700 s measured-truth budget.
