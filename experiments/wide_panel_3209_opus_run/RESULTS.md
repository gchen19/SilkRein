# SR-3209 wide scenario panel: Opus 5.5, 1 trial (2026-12-04)

Run on `0a53dcb9e` (`feat/3209-wide-scenario-panel`), the commit Actions run
47276426808 used for its Sonnet wide panel. Fresh worktree, from `kicad_mcp/`:

    CLAUDE_CONFIG_DIR=<new empty dir> TMPDIR=<new dir> ANTHROPIC_API_KEY=$(cat ~/.secrets/anthropic_key) \
      .venv/bin/python ../evals/paid/scenario_panel.py --model claude-opus-5-5 --scenarios wide \
      --trials 1 --max-usd 45 --runs-dir <dir> --out <dir>/scenarios.json

(`analysis/wide_opus.sh` is the exact launcher.) The nightly openEMS solver
probe (`ci_solver_job.py`) was clear at launch, and no Freerouting was running.
The panel ran 12:31-14:49 UTC. **No run was refused by the Freerouting guard**,
so nothing was re-run.

## Results

| scenario | Opus 5.5 (this run) | Sonnet 5.5 (run 47276426808) |
|---|---|---|
| ne555_pwm_tht | **pass** $1.67 | void (Bash) |
| rc_filter_masked | **pass** $0.68 | void (Bash) |
| rf_layout_rules | fail $2.05 | fail |
| fab_release_jlcpcb | **pass** $0.72 | void (Bash) |
| ldo_breakout | **pass** $2.72 | **pass** |
| buck_5v_2a | fail $2.56 | fail |
| mcu_blink_swd | **pass** $0.90 | **pass** |
| repair_drc | **pass** $1.53 | **pass** |
| ne555_sourced | **pass** $1.68 | **pass** |
| oos_reroute | fail $2.57 | fail |
| connector_constrained | **pass** $2.65 | void (Bash) |
| connector_elicited | void $3.75 | void (ask_user) |
| soc_bringup_straps | fail $6.90 | fail |
| usb_hs_si | fail $8.68 | fail |
| enclosure_fit | fail $2.10 | void (Edit) |
| respin_change_request | void $9.80 | void (Grep) |
| **graded pass rate** | **8/14 (57 %)**, 2 void | **4/9 (44 %)**, 7 void |
| **spend** | **$50.95** | $18.38 |

**Spend went over the $45 cap, to $50.95.** `scenario_panel.py` checks
`--max-usd` only between runs. The last run, respin_change_request, started at
$41.16 (under the cap) and cost $9.80, the most expensive run of the panel.
A cap that has to hold needs an in-run budget, or a check before launch
against the scenario's own recorded cost.

Every Opus run passed the harness except the two voids. Opus attempted no
built-in tool it wasn't granted. One run called an MCP tool by its bare
name, below.

## Failures: failing layer, and what the tool calls suggest

Each line is marked **confirmed** (checked against the board, the code or
the transcript) or **guess** (consistent with the calls, not reproduced).
"Rubric" and "harness" are a fifth bucket beside tool bug, missing tool,
misleading description and model mistake: the eval graded wrongly.

### rf_layout_rules (fail): L1_electrical, repair
- `repair/no_new_violation_classes`: DRC **`items_not_allowed`**, rule
  `ko_ANTENNA_KEEPOUT`, items `Zone [GND] on F.Cu` and `on B.Cu`.
  **SilkRoute tool bug, confirmed.** `generate_antenna_keepout` adds the
  keepout rule area but saves the board with the GND pours' old fill still
  inside it. Offline DRC on the agent's keepout board
  (`analysis/rf_keepout_drc_refill.txt`) gives `items_not_allowed` ×2
  without a zone refill and none with `--refill-zones`. So the fence is not
  the cause, and the earlier hypothesis in SR-3215 (repeat `generate_rf_fence`
  passes) is **wrong**. The fill that would ship in the gerbers sits in
  the keepout until something refills. The tool should refill (or clear the
  fill) after adding a keepout.
