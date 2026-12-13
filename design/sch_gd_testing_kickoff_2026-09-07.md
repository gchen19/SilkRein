# sch_gd testing — kickoff, 2026-09-07

Successor to `design/sch_gd_testing_kickoff_2026-09-06.md` (SR-1432 / PR SR-1434),
consumed in one day. Its lane A (SR-1429) is implemented, gate-trained and pushed;
its lane B (SR-1001) turned out to rest on a premise that was false, and is now
SR-1465. Everything below is measured, with the command that produced it.
`main` is `c160c170`; the SR-1429 branch is `3c24e38e`, based on `c4ff9bc4`.

---

## 0. Read this before anything else: check state, then measure

**Three of the five issues this session filed were fixed and merged by OTHER
agents within hours of being filed** — SR-1443 (PR SR-1448), SR-1474 (PR SR-1486),
SR-1492 (PR SR-1493). Two of them cleared blockers this doc would otherwise have
told you to work around.

That is now the dominant fact about working in this repo. The 09-06 kickoff
carried the warning "kickoffs list already-closed issues as OPEN"; it is worse
than that, because a merged fix also **invalidates the measurements** a kickoff
quotes. Before picking up any lane below:

    gh issue view <n> --json state,labels        # is it even open
    git log --oneline origin/main -20            # what landed since
    <re-run the measurement the lane rests on>   # is the number still true

Every number in this doc was re-measured on `c160c170` today, and two of them
changed while the doc was being written.

---

## 1. The tally that should shape how you triage

The 09-06 doc's thesis was "every headline defect was a GATE, not code". SR-1429
was worked to completion this session, and the thesis held harder than expected.
What that one detector fix surfaced:

| # | thing | gate or code? |
|---|---|---|
| 1 | `dense_anchor_cluster` fires on 4 mm of clear air | **gate** |
| 2 | `lt8640` `KNOWN_LETHAL_CARRIERS` entry | **gate** — 32 candidate combos spent defeating a defect that did not exist |
| 3 | `tps65263` carrier entry | **gate** — same phantom |
| 4 | `tps546c25` carrier clause (a) | **gate** — same phantom |
| 5 | `off_page` "2 part(s) placed off-page" | **gate** — measured the placer's frame; shipped sheets differed by ONE WIRE, 1.27 mm |
| 6 | `legibility_refine` "lowers cost" (SR-1492) | **gate** — the 57-point win WAS the phantom |
| 7 | `test_off_is_byte_identical` (in SR-1465) | **gate** — would have compared ON against ON after the flip |
| 8 | `connection_aware_orient` passthru drops 15 of 63 params (SR-1472) | **CODE** |

**Six gates, one code defect** — and #2 and #6 are the ones worth internalising,
because in both a false positive was *manufacturing a pass*:

* `lt8640`'s entry proved across 32 combos that no lever could clear its HARD,
  then specified an emitter work item to fix it. The three labels were 11.43 and
  10.16 mm apart. Nothing was ever stacked.
* `legibility_refine` was credited with lowering cost 91.07 → 34.23 on
  `crystal_rotated`. The area-weighted cost weights a HARD heavily, so that
  57-point "improvement" was the phantom leaving. Remove it and the pass trades
  one SOFT for one COSMETIC: **+0.006 %**, a wash, and always had been.

So the triage question is not only "is this red real?" but **"is this GREEN
real?"** A gate that passes because of a defect elsewhere is invisible until the
defect is fixed, and then it fails and looks like your regression.

The method, cheapest first, unchanged and still the one that works:

1. **Control on clean `main` before believing anything is yours.** Detached
   worktree at `origin/main` + the venv symlink. Did this for all 9 train
   failures: 287 passed on `main`, so all 9 were attributable — and then the
   attribution turned out to matter, because 6 of them were gates.
2. **Bisect / A-B by toggling the mechanism, not the tree.** Setting
   `boundary_score._STACKED_MIN_GAP_MM = float("inf")` restores pre-SR-1429
   behaviour in-process, so both arms run in one command with no checkout.
   That is what produced the 91.07-vs-34.23 table in one shot.
