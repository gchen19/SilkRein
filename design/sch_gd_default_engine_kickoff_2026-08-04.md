# Making `engine="sch_gd"` the default — next-session kickoff (2026-08-04)

Epic **SR-710**. Supersedes `design/sch_gd_default_engine_kickoff_2026-08-03.md`.
Read this one: the 08-03 doc's **Lane 1 is measured and its recommendation
inverted** (do NOT enroll), and its Lane 3 has been taken by another session.

⚠ **START AT LANE 2.** This doc's own Lane 1 (`lmr33630`) was FIXED after the
first revision — see SR-845 / `fix/845-label-provenance`. Lane 1 is kept for its
mechanism and its two remaining sub-items, not as a starting point.

⚠ **Anchored at `main@2b723947`.** Re-anchor before quoting any measurement.
⚠ **Out of scope for this kickoff: issues SR-827–SR-832.** That is another agent's
Layer-1 placement-determinism lane (hyperedge springs, Gauss-Seidel order,
least-penetration branch, grid snapping, alignment constraints, geometry
order-independence) landing via PR SR-833. Do not pick those up; do not refactor
`placement.py` underneath them.

## What moved since 08-03

    PR SR-818  SR-708 Lane 1 MEASURED — do not enroll. Two defects filed: SR-816, SR-817
    SR-838     NEW — detect_bypass_banks misses parallel decaps (lmr33630 VIN+VOUT)
    PR SR-813  SR-810 slow-tier sharding      (merged)
    PR SR-812  SR-809 nightly lane fixes      (merged)
    PR SR-814  SR-797 solar net merges — root-cause  (OPEN, another session)
    PR SR-833  SR-827–832 placement determinism      (OPEN, another session — AVOID)
    PR SR-839  openEMS kickoff                     (OPEN, unrelated arc)
    SR-815     NEW epic — work the ci_deselect ledger to zero (72 entries)
    SR-819–SR-826 NEW — corpus floors, missing goldens, lane arbiter, tps65263 golden

## Flip criteria — measured state

**1. Full gate train, `GATE_TRAIN_NO_DESELECT=1` — NOT met, NOT run.** Unchanged
and now *worse*: SR-805/SR-781/SR-807 landed without one, and this session added no
train either (its work was measurement + docs only). Still the single biggest
reason criterion 1 cannot be claimed. ⚠ SR-810's sharding (PR SR-813) changed the
slow tier — the first train after that merge is also its first validation.

**2. Netlist equivalence, production frame — HALF met. `lmr33630` is FIXED
(SR-845, netlist green in both frames); `tps59124` keeps its recorded MERGE and is
not yet root-caused.** See Lane 1 and Lane 2. Measured together:
`2 failed, 301 deselected in 3001 s`. The 08-03
doc's "re-measure both first" instruction was correct and was followed:
`lmr33630`'s split is **unchanged in shape** despite SR-781's 31-line `canon.sch`
re-record, so that re-record moved the sheet without touching the defect.

**3. solar_charger under sch_gd — ✅ CLEAR** (PR SR-805), unchanged. ⚠ still
UNSELECTED (size gate) and `build_project` still dies on solar_charger (SR-791,
`KeyError: 'RVC0020A'`). ⚠ SR-796 says the regression itself was *never actually
run* under `engine="sch_gd"` — criterion 3 rests on the netlist/lex measurement,
not on the regression suite.

**4. Legacy-vs-sch_gd lex per fixture — still NOT DONE.** Unchanged.

**5. Render + eyeball — unchanged.**

**6. Legacy stays selectable** — no work needed.

## Ranked lanes

### Lane 1 — `lmr33630` VIN split: ✅ FIXED, do NOT redo it

