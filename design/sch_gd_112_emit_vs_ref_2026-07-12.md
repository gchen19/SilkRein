# SR-112 emit-vs-ref measurement after the SR-107 label-quality trio — 2026-07-12

MEASUREMENT ONLY (no product changes). Quantifies aesthetics movement of the
emitted corpus against the hand-authored `good_placement.kicad_sch` references
now that the SR-107 trio (fix 1 R3 keep-vertical guard `1e0a0c7f`, fix 1b
pin-text-aware guard cost `ba441582`, fix 2 thresholded own-body slide
`fc8062cf`, fix 3 annotation-aware glyph placement `a1b5e25a`, cm lever
`6fc1f29a`) landed on `fix/107-label-quality-trio` @ `80895d34` (PR SR-230).

## Method

- Script: `kicad_mcp/scripts/measure_112_emit_vs_ref.py` (committed with this
  report; `--mode emit|ref|compare`). Extends the MOTIF_SPRINT_LOG 2026-07-01
  `aesthetics-compactness` emit-vs-ref method from raw-geometry deltas to the
  FULL diagnose.
- Scoring: `corpus_render.diagnose` — production boundary scorer with EVERY
  opt-in eyeball-truth detector ON (`detect_overlay_short`,
  `detect_annotation_stack`, `detect_pin_text_pile`, `detect_glyph_pierce`,
  `faithful_pin_text`), identical config for all three columns.
- EMIT = golden-harness fast path (`golden.emit_fixed` under the RECORDED
  combo; combo `{}` for the 17 vendor boards that have no combo golden),
  `PYTHONHASHSEED=0`. AFTER = HEAD `80895d34`; BEFORE = the 3 trio product
  files (`glue.py`, `layer1_geometry/wire_label.py`, `registry.py`) checked
  out at `1e0a0c7f~1`, everything else at HEAD, separate interpreter (no
  emit-cache bleed).
- REF = the fixture's `good_placement.kicad_sch` scored directly.
- Fixture set: all 43 corpus dirs holding BOTH `good_placement.kicad_sch` and
  `spec.json` — the 26 motif fixtures (recorded goldens; these are the SR-112
  hand-tuned refs) + 17 vendor boards (`ams1117`, `bq25622`, `lm2662`,
  `lmr33630`, `lt3045`, `lt8640`, `lt8640s`, `ltm4644`, `tlv70033`,
  `tps25810`, `tps546c25`, `tps56a37`, `tps59124`, `tps61088`, `tps61235`,
  `tps65263`, `tps7h4012`), whose refs are datasheet transcriptions, not
  hand-tuned aesthetic targets.
- `tps56a37` REF = ERR: the ref file itself has an unbalanced paren
  (`ExpectNothing: too many closing brackets`) — pre-existing data issue in
  the hand ref, emit columns unaffected.

SR-107 defect classes tracked (kind, any tier): **lib** = `label_inside_body`
(R3-manufactured + own-body over-graze), **loa** = `label_over_annotation`
(glyph/label-on-annotation), **lopt** = `label_over_pin_text`.

## Headline

1. **The 26 motif fixtures are AT the ref bar on all three SR-107 classes:
   emit = 0 / 0 / 0 across every fixture** (the refs themselves carry 2 stray
   `label_over_annotation`: diff_pair_mirror, window_comparator — emit is
   strictly ≤ ref everywhere on these classes). Crucially they were ALSO 0
   before the trio: the trio's proof fixtures (`bjt_current_mirror`,
   `instrumentation_amp`, `back_to_back_fet`, …) have **no good_placement
   refs**, so their movement is recorded in the trio commits
   (bjt ON lex `(0,2,4,4)→(0,2,4,3)`, etc.), not in this table.
