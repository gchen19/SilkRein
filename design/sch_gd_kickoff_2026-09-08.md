# sch_gd — kickoff, 2026-09-08

Successor to `design/sch_gd_mcp_surface_kickoff_2026-09-07.md` (SR-1500). That
doc's lane A was "re-land SR-1458 with the recipe on the issue". This session
executed it, and the first two things the recipe turned up were not in the
scorer at all. Everything below is measured on `main` between `d8dd84f6` and
`e5ed584e`, with the command or script that produced it and the PR / issue
that carries the numbers.

⚠ `e5ed584e` (SR-1441 + SR-1471, merged mid-session) changed the scorer —
`wire_over_foreign_pin` now counts once per VISIBLE pin. Every lex number in
this doc is from BEFORE that commit. Re-measure before quoting one.

---

## 0. Read this before anything else

**Things move in hours, not days.** SR-1513 was filed at 05:xx and its
measurement half (PR SR-1521, tests + four strict xfails) was merged by another
session before this one got to it at 21:xx. Three of the 09-07 doc's lanes
were likewise consumed by other agents. Before picking a lane:

    gh issue view <n> --json state,labels        # open? claimed (in-progress)?
    git log --oneline origin/main --grep="#<n>"  # did someone land part of it
    gh pr list --search "<n>"                    # is there a PR already
    python .github/claim.py status               # who holds what RIGHT NOW

Five scorer issues (SR-1532, SR-1534–SR-1537) were filed by another session on
09-07 and three of them are claimed by `agent-c5149385`. Do not touch those.

---

## 1. What landed, what is open, and the one decision the owner owes

| lane | state | what it is |
|---|---|---|
| SR-1458 re-land | **PR SR-1514 ready**, CLEAN | scorer: same union-find component ⇒ same net. Blast radius 1 of 101 (i2c_pullup_pair), re-recorded as a strict win on both lenses. Fast train GREEN (WSL). Registry census 101/101. |
| SR-1513 fuse model | **PR SR-1533 ready**, CLEAN | C1: a PIN (part or power-symbol) attaches to a wire at an ENDPOINT only. Harness 101/101 byte-identical, census 101/101, train GREEN. Four strict xfails from SR-1521 now pass. |
| SR-1531 half-grid channel | **PR SR-1539 ready** — test + design note only; issue `needs-decision` | every grid-true replacement measured on the corpus is net-negative on L/H (§3). Ledger of the 8 carriers ships; the router does not change. |

**The decision (SR-1531, owner):** the router's clearance model (`_is_clear`
with a 0.3 mm body inset, `_polyline_clean`) and the scorer disagree about
snapped rows. Either the router evaluates candidates on the SHIPPED (snapped)
geometry with the scorer as its ruler (as `route_off_foreign_tracks` already
does with `snap=`), or the mid-row choice becomes a priced lever. §3 is the
price list. Until then the ledger holds the line.

---

## 2. The method that attributed every move this session

**A scorer change is a selection change** (the 09-07 lesson) — and the way to
attribute a moved selection is:

1. **Score every internal gate call under both scorers in ONE process.** Wrap
   `boundary_score.score_pool`; on each call run the real scorer, then run it
   again with `_wire_components_by_uuid` monkeypatched to the old behaviour;
   print the per-kind diff whenever the lex differs. The pipeline follows the
   real result. On i2c_pullup_pair 29 calls, **exactly one verdict flips** — the
   wire-hygiene `cleanup_guard`.
2. **Ask kicad-cli about the downstream frame** before blaming the scorer. The
   frame the cleanup produced was labelled by the terminal fuse gate on a
   `+3V3`/SDA short; `kicad-cli sch export netlist` on that exact frame said
   no fuse. That was SR-1513, not SR-1458.
