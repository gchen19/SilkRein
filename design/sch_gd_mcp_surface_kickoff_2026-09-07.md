# sch_gd as an MCP service — kickoff, 2026-09-07

Successor to `design/sch_gd_testing_kickoff_2026-09-06.md`. That doc's lanes
are the emitter's; this one is about **what an agent driving the MCP server
actually gets**, because the 2026-09-06 session found the defects were on the
tool surface, not in the emitter. Everything below is measured on `main`
between `d3e7112f` and `2c366cae`, with the command that produced it, and the
issue that carries the numbers.

---

## 1. The finding that should reframe the next session

**The emitter and its gates are well tended; the MCP tool surface was not.**
Every open `schematic` issue had a comment from another agent within three
days, the corpus lethal/HARD floor is zero on 98 of 101 fixtures — and yet an
agent calling the server could not reproduce the roadmap's own headline
number, and could not see 8 of the 9 defects a reviewer sees on the flagship
real design. Three seams, one class ("built but unreachable", SR-708/SR-1010):

| issue | seam | measured before → after |
|---|---|---|
| SR-1438 ✅ | MCP `build_project` had no `sch_gd_levers` | pic_programmer eyeball (0,9,38,42) → (0,3,37,41), byte-identical to the canary's cell |
| SR-1439 ✅ | `score_schematic` scored the SELECTION frame only | same pic file: production (0,1,86,28) vs eyeball (0,9,38,42) — 77 of 86 SOFTs were pin-text keepouts with no glyph under them, 8 of 9 HARDs invisible |
| SR-1440 ✅ | MCP `build_project` had no `strict_footprints` | 3 of the 14 smallest corpus fixtures refused entirely (no schematic) |

**The method:** drive the TOOL functions in-process
(`kicad_mcp.tools.authoring.build_project.fn`, not the library), score with
the tool's own `score_schematic`, and compare against what the canary /
library records. Memory: `feedback_check_the_mcp_seam_not_just_the_library`.

**Use `lens="eyeball"` for anything about how a sheet LOOKS.** It is exactly
`corpus_render.diagnose`'s frame (the demo canary's and `evals/grade.py`'s);
the default `"production"` lens is the selector's frame and reads a different,
non-comparable number. The two are deliberately different (SR-628, SR-126).

---

## 2. The corpus on the eyeball lens (all 101 fixtures, recorded combo, ship frame)

    production  L/H/S/C = 0 /  4 / 430 / 614    (what the SR-1261 floors gate)
    eyeball     L/H/S/C = 0 /  8 / 154 / 653    (what a reviewer sees)

* HARD carriers on the eyeball lens: the three known ones (tps65263, lt8640,
  tps546c25 — SR-1429 says three of their four are false positives) **plus two
  the production floor cannot see**: `ltm4644` (`label_over_label` +
  2× `label_inside_body`) and `tps61235` (`wire_through_own_power_body`).
* SOFT by kind: `critical_attach_far` 60 (22 fixtures) ·
  `annotation_over_annotation` 26 → **12 after SR-1464** · `pin_text_over_pin_text`
  26 (7) · `divider_as_floaters` 21 (12).
* Only 5 fixtures are (0,0,0,0) on the eyeball lens.

Reproduce: emit each fixture with `cached_run_once(spec, recorded_combo)` +
`golden.SERIALIZE_KW`, then `score_schematic_report(sch, spec=spec,
lens=...)`. ~25 min cold for 101 fixtures. The 09-06 session's census script
and JSON are gone with its scratchpad; the recipe is three lines.

---

## 3. What landed, what was reverted, and why

### Landed

* **SR-1438 / SR-1439 / SR-1440** (PRs SR-1442, SR-1446, SR-1444) — the seams above.
* **SR-1464** (PR SR-1470, `2c366cae`) — a part's own Reference printed over its
  own Value. 18 of the corpus's 26 `annotation_over_annotation` hits were
  this: the placer's de-stack keeps a "harmless self-stack" when its four-side
  re-search and the stack-below slot are both blocked. The fix lives in the
  **score-gated ship-frame repair** (`_repair_ship_annotation_overlaps`), which
  now also targets SOFT self-stacks and walks the INLINE slots first
  ("C1 4.7uF"), accepting only on a strict SOFT drop with L/H not rising under
  the full re-score. Corpus: 26 → 12, 0 worse rows on either lens, 12 emit
  goldens re-recorded, 5 SR-1261 cells down by one cosmetic. **A placer-side
  prototype cascaded** (C11's inline slot was L2's default slot on tps65263) —
  a box model cannot see that; the re-score refuses it. That is the reusable
  lesson: caption moves belong in the repair pass.

### Reverted — and still owed

* **SR-1458** (PR SR-1462 → reverted by SR-1467/SR-1466; **issue reopened**). The
  scorer's WIRE×WIRE branch decided "same net" by intersecting inferred
  net-NAME sets; a net drawn purely as wires colours EMPTY, so two segments of
  one union-find component read as "different nets" at LETHAL. ecc83's only
  LETHAL is this false positive (heater net, ERC 0). The fix is right; the
  landing was wrong: the same scorer is `_serialized_lex`, and on
  `i2c_pullup_pair` it moved the selector's pick to a combo whose ship frame
  carries an eyeball HARD. **Re-land recipe** is on the issue: full
  `test_golden_harness.py` on the branch, adjudicate every moved selection on
  the eyeball lens, fast train, and for i2c_pullup_pair the SR-126
  `legibility_guard` (or price `label_over_pin_text` where the selector sees
  it).

---

## 4. The lanes, ranked by what the eyeball lens says

