# Decomposition epic (SR-1663) — kickoff for what is left (2026-09-23)

**Tree:** `origin/main@2e068e9e`. **Epic:** SR-1663 "Decomposition II". **Read this before
picking up SR-1669, SR-1670, or any child of SR-1727.**

Fifteen PRs landed under the epic in five days, every one a behaviour-preserving cut with a
byte gate. The scoreboard (`python .github/size_ratchet.py --report`, on `main`):

| | epic open (09-19) | now |
|---|---|---|
| product modules ≥ 1,500 lines | 20 | **10** |
| product functions ≥ 400 lines | 18 | **16** |

What landed, in order: SR-1675 (`ci_affected` follows façade re-exports) · SR-1677 (size ratchet)
· SR-1678 `pdn.py` · SR-1680 `power_synthesis` · SR-1687 `filter_synthesis` · SR-1691 `layout_rules`
· SR-1693 `triage` · SR-1702 (SR-1688 canary) · SR-1706 `board_spec` · SR-1712 `hot_loop` · SR-1713
`routability` · SR-1714 `build_project` → 35-line pipeline · SR-1717 `export_to_csxcad` → 11
stages · SR-1733 the SR-1672 decision (retire `engine="legacy"`, tracking SR-1727).

What is left under the epic: **SR-1669** `glue._run_once` and **SR-1670**
`boundary_score._classify_pair` — both in `sch_gd`, both contended right now (§4). Adjacent,
filed on the way: **SR-1727** (legacy retirement, five children SR-1728–SR-1732) and **SR-1715**
(the antenna gate rides only on the multi-sheet result).

## 1. The playbook — repeat it, it has not failed yet

**Kind A — pure move behind a re-exporting façade** (seven files, all merged):

1. `python scratchpad/split_module_1667.py <name> --deps` first. Section banners lie: every
   file had a would-be import cycle that `--deps` found and a range shift fixed. The tool
   asserts an exact partition, one home per name, a DAG in declared order, and that a
   side-effect statement lands in the module that defines what it mutates.
2. Baseline identity **twice** under `PYTHONHASHSEED=0`, separate `--basetemp`, before any
   edit: `identity_1667_recorder.py` records every call into the module from outside it
   (class methods too since SR-1686), scrubbed of addresses, tempfile names, durations, shas,
   basetemps. A baseline that disagrees with itself is not a gate — find the cause, it is
   always a real property of the product.
3. `--write`, then `--check --from <original>` (byte-identical regeneration), then an
   independent `ast.get_source_segment` identity over every moved definition.
4. Measure which definitions no test names; write hand-checkable unit tests importing from
   the OWNING sibling; **mutation-check** with `mutate_1667.py` (a survivor is a finding
   about the tests — fix the wrong assumption, add the test, or prove equivalence).
5. Run the EXACT CI gates after the last file exists: `ruff check kicad_mcp tests`,
   `.github/lint_ratchet.py --vs-base origin/main` **with mypy** (that is what `pr.yml`
   runs), `.github/size_ratchet.py --vs-base origin/main`.

**Kind B — god-function extraction** (SR-1668, SR-1671, both merged):

1. **Characterization harness first, committed as its own commit.** Every emitted byte plus
   the returned dict over a spec × knob corpus, **one fresh process per case**, recorded
   twice on the original and agreeing. `scratchpad/characterize_1668.py` + `corpus_1668.py`
   (326 cases; `engine="legacy"` for breadth because sch_gd is minutes per build) and
   `scratchpad/characterize_1671.py` (720 cases; CSXCAD XML + model fields) are the two
   templates. Scrub only what an extraction moves without changing behaviour: a warning's
   line number, its source-line echo, and (after a sibling move) its attributed file.
2. A frozen options value mirroring the keyword surface (`_BuildOptions`, pinned to the
   signature by a test); one stage per commit; stages take the value plus what earlier
   stages produced and return what they made; a stage that resolves a knob hands back a
   `dataclasses.replace`-d copy. Closures become methods on a small builder (`_CsxBuilder`)
   with their bodies unchanged. **No closure capture.**
