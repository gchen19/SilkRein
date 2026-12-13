# Phase 15 Slice 4 kickoff — make the global placer SCALE (+ channel-aware refine)

**START HERE next session.** Slices 1–3 are done + pushed (PR SR-28, branch
`phase-15-placement-routability`). This slice fixes the two scale failures slice 3
exposed, so the routability objective + global placer work on real boards
(47+ parts), not just ≤13-part fixtures.

Prereq reading (short):
- `design/phase15_slice1_proxy_validation.md` — the validated proxy + the
  **empirical gate** (Spearman ρ vs the place→route→DRC oracle; RUDY was refuted,
  pad-proximity won). Every new term obeys this gate.
- `design/phase15_slice2_objective.md` — `routability_cost` = escape_deficit +
  demoted hpwl, wired into the Pass-G refine (opt-in).
- `design/phase15_slice3_global_placer.md` — force-directed global placer (idea
  C) + **the two scale failures this slice must fix** (read its Verdict).
- `design/phase15_solar_validation.md` — real-board validation.
- `memory/project_phase15_slice1_proxy_validation_20260602.md` — running state.

## Where we are (validated, pushed)
- `authoring/pcb/routability.py` — proxy lib + `escape_deficit` / `routability_cost`.
- `authoring/pcb/board_placer.py` — opt-in `refine_objective="routability"`
  (slice 2) and `global_place=True` force-directed init (slice 3). Both
  **default-off byte-identical** (canary + tests pin it).
- `authoring/pcb/force_directed.py` — net springs + courtyard-repulsion clearance
  band (NOT RUDY).
- **Works on small boards (≤13 parts): global+routref routes CLEAN and 30–69 %
  shorter than the cascade.** Solar mcu-subset crowded-recovery: 6× cleaner.

## The two problems to fix (both oracle-confirmed on the 47-part mcu subset)

**P1 — the refine's wirelength term starves trace channels at scale.**
`cascade+routref` breaks a *comfortable* 47-part board (routed dirty **0→108**)
even though `escape_deficit` stays 0 and `gap_min` stays 2.98 mm. The demoted
`w_len·hpwl` term compacts (hpwl 1396→1251) and the 2 mm pad-clearance comfort
target is **blind to trace-channel congestion** — 2 mm between pads isn't 2 mm of
routing channel when many nets must thread between them. (`refine_w_len=0` ⇒ no
moves ⇒ confirms the wirelength term is the sole driver.) This is slice-1's
"escape_deficit is necessary, not sufficient" — fatal at scale.
- **Fix candidates (each must pass the slice-1 ρ gate before shipping):**
  - Scale the comfort `target_mm` with local pad density / board size.
  - Add a **routing-channel congestion term**: per region (coarse grid), estimate
    how many nets must cross a channel vs the channel's width; penalise overflow.
    (This is the *honest* congestion signal RUDY tried to be — but RUDY's bbox
    smear failed the ρ gate; a channel-width-aware version might pass. **Measure
    Spearman ρ vs routed dirty on the corpus + mcu subset BEFORE wiring it.**)
  - Cap/zero the wirelength compaction once a board is "comfortable enough" so the
    refine never trades routability for length on a board that already routes.
- **Quick partial mitigation worth measuring first:** does `refine_w_len=0` (pure
  escape objective, no compaction) stop the mcu regression? If so, a size-gated
  `w_len` (0 on large/comfortable boards) is a cheap first fix.

**P2 — the force-directed force balance over-compacts at scale.**
On 47 parts the accumulated net-spring pull overwhelms the pairwise courtyard
repulsion (even with `fd_clearance_mm`): `gap_min` collapses to ~0.4 mm with
residual courtyard overlaps the legalizer can't separate (`escape_deficit` ~30 vs
0 on the cascade) → routes dirty 118. Naive O(n²) spring/repulsion with a fixed
gain doesn't hold a large board apart.
- **Fix candidates:**
  - **Analytic placement** (the real VLSI approach): solve the quadratic
    wirelength system (sparse linear solve, Jacobi/CG — no scipy; hand-roll) for
    the global optimum, then **density-grid spreading** (bin the board, push parts
    down the density gradient) iteratively, à la RePlAce/eplace. Scales far better
    than force iteration.
  - Or adaptive force gains (repulsion ∝ part count / connectivity) + a stronger
    legalizer (more iters, or a row/shelf legalizer that always converges).
  - Either way: **escape_deficit → 0 and gap_min ≥ comfort on the 47-part mcu
    subset** is the in-process bar before routing.