2. **Movement on the 43-ref set = 10 fixtures, 9 improved / 1 mixed**, and it
   lands mostly in the classes the R3 guard trades against: totals
   `label_inside_body` 32→31 (the one HARD mover: lt8640 `VOUT` over a
   neighbour cap body, cleared by keeping the vertical),
   `structural_pin_label` −4, `sub_threshold_graze` −13 net,
   `inter_net_label_overlap` −2, `same_net_label_overlap` −1,
   `label_over_pin_text` 81→80, `label_over_annotation` 5→5.
   The one mixed mover is lt3045: +3 `sub_threshold_graze` cosmetics bought
   −1 `structural_pin_label` (kept verticals graze sub-threshold instead of
   overlapping — an accepted trade, all cosmetic-tier).
3. **The emit now BEATS the 16 scoreable vendor refs on the SR-107 classes**
   (vendor refs: 117 lib / 70 loa vs emit 31 / 5) — those refs are raw
   datasheet transcriptions and are only geometry references, not defect
   floors. The one class where emit is worse, `label_over_pin_text` 80 vs 21,
   is 71/80 ltm4644 alone (dense 4-channel module → SR-192 territory).

## BEFORE-trio vs AFTER-trio vs REF (full diagnose lex `(lethal,hard,soft,cosmetic)`; classes as `B→A (ref)`)

