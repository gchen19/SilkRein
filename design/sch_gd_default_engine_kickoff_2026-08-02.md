# Making `engine="sch_gd"` the default — next-session kickoff (2026-08-02)

Epic **SR-710**. Supersedes `design/sch_gd_default_engine_kickoff_2026-08-01.md`
(PR SR-779 + correction PR SR-793). Read this one; the 08-01 doc's lane ranking is
spent — its Lane A is done and its Lane D changed shape.

Session detail: `memory/project_742_755_combo_lock_20260731.md`,
`memory/feedback_combo_golden_is_post_rescue.md`,
`memory/feedback_reanchor_after_long_runs.md`.

⚠ **Measurements below are anchored at `main@2c5ce49b`.** Re-anchor before
quoting any of them — see the re-anchor trap at the bottom, which cost a
duplicate issue this run.

## What moved

- **SR-755 MERGED** (PR SR-771). The registry combo lock now reads the frame its
  golden was recorded in. Full gate train on that branch: scaffold ✅ 239,
  **registry ✅ 87 passed / 20 deselected (8 h 50 m)**, main ❌ 1 (pre-existing,
  already fixed on main by SR-773).
- **Criterion 3 RUN for the first time** (SR-796) — see below. It is the first
  criterion to move from NOT RUN to answered.
- **SR-797 filed**: the legacy engine merges four nets on solar_charger.
- **SR-708 slice 2 measured**: the cost curve, and a second finding that reframes
  slice 3.
- **SR-770 re-scoped**: its headline symptom is fixed by in-flight PR SR-781.

## Flip criteria — measured state

**1. Full gate train, `GATE_TRAIN_NO_DESELECT=1` — NOT met.** Every registry red
is now named, caused and declared (20 combo-lock entries with per-fixture
verdicts), so the train is green *under the normal ledger*. Criterion 1 runs
**unscoped**, so it is still red by the size of the declared set. Declaring is
not fixing.

**2. Netlist equivalence, production frame — NOT met, 1 of 3 root-caused.**
`tlv70033` → SR-770. `lmr33630` and `tps59124` still unexamined. `tps59124` breaks
with **no hand edit at all** (verified zero-shift control) ⇒ plain emit defect.

**3. solar_charger under sch_gd — ANSWERED, conditionally.** See Lane A.

**4. Legacy-vs-sch_gd lex per fixture — first real data point exists** (the
solar table below); the per-fixture corpus sweep is still NOT DONE.

**5. Render + eyeball — two designs now**
(`renders/schematic/2026-08-01/796-solar-charger-sch-gd-vs-legacy/`), plus
`ltm4644` from 07-31.

**6. Legacy stays selectable** — no work needed.

## Criterion 3 result (SR-796) — the number that matters

| | `mcu_touch_display` (47 p) | `charger_and_usb_pd` (68 p) |
|---|---|---|
| emits | sch_gd ✅ 103 s · legacy ✅ 0 s | sch_gd ✅ 384 s · legacy ✅ 0 s |
| **netlist (kicad-cli)** | **sch_gd ✅** · legacy ❌ 66→63 | **sch_gd ✅** · legacy ❌ 66→65 |
| ERC errors | sch_gd **2** · legacy 3 | sch_gd **8** · legacy 12 |
| canonical lex | sch_gd **(7,10,132,115)** · legacy (8,30,135,52) | sch_gd **(0,14,132,90)** · legacy (14,58,184,125) |

sch_gd reproduces the spec's net partition on both sheets; **the default engine
does not**. The whole ERC delta is `power_pin_not_driven`; every other ERC error
appears in BOTH arms, so it is spec-side. That is why the control arm had to run
before any number was quoted.

⚠ **The SR-708 size gate fired on both sheets** (`ran=False, reason=size_gate`, 47
and 68 parts vs ceiling 30). sch_gd is beating legacy **with its lever selector
switched off**. The render shows its remaining defects concentrated on exactly
two parts — a 24-pin connector and a 48-pin MCU whose pin columns carry stacked
overlapping labels — i.e. precisely what the skipped levers exist to fix.

## Ranked lanes

### Lane A — build large fixtures ⭐ START HERE

This is the gate on everything else, and it is the finding that surprised me:

| parts | corpus fixtures |
|---|---|
| 0–9 | **82** |
| 10–19 | 13 |
| 20–29 | 2 (`tps546c25`, `tps59124`) |
| 30–39 | 2 (`tps65263` 31, `adp5052` 34) |

**The corpus tops out at 34 parts.** Only two fixtures exceed the size-gate
ceiling, and both get the unselected pass. So:

- SR-708 slice 3's own stated gate — "full-corpus serialized-lex sweep, **larger
  fixtures**" — **cannot be satisfied**; there are no larger fixtures. Any
  ceiling change validated against today's corpus is validated against nothing.
- Criterion 3's verdict cannot be finalised, because a selected sch_gd at 47/68/115
  parts has never been observed.

Build fixtures at ~45, ~70, ~115 parts. solar_charger's two sheets are the
obvious donors — they already extract cleanly via `extract_spec` and both are
netlist-verified under sch_gd, so they are known-good targets rather than
guesses.

⚠ Cost bounds the design of this lane. Measured single **unselected** pass:
0.2 s @ 3 p, 35 s @ 24 p, 74 s @ 34 p, 103 s @ 47 p, 384 s @ 68 p — roughly
N^2.4. Selection multiplier ×4.2 @ 3 p, ×14.1 @ 8 p and rising with
lever-richness. So a selected 115-part design is a **~5 h** run. Large fixtures
cannot join the routine tier; plan them as a `slow`/nightly set from the start.

