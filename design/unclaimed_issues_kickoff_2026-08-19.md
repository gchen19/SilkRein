# Unclaimed-issues kickoff — the next set of lanes (2026-08-19)

Tracking issue **SR-1029**. This doc hands the next session(s) the remaining
unclaimed lanes, with the measured evidence, tooling patterns, and traps from
the 2026-08-18/19 sprint that closed **SR-955 SR-994 SR-1004 SR-863 SR-923 SR-997 SR-954
SR-832 SR-817** (PRs SR-1008, SR-1019–SR-1023, SR-1026–SR-1028) and filed **SR-1025**.

⚠ **Anchored at `main@b22d429f`** (post-SR-817 merge). Re-anchor before quoting
any measurement — this sprint alone moved 15 fixtures' goldens (SR-954), added
two selection floors (SR-997), and re-recorded 4 combo goldens; several issue
bodies below carry numbers that are already stale against this head.

⚠ **Check `claim.py status` first.** At writing, no claim is alive; the
`in-progress` labels on SR-999/SR-1001/SR-590/SR-604/SR-707/SR-734/SR-247/SR-622/SR-838/SR-1010
are EXPIRED claims whose branches may hold unpushed work — `--adopt` +
`git worktree list` (feedback: an "empty" expired branch once hid an unpushed
local commit). The **SR-1009–SR-1016 datasheet-placement family belongs to the
SR-1010 agent's arc** — its claim expires and revives; leave that family alone
unless its whole arc is clearly abandoned.

---

## How the last sprint worked (repeat this)

1. **Adjudicate before touching** — for any "selection/golden drifted" claim,
   `emit_fixed` byte-compare recorded-vs-live FIRST (2 of 3 combo-lock reds
   were output-neutral fossils; only the byte-differing one needed the full
   3-signal review: diag lex+kinds, kicad-cli netlist partition vs SPEC,
   renders eyeballed).
2. **Sweeps are the honest instrument** — the train never runs the selection
   gate; a local `select_combo` sweep over all 100 combo goldens (~2 h at
   `-P 4`) is what proves "no pick moves". Canonical row (fresh subprocess per
   fixture, `PYTHONPATH=$PWD` from the worktree's `kicad_mcp/`):

   ```python
   # scratchpad/sweep_stability.py <fx>   (PYTHONPATH=$PWD, sys.path pin + assert)
   from kicad_mcp.authoring.sch_gd.verification import golden
   recorded = json.loads((golden.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
   live = golden.select_combo(fx)
   print(fx, "MATCH" if live == recorded else "MOVED", recorded, live)
   ```

   Mover adjudication = `cached_run_once` both combos → `serialize_to_file`
   under `golden.SERIALIZE_KW` (deep-copy geometry/parts!) →
   `corpus_render.diagnose` + `netlist.compare(emitted, spec_netlist)` +
   `render_schematic`, per arm. Regens go through
   `SCH_GD_UPDATE_GOLDENS=1 golden.check_selection_golden(fx)` — never by hand.
3. **Sabotage-test every new gate** — revert the product change (product files
   ONLY: `git stash push -- <paths>`), the gate must go red. Two of this
   sprint's gates were vacuous on the first draft (SR-832's spread-out seeds
   never engaged `_project_nonoverlap`; a permutations()[:6] sample fed a
   stub the same trigger 6 times).
4. **Lens design rule** — any per-step final-frame lens must hold the final
   frames' **(lethal, HARD, soft) lex**, never one slot: a soft-only compare
   re-created the tps56a37 composition trap (+2 HARD) the SR-734 docstring
   warns about, measured live in SR-954's lane.

### Operational traps (all paid for this sprint)

* **Worktree imports**: `PYTHONPATH=$PWD` from `<wt>/kicad_mcp/` beats the
  venv's editable finder here; assert `"<wt-name>" in kicad_mcp.__file__`
  in every probe script anyway.
* **Never edit/stash product files while ANY sweep or train is live** — the
  sweep's subprocesses import the live tree per row. A sabotage-test's stash
  window overlapping a background sweep produced false MATCH rows
  (source_follower was found only by the affected-set re-run).
* **Long background jobs get killed** by other agents' process cleanup —
  `setsid nohup … & disown` + a Monitor on the PID survives; plain
  `run_in_background` bash was killed three times.
* **Repro scripts**: one out-path per seed/arm — `build_project`'s
  `.kicad_mcp.lock.json` sidecar makes a shared path self-contaminating.
* Registry combo locks run via `-m "" -k 'test_registry_selects_recorded_combo
  and <fx>'`; `pytest -m slow <non-slow-id>` collects NOTHING (rc=5).
