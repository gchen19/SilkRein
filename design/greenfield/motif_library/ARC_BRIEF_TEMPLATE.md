# Per-arc brief template (motif-library sprint)

Copy this into the prompt for each motif arc — whether you launch it as a
background **Agent** (`isolation: worktree`) or drive it as a single-session
**ralph-loop** (`/ralph-loop "<filled brief>" --max-iterations 12`). The brief
must be **self-contained**: a ralph iteration re-receives the *same prompt*, and a
background agent has no shared memory — so point at the durable files, don't
assume context.

---

## BRIEF: implement the `<MOTIF_NAME>` motif

You are completing ONE schematic motif in the SilkRoute `sch_gd` system. Work in
the worktree `.claude/worktrees/motif-<MOTIF_NAME>` on branch `motif-<MOTIF_NAME>`
(branched off `greenfield-sch-motif-library`), using its own `.venv`. All commands
run from that worktree's `kicad_mcp/` dir with `.venv/bin/python`.

**Read first (in order):**
1. `design/greenfield/motif_library/MOTIF_LIBRARY_SPRINT.md` — §2 (the two motif
   tiers + scoring contract + symbol reality), §4 (the iteration contract), §4
   convergence criteria.
2. `design/greenfield/motif_library/research/<FAMILY>*.md` — the spec for THIS
   motif: recognizer predicate, idiomatic drawing, exact stock lib_ids, tier
   recommendation, minimal fixture, risks.
3. `design/greenfield/motif_library/MOTIF_SPRINT_LOG.md` — any prior iteration on
   this arc; continue, don't restart.
4. The worked examples: `kicad_mcp/authoring/sch_gd/layer2_templates/oscillator.py`
   (detect+emit+wires) and `decoupler.py` (positions-only); the protocol in
   `layer2_templates/primitive.py`.

**Do (the smallest next step each iteration; see the contract in §4):**
1. Scaffold once: `.venv/bin/python scripts/scaffold_motif.py <MOTIF_NAME> --family <FAMILY>`.
2. Author `tests/datasets/hand_authored_references/<MOTIF_NAME>/spec.json` — the
   minimal real topology with REAL stock lib_ids (NOT `Connector_Generic`
   placeholders). Inject a custom `.kicad_sym` via `_lib_symbols` only if no stock
   symbol fits.
3. Implement `detect` (connectivity/role predicate; explicit false-trigger guards
   against the adjacent motifs the research note names) and `emit` (canonical
   placement + short legs as `WireSeg`; mark fully-wired nets `handled`; **never
   claim GND** — leave it to the power-symbol router, like `decoupler.py`).
4. Eyeball+score: `.venv/bin/python scripts/motif_dev_gate.py <MOTIF_NAME>
   --compare-default`. ACTUALLY OPEN the `*.annot.png` and read it. Iterate 3-4
   until the lex is `(0,0,*,*)` and the drawing is idiomatic.
5. Unskip/write `tests/test_sch_gd_<MOTIF_NAME>.py`.
6. Golden: `SCH_GD_UPDATE_GOLDENS=1 .venv/bin/python -m pytest
   tests/test_golden_harness.py -k <MOTIF_NAME>`; review the diff. Then run the
   golden harness WITHOUT the update flag and confirm every OTHER fixture is
   byte-identical (no false triggers).
7. PR-time only: `scripts/sch_gd_gate_train.sh` (do NOT run concurrently with
   another long train or any Freerouting run; do NOT wrap in `timeout`).
8. Append a dated entry to `MOTIF_SPRINT_LOG.md`, commit, open a PR to
   `greenfield-sch-motif-library`.

**Constraints:** single-fixture dev-gate builds in the inner loop (the box
SIGTERM-kills long builds under contention). Keep the motif Tier-A (a new file) if
the research note allows — avoid editing the shared `detectors.py`/`registry.py`/
`glue.py` (the legibility track is live on those). A no-op `detect` keeps the
corpus byte-identical, so land the scaffold first and iterate behind the gate.

**DONE when** (convergence, §4): detect fires on the fixture + real instances and
false-triggers nowhere (golden harness byte-identical elsewhere); the fixture
emits `(0,0,*,*)` and renders idiomatic; the new test is green; the full gate
train shows no NEW failures. A clean negative result ("not worth a Primitive,
here's why") is a valid DONE — log it.

**If using ralph-loop**, end an iteration that genuinely meets every DONE bullet
with the literal line `<promise>MOTIF <MOTIF_NAME> COMPLETE</promise>` — but note
the promise auto-stop is unreliable in this harness, so rely on `--max-iterations`
and cancel manually (`/cancel-ralph`) once the PR is open. If stuck after ~8
iterations, write a BLOCKED entry in the log (what you tried, why) and stop.