3. Blocks move verbatim; the extraction script carves them by exact markers, aliases the
   parameters the block reads (`x = opts.x`), and returns the block's outputs. Alias
   pruning must be **AST-based** (a regex matched `"zones"` inside `pcb["zones"]`), a tuple
   unpack (`a, b, c = one`) is all-or-nothing, and a block that **initialises a shared
   collection** (`warnings = []`, `diel_props = []`) must lose that line — the stage
   receives the object, it never re-creates it. Both of those cost a gate run each.
4. Re-run the harness after every commit; compare; commit only on 0 differ.
5. Direct stage tests on synthetic inputs (no full build); a final test that the pipeline
   agrees with its stages run by hand.

## 2. Tooling on `main` (all under `kicad_mcp/scratchpad/`)

| tool | what |
|---|---|
| `split_module_1667.py <name>` | kind-A splitter; config in `split_configs/<name>.json`; `--deps`, dry run, `--write [--force]`, `--check --from`. Its docstring carries the **AUDIT BEFORE YOU CUT** list (below). |
| `identity_1667_recorder.py` | pytest `-p` plugin; env `IDENTITY_TARGET/PREFIX/OUT/DUMP`; wraps module functions AND class methods. |
| `mutate_1667.py <test_file> <mutants.json>` | mutation runner that purges `__pycache__` and runs `-B` (a shell loop ran the mutant's `.pyc`). |
| `facade_patch_audit_1667.py <module>` | AST walk of every way a test can rebind a module attribute, through any alias. Run it before cutting; **26 rebinds on `routability` that grep saw 3 of.** |
| `tests/util/rebind.py::rebind_everywhere(monkeypatch, facade, name, value)` | patches the façade and every imported `facade_<sibling>` that binds the name; returns the list, so a test can assert the seam it expects is covered. |
| `characterize_1668.py` / `corpus_1668.py` / `corpus_1668_helpers.py` | the `build_project` byte gate (also the gate for SR-1728). |
| `characterize_1671.py` | the `export_to_csxcad` byte gate. |

The kind-B patch scripts themselves were session scratch (`patch_c*_*.py`); the technique is
in §1 and in the two PRs' descriptions (SR-1714, SR-1717).

## 3. The hazards ledger — every one was paid for

1. **A name defined twice** at top level (`hot_loop._point_in_poly`): the second is live for
   every caller; a banner cut switches callers silently. Keep both in one module, in order;
   compare the live binding's bytecode.
2. **A test rebinds a façade attribute** whose caller moved: out of the call path, passes
   vacuously or fails. Retarget, and prove the old patch fails.
3. **A test reads the module's source** (`inspect.getsource(module)`): passes vacuously on a
   façade forever. Scan façade + siblings.
4. **A moved name has two live bindings** (owner + importer): which one a test must patch
   depends on which caller it drives. `rebind_everywhere`, and assert the module list.
5. **A verbatim block initialises a shared collection** (§1 kind B step 3).
6. **Alias pruning by regex** matches names inside string literals (§1).
7. **Stale `.pyc` in a mutate/restore loop** — same size and mtime-second.
8. **Warnings in a stderr gate** move their line number, source echo and file under an
   extraction; scrub those three, keep the message.
9. **The footprint catalog is process-global**; a reused pool worker's later cases see (and
   print, in a refusal) earlier registrations. Fresh process per case.
10. **`PYTHONHASHSEED`** moves `pdn` results by an ulp; a git sha from a fixture that commits
    into `tmp_path` hashes the timestamp; `tempfile` names with a caller prefix; a random
    display colour in CSXCAD XML. Scrub each by name, with a comment saying why.
11. **The size ratchet refuses a NEW ≥ 1,500-line module** even as a split product: the
    `build_project` stages went in three siblings by dependency, not one.
