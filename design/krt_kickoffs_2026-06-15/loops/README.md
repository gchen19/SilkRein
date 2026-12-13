# KRT ralph loops — operator guide

Turns the 7 kickoff docs in `../` into **ralph loops**: each loop re-feeds the
same prompt until the item's `<promise>` fires (DONE or honest NO-GO) or its
`max_iterations` backstop. The plugin runs **one loop per Claude Code session**
(single `.claude/ralph-loop.local.md`, session-isolated) — so loops run **one at
a time per session**; use a separate session/worktree for a second concurrent loop.

## Files
- `_SHARED.md` — setup + the invariant + validation + finish-flow + promise rules.
  Every prompt reads this first. **Start here to understand how a loop behaves.**
- `<ITEM>.prompt.md` — the per-item ralph prompt (thin; points at `_SHARED.md` +
  the spec doc in `../`). One per item: A1, B1, V, CI, H5(#5), C, T3.
- `LEDGER.md` — live state, one row per item. **The loops' shared memory.**
- `start.sh <ITEM>` — arms a loop for the current session.

## Recommended order (from the kickoff README)
High-confidence fast wins first: **A1 → B1 → V → CI**. Then the bounded/research
items, each with the hard budget in its file: **#5 → C → T3** (one T3 sub-item per
run). #5 and C are **blocked on A1** (they attack A1's residual) — the ledger marks
them so; their loops self-exit with a "blocked on A1" note if launched early.

## Run a loop
From your session's **project root** (where the Stop hook looks for `.claude/`):
```bash
~/SilkRoute-krt-kickoff/design/krt_kickoffs_2026-06-15/loops/start.sh A1
```
Then let the session try to stop — the loop re-feeds the A1 prompt and begins.
`start.sh` stamps the current `CLAUDE_CODE_SESSION_ID`, so the loop only blocks
*this* session. To arm a loop for a session rooted elsewhere, run start.sh from
that root or set `RALPH_STATE_DIR=<that root>`.

(You can also use the plugin directly: `/ralph-loop "<text>" --completion-promise
'A1 LOOP COMPLETE' --max-iterations 40` — but the prompts are long multi-line
markdown, so `start.sh` is the robust launcher.)

## Finish behaviour — FULL AUTO (chosen 2026-06-15)
On a verified **DONE**, a loop runs the finish flow itself: commit on `silkroute`
→ `git push origin silkroute` → bump the SilkRoute submodule pointer (local commit
on `krt-next-kickoffs`) → update ledger+doc → emit its promise. On honest **NO-GO**
it records the floor in the spec doc + ledger and commits those notes (no KRT push).
See `_SHARED.md §5`. ⚠ This pushes to the private `silkroute` fork **unsupervised**.

## ⚠ Promise auto-detection can race — confirm termination manually
Observed running A1: a loop can emit its true `<promise>` yet the Stop hook
**re-feeds anyway** (the hook reads the transcript's last assistant text block, and
on a long final message that block isn't always flushed when the hook fires). The
state file's `iteration:` just keeps climbing toward `max_iterations`. So **when the
LEDGER shows an item `done`/`no-go`, confirm the loop actually ended** — check
`grep '^iteration:' <root>/.claude/ralph-loop.local.md`; if the file still exists
after the verdict is committed, end it deterministically:
```bash
rm -f <session-root>/.claude/ralph-loop.local.md   # or: /cancel-ralph
```
This is legitimate when the work is genuinely complete and recorded (it's what the
promise would have done) — not a way to escape unfinished work. To reduce the race,
prompts emit the promise as the final standalone line, but don't rely on it alone.

## Monitor / cancel
```bash
grep '^iteration:' <session-root>/.claude/ralph-loop.local.md   # current iteration
sed -n '/## Status/,/## Per-item/p' LEDGER.md                   # at-a-glance state
```
- Cancel the active loop: `/cancel-ralph` (or delete the state file).
- A loop self-terminates on its `<promise>` or `max_iterations` (per-item backstop
  in `start.sh`: A1 40, B1/V 30, CI/#5 25, C 20, T3 25).

## ⚠ This box is slow
Full `tests/test_kit_route.py` exceeds 180 s here. Loops are told to use generous
timeouts and the per-item fast inner loop; don't interpret a tight-timeout kill as
a real failure.