### A. SR-1458 — re-land (above). One real design's false LETHAL, one fixture's selection to guard.

### B. `critical_attach_far` — the largest reviewer-visible class, and NOT a lever away

On `mcu_decoupling_congestion` (12 caps, 27–92 mm from U1's nearest +3V3
pin) **no candidate in the selector's grid moves a single one**;
`decap_anchor` goes LETHAL. Root: the bank has 4 U1 pins ⇒ V1
`detect_bypass_banks` rejects it (SR-838 case A), AND the placeholder MCU has
every pin on its LEFT edge ⇒ `bypass_rail` declines without
`bypass_rail_all_edges`. With BOTH opt-in levers the row fires and the
composition is right (render: a tidy bank beside the IC) — but the corpus A/B
over the 22 far-carriers says **not enrollable as-is**: far clears on 14 of 17
fixtures where the rail fires and buys LETHALs on 11 of them (tps65263 0→8,
tps59124 0→7, ltm4644 0→24). The row's rail/lead wires are drawn with no
obstacle model — the SR-687 seam, the SR-1149 lesson. Full table on SR-838. What it
needs before enrollment: a decline/reroute when the lead would cross foreign
geometry. That is the highest-value emitter lane in the corpus.

### C. The two eyeball-only HARD carriers

`ltm4644` (`label_over_label` VIN1/VIN4 + VOUT3 `label_inside_body` ×2 —
interior-pin labels, the SR-985/SR-1155 class, combo already has
`interior_pin_labels`) and `tps61235` (a wire through the `SW` PWR_FLAG glyph
— the SR-126 pierce class on a flag the pin-typing put there). Neither is gated
by anything today. Cheapest first move: enroll an eyeball-lens HARD floor for
the corpus (0 lethal / ratchet hard) beside the production one, so these stop
being invisible.

### D. pic_programmer's residual 3 HARDs — all one class

`Net-(D11-A)` buried in LED D9's body, `VPP_ON` eclipsing DB9 pin '3': a label
whose text runs INTO the part instead of away. That is `label_outward_justify`
— SR-1274's lane, held by another agent. Do not duplicate; check its state.

### E. Self-stack residue after SR-1464

12 remain: the 3 rotated parts (a 90°/270° field is counter-rotated by
`horizontal_fields`, "the same row" means something else — the inline fan is
unrotated-only by design), and slots where both inline sides are under a
label or would not strictly improve. The rotated case wants its own inline
geometry; measure first — 3 hits may not be worth it.

### F. Deferred, unchanged

SR-687 (motifs should PLACE), SR-864 (cap-owning passes destroy alignment), SR-1367
(fold blind to `annotation_over_annotation` — note SR-1464 shows the REPAIR pass
is the right place, not the fold), SR-400 (re-scope: the "19/19 residue" is
from a dead baseline; today 3 fixtures / 4 HARDs, 3 of them SR-1429 false
positives).

---

## 5. Session hygiene at handoff

* **Claims held: none.** Worktrees removed: wt1438/39/40, wt1458, wt1466,
  wtmain2, wt1464. `wtexp2` (detached at 705233aa, scratch) may still exist —
  safe to `git worktree remove --force`.
* Renders (gitignored) under `kicad_mcp/renders/schematic/2026-09-05/` and
  `2026-09-06/`: `1438_pic_mcp_bare_vs_pinned`, `ecc83_lethal_crossing`,
  `census_eyeball_worst` (the 12-cap staircase vs the bank row),
  `1464_inline_caption`.
* Other agents active on SR-1429, SR-1274, SR-1435, SR-1404 at handoff — `claim.py
  status` before touching any of those.

---

## 6. Traps this session paid for

* 🚨 **A scorer change is a selection change.** Re-scoring 101 sheets moved
  nothing; re-emitting moved a pick. `boundary_score` is also
  `_serialized_lex`. Verify with `test_golden_harness.py` (14 min, `-n 6`),
  not with a re-score, and ride the train.
* 🚨 **The gate-train script BLOCKS on `flock 9` itself.** A polling
  `until flock -n …` wrapper never wins the hand-off against blocked waiters
  — mine sat 11 h. Launch `scripts/sch_gd_gate_train.sh fast` directly,
  detached (`setsid nohup … &`), and read `GATE_TRAIN_EXIT=` from its log.
* 🚨 **Harness background waiters get killed under memory pressure** (a dozen
  of mine at once). A detached `setsid` script with a 5-minute sleep survived
  and did the merge. Do not leave polling loops behind — they were the
  memory pressure.
* 🚨 **`gh pr merge --delete-branch` from a worktree fails AFTER the merge**
  (`'main' is already used by worktree …`). Check `gh pr view` before
  retrying anything.
* 🚨 **Two censuses in two processes are not an A/B.** Emits from separate
  processes differed (the SR-1458 scorer had changed selection between them),
  and the "regression" was that, not the patch. A/B = same cached emit, one
  process, the patch toggled by monkeypatch.
* 🚨 **A caption escape in the PLACER cascades**; the same escape in the
  score-gated REPAIR cannot. When a move's acceptance depends on what a
  neighbour will do later, gate it on the full re-score.
* ⚠ `build_project` result `files` is a DICT (`{'pro','sch','pcb','lock','dru'}`).
* ⚠ Demo-regen specs need `KICAD_SYMBOL_DIR` + `KICAD_FOOTPRINT_DIR` = the
  demo's `lib/`; the diagnose lens is what the canary ratchets, not the
  production one.
* ⚠ A run under `pgrep` shows 0 for `python -m pytest …` if your pattern
  starts with `pytest`; match on the test path instead.