| fixture | BEFORE lex | AFTER lex | REF lex | lib B→A (ref) | loa B→A (ref) | lopt B→A (ref) |
|---|---|---|---|---|---|---|
| ams1117 | (1,1,0,6) | (1,1,0,6) | (0,1,0,4) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| bias_string | (0,0,0,2) | (0,0,0,2) | (0,0,0,2) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| bq25622 | (1,1,3,6) | (1,1,3,6) | (0,1,0,4) | 0→0 (0) | 0→0 (0) | 2→2 (0) |
| common_source_amp | (0,0,0,1) | (0,0,0,1) | (0,0,0,1) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| crystal_load_caps | (0,1,0,1) | (0,1,0,1) | (0,0,0,0) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| crystal_rotated | (0,0,0,7) | (0,0,0,7) | (0,1,0,0) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| current_source | (0,0,0,4) | (0,0,0,4) | (0,0,0,4) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| diff_pair_mirror | (0,1,1,6) | (0,1,1,6) | (0,1,1,2) | 0→0 (0) | 0→0 (1) | 0→0 (0) |
| ferrite_bead_pi | (0,0,0,6) | (0,0,0,6) | (0,0,0,2) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| hysteresis_comparator | (0,0,0,4) | (0,0,0,4) | (0,0,2,4) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| level_shifter | (0,0,0,1) | (0,0,0,1) | (0,0,0,0) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| lm2662 | (2,1,0,3) | (2,1,0,3) | (0,2,0,6) | 0→0 (0) | 0→0 (1) | 0→0 (0) |
| lmr33630 | (4,4,1,15) | (4,4,1,15) | (0,9,2,20) | 0→0 (5) | 1→1 (3) | 0→0 (0) |
| **lt3045** | (2,2,2,20) | (2,2,2,22) | (4,17,0,19) | 0→0 (7) | 0→0 (5) | 0→0 (0) |
| **lt8640** | (1,3,3,19) | (1,2,3,18) | (10,24,2,38) | 2→1 (8) | 0→0 (6) | 0→0 (0) |
| lt8640s | (0,1,3,11) | (0,1,3,11) | (5,20,5,35) | 0→0 (10) | 0→0 (6) | 0→0 (0) |
| **ltm4644** | (0,142,155,72) | (0,142,153,66) | (41,53,49,76) | 30→30 (1) | 0→0 (5) | 72→71 (19) |
| mosfet_high_side_switch | (0,0,0,5) | (0,0,0,5) | (0,0,0,3) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| **mosfet_low_side_switch** | (0,0,1,3) | (0,0,1,0) | (0,0,0,0) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| opamp_buffer | (0,0,1,4) | (0,0,1,4) | (0,0,2,4) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| opamp_difference | (0,0,1,7) | (0,0,1,7) | (0,1,0,6) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| opamp_integrator | (0,0,0,7) | (0,0,0,7) | (0,0,0,6) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| opamp_inverting | (0,0,0,8) | (0,0,0,8) | (0,0,0,3) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| opamp_noninverting | (0,0,1,5) | (0,0,1,5) | (0,1,0,1) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| opamp_sallen_key | (0,0,1,6) | (0,0,1,6) | (0,0,1,1) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| opamp_summing | (0,0,0,12) | (0,0,0,12) | (1,1,0,8) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| por_rc | (0,0,0,3) | (0,0,0,3) | (0,0,0,2) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| push_pull_output | (0,0,0,1) | (0,0,0,1) | (0,0,0,0) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| rc_highpass | (0,0,0,1) | (0,0,0,1) | (0,0,0,1) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| **rc_lowpass** | (0,0,0,3) | (0,0,0,2) | (0,0,0,3) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| **rc_snubber** | (0,0,0,4) | (0,0,0,2) | (0,0,0,2) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| source_follower | (0,0,0,3) | (0,0,0,3) | (0,0,0,2) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| tl431_shunt_ref | (0,0,0,4) | (0,0,0,4) | (0,0,0,0) | 0→0 (0) | 0→0 (0) | 0→0 (0) |
| tlv70033 | (0,1,0,3) | (0,1,0,3) | (4,3,0,8) | 0→0 (1) | 0→0 (0) | 0→0 (0) |
| tps25810 | (0,1,3,3) | (0,1,3,3) | (0,2,5,7) | 0→0 (0) | 0→0 (0) | 2→2 (2) |
| **tps546c25** | (8,9,9,37) | (8,9,8,34) | (9,41,11,67) | 0→0 (14) | 0→0 (11) | 0→0 (0) |
| **tps56a37** | (6,2,5,18) | (6,2,5,16) | ERR | 0→0 (?) | 0→0 (?) | 3→3 (?) |
| **tps59124** | (6,4,8,57) | (6,4,8,56) | (40,40,13,73) | 0→0 (20) | 2→2 (12) | 0→0 (0) |
| tps61088 | (0,6,3,17) | (0,6,3,17) | (12,28,2,33) | 0→0 (11) | 1→1 (5) | 0→0 (0) |
| tps61235 | (1,0,3,11) | (1,0,3,11) | (0,3,2,7) | 0→0 (0) | 0→0 (1) | 2→2 (0) |
| **tps65263** | (11,6,6,25) | (11,6,6,24) | (24,46,21,85) | 0→0 (22) | 1→1 (10) | 0→0 (0) |
| tps7h4012 | (2,2,4,25) | (2,2,4,25) | (2,32,4,54) | 0→0 (18) | 0→0 (3) | 0→0 (0) |
| window_comparator | (0,0,0,5) | (0,0,0,5) | (0,1,0,4) | 0→0 (0) | 0→0 (1) | 0→0 (0) |

**TOTALS** — lib: BEFORE 32 / AFTER 31 / REF 117 · loa: 5 / 5 / 70 ·
lopt: 81 / 80 / 21 (bold rows = movers).

### Kind-level deltas of the 10 movers

| fixture | delta (BEFORE → AFTER) |
|---|---|
| lt3045 | structural_pin_label 2→1, sub_threshold_graze 17→20 (**mixed**) |
| lt8640 | **hard:label_inside_body 2→1**, same_net_label_overlap 1→0 |
| ltm4644 | label_over_pin_text 72→71, inter_net_label_overlap 7→6, sub_threshold_graze 30→24 |
| mosfet_low_side_switch | structural_pin_label 1→0, sub_threshold_graze 2→0 |
| rc_lowpass | structural_pin_label 1→0 |
| rc_snubber | structural_pin_label 1→0, sub_threshold_graze 3→2 |
| tps546c25 | inter_net_label_overlap 1→0, sub_threshold_graze 23→20 |
| tps56a37 | sub_threshold_graze 13→11 |
| tps59124 | sub_threshold_graze 36→35 |
| tps65263 | sub_threshold_graze 13→12 |