3. **Adjudicate the moved selection on the eyeball lens, both arms in one
   process**, ship frame (`SERIALIZE_KW`), with the tool's own
   `score_schematic_report(lens=…)`. i2c: `{}` (0,0,4,1)/(0,0,0,1) → pick
   (0,0,4,0)/**(0,0,0,0)**. Re-record, not guard.

What SR-1466 had measured as "the pick's HARD" was the `{}` emit under the new
scorer. The old scorer's phantom `excessive_wire_overlap` HARD (a same-net
self-crossing counted as inter-net, pushing a cluster to 4) had been VETOING a
reroute. **A phantom HARD can manufacture a guard, not just a pass.** Remove
the phantom and you expose whatever it was holding back — here a fuse-model
false positive that had been unreachable.

Scripts (session scratchpad, recipes reproduced in the PR bodies):
`gate_ab_1458.py` (per-gate A/B), `fusegate_raw_1458.py` (hook
`glue._apply_terminal_fuse_gate`, deepcopy, serialize raw + snapped, kicad-cli),
`adjudicate_1458.py`, `lex_census.py` + `join_lex.py` (per-fixture two-lens
join), `arm3_census.py` (candidate-policy arms).

---

## 3. SR-1531 — the half-grid channel, priced (design/sch_gd_1531_half_grid_channel_2026-09-08.md)

`routing._candidates` builds its mid channel at `(a + b) / 2` — half-grid when
the endpoints are an odd number of 1.27 mm steps apart — and its detour fan at
`±15.0 mm` (11.81 steps). 8 of 101 fixtures ship a half-grid corner, ~20 the
0.24 mm class. Three arms, whole corpus, recorded combo, ship frame, joined per
fixture against a byte-identical control:

| arm | movers | production L/H/S/C | eyeball L/H/S/C |
|---|---|---|---|
| control | — | 0/4/430/609 | 0/8/140/647 |
| mid snapped to the serializer's row | 8 | 0/**5**/432/603 | **2/10**/141/640 |
| + the other adjacent row as a 2nd channel | 7 | 0/4/433/606 | **2/10**/140/643 |
| + 15.24 mm detours + a T-touch ban in `_polyline_clean` | 16 | **8**/4/439/610 | **10/12**/146/645 |

Wins: adp5052, tps61235, tps65263, tps7h4012 (cosmetic). Losses that decide
it: tps61088 eyeball L 0→2 (`wire_over_power_glyph`), lt3045 H +1
(`wire_through_body`), tps546c23 H +1/+2 (`label_over_label`). On tps61088 the
route already differs before any hygiene pass: the router calls the snapped
row dirty where it called the half-grid row clean, and takes a far detour the
scorer likes less than the row the serializer would have shipped anyway. Not
floating-point noise — every carrier sits at an exact `.5` and every snap
agrees.

---

## 4. Findings worth more than the fixes

* **kicad-cli 10.0.0 does NOT connect a dot-less T.** Hand-built sheets: a
  foreign wire ending on a wire's interior leaves the pin on its own net; only
  an explicit `(junction)` fuses; a split X does not fuse. So SR-249's
  `segments_touch_foreign` and the track-touch toy's "zero touches" invariant
  are a **legibility** rule (looks connected, is not), not a fuse guard. A
  T-touch ban added to the hygiene reroutes moved 9 fixtures on its own and
  manufactured 6 LETHAL `wire_over_pin_stub` on lm2662. Memory:
  `feedback_a_dotless_t_does_not_connect_in_kicad`.
* **A pin on a foreign wire's interior does not connect either** (SR-1521's
  truth table, six rows, two fusing controls). SR-790 had widened C1 on a LABEL
  measurement and applied it to power symbols. PR SR-1533 is the rule.
* **`legibility_guard` is unreachable.** Nothing in production passes
  `legibility_guard=True` to `select_lever_combo_registry` (grep). The SR-126
  mechanism the 09-07 recipe pointed at exists only for a direct caller.
* **A pre-serialize "touch" is not a shipped touch.** lt3045's geometry T
  does not survive `serialize()`. The oracle is kicad-cli on the emitted file.