3. **Print the margin, not the boolean.**
4. **Vary one input and look for a FLAT response.**
5. **Render and look.** `lt8640`'s "stacked" labels are separated by whole
   capacitor symbols.

---

## 2. 🚩 SR-1429 — pushed, gate-trained, two things left

Branch `fix/1429-…` @ `3c24e38e`, draft PR SR-1431, claim held. What it does:
`dense_anchor_cluster` measures the adjacent-glyph gap instead of the cluster's
aspect ratio. `_STACKED_MIN_GAP_MM = 0.5` — **confirmed by the owner
2026-09-06**; a pile has a negative gap, the tightest legitimate corpus cluster
(`tps65263`, four VIN labels at the 2.54 mm pin pitch) has +0.72 mm.

### What it buys, measured both arms against clean `main`

    lt8640     (0,1,0,9)  -> (0,0,0,9)    graduates, NO emitter change
    tps65263   (0,1,4,29) -> (0,0,4,29)   graduates, NO emitter change
    tps546c25  (0,2,9,23) -> (0,1,9,23)   keeps wire_through_body — a REAL defect

`KNOWN_LETHAL_CARRIERS` 3 → 1. Corpus-wide **HARD −3, SOFT −9, COSMETIC +6**
(`ltm4644` alone is SOFT −8, a win nobody had spotted; the 09-06 doc predicted
three regressions and got one improvement and two cosmetic rises).

### Gate train, full, from `wt1429`

    main       FAIL   8 failed, 1107 passed   (30m26s)
    floor      PASS   65 passed               (23m11s)
    legacy     PASS   220 passed              (2m16s)
    scaffold   FAIL   1 failed, 249 passed    (32m21s)
    registry   FAIL   4 failed, 105 passed    (5h27m14s)

Resolved in `3c24e38e`: the 7 emit goldens (re-recorded via
`SCH_GD_UPDATE_GOLDENS=1`, the gate's own recorder; re-verified read-only
**101/101**), and `off_page` (now asks about EXTENT, predicate split out and
unit-tested; `test_sch_gd_scorecard.py` **187 passed**). Netlist equivalence on
all seven re-recorded fixtures: **21/21**, including all seven
`kicadcli_autoselect` variants (2h58m).

`scaffold` is fixed by **SR-1492 / PR SR-1493, already merged to `main`** — it moved
the gate to `mcu_quad_decoupling` (a fixture where the pass really does win,
−69.9 %), asserts the premise, and adds a materiality floor. Rebasing picks it
up.

### 🚩 What is actually left — TWO items, and the second is a trap

**(a) Four stale combo goldens.** `registry`'s 4 failures are all
`test_registry_selects_recorded_combo`: removing three HARDs moved what the
selector picks.

    ltm4644                          {} vs recorded {'interior_pin_labels': True}
    regulator_with_fb_and_indicator  {decap_anchor, pin_anchor, lane_arbiter} vs {pin_anchor, lane_arbiter}
    tps25810                         selection changed
    tps61088                         selection changed

Good news, verified: three of those four are in the netlist set above and their
**autoselect** netlist tests pass, so the new picks are netlist-correct. These
goldens are **stale, not wrong** — a re-baseline, not a bug hunt.

⚠ A selection regen moves the L6 legibility floor's measurement frame (SR-878's
explicit coupling), so combo goldens + emit goldens + that floor must be
re-recorded **together** and re-eyeballed. Piecemeal produces a floor scoring a
frame no user receives, which is the SR-628 mistake this whole arc is about.

**(b) The rebase needs a RE-MEASURE, not a conflict resolution.** `git rebase
origin/main` conflicts in `test_sch_gd_corpus_lethal_floor.py`, and one hunk is
semantic:

    HEAD (main, SR-1464)   "tps546c23": (2, 33)
    ours  (SR-1429)        "tps546c23": (2, 34)

