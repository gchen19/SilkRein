# sch_gd testing — kickoff, 2026-09-06

Successor to `design/sch_gd_testing_kickoff_2026-09-05.md`, which is **consumed**
in one day: its lane A was already closed when it was written, lane B is done,
and its §E turned out to be mostly an artifact. Everything below is measured on
`main` at `fb147479`, with the command that produced it.

---

## 1. The finding that should reframe the next session

**Every headline defect on 2026-09-05 was a GATE that was wrong, not code that
was wrong.** Five of them, all merged or filed the same day:

| issue | the gate | what it did |
|---|---|---|
| SR-1392 ✅ | label-inside-own-body | strict on RAW FLOATS — 9 identical geometries, 1 flagged by 2.8e-14 mm |
| SR-1421 ✅ | dense-corpus per-tier ceiling | failed on an IMPROVEMENT (HARD 42→26 traded to cosmetic) |
| SR-1422 ✅ | dense-corpus rows | 2 of 6 scored an EMPTY root sheet; 29 + 52 parts gated by nothing |
| SR-1429 🚩 | `dense_anchor_cluster` | insensitive to spacing; fires on overlap AND on 4 mm of clear air |
| SR-1427 🚩 | `claim.py --adopt` | called already-merged commits "unpushed work" |

The 09-05 kickoff framed its lane B as *"declare the undeclared reds"*. Not one
of them wanted declaring; every one was a gate worth fixing. **Before treating a
red as debt, check whether the gate is asking the right question** — it is the
higher-yield move, and SR-1429 shows why it matters: a wrong gate was steering a
whole motif-family roadmap (SR-400) at four phantom targets.

The method that found all five, in order of cheapness:

1. **Reproduce on a clean detached worktree at `origin/main`** before believing anything is yours (`git worktree add --detach … origin/main` + the venv symlink).
2. **Bisect** — several of these rows run in ~2 s, so ten commits cost 20 s and turn "probably X" into a fact.
3. **Print the margin, not the boolean.** `d_left = 2.84e-14` ended SR-1392 in one line.
4. **Vary one input and look for a FLAT response.** That is the whole of SR-1429.
5. **Render and look.** A count cannot tell "at the pin" from "inside the body".

---

## 2. 🚩 The one thing waiting on a human: SR-1429's threshold

**Branch `fix/1429-…` + draft PR SR-1431 carry a complete, measured, sabotage-verified
implementation.** It is held deliberately, not abandoned.

`dense_anchor_cluster` raises a HARD saying "visually stacked" while being
insensitive to whether anything is stacked:

    pitch 2.00 mm  gap -2.00 (glyphs OVERLAP)  -> FLAGGED
    pitch 8.00 mm  gap +4.00 (clear air)       -> FLAGGED

Swept all 101 fixtures: **3 firings, 0 with any overlapping glyph pair.** No true
positives anywhere — which is why the synthetic control ships with the fix; there
is no real example left to calibrate against.

The fix measures the adjacent-glyph gap. Corpus HARD residue **4 → 1**:

    lt8640      (0,1,0,9)  -> (0,0,0,9)    ← SR-1031's stated exit, NO emitter change
    tps65263    (0,1,4,29) -> (0,0,4,29)
    tps546c25   (0,2,9,23) -> (0,1,9,23)   ← wire_through_body survives: a REAL defect

**What needs deciding**

1. **`_STACKED_MIN_GAP_MM = 0.5`.** Calibrated against the tightest legitimate
   cluster in either corpus (`tps65263`, four VIN labels one per pin at the
   2.54 mm pin pitch, +0.71 mm of air, legible in the render). It encodes an
   aesthetic bar, not a measurement. **This is the call to get from the owner.**
2. **One PR or two** — detector + re-records together, or the ruler change alone.
3. Tell **SR-400**'s owner their lane shrank from four HARDs to one.

**What landing it costs** (measured, `pytest tests/test_sch_gd_corpus_lethal_floor.py
tests/test_legibility_floor.py`, 11m04s):

