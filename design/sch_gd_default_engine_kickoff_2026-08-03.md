# Making `engine="sch_gd"` the default — next-session kickoff (2026-08-03)

Epic **SR-710**. Supersedes `design/sch_gd_default_engine_kickoff_2026-08-02.md`.
Read this one: the 08-02 doc's Lane A is done, its Lane B is built and in review,
and **its criterion-3 verdict is out of date — the blocking short is fixed.**

⚠ **Measurements below are anchored at `main@c6041c02`.** Re-anchor before
quoting any of them. The 08-02 doc's own top trap was a duplicate issue filed off
an 8-hour-stale tree; this session hit the same shape twice more (see Traps).

## What moved (10 PRs merged)

    SR-805  SR-790 — sch_gd's solar_charger SHORT is FIXED.  ⭐ criterion 3 clears
    SR-804  SR-801 — Lane A: 47/68/115-part fixtures + the `large` tier
    SR-781  SR-126 — pierce-CLEAR actor enrolled at the ship frame
    SR-799  SR-797 — solar_charger netlist tier (lands red + ledgered, by design)
    SR-789  SR-742 — tps25810 combo golden regen
    SR-782  SR-712 — zones' filled_polygon parse
    SR-795  SR-712 SR-794 — bounded merge_close_lines decimation
    SR-803  SR-744 — meandered IFA arm
    SR-800 SR-793  — the 08-02 kickoff + its correction

    SR-807  SR-708 slice 3 — budgeted selection MERGED (mechanism only, default-OFF)
    SR-806  NEW — dual_ldo's flip-arm pierce (opened by SR-781's enrollment).

✅ **Integration verified.** SR-805's corpus run was taken on a pre-SR-781 base and
SR-781's 10 re-recorded goldens predate SR-805's stricter fuse gate, so neither PR's
evidence covered the combination. Re-run on merged `main@c6041c02`:
`test_emit_golden_fast` **98 passed, 1 failed** in 58 m — the failure is
`bjt_current_mirror`, the known declared red (SR-399/SR-452, "don't bless"), i.e.
identical to SR-805's isolated result. SR-805's fuse gate does not disturb SR-781's
re-records.

## Flip criteria — measured state

**1. Full gate train, `GATE_TRAIN_NO_DESELECT=1` — NOT met, and NOT re-run.**
Unchanged from 08-02: every registry red is named and declared, so the train is
green *under the normal ledger* and red unscoped by the size of the declared set.
⚠ **No gate train was run this session at all** — not for SR-805, not for SR-781, not
for SR-807. Three sch_gd changes landed on targeted verification plus their
authors' measurements. That debt is real and it is the single biggest reason
criterion 1 cannot be claimed.

**2. Netlist equivalence, production frame — NOT met, and the numbers are now
STALE.** `lmr33630` and `tps59124` are still the two open fixtures. ⚠ **Do not
reuse the 08-01 diagnoses.** SR-781 re-recorded `canon.sch` for BOTH
(`lmr33630` 31 lines, `tps59124` 2 lines) and SR-805 changed the terminal fuse
gate's C1 coloring. The recorded shapes were:

    tps59124 = MERGE   TRIP1 (R1.1, U1.17) ∪ GND (12 pins) → R1 shorted end-to-end
    lmr33630 = SPLIT   spec VIN {C1.1, C2.1, U1.2, U1.3}; emit drops U1.2 to an island

Re-measure both before root-causing. A split and a merge cannot share a cause;
SR-805 fixed a *merge* class, so `tps59124` in particular may have moved.

**3. solar_charger under sch_gd — ✅ CLEAR.** PR SR-805. `netlist_ok` False→True
(spec partition 114, emit matches exactly), emitted nets 127→128 (= legacy), ERC
`multiple_net_names` 1→0, lex `(1,79,309,238)` → **`(0,81,305,236)`**. The last
LETHAL clears for 2 HARD — lexicographically better — and sch_gd is **LETHAL-free
on solar_charger**, against legacy's `(3,177,459,334)` / `(25,156,458,334)`.