12. **`pgrep -f` matches your own shell** when the pattern appears in the command line
    (twice this epic, exit 144). Use `p="prefi"; p="${p}x"` or a `[x]` bracket the command
    line does not contain — and never put the kill in the same command as the relaunch.
13. **`gh` flips accounts box-wide** (SR-1316): a "repository not found" is `gh auth switch
    --user gchen19`, not a missing record.
14. **`run_in_background` + `timeout`** dies at the timeout; long runs are `setsid bash -c
    '… > log; echo EXIT=$? >> log' < /dev/null > /dev/null 2>&1 &` and a foreground
    `tail --pid` wait ≤ 570 s per tool call.

## 4. The lanes, ranked

### Lane A — SR-1670 `boundary_score._classify_pair` (kind B) — do this one first

* `_classify_pair` is **619 lines / 163 statements / 18 params** now (the epic table said
  955 — it shrank under other work); `boundary_score.py` 4,620 lines, 13 commits in 30 days.
* **Contention:** three open PRs touch the file — SR-1708 (`fix/1699`, not a draft, +234/−163,
  the junction-free-crossing scorer fix), SR-1707 (draft, +181/−17), SR-1475 (WIP, blocked on
  SR-1474). Land or wait out SR-1708 and SR-1707 first; announce on SR-1670 and SR-1699 that the
  extraction is starting, and expect the other session's next fix to rebase onto named
  classifiers instead of the monolith.
* **Test rebinds:** only 2 (`score_schematic`, from the façade) — the cheapest hazard-2
  surface of any file so far.
* **Characterization:** the scorer's full report per fixture — lex tuple AND the violation
  lists, per kind — over the 101-fixture census corpus plus the ship-frame goldens.
  Record twice. Mind `feedback_production_lex_vs_diagnose_lex`: there are two lexes; the
  gate records the one `score_schematic_report` returns in the production frame. Gate:
  reports byte-identical, then the sch_gd gate train `fast` (the scorer changes select the
  lex gates via `ci_affected`).
* **Shape:** per-pair-kind classifiers, as the issue says — the function is a chain of
  `if kind_a, kind_b` branches sharing geometry helpers; a frozen pair-context value plus
  one function per kind pair, dispatched from a table. Keep the dispatch ORDER: a pair that
  matches two branches today takes the first.

### Lane B — SR-1669 `glue._run_once` (kind B) — NOT yet

* `_run_once` is **4,134 lines / 1,493 statements / 64 params**; `glue.py` 5,986 lines,
  **21 commits in 30 days**, and **seven open PRs touch it**: SR-1653 (`fix/1651`, +852),
  **SR-1652 (`feat/1638` "wire-stage contract", +1,323 — it restructures `_run_once`'s wire
  stage itself)**, SR-1650 (+497), SR-1641 (+528), SR-1628 (+272), SR-860 (WIP). Starting a
  verbatim-move extraction under that is a conflict with every one of them, and SR-1652 in
  particular is doing part of this lane's job from the other side.
* **Precondition:** those PRs merge or close, and the SR-1638/SR-1652 author agrees the shape.
  Then: **kind A first** — the SR-604 file-level split of `glue.py` along its section seams
  (`--deps` will find the cycles; the file has grown 1,300 lines since SR-604 filed it) — so
  the kind-B extraction lands in a ≤ 1,500-line sibling and the ratchet's new-module rule
  is not a surprise (hazard 11). Only then `_run_once` → stages, with a `_RunOptions` for
  its 64 parameters and the 22 test rebinds (8 on `_run_once` itself, 4 on
  `_gate_connection_aware_orient`, 3 on `segments_touch_foreign`) retargeted through
  `rebind_everywhere`.
* **Characterization** is the corpus census + the committed goldens
  (`test_golden_harness`): a sch_gd build is 1 s to > 15 min per fixture, so the corpus is
  the 101 fixtures at their recorded combos, recorded twice, and the gate is the **full**
  sch_gd gate train (`kicad_mcp/scripts/sch_gd_gate_train.sh full`, 70–80 min, box-wide
  flock — do not wrap it in `timeout`, do not edit product files while it runs).

