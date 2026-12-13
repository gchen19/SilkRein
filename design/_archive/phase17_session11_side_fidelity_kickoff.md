# Phase 17 session 11 kickoff — side-of-IC placement fidelity (`side_hint`)

**Status: kickoff (design only), written 2026-06-09.** Dedicated session —
packer changes in this repo regress in cascades (the schematic lane arbiter
took 4 failed attempts; see `design/sch_gd_lane_arbiter_handoff_2026-06-09.md`
for the cautionary tale), so this gets its own session with a ratchet metric,
not a quick patch.

**Branch context:** start from `phase17-datasheet-fidelity-exps` (12 commits
ahead of main `675d2a5`, NOT pushed — push + PR can ride along or precede).
That branch carries everything this kickoff references: the side-map metric,
the golden graphs, the escape-stub generator, the reshaped keep-out, the
clustered island pours, the un-vacuoused route asserts, and the freerouting
skill. Read first:
- `design/phase17_datasheet_fidelity_experiments_2026-06-09.md` (the whole
  evidence base, esp. §EXP-D and §EXP-V)
- `design/pcb_placement_and_routing_strategy_2026-06-09.md` §5 (this is
  item 1 of that plan)
- `.claude/skills/freerouting/SKILL.md` (how to verify routes honestly)

---

## 0. Mission (one line)

> Each functional group lands on the **side of the IC the datasheet figure
> puts it on**: side-of-IC agreement **BQ25622 56 % → ≥85 %, TPS61235 43 % →
> ≥85 %, TPS25810 stays ≥90 %**, with every existing gate (proximity, hot-loop
> L, DRC soft+hard, compactness) held.

Why this matters beyond looks: the TPS25810 — the one board whose placement
already matches its figure at 90 % — is also the only board that routes to a
genuine 0 unconnected / 0 errors. Placement fidelity and router success
travel together.

## 1. The measured gap (evidence)

`kicad_mcp/scratch/exp_d_side_map_20260609.py` scores the octant of each
companion centre about the IC against a golden side map (adjacent octant =
half credit, k·90° sweep):

| part | agreement | worst offenders |
|---|---|---|
| BQ25622 | 56 % | L1 lands S (datasheet E); SYS caps SE vs E |
| TPS61235 | 43 % | output bank N vs E; L1 S vs N |
| TPS25810 | 90 % | R2 NW vs N (half credit) only |

The k·90° sweep shows k=0 best on all three — this is NOT an IC-rotation
error; it is the edge-ring/lane packer letting groups **slide around courtyard
corners** off their pin's natural edge (and lanes choosing edges by geometry
only).

**Golden side maps already exist, two independent sources that agree:**
hand-read maps inside `exp_d_side_map_20260609.py` (`GOLDEN_BQ`, `GOLDEN_T6`,
plus the TPS25810 map in the experiments doc §EXP-D), and the VLM V1
extractions in `design/vlm_evaluator_protocols_2026-06-09.json` (protocol
"V1"; near-perfect run-to-run agreement, validated against the hand-read).
Sides are per functional role (e.g. BQ: PMID caps N, VBUS NW, REGN W,
SYS caps + inductor E, BAT S, boot cap backside-under).

## 2. The work, sequenced (ratchet at every step)

### B0 — promote the metric into the grader (lock the baseline first)
Move the side-map scorer from scratch into `recipes/grader.py` (e.g.
`grade_side_fidelity(pcb, bound, circ) -> SideFidelity` with per-companion
`(want, got, credit)` detail). Source of truth for "want": a new per-companion
recipe field (B1) — until B1 lands, drive it from a dict parameter so B0 is
test-only. Add a **ratchet test** per part pinning today's floors (56/43/90)
so any later packer change that regresses fails loudly. NO packer changes in
B0.

### B1 — `side_hint` through the schema
`Companion` (recipe schema) gains optional `side_hint: "N|NE|E|SE|S|SW|W|NW"`.
Thread: recipe JSON → binder → compiler → `_RelAnchor` (same path
`relative_order` took in session 8 — grep `relative_order` in
`recipes/compiler.py` + `authoring/pcb/board_placer.py` for the exact seams).
Fill the hints in `bq25622.json`, `bq25622_golden.json`(+`_islands`),
`tps61235.json`, `tps25810.json` from the golden maps. **Bind-time
validation:** a hint that contradicts the pin's own edge geometry (the pin
escape normal points 180° away) is a recipe error — pins live on fixed
package edges; the hint chooses *among reachable* edges/corners, it cannot
teleport a pin. Default-off byte-identical: no hint ⇒ no behaviour change.

