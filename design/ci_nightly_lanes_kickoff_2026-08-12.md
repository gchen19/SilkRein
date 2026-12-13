# CI nightly lanes next-session kickoff — SR-810 remainder cap, SR-930 goldens, SR-931 CWD, SR-871 close-out, fixture cost

Both nightly lanes were red for 20+ consecutive nights. They are now honest: the
default lane's failure list **equals the ledger**, and the heavy lane completes 2 of
3 shards. Five follow-ups remain, four of them small.

## Where we are (do not re-derive)

`SR-809` → PR SR-812 and `SR-810` → PR SR-813 are **merged and validated on `main`**. Nine
nights of runs are recorded on those issues; the numbers below are measured, not
estimated.

**Settled facts (measured this arc — trust, don't re-run):**

- **Default nightly: 27 → 1 failure**, the survivor being
  `test_emit_golden_fast[bjt_current_mirror]` (declared, SR-692). `STATIC_DESELECT`
  went **50 → 6**. Zero undeclared on 4 of 6 nights.
- **The lane runs on the right box.** All 5 prior nights landed on `wsl-runner`;
  since the `silkroute-baseline` pin (registered on runner id=2 only) it has landed
  on `silkroute-local` every time. Cron moved 09:00 → 05:00 UTC — short lane first.
- **openEMS went from DEAD to green.** It failed its bindings guard in 7 s every
  night and had never executed a test. Now 24/24, bindings guard 9 for 9. Fixed by
  SR-812's `setup-env` provisioning **plus SR-841** — `.venv/bin/pip` is unrunnable in
  every venv that action builds (build-in-temp + rename breaks console scripts);
  use `python -m pip`.
- **Shard timings are stable to within seconds run-over-run:** `registry` ~55-64 min
  (cap 240), `corpus-sweeps` ~2h00m (cap 240), `remainder` **times out at 180, eight
  times**.
- **`registry`'s failure set == its ledger entries exactly** (5, zero undeclared).
  `corpus-sweeps`' 5 are SR-306's set and are **not** in `ci_deselect.py` at all —
  heavy-only reds never got entries because the lane never finished.
- **The cost tail is three fixtures**, from real `--durations`:

  | fixture | registry | selection_golden | netlist_equiv |
  |---|---|---|---|
  | `tps59124` | 2781 s | 3086 s | 2924 s |
  | `mcu_decoupling_congestion` | 2055 s | 2191 s | 2161 s |
  | `tps7h4012` | 1488 s | 2045 s | 1453 s |

- **`freerouting-bbox` is SR-307's 7, unchanged for 9 nights** — unmoved even by SR-559
  (PCB routing) and SR-850 (`board_placer.py`).
- **The partition guard has never failed**, across every shard of every run including
  cancelled ones. It absorbed new `@slow` tests automatically: 449 → 453 → 458.

## Lane A (primary) — SR-810: raise `remainder`'s cap, then measure — PR SR-935 open

**Question:** what is in `remainder`'s tail? Eight runs have inferred it from
progress dots; none has named it.

**The one-line change:** `remainder` timeout **180 → 300** in
`.github/workflows/nightly-heavy.yml`.

**Why 300 and not 240:** it reaches **>93% within 51 minutes** then spends 2h+ on the
rest, every time. 240 may still clip it, and a clipped run costs a night and yields
nothing — because **a cancelled job emits no `--durations`**. That single fact is why
this has taken eight runs.

**Note the irony to fix while you are there:** `remainder` has the *smallest* cap
(180) of the three shards and is the only one that cannot finish; the other two have
240 and land at 1h and 2h. The 180 was set on the assumption that the complement
shard was cheap leftovers. It is not.

**Success bar:** one completing run that prints `slowest 25 durations`. Then
rebalance from measured numbers — most likely the same three fixtures under
`test_legibility_floor` and friends, which is a small matrix edit.

⚠ Do **not** revert `--dist=load`. It is what took `registry` from 11h25m serial to
~55 min. An earlier comment on SR-810 recommended a cost-based redesign; that was
inferred from cancelled shards and has been **retracted** — read the 08-05 comment.

## Lane B — SR-930: paired golden regen — DONE as PR SR-956

Regenerated as prescribed. Two things the section below did not anticipate, both
measured on the selector's own frame and the ship frame:

- `i2c_bidir_ports` is a **clear win** — (0,3,4,9) → (0,0,5,6), three HARDs cleared,
  and the render goes from a cramped pile to a legible sheet.
- `bus_with_third_consumer` is a **cosmetic regression** — (0,0,16,3) → (0,0,16,6) in
  the ship frame and (0,0,16,4) → (0,0,16,8) in the selector's, with the new
  `D2_T`/`D3_T` labels on the R3/R4 bodies. Recorded anyway (production ships that
  pick), filed as **SR-954**. It is *not* the rescue: the registry picks `port_labels`
  pre-rescue at (0,0,16,11) and the rescue recovers 3 points.

⚠ A regen's dependants are **two** sets, and `ci_affected.py` only finds the first:
the 12 files that NAME the fixture, plus 4 that glob the whole golden dir and so name
nothing (`mcr_body_width`, `on_grid_invariant`, `outside_sheet`, `lane_arbiter`).
Verified by hand here (228 passed); selector gap filed as **SR-955**.

`tps59124` deliberately NOT confirmed — its three gates are ~46/51/49 min *per test*
(SR-940), which belongs with that issue rather than inside a regen PR.



SR-915 changed `pin_anchor`'s sibling pitch, which moved the selected combo for three
fixtures. It regenerated their `.canon.sch` and **zero `.combo.json`**.

The three gates disagree, and that is the diagnosis:

| gate | compares | result |
|---|---|---|
| `test_emit_golden_fast` | `emit_fixed(recorded)` vs canon | PASS |
| `test_registry_selects_recorded_combo` | live pick vs `.combo.json` | FAIL |
| `test_selection_golden_slow` | auto-select emit vs canon | FAIL |

`emit_golden_fast` passing means the canon was recorded **against the stale combo**.

**Fix:** regenerate `.combo.json` **and** `.canon.sch` **together** from the live
pick, with render + review, for `bus_with_third_consumer` and `i2c_bidir_ports`.
⚠ Regenerating only the combo produces a mismatched pair — this is the SR-755 rule.
⚠ Also check `tps59124`: it is the third fixture SR-915 re-canonned, and its registry
red is pre-existing and declared, so the same inconsistency may be masked.

## Lane C — SR-931: DONE as PR SR-943, and the cause below was WRONG

**What survives:** `os.getcwd()` itself raises `FileNotFoundError` — an xdist worker's
CWD has been **deleted while it stands in it**, and every CWD-sensitive test then
scheduled onto that worker fails. That is why the victim set differs every night on
identical code: 08-10 ledger + `erc_clean` + `edit_preservation` ×2; 08-11
`edit_preservation` ×2; 08-12 `test_ci_affected_fixtures` ×6. Always passes serially.

**What was wrong** — and it is the whole of the fix this section prescribed. The
blame fell on `test_emitted_set_is_cwd_independent`'s `os.chdir(tmp_path)` racing
pytest's tmp GC. The 08-10 traceback refutes it: that test died on `here =
os.getcwd()`, **line 117, before its own chdir**. It was already poisoned when it
started, so it is a victim like the others — and it is the only in-tree chdir into
anything deletable, so removing it would have changed nothing.

The event looks external and instantaneous: the same run logs `kicad-cli … Error:
Failed to get the working directory (error 2)` from `tests/util/fixture_pool.py` for
five sheets inside one 4-second window, silently degrading renders on top of the reds.
What unlinks the directory is **still unidentified** — do not adopt a new mechanism
without a traceback that shows it.

**Shipped instead (PR SR-943):** a `pytest_runtest_setup` guard that fails ONCE with the
worker id, the previous test on that worker and the dead path, then restores the
session CWD so the rest of the run measures the code. Tested by deleting a running
pytest's CWD for real, with an empty-conftest control arm that shows the cascade.
Next occurrence hands you a name to bisect from.

**Related, found on the way — SR-942:** openEMS's `FDTD.Run()` chdirs into the sim dir
and never restores (no `try/finally`, plus an early `return` on `setup_only`), and
SR-867 now removes that directory on return ⇒ any process that solves without an
explicit `sim_dir` is left standing in an unlinked directory. Same signature, different
producer; not this lane's cause (the default lane deselects `-m openems`), but it will
produce it in the heavy lane and in a long-lived MCP session.

⚠ Do **not** add `FLAKY_DESELECT` entries — these are SR-620's and SR-904's guards.

## Lane D — SR-871 close-out criteria — CLOSED 08-09, tally ran to 4 post-fix passes

⚠ Closed on the tally alone; the short-circuit below was never done, so a recurrence
is again invisible from a passing run. Worth doing if it comes back.

Pre-fix 2 failures in 5; post-fix **0 in 4**. Not yet conclusive: three passes
immediately preceded the fix, and at the pre-fix rate four consecutive passes occur
by chance ~13% of the time.

Close on **~6-8 consecutive passes**, or short-circuit it: make the test print
`engine_health` unconditionally. Today a pass prints nothing, so no number of passes
can show whether `n_samples: 1` is gone or merely not biting.

## Lane E — filed as SR-940

`tps59124`, `mcu_decoupling_congestion`, `tps7h4012` cost 25-51 min **per test** and
appear in registry, selection goldens, and netlist equivalence alike. They are the
real driver behind the shard sizing (Lane A), SR-930's churn, and much of SR-306. Sharding
only routes around them. Worth its own issue against the selection sweep
(`_no_run_memo`, SR-742/SR-280) rather than living on SR-810.

## Reusable infra (validated this arc)

- **`gh run view --log` returns EMPTY on this box.** Use
  `gh api repos/gchen19/SilkRoute/actions/jobs/<job_id>/logs`; get job ids from
  `gh api repos/gchen19/SilkRoute/actions/runs/<run_id>/jobs`.
- **`.jobs[].runner_name` is how you catch a wrong-box run** — that is how the
  wsl-runner landing was found.
- **Repro at a run's head in a worktree:** `git worktree add --detach <dir> <sha>`
  then symlink `kicad_mcp/.venv`. Four SR-931 tests ran in 11.66 s this way.
- Failure-set diffing: `grep -oE "FAILED tests/[^ ]+" | sed 's/FAILED //' | sort -u`
  then `comm -23` against the ledger.

## Traps (each cost real time this arc)

- ⚠⚠ **The two nightly lanes run at DIFFERENT heads.** Bisecting a default-lane red
  against whatever heavy last ran gives a range that can exclude the cause. This
  produced a wrong "nondeterminism" diagnosis on SR-909; the real cause (a spec change)
  was in the correct range all along.
- ⚠⚠ **Grep/bisect the tree under test, not your working branch.** A grep for
  `os.chdir` on a local branch returned 0 hits and "no chdir anywhere" — the files
  exist only on `main`, and chdir was the entire cause of SR-931.
- ⚠ **Run `ci_deselect.py` from `origin/main`, and even then its dynamic group globs
  goldens from the CWD.** To audit a specific run, compare against `STATIC_DESELECT` /
  `FLAKY_DESELECT` (plain literals) or check out the run's tree. A mis-run produced
  "6 undeclared" when the truth was 3.
- ⚠ **A cancelled job emits no `--durations`.** See Lane A.
- ⚠ **`test_erc_clean` discards `kicad-cli`'s returncode and stderr**, so a tool
  failure presents as an empty report and the cause is thrown away.
- ⚠ **The runner can wedge** — on 08-06 GitHub showed `offline/busy=true` with the
  listener alive, killing a shard mid-run and backing up 33 queued runs. A shard
  cancelled well inside its cap is not timeout evidence.
- ⚠ A **new `@mcp.tool()` must be in `evals/tool_groups.json`** or SR-719 reds CI.
