# sch_gd testing — kickoff, 2026-09-05

Successor to `design/sch_gd_testing_kickoff_2026-08-28.md`, which is **consumed**:
its §A, §B, §C and both §D findings are merged. Everything below is measured on
`main` at `38494706`, with the command that produced it, so the next session
re-runs rather than re-argues.

Predecessors: the 08-28 kickoff (the framing this replaces),
`design/sch_gd_1260_soft_tier_adjudication_2026-08-29.md`,
`design/sch_gd_1290_drop_hidden_pin_names_default_2026-08-29.md`.

---

## 1. What the 08-28 arc actually established

| lane | outcome |
|---|---|
| §C SR-1252 | ✅ `ea32d5c7` — the standing floor red was a *good* result nobody recorded |
| §A SR-1260 | ✅ PR SR-1322 — the two scorers never disagreed; **one flag** did |
| SR-1290 | ✅ `c235d238` — `drop_hidden_pin_names` is the production default |
| §B SR-1261 | ✅ `38494706` — a soft/cosmetic floor for **all 101** fixtures |
| §D SR-1288 | ✅ `f63cef46` — mirrored captions boxed off their own ink |
| §D SR-1289 | ✅ `dedfd6d7` — a wire through a caption can be scored HARD |
| §E SR-1031 | root-caused, remedy **refuted**, left open with both |

**The headline number: 673 of the corpus's 1103 SOFT (61 %) were a keepout for
pin-name text KiCad never draws.** `(pin_names (hide yes))` on `Device:R`,
`Device:LED`, `Transistor_BJT:*`, `Connector_Generic:*` — rendered at 600 dpi,
10 of `flasher_astable`'s 13 markers sat on blank canvas. Dropping them moved
LETHAL/HARD on **0 of 101** fixtures.

Two corrections the arc forced on the 08-28 framing, both worth keeping:

* **"the two scorers disagree by a whole tier" was impossible as stated.** Every
  opt-in detector `diagnose` enables can only ADD violations; a superset cannot
  subtract 13. The delta was one flag that `faithful_pin_text` enables as a side
  effect. When a measurement is arithmetically impossible, the framing is wrong,
  not the data.
* **"§B needs a nightly lane" was off by an order of magnitude.** SR-940's
  25–51 min/fixture is the *scorecard's* auto-select path. Both corpus floors
  use one fixed-combo emit through the verification cache: **101 fixtures in
  11.5 min, mean 6.8 s.** Adding the soft floor to the existing file cost
  ~zero — the cache is already warm from the lethal floor.

---

## 2. The lanes that replace it, ranked

### A. SR-1385 — the flip made the EXP-G ratchet vacuous (priority:high, OPEN)

`SR-1290`'s flip removed the phantom `wire_over_pin_text`, and the EXP-G ratchet
was asserting a ceiling of 88 against an actual 7. `66a90a08` re-derived the
ceilings; **SR-1385 is still open** for the rest of the class.

**Do this first.** It is the direct fallout of the flip, and a ratchet asserting
88 against 7 is the "a gate that passes without asserting its thing" shape this
repo calls a `bug`. Ask of every other frozen `wire_over_pin_text` number
whether the flip made it vacuous too.

### B. SR-1392, SR-1084, SR-1001 — undeclared / declared main reds

`SR-1392` (`test_solar_charger_label_body_overlap_drop`) is undeclared and lives
in the fast tier. `SR-1084` and `SR-1001` are known-red with entries. A red that is
always there teaches the next session to ignore its group — the SR-1252 lesson,
which cost this arc two days of unreadable floor groups.

### C. §E — the three switching-regulator lethal carriers

`tps65263`, `lt8640` (SR-1031), `tps546c25`: the entire corpus lethal/HARD
residue, all one family (SR-400).

**SR-1031 is now root-caused, and its obvious fix is refuted — read the issue
before starting.** In short: `bypass_rail.emit()` returns a `LocalLayout`
without `annotation_hints`, so its caps fall through to the generic occupancy
search, which assigns Reference and Value the *identical* anchor (verified in
the artifact: `separation dx=0.000 dy=0.000`). But a fixed-offset hint is
measured **net negative corpus-wide** — `use_bypass_rail` is default-ON, and the
hint costs 3 new HARDs on `bq25622`/`tps61235` to clear 1 caption stack on
`bq25622_charger`. A blind hint cannot beat an occupancy-aware search; the real
fix is occupancy-aware co-planning inside the motif, the way `comb` does it.

Also on SR-1031: its 2 `wire_on_body` are **not** the motif's rail — a generic
Layer-1 route rides a `Device:R`'s top edge at y=85.09 because moving the caps
pushed it there. Two separable blockers, neither of them "invent a VIN rail".

### D. SR-1367 — the greedy fold cannot see `annotation_over_annotation`

