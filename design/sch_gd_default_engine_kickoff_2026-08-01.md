# Making `engine="sch_gd"` the default — next-session kickoff (2026-08-01)

Epic **SR-710**. Supersedes `design/sch_gd_default_engine_kickoff_2026-07-31.md`
(PR SR-743, merged) — read this one first; the 07-31 doc is still accurate on the
traps but its blocker table and criterion-1 numbers are stale.

Session detail: `memory/project_742_755_combo_lock_20260731.md`,
`memory/feedback_combo_golden_is_post_rescue.md`,
`memory/project_710_session_20260731.md`.

The default is still `engine="legacy"` (`sch_writer.build_sch`, `engine: str =
"legacy"`). Flipping it is one line; everything below is about earning it.

⚠ **All measurements below are anchored at `origin/main@a91cbba2`.** `main` has
since advanced (PR SR-757, SR-778 at time of writing). Re-anchor before quoting a
number — that is exactly the mistake the 07-31 criterion-1 table made.

## Blockers — verified against the issue tracker, not PR badges

| blocker | issue state |
|---|---|
| SR-685 metadata/annotations | ✅ CLOSED |
| SR-706 multi-sheet | ✅ CLOSED |
| SR-626 macOS emit divergence | ✅ CLOSED (root cause was SR-624) |
| SR-658 vendor netlist merges | ⚠ **still OPEN** — every named arm merged (SR-715 → PR SR-731), so this is probably bookkeeping. Verify and close, or say what is left. |
| SR-705 edit-preservation | ⚠ **still OPEN** — but SR-720 (PR SR-740) and SR-738 (PR SR-739) are both merged and their issues CLOSED. Same: verify and close, or name the remainder. |
| byte-stability docstring | ✅ resolved in SR-716 |

**The 07-31 kickoff's "open PRs to land" is cleared**: SR-737 and SR-740 both merged,
SR-717 and SR-720 both closed. Lane D is done.

## Flip criteria — measured state

**1. Full gate train, `GATE_TRAIN_NO_DESELECT=1` — NOT met, but much closer.**

A full train ran on `fix/755-registry-combo-lock-frame` (see below) with the
normal ledger. Three groups run CONCURRENTLY, so wall = the registry group:

| group | result | wall |
|---|---|---|
| scaffold | ✅ 239 passed | 17 m 35 s |
| **registry** | ✅ **87 passed, 20 deselected** | 8 h 50 m |
| main | **1 failed**, 948 passed, 4 xfailed | 29 m 30 s |

The registry group — the one PR SR-771 changes — is GREEN, including the new
`test_pre_and_post_rescue_frames_really_differ` control. `main` went from 17
ledgered failures to **1**, `test_emit_golden_fast[lm2662]`.

⚠ **That one red was ALREADY FIXED on `main` before the train reported it** — SR-773
/ PR SR-774, merged 2026-08-01T15:33Z, same diagnosis (first bad `adc643b4`, SR-715;
stale golden, re-record not revert). The train ran on a branch cut from
`a91cbba2`, which predates it, and I filed a duplicate (SR-777, closed) off that
stale tree seven hours later. **Re-anchor on current `origin/main` and check the
tracker before filing off any long-running measurement** — an 8-hour train's
"pre-existing red on main" can be hours out of date by the time it prints.
So on current `main` the train's `main` group is expected clean.

⚠ Criterion 1 is `GATE_TRAIN_NO_DESELECT=1`, and the ledger now declares 20
combo-lock reds. **Declaring is not fixing.** The unscoped train is still red by
the size of the declared set.

**2. Netlist equivalence, production frame — NOT met, 1 of 3 root-caused.**
Fixed-combo frame: 99/99 green both tiers. Production (`run_on_spec`
auto-select) frame: **3 failed** — `tlv70033`, `lmr33630`, `tps59124`. These are
`@pytest.mark.slow` and absent from `ci_deselect.py`. Run `-n 5`; serially it
parks on `ltm4644` for over an hour and looks hung (1 h 55 m vs 4 h+).

`tlv70033` is now root-caused → **SR-770**. `lmr33630` and `tps59124` remain
unexamined; `tps59124` breaks with **no hand edit at all** (verified zero-shift
control), so it is a plain emit defect, not a lock/re-pose one.

**3. solar_charger regression under sch_gd — STILL NOT RUN.** Unchanged since
07-31. This is Lane A below.

**4. Legacy-vs-sch_gd serialized lex side-by-side, per fixture — NOT DONE.**