⚠ The 08-02 doc's suspected mechanism (the global-label placer stacking labels on
J6's 24-pin column) was **wrong**. The real cause: a `+3V0_Display` global label
sat *mid-span on a `Net-(C30-Pad2)` wire*, 30 mm from the other label. SR-271's
terminal fuse gate existed to catch exactly this and didn't, because its C1
coloring early-returned `if pt in parent: return find(pt)` — that anchor is
already a union-find node (the endpoint of its own stub), so it returned its own
component without ever testing the foreign segment it also lay inside.

⚠ Still true: the result is **unselected** (the SR-708 size gate fires at 47/68/115
parts) and `build_project` still cannot complete on solar_charger on either
engine (SR-791, `_compute_pad_bbox` → `KeyError: 'RVC0020A'`).

**4. Legacy-vs-sch_gd lex per fixture — still NOT DONE.** Unchanged.

**5. Render + eyeball — unchanged** (two designs from 08-01, plus `ltm4644`).

**6. Legacy stays selectable** — no work needed.

## Ranked lanes

### Lane 1 — SR-708 enrollment: measure, then flip ⭐ START HERE

PR SR-807 is **merged**, and it ships budgeted selection **default-OFF**. The
mechanism is on main; **the value has not landed** — no design selects
differently than it did yesterday. This lane is the measurement that decides
enrollment.

The five designs that sit above the ceiling and get no selection today:

| fixture | parts | one unselected pass |
|---|---|---|
| `tps65263` | 31 | ~74 s |
| `adp5052` | 34 | ~74 s |
| `solar_mcu_display` | 47 | 133.9 s |
| `solar_charger_pd` | 68 | 479.3 s |
| `solar_charger_full` | 115 | 1897.1 s |

Deliverable: a table of *what budgeted mode actually picks* at a few budget
levels per fixture, with the resulting lex, and an enrollment recommendation.

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    res = run_on_spec(spec, lever_budget_seconds=600)
    res.lever_selection   # combo, candidates_tried, budget_exhausted, est_pass_seconds

Design constraints already settled in SR-807 — do not relitigate:

* the budget is spent in **candidates**, never seconds. `candidate_budget(n,
  secs)` converts once, up front, via a static cost model. A wall-clock budget
  makes selection load-dependent and flakes `<fx>.combo.json`, `<fx>.canon.sch`
  and `test_registry_order_independent`. `test_budget_is_not_wall_clock` pins it.
* order-independence is **preserved**, not traded — the fold is rank-sorted, so
  truncation cuts at the same rank boundary for every permutation.
* `lever_budget_seconds` is CONTEXT, not a lever override.

⚠ Enrollment moves `tps65263` and `adp5052`'s emits and goldens. Those are
corpus fixtures with recorded `canon.sch` / `combo.json`, so enrollment is a
**golden re-record**, reviewed per fixture — never blanket, and re-record from
`check_emit_golden`, never from a sweep's rows.
⚠ Cost bound for planning: at 34 parts a *selected* pass is minutes; at 115 it is
≥ 7 h. Budget the session before starting the 115-part arm, or skip it and say so.

### Lane 2 — criterion 2: re-measure `lmr33630` + `tps59124`, then root-cause

Cheapest real criterion still open, and now partly unknown because SR-781/SR-805
moved both emits. Re-measure FIRST (`lmr33630` ~3 min, `tps59124` ~10 min on an
**idle** box — the "1 h 20 m for the pair" figure was measured at load 49).

⚠ These are `@pytest.mark.slow`; a bare nodeid run silently deselects them.

### Lane 3 — SR-797: the default engine merges nets on solar_charger

Untouched. Four merges, all electrically serious (a switching node shorted to
ground on `mcu_touch_display`; R6 shorted out and U5 REF tied to REF_RTN on
`charger_and_usb_pd`). The tier that catches them is on main via SR-799, landing
**red + ledgered**. One bisect per merge.

⚠ Lower priority than it looks *for the epic*: this is the **legacy** engine's
defect, and the epic's goal is to stop using legacy. It matters for anyone still
on the default today, not for the flip. Settle early whether it reaches the
corpus fixtures or is specific to solar's `use_cluster_architecture` path.