* CI `test` "runner lost communication" = this box starved by local runs, not
  code — free load, `gh run rerun --failed`.
* Ratchet caps (PLR0915/PLR0911): pay back by behaviour-preserving extraction
  (`_try_rescue_rung` pattern), never `--update`.

---

## The lanes, ranked

### Lane A — SR-878: the legibility floor scores an UNSHIPPED frame (bug, the false-LETHAL producer)

The floor bakes a per-fixture `combo` into `legibility_floor_baseline.json`
that is not the shipped combo on ~20 of 33 fixtures — it produced a false
LETHAL on lmr33630 and would have enshrined one on tps546c25. The issue offers
(1) a data-only re-record of the 20 entries at the shipped combo, and (2) the
durable fix — derive the combo from `<fx>.combo.json` at test time, baseline
stores counts only. (1) makes (2) safe.

**⚠ The issue's 20-row table is STALE twice over**: it predates SR-984's scorer
re-pricing AND this sprint's regens (SR-954 moved 8 recorded combos, SR-923/SR-863/
SR-1004 three more). Step zero is re-deriving the mismatch set on this head —
compare `legibility_floor_baseline.json`'s baked combos against every
`<fx>.combo.json`. The two named consumers that must move with the frame:
`test_sch_gd_connector_ic_compact.py::test_ships_match_recorded_combos` and
`test_sch_gd_scaffold.py::test_flag_reassign_clears_coincident_flag_pierce_at_floor_combos`.
Cost: ~33 cold emits per measured pass + renders where a tier moves. The
floor group runs in the train's `fast` tier (~4-5 min), so verification is
cheap once the re-record is cut. Option (2) permanently retires the drift
class — the same shape as SR-941's verdict-grid reconciliation, and the ledger
machinery (`test_ci_deselect_ledger`) is the enforcement precedent.

### Lane B — SR-816: candidate_budget prices an O(N²) candidate like a 20 s one

SR-817's half is DONE (the rescue is metered; the k=1 contract holds cold). The
search half remains: candidate #6 in rank order is the orient candidate whose
gate is an O(N²) emit-and-score, so budgets buying ≥6 candidates overrun
6-15× (measured tables in the issue; k=16 on tps65263 = 2 h 06 m and STILL
`budget_exhausted` with pick `{}`). Options to weigh — this may be a
`needs-decision` deliverable more than code:

* per-candidate pricing (charge orient at its measured O(N²) estimate, grid
  candidates at ~20 s-equivalents) — keeps the budget honest, stays a static
  model (⚠ the budget must NEVER read wall clock — determinism, see
  `test_budget_is_not_wall_clock`);
* or cap the allowance below the orient boundary unless the budget clears the
  O(N²) estimate explicitly.

Keep SR-708's doctrine: budget in CANDIDATES, converted once from a static cost
model. The SR-817 correction section appended to
`design/sch_gd_708_budgeted_selection_2026-08-02.md` has the full context.
🛑 Do not enroll budgeted selection anywhere as part of this (memory:
`project_708_enrollment_20260803`).

### Lane C — SR-940: three fixtures cost 25–51 min PER TEST (slow-tier shard sizing)