**5. Render + eyeball sample — partial.** Only `ltm4644`
(`renders/schematic/2026-07-31/717-body-aware-units-fix/`).

**6. Legacy stays selectable** — design constraint, no work needed.

## Ranked lanes

### Lane A — criterion 3: solar_charger under `engine="sch_gd"` ⭐ START HERE

The single highest-information run left, and **the only criterion needing no new
product code**. `tests/test_solar_charger_regression.py` is 108 lines with one
test (`test_solar_charger_lex_tuple_no_regression`) and **no `engine`
parameter** — it exercises legacy only. SR-706 unblocked this in July and nobody
has taken it.

115 parts, 4 copper layers, hierarchical sheets. Expect the **SR-708 size gate to
fire** (115 ≫ 30 parts) — the lever auto-selector silently skips, and SR-708 slice
1 (`RunResult.lever_selection`, merged as PR SR-732) is exactly the signal that
now reports it. Read that field first; if the selector never ran, every quality
number you take is the unselected default pass and says nothing about sch_gd's
real output.

Do it in this order and stop at the first hard failure — each step's answer
changes what the next one means:

1. Does it emit at all? (multi-sheet path, `build_multi_sheet_project`)
2. **Whole-project netlist compare via kicad-cli.** Not the in-process tier —
   see the trap below. This is the completeness gate.
3. ERC clean.
4. Lex + diagnose, legacy vs sch_gd, side by side. This doubles as the first
   real data point for criterion 4.
5. Render and **look at it** (`render_schematic`, then the `annotate-defects`
   skill). Criterion 5 is currently a one-fixture sample.

### Lane B — criterion 2: `lmr33630` and `tps59124`

Two unexamined production-frame netlist reds. The technique that paid off three
times on 2026-07-31: **bisect the failing property on ONE fixture**. A per-fixture
probe is seconds; the group it lives in is hours. Two traps in the recipe,
both paid for:

- Use the **merge commit into `main`** as the `good` end. A fixture that
  postdates a side branch makes every probe on that branch `SKIP`, and bisect
  returns a candidate list instead of an answer.
- When it still skips, restore the fixture into the tree with
  `git archive <ref> <fixture-dir> | tar -x -C .` and probe the candidate
  against its parent directly. Untracked, so bisect does not care.

Fold into SR-306 or file fresh — SR-306's own fixture list is stale
(`tps546c23`/`tps546c25`/`ltm4644` now pass; `tlv70033`/`lmr33630` were never
listed).

### Lane C — SR-742's remaining half: fix the drift, don't just declare it

The 2026-07-31 run measured all 99 corpus fixtures in all three frames and split
SR-742's reds into causes. **18 red**, matching the unscoped train's registry count
exactly. What is left is the fix work:

| fixture | cause | verdict |
|---|---|---|
| `crystal_damping_r` | `9e934859` (SR-431, PR SR-672) | regression, final lex 2→4 cosmetic |
| `compensation_network` | `9e934859`, same commit | **reviewed win**, 3→1 — regen |
| `mosfet_gate_drive` | `9e934859`, same commit | regression, 7→8 |
| `debug_header_bdm26` | `a6c68afd` (SR-280 overlay-short fold) | **reviewed win**, lex TIE — regen |
| `tlv70033` | `079fe41d` (SR-443) | regression → **SR-770** |
| `adp5052` | not bisected — ⚠ **~1 h per probe, so ~11 h for a bisect** | — |
| `tps25810` | not bisected; **not in SR-742's table** — an additional undeclared red | — |

⚠ **Three of these come from ONE commit.** `9e934859` re-recorded
`crystal_damping_r`'s EMIT golden and said so in its body; it touched no COMBO
golden, so all three selection changes went unrecorded. Expect this shape again:
a lever/geometry change re-records the emit golden it noticed and silently moves
selection on fixtures it did not.

Cheapest real progress here is `tps25810` (cheap probe) and the two reviewed-win
regens. Leave `adp5052` unless you can spare the overnight.

### Lane D — the 7 stale goldens SR-755 revealed

`bus_with_third_consumer`, `debug_header_cortex10`, `indicator_not_anchored`,
`mcu_reset_supervisor`, `timer_555_pwm`, `tps546c23`, `tps56a37`. Their recorded
combo predates SR-630's inclusion of the rescue in the recorder, so production
ships a lever the golden does not record.