* **The fuse model, the serializer and the router are three geometry
  models.** The fuse model snaps (banker's), the serializer snaps
  (`_snap_endpoint`, same `round()`), the router does not snap its mid channel
  at all. SR-1513 fixed the first's colouring rule; SR-1531 shows the third cannot
  be made to agree with the second without a scorer-priced decision.

---

## 5. The lanes, ranked

### A. Land SR-1514 and SR-1533 — both CLEAN against `e5ed584e`, all checks green.
Merge order does not matter. After SR-1514, re-run the SR-1513 repro
(`fusegate_raw_1458.py`) on the merged tree: the SDA case becomes reachable and
should now stay a wire.

### B. SR-1531 — the owner's decision (§1, §3). Cheapest experiment if the
answer is "reconcile": make `reroute_dirty_hops` evaluate each candidate on its
SNAPPED polyline (as `route_off_foreign_tracks` does) and re-run
`arm3_census.py`-style arms. Do NOT re-add the T-touch ban.

### C. SR-1532 — ltm4644's emit is machine-dependent at combo `{}` (priority:high, ci, unclaimed at handoff).
One Value caption 1.501 mm apart between this box and the CI runner on the
Windows/WSL box (`/home/ci/actions-runner/`), at combo `{}`. Do
not read this session's green WSL trains as evidence against it: they ran
ltm4644's fast golden at the RECORDED combo (`{interior_pin_labels}`), never
`{}`. Start from the caption placer's tie-breaks
(`_repair_ship_annotation_overlaps`, SR-1464's inline fan) and reproduce on both
boxes at `{}` before touching anything.

### D. SR-1472 — the orient gate's hand-typed passthru (priority:high). Draft PR SR-1479 exists; check its claim before adopting.

### E. SR-1465 — flip `wire_net_names` ON. Draft SR-1475 is stale (09-07 doc §B); rewrite against `main`, land SR-1429 first if it is still moving.

### F. Scorer lane SR-1534/SR-1535/SR-1536 — held by `agent-c5149385`. Leave it.

### G. Motif lanes unchanged: SR-838 (bank row not enrollable), SR-1503 (glyph on its own trunk), SR-1274 (parked), SR-1367.

### H. The gate train (SR-1484). The WSL box ran `fast` twice this session in
**14m54s / 24m31s main** — faster than this box, which is queued behind 11 h
`full` runs. Recipe in `.claude/skills/gate-train-windows/SKILL.md`; the two
gotchas that bit are in §7.

---

## 6. Session hygiene at handoff

* **Claims held: none** (SR-1458, SR-1513, SR-1531, SR-1541 released as each PR opened).
* Worktrees kept, branches pushed: `wt1458`, `wt1513`, `wt1531`, `wt1541` —
  safe to `git worktree remove` after merge. `wt1182` still holds the
  `fix/1458-…` branch checked out (harmless; the push went by ref).
* Renders (gitignored): `wt1458/kicad_mcp/renders/schematic/2026-09-07/1458_i2c_pick_vs_base/`
  — the three i2c frames (control `{}`, new `{}`, new pick).
* Issues filed: SR-1513 (fixed), SR-1531 (needs-decision), SR-1541 (this doc).
* Memory: `project_1458_reland_20260907`, `feedback_a_dotless_t_does_not_connect_in_kicad`.

---

## 7. Traps this session paid for

* 🚨 **A ban that runs FIRST in a cleanliness check claims every rejection.**
  A probe that counts "rejected by the ban" over-attributes 100×. Count
  decisions that FLIP (clean under the old check, dirty under the new).
* 🚨 **`cd X && cmd &` backgrounds a SUBSHELL.** The second `setsid … &` on the
  next line runs in the parent's cwd. Assert the tree inside every census
  script (`assert "wt1531" in kicad_mcp.__path__[0]`).
* 🚨 **The registry census (`-n 4`, `-q`) lost its xdist controller at 82/101
  with no summary and no exit sentinel** — `OSError: cannot send (already
  closed?)` ×4 and nothing else. Run it `-v` so the per-test PASSED/FAILED
  lines are the record, and watch `pgrep` for the controller, not the sentinel.
* 🚨 **The Bash tool's background timeout is 10 min; the WSL train survives
  the ssh drop.** Stopping the harness task did NOT kill the train (the distro
  had other sessions). Poll `/tmp/gt*.log` with a `Monitor` that only emits on
  change; do not relaunch — the second train queues behind the first on the
  WSL flock.
* 🚨 **`git reset --soft` after `git checkout -- <file>` restores YOUR commit's
  version, not main's.** The working tree then shows the patched files as
  staged against the new base. Restore with `git checkout origin/main -- …`.
* 🚨 **Force-push with a lease on the exact stale SHA**
  (`--force-with-lease=refs/heads/<b>:<sha>`) when re-using a branch whose old
  PR was merged-then-reverted; the plain push is rejected as non-fast-forward.
* ⚠ **`pkill -f` is denied in auto mode** (and matches your own shell). Check
  state with `pgrep -fc <patter[n]>` and let a stray WSL job finish.
* ⚠ Half-grid corners are exact `.5` in grid units — the coin toss is the
  rounding RULE (banker's), not floating-point noise. Do not chase ulps.
* ⚠ `build_project`'s `files` is a dict; `score_schematic_report(lens=…)` is
  the eyeball switch; `_diag_lex_final(spec, combo)` scores the FINAL frame
  under the full diagnose lex and is what `legibility_guard` would use.