## Residual SR-112 backlog — emit > 0 where the motif refs sit at 0

Every remaining SR-107-class defect lives on the vendor boards (motif-26 = 0/0/0).
One-line mechanism each:

1. **Same-name at-pin `label_over_pin_text`** (bq25622 2, tps25810 2,
   tps56a37 3, tps61235 2 — e.g. `label 'SW' overlaps pin_text 'SW'`,
   2.27–2.93 mm²): the at-pin net-label anchor ledger
   (`_slide_labels_off_annotations` clear-kinds / port-label anchoring) has
   NO pin-name-text obstacle — fix 1b added pin text only to the R3
   keep-vertical GUARD, not to label placement. (Half of these are the
   label duplicating its own pin's name — also a candidate for a
   structural-demotion in the detector rather than a geometry move.)
2. **Wire through the `subsystem_0` caption** (`label_over_annotation` HARD on
   lmr33630, tps59124: `wire_segment overlaps annotation 'subsystem_0'`): the
   subsystem caption is placed by the serializer with no wire-avoidance, and
   the router never sees the caption as an obstacle.
3. **Net label over a Reference/Value annotation** (tps59124 `LL1` over
   `[Value] 1uH`, tps61088 `VOUT` over `[Reference] C3`): the serializer's
   annotation re-placement doesn't treat slid/at-pin net labels as obstacles;
   fix 3's annotation-obstacle set is scoped to
   `joint_power_annotation or cm_moved` builds only.
4. **Power glyph over a Value annotation** (tps65263 `GND` over
   `[Value] 10uF`, 3.32 mm²): same scoping gap as (3) — glyph placement gets
   annotation obstacles only under the cm lever / joint_power_annotation.
5. **Label over a FOREIGN passive body** (lt8640's remaining
   `VOUT over Device:C`, 0.77 mm²): the slide axis is pin-outward only and the
   R3 guard only keeps a vertical that's strictly better — when both
   rotations AND the outward anchors all clip the neighbour cap, nothing can
   clear it; needs a lateral slide or neighbour-aware anchor.
6. **ltm4644 bulk (30 `label_inside_body` HARD + 71 `label_over_pin_text`)**:
   4-channel µModule with 60+ pins — per-pin at-tip labels are laid into the
   body/pin-text field; label nudging can't fix a symbol whose pin columns
   leave no outside room. This is the SR-192 dense-IC labels mechanism
   (port columns / grouped labels), not a SR-107-style geometry tweak.

## Render eyeball (3 biggest movers; PNGs under `kicad_mcp/renders/schematic/2026-07-12/issue112-emit-vs-ref/`)

- **mosfet_low_side_switch** (`.before/.after/.ref.png`): BEFORE draws
  `GATE_DRV` horizontal straight through the Rg body; AFTER keeps it vertical
  alongside Rg — legibly clear. The hand ref solves it differently (longer
  gate wire, horizontal label left of Rg): a wire-extension option the label
  placer doesn't have; the kept vertical is the honest second-best.
- **lt8640**: AFTER keeps `VOUT` vertical beside C7 where BEFORE laid it
  horizontally into the cap body (the cleared HARD), and keeps one `VIN`
  vertical at the C2/C3 pair. Rest of the sheet unchanged.
- **ltm4644**: before/after visually near-identical (−1 lopt, −6 cosmetic);
  emit still piles channel labels inside the module body vs the ref's
  outside-label + tidy cap-column layout — confirms residual (6) is a SR-192
  mechanism, out of SR-107's reach.

## Data

Raw JSONs (before/after/ref, full per-violation kinds) in the session
scratchpad (`m112/{before,after,ref}.json`); regenerate any time with the
script (BEFORE = `git checkout 1e0a0c7f~1 -- <3 product files>` around an
emit run). AFTER emits equal the recorded goldens at HEAD (fast harness path,
recorded combos).