⚠ **This is not cosmetic bookkeeping.** `<fx>.canon.sch` is ONE file read by
`check_emit_golden` (fixed frame, the `main` group — the tier that actually gates
emit work) and by `check_selection_golden` (production frame). Measured on three
of the seven: `emit_fixed(recorded) == canon` ✅ but `emit_auto == canon` ❌. **The
fast emit gate is green against a sheet no user receives.** Each fix is a reviewed
regen of the combo golden AND `canon.sch`, with renders + measurements, per
fixture — never blanket.

### Lane E — ride-alongs

SR-707 is unblocked (its gate was "SR-658 at zero", true since SR-715). SR-692 and SR-306
unchanged. SR-708 slices 2–3 open (measure the real per-candidate cost curve; then
raise the ceiling or budget it) — and slice 2 is a natural companion to Lane A,
which will fire the size gate.

## In flight

    SR-755     MERGED (PR SR-771) — the combo lock reads the frame its golden was
                    recorded in. Registry gate-train group green.
    SR-770     tlv70033 pierce HARD (Lane C). OPEN, unowned.
    SR-773     lm2662 stale emit golden since SR-715 — CLOSED by PR SR-774, already on
                    main. (SR-777 was my duplicate; closed.)
    PR SR-789  SR-742 — tps25810's combo golden, stale since SR-443. Picked up by
                    another session, so Lane C's `tps25810` row is spoken for.

## Traps this run paid for

- **`<fx>.combo.json` is the POST-rescue combo, not the registry pick.**
  `golden.select_combo` writes it that way deliberately (SR-630). Comparing it to
  `select_lever_combo_registry` is red BY CONSTRUCTION —
  `wheatstone_bridge_rail` had failed since the commit that enrolled it, whose
  subject is literally *"record the POST-rescue combo"*, and had never passed
  once. Before calling any selection red "drift", print all THREE values (pre,
  `select_combo`, committed golden) and classify. Only *neither matches* is real
  drift. See `memory/feedback_combo_golden_is_post_rescue.md`.
- **Diagnose canonical-to-canonical.** Diagnosing a RAW (pre-`canonicalize`) emit
  reported `(0,0,0,6)` on lm2662 where both canonical frames are `(0,0,0,0)`. A
  clean change reads as a six-violation regression if you compare across the
  canonicalization boundary. This nearly went into a bug report as a false finding.
- **Adjudicate on `registry._diag_lex_final`**, the FINAL shipped emit under the
  full diagnose lens — never the production serial lex, which is blind to
  diagnose-only kinds like glyph pierce. On `tlv70033` the serial lex is why the
  selector *chose* the worse combo in the first place.
- **A lever's auto-enable can be keyed on a sibling lever's identity.** `glue.py`
  turns on `power_glyph_refine` + `power_glyph_avoid_pierce` only `if
  connector_ic_owned:`. SR-443 flipped `tlv70033`'s pick and the pair went with it.
  Grep for that pattern before assuming a swap is lever-local (SR-770).
- **`WireSeg.net` is NOT the spec net.** Unchanged from 07-31 and still the most
  expensive trap in this subsystem — four shipped defects in one arc. Use
  `WireNetResolver`. See `memory/feedback_wireseg_net_is_not_the_spec_net.md`.
- **Only a kicad-cli whole-project netlist compare sees split/merge defects.** ERC
  is clean and the in-process tier unions wire ENDPOINT-to-ENDPOINT, so it is
  structurally blind to both a dropped drag and an endpoint landing in a
  segment's interior. Load-bearing for Lane A step 2.
- **A fresh worktree venv has no `pytest-xdist`.** The train's `main` group needs
  `-n 8 --dist=loadfile` and dies on `unrecognized arguments` without it.
  `python3 -m venv .venv && pip install -e ".[dev]" && pip install pytest-xdist`.
  And you DO need a per-worktree venv — the shared one's editable finder resolves
  to whatever tree it was installed from, which is not yours.
- **`pkill -f` matches its own invoking shell.** Killing "duplicate" measurement
  processes by pattern killed the tool call instead and left every worker alive.
  Kill by PID.
- **The registry group is `full`-only at ~11 h.** `fast` is the main group alone.
  Budget an overnight or the next criterion-1 run is another one.

## Before the flip

Once A–C are green, criterion 4 (legacy-vs-sch_gd lex per fixture) and criterion
5 (render + eyeball) are presentation work for the flip PR. Criterion 6 says the
flip must be **one default change, byte-identical for explicit-engine callers** —
so the PR that flips should touch `engine: str = "legacy"` and nothing else.