⚠ **This lane is DONE — issue SR-845, branch `fix/845-label-provenance`.** Do not
start here; start at Lane 2. The diagnosis and fix are both landed:

    fix    LabelGlyph gains `owner: (ref, pad)` provenance; the per-pin emitter
           stamps it; serialize carries it through the page-centring rebuild;
           `_translate_cap` drags a label with a KNOWN owner only when that
           owner is THIS part. Unknown provenance (template / port / repair
           labels) keeps the old net+proximity rule verbatim.
    result lmr33630 netlist GREEN in BOTH frames (in-process + kicad-cli),
           raw_nets 9 -> 8; all four VIN labels sit on their own pins.
    gate   test_golden_harness.py + test_netlist_equivalence.py:
           **2 failed, 303 passed (1:18:11)** — `bjt_current_mirror` (the known
           declared red, SR-399/SR-452) and `lmr33630` itself, whose golden this fix
           legitimately moves. Nothing else in the corpus shifted.

**What remains on this lane** (both real, neither large):

1. **The power-symbol half.** `_glyph_rides` has the IDENTICAL hole —
   `if pnet is None or pnet == net: own = True` treats a foreign pin on the SAME
   net as OWN. `PowerSym` has no owner field, so it is the same provenance change
   one layer over. The fission direction there is the one that produced SR-658's
   `tps546c23` GND↔VOUT short across 26 pins, so it is worth closing.
2. **`test_legibility_floor_no_regression[lmr33630]`** is a declared red held
   deliberately by SR-305. This fix changes exactly that fixture's refine
   behaviour, so re-check whether the ledger entry still applies.

Retained below because the mechanism generalises and the traps are still live.

**The defect class, for reference.** Both `_translate_cap`'s label guard (SR-103)
and `_glyph_rides` (SR-658) were written against FOREIGN-net kidnapping — net
**fusion**, a short. Neither covers SAME-net kidnapping — net **fission**, a
disconnect. Placement can stack two pins of one net on a single coordinate
(`C2.1` exactly on `U1.2`), the emitter then puts BOTH pins' labels at that point,
and a net-name test says "mine" to both. On a label-only net there is no wire to
fall back on, so the nudge that separates the pins islands one of them.

**Symptom.** Production emit splits spec `VIN {U1.2, U1.3, C1.1, C2.1}` into
`/VIN {C1.1, C2.1, U1.3}` + `unconnected-(U1-Pin_2-Pad2)`. Both the in-process
and the kicad-cli frames agree, so it is a genuine missing connection.

**Mechanism (measured, not inferred).** VIN is a **label-only net — zero wires
touch any of its four pin tips**; connectivity is carried entirely by one local
label per pin. In the winning build two VIN labels are *created on `U1.2`'s tip*
and both are then moved 7.62 mm left onto `C2.1`'s tip, leaving `U1.2` bare:

    CREATE obj22784 (147.32, 110.49) rot 180   <- U1.2
    CREATE obj17264 (147.32, 110.49) rot   0   <- U1.2
    FINAL  both at  (139.70, 110.49)           -> C2.1

The movers, by call-site count over 4314 instrumented label events:

    1541  legibility_refine.py:595  refine_for_legibility   (PHASE 1 _translate_cap)
    1499  legibility_refine.py:627  refine_for_legibility   (PHASE 1 _revert)
    1200  glue.py:2929 _run_once                            (orient trials)

⚠ Both 595 and 627 are **PHASE 1** (627 is its `_revert`); PHASE 2 starts at
line 635 and never appears. The net-label slide is innocent — the cap
translation is the mover.

Drag attribution (reading `ref`/`dx`/`dy` out of the `_translate_cap` frame, for
the labels that SURVIVE into the returned geometry) gave the accepted moves:

    (147.32, 110.49) -> (143.51, 110.49)   cap=C2 d=(-3.81, 0)
    (143.51, 110.49) -> (139.70, 110.49)   cap=C2 d=(-3.81, 0)

Final `C2.1` is (139.70, 110.49), so C2 moved -7.62 total and `C2.1` began
**exactly on `U1.2`'s tip** — the same-net stack.

`refine_for_legibility`'s accept gate scores `lex1[0] <= lethal0`, soft pin-text
and cost — and has **no connectivity check**. Moving a local label off its pin
is invisible to the serialized lex because the lex does not score the netlist.
This is `erc_is_the_completeness_gate` in the wild.

