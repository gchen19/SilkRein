# Making `engine="sch_gd"` the default — next-session kickoff (2026-07-31)

Epic **SR-710**. Follow-on to the 2026-07-30/31 run. Session detail:
`memory/project_710_session_20260731.md`,
`memory/project_gate_train_criterion1_20260731.md`,
`memory/project_715_hop_reroute_bonding_20260731.md`.

The default is still `engine="legacy"` (`sch_writer.build_sch`, `engine: str =
"legacy"`). Flipping it is one line; everything below is about earning the right
to change it.

## Where the blockers stand (verified against `origin/main`, not PR badges)

**Five of the six named blockers are done.**

| blocker | state |
|---|---|
| SR-685 metadata/annotations | ✅ closed |
| SR-706 multi-sheet | ✅ closed — `build_multi_sheet_project` on main |
| SR-658 vendor netlist merges | ✅ closed — last arm SR-715 merged (PR SR-731); `tps56a37` un-deselected |
| SR-626 macOS emit divergence | ✅ closed — root-caused as **SR-624** (`_run_once` shelled out to `kicad-cli sch erc` and let its flaky error count decide a de-stack), fixed by `82841c04`; **200/200 byte-identical emits verified on the macOS runner**. The emit tier now contains zero `subprocess` calls. |
| byte-stability docstring | ✅ resolved in SR-716 |
| **SR-705 edit-preservation** | ⚠ **the only one left** — choke point landed (PR SR-722), plus **SR-738** (PR SR-739, merged). Remaining: **SR-720**, PR SR-740 open. |

Also merged this run: **SR-708 slice 1** (PR SR-732 — `RunResult.lever_selection`).

Open PRs to land before building higher:

    SR-737  SR-717 — separated multi-unit part at its TRUE extent (ltm4644 floor → (0,0))
    SR-740  SR-720 — pin set carried through the pipeline + one end-of-pipeline check

Neither is stacked; both are `MERGEABLE` off current main.

## Flip criteria — measured state

Criteria 1 and 2 had **never been run** before this session. Both are now measured
and both are **red**. That is the headline: the blocker list was nearly clean while
the criteria that actually gate the flip were unknown.

**1. Full gate train, `GATE_TRAIN_NO_DESELECT=1` — RUN, not met.**
13 h wall across three groups on `origin/main@2dcf9233`:

| group | result | wall |
|---|---|---|
| scaffold | ✅ 239 passed | 17 m |
| main | 17 failed / 949 passed — **all 17 ledgered** | 1 h 07 m |
| registry | 18 failed / 88 passed — **8 UNDECLARED** → **SR-742** | 11 h 25 m |

⚠ Do not quote "zero unknown reds" for the train; that was scaffold+main only.

**2. Netlist equivalence, BOTH emit frames — RUN, not met.**
Fixed-combo frame: **99/99 green, both tiers** (with SR-715). Production
(`run_on_spec` auto-select) frame, never run corpus-wide before:
**3 failed / 96 passed** — `tlv70033`, `lmr33630`, `tps59124`. These are
`@pytest.mark.slow`, so outside the gate train, **and** absent from
`ci_deselect.py` — an undeclared set. Run it `-n 5`: serially it parks on
`ltm4644` for over an hour and looks hung (1 h 55 m vs 4 h+).

**3. solar_charger regression under sch_gd — NOT RUN.**
`tests/test_solar_charger_regression.py` has no `engine` parameter; it exercises
legacy only. SR-706 unblocked this and nobody has taken it.

**4. Legacy-vs-sch_gd serialized lex side-by-side, per fixture — NOT DONE.**

**5. Render + eyeball sample — partial.** Only `ltm4644` this run
(`renders/schematic/2026-07-31/717-body-aware-units-fix/`).

**6. Legacy stays selectable** — design constraint, no work needed yet.

## Ranked lanes

**Lane A — SR-742, the 8 undeclared registry reds.** Blocks criterion 1 and it is
the cheapest real progress. `select_lever_combo_registry` no longer picks the
combo each fixture's `.combo.json` records: 3 gained a lever, 4 lost one, 1
swapped. Per the test's own docstring each fixture is EITHER a reviewed win
(regen with renders + measurements) OR a selector regression — decided per
fixture, never blanket-regenerated. Two probably have owners already:
`tps7h4012` lost `fb_divider` (next to SR-599/SR-402) and `tlv70033` swapped
`connector_ic_compact` → `comb_planner`, which **silently drops
`power_glyph_refine` + `power_glyph_avoid_pierce`** because `glue.py` auto-enables
those only when `connector_ic_compact` fires. Also un-deselect the three stale
entries that passed: `same_net_doubled_wire`, `tps56a37`, `tps65263`.

