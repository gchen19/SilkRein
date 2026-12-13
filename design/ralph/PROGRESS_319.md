# PROGRESS — SR-319 completeness-driven PWR_FLAG emission

Branch: `fix/319-pwr-flag-completeness` (off origin/main @ 120e7f58)

## ⚠ ENV NOTE — isolated worktree (concurrent agents!)
The main checkout `~/SilkRoute` is shared by many background
agents that check out branches + leave uncommitted work on it (observed:
SR-314/SR-320/SR-337 mixed into pcb_writer.py, plus a conflicted stash). Working
there is unsafe — the branch gets switched out from under you and commits sweep
in foreign changes. **All SR-319 work lives in an isolated git worktree:**
`/private/tmp/claude-501/.../scratchpad/wt-319` on branch
`fix/319-pwr-flag-completeness`. Run pytest / gate train / commits from THERE
(cwd `<wt>/kicad_mcp`). Repo layout: product code under `kicad_mcp/kicad_mcp/`.

## Milestone status
- [x] 1. Repro fixture (VBUS undriven + +3V3A behind FerriteBead) → 2 `power_pin_not_driven` (sch_gd). Regression test written.
- [x] 2. Root-cause written (below)
- [x] 3. Completeness invariant implemented (sch_gd): ≥1 power_in & 0 power_out ⇒ exactly one PWR_FLAG
- [x] 4. Spec escape hatch: NetSpec.pwr_flag (alias driven_external) — parse + round-trip
- [~] 5. Verify: fixture ERC=0 ✓; corpus lethal/HARD floor + byte goldens BYTE-IDENTICAL for all 18 tracked fixtures ✓; overlap-floor suite zero new failures ✓; eyeball render ✓ (VBUS+3V3A flags clear of bodies/wires — renders/schematic/2026-07-18/pwr-flag-completeness-319/). TODO: solar_charger regression + a couple more.
- [x] 6. Gate train fast tier — GREEN relative to origin/main. main-group run
      (pytest -n 8 --dist=loadfile, ci_deselect applied): 18 failed / 460 passed,
      failure set BYTE-IDENTICAL to origin/main (0 introduced). The 18 are
      datasheet fixtures whose vendor .kicad_sym libs aren't provisioned on the
      mac. Re-ran the 5 affected fixtures WITH vendor symbols provisioned (as CI
      does): 2 failed / 23 passed, again identical to origin/main (2 pre-existing
      ltm4644 netlist reds; zero introduced). netlist_equivalence / byte-identity
      / lane_arbiter all pass for the flagged datasheet fixtures.
- [x] 7. PR to main — opening now.

## RESUME NOTE (if loop re-feeds mid-gate)
Work is COMMITTED (1 commit) on `fix/319-pwr-flag-completeness` in the isolated
worktree `/private/tmp/.../scratchpad/wt-319` and PUSHED to origin. Do NOT redo
milestones 1-5.
- Fast gate tier + base(origin/main) diff are running in background.
  - My gate log: `/tmp/gate319_fast.log`; base: `/tmp/gate319_base.log`.
  - Diff result: `/tmp/gate319_diff.log` — DONE when it ends with "DONE".
  - It prints `=== NEW (mine only) ===` (failures my change introduces vs base)
    and `=== FIXED (base only) ===`. The gate is GREEN-relative-to-base iff the
    NEW list is EMPTY (origin/main's fast gate is the reference; pre-existing
    reds appear in BOTH).
- When NEW is empty: fill `__GATE_RESULT__` in the PR body with
  "GREEN (fast/main group; failure set identical to origin/main baseline — all
  reds pre-existing, zero introduced)", then:
  `cd wt-319 && gh pr create --base main --head fix/319-pwr-flag-completeness
   --title 'sch: completeness-driven PWR_FLAG emission + per-net pwr_flag spec
   override' --body-file /private/tmp/.../scratchpad/pr319_body.md`
  Then output the promise `<promise>PWR FLAG COMPLETE</promise>`.
- If NEW is non-empty: investigate those tests (likely datasheet fixtures with
  VBUS/VSYS/VBAT need-nets whose scorecard/netlist changed) — the injected flag
  either lands on a body/foreign pin or the scorecard counts a new overlap. Fix
  placement (glue injection block) or the golden, re-run, do NOT open the PR yet.

## Regression evidence (worktree, local)
- `test_pwr_flag_completeness_319.py`: 8/8 pass (5 unit + 3 ERC).
- `test_golden_harness.py`: 18 tracked-golden fixtures BYTE-IDENTICAL (21 "fail"
  = pre-existing MISSING goldens for datasheet fixtures, deselected in gate; 38
  deselected). Confirms zero corpus emission change.
