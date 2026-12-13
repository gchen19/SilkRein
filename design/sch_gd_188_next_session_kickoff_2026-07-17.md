# Next-session kickoff — SR-188: oracle coverage CONFIRMED, attack the residue

Written 2026-07-16 after the SR-279 arc closed (detector `98db645d` + paper=auto
/ row-wrap PR SR-287 `9100319a`, both MERGED). Work from a fresh worktree off
`main` — the old `feat/sch-gd-heldout-corpus` branch is merged and deleted on
origin (a local-only copy lingers in worktree `agent-a55fa591f7e7e80a1`).

## 0. Oracle status: CONFIRMED WORKING — coverage is closed

The 2026-07-16 audit question was "which shipped defects can the oracle not
see?" The answer is now **none of the observed classes**:

- The one genuinely oracle-blind class (content outside the sheet — kit
  shipped 330/367 symbols off-page with a clean-looking lex, and the gap made
  off-page an ATTRACTOR since overlap detectors reward pushing clutter apart)
  is priced: `part_outside_sheet` LETHAL / `label_outside_sheet` /
  `wire_outside_sheet` HARD, area = ink lost off-page.
- Known-answer proof, all three overflow boards, before → after the SR-287
  layout fixes (diag lens, off-sheet detector ON):
  | board | paper | diag lex | off-sheet | ERC/netlist |
  |---|---|---|---|---|
  | interf_u | A4→A2 | [13,109,120,163]→[4,13,117,167] | 101→0 | 0 / exact |
  | tigard | A4→A1 | [52,317,71,242]→[4,26,80,255] | 332→0 | 0 / exact |
  | kit | A4→A0 | [158,1074,382,489]→[29,94,408,465] | 1123→0 | **1→0** / exact |
- Every other user-observed class (labels-in-bodies, glyph stacking, pin-stub
  rakes, crossings, LoPT) was already detected — those ship for LEVER
  reasons, not oracle reasons (the 07-16 sort in the session notes).

**Enrollment map (know this before touching scoring):** `diagnose()` = ON
(eyeball-truth superset; also inherited by glue's diagnose-based guard passes,
so accept/revert decisions already resist off-page pushes). `score_pool` =
opt-in `sheet_rect` param, default None. `score_schematic` = opt-in flag. The
production SELECTION lex does NOT consult off-sheet (deliberate — enrolling it
into selection/floors is a lever-flip decision needing the full 33-fixture
floor sweep per [[validate_levers_over_full_floor_set]]). Corpus tripwire:
`test_committed_corpus_goldens_fit_their_page` (all canons fit ⇒ floor 0).

## 1. FIRST: re-baseline the scorecard (30 min, mostly mechanical)

`tests/datasets/held_out/SCORECARD.md` on main still shows the PRE-SR-287 rows
(A4 ribbons, kit ERC 1). Re-run `scratchpad/heldout_sweep.sh` (or per-board
`scripts/pcb_to_spec.py validate`) for the 6 boards on main, regenerate the
table (now includes paper column-worthy data + off-sheet counts = 0
everywhere), commit. Quick boards are seconds-to-minutes; interf_u ~8 min,
tigard ~15-25 min, kit ~70 min contended — background the long two.

## 2. Ranked lanes (mass-ordered, all oracle-visible)

**A. Power-glyph geometry family — the top residue, one lane.** SR-280
(`inter_net_power_symbol_overlap`, 22 lethals across 3 boards pre-SR-287) +
`wire_through_own_power_body` (kit 31→**50** post-SR-287 — formerly-off-page
mass now collides honestly; SR-200/SR-247 mechanism). These are one geometry
family: glyph placement downstream of label footprints. Delivery vehicle =
the SR-102 rescue-ladder shape (post-selection, SHIPPED frame, revert-on-
regression). **Check `kicad_mcp/scratchpad/lever_patches_2026-07-16/`
first** — a salvaged `power-glyph-avoid-pierce.patch` exists from the
worktree cleanup (plus derake-uncross, divider-stack). Gate: held-out
glyph-stacking ×5/×5/×12 → 0, no lex regression, full 33-floor sweep.

**B. SR-245/SR-247 — S0 outward-justify enrollment blockers.** Now live-measured
on held-out (wire_over_pin_stub interf_u ×2 / kit ×5). SR-245 = make the EXP-4
slide guard score `detect_wire_over_pin_stub=True` under the lever; SR-247 =
the 3-switcher wire_through_own_power_body rise (same family as lane A —
consider merging the fixes). Unblocks the SR-192 S0 default-ON flip.

**C. LoPT residue ≈ 400 corpus-wide** (interf_u 98, kit 227 post-SR-287) — the
SR-192 dense-pin-field remainder after main's label stack halved it. Research-
first: where do the surviving 98 on interf_u live? (Its 62-pin/351-pinfunction
parts — probably unique-net pin columns where outward-justify has no lane.)

**D. SR-277 construction guarantee.** The dangling-/VDDPLL INSTANCE vanished
with SR-287's reflow (kit ERC now 0) but the mechanism is unfixed: label
conversion can still strand a label a later mover shifts. Cheap shape: the
terminal gate already models emitted connectivity — add the dual check
("every label anchors to a wire endpoint/segment or pin tip") as an emit-time
assert/repair. No longer held-out-reproducible, so gate with a synthetic toy.

**E. sonde_u 74LS125 funnel** (8 of its 9 lethals = ONE pin-field crossing
pile). Toy = quad buffer with 8 fan-in nets; diagnose WHY the router funnels
before proposing a lever.

**F. SR-217 refine-guard default-ON** — byte-proof over the full 33-fixture
floor set + selection-path cost decision (final-emit-only likely).

**G. Wrap polish (small):** row heights are unbalanced (tall+short rows waste
paper — kit picked A0 where height-balanced rows might fit A1). A
placer-aware second pass (sort blocks by height before wrapping, or balance
rows) is cheap now that the oracle prices every off-sheet mm. Also consider
enrolling off-sheet into the selection lex (floor-sweep gated).

## 3. Box + hygiene

- Gate train: `PYTEST=$PWD/.venv/bin/pytest scripts/sch_gd_gate_train.sh fast`
  (tier is POSITIONAL; bare `pytest` on PATH is dep-less). Flock queues
  box-wide but has NOT stopped two trains from interleaving (SR-267 comment
  2026-07-14) — `pgrep -af sch_gd_gate_train` before launching, and expect
  the shared `~/.local/share/kicad_mcp/symbols/` SymbolNotFound race if
  another session's train regenerates vendor symbols mid-run (12 false reds,
  all pass serially; evidence on SR-267).
- Renders: `category_render_dir("schematic", label)` — latest evidence sits
  in `renders/schematic/2026-07-16/279-paper-rowwrap/` (post-SR-287 3 boards)
  and `renders/schematic/2026-07-14/188-postmerge-heldout/` (all 6, pre-SR-287).
- Held-out fixtures NEVER tune a lever or record a golden (README rule).
- gh gotchas: retarget PRs BEFORE deleting their base branch (deletion
  auto-closes them — SR-283); `gh pr merge --delete-branch` fails locally when
  `main` is checked out in another worktree — remote merge still lands.