`_override_holds` reads SOFT off the selector's lex, and `_serialized_lex` calls
bare `score_schematic`, which leaves `detect_annotation_stack` OFF. Measured on
`tps7h4012`: blind SOFT 3 → 3 while the shipped SOFT is 3 → 5.

**The veto is refuted in the issue.** I built it; the registry tier killed
`port_labels` on three fixtures whose goldens accept exactly that trade. A real
fix must price captions AGAINST what a lever recovers (`port_labels` recovers
every dropped port on all four measured fixtures for 1–2 caption mashes), not
veto on captions alone.

### E. §D — the ViolationKind frame audit

Still the durable follow-on. SR-1288 and SR-1289 were two of its answers, and the
method that found both is repeatable: **overlay the scorer's MODELLED obstacle
boxes on the render and look for boxes that miss their ink.** A lex is a
statement about the model; only the render is a statement about the artifact.

### F. §F — motifs that PLACE (SR-687, SR-384, SR-400)

Unchanged from 08-28. SR-1251 proved the shape.

---

## 3. What the new floor gives you

`test_sch_gd_corpus_lethal_floor.py` now carries **both** floors for all 101
fixtures, in the SHIP frame (`shipped_lex`), at the same cost class:

```
lethal/HARD == (0,0)          except 3 named xfail carriers
soft/cosmetic == recorded     except those 3, skipped
corpus totals frozen: SOFT 430, COSMETIC 614
```

Verified on merged `main` (`38494706`) AFTER the 7 commits that landed between
the floor being recorded at `c235d238` and SR-1381 merging: **98 passed, 3
skipped** — those commits did not move emission, so the frozen numbers hold.

**The soft floor is TWO-SIDED**: a rise is a regression *and* an improvement
fails, asking you to re-record. That is deliberate (the SR-986 canary lesson) —
these numbers are a pure function of `(spec, combo)`, so a failure always means
someone changed behaviour and never flake. Re-record with
`scripts/soft_cosmetic_floor_1261.py`, which prints a paste-ready block.

⚠ **A new corpus fixture with no floor entry fails with instructions.** That is
the hole the gate closes — do not delete the entry, record it.

---

## 4. Traps this arc paid for

* 🚨 **Scoring a `.canon.sch` golden is meaningless.** Its ~55 placeholder
  `"<UUID>"` collapse the obstacle pool (29 obstacles vs 77 on the real emit).
  This produced four confident "WORSE" verdicts that were pure artifact. Emit
  both sides and score both.
* 🚨 **`select_combo` probes AUTO-WRITE the combo golden.** Mine silently baked
  a bad pick into `tps7h4012.combo.json`. Read `git status` before committing.
* 🚨 **The combo recorder is `check_selection_golden`** via
  `test_selection_golden_slow[...]` with `-m "slow or not slow"` — the registry
  test does NOT write under `SCH_GD_UPDATE_GOLDENS=1`. Verify BOTH emit frames
  after; `test_emit_golden_fast` re-emits at the recorded combo, a different path.
* 🚨 **"gate train GREEN" ≠ "my diff is tested."** The train gates the sch_gd
  emitter. `test_schematic_refine.py` and `test_schematic_inspect.py` are in NO
  tier — three green full trains missed a real bug in both, and CI caught it. If
  your diff touches anything outside `kicad_mcp/authoring/sch_gd/`, run the PR
  job's set: `ci_affected.py <base> <head>` then pytest those files.
* 🚨 **`gh pr merge --auto` does NOT wait here.** No branch protection ⇒ no
  required checks ⇒ it merges immediately and cancels the in-flight runs. Check
  `gh pr checks` exit 0 yourself, then plain `--squash`.
* ⚠ `git diff origin/main` on a branch that is merely BEHIND shows main's newer
  work as deletions and looks exactly like a destructive revert.
  `git merge-base --is-ancestor` first.
* ⚠ A render A/B cropped at the same FRACTION of two sheets with different
  extents compares different zoom levels. Measure overlaps; don't eyeball scale.
* ⚠ Give worktrees issue-specific names — `wtmain` already existed from another
  session. Each needs its own venv with the editable finder repointed, not just
  `pyvenv.cfg`.

## 5. The method note worth carrying

Twice this arc I called a selector pick a regression after pricing **one side**
of its trade, and twice the corpus refuted it — once costing two ~5 h trains.
`port_labels` on `tps7h4012` looked like a clear regression on `tier_lex`
(0,0,0) → (0,0,2) until the question "what does the lever BUY?" was asked: it
recovers **every dropped port on all four** fixtures that carry it, and a
dropped port renders with no visible label at all.

Every `Lever` in `registry.py` declares its `Improvement`. **Read it, and
measure it on both sides, before judging a pick.** A guard that prices one side
of a trade always looks correct on the fixture that motivated it.