- `test_sch_gd_corpus_lethal_floor.py`: 18 golden-having fixtures pass
  lethal/HARD floor with my flags (21 pre-existing missing-golden fails).
- `test_sch_gd_power_symbol_overlap_floor.py`: failure set IDENTICAL to base
  (diffed) — zero new failures.
- Escape hatch verified end-to-end: `pwr_flag=False` re-introduces the ERC
  error; `driven_external=True` keeps ERC 0.

## Milestone 2 — ROOT CAUSE (verified empirically)

The undriven-skip is at **net classification**, not the flag placement search.
Both the sch_gd pipeline (`sch_gd/glue.py:1759`) and legacy
(`sch_writer.py:2437`) decide "is this a power net?" from
`power_symbol_for(name)` — a **fixed rail-name dict** (GND/VCC/VDD/+5V/+3V3/…).
`VBUS` and `+3V3A` aren't in it, so they're classified non-power, never enter
the power-render path, get **no power symbol and no PWR_FLAG** → `power_pin_not
_driven`. `role_inference._is_power_net` matches them (it's name-broader) — hence
the classification-vs-emission disagreement the issue describes.

Empirical repro (`engine="sch_gd"`, AP2112K LDOs + FerriteBead + caps):
- BEFORE: 2 `power_pin_not_driven` (VBUS on U1/VIN, +3V3A on U3/VIN); only ONE
  flag emitted (GND); VBUS even fell back to a GND glyph.
- Legacy path (separate, pre-existing bug): over-flags — it DOES flag +3V3
  (which has a real VOUT power_out) → 2 extra `pin_to_pin` power-out×power-out
  conflicts (4 errors total). Out of SR-319's scope; noted for a follow-up.

## Fix (sch_gd) — SHIPPED in worktree
- New `sch/pwr_flag_completeness.py`: `classify_pwr_flag_nets(nets, pin_type_of)`
  keyed on KiCad pin electrical types (`catalog.pin_type`), NOT the rail-name
  dict. `need` = ≥1 power_in & 0 power_out (or `pwr_flag=True`); `suppress` =
  `pwr_flag=False`; `driven` = has a power_out.
- `glue.py`: compute the decision after `driven_power_nets`; fold `suppress` into
  `driven_power_nets` (both mean "withhold auto-flag", already threaded to every
  serialize/`_place_flags` call). Before `_place_flags`, INJECT one standalone
  `PowerSym(lib="power:PWR_FLAG")` per `need` net that has no flag yet: anchor on
  a member pin, de-stack onto a short clear stub emitted as a real
  `geometry.wire` (so the junction pass bonds it) when a slot clears, else
  coincident (pin length 0 — the human hand-fix). Never double-flags
  (skips nets that already have an explicit flag or an auto-flagged rail).
- `power_glyph_refine._place_flags`: skip `lib=="power:PWR_FLAG"` syms (mark the
  net flagged, don't de-stack) so the injected flag isn't double-emitted.
- `pcb_writer.NetSpec.pwr_flag: Optional[bool]` + parse (`pwr_flag` canonical,
  `driven_external` alias, conflict raises).

Verified (worktree): heuristic ERC 0 (2 flags on VBUS/+3V3A), `pwr_flag=False`
re-introduces the error (flag suppressed), `driven_external=True` keeps ERC 0.
Regression to the sch_gd power-symbol-overlap-floor suite = ZERO new failures
(diffed vs base: identical pre-existing red set).

## POST-PR: CI red on stale base → rebased (2026-07-19)
First CI run failed: the per-PR "affected tests" job (pr.yml, ci_affected.py)
selected 3 mcu_quad_decoupling ledger/ratchet tests that are PRE-EXISTING reds
(base-diff: fail identically on 120e7f58 with AND without my change; my change
is byte-identical for mcu_quad — VCC/GND already power-rendered+flagged, so my
injection never fires). Root cause: my branch was off 120e7f58, STALE — newer
origin/main commit fa962e84 "ci: deselect two pre-existing mcu_quad reds
surfaced by SR-324" already deselects 2 of the 3 (grid_snap + power_glyph_destack).
Fix: rebased fix/319 onto latest origin/main (clean, no conflicts), re-verified
(my 8 regression tests pass; mcu_quad reds now match main's handling),
force-pushed. The 3rd (test_known_carriers) shows count=0 on this mac but passes
on CI Linux for main's own sch_gd PRs — watching the fresh CI run to confirm.