### B2 — the packer honours the hint (the risky step)
In `board_placer._apply_relative_anchors` (the session-8 two-pass edge-ring
packer): pass 1 currently groups companions by **nearest** IC edge; with a
hint, group by the **hinted** edge instead, and the pass-2 1-D row pack must
**not slide a hinted group past the edge's corners** (clamp the tangential
push-apart at the courtyard corner minus the companion's half-extent; if the
row genuinely cannot fit, overflow the *unhinted* members first, and report —
never silently relocate a hinted one). Watch the known couplings:
- the **golden-zones inductor** (BQ L1 anchors to the SYS pin; its hint is E
  — same as SYS — so it joins the SYS edge row; that row then holds 2 caps +
  an inductor and is the most likely overflow case);
- `backside_opposite` C8 (no side hint; it is "under");
- the **stub corridors**: every IC pad now carries an escape stub
  (`generate_pin_escape_stubs`); the cap's face pad should sit ON its pin's
  escape line (already the T1a behaviour) — don't let the corner clamp push a
  cap off its own stub line if avoidable (tie-break: stub-line alignment
  beats row centring).

### B3 — measure + render + eyeball
Re-run the side metric (expect ≥85/≥85/≥90), `grade_recipe_compliance`
(proximity must not regress), hot-loop L, board outline (< 28 mm guard), DRC
soft AND hard. Render all three boards 600 dpi crop into
`renders/phase17/session11-side-fidelity-<YYYYMMDD>/` and **look at them
against `design/datasheet_layout_snips_2026-06-08/`** (CLAUDE.md step 3 — the
sch_gd lesson is that metric-green ≠ figure-like; the eyeball is the final
gate).

### B4 — full gates + the honest capstone
`pytest tests/test_bq25622_genuine.py tests/test_strategic_copper_generalizes.py
tests/test_sw_inner_layer.py tests/test_tps25810_genuine.py
tests/test_switcher_keepout.py tests/test_board_autoroute.py -q` (today's
state: 94 green). Then the routed capstone with the HONEST assertions
(top-level `unconnected_items` — see the skill): TPS25810 must stay 0/0;
BQ's floor today is 7-11 (upstream FR refusal, jar 1.9.0 = 7) — assert
no-regression, not zero, and note any improvement (better placement may
genuinely shrink the refusal set).

### B5 (optional, if B2 lands cleanly) — orientation/row tidiness
Snap hinted-row companions to shared 0/90 orientation + aligned face-pad
line (the figure's clean rows). Cosmetic; only behind the same ratchets.

## 3. Key files

| what | where |
|---|---|
| edge-ring packer + lanes + pin-local anchors | `kicad_mcp/authoring/pcb/board_placer.py` (`_apply_relative_anchors`, `_escape_normal`, `_pin_local_target`, `_RelAnchor`) |
| recipe schema + binder + compiler | `kicad_mcp/authoring/recipes/{schema,binder,compiler}.py` (thread like `relative_order`) |
| recipes to fill hints | `kicad_mcp/authoring/recipes/library/{bq25622,bq25622_golden,bq25622_golden_islands,tps61235,tps25810}.json` |
| metric to promote | `kicad_mcp/scratch/exp_d_side_map_20260609.py` → `recipes/grader.py` |
| golden maps | that script + `design/vlm_evaluator_protocols_2026-06-09.json` (V1) |
| route verification | `.claude/skills/freerouting/SKILL.md` |

## 4. Environment

`FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java`,
`KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11`; alternate jars at
`~/.local/opt/freerouting/freerouting-{1.9.0,2.1.0}.jar` (1.9.0 routes this
board class best — 7 vs 11 unconnected). `/usr/bin/java` is broken in this
shell (snap libpthread conflict) — always set `FREEROUTING_JAVA`.

## 5. Risks / honest boundaries

- **Cascade risk is the headline risk.** Change pass-1 grouping and pass-2
  clamping ONLY behind the presence of a hint; the no-hint path must stay
  byte-identical (diff the emitted boards to prove it).
- A hinted edge can be **full** (BQ east row: 2 SYS caps + L1). The overflow
  policy (unhinted first, then report) must be deterministic and tested.
- TPS61235's output bank wants E but the VOUT pins sit where they sit —
  validate hints against pin geometry at bind time and downgrade impossible
  hints to warnings rather than fighting the package.
- Don't chase 100 %: corner pads legitimately read NE/SE; adjacent-octant
  half-credit exists for exactly that. ≥85 % with clean renders is the bar.
- The 0805/1206-on-1mm-budget distance floors are a BOM/spec bound, not this
  session's problem — proximity gates assert no-regression, not new records.