tps59124, mcu_decoupling_congestion, tps7h4012. Measurement lane: profile
where the time goes before proposing anything (memory:
`feedback_pin_world_position_is_hot` — unmemoized pin parsing once turned
11 min into 1 h+; `project_801_large_fixtures` — cost ~N^3.0). Cross-link:
tps59124 is now the ledger's ONLY combo-lock fixture, declared red on ALL
THREE golden gates (registry + selection + emit_fast, the last declared in
SR-954's PR) — if Lane D adjudicates its drift, its cost profile decides
whether the regen is even affordable. `--durations` output from the train
logs (`kicad_mcp/logs/gate_train/`) is free evidence; a cancelled job prints
NO durations (feedback: instrument must survive the failure).

### Lane D — SR-877 + SR-920 + the tps59124 adjudication (one displaced-label cluster)

* SR-877: lmr33630's netlist-correcting trajectory ships a diag-frame
  `inter_net_wire_crossing` the old (netlist-wrong) one avoided — no gate
  carries it (production lex is blind; only diag sees it). Exit condition is
  written in the issue: diag lex back to ≤ (0,0,1,9) with netlist GREEN, or
  a tracked-floor decision.
* SR-920: tps59124 ships 2 ship-frame HARDs after SR-915 (a displaced sibling's
  GND stub through a neighbour resistor's body).
* The tps59124 pick drift (recorded `{orient, coupled_mirror, pin_anchor,
  port_labels}` vs live `{derake_body_ride, port_labels}`) is the standing
  un-adjudicated red behind all three of its declared gates.

These share a mechanism family (post-SR-915 displacement collateral) and both
touch `placement.py` territory — ⚠ coordinate with the SR-827–SR-829 lane before
changing placement internals. **SR-832's exit gate now exists**:
`test_sch_gd_placement_order.py::test_solve_layout_node_order_independent`
(declared red; 50/720 distinct layouts). Whoever fixes SR-827/SR-828/SR-829
un-deselects it — and those fixes are placement-wide regens, so land them
BEFORE any hand-tuned fix for SR-877/SR-920 or the tuning gets re-broken.

### Lane E — SR-976: the selector ranks on phantom pin text (the SR-692 split, one level up)

Well-specified in the issue: the narrow question is whether
`_build_candidate`'s lex takes `drop_hidden_pin_names` ALONE (the one
behaviour SR-692's guard now takes). Needs the paired corpus
`test_selection_golden_slow` sweep + reviewed regens for movers. This
sprint's sweep tooling cuts the issue's ~3.5 h/arm estimate to ~2 h at
`-P 4`. 🛑 Do NOT flip the selector's lens to full `faithful_pin_text` —
measured to move 5 picks vs the narrow 2 (SR-692's own sweep). Note the SR-997
whole-pick short floor and SR-954's `soft_final_frame` lens both now sit
downstream of this lex — re-read `Lever.accept` before assuming the issue's
mechanism description still matches the code.

### Lane F — CI hygiene bundle: SR-931, SR-810, SR-903

* SR-931: 4 nightly reds under `-n 8` that pass serially — symbol-provisioning
  race suspected (memory: `feedback_shared_symbol_cache_race` — the symbols/
  cache is box-wide with NO lock; that is the first hypothesis to test, and
  `project_shared_runner_tmpdir_965` is the second: 9 runners share TMPDIR).
  Measure the RATE (N≥50) before blaming anything (feedback:
  `flake_rate_before_blaming_a_commit`).
* SR-810: nightly-heavy killed by the 480-min timeout every night — needs lane
  re-sharding or the SR-940 cost work first (the two are coupled: the 3 slow
  fixtures drive the shard shape).
* SR-903: the macOS runner wedged `offline+busy` — infra, may just need the
  box owner; scope-check before sinking time.

### Lane G — SR-796: solar_charger under engine="sch_gd" (criterion 3, never attempted)

The one remaining never-run measurement from the SR-710 epic. solar_charger is
115 parts / multi-sheet — above the size gate, so the emit is the unselected
default pass; the deliverable is the regression run + a verdict, not tuning.
`feedback_solar_charger_regression_check` + `_solar_score_subprocess.py`
(pins its own PYTHONHASHSEED) are the harness. Budget a full day: emit alone
is ~30 min-class (SR-801: cost N^3.0), and the multisheet path has its own trap
(`project_706_multisheet_20260730`: a wired local net has NO label ⇒
cross-sheet SPLIT).

### Smaller / follow-your-nose

* **SR-1025** (filed this sprint): port-label slide needs part-ANNOTATION
  zones; blocked on a nominal-position helper (annotation boxes are
  serialize-time-parsed today). Exit: bq25622_charger's two scaffold ceilings
  back to 0. Repro probe shape is in the issue.
* **SR-920 / SR-877 renders**: `renders/schematic/2026-08-19/954-*` (main
  checkout) hold fresh per-arm renders of several relevant fixtures.
* **SR-247**: unblocked by SR-997 but its re-record must be REDONE on the fixed
  selector (the branch's recorded combos predate both SR-997 floors and SR-954's
  lens) — the un-shipped branch `feat/247-outward-justify-default-on` holds
  the flip + the `scan_247_visual_shorts` instrument.
* **Unlabelled issues** (SR-976, SR-940, SR-920, SR-877, SR-816): label them when
  claimed — an unlabelled issue is invisible to triage.

## What NOT to pick up

* SR-1009–SR-1016 (datasheet placement) — the SR-1010 agent's active arc.
* SR-984/SR-985/SR-986/SR-550 — the SR-1006 aesthetics arc (another active agent;
  SR-985 rung 2 was on PR SR-1024 at writing).
* SR-999/SR-1001 — expired claims WITH branches (`fix/999-*`, `fix/1001-*`);
  adopt, don't fork.
* SR-485 (blocked), SR-562/SR-595/SR-596/SR-1016 (deferred by design).