⚠ Part count is the wrong axis anyway: `mcu_quad_decoupling` is 8 parts / 4.3 s,
`led_bank4` is 9 parts / 0.3 s. Cost tracks pins and density.

### Lane B — SR-708 slice 3: budgeted mode, not a raised ceiling

Given N^2.4, doubling the ceiling to 60 parts costs ~70 min per design. Raising
it is not viable. Recommendation on the issue: run candidates against a
**wall-clock budget**, keep the best so far. Two conditions:

- the report must say the budget truncated the search (`lever_selection` already
  has the shape — add `budget_exhausted` / `candidates_tried`), else a partial
  search reads as a complete one. That is exactly the failure slice 1 fixed for
  the size gate; do not reintroduce it one level up.
- a budget-truncated search is order-dependent. Either preserve the
  order-independence the rank fold guarantees today
  (`test_registry_order_independent`) or state explicitly that budgeted mode
  trades it away.

Needs Lane A first to have anything to validate against.

### Lane C — SR-797: the default engine merges nets

Four merges on solar_charger, all electrically serious:

| sheet | merge |
|---|---|
| `mcu_touch_display` | `GND` swallows `{C28.2, D3.2, L4.2, Q1.3}` — **a switching node (inductor + diode + FET) shorted to ground**; `/+3V0_Display` swallows `{C30.2, J6.18}`; `{C32.2,J6.22}`+`{C33.2,J6.23}` fuse |
| `charger_and_usb_pd` | `{R6.1, R6.2, U5.9, U5.10}` fuse — R6 shorted out, U5 REF tied to REF_RTN |

The netlist tier that catches them is **PR SR-799** (landing red + ledgered, 3 s
for 4 cases). Root-causing the merges is untouched. One bisect per merge; the
Lane-B recipe from the 08-01 doc applies.

Unknown worth settling early: does this reach the corpus fixtures, or is it
specific to the `use_cluster_architecture` path solar_charger uses?
`test_netlist_equivalence` is green on the fixed-combo frame, which suggests the
latter.

### Lane D — criterion 2: `lmr33630` and `tps59124`

Unchanged from 08-01. Start with `tps59124` — the zero-shift control already
proves it is a plain emit defect.

### Lane E — SR-742's fix half

| fixture | cause | verdict |
|---|---|---|
| `crystal_damping_r` | `9e934859` (SR-431, PR SR-672) | regression, lex 2→4 cosmetic |
| `compensation_network` | `9e934859`, same commit | **reviewed win**, 3→1 — regen |
| `mosfet_gate_drive` | `9e934859`, same commit | regression, 7→8 |
| `debug_header_bdm26` | `a6c68afd` (SR-280 fold) | **reviewed win**, lex TIE — regen |
| `tlv70033` | `079fe41d` (SR-443) | → SR-770, symptom fixed by PR SR-781 |
| `adp5052` | not bisected — ⚠ **~1 h per probe** | — |
| `tps25810` | **PR SR-789**, another session | — |

⚠ Three come from ONE commit, which re-recorded the emit golden it noticed and
silently moved selection on two fixtures it did not. Expect that shape again.

Also here: the **7 stale goldens SR-755 revealed** (`bus_with_third_consumer`,
`debug_header_cortex10`, `indicator_not_anchored`, `mcu_reset_supervisor`,
`timer_555_pwm`, `tps546c23`, `tps56a37`). Each needs a reviewed regen of the
combo golden **and** `canon.sch` — never blanket.

## In flight

    PR SR-799  SR-797 netlist tier — CI green, ledgered, ready.
    PR SR-793  kickoff correction — CI green.
    PR SR-789  SR-742 tps25810 — another session.
    PR SR-781  SR-126 pierce-CLEAR enrollment — clears SR-770's HARD. Check before
             touching SR-770.
    SR-770     re-scoped: symptom fixed by SR-781; what survives is the lever
             COUPLING (auto-enable keyed on `if connector_ic_owned:`) and the
             selector's blindness to pierce.

## Traps this run paid for

- **Re-anchor after a long run.** An 8-hour train reports against the commit it
  was CUT FROM. I filed SR-777 seven hours after SR-773/PR SR-774 had already fixed the
  same red with the same diagnosis. Re-fetch, re-run at current `origin/main`,
  and search the **fixture name** in the tracker before filing.
- **Check for an in-flight PR before fixing a diagnosed bug.** SR-770 was fully
  diagnosed and ready to fix; PR SR-781 already clears it. One measurement on both
  trees ("shipped lex (0,1,0,1) vs (0,0,0,1)") saved the duplicate.
- **`ruff check` passing is NOT the lint gate.** There are two: plain ruff, and
  the **ratchet** (`.github/lint_ratchet.py --vs-base origin/main`), which
  forbids ADDING findings vs merge-base. PR SR-799 went red on E501/ISC004/PERF401/
  RUF059 after plain ruff said "All checks passed". Run the ratchet locally.
- **Always run the control arm.** Criterion 3's whole result is the control:
  sch_gd's ERC errors look bad in isolation, and are strictly better than legacy's.
  Everything common to both arms is spec-side.
- **Diagnose canonical-to-canonical.** A RAW pre-`canonicalize` emit reported
  `(0,0,0,6)` where both canonical frames are `(0,0,0,0)`.
- **`<fx>.combo.json` is the POST-rescue combo** (SR-630). Comparing it to
  `select_lever_combo_registry` is red by construction.
- **A fresh worktree venv has no `pytest-xdist`**, and you do need a per-worktree
  venv — the shared one's editable finder resolves to the tree it was installed
  from.
- **`pkill -f` matches its own invoking shell.** Kill by PID.

## Before the flip

Criterion 6 says the flip must be **one default change, byte-identical for
explicit-engine callers** — the PR that flips should touch `engine: str =
"legacy"` and nothing else.