**Fix shipped (SR-845): pin-identity provenance.** A net-name test cannot separate
two same-net pins sharing a coordinate, so `LabelGlyph` now carries the
`(ref, pad)` it was emitted for and `_translate_cap` drags only labels this part
owns. Labels of unknown provenance keep the old rule, which is why the corpus is
byte-identical apart from `lmr33630`.

⚠ A cheaper-looking alternative — "refuse the drag when another part's pin is
also `_near`" — was rejected: if the label really was the cap's, leaving it
behind islands the CAP instead. Provenance answers the ownership question
directly; proximity cannot.

⚠ Do NOT fix by adding wires to VIN without re-measuring — a wire can merge nets
(that is exactly why `routing.py`'s repair path prefers labels: *"a label can't
short"*).

⚠ Dead end already paid for: `routing.py`'s `repair_label_fallback` (which drops
`lab` at the stray + `alab` at the nearest anchor with `rotation=0.0`) *looks*
exactly like this rot-180/rot-0 pair. It is not the culprit — a diag run
recorded 128 records with **zero** mentioning VIN, so that path never fired.

### Lane 2 — `tps59124`: MEASURED, still the same merge — root-cause it ⭐ START HERE

The second open criterion-2 fixture. **Measured this session on `main@a1807d96`
(product-identical to `2b723947`): still RED, and the shape is UNCHANGED from the
08-01 record.** SR-805 fixed a merge class but did not touch this one.

    2 failed, 301 deselected in 3001.07 s (50:01) for the pair

    spec_only   {R1.1, U1.17}                                  (TRIP1)
                {C1.2 C2.2 C3.2 C4.2 C7.2 C8.2 R1.2 R2.2
                 R3.2 R4.2 U1.25 U1.3}                         (GND, 12 pins)
    emit_only   one 14-pin net = TRIP1 ∪ GND, carrying BOTH R1.1 and R1.2
    partition   spec 25 → emit 24

So `TRIP1` is swallowed by `GND` and **R1 is shorted end-to-end** — electrically
serious, and the exact 08-01 shape. Both criterion-2 fixtures therefore kept
their recorded shapes through SR-781's re-records and SR-805's fuse-gate change.

⚠ A merge and a split **cannot share a cause** — do not assume Lane 1's
label-slide diagnosis transfers here. `lmr33630` loses a connection; this one
gains one. Root-cause independently.

Start by localising the frame the same way Lane 1 did: compare
`emitted_netlist_inprocess` against `emitted_netlist_kicadcli` on the same emit.
In-process-clean + cli-red means a contact the coincidence union-find cannot see
(the label/anchor blind spot its docstring names); both-red means the emit really
carries the extra connection. That one measurement splits the hypothesis space in
half before any code reading.

Reproduce with:

    pytest tests/test_netlist_equivalence.py -m slow \
      -k "autoselect and tps59124" -v --tb=long

⚠ `-m slow` is MANDATORY — the production-frame gate is
`test_netlist_equiv_kicadcli_autoselect`, and a bare nodeid run **deselects it
silently**. Read the "N deselected" line: the correct run says `303 items / 301
deselected / 2 selected` for the pair.
⚠ Run it on an idle box and alone; 50 min for the pair was measured under probe
contention, so treat it as an upper bound, not a cost figure.

### Lane 3 — SR-816 / SR-817: make `lever_budget_seconds` mean something

Both filed this session with measured tables; neither is a regression from SR-807.

* **SR-816** — `candidate_budget` prices every candidate identically, but
  `sorted(LEVERS, key=rank)[0]` is `connection_aware_orient` at **index 6**, just
  past the 5-wide base grid, and its gate is O(N²). Measured overruns
  **5.9×–15.0×**; `tps65263` at k=16 ran **2 h 06 m** against a stated 625 s.
* **SR-817** — the budget does not meter `rescue_levers` (`glue.py:429`, 9-rung
  ladder, uncached `_run_once` per rung). **TWO rescues exist and only the
  registry's absolute-floor one is gated.** Also falsifies slice 3's stated
  *"even a 1-candidate budget yields the default build"*.

### Lane 4 — the experiment that may replace SR-708 entirely