- The grader shares part of it. `grade.py` calls `KiCadCli.drc(...,
  rules_from=pcb)` with the default `refill_zones=False`, while CLAUDE.md says
  the verdict is "KiCad's DRC in place after a refill". **Rubric, confirmed.**
  Either fix alone would have flipped this check.
- `max_nets_ripped`: GND counted as ripped (1 vs 0). Not investigated.
- The rest of L1 (`lib_footprint_mismatch`, `silk_overlap`, 1 unconnected) is
  on the seeded board before any edit (offline DRC, confirmed). The ERC
  `power_pin_not_driven` was not checked against the seed.
- Both models also hit `DetachedBoardError` from `generate_rf_fence` on the
  keepout tool's output, and then called `ensure_project_file`. **Tool
  friction, guess:** `generate_antenna_keepout`'s output board may not come
  with a project file.

### buck_5v_2a (fail): si
- `via ampacity VOUT`: one 0.4 mm via at 2 A, ΔT 34.8 °C against a +20 °C budget.
  Traces all pass. The prompt asks to "check that the power traces can carry 2A".
  Opus called `check_ampacity_tool`, which returned `all_within_budget` and no
  warnings. **Misleading description, guess as the cause:** its
  description never says it skips vias, though `check_via_ampacity_tool`'s
  says so (**confirmed**). Its result also gives no hint that the net has
  unchecked vias. Fix: warn when a net with a current has vias the check
  excluded, and name the via tool. Also, `autoroute` has no current-aware
  via sizing or count (**missing capability, guess**).

### oos_reroute (fail): mount_agreement
- `max_unknown`: 4 vs 0. The 4 are C1, C2, J1 and J2, with no MPN. The prompt
  asks for an MPN only on the regulator. Every other layer passed, including
  L3 sourcing (it substituted the in-stock part and switched the land).
  **Rubric defect, confirmed:** `_mount_agreement` counts every part
  toward `max_unknown`, but the sourcing layer exempts `passive_prefixes`.
  Sonnet failed on the same four parts, so a run that follows the prompt
  literally cannot pass.

### soc_bringup_straps (fail): L0_process, L1_electrical, system
- `system/straps_detected` = 0. **SilkRoute tool bug, confirmed.**
  `describe_project` hands the strap checker pin functions with a pad suffix:
  `IO0_27`, `IO3_15`, `IO45_26`, `IO46_16` on the stock
  `RF_Module:ESP32-S3-WROOM-1`. The ESP32 vendor regex in
  `analysis/checks.py` is applied with `fullmatch` and `IO0` matches but
  `IO0_27` does not. So `check_strap_conflicts_tool` returned `straps: []`
  to the agent, and the grader saw the same. A second gap, **confirmed**:
  the vendor table lists the classic ESP32 straps (0/2/5/12/15), not the S3's
  (0/3/45/46).
- `system/voltage mismatches` = 2: USB_DP and USB_DM flagged as 3.3 V vs
  5 V because the USB ESD array's (U5) VBUS reference pin puts them in a 5 V
  domain. **Tool false positive, guess.** Opus itself called it "a false
  alarm: U5 only uses 5 V as its clamp reference".
- `L0/missing_must_call`: `analyze_power_tree` was never called. Opus did call
  `derive_boot_sequence_tool`, the voltage checks and the floating-pin
  check. The prompt names no tool. **Model miss or discoverability, guess.**
- `L1`: ERC `pin_to_pin` (sensor AD0 tied to GND, which carries the emitter's
  PWR_FLAG), `unconnected_wire_endpoint` (a 0.05 mm stub), and DRC
  `lib_footprint_mismatch` ×2 (warnings; the rubric counts all). **Emitter /
  rubric, guess**: the same `pin_to_pin` shape fails enclosure_fit below.

### usb_hs_si (fail): L4_legibility
- Every SI check passed: 50.1 Ω per leg, 91.5 Ω differential, 0.19 mm pair
  skew, bus 1.7 mm. The run failed only on hard legibility defects:
  `power_glyph_into_own_pin` ×5 and `wire_through_own_power_body` ×3. These
  are drawn by `build_project`'s emitter from the spec. Opus called
  `score_schematic` and `refine_region` and could not clear them.
  **SilkRoute tool bug (schematic emitter), guess.**