SR-1464 landed on 2026-09-06 and re-recorded five cosmetic cells DOWN (the
ship-frame repair learned to fix a part's own Reference-over-Value self-stack).
`tps546c23` is in **both** its set and SR-1429's. Taking either side is wrong; the
post-rebase value has to be measured on the combined tree. The other hunk is two
independent comment blocks — keep both.

🚨 Do not resolve this with `--ours` / `--theirs`. During a rebase those are
inverted relative to intuition (see `feedback_878_floor_reframe`), and here
neither side is the answer anyway.

---

## 3. The lanes, ranked

### A. SR-1429 to green — finish (a) and (b) above. Unblocks SR-1031, rescopes SR-400.

Cheapest path: rebase onto `main`, re-measure the whole `_SOFT_COSMETIC_FLOOR`
(not just the conflicted rows — SR-1464 and SR-1429 both moved cosmetics and they
overlap), regen the 4 combo goldens + emit goldens + L6 floor together, render
the movers, then one full train. Budget the registry tier at **5h27m** as
measured, not the 4h15m the 09-06 doc quoted.

### B. SR-1465 — the `wire_net_names` flip. **UNBLOCKED, and needs re-measuring.**

The owner decided 2026-09-06 to flip it ON. Then the measurement said the flip
added HARDs — which is why PR SR-1475 is a draft marked BLOCKED. **SR-1474 (PR
SR-1486) has since merged and fixed the cause**, going further than this session's
analysis: the "3.35 mm drift" was three conflated mechanisms, dominated by the
refusal comparing *content* boxes against a detector that reads
`emit_subsystem_box`'s *padded* rectangle (5.08 mm x, 10.08 mm y, systematic).

Re-measured on `c160c170` today, at the recorded combo, both arms:

    signal_bus_crossing   OFF (0,0,0,6)  -> ON (0,0,0,5)    no new HARD, cosmetic -1
    tps546c25             OFF (0,2,9,23) -> ON (0,2,10,24)  no new HARD

Both fixtures that previously broke the flip are clean. **PR SR-1475 is now
stale** — its two fixes are redundant (`main` already forwards `wire_net_names`
through the orient passthru, and its own refusal rewrite is superseded), and the
corpus A/B in its body is measured against the old refusal. Rewrite it against
`main` rather than rebasing it.

What SR-1475 still has that is worth keeping: the test work.
`test_off_is_byte_identical` compared `engine="sch_gd"` against
`sch_gd_levers={}` — two spellings of the same OFF before the flip and the same
ON after it, so it would have passed while asserting nothing. Both arms named,
difference asserted first, sabotage-verified (4 of 12 red).

⚠ Order: land SR-1429 first, or the A/B rides a moving ruler again.

### C. SR-1472 — the passthru drift. OPEN, `priority:high`, unclaimed.

`_gate_connection_aware_orient`'s passthru is a hand-written 48-key `dict(...)`
and drops **10 real parameters** — `pinned_refs` (SR-720!), `hex_label_nets`
(SR-1293), `pin_tip_declash_gate`, and six default-OFF levers including
`interior_pin_labels`, which is SR-1155's lane. The gate re-enters `_run_once` for
every candidate *and for the build it returns*, on 14 of 101 fixtures.

`wire_net_names` was fixed there as a one-off (both by this session and on
`main`), so the acute bug is gone — but the shape remains, and the next lever
anyone turns on hits it silently. Two sibling gates 30 lines above derive their
passthru from `locals()` precisely so it "can never drift as levers are added";
the comment saying so sits above the dict that drifted.

Exit: convert to the `locals()` pattern with a declared exclusion set, plus a
test asserting `set(_run_once params) - set(passthru) == <exclusions>`. ⚠ That is
a behaviour change on 14 fixtures — ten parameters start being honoured — so it
needs its own corpus measurement and floor re-record.

### D. §E — what is left of the corpus's HARD residue

**One**, once SR-1429 lands: `tps546c25`'s `wire_through_body`, the trunk riding
L1's top body edge at y=111.76 across its span. `RESCUE_KINDS` covers only
`wire_on_body`, so no rescue rung can ever match it; it needs a de-rake rung for
the HARD body-edge rake. Its carrier entry now names exactly that one thing.

### E. §D — the ViolationKind frame audit

Still the highest-yield durable lane, and this session strengthens the case: of
the audit's method — *overlay the scorer's MODELLED boxes on the render and look
for boxes that miss their ink* — SR-1288, SR-1289, SR-1392, SR-1429 and now SR-1474 were
all found this way, and SR-1474's finding (content vs padded boxes, 5.08/10.08 mm,
systematic across all 7 multi-subsystem fixtures) suggests the mismatch is a
class rather than a series of one-offs. Candidates: every kind that has never
fired in the corpus, and every place a pass models a box the serializer also
models.