Lane 1's measurement (PR SR-818) found that **the metered search never changed the
emitted result** — on any fixture, at any budget, including a completed 16-
candidate 2 h run. The pick is fixed at k=1 by the *unbudgeted* rescue, and the
rescue supplied 100 % of every measured gain.

So: run `rescue_levers` on over-ceiling designs **without** a budgeted search and
measure. If it reproduces the gains (`solar_mcu_display` HARD 10→7, cosmetic
122→113), SR-708 collapses to a small change needing no budget, no cost model and
neither SR-816 nor SR-817.

⚠ Whatever the shape, enrollment must apply only ABOVE the ceiling:
`run_on_spec` routes to the budgeted branch whenever a budget is present
(`glue.py:4913-4918`), and that branch bypasses the combo memo and caps the
search — a naive default would move all 99 routine goldens.

### Lane 5 — SR-838: parallel decaps are invisible to the motif solver

Filed this session. `detect_bypass_banks` requires **exactly one** >=3-pad
consumer pin, so on `lmr33630` it finds ONE bank (`VCC`/`C4`) and rejects both
`VIN` (`len(ic_pins)==2` — dual-pin input rail) and `VOUT` (`len(ic_pins)==0` —
inductor output, all-passive). `C1‖C2` and `C5‖C6` are textbook bulk‖HF pairs and
render scattered. Two different fixes; see the issue.

### Lane 6 — criterion 1: actually run a gate train

Nobody has run one across SR-805/SR-781/SR-807/SR-813. The box is the constraint, not the
work. `kicad_mcp/scripts/sch_gd_gate_train.sh`, and `GATE_TRAIN_NO_DESELECT=1`
for the unscoped parity number criterion 1 needs.

⚠ Run it from a DEDICATED worktree and do not edit product files while it runs.
⚠ Pin `PYTEST=` — a PATH pytest drops all deselects (0 vs 37) and uses the wrong
venv (SR-788).

### Lane 7 — SR-826 / the `tps65263` golden divergence

`tps65263`'s production emit **does not match its own committed golden**:
`golden.select_combo` calls the registry selector directly, bypassing the size
gate production obeys, so the golden records `{connection_aware_orient}` while
production ships `{}`. Measured: enrollment does **NOT** fix it (the pick is `{}`
through k=16 / 2 h 06 m). The honest repair is to make `select_combo` model the
size gate, which fixes the recorder for every future over-ceiling fixture.

⚠ Same class as `ci_deselect.py:147` (`emit_fixed(recorded) == canon` but
`emit_auto != canon`) but a DIFFERENT cause — those three are stale pre-SR-630
combos; this one is structural.

⚠ Three of the five over-ceiling fixtures (`solar_mcu_display`,
`solar_charger_pd`, `solar_charger_full`) have **no committed selection golden at
all** — the SR-801 large fixtures shipped without `canon.sch`/`combo.json`.

## Traps this run paid for

- **`solar_mcu_display` ships 4 LETHAL** `(4,10,131,122)` and selection does not
  clear them — it reaches `(4,7,127,113)`. Not an enrollment issue; a real
  open defect on a 47-part design that nothing currently gates.
- **Cache makes every row after the first in a process lie about cost.**
  `_BUILD_CACHE` and `_RESCUE_COMBO_CACHE` (spec-keyed) short-circuit later
  calls, so only the COLD row is an honest wall-clock measurement. Combo and
  emit_hash stay safe to compare; timings do not.
- **A `nohup … &` probe launched from a tool call is reaped when the call
  returns** — use `setsid nohup … & disown`. And a command containing `sleep` is
  rejected WHOLESALE before any of it runs, which can silently leave a launcher
  script unwritten while `nohup`'s error sits in a log that merely looks empty.
- **`pgrep -af … | head` can truncate your own probe off the list** and read as
  "the process died". Count first, then list.
- **Code resemblance is not evidence.** `repair_label_fallback` matched the
  observed label pair exactly and was still the wrong answer; the diag disproved
  it in one run. Instrument before believing a call path.
- **The two frames again.** `serialize()` and the emit bundle differ by a
  constant `(+8.89, +8.89)` here. Verify the offset is constant across several
  points before comparing coordinates across frames.
