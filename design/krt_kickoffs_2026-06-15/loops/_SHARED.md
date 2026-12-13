# _SHARED — every KRT ralph loop reads this first, every iteration

You are running as a **ralph loop**: the same prompt is fed back to you each
iteration. Your previous work persists in the files, the git history, and
`loops/LEDGER.md`. That ledger + `git log` are your memory — **read them first
every iteration** to know what you already tried and what's left.

## 0. Where the work happens
- **KRT work dir (cwd for all routing work):**
  `~/SilkRoute-krt-kickoff/references/KiCadRoutingTools`
  — git submodule, branch **`silkroute`** (the fork line). All code/test changes
  for items A1/B1/V/CI/#5/C/T3 land here unless the item says otherwise.
- **Superproject root:** `~/SilkRoute-krt-kickoff` (branch
  `krt-next-kickoffs`) — holds the spec docs, this `loops/` dir, and the
  submodule **pointer**.
- **Spec docs:** `~/SilkRoute-krt-kickoff/design/krt_kickoffs_2026-06-15/`
- **Ledger:** `…/krt_kickoffs_2026-06-15/loops/LEDGER.md` — update it every iteration.

## 1. Shared setup (idempotent — safe to re-run; skip steps already satisfied)
```bash
cd ~/SilkRoute-krt-kickoff/references/KiCadRoutingTools
git checkout silkroute 2>/dev/null || true          # submodules clone detached
# venv + deps already present on this box; recreate only if missing:
[ -x .venv/bin/python ] || { python3 -m venv .venv && .venv/bin/pip install -q numpy scipy shapely pytest; }
# build the Rust router only if the .so is missing (it lands in rust_router/):
[ -f rust_router/grid_router.so ] || .venv/bin/python build_router.py --from-source
export PATH="$PWD/.venv/bin:$PWD:$PATH"               # test drivers shell out to python3
```
Confirm: `.venv/bin/python -c "import sys;sys.path.insert(0,'rust_router');import grid_router"` and
`.venv/bin/python -m pytest tests/ -q` (baseline **25/25**).

## 2. ⚠ This is a SLOW BOX
The docs quote optimistic timings (kit route "~30 s"). **Measured here the full
`tests/test_kit_route.py` exceeds 180 s** — it is the slow machine the kickoffs
warn about (the determinism test has timed out before). Therefore:
- Give long-running commands **generous timeouts** (`timeout 600` or run in the
  background and poll), never a tight one that masks a real result as a "fail".
- Prefer each item's **fast inner loop** (e.g. A1's route-only `qfp_dogbone_fanout.py`
  + targeted route) for iteration; run the full pipeline only to confirm DONE.

## 3. THE INVARIANT — never break it (verify every iteration that changes code)
A new/changed pass must keep, vs. the pre-change baseline:
- **DRC clean** — `check_drc.py` reports **0** violations of any category (no new
  category either).
- **Connectivity unchanged-or-better** — `check_connected.py` no worse.
- **Orphans not increased** — `check_orphan_stubs.py` ≤ baseline.
- **Byte-identical on inputs it shouldn't touch** — clean board / flag off →
  no diff. Prove it (re-run = "nothing to do" / `git diff` empty).
- Gate edits exactly like `repair_self_loops.py` / F2: reachability preserved +
  the targeted defect strictly down + board-DRC no-regress.

**Validate by the FULL loop, never the targeted metric alone**
(`check_drc.py` + `check_connected.py` + `check_orphan_stubs.py` + `pytest tests/ -q`).
A drop in your headline metric is meaningless if DRC/connectivity regressed.
If a change regresses any corpus board, **revert it** — do not keep a net-negative.

Date-stamp any render/scoreboard artifact you write (`YYYY-MM-DD`).

## 4. Ledger discipline (do this every iteration)
Open `loops/LEDGER.md`, find your item's row, and update:
`status` (todo→in-progress→done|no-go), `latest numbers` (the validated metric +
DRC/conn/orphan), `tried this iter`, `next`. The ledger is how the next iteration
(and the human) knows the real state. Keep it honest — record regressions and
zero-gain iterations too.

## 5. On honest termination → finish flow (FULL AUTO: commit → push → bump → promise)
Only when your item's **DONE** condition is verifiably met (full-loop validated)
**or** its **STOP/escalate** (honest NO-GO) condition is met and recorded:

**DONE (shipped a change):**
```bash
# in the submodule, on silkroute:
cd ~/SilkRoute-krt-kickoff/references/KiCadRoutingTools
git checkout silkroute
git commit -am "krt: <what changed> (<item>: <headline metric before→after>)"
git push origin silkroute                              # private fork; SSH auth
# bump the pointer in the superproject (record the coordinated checkpoint):
cd ~/SilkRoute-krt-kickoff
git add references/KiCadRoutingTools
git commit -m "bump KRT -> $(git -C references/KiCadRoutingTools rev-parse --short HEAD) (<item> <what>)"
# (do NOT push the superproject branch krt-next-kickoffs — pointer bump is local, per the codev doc)
```
Then update the ledger row to `done` with final numbers, and the spec doc with
the result. THEN output your promise (§6).

**NO-GO (no shippable change / honest floor):** write the verdict + the numbers
that prove it into the spec doc's STOP section and the ledger; commit those notes
to the superproject (`krt-next-kickoffs`). No KRT push (nothing shipped). Then
output your promise.

If a change touches the **SilkRoute integration** (e.g. T3d `cooperative.py`),
also run `tests/test_solar_charger_regression.py` in the SilkRoute repo before
committing — KRT-only changes don't need it.

## 6. Completion promise (DO NOT lie to exit)
Each item has ONE promise string (see its prompt file). Output
`<promise>ITS EXACT STRING</promise>` **only** when you have either (a) verified
DONE and run the finish flow, or (b) hit the honest STOP/NO-GO and recorded it.
The promise means *"this loop has reached an honest terminal state, recorded in
the ledger"* — never output it merely to escape, even if you feel stuck. If
you're mid-work, just keep going; the loop re-feeds automatically.

## 7. Anti-goals shared by all items
- Do NOT lower the **global** DRC clearance below 0.2 mm (that's #5's scoped job).
- Do NOT escape power/plane nets (GND/+3.3V/GNDA/VDDPLL/VCCA — they tap planes).
- Do NOT chase < +1 net or keep a change with no validated gain.
- Prefer a clean no-op over a speculative escape/edit.