### F. SR-400 / SR-687 / SR-384 — motifs that PLACE

**Re-scope before starting.** SR-400 was aimed at four HARD targets; three were
phantoms. `lt8640`'s "this cap bank wants a VIN rail with per-cap stubs" work
item is void.

---

## 4. Session hygiene at handoff

* **Claims**: SR-1429 held (agent `agent-1148694b`), SR-1499 held for this doc.
  SR-1465 released with PR SR-1475 open. ⚠ `claim.py release 1465` left the
  `in-progress` label on the issue — the label is script-owned, so it was not
  cleared by hand; worth a look.
* **Worktrees**: `wt1429` (train tree, logs under
  `kicad_mcp/logs/gate_train/20260906-120840-full/`), `wt1429b` (the rebased
  tree where the goldens were recorded — this is the one at `3c24e38e`),
  `wt1465`, `wt1499`, `wtctl1429` (clean-`main` control). The `ctl*` ones are
  scratch, safe to `git worktree remove`.
* **Other agents were active** on SR-1453, SR-1274 (EXPIRED claim, 1433/420m),
  SR-1464, SR-1454. Check `claim.py status` before picking any of those up.
* **SR-1274's claim is EXPIRED** and its branch has commits — it is the owner of
  `bus_with_third_consumer`, the declared red that blocks re-recording the L6
  floor cleanly. Worth adopting.

---

## 5. Traps this session paid for

* 🚨 **Testing the extracted helper is not testing the gate.** Splitting
  `off_page_count` out, I inserted the `def` at column 0 *inside* `score_stages`.
  The file still parsed, the three new unit tests passed (they import the helper
  directly), and `score_stages` silently lost every stage after `place`. The
  **lint ratchet** caught it — 50 new findings, all in one file. Run the gate,
  not just its predicate; and `git diff --stat` on a "small" edit that reports 50
  lint findings is telling you something.
* 🚨 **Two runs into one log.** Launched netlist equivalence once with a relative
  interpreter path and again with an absolute one, both redirecting to the same
  file; the progress dots were a mix of two runs. Same trap the 09-06 doc
  recorded. One log path per run, and `ps -o etime` the controller before
  trusting a percentage.
* 🚨 **A `run_on_spec(spec)` with no kwargs is the full sweep.** The
  `kicadcli_autoselect` netlist variants took **2h58m** for 7 fixtures. Scope to
  the fixtures you changed and say so, rather than running the whole file.
* 🚨 **A metric named for the artifact may not measure it.** `off_page` said "2
  part(s) placed off-page" while the shipped sheets differed by one wire. Read
  what frame the metric consumes (`res.positions` is the placer's) before
  believing the noun in its message.
* ⚠ **`gh pr edit` fails on this repo** with the projects-classic deprecation.
  Use `gh api -X PATCH repos/<owner>/<repo>/pulls/<n> --input -`.
* ⚠ **The main checkout is shared.** `~/SilkRoute` was mid-`git
  bisect` (a long detached-HEAD chain in its reflog) for part of this session.
  Do stateful work in your own worktree and leave that tree alone.
* ⚠ Renders are gitignored — cite coordinates to crop, never a render path, in a
  source comment or a golden.
