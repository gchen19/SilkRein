# Ralph loop — SR-307: nightly-heavy freerouting lane persistently red

CI/infra + measurement, not a router rewrite. The prep session (2026-07-19)
already did the investigation and it **reframes the issue**: the lane is
non-deterministic across two self-hosted runners, and the newest nightly routed
nothing at all (Freerouting was unavailable there, so 18/23 freerouting tests
silently skipped). So milestone 1 is "make the lane trustworthy", and only then
"fix the router".

**Read `design/ralph/PROGRESS_307.md` first — it has the runner table, the
exact skip chain, the freerouting-vs-sch_gd failure split, and the guard
audit.** Do not re-derive it.

Needs the Linux box (`linux-box`) for any real routing — see the
`tailscale-remote-hosts` skill. Freerouting requires **Java 25**; the WSL runner
only has 21.

Paste this in a fresh session on a clean `main` checkout:

```
/ralph-loop "You are implementing GitHub issue SR-307 in the SilkRoute repo (kicad_mcp). Work on branch fix/307-freerouting-nightly (create off origin/main if missing; else continue). Track progress in design/ralph/PROGRESS_307.md — read it FIRST every iteration, update before you stop.

CONTEXT: read design/ralph/PROGRESS_307.md (the prep session's findings — authoritative, do not re-derive) and `gh issue view 307`. Key facts already established: (a) two runners both carry the `silkroute-local` label — `silkroute-local` on the Linux box (has Java 25) and `wsl-runner` on windows-box (Java 21 only), so nightly-heavy lands on a different machine on different nights; (b) the 2026-07-19 run landed on wsl-runner, Freerouting was unavailable, and 18/23 freerouting tests SILENTLY SKIPPED — nothing was routed, so the issue's symptoms are unmeasured since 07-17; (c) ~40 of that run's 42 failures are sch_gd reds belonging to SR-306/SR-305/SR-194, NOT this issue — only the 2 test_tps61235_2layer route tests are ours. The router itself has neither been confirmed nor exonerated.

MILESTONES (in order):
1. Make the lane deterministic and honest. (a) Pin nightly-heavy to the routing-capable box — add a distinguishing runner label (e.g. `silkroute-freerouting`) to the Linux box and target it in .github/workflows/nightly-heavy.yml, OR otherwise guarantee one machine; state the choice in PROGRESS. (b) Stop the silent-skip masquerade: add an opt-in strictness env (e.g. SILKROUTE_REQUIRE_FREEROUTING=1) that the CI job sets, so an unavailable backend is a hard ERROR instead of a skip — a lane that routes nothing must never look green. Unify the inconsistent guard phrasing ('Freerouting not available' vs 'unavailable') behind ONE shared test helper, and give the 4 unguarded files (test_board_routability, test_phase_8_end_to_end, test_placement_suite, test_tps61235_2layer) the same helper — but FIRST verify which of them genuinely invoke the router (PROGRESS flags this as unverified). (c) Optionally drop the machine-specific FREEROUTING_JAVA env from the workflow — PR SR-355's auto-discovery already picks the highest-major java and a non-existent env path falls through harmlessly.
2. Re-measure — the disambiguation the issue actually asks for. On the IDLE Linux box (nothing else routing; respect the no-concurrent-freerouting rule and the collision guard), run: `.venv/bin/python -m pytest -m freerouting -p no:xdist -q -k 'bq25622_genuine or autoroute_end_to_end or tps61235'`. Record per-test pass/fail, wall time, unconnected counts, and whether solar exceeds its 300 s budget (tests/test_solar_charger.py:590). This single quiet-box run is what distinguishes the two hypotheses — do not skip it and do not compare CI wall-clock against local (see controlled_interleaved_ab_not_cross_load).
3. Fix per the MEASURED cause. If the quiet box is clean => shared-runner starvation: give the freerouting subset its own serial phase (-n 1 / -p no:xdist) while the slow sch_gd sweep keeps -n 4, and/or raise the solar route budget for CI; justify the new number from the measured route time. If the quiet box reproduces the failures => genuine drift: find the FIRST red heavy nightly ON THE silkroute-local RUNNER (filter by runner name — earlier reds on the WSL runner are meaningless) and bisect from there. Do NOT paper over a real regression with a bigger timeout.
4. Close the loop. Trigger a `workflow_dispatch` nightly-heavy on the pinned runner and confirm the freerouting subset is genuinely green (or that only known, documented reds remain). If some reds are real-but-deferred, add them to .github/ci_deselect.py with a comment pointing at the owning issue — but remember nightly-heavy runs UNSCOPED by design, so prefer fixing to deselecting here. Comment on SR-307 with the before/after evidence.
5. PR to main via gh pr create: 'ci: pin the nightly-heavy freerouting lane to one runner + fail loudly when the backend is missing', body 'Closes SR-307' + the measurement table from milestone 2 + what changed and why. Commits author as George Chen, NO Claude attribution trailers. This touches CI + test guards, not the schematic writer, so no sch_gd gate train is needed — say so in the PR.

Constraints: never edit product files while a gate train is running; do not work around the /tmp flock; no concurrent Freerouting processes (the workflow's own guard will abort the run). If a milestone turns out to be blocked on machine access you don't have, write the blocker into PROGRESS_307.md and move to the next actionable one rather than guessing.

When the PR is open and the pinned-runner nightly-heavy shows a trustworthy freerouting result, output <promise>FREEROUTING LANE TRUSTWORTHY</promise>." --completion-promise "FREEROUTING LANE TRUSTWORTHY" --max-iterations 12
```

## Why this ordering

The issue proposes fixes (serial phase, raise the timeout) that are only
correct under hypothesis 1. But with two runners in play, *any* measurement is
currently unattributable, and the newest run's "freerouting reds" are mostly a
missing JVM. Fixing observability first costs one iteration and makes every
later number mean something. Raising the timeout before measuring would risk
hiding a genuine routing regression — the issue explicitly warns the window is
older than 07-08.