* `test_legibility_floor_ratchet[lt8640 | tps65263 | tps546c25]` — they now BEAT their baselines; the ratchet is asking for a re-record (that is SR-1031/SR-878's intended outcome).
* `test_corpus_soft_cosmetic_floor[tps25810 | tps61088 | tps7h4012]` — **these ARE caused by the change.** Controlled on a clean detached worktree at `origin/main`: all three PASS there (4 passed in 9m50s, together with `legibility_floor_ratchet[lt8640]`). None of the three is a carrier, so the mechanism is indirect and worth understanding before re-recording: **removing a HARD changes what the lever selector picks**, which changes the emit, which moves soft/cosmetic on fixtures that never had a `dense_anchor_cluster` at all. Re-record them, but say that in the commit — a reader who assumes the ruler only touched the three carriers will not believe the diff.
* `test_legibility_floor_no_regression[bus_with_third_consumer]` is a **declared** known-red (it is in the gate train's deselect list) — not yours.
* Plus a full gate train. Registry tier alone ran **4h15m** on 09-05.

---

## 3. The lanes, re-ranked

### A. SR-1429 — decide and land (above). Unblocks SR-1031, rescopes SR-400.

### B. SR-1001 — the default-ON flip for `wire_net_names`

The blocker is gone: SR-1419 merged, and the lever now adds **no LETHAL and no
HARD anywhere in the corpus**.

    declared names lost   156 -> 53   (103 recovered; 48 fixtures recover ALL of theirs)
    lethal/hard moved     0 fixtures
    SOFT moved            1 (tps546c25 9->10)
    COSMETIC              sub_threshold_graze up on 15 fixtures — near-misses

Available today as `build_project(..., sch_gd_levers={"wire_net_names": True})`.

**The flip re-records the two-sided SR-1261 floor for all 101 fixtures** and needs
a train — the `drop_hidden_pin_names` shape (SR-1290). SR-1001 stays
`needs-decision`: is names-by-default worth the cosmetic tier?

⚠ Note the interaction: SR-1429 changes what "HARD" means, so **land SR-1429 first**
or the flip's A/B is measured on a moving ruler.

### C. SR-1422's sibling question — is the dense corpus load-bearing?

SR-1422 fixed two rows that scored an empty page. While re-baselining I measured
all six, and two more are worth a look: `adjacent_subsystems_share_nets` and
`power_tree_3_ldos_8_consumers` had ceilings roughly 2× their actuals even after
re-record. A ceiling with that much slack catches little. SR-1421's body proposes
the real fix — **make the assertion lexicographic** for the whole file rather
than per-tier — which is still open and unclaimed.

### D. §D — the ViolationKind frame audit

Now clearly the highest-yield durable lane, given §1. The method: **overlay the
scorer's MODELLED obstacle boxes on the render and look for boxes that miss their
ink.** SR-1288, SR-1289, SR-1392 and SR-1429 were all found this way. Candidates not yet
audited: every kind that has never fired in the corpus (like
`dense_anchor_cluster` had not, truly, in a long time).

### E. §E — what is actually left of it

**One HARD**, once SR-1429 lands: `tps546c25`'s `wire_through_body` — a wire
raking a `Device:L` body edge at (140.0, 110.5). Plus SR-1031's second, separable
blocker (a generic Layer-1 route riding a `Device:R` top edge at y=85.09).
`tps65263` and `lt8640` clear with no emitter work at all.

### F. §F — motifs that PLACE (SR-687, SR-384, SR-400)

Unchanged, but **re-scope SR-400 against §E above before starting.**

---

## 4. Session hygiene at handoff

* **Claims released**: SR-1031 (blocked on SR-1429), SR-1429 (draft PR SR-1431 open, so the reaper will never touch it), SR-1432 (this doc).
* **Worktrees left**: `wt1429` (the implementation), `wt1031b` + `wtctl1429` (scratch — safe to `git worktree remove`).
* **Other agents were active** on SR-829, SR-1274, SR-1407, SR-1427 — check `claim.py status` before picking any of those.

---

## 5. Traps this arc paid for

* 🚨 **`git checkout -- <file>` to undo a PROBE edit also wipes the real fix in that file**, and the tests then pass VACUOUSLY (a lost gate fix fails by *passing*). Save a copy; re-grep your marker; watch the runtime — the vacuous run was 18 s, the real one 48 s.
* 🚨 **A backgrounded python without `-u` looks DEAD.** An empty log is buffering. I started a second census into the same log and mixed two runs before noticing. `pgrep` before concluding; always `-u`; one log path per run.
* 🚨 **Don't wrap a 12-minute job in `timeout 300`.** It dies silently with a partial log that looks like a finished one. Use an exit sentinel and check for it.
* 🚨 **Matching corpus TOTALS hide two changes that cancel.** `join` the per-fixture rows: SR-1419 changed exactly 1 row of 101, which is the claim worth making.
* 🚨 **Run `.github/lint_ratchet.py --vs-base origin/main` before pushing** — it failed on 5 rules (SR-1001) and 1 rule (SR-1419) while plain `ruff check` was green. A comment splitting an import block is enough.
* 🚨 **`gh pr merge --auto` does not wait here** (no branch protection): it merges immediately and cancels in-flight runs. Poll `gh pr checks` yourself.
* ⚠ Renders are gitignored (`kicad_mcp/renders/**`) — never cite a render path in a source comment; cite the coordinates to crop.
* ⚠ A corpus fixture's paper is **A4**; solar_charger's split sheets are **A2**. Read `(paper …)` before computing an mm→px crop.
* ⚠ `build_project` returns `files`, not `sch_path`.
* ⚠ `claim.py --adopt` may refuse with a false "unpushed work" (SR-1427). The clean route is `git worktree remove` (no `--force`; git refuses if anything is at risk) — **not** `--adopt --force`.