## The empirical gate (UNCHANGED — non-negotiable)
1. In-process first: any new term/placer must drive `escape_deficit`→0,
   `gap_min`≥comfort, 0 overlaps on buck/dense/crossbar/bus **and** the mcu
   subset. Fast, no routing.
2. Then the oracle: route cascade vs the new config ×3 (median) on the corpus +
   mcu subset. **Win = routes cleaner (dirty) AND/OR shorter, no regression.**
3. **A new proxy term ships only if Spearman ρ vs routed dirty is robust across
   fixtures (all same-sign, |ρ|≳0.5).** RUDY died here (sign-flips); the
   hard-threshold pad terms died (inert). Don't re-add a blind metric.
4. Default-off byte-identical; deterministic; render + eyeball
   (`renders/phase15/<label>-YYYY-MM-DD/`).

## Environment (re-establish each session)
- **Work in the worktree** `~/SilkRoute-phase15` (branch
  `phase-15-placement-routability`). The shared tree `~/SilkRoute` is
  held by a concurrent sch_gd session and gets switched to other branches.
- Run python with the main venv + PYTHONPATH override so imports resolve to the
  worktree source (the package shadows by cwd otherwise):
  ```
  WT=~/SilkRoute-phase15/kicad_mcp
  cd $WT && PYTHONPATH=$WT ~/SilkRoute/kicad_mcp/.venv/bin/python ...
  ```
  ⚠ The Bash tool **resets cwd to ~/SilkRoute after every call** — set
  `cd $WT &&` in each command.
- Oracle env: `KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11`,
  `FREEROUTING_JAR=~/.local/share/kicad/10.0/3rdparty/plugins/app_freerouting_kicad-plugin/jar/freerouting-2.2.4.jar`,
  `FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java`.
- ⚠ **Run routing jobs SEQUENTIALLY** (one freerouting at a time) — concurrent
  freerouting (incl. the other session) collides on `-host kicad-mcp` and flakes.
  Add retry-on-failure. ⚠ **No `+` (or spaces) in emitted filenames** — `+`
  breaks the DSN/Freerouting path → silent route failure (burned an hour in S3).
- ⚠ **Routing the full 115-part solar board is infeasible** (>7 min timeout); use
  the routable 47-part `mcu_touch_display` subset as the "large real board".

## Harnesses (gitignored `kicad_mcp/scratch/`, copy from main tree if absent)
- `route_corpus.py` — fixtures (buck/dense/crossbar/crossbar4/bus) + population gen
  + `emit_member`/`routed_stats`.
- `route_corr.py` — proxy-vs-oracle Spearman harness (the ρ gate).
- `route_accept.py` / `_fd_oracle.py` — cascade vs config acceptance routing.
- `solar_extract.py` / `solar_subset.py` — real solar_charger → CircuitSpec
  (parse PCB, inject footprints) + routable subset.

## Recommended order
1. **P1 quick win first** (cheap, high-value): measure `refine_w_len=0` on the mcu
   subset via the oracle — if it stops the 0→108 regression, ship a size/density-
   gated `w_len`. This makes the *already-shipped* slice-2 refine safe on large
   boards.
2. **P1 proper**: design + ρ-gate a channel-congestion term; wire it into
   `routability_cost` only if it passes.
3. **P2**: replace force iteration with analytic + density-grid global placement;
   bar = escape_deficit→0 on the 47-part subset, then oracle win.
4. Re-run the full corpus + mcu oracle; update the slice docs; consider promoting
   `refine_objective="routability"` to default-when-refining once large boards are
   safe. Thread `global_place` through `build_pcb`/`build_project`/MCP `place_board`.