### Lane 4 — SR-742's fix half + the 7 stale goldens

Unchanged from 08-02. `crystal_damping_r` / `compensation_network` /
`mosfet_gate_drive` all trace to ONE commit (`9e934859`); `debug_header_bdm26` to
`a6c68afd`; `adp5052` not bisected (~1 h per probe). Plus the 7 stale goldens
SR-755 revealed. Each needs a reviewed regen of the combo golden **and**
`canon.sch` — never blanket.

### Lane 5 — SR-806 (small, well-specified)

The justify flip blocks the pierce-CLEAR actor on `dual_ldo_power_tree` at combo
`{}`. Pre-existing, not on the shipped frame (dual_ldo's recorded floor combo is
`{align_decaps, cap_caption_decrowd}`), declared inline in
`test_s0_lever_no_glyph_pierce_regression_on_vendor_switchers`. The declaration
binds in **both** directions, so fixing it fails the test until the entry is
removed — that is deliberate.

## In flight

    PR SR-807  SR-708 slice 3 — budgeted selection. lint+smoke green; `test` running
             at time of writing. Merge before starting Lane 1; Lane 1 is its
             enrollment half.
    SR-806     dual_ldo flip-arm pierce. OPEN, declared, not blocking.
    SR-791     build_project dies on solar_charger (KeyError 'RVC0020A'). OPEN.
    SR-797     legacy net merges. OPEN, tier ledgered on main.

## Traps this run paid for

- **The lint RATCHET is a second gate, and it is the one that fails you.** Both
  changed PRs went red on it *after* plain `ruff check` said "All checks passed"
  — SR-805 on `PLR0915` (a function crossing 50 statements), SR-807 on
  `I001`/`RUF023`/`UP045`. Run
  `kicad_mcp/.venv/bin/python .github/lint_ratchet.py --vs-base origin/main`
  locally before pushing. This is now three sessions in a row.
- **A default `pytest tests/test_sch_gd_registry.py` prints "12 passed" while
  DESELECTING 103.** The combo locks and `test_registry_order_independent` are
  `@pytest.mark.slow`. Read the deselect count on every sch_gd pytest line before
  calling it evidence. `-m slow -k order_independent` is ~70 s and covers the
  invariant most selector changes could break.
- **`python /tmp/probe.py` imports a SIBLING checkout.** A probe written to the
  scratchpad resolved `kicad_mcp` to `~/SilkRoute` and failed with
  a bogus `TypeError`. Pipe it via stdin (`python - < probe.py`) from the target
  worktree, or use a heredoc.
- **A red test can mean the BASELINE improved.** SR-781's CI failure read as a
  regression; the 4-frame A/B showed every lever-ON arm was byte-identical before
  and after, and the OFF arm had got *better*. The old assertion had been
  comparing an un-actored arm against an actored one — it was never the A/B it
  claimed to be. Measure both arms of both frames before believing the direction.
- **Merging N PRs does not give you N CI runs on the result.** The workflow's
  concurrency group cancels superseded runs, so the intermediate merge commits
  show `cancelled` and only final HEAD is actually validated. That is fine, but
  check final HEAD explicitly rather than reading "8 merges, 8 green PRs" as
  "main is green".
- **Independently-verified PRs are not verified TOGETHER.** SR-805's corpus golden
  run was taken on a pre-SR-781 base, and SR-781 re-recorded 10 goldens without
  SR-805's stricter fuse gate. Neither PR's evidence covered the combination. Run
  the integration check on merged main — `git merge-tree` clean is not enough
  (see `shared_seam_epics_need_integration`). ✅ Done here and it came back
  clean, but that was luck as much as design: the check cost 58 min and would
  have been the only thing standing between a stricter fuse gate and 10
  freshly-recorded goldens.

## Box notes

The box is shared and was running another session's gate train (`-n 8`) for most
of this one; the CI runner is the same box, so PR `test` jobs queued behind it
(one took 1 h 08 m). `test_emit_golden_fast` over 99 fixtures took **63 min**
under that contention. Measure the box before quoting any cost, and prefer
back-to-back over interleaved.
