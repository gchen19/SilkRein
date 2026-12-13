# sch_gd aesthetics on real designs — evaluation + label/text overlap arc (2026-08-17)

Tracking issue **SR-1006**. Children: **SR-984** (scorer), **SR-985** rung 2 (fixer),
**SR-986** (instrument), **SR-550** (power-pin bus). Grew out of the 2026-08-15
review of the `kicad_demos` regeneration renders.

⚠ **Anchored at `main@6004ac7a`.** Re-anchor before quoting any measurement —
this tree moves fast (the anchor is 11 sch_gd-relevant merges past where the
review's numbers were first cut, and two of those merges changed the review's
own numbers mid-flight).

⚠ **sch_gd is now the DEFAULT engine** (`engine="auto"`, SR-710 → PR SR-987,
merged 08-15). Everything in this arc is therefore default-path quality, not
preview polish. SR-707 (PR SR-995) additionally made sch_gd **refuse lethal
families by default** — the strictness floor this arc's detector work feeds.

## Why this arc exists

The corpus fixtures are synthetic. Regenerating REAL designs
(`kicad_demos/ecc83`, `pic_programmer`) from their netlists through
`build_project` exposed, in one week: legacy multi-unit net bonding (SR-968,
now CLOSED), the root-page-only render truncation (SR-972, merged), and the
finding that anchors this arc — **a schematic can score lex (0,0) while being
visibly unreadable**. The ecc83 valve's heater unit shipped THREE mutually
overlapping vertical net labels on the body outline; the scorer emitted zero
lethal, zero hard.

The instrument that caught all of it: netlist-extraction → spec →
`build_project` → **net-PARTITION equivalence** (never name-string compares) +
`diagnose()` lex + annotated render (`annotate-defects` skill). Harness:
attached as a comment on SR-984's sibling SR-968 (`regen.py`); SR-986 is the issue
to make it a nightly lane with per-demo/per-engine ratchet baselines.
`kicad-cli sch export netlist --format kicadxml`; stage project libs as
`<nickname>.kicad_sym` / `<nickname>.pretty`; skip padless mounting holes
(match `MountingHole*` on the footprint NAME, not the whole id — a KiCad DSUB
footprint contains "MountingHoles").

## The measured gap, in one table

ecc83 through sch_gd, at the time of review (all three compounding):

| what the eyeball sees | what the scorer says | why |
|---|---|---|
| 3 net labels pairwise eclipsing each other | **nothing** — no violation of any tier | there is NO `label_over_label` kind in the boundary scorer (checked the full kind inventory). Placement passes avoid it while placing (`port_label` footprint tracking, `wire_label` slide clearing `{"ann","power","label","title"}`), but nothing measures the SHIPPED artifact |
| the same labels sitting ON the valve body | cosmetic `structural_pin_label` | the demotion is UNCONDITIONAL for symbols whose pins sit inside the body outline — right for a lone label, wrong when it also collides with other text |
| a label fully eclipsing a pin name (7.76 mm²) | soft, same as a 0.4 mm² graze | text-collision tiers are area-blind |

Consequence discovered while implementing SR-985: **the fixer machinery
correctly declines to fix what the scorer does not price.** The heater-label
slides were rejected by the score gate because horizontalizing them below the
tube scores WORSE (soft rises) than leaving them stacked (cosmetic). The
scorer's pricing is the keystone: SR-984 first, everything else follows.

## What landed under this arc (do not redo)

* **PR SR-992** (merged 08-15, `adeff4dc`) — SR-985 rung 1. The real mechanism was
  not "missing fixer": the EXP-4 slide guard was **all-or-nothing**; ecc83's
  nine slides were reverted because ONE anchor landed on a foreign wire.
  Landed: `_greedy_keep_slides` per-label salvage (keep-on-equal, cap 12,
  strict non-regression by construction), plus stub AND anchor clearance vs
  foreign wires (an anchor on a foreign wire is an electrical bond — the
  sonde_u/SR-196 class). Corpus effect: 10 emit goldens re-recorded, 9 improved
  outright, **lmr33630 cleared a lethal** on its recorded combo; ecc83 ships
  [0,0,9,14] vs [0,0,9,16], netlist 9/9.
* **PR SR-972 fix** (merged 08-15, `6a6d15ba`) — `render_schematic` returns every
  page (`pages`/`page_count`); the eyeball gate was blind on all multi-sheet
  designs before this. **Inspect every entry in `pages`.**
* **SR-968 CLOSED** — legacy multi-unit bonding. At tip, sch_gd handles the
  ECC83's units end-to-end (9/9 partitions); the legacy writer's failure is
  moot on the default path.