### Lane C — SR-1727 the legacy retirement, in order

* **SR-1728 board-only build mode** is authoring-side (no sch_gd contention), has a ready
  gate (the SR-1668 corpus, `.kicad_pcb`/`.kicad_pro` byte-identical for the `place_best` /
  `toys` sweeps), and removes the two package callers of `engine="legacy"`. A one-session
  lane. Then SR-1729 (CircuitSpec on sch_gd, or an honest refusal), SR-1730 (drop the
  duplicate-ref fallback — re-measure SR-968 on `ecc83` / `pic_programmer` first), SR-1731
  (deprecate), SR-1732 (delete: 3,622 + 2,213 lines, 56 test files, the 28-file gate-train
  `legacy` group).
* The decision and its numbers: `design/legacy_engine_decision_2026-09-23.md`.

### Lane D — SR-1715 the antenna gate on a single-sheet result

Small and authoring-side: lift the `rf.antennas` block out of `_multi_sheet_result` into a
shared step after `_scan_and_grade`, call it from both result builders, add a single-sheet
test. Gate: the SR-1668 corpus (no antenna fixture in it today — add one with a flat spec
declaring `rf.antennas`; the multi-sheet one is `corpus_1668_helpers.multi_sheet_with_antennas`).

### Smaller / follow-your-nose

* `hot_loop_stitch._point_in_poly` — the first of the two definitions is dead code (SR-1712
  kept both, verbatim). Delete it with a test that the live one is unchanged.
* `run.py` (2,159 lines) is still oversized; its three `simulate_*` share nothing worth
  factoring (measured, SR-1717). The honest next cut is kind A by section
  (`microstrip` / `ports` / `coupled_lines` / the S-parameter post-processing), not kind B.
* The two harness scripts under `scratchpad/` carry 4 aspirational ruff findings each
  (not gated). Tidy when touched.

## 5. What NOT to pick up

* **Do not start SR-1669 while seven PRs are open on `glue.py`.** Announce, wait, kind A first.
* **Do not decompose `legacy_emit.build_sch`** — decided (SR-1672). Its size is frozen by the
  ratchet until SR-1732 deletes it.
* Do not "simplify" a stage while extracting it — the always-true `isinstance(recipe_report,
  dict)` guard and the `build_pro(sub_sheets=None)` unification were each proven equivalent
  before they went; anything less is a behaviour change riding on a refactor commit.
* Do not run the sch_gd gate train from a worktree without `PYTEST=$PWD/.venv/bin/pytest`
  and `PYTHONPATH=$PWD` — the venv is a symlink to the main checkout's and imports it.

## 6. Box and etiquette (the parts that bit)

* Python: `~/SilkRoute/kicad_mcp/.venv/bin/python`; in a worktree run with
  `PYTHONPATH=$PWD` from its `kicad_mcp/`. KRT per worktree: `python .github/provision_krt.py`
  (~10 s). openEMS bindings are installed here (the SR-1671 suite ran the solver).
* Claims: `python .github/claim.py claim <n> --slug … --type …` — one branch per issue number
  (a batch issue becomes a `tracking` issue with per-file children, as SR-1667 did). `release`
  when the PR is up. `status` before touching sch_gd.
* Commits: `type(scope): #N — …`, the `Co-Authored-By: Claude Fable 5.1` trailer; commit, push,
  `gh pr create` as three separate commands; `Refs #N` unless the PR truly closes it. Merge
  only when every check passes and `git merge-tree` is clean; squash; never `--delete-branch`.
* CI: PR checks run on the MERGE ref; the `test` lane waited 2.5 h behind other branches once
  and 4 min another time — the runner pool, not the diff. A red on `main`'s nightly is not
  your red until you have bisected it (`feedback_check_the_gate_before_declaring_the_red`).