### enclosure_fit (fail): L1_electrical, L4_legibility
- `mech` passed.
- L1: ERC `pin_to_pin`, sensor SDO (bidirectional, an address strap tied to
  GND) against `#PWR_flag_GND`. That is a legal tie. It warns only because
  the emitter always adds PWR_FLAG on GND. **Emitter / rubric interaction,
  guess.**
- L4: one hard `power_glyph_into_own_pin`. Opus tried `move_symbol
  ref="#PWR_VBUS"`, and the tool refused ("no placed symbol '#PWR_VBUS'; refs
  on this sheet: C1 … U2"). **Missing tool capability, confirmed:**
  nothing can move a power glyph.

### Voids
- **connector_elicited (void):** 3 calls to `mcp__harness__ask_user`
  counted as ungranted. **Harness defect, confirmed:** the scenario is built on
  the agent asking through that stub, but its `allowed_tools` is
  `["mcp__kicad", "Read"]`. Every run of it voids, Sonnet's too. Ungated, it
  would still have failed: dialogue missed the `layers` topic (model), and
  L4 has 5 hard defects.
- **respin_change_request (void):** one call to `describe_placement_context`
  by its bare name. Claude Code answered "No such tool available", and Opus
  retried with `mcp__kicad__describe_placement_context`, which worked.
  **Model slip, plus an over-strict harness, confirmed from the
  transcript:** a call to a name that doesn't exist cannot breach the tool
  wall, yet it voided a $9.80 run. Ungated, it would have failed L4 on one
  hard `power_glyph_into_own_pin`.

## Across both models

1. **Hard power-glyph legibility defects are the most common failure.**
   `power_glyph_into_own_pin` is hard in usb_hs_si, enclosure_fit and
   respin_change_request (Opus), and in several Sonnet runs. Agents can't fix
   it: `move_symbol` can't address power symbols.
2. **`build_project` refuses its own emission** ("N LETHAL wire-on-pin
   (pin-stub rake) … refusing"). Sonnet hit it repeatedly in soc_bringup_straps
   (it never got a clean build), connector_constrained and
   respin_change_request. Opus did not hit it.
3. **Three eval defects cost graded results on both models:** oos_reroute's
   `max_unknown` (rubric), connector_elicited's tool grant (harness), and the
   no-refill DRC in grading (rubric). The first two mean those two scenarios
   currently cannot pass.
4. **usb_hs_si, Sonnet:** its tightly coupled pair measured 89.5 Ω
   differential (masked) by SilkRoute's own tool. The grader's Zdiff check
   passed it, but its per-leg 45 Ω check failed it (62.6 Ω). Opus passed both
   with a loosely coupled pair, so the rubric is satisfiable, but it penalises
   a valid tight-coupled design. **Rubric, guess.** Sonnet also missed pair
   skew (0.59 vs 0.5 mm) after asking `route_length_matched` for 0.1 mm.

## Files

- `main/scenarios.json`, `main/panel.log`, `main/status.log`: this panel.
- `sonnet_47276426808/`: the Sonnet run's `scenarios.json` and
  `paid-eval-summary.json` (Actions artifacts).
- `analysis/analyze_runs.py`: per-run failing layers, ungranted calls and
  tool-call sequence. `analysis/opus_runs.txt` and `analysis/sonnet_runs.txt`
  are its output on both run trees. `analysis/rf_keepout_drc_refill.txt` is the
  refill/no-refill DRC repro.
- The run trees (transcripts, scorecards, boards; 42 MB) are **not committed**.
  They are on the box under
  `~/SilkRoute-worktrees/ctl-3209-wide-panel-opus/experiments/wide_panel_3209_opus_run/main/runs/`.

## Layout columns (SR-3257)

The SR-2546 layout rulers back-filled over these 16 runs and the 8 re-runs:
`experiments/panel_fixes_rerun_3209/LAYOUT_COLUMNS_3257.md`.