**Lane B — the 3 production-frame netlist reds.** Criterion 2. `tps59124` breaks
with **no hand edit at all** (verified zero-shift control), so it is a plain emit
defect, not a lock/re-pose one. Start there; `tlv70033` and `lmr33630` are
unexamined. Fold into SR-306 or file fresh — SR-306's own fixture list is stale
(`tps546c23`/`tps546c25`/`ltm4644` now pass; `tlv70033`/`lmr33630` were never
listed).

**Lane C — criterion 3, solar_charger under sch_gd.** 115 parts, 4 layers,
hierarchical sheets. The single highest-information run left, and the only
criterion needing no new code — just wiring the existing regression to
`engine="sch_gd"` and reading what falls out. Expect the SR-708 size gate to fire
(115 ≫ 30), which is exactly the signal slice 1 now reports.

**Lane D — land SR-737 and SR-740**, then SR-720's real half. SR-740 is instrumentation
only, and its docstring records two measured dead ends so they are not retried:
seating pins with `PlaceNode.fixed` is **necessary but not sufficient** (downstream
passes still move them, scattered — `crystal_load_caps`'s `U1` ends 12.7 mm off
the sheet mode, the pipeline undoing the user's own edit), and no rigid-translate
correction rescues it (merged nets on `opamp_inverter`, spec 7 → emit 6). The real
fix is the architectural one SR-720 lists first, or making the ~118 `replace(part,
at_mm=…)` sites consult the pin.

**Lane E — ride-alongs.** SR-707 is now unblocked (its gate was "SR-658 at zero", true
since SR-715). SR-692 and SR-305/SR-306 unchanged. SR-708 slices 2–3 (measure the real
per-candidate cost curve; then raise the ceiling or budget it) are open.

## Traps this run paid for

- **`WireSeg.net` is NOT the spec net.** A Layer-2 template names its wires
  `XTAL:U1` while the spec calls them `XTAL1`/`XTAL2`. Four shipped defects from
  this in one arc (SR-658 `_translate_cap`, SR-715's gate, SR-738's re-pose guard).
  Resolve identity with `WireNetResolver`; never compare `.net` strings. See
  `memory/feedback_wireseg_net_is_not_the_spec_net.md`.
- **Only a kicad-cli whole-project netlist compare sees these.** ERC is clean and
  the in-process tier unions wire ENDPOINT-to-ENDPOINT, so it is structurally
  blind to both the split (a dropped drag) and the merge (an endpoint on a
  segment's interior).
- **An issue's stated mechanism can be backwards even when well-measured.** SR-715
  described a stub placed onto a trunk; tracing `WireSeg` construction showed the
  stub was placed clear and the trunk rerouted onto it *afterwards*. Fix the
  accept gate, not the producer.
- **Always run the no-op arm.** The SR-738 A/B first read 7/15 → 3/15; the
  zero-shift control showed `tps59124` broke with no edit at all, so the true
  figure was 4 → 0.
- **Pinning to the pipeline's own output measures nothing** — it is deterministic
  (0.00 mm drift). Perturb.
- **Read config from `origin/main`, not the working checkout.** `~/
  SilkRoute` is parked on `fix/505-stale-emit-goldens`; I misread `runs-on:` from
  it and had to correct the record.
- **PR lanes land on a random runner.** `ci.yml`/`pr.yml` request `silkroute-ci`,
  which the Mac, `silkroute-local` and `wsl-runner` all carry. Six "failures" this
  run were macOS cancellations with zero test failures (one never uploaded a log).
  With SR-626 closed this is now a flakiness/queueing nuisance rather than a
  correctness question, but it still costs re-runs. `nightly-heavy.yml` guards the
  class (SR-307); `ci.yml`/`pr.yml` do not.
- **The registry gate is `full`-only and ~11 h.** `fast` is the main group alone,
  which is why SR-742's drift accumulated unseen. Budget for it, or the next
  criterion-1 run is another overnight.

## Before the flip

Once A–C are green, criterion 4 (legacy-vs-sch_gd lex per fixture) and criterion 5
(render + eyeball) are presentation work for the flip PR itself. Criterion 6 says
the flip must be **one default change, byte-identical for explicit-engine
callers** — so the PR that flips should touch `engine: str = "legacy"` and nothing
else.