* Adjacent merges that reshaped this ground on 08-15/16: SR-707/PR SR-995
  (per-engine strictness — sch_gd refuses lethal families by default),
  SR-951/PR SR-1003 (TRUE body-overlap repair after every placement pass),
  SR-897/PR SR-1005 (orient rescue re-landed **censused** — "the accept gate could
  not see its own collateral", the same lesson as the slide guard).

## Lanes, in order

**Lane 1 — SR-984, the scorer (keystone; hi-pri; prior claim EXPIRED with an
empty branch — check `claim.py status`, then claim).**
Three coupled changes in `kicad_mcp/authoring/sch/boundary_score.py` +
`sch_gd/verification/legibility_floor.py`:
1. New kind `label_over_label` (text-bbox ∩ text-bbox between net/port
   labels). Tier HARD; promote to LETHAL when different-net and ≥60 % of
   either text obscured (misreading a net name is correctness-adjacent).
   Enroll in `LEGIBILITY_KINDS` + `KIND_TIER` + `RESCUE_KINDS`.
2. Make the `structural_pin_label` demotion conditional: keep it only when
   the label is otherwise clear of other text/labels.
3. Fraction-scaled promotion for `*_over_*text` kinds (≥50 % of either bbox
   obscured ⇒ one tier up). Overlap areas are already computed at detection.
Expect corpus fallout: new HARDs will surface on fixtures that today hide
stacks in cosmetic. Run the floor sweep BEFORE flipping tiers on; land
counts-visible first if the floor ratchet would trip (the SR-543
strict_net_merge precedent: surface first, refuse later).

**Lane 2 — SR-985 rung 2, the fixer.** Once SR-984 prices the stack: enroll
`label_over_label` as an obstacle class in the SR-656/SR-992 ship-frame repair,
and add interior-pin at-creation placement (pin anchor inside the body bbox ⇒
label at the stub tip / past the body bbox, leader if needed) as a
**per-lever opt-in through the registry** — the universal-final-frame lens is
measured-harmful (SR-217 measurement).

**Lane 3 — SR-986, the instrument.** Promote the regen harness to a nightly
lane. Commit the extracted spec.json snapshots as fixtures (small) so the
netlist side runs on every runner; the render side skips cleanly where
`kicad_demos/` (340 MB, local-only) is absent. Ratchet
`{engine, partitions_matched, lex}` per demo — catch regression, and publish
the sch_gd-vs-legacy gap. Add a third demo once stickhub's empty-lib symbols
and logo footprints have a policy.

**Lane 4 — SR-550.** 18 GND glyphs on a 52-pin module dominate its sheet; a
shared bus/stub pose. Independent of Lanes 1–2; pairs naturally with SR-396
(quad-carrier pose) if that lane wakes.

## Traps (each one cost this arc real time)

* **A lever change lands INTO the train, never ahead** — and the train is
  per-box flocked. The WSL2 lane (`gate-train-windows` skill) is the escape
  when the local flock is held; say where a train ran when reporting it.
* **The train never runs `test_selection_golden_slow` (SR-941).** PR SR-992's
  salvage silently moved TWO fixtures' selection picks (max38641, tps56a37).
  For every fixture whose emit golden you touch, run the selection golden
  explicitly under `-m ""`, and re-record combo + canon **TOGETHER**
  (`SCH_GD_UPDATE_GOLDENS=1` through `check_selection_golden` — the SR-930
  pairing). Registry combo locks too: they are slow-marked, so a bare pytest
  invocation silently deselects them — "2 passed, 2 deselected" means the
  gate never ran.
* **"Obviously right" geometry can be measured-harmful.** The axis-aligned
  stub snap (Manhattan, checkable stubs — fixing a real clearance blindness:
  `_segment_crosses_bbox` conservatively rejects diagonals) regressed
  tps546c23's corpus floor (0,0)→(0,1) and was backed out with the blind spot
  documented in `wire_label.py`. The honest-stub variant needs the lever
  process with a per-design gate. Corollary: the diagonal-stub clearance
  blindness for off-grid pins is STILL THERE, on record, load-bearing.
* **Two frames, still.** The slide guard scores a mid-pipeline frame
  (`destack_annotations=False`); the floor gates the SHIP frame. The salvage
  inherits the mismatch — it held on this corpus, but any accept-gate work
  here should re-read `feedback_sch_gd_two_emit_frames` first.
* **Attribute before believing a red.** Of the first train's 12 reds, exactly
  ONE was a real regression; 11 were reviewable golden shifts. The
  base-commit re-run (seconds) is the cheapest discriminator.
* **Check `claim.py status` before picking up ANY child issue** — SR-984 was
  claimed-alive when this arc opened and is claim-expired now; two agents on
  one issue is how duplicate branches happen.
* GitHub's GraphQL API was flaky while this doc was cut (multiple 503s);
  `gh api` REST endpoints kept working — worth remembering mid-outage.

## Definition of done for the arc

The ecc83 and pic_programmer regens ship with: netlist partitions exact,
lex (0,0,·,·), **and an annotated render a reviewer calls readable without a
defect hunt** — the three-label heater stack gone because the scorer priced
it, the fixer moved it, and the nightly canary would catch its return.
