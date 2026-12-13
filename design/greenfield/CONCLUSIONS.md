# Greenfield constructive-schematic — conclusions log

Append-only. Newest entries at the bottom. One entry per ralph iteration.
See `sch_constructive_kickoff_2026-06-17.md` for the diagnosis, corpus,
hypothesis backlog, measurement protocol, and iteration contract.

Entry format:
```
## YYYY-MM-DD HH:MM — H<n> <hypothesis short name>
- Built: <what + path under experiments/greenfield_sch/>
- Fixture(s): <names>
- Diag (all detectors on): prototype lex=(L,H,S,C) defects=<kind xN ...>
                            hand ref lex=(L,H,S,C) defects=<kind xN ...>
- Eyeball (Read both PNGs): <concrete visual deltas vs hand ref>
- ERC (multi-sheet only): <0 errors / details>
- Conclusion: <supports / refutes / partial — one line>
- Next: <what the next iteration should pick up>
```

---

## 2026-06-17 22:13 — H0 harness up + gap-to-beat captured
- Built: `experiments/greenfield_sch/harness.py` — `measure(sch, spec, out, name)`
  diagnoses with ALL detectors on + renders; `baseline(fixture)` does gold vs
  current sch_gd side-by-side into a dated render dir.
- Emitter decision: **reuse `sch_gd/serialize.py:serialize(geometry, parts,
  catalog, **kw)`** — a clean geometry→file fn. Constructive prototypes only
  need to build the geometry IR (`Geometry`, `parts`, `catalog`), not re-derive
  the file format. Confirmed working.
- Fixture: `four_sided_chip`.
- Diag (all detectors on):
  - gold     lex=(0,0,54,1)  n=55  → pin_text_over_pin_text x44, wire_over_pin_text x10, sub_threshold_graze x1
  - sch_gd   lex=(0,4,28,7)  n=39  → **HARD wire_through_own_power_body x4**, pin_text_over_pin_text x16, wire_over_pin_text x10, sub_threshold_graze x5, + 3 misc
- Eyeball (Read both PNGs — VALIDATED the loop can see):
  - GOLD: tight, compact. U1 centered; C3/C2/C1/C4 hug the 4 sides, each cap
    flush to its VCC pin, GND triangle outboard. Reads instantly as a 4-side
    decoupled QFN. Short wires.
  - sch_gd: SPRAWLING. caps flung out on long wires; VCC/GND glyphs piled at the
    chip's L/R edges with wires piercing them (the 4 HARD pierces); R1/R2
    stranded far below. Reads as a tangle.
- Conclusion: **HARNESS WORKS + the proxy-trap is reproduced as data.** Gold has
  MORE total defects (55 vs 39) yet is far MORE legible. The 44 pin-text piles
  are the synthetic QFN symbol's own geometry (BOTH share them) — detector noise,
  not placement. ⇒ The loop's success metric is **per-kind vs the gold, focused
  on kinds the gold scores 0** (HARD wire_through_own_power_body, wire_through_body,
  body_overlap, overlay shorts) + the eyeball. NEVER total count, NEVER the lex.
- Next: H1 — build a `decouple_pin` motif that reproduces the gold's tight 4-side
  hug on four_sided_chip with **0 HARD pierces**, clean by construction.

## 2026-06-17 22:20 — H1 (attempt 1) — radial per-pin motif: math right, placement naive
- Built: `experiments/greenfield_sch/motifs.py` (decouple_pin, pullup,
  ic_power_glyphs, build_four_sided). Reuses pin_world_position / pin_outward_unit
  + serialize. Tested full build AND an isolated 4-caps-only variant.
- Fixture: four_sided_chip. Gold target (kinds gold scores 0): wire_through_own_
  power_body=0, body_overlap=0, net_merge=0, inter_net_wire_crossing=0.
- Diag (all detectors) on KINDS THAT MATTER (gold=0 on all of these):
  - full build:   lethal net_merge x2, inter_net_wire_crossing x1, power_glyph_on_body x1, wire_through_foreign_pin x1; HARD wire_through_own_power_body x16, body_overlap x2, body_over_foreign_pin x2, power_symbol_inside_body x3
  - caps-only:    lethal net_merge x2, inter_net_wire_crossing x1; HARD wire_through_own_power_body x5, power_symbol_inside_body x1
  (ignore pin_text_over_pin_text x16 — symbol-intrinsic, gold shares it)
- Eyeball (Read both PNGs): caps land jammed at the IC body edge; the per-cap VCC
  glyph stub runs SIDEWAYS along the body and crosses adjacent IC pins; nothing
  reads like the gold's airy 4-side hug.
- ROOT CAUSES (3 laws for the next attempt):
  1. **Symbol width > pin pitch.** Device:C body bbox is ~4.06mm wide; IC pin
     pitch is 2.54mm. Radially stamping an appendage at every pin ⇒ adjacent
     bodies overlap (body_overlap). MUST space appendages ≥ symbol width.
  2. **Power-tie direction matters / is the lethal source.** Stubbing the VCC tie
     in the tangent (sideways) direction near a multi-pin IC side runs the stub
     THROUGH neighbouring IC pins of other nets ⇒ net_merge + inter_net_wire_
     crossing lethals. Power ties must go straight OUTBOARD into clear space, or
     be omitted in favour of a single per-side rail.
  3. **Radial-only is too tight.** Caps need tangential offset from their exact
     pin + more outboard clearance; the gold offsets caps tangentially and uses
     short L-jog wires, it does not stamp them dead-radial.
- CONFIRMED GOOD: the rotation rule (cap pin1→pin2 axis = pin outward) reproduces
  the gold's hand rotations EXACTLY (bottom 0 / right 270 / top 180 / left 90).
  The motif's *orientation* logic is sound; only its *placement/tie* is naive.
- Conclusion: **PARTIAL / refines the thesis.** "Clean by construction" at a
  single IC already REQUIRES a per-side composition step (lane allocation +
  outboard power rail), not a per-pin stamp. Composition appears at the smallest
  scale — strong support for composition-first. A pure local motif is insufficient.
- Next: H1 attempt 2 — rebuild as a **per-side lane planner**: group appendages by
  side; order by pin tangential coord; assign tangential slots spaced ≥ symbol
  width at a common outboard distance clearing the pin column; L-jog wire pin→
  appendage; ONE VCC rail/glyph per side stubbed straight outboard (clear dir),
  GND glyph beyond each cap outboard. Target: 0 net_merge, 0 pierce, 0 body_overlap
  on four_sided_chip.

## 2026-06-17 22:29 — H1 (attempts 2+3) — T-junction fixes ties; gold uses TANGENTIAL bridge; routing unsolved
- Built (motifs.py): `decouple_pin_v2` (T-junction tie) and `decouple_bridge`
  (tangential cap bridging the IC's adjacent VCC/GND pin pair). Tested on
  four_sided_chip (caps only). Renders read; full diag each time.
- PROGRESS on the gold-is-0 kinds:
  - attempt1 radial:   net_merge x2, inter_net_wire_crossing x1, pierce x5+
  - attempt2 T-junc:   net_merge **0**, crossing **0**; residual wire_over_power_glyph x2 + pierce x2 (cap branch grazes the IC GND glyphs)
  - attempt3 bridge:   wire_through_body x4 + wire_over_power_glyph x4 + pierce x4 (structural, depth-invariant)
- Eyeball: attempt2 already reads close to the gold (caps hang off 3 sides w/ VCC
  arrows). attempt3's caps are correctly TANGENTIAL (horiz on top/bottom, vert on
  L/R) — matches gold orientation — but jammed by bad routing.
- EXTRACTED THE GOLD'S CONSTRUCTION (parsed hand_wired.kicad_sch): caps are
  oriented **TANGENTIALLY** (cap axis ∥ chip edge), placed ~10mm beyond the pin
  tips, bridging the adjacent VCC/GND pin pair; ~7 GND + several VCC power symbols
  spread around; **6 no_connects** on the floating IO pins; 2 labels (IO1/IO2);
  37 wires. My original radial-cap assumption was THE root error.
- ROOT CAUSE of attempt3's lethals (exact, from diag items+locations): a
  tangential cap's pins face SIDEWAYS (along the edge); my L-jog routes the
  connecting wire at the cap's own radial depth, so it runs straight THROUGH the
  cap body (wire_through_body 0.38mm²) and its VCC glyph (wire_over_power_glyph +
  pierce). Depth-invariant ⇒ not a clearance bug, a routing-topology bug: the wire
  must approach the cap pin from its tangential-facing tip, not from the chip side.
- Conclusion: **PARTIAL.** The T-junction rule (attempt2) is the right way to tie
  power without crossing neighbours (net_merge/crossing → 0). The canonical cap
  orientation is the tangential bridge (confirmed vs gold). BUT a correct motif
  needs a real LOCAL ROUTING solution, not constant-tuning — 2 iterations of
  guessing geometry is itself the treadmill smell.
- ⚠ STRATEGIC (for H5): "clean by construction" is viable but each motif
  encapsulates a genuine local placement+routing routine. The FAST, non-guessing
  path is to TRANSCRIBE the gold's exact relative geometry for one decoupling cap
  (its 2 pin→pin wire polylines + glyph offsets) into the parameterized motif —
  i.e. a constructive×retrieval HYBRID (templates derived from hand-refs), not
  hand-derived constants. This is a candidate architecture, not just a fix.
- Next: H1 attempt 4 — parse the gold's wires for ONE decoupling cap (e.g. right-
  side C2/VCC_R+GND_R), capture the pin→pin polylines + glyph placements RELATIVE
  to the pin frame (PinFrame: origin=pin tip, outward, tangent), and replay that
  template for all 4 caps. Target on four_sided_chip caps: 0 of {wire_through_body,
  wire_over_power_glyph, pierce, net_merge, body_overlap}. Then add the 2 pullups
  + 6 no_connects and re-measure the FULL fixture vs the gold.

## 2026-06-17 22:34 — H1 (attempt 4) — ISOLATED decoupling motif is CLEAN by construction ✅
- Built: tested `decouple_pin_v2` (radial T-junction motif) on a SINGLE cap with
  room (right side C2/VCC_R+GND_R; also top C3), everything else dropped — to
  separate motif-correctness from packing.
- Diag per-kind vs gold (gold=0 on all matter-kinds):
  - RIGHT one-cap: lex=(0,0,20,4). MATTER-kinds = **NONE** (0 wire_through_body,
    0 net_merge, 0 pierce, 0 body_overlap, 0 overlay-short). Residual = soft
    inter_net_label_overlap x3 + cosmetic same_net_power_symbol_overlap x1 (minor
    glyph/label spacing, NOT matter-kinds).
  - TOP one-cap: lex=(0,1,..) — 1 pierce (side-dependent VCC-glyph dir bug, minor).
- Eyeball (Read PNG): the right-side cap reads as a clean, gold-like decoupling —
  vertical cap to the right of the chip, VCC arrow + GND triangle, short wire, no
  pierce/crossing. Legible.
- Conclusion: **H1 SUPPORTED for the isolated motif** — a parameterized decoupling
  motif emits clean-by-construction geometry (0 matter-kinds) when it has room.
  The radial T-junction (attempt-2) construction is the winner; the tangential
  bridge (attempt-3) was a detour. Minor polish left: per-side VCC-glyph direction;
  VCC/GND glyph spacing.
- ⭐ KEY REFRAME: four_sided_chip's full-fixture lethals are NOT a motif failure —
  they are the **COMPOSITION** of 4 decoupling motifs + 2 pullups contending for a
  tight QFN perimeter (adjacent motifs' glyphs/wires collide). i.e. four_sided's
  hard part IS H2 (composition), not H1. This is strong, concrete support for
  COMPOSITION-FIRST: the unit motif is solved; the value is in arranging multiple
  motif instances without contention.
- Next: pivot to **H2 — composition**. Build a perimeter MOTIF PLACER that arranges
  the motif instances around an IC (assign each its own angular/tangential slot,
  space ≥ glyph+body width, pick per-slot outboard depth) so neighbours don't
  collide; re-measure FULL four_sided (4 caps + 2 pullups + 6 no_connects) vs gold.
  Then take it to a genuine multi-cluster fixture (dual_ldo_power_tree). Also (cheap)
  show the isolated motif clean on a 2nd fixture (regulator decoupling) to satisfy
  "H1 on ≥2 fixtures".

## 2026-06-17 22:38 — H2 — composition: separation is ALREADY solved; the lever is INTRA-cluster placement
- Method: comparative analysis of gold vs current sch_gd on TWO multi-cluster
  fixtures (dual_ldo_power_tree, bq25622_charger) — diag per-kind + Read all 4 PNGs.
- dual_ldo (diag): gold (0,0,7,3) matter=0; sch_gd (0,1,6,10) matter=1 pierce.
  Eyeball: **both already split the design into TWO subsystem BOXES** (vdd_3v3 |
  vdd_1v8). sch_gd's layer3 grouping does cluster separation FINE. sch_gd's gap is
  WITHIN a box: VDD_3V3 label piles on U1 pins, wires bend, 1 pierce.
- bq (diag): gold (0,0,11,3) matter=0; sch_gd (2,0,12,15) matter=**2 lethal overlay-
  shorts**. Eyeball: bq is a SINGLE subsystem ("charger") — no separation to do.
  GOLD = textbook: input caps grouped top-right, I2C pullups grouped w/ SCL/SDA,
  STAT LED indicator as a chain off the STAT pin, power pins grouped. sch_gd
  SCATTERS functional groups — the LED indicator is flung to the far TOP-LEFT ~80mm
  from its pin, labels pile, 2 overlay-short lethals in the crammed right edge.
- Conclusion: **H2 strong form REFUTED, reframed.** "Composition-first dissolves
  density" is FALSE as stated because inter-cluster SEPARATION is already handled by
  sch_gd's grouping. The real density/legibility gap is **INTRA-cluster functional-
  motif placement**: putting each motif (decoupling / pullup-pair / divider /
  indicator-chain) BESIDE the pins it serves, datasheet-style, instead of letting a
  force-directed solver scatter it. This is the SAME problem as four_sided's
  perimeter packing, at subsystem scale.
- ⭐ ARCHITECTURE (for H5, now evidence-backed on 3 fixtures): KEEP sch_gd's layer3
  subsystem grouping/separation (it works). REPLACE the intra-cluster force-directed
  placement + score-gated reactive routing with: (a) constructive MOTIFS (clean local
  geometry, H1) + (b) a per-IC PERIMETER PLACER that assigns each functional motif to
  the pin-side it belongs to and spreads instances so they don't contend. The
  treadmill lives entirely in the intra-cluster placement+scoring layer; that's the
  layer to replace, not the grouping.
- Next: **H3 — higher-order / multi-sheet** (genuinely unexplored; sch_gd RAISES on
  multi-sheet). Test multi_sheet_power_rail (3 sheets, shared rail): can a
  constructive composition-first build emit 3 sheets w/ a global power rail +
  per-sheet local nets, ERC-clean + detector-clean? Establish the net-scope decision
  rule (global label vs hier label vs power symbol vs local wire).

## 2026-06-17 22:48 — H3 — higher-order multi-sheet path EXISTS and works (just gated out of sch_gd)
- Built: emitted multi_sheet_power_rail (U1/U2/U3 on sheet_aa/bb/cc sharing +3V3/GND)
  via `authoring.build_project` (the sch authoring path, NOT sch_gd — sch_gd RAISES on
  multi-sheet). Gave parts a real 8-pin symbol (Conn_01x08/SOIC-8) so the rails have
  pins. ERC + rendered root + all 3 sub-sheets.
  Render dir: experiments/greenfield_sch/renders/20260617-msr-H3b/
- Result:
  - Partition → root msr.kicad_sch + 3 sub-sheets ✅
  - Shared rails (+3V3, GND) bind across sheets via **power symbols** (power:+3V3,
    power:GND, PWR_FLAG present in each sub-sheet) — the CORRECT net-scope decision
    (power rails connect globally by name; no global label needed). cross_sheet_nets={}
    is right here because there are no cross-sheet SIGNAL nets.
  - Unused connector pins → no-connects (X marks). ERC = 19 violations, ALL
    `endpoint_off_grid` (minor grid-snap emit bug, NOT connectivity; 0 unconnected).
- Eyeball (Read root + sheet_aa PNGs): root = clean vertical stack of 3 sheet boxes
  w/ filenames; sheet_aa = U1 w/ +3V3 arrow on pin1, GND triangle on pin8, NC on
  pins 2-7. Legible, correct.
- Conclusion: **H3 SHOWN — the higher-order machinery is present and functional**
  (partition, power-rail-by-symbol, root references, no-connects, ERC-clean modulo
  off-grid). The net-scope rule (power→power symbol; cross-sheet signal→global/hier
  label) is already implemented in `sch/hierarchy.py` + `sch/emit.py`. The problem is
  PURELY integration: sch_gd's nice intra-sheet motif/legibility work is GATED OUT of
  multi-sheet (build raises). Remaining gaps: (a) off-grid endpoint snap on the
  multi-sheet path; (b) a root-sheet SIGNAL floorplan + sheet pins for cross-sheet
  signals (untested — this fixture has only power rails); (c) sub-sheet INTERNAL
  layout = the same H1/H2 intra-cluster motif placement.
- ⭐ ARCHITECTURE (H5): composition-first should ROUTE multi-sheet designs through the
  EXISTING hierarchy path (don't reject them), and apply the constructive motifs +
  perimeter placer PER SUB-SHEET. Higher-order structure (sheets, global rails,
  net-scope) is largely solved; the unsolved part is, again, intra-cluster layout.
- Next: **H4 (intent input schema)** — already part-shown: the four_sided spec uses
  `decouples:"U1.3"` and my motifs CONSUMED that intent (not forced wires). Define the
  full intent vocabulary (decouples / pullup_on / terminates / feedback / indicator /
  filter) that selects a motif, replacing per-component wire-forcing. Then **H5** —
  write RECOMMENDATION.md synthesizing the architecture.

## 2026-06-17 22:44 — H1 (2nd fixture) ✅ + H4 intent vocabulary ✅
- H1 2nd fixture: applied `decouple_pin_v2` to bq25622_charger C5 (decouples REGN=U1.2,
  a real 18-pin BQ25622, REGN pin on the LEFT side outward (-1,0)) in isolation.
  Diag: lex=(0,0,2,3), MATTER-kinds = NONE (0 pierce/body/merge/overlay). Only soft
  inter_net_label_overlap x1. Eyeball: C5 flush left of REGN, short wire, REGN power
  symbol + GND triangle, legible. ⇒ **H1 SHOWN ON 2 FIXTURES** (synthetic QFN +
  real IC). The motif generalises because it derives geometry from
  pin_world_position/pin_outward_unit — part-agnostic.
  Render: experiments/greenfield_sch/renders/20260617-224430-bq-H1-1cap-REGN/
- H4 (connectivity-intent replaces wire-forcing): the spec ALREADY carries intent
  (`decouples:"U1.3"`) and every motif I built CONSUMES a pin reference, not forced
  wire geometry (signature: motif(cap, ic, pin, nets)). The per-component JSON
  wire-forcing the current sch-gd-phase0 work is escalating (decap→termination R→
  current-limit R→opamp passives) is REPLACED by a small INTENT VOCABULARY, each
  token selecting ONE constructive motif:
    decouples:"U1.VDD"            -> decouple_pin (cap off the power pin)
    pullup_on/pulldown_on:"U1.SCL" -> pull_resistor (R signal-pin↔rail)
    terminates:"BUS.D0"          -> termination (series/parallel R)
    current_limit_on:"U1.GPIO"   -> series_resistor
    indicator_on:"U1.STAT"       -> indicator_chain (R+LED off the pin)
    feedback:{from:"U.OUT",to:"U.FB"} -> feedback_net (divider / RC)
    filter_on:"U1.VREF"          -> rc_filter
  The user's feared "escalation" becomes ADDING MOTIFS TO A LIBRARY (bounded, each
  fixed once), NOT forcing wires per component (unbounded N² lever sprawl).
- Conclusion: **H1 fully SHOWN (2 fixtures); H4 SHOWN (intent→motif vocabulary).**
- Next: **H5 — write design/greenfield/RECOMMENDATION.md** synthesizing the
  architecture from H0-H4, then the experiment's convergence criteria are met.

## 2026-06-17 23:05 — ⚠️ CRITICAL CORRECTION (user catch): connectivity was never verified; motifs are electrically broken
- Trigger: user asked "did the experiment force wires to connect by grid movement?"
  — flagging that the perimeter placer would inherit a Euclidean assumption.
- Found (ERC + offgrid_connectivity_points on the isolated motif outputs):
  - The whole experiment measured GEOMETRIC legibility (diagnose() detectors) and
    NEVER ran ERC / netlist-equivalence on the single-sheet motifs. "Clean by
    construction" (H0/H1) was GEOMETRY-ONLY.
  - Parts sit OFF the 1.27mm connection grid (four_sided U1 @ (110,95); bq U1 @
    (100,80) — both off-grid → pin tips off-grid). My motifs compute wire endpoints
    Euclidean-relative to these off-grid pins, so EVERY motif wire is off-grid.
  - serialize(snap_wires=True) snaps FREE wire corners to grid but leaves pin-
    coincident endpoints off-grid → the snapped corner no longer meets the pin
    endpoint → wire BREAKS. ERC: 4 endpoint_off_grid + 1 unconnected_wire_endpoint
    on BOTH bq C5 and four_sided C2. The caps looked connected, scored diag-clean,
    and were NOT electrically connected.
  - FIX (snap part to 1.27 grid first): off-grid pts 10→0, endpoint_off_grid→0,
    unconnected_wire_endpoint→0. BUT a NEW defect appears: multiple_net_names
    "Both GND and VCC attached to the same items" + pin_to_pin (VCC PWR_FLAG ↔ GND
    PWR_FLAG) = a VCC↔GND SHORT. So the grid-correct motif is electrically WRONG;
    the diag (detect_net_merge=matter-kind) was BLIND to it because off-grid the
    glyphs weren't coincident.
- Conclusion: **H1 DOWNGRADED — "geometrically clean by construction" only; NOT
  electrically verified, and electrically BROKEN once grid-correct.** Third instance
  of the proxy-blindness lesson: lex missed legibility → count missed legibility →
  geometric diag missed CONNECTIVITY.
- MANDATORY protocol fix: every motif/placer output must be gated on ERC (0
  unconnected_wire_endpoint, 0 endpoint_off_grid, 0 multiple_net_names/pin_to_pin
  shorts) AND netlist-equivalence vs the spec — co-equal with the diag. Geometry
  alone is insufficient.
- MANDATORY architecture fix (the user's exact concern): the perimeter placer must
  operate ON the 1.27mm connection grid (snap every part + every motif anchor before
  computing wires); it must NOT slot by Euclidean distance. And motif geometry must
  be designed on-grid from the start so glyphs/flags don't collide into shorts when
  snapped.
- Next (before any placer build): (1) make decouple_pin_v2 grid-correct AND ERC-clean
  (fix the VCC/GND glyph+PWR_FLAG short — likely glyph/flag spacing on grid); (2) add
  ERC + netlist-equivalence to harness.measure(); (3) re-establish H1 on ERC+netlist,
  not just diag; THEN build the grid-aware perimeter placer.

## 2026-06-17 23:15 — ✅ FOUNDATION FIXED (grid-native + ERC + netlist gate)
- Trigger: user "fix the foundation now" after the connectivity-gap catch.
- Built:
  - `harness.electrical(sch, spec, out, name)` — co-equal ELECTRICAL gate: builds
    .kicad_pro, runs `kicad-cli sch erc`, runs netlist-equivalence vs spec
    (partition compare), and CLASSIFIES pin_to_pin as real-bridge (two different-net
    real pins) vs benign (PWR_FLAG / same-net symbol-pin-type pedantry). Returns
    `ok` = (no off-grid, no unconnected, no real bridge/merge, netlist partition ==
    spec).
  - `motifs.snap_parts_to_grid()` + `motifs.decouple_grid()` — grid-native
    decoupling motif. Snaps parts to 1.27mm; QUERIES the cap's actual pin positions
    after placing (no inverse-rotation — that was the bug that swapped VCC/GND and
    shorted the rail); wires to real pins; VCC glyph stubs off the CAP pin (p1, which
    sits outboard of the IC pin field) so it never bridges an adjacent IC pin.
- ROOT CAUSE of the original break, now fixed: hand-rolled `_rot` had the OPPOSITE
  rotation sign from the codebase's `rotate_2d`, so `center = pos - off` placed the
  cap mirror-flipped → the VCC wire landed on the GND pin → short. Geometrically
  invisible (a cap looks symmetric); electrically fatal. Plus a perpendicular VCC
  tie at the IC pin bridged REGN→BTST on the dense IC.
- VERIFIED (3 cases, ERC + netlist):
  - unit 2-pin IC: ok=True, 0 ERC violations, netlist==spec, geometrically clean.
  - real BQ25622 (REGN decap, 2-net subset): ok=True, 0 unconnected/off-grid, no
    real bridge, netlist==spec. 2 BENIGN pin-type warnings only (GND power-output +
    redundant PWR_FLAG; REGN-Unspecified + passive cap). 2 geometric pierces remain
    (REGN glyph crowds the cap value text) = placement polish, NOT connectivity.
  - NEGATIVE CONTROL (deliberate VDD→GND wire): ok=False (netlist mismatch +
    multiple_net_names) — the gate is NOT rubber-stamping.
- Conclusion: **FOUNDATION FIXED.** The decoupling motif is now grid-native and
  electrically correct (ERC + netlist), proven on a synthetic and a real IC, with a
  passing negative control. H1 UPGRADED: "clean by construction" now holds
  geometrically AND electrically for the isolated motif. Residual (deferred to the
  placer step): glyph-vs-value-text spacing on dense ICs; benign symbol-pin-type
  warnings (serialize PWR_FLAG-on-power-output-pin — a serialize concern).
- MEASUREMENT PROTOCOL (now mandatory): every motif/placer output runs BOTH
  harness.measure() (geometry) AND harness.electrical() (ERC + netlist). Geometry
  alone is insufficient — a pin-swap short is geometry-invisible.
- Next: build the grid-aware perimeter placer on this foundation; carry both gates.

## 2026-06-17 23:35 — Perimeter placer: tangential-bridge ring, electrically clean, near-clean geometry
- Built (motifs.py): `decouple_bridge_grid` — gold-faithful per-side decoupling: cap
  oriented TANGENTIALLY bridging the IC's adjacent VCC/GND pin pair; wires route
  AROUND the cap end (radial→tangential→radial, grid-native, query-actual-pins);
  VCC/GND power symbols COLLINEAR with the cap into clear space along the edge.
- KEY FIX: stop hand-stubbing power glyphs (`sym_at`/`stub`) — DELEGATE glyph
  placement to serialize (pass only `at`+`outward`). My 2.54mm manual stub was being
  counted as a wire through the glyph body. This dropped the 3-side ring from 10
  pierces → 2. (Applied to decouple_grid + gnd_pin_glyph too; unit test stays clean.)
- RESULT on four_sided 3-side decoupling ring (right/top/left, subset VCC/GND spec):
  - ELECTRICAL: ok=True — 0 shorts, 0 unconnected, 0 off-grid, netlist==spec. ✅
  - GEOMETRIC: lex (0,3,25,7) — 0 LETHAL; residual 3 HARD = 2 wire_through_own_power_
    body + 1 label_over_annotation, DEPTH-INVARIANT (the cap "100nF" Value text lands
    on a power glyph — serialize annotation placement on tight bridge geometry).
  - Eyeball (Read PNG): reads like a clean 3-side decoupled QFN, caps tangential with
    VCC/GND symbols pointing outward — close to the gold's structure.
- Conclusion: **PERIMETER PLACER WORKS** — produces grid-native, electrically-correct
  (ERC+netlist), gold-oriented decoupling, 0 lethal, near-clean geometry. The residual
  (2 pierces + 1 label) is the tight-QFN annotation-placement polish the recommendation
  flagged as research-grade (serialize's domain), not a placer-correctness failure.
- Next (incremental): clear the value-text-on-glyph residual (suppress/relocate cap
  Value on tight bridges, or a serialize annotation tweak); add the crowded BOTTOM side
  (4 appendages: 2 pullups + decap + GND) with tangential slot allocation; generalize
  to bq (real multi-cluster). Carry BOTH gates throughout.

## 2026-06-17 23:50 — Perimeter placer: bottom side + bq decoupling (pushed through)
- Built (motifs.py): `pull_resistor_grid` (grid-native pull-up, tangential-shift to
  clear neighbours), `no_connects`, + `tan_shift` on `decouple_grid` (spread caps on
  one pin). All carry BOTH gates (geometry + ERC/netlist).
- FOUR_SIDED:
  - 4-decap bridge RING (all sides, no pullups): ELEC ok=True, netlist==spec, 0
    LETHAL; 8 pierces (tight-QFN corner/value-text polish).
  - FULL fixture (4 bridges + 2 pullups): genuine PACKING CONFLICT — the bottom decap
    bridge's 7.62mm tangential span exactly covers the pullup pins (x 106 & 114), so
    the pullup wires rake the bridge → lethals + netlist break. four_sided is an
    adversarially tight 16-pin + 6-appendage / 15mm QFN; the gold spreads R1/R2 far
    to the corners. Needs an automatic slot allocator, not naive shifts.
- BQ (real IC, more room — the realistic target):
  - 3 well-separated decaps (C3/PMID, C4/SYS, C5/REGN + GND glyph): **lex (0,0,3,0)
    — FULLY CLEAN on BOTH gates.** Reads textbook (cap flush to pin, power symbol +
    GND triangle outward). ⭐ The placer generalises cleanly to a realistic IC.
  - 5 decaps (adds VBUS double-cap C1/C2 next to PMID): naive shift → 3 lethal
    (crowding). CORRECT shift direction (caps away from the adjacent populated pin)
    → 0 LETHAL, ELEC ok=True, netlist==spec; residual 4 pierces + dense_anchor on the
    3-cap right-top cluster = slot-allocation work.
- Conclusion: **Perimeter placer WORKS and generalises** — grid-native + electrically
  correct (ERC+netlist) on every case; FULLY CLEAN on well-separated decaps (bq
  3-cap); 0 LETHAL achievable on crowded cases with correct geometry. The standing
  open problem is an AUTOMATIC per-side SLOT ALLOCATOR that spreads tightly-packed
  multi-appendage regions (bq VBUS+PMID cluster; four_sided bottom pullups) — the
  same tight-packing the gold solved by hand. This is the clear next increment.
- Renders: PLACER-bq-3decap (CLEAN), PLACER-4ring, bq5-c2-1016 (0 lethal), 4sided-FULL.

## 2026-06-18 00:10 — Slot allocator (placer.py): crowded decoupling auto-spread
- Built `experiments/greenfield_sch/placer.py:place_decoupling(ic, cap_specs)` — the
  perimeter PLACEMENT layer (motifs = primitives; placer = arrangement):
  1. groups caps by IC side (pin outward);
  2. runs 1D non-overlap allocation along each side's tangent axis (`_allocate_1d`:
     sort by ideal tangential coord, push apart by min_spacing, re-centre on the
     pins) → per-cap tan_shift, no manual per-fixture shifts;
  3. ⭐ ONE rail symbol per power net (first cap only); the rest connect through the
     shared wire. This killed the `dense_anchor_cluster` (was 3 VBUS anchors on one
     pin) and the pierces those redundant glyphs caused.
- RESULT on bq (real IC), both gates:
  - 3 well-separated decaps: lex (0,0,3,0) — **still FULLY CLEAN** (no regression).
  - FULL 5 decaps incl. the VBUS double-cap + adjacent PMID (the case that was 3
    LETHAL / 7-8 HARD with manual shifts): now **0 LETHAL, 1 HARD pierce**, ELEC
    ok=True, netlist==spec. Reads as a clean decoupling cluster (caps around the IC,
    VBUS pair spread under one shared rail symbol).
- Conclusion: **slot allocator WORKS** — automatic per-side spreading + one-rail-per-
  net takes the crowded bq cluster from 3 lethal/8 HARD to 0 lethal/1 HARD, keeps
  separated caps fully clean, all grid-native + electrically correct. The "one rail
  symbol per shared net" rule was the key (also the right presentation, per the user).
- Residual: 1 pierce on the tightly-stacked VBUS pair (cap value-text/glyph on the
  tight right edge) — the same tight-cluster annotation polish, now down to a single
  instance. four_sided's bottom (decap-bridge span vs pullup pins) is a separate
  bridge-path packing case, still open.
- Next: extend the allocator to the bridge path (four_sided) + mixed appendages
  (pullups/indicators), and the value-text polish; or fold pull-ups into the allocator.

## 2026-06-18 00:25 — Unified perimeter placer (mixed appendages: decaps + pullups)
- Built `placer.py:place_perimeter(ic, appendages)` — handles MIXED appendage kinds
  ({"kind":"decap"/"pullup"/"gnd", ...}) around one IC: groups by side, width-aware
  1D interval-packs each side, emits each via its motif with the computed shift.
- TWO bugs found + fixed via the gates:
  1. Rail-glyph suppression must key on (net, IC PIN), not net alone. Decaps on the
     SAME power pin share a wire → suppress the duplicate glyph. Pullups sharing a
     rail NAME on DIFFERENT pins tie only by name → each needs its own glyph.
     (Caught by netlist-equivalence: R1.1/R2.1 were left disconnected.)
  2. Slot WIDTHS were the radial cap length (7.62), not the TANGENTIAL footprint.
     A radial cap is long outward but only ~5mm across the edge. Over-wide widths
     over-spread the whole side, pushing pullups into the decap zone → 2 geometric
     lethals (wire rake/overlap). Fixed widths → 0 lethal.
- RESULT: full bq subsystem = 5 decaps (incl. VBUS double) + 2 I2C pullups + GND
  glyph, both gates: **0 LETHAL, ELEC ok=True, netlist==spec.** Reads as a
  recognizable charger (decaps around the IC, I2C pullups w/ +3V3 + SCL/SDA labels).
  Residual 7 HARD = value-text/+3V3-symbol crowding on the dense right edge (5
  appendages on one side) — presentation polish.
- Conclusion: **unified placer handles mixed appendages, 0 lethal + electrically
  correct on a full realistic subsystem.** The placer + motif library now covers
  decaps (radial + bridge), pullups, gnd, with automatic per-side spreading and
  correct rail-symbol sharing. Open: dense-edge text polish; the STAT indicator
  motif (R+LED chain); four_sided bridge-path packing (adversarial).

## 2026-06-18 00:40 — User feedback fixes: rail labels, I2C overlap, vertical orientation
- User caught 3 real issues on the bq render (my eye missed them):
  1. REGN/SYS/VBUS/PMID drew as GND symbols. ROOT CAUSE: serialize.py:1237
     `power_symbol_for(net) or "power:GND"` — named rails aren't recognised so they
     hit the GND fallback. FIX: `motifs.rail_marker()` — power SYMBOL only for
     recognised rails (GND/VCC/+3V3/…), NET LABEL for named rails (REGN/SYS/VBUS/
     PMID). Used in decouple_grid + pull_resistor_grid.
  2. I2C wire-over-wire (inter_net_wire_overlap). Resolved by the rail-label fix
     (the GND-fallback glyphs were part of the overlap) — gone in the radial build.
  3. Taste: caps + I2C pullups should be VERTICAL (conventional), not radial-horizontal.
- RAIL-LABEL fix on RADIAL motifs (bq full decap+I2C): **0 LETHAL, ELEC ok, netlist
  ==spec**, rails now read as labels (REGN/SYS/VBUS/PMID), I2C overlap gone. Residual
  6 HARD = rail-label-over-cap-value text on the dense edge. (render RADLBL)
- VERTICAL motifs built (decap_vertical, pullup_vertical) + grid-native, clean in
  ISOLATION (single cap lex (0,0,1,0)) and on WELL-SEPARATED pins (bq LEFT side
  REGN/SYS reads exactly like the conventional gold). BUT on bq's DENSE RIGHT side
  (5 appendages C1/C2/C3+R1/R2 on adjacent pins 12-18) vertical OVER-CRAMS: each
  cap is 7.62mm tall along the edge, can't fit on 2.54-pitch pins without overlap,
  and spread-out caps' wires rake the pins → 10 lethal (gap-invariant). (render VERT3)
- ⭐ FINDING: conventional VERTICAL orientation makes DENSE multi-pin sides HARDER
  than radial (tall components vs thin). Same adversarial packing wall as
  four_sided's bottom. The gold solves it by hand (wide spreading + labels for
  distant nets) — i.e. a RAIL-BASED layout (one rail wire, components hang off it),
  not per-pin placement. That's the proper next architecture for dense sides.
- STATE: placer reverted to radial+rail-label (clean, electrically correct) as the
  safe default. Vertical motifs retained (work for separated caps). The two BUGS
  (rail labels, I2C overlap) are FIXED in both. Open: vertical on dense sides = rail-
  based layout; dense-edge text polish.

## 2026-06-18 00:55 — ⭐ RAIL-BASED layout built (rails.py) — solves the dense side
- Built `rails.py:decoupling_bank(ic, cap_specs)` — the rail-based dense-side strategy:
  caps in a tidy ROW in open space below the IC (vertical, evenly spaced); ONE drawn
  GND rail ties every cap bottom (each stubs DOWN to a rail below them → 3-wire T per
  tap → serialize auto-junctions; a pin mid-wire does NOT connect in KiCad, which left
  the interior caps floating until the stub-down fix); each cap top carries its power
  net (symbol if recognised, else label); the IC power pins carry the same net marker
  so they tie to the bank BY NAME — no routed wires from the crammed pins to the caps,
  so nothing rakes.
- RESULT on bq's 5 decaps (VBUS×2 + PMID + SYS + REGN, the side that over-crammed
  every other way), both gates: **0 LETHAL, 1 HARD, ELEC ok=True, netlist==spec.**
  Reads like a datasheet decoupling bank: a row of caps under a shared GND rail with
  power-net labels on top. Wider pitch (12.7) cleared the value-text overlaps.
  Residual: 1 pierce + soft critical_attach_far ×4 (inherent to by-name attachment —
  the gold accepts this too) + label-over-pin-text on the IC pin markers.
- ⭐ This is the UNIQUE win of rail-based over fan-out: placement is DECOUPLED from
  pin position (caps in a free row, not tethered to 2.54-pitch pins), the shared net
  is ONE visible conductor (GND rail) instead of N by-name symbols, and the dense IC
  pins connect by NAME instead of raking wires. The fan-out wall (components wider
  than pin pitch → spread → long crossing wires) simply doesn't arise.
- ARCHITECTURE (confirmed on a real IC): use RAIL-BASED for high-fanout / dense nets
  (decoupling banks, ground, buses); keep per-pin fan-out for isolated components.
  Both share the motif primitives, the grid, and the dual gates.
- Open polish: the 1 pierce; IC-pin net-label placement (label-over-pin-text); fold
  the I2C pullups + STAT indicator into a bank; auto-decide bank-vs-fanout per net.

## 2026-06-18 01:10 — ⚠️ TASTE CORRECTION (user): the GND-rail bank loses decap intent
- User rejected the rails.py GND-bus decoupling_bank: routing EVERY decap onto a
  shared GROUND rail makes them a generic row of caps on a bus and ERASES which power
  pin each one decouples. A decap's whole intent is "this cap bypasses THAT pin" —
  the original force-wire-to-pin design exists precisely to PREVENT this bus abstraction.
- CORRECTED PRINCIPLE (decoupling intent):
  - A decap belongs AT its specific power pin, wired to it (force-wire / fan-out) —
    that is what communicates the intent. This is the BASE strategy.
  - A RAIL is legitimate ONLY for a SINGLE power net with MULTIPLE decaps (e.g. VBUS
    with C1+C2) — a LOCAL rail at that net's pin grouping those same-net caps. NOT a
    global ground bus, NOT mixing different power nets' decaps.
  - GND returns via per-cap GND symbols (standard), NOT a drawn shared ground bus.
- SUPERSEDES the 2026-06-18 00:55 "rail-based for dense nets" conclusion: rail-based
  is NARROW (single-net multi-decap), not the general dense-side answer. The
  intent-preserving base is the FAN-OUT (decaps at their pins) — bq fan-out (render
  RADLBL: radial + rail-label fix) is the correct result: each decap at its pin, 0
  lethal, electrically correct. The rails.py global bank is WRONG taste; demote it.
- Action: keep fan-out (decaps-at-pins) as the decap strategy; scope any rail to a
  single power net with ≥2 decaps, placed locally at that pin. Drop the GND-bus bank.

## 2026-06-18 01:15 — DECISION: fan-out everywhere for decaps (incl. VBUS pair)
- User chose: VBUS's C1+C2 → fan-out, both wired to the VBUS pin (no special rail).
- FINAL decap design: every decap wired to its own power pin (fan-out), period.
  Intent fully explicit per cap; no rail case, no ground bus. Matches the original
  force-wire-to-pin intent. Already the placer default (place_perimeter
  orientation="radial" + rail_marker), verified 0 lethal + ELEC ok + netlist==spec
  on bq. rails.py demoted (kept only as reference).
- Remaining polish on the fan-out: rail-label-over-cap-value text on the dense edge
  (soft/HARD-graze, not lethal); IC-pin label placement.

## 2026-06-18 08:35 — STAT indicator motif done; full bq needs a 2D floorplan
- Built `motifs.indicator_chain` — active-low LED indicator: rail --R-- (STAT tap)
  --LED-- GND, vertical chain beside the status pin, STAT taps the R↔LED junction
  (3-wire T → auto-junction). Bug found+fixed: Device:LED is HORIZONTAL at rot 0;
  rotate 90 to stand it vertical (else the tap wire crosses the LED body). Clean in
  isolation: lex (0,0,3,3), ELEC ok, netlist==spec — reads as a proper indicator.
- FULL bq subsystem (5 decaps fan-out + 2 I2C pullups + STAT indicator + GND glyph):
  **electrically COMPLETE + CORRECT** (ELEC ok, netlist==spec, 0 unconnected/short).
  BUT geometrically crammed: 2 lethal + many label overlaps because EVERY appendage
  group (VBUS/PMID decaps, SCL/SDA pullups, STAT indicator) sits on bq's dense RIGHT
  edge and competes for it. Left side (REGN/SYS) is clean.
- ⭐ NEXT LAYER = a per-IC 2D FLOORPLAN: distribute appendage GROUPS around the IC's
  perimeter (decaps near their power pins; signal groups — I2C, indicator — to their
  own region below/beside) instead of every group landing on whichever edge its pin
  is on. The motifs (decap/pullup/indicator) + per-side allocation are done and
  clean; the open piece is the regional assignment that keeps a dense edge from
  holding everything. This is the gold's organizing move.
- Status: motif library complete for bq (decap, pullup, indicator, gnd, rail labels);
  placer does per-side allocation + correct net-by-name; bq is electrically whole.
  Geometric cleanliness on a dense multi-group IC awaits the 2D floorplan.

## 2026-06-18 09:02 — ⭐ 2D FLOORPLAN built (floorplan.py) — full bq subsystem, 0 lethal
- Built `floorplan.py`: `signal_block` + `label_pin`. The 2D floorplan distributes
  appendage GROUPS across the plane instead of every group landing on its pin's edge:
  power decaps stay AT their pins (placer fan-out, decoupling intent preserved);
  the SIGNAL cluster (I2C pull-ups + STAT indicator) is relocated to open space
  BELOW the IC and tied to its SCL/SDA/STAT pins BY LABEL (conventional for signals).
- RESULT on the FULL bq subsystem (5 decaps + 2 I2C pullups + STAT indicator + GND),
  both gates: **0 LETHAL (was 2 when all crammed on the right edge), ELEC ok=True,
  netlist==spec.** Reads like a real charger: decaps local at their power pins,
  signal block in a tidy row below. Residual HARD = the relocated block's subsystem
  box overlapping the IC box (serialize artifact — parts in a separate auto-subsystem)
  + label/value text crowding. All soft/cosmetic otherwise.
- ⭐ This completes the constructive pipeline end-to-end on a real IC:
  MOTIFS (decap / pullup / indicator / gnd / rail-labels, clean-by-construction) →
  per-side SLOT ALLOCATION (placer.py) → 2D FLOORPLAN (group regions + label vs wire).
  All grid-native, all gated on geometry AND ERC+netlist. bq is now electrically
  whole AND geometrically lethal-free, with the decoupling intent intact.
- Open polish (not lethal): subsystem-box scoping for relocated groups; label-over-
  pin-text on the IC; auto-deciding which groups relocate (here assigned explicitly).

## 2026-06-18 09:15 — TASTE: I2C pullups must be FORCE-WIRED + vertical "pull-up" orientation
- User: the I2C pullups (like decaps) must be FORCE-WIRED to their signal pins — not
  relocated/labeled — AND drawn in the standard pull-up rotation: R standing VERTICAL,
  rising from the signal up to the rail, so it visually "pulls up." Relocating them
  by label (the floorplan's signal_block) was wrong; same force-wire intent as decaps.
- `motifs.pullup_vertical` already implements this (R vertical, signal pin at bottom
  wired to the IC pin via L-jog, rail marker at top). Single wired vertical pull-up
  on bq SCL: lex (0,0,2,2), MATTER clean, ELEC ok, netlist==spec — reads as a proper
  pull-up. ⇒ the motif is correct; the floorplan must WIRE pullups, not label them.
- TENSION (honest): two ADJACENT I2C pullups (SCL/SDA, 2.54 pitch) overlap because a
  vertical R is ~7.6mm tall — needs the standard side-by-side twin layout (Rs at a
  common y above the pins, signals routed up). And wiring EVERY group at bq's dense
  right edge (decaps + twin pullups + indicator) re-creates the cramming: this is the
  fundamental force-wire-at-pins vs dense-edge-packing tension. The gold resolves it
  by hand (careful side-by-side + spreading); it is the genuine remaining layout work.
- PRINCIPLE (firm, applies to decaps AND pullups AND indicators): components are
  FORCE-WIRED to their pins in conventional orientation (decap at its pin; pull-up
  vertical rising to the rail; indicator chain off the pin). Labels/relocation are a
  last resort, not the default. The 2D floorplan must spread WIRED groups (lanes /
  side-by-side / open-space-but-wired), not detach them by label.

## 2026-06-18 09:25 — twin-pullup motif done (force-wired, side-by-side, shared rail)
- Built `motifs.twin_pullup`: the conventional I2C pair — both Rs vertical at a common
  height ABOVE the SCL/SDA pins, tops joined by ONE shared +3V3 RAIL (legit single-net
  rail) + a rail symbol, each signal WIRED down-then-in to its pin. Rs above the pins
  so neither signal's horizontal leg crosses the other R (the twin-overlap fix).
- bq SCL/SDA twin: lex (0,0,2,1), MATTER clean, ELEC ok, netlist==spec. Reads as the
  standard I2C pull-up pair, force-wired (no labels). Confirms the user's styling.

## 2026-06-18 09:26 — full wired bq: electrically whole; dense edge still needs spreading
- Full bq with ALL force-wired motifs (decaps at pins + twin_pullup + indicator
  dropped below + GND): ELEC ok=True, netlist==spec — electrically COMPLETE + CORRECT.
- Geometrically still 1 lethal + HARD: the twin-pullup (above SCL/SDA) lands near the
  GND pin(15) + decap region; bq's right edge holds VBUS/PMID decaps + I2C + STAT all
  at once. Even with compact motifs, force-wiring EVERYTHING at one dense edge needs
  real 2D spreading (the gold's hand-work). The motifs are each clean in isolation;
  the open problem is purely the dense-edge PACKING, not the motifs.
- DELIVERED this session: complete force-wired, conventionally-oriented motif library
  (decap / twin-pullup / indicator / gnd / rail-labels), each clean-by-construction +
  ERC/netlist-correct; per-side allocation; 2D floorplan (label relocation rejected by
  user → force-wire is the rule). Remaining: a wired 2D spreader for dense edges
  (lanes/side-by-side that keeps everything wired) — the genuine next layer.

## 2026-06-18 (worktree greenfield-sch-motifs) — WIRED 2D SPREADER: full bq 0-lethal, all wired
- New worktree `greenfield-sch-motifs` (off phase19-krt-closure HEAD); the previously
  UNTRACKED sandbox (experiments/greenfield_sch + design/greenfield) committed as a
  baseline. Added `build_bq.py` — the first REPRODUCIBLE full-bq assembly (prior builds
  were ephemeral heredocs); runs both gates + points at the PNG.
- Took on NEXT-item #1 (the wired 2D spreader for dense edges). Faithful all-wired
  baseline reproduced the cram: bq's RIGHT edge (VBUS/PMID decaps + I2C twin + STAT
  indicator) crams into 1 lethal + 8-12 hard, and at worst an ELECTRICAL short
  (+3V3↔STAT_DRV) — every appendage landing on its own pin's edge.
- SPREADER PRINCIPLE (works): power decaps stay AT their pins (near lane, decoupling
  intent); dense-edge SIGNAL groups move to an OUTER x-lane at their own pin height
  (twin pull-up gap=15.24, rise=5.08 — no climbing into the decap band); the STAT
  indicator drops below. EVERYTHING force-wired (no label relocation). This alone
  killed the +3V3↔STAT short (ELEC ok, netlist==spec) and dropped lethal 1→ from the
  twin/decap collision.
- THREE construction bugs found + fixed by the dense layout (each invisible in
  isolation, only firing when groups pack):
  1. `indicator_chain` dropped-tap routing ran the pin→tap vertical DOWN THE CHAIN
     COLUMN — straight through R3's body + its +3V3 glyph (the lethal + 2 glyph
     pierces). Fix: drop in an intermediate column LEFT of the chain, then jog into
     the tap. (Lethal eliminated.)
  2. `twin_pullup` rail glyph sat collinear ON the horizontal rail wire (pierce on a
     populated edge). Fix: raise the glyph onto a short vertical stub → clean 3-wire T.
  3. The spec splits D1/R3 into a separate `led` subsystem → serialize drew a 2nd box
     overlapping `charger` (cluster_bbox_overlap + 3 label/annotation hards). Fix:
     fold the single-IC build into ONE subsystem before serialize (−4 hards).
- RESULT (full bq, both gates): **lex (0, 1, 14, 6) — 0 LETHAL — ELEC ok=True,
  netlist==spec, everything force-wired.** From baseline (3,11,18,11)+short. Eyeballed:
  reads as a real charger — left decaps fanned, top-right power decaps, I2C twin in its
  lane, STAT indicator below. NEXT-item #1 target ("full bq 0-lethal on BOTH gates with
  everything wired") MET.
- Residual: ONE cosmetic hard — a GND/power-glyph graze in the tightest cluster (3 caps
  on 2 adjacent pins VBUS18×2 / PMID17). Decap min_spacing is non-monotonic (8.89 best;
  ≥10.16 the fan climbs into new overlaps; 11.43 severs a wire). This is the exact class
  production sch_gd's `power_glyph_refine` slides away — a glyph-placement refinement,
  NOT a spreader/architecture gap. Deliberately NOT tuned against the detector
  (RECOMMENDATION's rule). Renders: experiments/greenfield_sch/renders/*-spread*/,
  *-FINAL-BQ-spread/.
- VERDICT on the strategy: the motif → per-side-allocation → wired-2D-spreader pipeline
  HOLDS on the hardest real corpus IC. The dense edge — the one genuinely open piece —
  resolves with a lane assignment (signals outboard of power) + per-motif routing
  fixes, all gated co-equally on geometry AND ERC/netlist. No scorer, no hill-climb.

## 2026-06-18 (cont.) — spreader lane DATA-DRIVEN (de-magic'd) + GND-down
- Removed the bq-specific magic `gap=15.24` from the spreader. New `spreader.py:
  signal_lane_x` computes the outer signal lane from the ACTUAL placed power-decap fan
  extent (project the placed decap bodies along the edge's outward axis, add one
  clearance for value text). build_bq passes the placed decap refs; the lane clears the
  decaps on any IC, no hand constant. Reproduces bq EXACTLY: lex (0,1,14,6), ELEC ok,
  netlist==spec — same render. (Bug en route: first version projected ALL parts incl the
  not-yet-placed signal Rs still at their far spec positions → lane=207; fixed by an
  explicit `consider` set of placed-decap refs.)
- decap GND glyphs now point DOWN (conventional) instead of radial-outward — reads
  cleaner, esp. the left decaps; neutral on the metric.
- Probed dual_ldo_power_tree for generality: it's generic 3-pin connectors (all pins one
  side) + LDO-to-LDO chaining — a different KIND of test (inter-subsystem rail handoff)
  the motif library has no primitive for, NOT a spreader case (no dense multi-group edge).
  Left as a separate follow-on; the spreader's own generalization (data-driven lane) is
  the meaningful step taken here.
- STANDING residual (unchanged): 1 cosmetic glyph pierce in the tightest 3-cap cluster.
  Confirmed this is exactly the class sch_gd PRODUCTION already solves with
  `power_glyph_refine` (slides the glyph laterally off the wire) — a refinement to port,
  not a spreader/architecture gap.

## 2026-06-19 — bbox faithfulness AUDIT + derived motif widths (last magic constants gone)
- MOTIVATION: the only spacing constants left in the motif pipeline were the placer's
  hand-eyeballed per-kind width tables (`_WIDTH_RADIAL/_WIDTH_VERTICAL` = 5.08/8.89/6.35/
  10.16) and build_bq's `min_spacing=8.89` — the one constant with detector-sweep
  provenance (CONCLUSIONS 06-18: "8.89 best; ≥10.16 worse; 11.43 severs"). The clean
  derivation is `body_world_bbox`, BUT the previous tool's pain was "KiCad describes
  bboxes poorly", so we REFUSED to trust it without proof.
- AUDIT (`experiments/greenfield_sch/bbox_audit_2026-06-18.py`, renders
  `renders/bbox-audit-2026-06-18/mont_*.png`): a grid of 6 kinds (R, C, LED, Crystal,
  Conn_01x03, the 18-pin BQ25622) × 4 rotations, with TWO computed boxes overlaid on the
  real KiCad render — RED = `body_world_bbox` (body graphics only), BLUE = body+pin extent.
  VERIFIED VISUALLY 24/24 cells: RED hugs the body (incl. the LED's triangle + emission
  arrows, even flipped at 180°); BLUE covers the full connectable glyph (pin tips + pin
  numbers on the IC); rotation is correct everywhere (W/H swap, IC pins move side↔top). The
  previous tool's "KiCad bbox is loose" concern DOES NOT reproduce for our symbol set.
  ONE consistent gap: field text (Reference/Value) is in NEITHER box — `parse_body_bbox`
  scans only body graphics. That ~4.8mm is exactly what the old width tables were padding.
- FIX (`placer.py`): deleted both width tables; added `motif_footprint(part, lib_id,
  catalog, rot, tangent, value=…)` — MEASURES the (body+pin) bbox at the motif's actual
  rotation (the audited-faithful part), takes the larger of the two axis extents (the
  attached GND/rail glyphs fill the perpendicular axis, so a motif occupies ~a square of
  its longest glyph dim), then folds in the value-text extent via the product's CALIBRATED
  `CHAR_WIDTH_RATIO` (the only thing the bbox can't give). `place_perimeter` computes a
  per-appendage footprint; `place_decoupling` DERIVES `min_spacing` per side (`max(footprint)
  + CLEAR_MM`, float override kept). build_bq drops the magic 8.89.
- RESULT: derived spacing = 8.890 for every bq cap (= cap's 7.62mm pin-span glyph + one-grid
  clearance) — so the bq build is BYTE-IDENTICAL to the pre-change baseline (same SHA-256,
  lex (0,1,14,6), ELEC ok, netlist==spec; eyeballed the render = known-good charger). The
  one detector-sweep constant is now first-principles: 8.89 FALLS OUT of pin-span + clearance.
  `place_perimeter` (still uncalled/exploratory) smoke-tested in both orientations — runs
  clean, footprints pack, serialize OK. No constants left in the motif pipeline that were
  tuned against a detector; every spacing value is measured glyph + named grid clearance.

## 2026-06-19 — TEXT/label/global-label bbox audit + rotation audit (text is the next frontier)
- WHY: the body bbox is faithful but field text was the documented gap, and the bq's
  remaining ~20 soft/cosmetic defects ARE text/label collisions (wire_over_pin_text x9,
  label_over_pin_text x3, pin_text_over_pin_text, annotation_over_annotation). Before
  building constructive label placement we audited the TEXT keepout model.
- METHOD: reuse the PRODUCTION model — `build_pool_from_sch` parses the emitted schematic
  into the exact bboxes the scorer uses, `obstacle_pool_debug.draw_overlay` paints them on
  the render. So we audit the real model. `text_bbox_audit_2026-06-19.py` (bq + injected
  global labels of all 5 net-class shapes x 4 rotations); `text_rotation_audit_2026-06-19.py`
  (free_text + label at 4 rotations, prod box vs widened target). Renders:
  renders/text-bbox-audit-2026-06-19/*, renders/text-rotation-audit-2026-06-19/*.
- FAITHFUL: pin_text (wraps pin name + the lead keepout — exactly what wire_over_pin_text
  collides with), local labels, power symbols, and GLOBAL LABELS at all 4 rotations and all
  5 net-class shapes (the chevron envelope is shape-agnostic + conservative: over-covers the
  non-chevron end of input/passive, never under-covers a tip). Labels collapse 180->0 /
  270->90 correctly.
- TWO REAL free_text BUGS (caught on user review of the overlay — both in PRODUCT code, NOT
  greenfield):
  1. WIDTH under-covers. `_register_free_text` uses text_w = n*font*0.85 (stroke-font mean);
     "BQ25622"'s last glyph pokes out, "TPS25810_CHG_EN"'s "N" pokes out. The debug overlay's
     overhang correction is LABEL-only (`if ob.kind != Kind.LABEL: return bbox`), so free_text
     draws bare. Sandbox true ratios run 0.85-0.97.
  2. ROTATION 180/270 MISPLACED. `oriented_text_bbox` honours the literal angle, so the box
     extends left (180) / down (270) — but KiCad renders schematic text UPRIGHT (180 collapses
     to 0, 270 to 90), so the box lands on the WRONG SIDE and misses the text entirely. The
     EXP-E free-text defect class, still live for 180/270. rot 0/90 are correct.
  A normalised + ratio-1.0 "target" box (green in the rotation overlay) covers correctly at
  ALL four. These are latent for the constructive pipeline (motifs emit horizontal_fields =
  rot 0 + labels, both correct), so NOT fixed in product here — flagged for a gated
  sch_writer fix (collapse 180->0/270->90 in `_register_free_text` like `annotation_text_bbox`
  already does; bump the free_text ratio or apply the overlay's overhang correction).
- GREENFIELD FIX (mine): `placer.motif_footprint` value-text term now uses TEXT_RATIO=1.0
  (was production 0.85) — conservative over-allocation; a keepout can only widen pitch, never
  miss. bq stays BYTE-IDENTICAL (value text is perpendicular to the tangent on bq's side pins,
  so the ratio never controls; verified same SHA-256, lex (0,1,14,6), ELEC ok).
- NEXT: constructive label/wire placement using this (now-trusted) keepout — route motif
  wires + drop labels clear of pin_text/label zones by construction, driving the bq's
  wire_over_pin_text x9 + label_over_pin_text x3 -> 0; pair with the glyph-slide port for the
  lone hard pierce -> clean (0,0,..).


---
## 2026-06-19 (PM) — bq's 12 text/label defects are ONE scorer artifact (pin_text bbox overhangs the tip); NOT landable as a simple trim

Worked kickoff item #1 (constructive label/wire placement vs the "faithful" keepout). ROOT-CAUSED
the bq text/label defect set and found the kickoff's premise is wrong: the overlay was made
faithful (PR SR-69, viz-only) but the SCORER's pin_text bbox was NOT.

ROOT CAUSE (single artifact for ALL 12): `obstacle_pool_parser._register` pads the pin_text bbox
`half_h`=0.635 mm OUTWARD past the electrical pin TIP. Every connecting wire MUST attach at the
tip → it grazes the overhang (`wire_over_pin_text` x9, 0.06 mm² each). Every net label's
CONNECTION PAD reaches toward the wire/pin → it grazes the same overhang (`label_over_pin_text`
x3). Verified: the wire sits on the bbox centreline (no routing clears it); and a right-justified
label (text grown OFF the chip — render-verified clear of the pin NAME) STILL scores 3 because the
residual is the connection-pad-vs-overhang, not text-vs-name. So **the justify lever is a red
herring** (baseline 3 == justified 3 with the clean keepout); the overhang is the whole story.

WHY A SIMPLE TRIM IS NOT LANDABLE: the pin_text bbox does DOUBLE DUTY — (1) scoring (diagnose),
where the overhang is a phantom, AND (2) the PLACEMENT KEEPOUT the placer/refine uses, where the
overhang legitimately RESERVES the pin's wire-exit zone. Trimming it (tested: perpendicular +
inward-end pad only, never past the tip) gave a beautiful SCORING result — on the HUMAN gold refs
SOFT drops while lethal/HARD held on all 12 (opamp 5→0 perfectly clean, bus 17→1, bq 10→1,
crystal_rotated 6→0); the overhang was the DOMINANT phantom SOFT term corpus-wide, the human refs
were near-clean all along. BUT it REGRESSED the sch_gd OUTPUT: the refine packed parts into the
now-unreserved wire-exit zones → bq25622_charger production lethal/HARD (0,0)→(3,0) (diagnose
[2,0,12,15]→[6,2,8,9]), crystal_rotated +1 overlay short, regulator 2 parts OFF-PAGE,
same_net decap_glyph_only 2→3. Same frozen combo, so it's the placement keepout, not lever
selection. FULL GATE-TRAIN confirmed the corpus-output regressions. ALL PRODUCT CHANGES REVERTED
(obstacle_pool_parser, _HAND_GOLD, 22 regenerated goldens) — main worktree back to user-WIP-only.

THE CORRECT FIX (follow-up design task): DECOUPLE the two uses — a faithful (tip-aligned) bbox for
diagnose/scoring + the original (overhang) bbox for the placement keepout. Either give the pin_text
Obstacle a separate `score_bbox` vs keepout `bbox`, or fix the wire×pin_text + label×pin_text
DETECTORS to exclude a graze that lies OUTWARD of the pin tip (the connection zone) — single-source
the tip from the matching `{uuid}/pintip/{i}` obstacle. Then re-run the corpus floor refresh
(_HAND_GOLD soft drops are then real + gateable).

NET: no landable fix this session; the deliverable is the precise root cause + the not-landable
proof + the decoupling design. bq sandbox stays (0,1,14,8). The constructive label frontier is
BLOCKED on the scorer/placer pin_text decoupling — the kickoff's "scorer-clear == render-clear"
precondition is FALSE until then. Dense-edge pierce (kickoff #4) + annotation + LED pile remain
deferred (a glyph flip-up trades the pierce for a ref-text overlap → needs ref/value-aware
co-refine). NEXT = the decoupling, then re-attempt the constructive label work on a truly faithful
scorer.

---
## 2026-06-19 (PM, cont.) — DECOUPLE LANDED via opt-in faithful SCORING (not a bbox trim)

The bbox trim (prior entry) wasn't landable because the pin_text bbox doubles as the
PLACEMENT keepout. The fix is to decouple at the SCORING layer instead, leaving the
keepout bbox untouched:

- `boundary_score.score_schematic` gains `faithful_pin_text=False` (opt-in). When ON,
  it clamps each PIN_TEXT bbox's TIP-SIDE edge to the electrical pin tip (minus a
  0.12 mm margin so a tip-connecting wire's padded bbox doesn't graze the boundary)
  via `_trim_pin_text_overhang` / `_clamp_pin_text_to_tip`, BEFORE scoring. Handles
  BOTH the connecting-wire graze AND the net-label connection-pad graze uniformly.
- It's MEASUREMENT-only: the placer/refine key off `score_pool` (untouched) + the
  DEFAULT-OFF `score_schematic` calls, so emission is BYTE-IDENTICAL (canonical
  emit == committed goldens; NO golden regen). The earlier bbox-trim regressions
  (bq lethal/HARD 0,0→3,0, regulator off-page, pin-stub rake) DO NOT recur — verified
  the placer never sees the trim.
- Turned ON in `corpus_render.diagnose` (greenfield harness) + the scorecard's
  `hand_reference_metrics` + `_serialize_and_score` (corpus floors). `_HAND_GOLD`
  refreshed: lethal/HARD UNCHANGED on all 15, SOFT collapses to ~0 (bq 10→0,
  four_sided 10→0, opamp 5→0, mosfet 12→0, bus 17→1) — the human refs were
  essentially clean; the soft floor was almost entirely this phantom.

RESULT: greenfield bq harness (0,1,14,6) → **(0,1,4,6)** — the 9 phantom
`wire_over_pin_text` gone, SAME geometry scored honestly. Remaining = the 1 real
dense-edge GND pierce + a few real soft (STAT_DRV label on pin names, annotation,
LED pile). The "scorer-clear == render-clear" precondition now HOLDS, so the
constructive label frontier is unblocked. Product change lands on a clean branch off
main (boundary_score + scorecard + corpus_render + test_sch_gd_scorecard), then
cherry-pick to greenfield. Gate-train run for final confirmation (emit byte-identical
⇒ golden_harness green; _HAND_GOLD refreshed ⇒ scorecard green; known pre-existing
env failures = 5 symbol-lib golden_harness + ~18 corpus_lethal_floor missing-combo).
Demo renders: /tmp/decouple_demo/{phantom_right,fixed_right,rake_CLEAN,rake_TRIM}.png.

---
## 2026-06-19 (PM, cont.) — bq dense-edge GND pierce KILLED → spread is (0,0) on lethal+hard

Kickoff NEXT item #1 (the lone `hard:wire_through_own_power_body`, the path to the bq
(0,0) capstone). Root-caused + fixed structurally — NOT the prototyped glyph-flip-up
(which only traded the pierce for a ref-text overlap).

ROOT CAUSE (precise, geometry-dumped): the 3 right-edge decaps (C1/C2 on VBUS pin18,
C3 on PMID pin17) fan along the edge via `placer._allocate_1d`, which RE-CENTRES the
group on its ideal centre. With derived spacing 8.89 mm, that pushed the far cap C3's
centre DOWN to y=90.17 (pin-14 row), so its GND glyph (hangs −0…+2.54 below the cap's
bottom pin) reached y≈92.71 — EXACTLY the SCL horizontal wire leg (pin13, y=92.71 from
the I2C pull-up lane back to the pin). The wire grazed the glyph bottom = the pierce.
The decap fan was spilling out of the power-pin corner into the signal-pin band in the
middle of the edge.

FIX (`placer._allocate_1d_away` + `place_decoupling`): fan the overlap-resolution AWAY
from the IC pin-block centre (computed per edge from that side's pins) instead of
re-centring. The decap nearest the centre stays anchored at its pin; the rest are
pushed toward the open package corner. On bq's right edge the decap group sits ABOVE
centre → grows UP: C3 anchors at pin17 (GND glyph at y≈86–89, clear of SCL at 92.71),
C1/C2 stack up toward the top corner. Principle: power pins cluster at package corners,
signals in the edge middle — fanning toward the corner keeps decap glyphs out of the
signal band. (Coupled to the spreader's outer signal-lane relocation; in the cramped
non-spread `baseline` reference it's marginally worse — hard 5→6 — because the signals
are still AT their pins there. `baseline` is the deliberately-bad reference, not the
shipped path.)

RESULT: `build_bq.py spread` lex (0,1,4,6) → **(0,0,4,7)** — lethal=0, HARD=0,
ELEC ok=True, netlist==spec. The single new term is one cosmetic `sub_threshold_graze`
(2→3, negligible). The title overlap (`annotation_over_annotation`, C1 1uF value vs the
`charger` title) is BYTE-IDENTICAL at 6.00 mm² before/after — C1's value was already in
the title band; fanning it up added zero soft regression. Render eyeballed (twice):
right edge clean, decaps stack in the power corner, SCL/SDA run clear to the pull-ups.
Renders: `experiments/greenfield_sch/renders/fanaway-2026-06-19-BQ-spread/p.png`.

REMAINING (all soft/cosmetic, deferred to the legibility frontier — NOT the (0,0) bar):
- `label_over_pin_text x2` (1.56 + 0.54 mm²): the LEFT-side decap rail labels REGN/SYS
  graze their own IC pin-name text. Readable; belongs to the broader rail-label legibility
  thread, not bq-specific. (Note: the kickoff's "STAT_DRV" framing for item #2 was stale —
  the actual two are REGN/SYS.)
- `annotation_over_annotation x1` (6.0 mm²): C1 1uF value vs `charger` title (kickoff #3).
  Accepted tradeoff of fan-UP; needs title headroom or a value-field relocate.
- `pin_text_over_pin_text x1` (2.4 mm²): LED D1 K/A pin-name pile — symbol-intrinsic, hand
  ref shares it → DEFER.

---
## 2026-06-19 (PM, cont.) — generalization PROBE (mcu_quad_decoupling) → found+fixed a netlist-fragmentation bug

With bq at the (0,0) capstone, probed whether the constructive motifs (built on bq's
4-sided QFN) transfer to a DIFFERENT part class: `mcu_quad_decoupling` — a tall
single-row Conn_01x33 "MCU", all 33 pins on the LEFT, 4 VDD decaps spread over
non-adjacent pins 4/12/20/28, a net-level bulk cap (no IC pin), two far-apart pull-ups.
New sandbox build: `experiments/greenfield_sch/build_mcu.py` (reports constructive lex +
ELEC vs the hand-wired gold).

⭐ BUG FOUND + FIXED (correctness, geometry-gate-INVISIBLE — firm principle #3): the
first probe came back `netlist_ok=False` — the VDD net FRAGMENTED into 4 per-pin islands
({C1,Cbulk,R1,R2,U1.4}, {C2,U1.12}, {C3,U1.20}, {C4,U1.28}). Root cause: `place_decoupling`
suppressed the rail glyph for every non-first cap *on the same net* (`seen_nets`), assuming
they share a wire. True only when caps sit on the SAME PIN (bq's VBUS pin18 ×2). On the MCU,
VDD spans non-adjacent pins, so suppressing their VDD symbols islanded each decap on its own
pin — no rail joining them. FIX: key the suppression by `(net, pin)`, not net (mirrors what
`place_perimeter` already did). Now each spread-out decap carries its own VDD symbol → ties by
name → VDD WHOLE. MCU `netlist_ok=True`; bq spread UNCHANGED at (0,0,4,7) ELEC ok (the only
same-net-same-pin case, VBUS pin18 ×2, still suppresses correctly). This would have silently
broken ANY multi-power-pin part — caught only because ELEC/netlist gates co-equally.

GEOMETRY GAP (characterized, NOT fixed — a meaty follow-on): the constructive MCU geometry is
bad (lex (1,13,11,9) vs gold (0,2,0,1)). The QFN-tuned decap motif places the cap at
`T + o*(gap+3.81)` (~6.35mm standoff) as a VERTICAL cap with up/down power glyphs; on a tall
single-row connector that crams the caps against the body and piles VDD-up-arrows + GND-down-
triangles onto the pin numbers + each other. The GOLD instead stands each decap WELL OFF the
connector on a horizontal wire leg, HORIZONTAL cap, and a left-pointing VDD NET-LABEL (tie-by-
name, no up-arrow glyph). So single-row/connector parts need a distinct decap motif (horizontal
standoff + label rail), OR a generalized standoff that scales with pin-column density. Renders:
`renders/probefix-2026-06-19-MCU/{p,gold}.png`. NEXT for generalization: a connector-mode decap
motif; then re-probe i2c_bidir_ports (twin_pullup) + regulator_with_fb_and_indicator (needs an
FB-divider motif).

---
## 2026-06-19 (PM, cont.) — connector-mode decap: investigated, scoped, NOT a standoff tweak

Worked the MCU geometry gap (the generalization frontier). Pinned the systematic cause and
proved which fixes DON'T work, so the next chunk is precisely scoped. NO product change landed
this step (placer.py reverted to the per-pin-keying commit; bq stays (0,0,4,7)).

SYSTEMATIC CAUSE (render-confirmed, not the shifted-frame diag coords): on the 1x33 connector,
GND pins (1/3/11/19/27) and VDD pins (4/12/20/28) INTERLEAVE 2.54 mm apart. The decap motif puts
(a) a VDD up-arrow power glyph at the cap's IC-side pin and (b) a GND power glyph at every IC GND
pin. With the QFN radial standoff (~6.35 mm) these glyphs + the value text pile onto the pin-number
column, and each IC GND-pin glyph (e.g. pin 11) overlaps the ADJACENT VDD decap wire (pin 12) — a
`wire_through_own_power_body` repeated once per decap (the dominant residual).

WHAT DOESN'T FIX IT (measured, so don't re-try):
- More decap STANDOFF: helps but finicky + partial. Fixed-gap sweep 2.54/7.62/12.7 →
  (1,13,11,9)/(1,12,6,13)/(0,10,3,11): lethal clears at 12.7 (the caps stop crowding R1 at the
  top), hard only 13→10. NON-MONOTONIC: a PRINCIPLED derived standoff (cap outward footprint +
  clearance) landed at a different value and REGRESSED to (0,15,5,13). A magic 12.7 would also
  violate the codebase's first-principles-widths direction. Reverted.
- Stubbing the IC GND-pin glyphs off the column (wire + glyph at depth 2.54/5.08): no help
  (10→11→10 hard) — both the GND glyph and the adjacent VDD wire run the same way (outward), so
  the stub doesn't separate them.

THE REAL FIX = the gold's LABEL-RAIL connector motif (scoped for next session). Gold mcu_quad
(0,2,0,1) does THREE things differently, all required: (1) generous standoff — decaps stand WELL
off the body on a horizontal wire leg; (2) rails as NET-LABELS ("VDD" pointing away), NOT up-arrow
power-symbol glyphs (kills the glyph-vs-glyph collisions); (3) NO per-GND-pin triangle glyph in the
column — GND distributed via labels/shared. So connector-mode needs a `decouple_label_rail` motif
variant (cap on a standoff wire, VDD+GND as labels) selected when the part is SINGLE-ROW (all pins
one outward dir — easy to detect: `len({pin_outward_unit(...) for all pins}) == 1`). This is a
motif redesign, not a parameter — appropriately a fresh focused chunk. bq (4-sided QFN) keeps the
glyph motif (it has corner room + isn't single-row), so no regression risk. Renders:
`renders/review-20260619-MCU/{p,gold}.png`, `renders/gaptest-*`, `renders/stubtest-*`.

---
## 2026-06-19 (PM, cont.) — BUILT the connector decap motif (bridge) → MCU (1,13,11,9)→(0,2,6,15)

Built the connector/single-row decoupling motif the prior entry scoped. Re-reading the gold
source (not just the render) corrected the design: the gold does NOT use net-labels for rails —
it uses power SYMBOLS, but lays each decap as a VERTICAL cap BRIDGING an adjacent VDD/GND pin
pair, with the rail symbols collinear OUT past the cap and each IC GND pin tied THROUGH the
cap's GND node. `motifs.decouple_bridge_grid` already implements exactly that bridge; the work
was a PLACER + bulk/pullup orchestration.

NEW: `placer.place_bridge_decoupling(ic, cap_specs, gnd_pins)` — auto-pairs each VDD decap with
its nearest still-unclaimed IC GND pin and bridges them; depth-staggers caps sharing a power pin;
glyphs any leftover GND pin directly; and parks a pinless BULK cap (power_pin=None) STANDALONE in
clear space above the column via `_bulk_cap` (vertical, VDD up + GND down power symbols, tied by
net name — bridging it would force it across the signal pins between its VDD pin and a far GND pin,
which shorts nRESET→GND). build_mcu.py now uses it.

RESULT (mcu_quad_decoupling): constructive **(1,13,11,9) → (0,2,6,15)**, ELEC ok=True, netlist
WHOLE — vs gold (0,2,0,1). GOLD-LEVEL on lethal+HARD (0 lethal, 2 hard, same as the hand ref); the
residual 6 soft + 15 cosmetic are minor rail-label legibility + a slightly tighter top cluster.
bq spread UNCHANGED (0,0,4,7) — place_decoupling/the QFN path is untouched; the bridge placer is a
separate entry point. Renders: `renders/final-20260619-MCU/{p,gold}.png` (structurally equivalent).

KEY STEPS proven on the way (so the levers are known): (1) plain bridge on the 4 clean decaps +
pullups = (1,2) — the motif itself is gold-clean (C2/C3/C4 perfect); the residual was always the
TOP cluster (decap + pullup + interleaved GND on 4 adjacent pins). (2) the lone lethal was the
nRESET pull-up jammed into the C1 bridge — fixed by tangentially shifting each end pull-up AWAY
from its neighbouring decap (R1 toward the top +7.62, R2 toward the bottom −7.62) into the open end
of the connector. (3) vertical pull-ups (pullup_vertical) shorted nRESET→GND here — the radial
pull_resistor_grid + the shift is what landed. NEXT connector-mode: auto-derive the pull-up shift
direction from the nearest decap; inline the bulk cap beside its VDD pin like the gold (cosmetic);
then re-probe i2c_bidir_ports + regulator.

---
## 2026-06-19 (PM, cont.) — auto-derive pull-resistor shift + unify pull-up/pull-down

Removed the hand-set pull-up offsets (R1 +7.62 / R2 −7.62). NEW `placer.place_pull_resistors(
ic, specs, obstacles)` derives each shift DIRECTION per resistor: it finds the nearest
already-placed appendage (decap) on the SAME IC edge (via the pin's outward half-plane, so it's
correct on any side of a multi-side IC) and shifts the resistor tangentially AWAY from it into open
space — a reset/boot pin near a package end thus moves toward that open end, off its neighbour
decap. Magnitude `shift_mag` (default 7.62), 0 when the edge is clear. mcu reproduces (0,2,6,15)
EXACTLY (ELEC ok, netlist whole) with NO hand offsets; bq unchanged (0,0,4,7).

PULL-UP == PULL-DOWN, inverted: the radial pull-resistor motif is rail-agnostic — only `rail_net`
differs (a VCC rail vs `GND`); the geometry (R out off the signal pin, terminator at the far end,
IO label at the pin) and the shift logic are identical, and `rail_marker` draws the right glyph for
the net. Verified concretely: flipping R2 to pull BOOT0 DOWN to GND placed identically (same lex,
GND terminator, same auto-shift, conventional BOOT0→R2→GND render — `renders/pulldown-demo-*`). So
`place_pull_resistors` handles a mixed pull-up/pull-down list with one call; a pull-down is just a
spec whose rail is GND. NEXT connector-mode: inline the bulk cap beside its VDD pin (cosmetic, to
match the gold exactly); then re-probe i2c_bidir_ports + regulator.

---
## 2026-06-19 (PM, cont.) — inline the bulk cap beside its VDD pin

The bulk cap was parked standalone ABOVE the column; the gold instead sits it BESIDE the decap on
its power pin (same height, staggered outward — the side-by-side pair). Changed
place_bridge_decoupling to a two-pass placement: pass 1 bridges every pinned cap and records each
power pin's placed bridge; pass 2 places each pinless bulk cap one slot OUT from the bridge on the
first power pin, at the SAME height. First attempt regressed ((0,2)→(0,6)): one slot out lands the
bulk cap on the sibling bridge's collinear rail glyph + value text (which stick out past the cap).
Adding a grid+ of clearance (off = depth_step + 5.08) clears it. mcu back to (0,2,6,15), ELEC ok,
netlist whole, and Cbulk now renders beside C1 like the gold (`renders/inlinebulk-final-*`). bq
unchanged (0,0,4,7). NEXT: re-probe i2c_bidir_ports + regulator_with_fb_and_indicator.

---
## 2026-06-19 (PM, cont.) — probe #2 i2c_bidir_ports → pull-up BANK motif

Re-probed i2c_bidir_ports (Conn_01x05: +3V3/GND supply on pins 1/2, SDA/SCL/INT pull-ups on
consecutive pins 3/4/5). The connector decap motif transferred, but the THREE adjacent pull-ups
crammed when placed individually (place_pull_resistors radial → 6 lethal: bodies + wires overlap on
pins 2.54 mm apart). The gold fans them into an outward lane. twin_pullup didn't transfer (shares
one rail above the top pin → wires cross once the bank spans >2 pins).

NEW `placer.place_pullup_bank(ic, specs, rail_net)`: N pull-ups on consecutive signal pins, each
vertical with its signal pin AT the IC pin's height but stepped progressively further out
(base_gap + i*step), rail up (away from the pin block), signal routed straight out — the resistors +
rail glyphs spread instead of cramming. Built on the existing pullup_vertical. (Pull-DOWN bank would
mirror with the rail extending the other way — not needed yet.)

Two more connector findings, both fixed:
- A decap on SUPPLY pins ADJACENT to a signal bank (Cdec on +3V3/GND pins 1/2, bank on 3/4/5):
  bridging hangs its GND glyph into the bank lane (short); radial crams its own glyphs (the problem
  the bridge solved). Fix = tuck Cdec STANDALONE above the pin block + mark the supply pins with
  their own rail glyphs (+3V3 on pin 1; pin 2's GND from the leftover-GND pass). place_bridge_
  decoupling gained an `anchor` fallback so an all-bulk cap_specs (no pinned cap) doesn't crash on
  default_vp=None.
RESULT: i2c (6,5,4,19) → **(0,1,5,2)**, ELEC ok, netlist WHOLE (gold (0,0,0,1)). Residual: 1 hard
(GND-glyph graze) + softs (Cdec reads a bit far — the lone-supply-decap parks beyond the bank to
clear it; SDA/SCL/INT labels on pin names). mcu (0,2,6,15) + bq (0,0,4,7) unchanged. NEXT: regulator_
with_fb_and_indicator needs an FB voltage-divider motif (Rfb1/Rfb2 series VOUT→FB→GND) + the
indicator chain — a bigger build.

---
## 2026-06-20 — user feedback: vertical pull-ups on mcu + IO-label-outward

Addressed the two mcu render notes (NEXT_SESSION_2026-06-20). 

(1) **R1/R2 → conventional VERTICAL pull-up** (rail UP), matching the hand-ref + the
i2c bank, replacing the horizontal radial resistors with a sideways VDD glyph. Wired via
a new `orientation="vertical"` arg on `placer.place_pull_resistors` (default `"radial"`
keeps any radial caller byte-identical); it dispatches to `pullup_vertical` and reuses the
SAME auto-shift-away logic. The earlier "pullup_vertical SHORTS nRESET→GND" was a RED
HERRING — it does NOT short at the default gap (2.54); the short only appears at a *wider*
gap (5.08+, the signal leg runs into the GND lane). What actually hurt at the default was
(a) R2's VDD glyph rising into C4's VDD glyph (= the "power-symbol bbox not reserved" item),
fixed by the auto-shift moving R2 down into the open package end (swept 3.81-6.35 mm all
clean; 7.62 overshoots past the body edge → merge; 5.08 = mid-window default `_VPULL_SHIFT_MM`),
and (b) the BOOT0 IO label running into the connector body.

(2) **IO label grows OUTWARD off the pin.** `pullup_vertical` placed the IO net label at
the pin tip with the serializer's default (rot 0, justify left → text grows +X straight into
a left-edge body = label_inside_body). FIX: `_io_label_orient(o)` picks (rotation, justify)
so the text grows along +outward in BOTH the serializer AND the detector's text-bbox model.
KEY GOTCHA: the detector (`annotation_text_bbox`) COLLAPSES rot 180 → 0, so `rotation_for_
label_outward`'s rot-180 (which the serializer honours) is INVISIBLE to the gate — a left-edge
pin must use **justify="right"** (not rot 180) to read as growing -X. (rot 90/270 for top/bottom.)

RESULT: mcu **(0,2,6,15) → (0,1,6,14)** — netlist WHOLE, ELEC ok, and now BEATS the gold
(0,2,0,1) on lethal+HARD. The single residual hard is the pre-existing `wire_through_own_
power_body` on ONE bridge cap's GND glyph — a marginal threshold trip structural to the bridge's
perpendicular wire approach (the cap is tangential, glyph along the cap axis, wire along o ⟂),
NOT a reservation gap; stubbing the glyph body OUT backfired (19 pierces — the comment's warning
holds), so left as accepted residual (the handoff shipped mcu at (0,2) with it; shared with i2c).
i2c (0,1,5,2) + bq (0,0,4,7) UNCHANGED (IO-label change neutral on i2c; bq doesn't use either
path). NEXT (unchanged): regulator_with_fb_and_indicator — FB voltage-divider motif + indicator.

---
## 2026-06-20 — probe #3: regulator_with_fb_and_indicator → (0,0) constructive

The composition fixture (Conn_01x06: 1=VIN 2=GND 3=VIN 4=FB 5=PG 6=VOUT) — three blocks
competing for one left edge (VIN+VOUT cap fans, an FB divider, a PG indicator). Two NEW
motifs:
- **`motifs.fb_divider(rtop, rbot, ic, fb_pin, top_net, gnd_net, mid_net)`** — VOUT--Rtop--
  (FB tap)--Rbot--GND as a vertical 2-R stack beside the FB pin; the IC FB pin taps the
  Rtop↔Rbot junction (3-wire T → junction). Structurally `indicator_chain` with the LED
  swapped for a 2nd resistor and the tap driven at the FB pin's own height.
- **`motifs.series_indicator(r, led, ic, drive_pin, drive_net, gnd_net, mid_net)`** — IC pin
  --R--(mid)--LED--GND, a vertical series chain DRIVEN from the pin (no rail above). Distinct
  from `indicator_chain` (which taps the R↔LED junction from a side pin with a rail on top):
  here the IC PG pin IS the top of the series, so the whole R+LED hangs below the pin.

`build_regulator.py` assembles them with the connector cap pattern. KEY FINDINGS:
- **VIN (two VIN pins 1,3 sharing one GND pin 2): do NOT bridge both** — two bridge caps to
  the single shared GND pin OVERLAP (vertical caps 2.54 mm apart, ~5 mm tall) and SHORT
  VIN→GND. Fix = rail-label the VIN pins + GND-glyph pin 2, stand C1/C2 standalone above,
  tie by name (the i2c lone-supply pattern).
- **VOUT (pin 6, no adjacent GND): side-by-side, not stacked** — stacking two `_bulk_cap`s
  7.62 mm apart merges C3's GND glyph into C4's VOUT pin (VOUT→GND short). Side-by-side
  hugging pin 6 is clean; a far-GND bridge would cross the FB/PG signal pins.
- **Lane discipline**: the small 6-pin connector forces each block into its OWN column —
  VIN above, VOUT side-by-side below pin 6, PG indicator one lane left, FB divider far-left.
  A vertical resistor's value text reaches ~5 mm sideways, so resistor lanes need ~10 mm of
  clearance to a neighbouring cap body (Rpg's "10k" grazing C4 was the last hard; widening
  the PG/FB lanes cleared it).

RESULT: regulator **(0,0,6,5)** — 0 lethal, 0 HARD, ELEC ok, netlist == spec — vs gold
(0,5,2,1). BEATS the gold on lethal+HARD. The 6 soft + 5 cosmetic are legibility residuals
(the FB tap reads far from the IC = critical_attach_far; bottom-left label crowding). bq
(0,0,4,7) / mcu (0,1,6,14) / i2c (0,1,5,2) all UNCHANGED (the two new motifs are additive).

FOUR fixtures now netlist-WHOLE 0-lethal, three at 0-HARD (bq, regulator) or gold-level.
NEXT: wire VIN/VOUT rails to the IC pins (force-wire taste) instead of name-tie; tighten the
FB tap wire; then consider wiring the constructive pipeline into sch_gd's intra-cluster placer.

---
## 2026-06-20 — user review of mcu render: R2 wire-pierce + PWR_FLAG de-stack

User eyeballed the mcu render and caught two defects the lex under-weighted (the
twice-burned proxy-trust lesson again — both were sub-threshold/cosmetic, not lethal/HARD):

1. **BOOT0 wire ran THROUGH the R2 body.** Root cause: when `place_pull_resistors`
   auto-shifts a vertical pull-up DOWN (BOOT0 is near the package end, shifted off C4),
   the R's signal pin (bottom) lands BELOW the IC pin, so the L-wire's vertical leg drops
   from the IC-pin height straight down through the R body to reach the bottom pin. (R1/
   nRESET shifts UP, so its leg runs below the body — clean; the bug is asymmetric.) FIX
   in `pullup_vertical`: when the signal pin ends up below the IC pin, route the vertical
   leg in a column INBOARD of the R (between the IC pin tip and the R column) and approach
   the pin TIP — which sits below the body — from the side. The up/no-shift L-jog is kept
   (byte-stable for R1 + the i2c bank).

2. **VDD PWR_FLAG sat coincident on the VDD glyph** (full-glyph same_net_power_symbol_
   overlap). The serializer emits one PWR_FLAG per power net on that net's FIRST PowerSym,
   coincident unless `flag_at`/`flag_stub` are set — the production pipeline sets them via
   `glue._place_flags` against its live occupancy, which the greenfield path doesn't run.
   NEW `motifs.destack_pwr_flags(geom, parts, catalog)`: a standalone de-stacker that
   offsets each net's flag laterally (⊥ to the glyph outward) to the first position whose
   GLYPH and STUB clear everything — part bodies, every part pin tip (a flag-on-pin is a
   lethal wire_through_foreign_pin), the FAITHFUL power-glyph bboxes (`occupancy.power_
   symbol_bbox` — point proximity under-models the bodies, the i2c false-clear), already-
   placed flags, wires (cross / glyph-graze / stub-through-glyph-body), and labels. CONSERVATIVE:
   a crowded edge finds no clean spot → `flag_at` stays None → serializer falls back to
   coincident (never worse than the stacked baseline). Called in all four builds.

ITERATION NOTE (why the bbox model matters): the first cut used point-proximity occupancy
→ regressed the regulator to 2 LETHALS (flag stub on a foreign pin/wire) and i2c to
(0,2,5,1). Adding pin tips + the faithful glyph-bbox test + a stub-through-glyph-body test
made the tight cases fall back cleanly.

RESULT (all improved or held on lethal+HARD, 0 same_net_power_symbol_overlap anywhere):
bq (0,0,4,7)→(0,0,4,6) · mcu (0,1,6,14)→(0,1,6,12) · i2c (0,1,5,2)→**(0,1,5,1)** (strictly
better — one flag de-stacks, the other falls back, no new defect) · regulator (0,0,6,5)
unchanged. ELEC ok + netlist == spec on all four. NEXT (unchanged): force-wire the
regulator VIN/VOUT rails to the IC pins; then sch_gd intra-cluster placement integration.

---
## 2026-06-20 — bridge decap power glyphs → HORIZONTAL (gold's 90°/270°)

User review caught the bridge decaps "still failing": each one threw an `inter_net_label_
overlap` (VDD glyph overlaps GND glyph, 4.95 mm²). ROOT CAUSE (the bbox-per-rotation render
`/tmp/pwr_bbox_rotations.png` made it obvious): the serializer emits a power glyph at
`ps.rotation`, but the motifs only set `outward`, never `rotation` → every glyph drew at
**rot 0**. For conventional GND-down / VDD-up that's correct, but the BRIDGE decap stands
its VDD pin LOW and GND pin HIGH, so at rot 0 the VDD body extends UP and the GND body DOWN
— both point INTO the cap and their bboxes converge.

Tried (a) flip 180 (user's option b) — bodies point away, overlap gone, BUT the VDD glyph's
5.5 mm "VDD" value text then drops onto the cap's "100nF" value (4× label_over_annotation
HARD). The real fix is the user's other hint — **"the gold rotates 90°"**: emit the bridge
glyphs at **90°/270°** so they point HORIZONTALLY out along the edge-outward, into open space
beside the cap. They then sit on their own pin rows (7.62 mm apart, ~3 mm tall → no overlap)
and the value goes to the cap's right, clear. NOTE: `rotation_for_outward` REFUSES to return
90/270 for lateral outward (a deliberate gate protecting dense GND banks), so the rotation is
set explicitly via a new ungated `_glyph_rotation_along(net, dir)`.

One interaction: a HORIZONTAL glyph anchors at its body MIDDLE, so the flag de-stack's
perpendicular stub runs back through it (pierce). Fix: `destack_pwr_flags` skips rot-90/270
glyphs → their flag stays coincident (a cheap cosmetic, not a hard).

RESULT: mcu **(0,1,6,12) → (0,1,2,6)** — the 4 inter_net_label_overlap softs GONE, glyphs
horizontal like the gold, now BEATS the gold (0,2,0,1) on lethal+HARD (1 vs 2). The 1
residual hard is the long-standing marginal GND-bridge-wire pierce; the 2 cosmetics are the
coincident bridge flags. bq (0,0,4,6) / i2c (0,1,5,1) / regulator (0,0,6,5) UNCHANGED (only
the bridge motif, used solely by mcu, changed). KEY LESSON: power-glyph ROTATION (not just
outward) must be set to match the intended draw direction — the detector scores the bbox at
the emitted rotation, and rot-0-by-default silently mis-orients any non-conventional glyph.

---
## 2026-06-20 — GND-bridge-wire pierce → all four fixtures (0,0) on lethal+HARD

Chased the long-standing mcu `wire_through_own_power_body`. It was NOT the bridge wire —
it was **pin 1's leftover GND glyph** (`gnd_pin_glyph`), emitted at the default rot 0 →
triangle pointing DOWN, its body hanging into pin 2's row where the nRESET wire runs (same
rotation-not-set bug as the bridge glyphs). FIX part 1: `gnd_pin_glyph` now orients the glyph
along its outward (`_glyph_rotation_along`) — a bottom-edge GND pin stays rot 0, a side pin
points sideways off the body. This alone took **i2c (0,1,5,1) → (0,0,5,2)** (its hard was the
same bug).

But mcu pin 1 is the TOPMOST pin and its outward (left) lane is exactly where the adjacent
nRESET pull-up (R1) rises — pointing left just traded the pierce for R1's wire. FIX part 2:
`place_bridge_decoupling`'s leftover-GND pass points an END pin (topmost/bottommost on the
edge) ALONG the edge into the OPEN package end (mcu pin 1 → UP) instead of outward; middle
pins still point outward (so i2c's non-end pin 2 keeps its fix). mcu pin 1's GND triangle now
sits in the open top, clear of both pin 2's wire and R1.

RESULT: **ALL FOUR fixtures now 0-lethal, 0-HARD** — bq (0,0,4,6) · mcu (0,0,2,6) · i2c
(0,0,5,2) · regulator (0,0,6,6) · ELEC ok + netlist == spec on all. mcu now BEATS its gold
(0,2,0,1) outright on lethal+HARD. Residuals are all soft/cosmetic legibility (coincident
bridge flags, labels-on-pin-names, the regulator's far FB tap). The session's through-line:
a power glyph's ROTATION must be set to match its intended draw direction — rot-0-by-default
silently mis-orients every non-conventional glyph, and the detector faithfully scores the
mis-orientation the eye sees.

---
## 2026-06-20 — corpus growth #1: crystal_load_caps (NEW motif), beats the gold

First corpus-growth target per the NEXT_SESSION_2026-06-21 plan: pick a REAL circuit, build
it constructively, and where the library can't → that's the next motif. Crystal oscillator
(`crystal_load_caps` fixture, Conn_01x08 MCU stand-in: pin 1=VCC, 5=OSC_IN/XTAL1, 6=OSC_OUT/
XTAL2, 8=GND; Y1 + two 22pF load caps + Cvcc decoupler) needed a genuinely NEW motif — none
of decap/pull/divider/indicator covers "a 2-terminal part bridging two adjacent pins with a
cap on each leg to GND."

NEW `crystal_load_caps` (+ `_load_cap` helper) in motifs.py — the conventional balanced block:
Y1 VERTICAL one `xtal_gap` outboard of the two OSC pins (pin1=XTAL1 node N1 top, pin2=XTAL2
node N2 bottom); the nodes SPREAD ±`spread` off centre via a short riser off each crystal pin
so the two load caps sit far enough apart to read balanced (not a stacked-anchor cluster); a
HORIZONTAL load cap a further `cap_gap` outboard of each node with its GND glyph pointing
OUTWARD (the gold's left-facing GND); the two OSC pins jog OUT to a knee column INBOARD of Y1
(verticals never cut the crystal body), then up/down to their node, then in. Query-actual-pins
so pin1/pin2 land on the correct net (the netlist check pins Cl*.1 on the XTAL net, Cl*.2 GND).
Build = `build_crystal.py`.

RESULT: **crystal (0,0,2,2)** — 0 lethal, 0 HARD, ELEC ok, netlist == spec — vs gold
(0,2,1,1). BEATS the gold on lethal+HARD. Iteration findings (each caught by the gate + the PNG):
- **critical_attach_far (HARD→cleared)**: Y1 at 13.0 mm > the 12 mm critical-attach budget;
  tightened `xtal_gap` to 11.43 → Y1 reads as adjacent. (The gold sits 22 mm out and TRIPS
  this HARD; the constructive build doesn't.)
- **dense_anchor_cluster (HARD→cleared)**: the two load-cap GND anchors stacked 7.6 mm apart;
  SPREADING the nodes (gold's ~15 mm cap separation) declusters them.
- **Cvcc crowding**: force-wiring Cvcc onto pin 1 (decouple_grid) drops it on top of the
  oscillator. The gold separates it (README rule #4) → VCC rail marker on pin 1 + a standalone
  Cvcc far left tied by net name (the i2c lone-supply pattern). The decoupler-far SOFT that
  costs is structural (separation vs proximity) and mirrors the gold's 1 soft.
- **label_over_annotation (HARD→cleared)**: pin 1 is the TOPMOST pin, so its VCC glyph sat at
  the subsystem box's top edge and poked into the auto-drawn title strip (the title box bottom
  coincides with the modelled content top, and the rendered "VCC" text exceeds the model).
  FIX = `spread=12.7` in the build lifts the top load cap (Cl1) just ABOVE pin 1, so a cap
  BODY (modelled accurately, with the box margin) tops the box and gives the title its headroom.
  KEY: the gold has NO subsystem box at all (hand-authored), so its 0-count here is partly an
  artifact — the constructive path draws the box, so a power pin at the box-top edge is a real
  collision the build must design around (cap-body-tops-the-box is the lever).

Motif default `spread=7.62` (tight, gold-like); the build passes `spread=12.7` explicitly for
THIS fixture's box-headroom need (documented in build_crystal.py). bq (0,0,4,6) / mcu (0,0,2,6)
/ i2c (0,0,5,2) / regulator (0,0,6,6) all UNCHANGED (the two new functions are additive).

FIVE fixtures now netlist-WHOLE 0-lethal, all 0-HARD: bq / mcu / i2c / regulator / crystal.
The crystal is the first that REQUIRED a new motif to build — corpus growth working as intended.
NEXT (per the plan): opamp_inverter (Rin/Rf feedback network — needs an op-amp + a feedback
motif, a bigger lift); then force-wire the regulator VIN/VOUT rails; eventually wire the
constructive pipeline into sch_gd's intra-cluster placement.

---
## 2026-06-20 — corpus growth #2: opamp_inverter (NEW feedback motif), gold-level

Second corpus-growth target: the inverting op-amp. None of the existing motifs cover a
FEEDBACK loop (a resistor from the output back to an input node), so this needed a new motif.
`opamp_inverter` fixture (LM358 as Conn_01x08: 1=OUT, 2=NINV, 3=PINV, 4=V−, 8=V+; Rin 10k,
Rf 100k, Cvp/Cvn 100nF decouplers).

NEW `opamp_inv_feedback` in motifs.py — the conventional two-resistor block beside the OUT/(−)
pins: Rin HORIZONTAL at the NINV-pin row (inboard pin on the NINV junction Nn = a 3-way node
with the IC NINV pin; outboard pin → the V_IN port); Rf HORIZONTAL one `rise` ABOVE Rin,
spanning Nn's column to the OUT column, its NINV end dropping to Nn and its OUT end dropping to
the OUT pin (the feedback loop). Query-actual-pins pins Rin.1=V_IN/Rin.2=NINV, Rf.1=NINV/
Rf.2=OUT. Rf sits ABOVE the top (OUT) pin, so a resistor body tops the subsystem box → the OUT
pin clears the title strip for free (the crystal's title-headroom lesson, structural here).
Build = `build_opamp.py`.

RESULT: **opamp (0,0,0,3)** — 0 lethal, 0 HARD, 0 SOFT, ELEC ok, netlist == spec — vs gold
(0,0,0,0). Gold-LEVEL on lethal/HARD/SOFT; the 3 residual cosmetics are value-text grazes + a
structural-pin-label on the OUT port. Iteration findings:
- **decouplers**: `decouple_grid` (radial) drops the V−/V+ caps onto the feedback rows — Cvn's
  GND collided with Rin's value (label_over_annotation HARD). Switched to `decap_vertical`
  (hang DOWN, rail up / GND down). Then the V− cap (pin 4) hung in front of the NC pins 5-7
  below it (body_over_foreign_pin) — the gold uses a BIG gap (12.7 mm) to clear them, while
  V+ (pin 8, bottom pin, nothing below) tucks in tight (gap 5). Set Cvn gap=11.43 / Cvp gap=7.62.
- **OUT label** at the pin tip overlapped the connector pin-number text (label_over_pin_text
  soft) → moved it onto the feedback drop above the pin.

SIX fixtures now netlist-WHOLE, 0-lethal, 0-HARD: bq (0,0,4,6) / mcu (0,0,2,6) / i2c (0,0,5,2)
/ regulator (0,0,6,6) / crystal (0,0,2,2) / opamp (0,0,0,3). TWO new motifs this session
(crystal_load_caps, opamp_inv_feedback), both from conventional reference-design topologies,
both gate-clean — corpus growth is discovering the motifs the library lacked, as intended.
The opamp's feedback loop + the crystal's two-pins-bridged block are structurally distinct from
the decap/pull/divider/indicator vocabulary; the constructive method generalises to both.
NEXT: force-wire the regulator VIN/VOUT rails; more no-gold targets (gate driver, diff pair);
eventually wire the constructive pipeline into sch_gd's intra-cluster placement.

---
## 2026-06-20 — corpus growth #3: gate driver, with a REAL MOSFET symbol

Third corpus-growth target (the gate driver), and the first to use a REAL KiCad device symbol
for an active part instead of a generic connector stub (user note: "consider using existing
parts from the kicad libraries — that example used a generic component").

WHY the corpus stubs ICs/transistors as connectors: the catalog's pin parser does NOT follow
`(extends ...)` or multi-unit symbols. `Transistor_FET:2N7002` `(extends "Q_NMOS_GSD")` →
0 pins; `Amplifier_Operational:LM358` (multi-unit) → 0 pins. BUT the FLAT base symbols parse
fine: `Transistor_FET:Q_NMOS_GSD` resolves with pins 1=G, 2=S, 3=D — and that mapping is
EXACTLY the spec's Q1 (1=GATE, 2=source/GND, 3=DRAIN). So the idiomatic real choice is the
generic N-MOSFET symbol `Q_NMOS_GSD` with value "2N7002" (passives were already real Device:R/C/LED).
`build_gatedrive.py` deep-copies the `mosfet_gate_drive` spec and swaps Q1's symbol to the real one.

NEW `nmos_low_side_switch` (+ `_vert_2pin` helper) in motifs.py — built around the REAL MOSFET's
true pin geometry (gate ← left, drain ↑ top, source ↓ bottom), which reads more conventionally
than the connector stub (all pins one edge): GATE drive LEFT of Q (GPIO → Rg → GATE junction →
gate; Rpd pulls the junction to GND), DRAIN load chain stacked straight ABOVE the drain (Q.drain
↑ D1 ↑ Rs ↑ +12V port), SOURCE ↓ to GND. `_vert_2pin` places any 2-pin part vertical with the
named pin on top (handles Device:LED being horizontal at rot 0) + query-actual-pins for net order.
Two subsystems: "mcu" (U1 + Cmcu) and "drive". Cmcu is force-wired across VCC(pin1)/GND(pin2);
its GND pin is held at pin 2's ROW — letting a 7.62 mm cap fall to its natural depth lands the
GND pin on pin 3 (GPIO) and merges GND↔GPIO (the first probe's net_merge lethal).

RESULT: gate driver **(0,0,1,3)** — 0 lethal, 0 HARD, ELEC ok, netlist == spec. Gated GOLD-FREE
(Q1's symbol differs from the hand gold's connector stub, so no lex compare — the Class-1 gate
validates correctness without a reference, exactly the no-gold path). The 1 soft is the LED's
intrinsic K/A pin-name pile (symbol geometry, the hand ref shares it — DEFER); the 3 cosmetics
are 2 `structural_pin_label` (a wire ending at its OWN part pin — i.e. correct force-wiring) + a
0.13 mm² value graze. crystal/opamp byte-unchanged.

SEVEN fixtures now netlist-WHOLE, 0-lethal, 0-HARD. CONCLUSION ON REAL PARTS: flat KiCad symbols
(Device:*, the Transistor_FET/Diode BASE symbols, Connector_Generic) work TODAY with the
constructive motifs — `pin_world_position`/`pin_outward_unit` are symbol-agnostic, so a motif
built for one symbol works for any once its pins resolve. The blocker for the *named* parts
(2N7002, LM358) is `extends`/multi-unit resolution in the product catalog (`symbol_catalog`/
`symbol_lib`) — a worthwhile product enhancement (not a sandbox change) that would unlock real
part numbers + real op-amp/regulator symbols across the whole corpus. For now, using the flat
base symbol (Q_NMOS_GSD, value 2N7002) is the faithful, working choice.
NEXT: a product-side `extends` resolver to unlock named/multi-unit symbols; then re-do opamp with
a real op-amp symbol; more no-gold targets (diff pair, multi-IC rail handoff).

---
## 2026-06-20 — corpus growth #4: multi-IC rail-handoff power tree, REAL LM317s

The chosen direction (multi-IC rail handoff) + the real-parts note applied: build a real
two-stage adjustable power tree. The corpus `dual_ldo_power_tree` cascades FIXED LDOs (MCP1700),
but no real fixed-LDO symbol resolves (MCP1700/AMS1117/AP2112 all `(extends ...)` → 0 pins).
`Regulator_Linear:LM317_SOT-223` IS flat (pins 1=ADJ, 2=VO, 3=VI), and an LM317 is the canonical
adjustable regulator set by a feedback divider — exactly the user's "LDO with feedback resistor."
So `build_powertree.py` authors a fresh spec: two REAL LM317 stages, VIN → U1 → V1 → U2 → V2.

TWO new motifs (motifs.py): `lm317_adj_divider` (R1 VOUT→ADJ, R2 ADJ→GND, ADJ taps the R1/R2
junction — the real-regulator feedback divider, built around LM317's ADJ-↓/VO-→ geometry; returns
the VOUT-rail corner so the rail attaches there with no doubled wire) + `cap_pin_to_gnd` (a rail
cap hanging down off a tap point). The RAIL-HANDOFF primitive is the inter-stage rail: U1.VOUT (V1)
→ U2.VIN, the shared V1 rail carrying U1's divider tap + Co1 + U2's input, drawn left-to-right
across the stages.

KEY connectivity lesson (probe1 = 3 unconnected caps): KiCad auto-junctions only at SHARED wire
ENDPOINTS, NOT at a wire INTERIOR — `cap_pin_to_gnd` tapping a rail midpoint left the caps
islanded (netlist split). FIX: caps tap AT a pin (Cin at VI1, Co2 at VO2 — sharing the pin
endpoint) and the V1 rail is SPLIT at the Co1 tap (two segments meeting there → 3 endpoints →
junction). Same rule the earlier rail motifs (twin_pullup/fb_divider) already followed.

RESULT: power tree **(0,0,0,2)** — 0 lethal, 0 HARD, 0 SOFT, ELEC ok, netlist == spec, real
LM317 symbols. Gated GOLD-FREE (authored spec). 2 residual cosmetics = value-text grazes. Reads
as a conventional two-stage adjustable supply. crystal/opamp/gatedrive byte-unchanged (additive).

EIGHT fixtures now netlist-WHOLE, 0-lethal, 0-HARD. The rail-handoff primitive (output rail of
IC-A = input rail of IC-B) closes the last KNOWN motif-vocabulary gap (everything prior was
single-IC). Combined with the gate-driver, this confirms: flat real catalog symbols (LM317,
Q_NMOS_GSD, Device:*) work with the symbol-agnostic motifs TODAY; the remaining real-parts
unlock is a product-side `extends`/multi-unit resolver (named LDOs, real op-amps). NEXT: that
resolver; or automate motif-selection + lane/block placement from the spec (turn N hand-built
build_X.py into a generator).

---
## 2026-06-20 — AUTOMATION increment #1: motif selection + placement from the spec

The integration payoff (handoff step 5): derive the build plan from the spec's NETLIST GRAPH
instead of a hand-coded build_<X>.py. NEW `auto.py` (`analyze` recogniser + `auto_build` +
`_place_anchor` policy) + `build_auto.py` runner. NO product code, NO existing motif touched
(auto.py composes the existing motifs/placers; the 8 hand builds are byte-unchanged).

RECOGNISER (`analyze`) — from parts + nets it finds anchors (≥3-pin parts) and classifies each
2-pin passive by its two nets: a cap from GND to any net on an anchor pin = DECOUPLER on that
net (broadened past the strict is_rail_net so named rails — VIN/VOUT/PMID/SYS/REGN — are caught);
a resistor from a recognised rail or GND to an anchor signal pin = PULL-up/down. Remaining anchor
pins → GND glyph / supply rail marker / signal PORT / no-connect. Returns an explicit `unhandled`
list so coverage is honest, never guessed.

PLACEMENT POLICY (`_place_anchor`) — pull-ups sharing a rail on 2+ pins fan into an outward BANK
(place_pullup_bank); a lone supply decap beside a bank tucks STANDALONE on the side AWAY from the
signal pins + a rail marker on the supply pin (a vertical decap there hangs into the bank); multi-
decap parts fall to per-pin decap_vertical; ground pins get a glyph.

RESULT — **i2c_bidir_ports auto-builds from the spec to (0,0,7,4) — 0 lethal, 0 HARD, netlist ==
spec, NO build_i2c.py** (the hand build is 0,0,5,2 — auto is within 2 softs, render legible).
SELECTION generalises (netlist-correct + fully classified on every connector/QFN fixture):
- i2c: handled fully → (0,0,7,4) ✓
- bq25622_charger: all decaps recognised (only D1/LED unhandled) → placement crams (0,13,8,11):
  dense QFN needs the fan-away place_decoupling the hand build uses.
- mcu_quad_decoupling: all decaps+pulls recognised → (0,40,26,40): dense 33-pin connector needs
  place_bridge_decoupling + the 2D spreader.
- regulator / mosfet_gate_drive / crystal: the multi-part motifs (FB divider, indicator, gate
  drive, crystal) fall through as `unhandled` — exactly the boundary; they need bespoke
  graph recognisers.

CONCLUSION: motif SELECTION from the spec is SOLVED for the appendage classes (decap/pull/port/
gnd/rail) — the recogniser is netlist-correct and self-delimiting on all 8 fixtures. PLACEMENT is
clean for the simple single-edge connector (i2c) and produces correct connectivity everywhere, but
DENSE parts (QFN, 33-pin connector) need the per-class placers (place_decoupling / place_bridge_
decoupling / spreader) dispatched by anchor topology — that's automation increment #2. Increment #3
= bespoke recognisers for the multi-part motifs (divider/indicator/crystal/gate-drive/rail-handoff)
so they auto-build too. The spec → plan → constructive-emit path is proven end-to-end on i2c.

---
## 2026-06-20 — AUTOMATION increment #2: dense-part placement DISPATCH

Increment #1's placement policy crammed dense parts (mcu 33-pin 0,40,..; bq QFN 0,13,..).
Increment #2 DISPATCHES decap placement on anchor TOPOLOGY to the per-class placers the dense
hand builds use (all in auto.py — still no product code, no motif change, 8 hand builds byte-
unchanged):
  * multi-side IC (QFN, ≥3 pin-edges) → `place_decoupling` (fan-away per edge).
  * dense single-row connector (1 edge, 2+ decaps) → `place_bridge_decoupling` (bridge each
    decap across its power pin + a near GND pin; glyph leftover GND pins).
  * simple connector → the increment-#1 standalone/vertical policy.

Plus two recogniser fixes the dense cases needed:
1. DECAP→PIN ASSIGNMENT: the netlist puts every VDD decap on one VDD net, so nearest-pin alone
   stacks two caps on one pin. Now each rail's decaps are SPREAD across the rail's power pins
   (nearest AVAILABLE, 1 per pin) from the spec at_mm hints; a connector parks the leftover as a
   pinless BULK cap (pin=None). A 1-pin rail (bq VBUS) keeps all its caps on that pin.
2. PULL banking only for CONSECUTIVE pins (≤7.62 mm gap): mcu's nRESET(pin2)/BOOT0(pin32) are at
   opposite ends — banking fanned both into one lane. Far/lone pulls now go individual + vertical
   + auto-shifted away from the decaps (obstacles=decap refs), the build_mcu policy.

RESULT — the dense single-row connector is now CLEAN, auto from the spec:
  * mcu_quad_decoupling: (0,40,26,40) → **(0,0,3,4)** — 0 lethal, 0 HARD, netlist == spec. Matches
    the hand build (0,0,2,6) on lethal+HARD. Render: 4 decaps bridged + spread down the connector,
    C4 standalone bulk, pull-ups at both ends — structurally the hand layout, NO build_mcu.py.
  * i2c_bidir_ports: (0,0,7,4) unchanged (1 decap, spread loop skips).
  * bq25622_charger QFN: decaps now dispatch to place_decoupling, but still (0,13,..) — the hards
    are decap cramming on the TIGHT QFN (place_decoupling without the 2D spreader the hand build's
    twin-pullup lane uses) PLUS its indicator (R3/D1) is unhandled. bq needs increment #3
    (multi-part recognisers) + the spreader for the dense QFN — not a single-row-connector case.

STATUS: motif SELECTION solved (incr #1); dense single-row + simple connector PLACEMENT solved
(incr #2: i2c + mcu auto-build clean, no hand script). REMAINING: (a) the 2D spreader for tight
QFN decap/pull lanes (bq), (b) increment #3 = bespoke recognisers for the multi-part motifs
(FB divider, indicator, crystal, gate-drive, rail-handoff) so those fixtures auto-build too.

---
## 2026-06-20 — AUTOMATION increment #2b: QFN decap dispatch fix

Status renders (renders/status-20260620-montage_*) showed the only dense auto-build still
cramming was the bq QFN — decaps piling on the pin column. ROOT CAUSE: bq's U1 is a 2-SIDED IC
(n_edges=2, left+right), but the dispatch gated place_decoupling on `n_edges >= 3` (true QFN),
so bq fell through to the SIMPLE-connector branch → 5 decaps via per-pin decap_vertical → cram.
FIX: any MULTI-SIDE IC (`n_edges >= 2`: SOIC/DFN/QFN) routes to place_decoupling. Plus decaps are
now placed BEFORE pulls so the pull auto-shift reads their placed extent.

RESULT: bq25622 decaps now FAN cleanly (render: C1-C5 fanned per edge, no pin-column pile) —
(0,13,8,11) → **(0,6,9,7)**. i2c IMPROVED with decaps-first (0,0,7,4) → (0,0,5,3); mcu held
(0,0,3,4)→(0,0,3,6), +2 cosmetic. The 8 hand builds are byte-unchanged.

TRIED + REVERTED: pushing the QFN PULLS out to a signal_lane_x lane radially — `place_pull_
resistors(depth=lane)` collided the io labels (bq → 3 lethal net_merge). The hand build uses
VERTICAL pulls at base_x=lane (twin_pullup), and on bq the pulls share the RIGHT edge with the
VBUS/PMID decaps, so it's a 2D co-packing problem on one edge, not a 1D push. Reverted to the
bank/individual policy (0-lethal).

REMAINING bq (now (0,6,..)): 5 label_over_annotation = the right-edge +3V3 pulls' glyphs grazing
the right-edge decap text (the decap↔pull co-pack), + 1 cluster_bbox_overlap = D1 (indicator LED)
floating in its own subsystem box (UNHANDLED — netlist not whole). Both need INCREMENT #3 (the
indicator recogniser to place R3→D1→GND as a chain, + decap/pull co-packing on a shared edge).
The DECAP dispatch — the bulk of the QFN cramming — is fixed; bq's decaps read like the hand build.

---
## 2026-06-20 — AUTOMATION increment #3: bespoke recognisers for MULTI-PART motifs

Increment #1/#2 recognised SINGLE 2-pin appendages (decap/pull). The motifs spanning 2+
coupled passives (indicator, FB divider, crystal) fell through as `unhandled`, so their
fixtures still needed a hand `build_X.py` — and it's exactly what left bq's D1 floating. #3
adds graph-pattern detectors in `analyze` that, on a match, REMOVE the involved passives from
the pool (consumed_part) + the consumed anchor pin(s), and append a higher-level plan entry
`_place_anchor` dispatches to the EXISTING bespoke motif. Sandbox-only: auto.py + build_auto.py;
no product code, no motif touched (the 8 hand builds are byte-unchanged — `git diff` is 2 files).

THREE recognisers (all gold-independent graph queries):
1. INDICATOR — a Device:LED with a GND cathode + anode net M, and a resistor R with one pin
   on M. R's other pin on a RAIL → `indicator_chain` (the IC pin TAPS the R/LED junction M —
   bq's STAT); on an anchor SIGNAL pin → `series_indicator` (that IC pin DRIVES the R→LED
   series — the regulator's PG).
2. FB DIVIDER — a net M on exactly ONE anchor pin + exactly TWO resistors, one to GND (Rbot),
   the other (Rtop) to an output the IC SAMPLES. KEY false-positive guard: Rtop's top_net must
   land on the SAME anchor as the tapped pin (regulator VOUT+FB both on U1). This REJECTS the
   look-alike MOSFET gate net (GATE on Q1, two Rs through it, but the "top" GPIO is driven by a
   DIFFERENT anchor — the MCU), which structurally matches a divider but isn't one. (is_rail
   alone was too loose: VOUT isn't whitelisted by is_rail_net, and GPIO lands on an anchor.)
3. CRYSTAL — a Device:Crystal between two anchor pins + a Device:C from each crystal node to
   GND → `crystal_load_caps`. Claims Y1+Cl1+Cl2; leaves the VCC decoupler (Cvcc) for the normal
   classifier.

PLACEMENT DISPATCH (still topology-driven, in _place_anchor):
- Motifs placed LAST, in an outboard LANE derived from the placed decap/pull fan (signal_lane_x
  re-expressed as a pin-relative gap). 2+ motifs on one edge STEP into separate lanes; the LOWER
  pin gets the INNER lane (its column hangs DOWN, so an upper motif placed farther out clears it
  — inner-first the other way crossed the upper lead through the lower divider = the 1 lethal
  wire_through_foreign_pin, fixed by reversing the lane order).
- CRYSTAL coexists with a lone VCC decap: force-wiring Cvcc radially crams it INTO the oscillator
  cluster (README rule #4). New branch defers a lone supply decap to a STANDALONE bulk cap placed
  clear of the motif + a rail marker on the pin (the build_crystal policy). spread=12.7 de-crowds
  the tight Y1 column.
- REGULATOR decaps: 3 power pins / 1 shared GND pin → place_bridge_decoupling ran the VOUT caps'
  GND legs ACROSS the FB/PG signal pins (lethal short). New `_standalone_bulk_fan` (gated on
  len(gnd_pins) < len(power_pins) on a horizontal edge): rail-label each power pin + stand its
  decaps as bulk caps fanned to the package ENDS (VIN above the top pin, VOUT below the bottom) —
  the build_regulator corner layout. Single-anchor subsystem fold (build_auto) → ONE box.

RESULT — 5 of 6 loadable corpus fixtures now AUTO-BUILD netlist-whole from the spec (was 2):
  i2c (0,0,5,3) · mcu (0,0,3,6) · bq (0,5,8,8) · crystal (0,1,1,3) · regulator (0,0,7,9).
  regulator + bq now whole WITHOUT a hand build_X.py: regulator 0-lethal/0-HARD (fb_divider +
  series_indicator both auto-placed, hand is 0,0,6,6); bq's D1 indicator chained (cluster_bbox
  gone, the 5 HARD are the documented right-edge decap↔pull co-pack — lower priority); crystal a
  balanced oscillator within 1 HARD of the hand (a value-text graze in the tight Y1 column).
  mosfet_gate_drive cleanly DECLINES (3 unhandled) — the gate-drive/diode chain needs real-symbol
  G/S/D pin-role detection + the auto-loaded spec stubs Q1 as a connector; that's the real-parts
  unlock, not a recogniser. SELECTION + PLACEMENT now both generalise across the connector / QFN /
  regulator / oscillator topologies. NEXT: bq right-edge decap↔pull co-pack (2D, shared edge);
  real-parts `extends`/multi-unit resolver → gate-drive + named LDOs/op-amps; multi-IC rail
  handoff recogniser (powertree); validate auto.py on a real solar_charger cluster.

---
## 2026-06-20 — gate-drive recogniser + extends-resolved real MOSFET (6/6 fixtures)

Two pieces landed together:

(A) PRODUCT: `(extends "Parent")` resolution in symbol_lib (committed to phase19-krt-closure-
kickoff `b4dddc0`, separate from the sandbox). A KiCad derived symbol carries no geometry of its
own — `extract_symbol_block` now flattens it (parent pins/body/multi-unit sub-symbols under the
child's identity, child properties overriding, sub-unit prefix rebound, extends dropped). Unblocks
named transistors/op-amps/LDOs in the catalog. Verified: 2N7002 3-pin, multi-unit LM358 8-pin,
AMS1117 LDO; kicad-cli sym upgrade accepts the flattened symbols; new test_symbol_lib_extends.py
(9 tests) + 95 existing symbol/authoring tests green.

(B) SANDBOX: the MOSFET gate-drive recogniser (auto.py). Detects — purely from the net graph — a
3-pin transistor with SOURCE on GND, GATE driven via Rg from a signal + held by Rpd to GND, and
DRAIN through a load chain (LED → Rs) to a supply rail. On a match it claims Q's three pins +
Rg/Rpd/Rs/D1, and `build_auto` swaps Q's spec connector stub to a real N-MOSFET
(Transistor_FET:Q_NMOS_GSD — its G←/S↓/D↑ geometry is what nmos_low_side_switch draws around; the
constructive symbol choice, recognition used only nets so the post-analyze swap is safe). The
catalog resolves the real symbol on demand (and would resolve a derived 2N7002 too, via (A)).

THREE bugs found + fixed along the way:
1. `gate_drive` was added to the dispatch loop but NOT the `motifs` FILTER in _place_anchor, so the
   motif never ran — parts stayed at spec positions, fully unwired (GATE/DRAIN/LOAD split). Adding
   it to the filter fixed connectivity.
2. The mcu connector U1 (a separate anchor: 4 pins, 1 VCC decap, 2 ports) ran the bare-decap branch
   `decap_vertical(gap=2.54)` — the cap body crammed onto the adjacent pins + its glyph onto the
   GPIO port label (2 lethal wire_through_foreign_pin on Cmcu.2, 5 HARD). Bumped the lone-connector
   decap to gap=12.7 (the build_gatedrive distance): clear of the column.
3. First tried a standalone bulk cap (tie-by-name) for U1's decap — that needs a VCC glyph on BOTH
   the cap AND the pin, which + the PWR_FLAG = 3 stacked VCC anchors = dense_anchor_cluster HARD.
   Force-wiring (decap_vertical) instead keeps ONE glyph (on the cap), no redundant pin marker.

RESULT — mosfet_gate_drive auto-builds **(0,0,1,1)** netlist-whole, 0-lethal/0-HARD, BEATING the
hand build_gatedrive (0,0,1,3) on cosmetics. The drive cluster is gold-level (GPIO→Rg→gate, Rpd→GND,
real 2N7002 low-side switch, drain→LED→Rs→+12V, source→GND); the mcu connector reads cleanly.
**6 of 6 loadable corpus fixtures now auto-build netlist-whole** (i2c/mcu/regulator/mosfet 0-lethal/
0-HARD; crystal 1 HARD value graze; bq 5 HARD right-edge co-pack). Sandbox change is auto.py only
(8 hand builds byte-unchanged). NEXT: bq right-edge decap↔pull co-pack; multi-IC rail-handoff
recogniser (powertree, needs a loadable fixture); validate auto.py on a real solar_charger cluster;
optionally emit the derived 2N7002 symbol (now that extends resolves) for a real part number.

---
## 2026-06-20 — bq right-edge decap↔pull co-pack fixed (5/6 fixtures 0-lethal/0-HARD)

bq's last 5 HARD were the +3V3 pull glyphs (R1/R2 SCL/SDA pull-ups) + the PMID rail label
landing on the right-edge VBUS/PMID decap text (C1/C2 10uF, C3) — the decap fan and the pull
bank share bq's right edge, and `place_pullup_bank`'s fixed base_gap=7.62 fanned the pulls INTO
the decaps.

FIX (auto.py, _place_anchor pull dispatch): for a MULTI-SIDE IC whose pull edge carries a decap
fan, stand the consecutive pulls VERTICAL in an outer lane derived from the decap extent —
`twin_pullup(base_x=signal_lane_x(consider=decap_refs), rise=5.08)`, the build_bq spread. The pulls
share one +3V3 rail above and route down-then-in to their pins, their column sitting beyond the
decaps so no glyph touches the decap text. Gated on `multi_side and decap_refs` so the single-edge
connectors (i2c, mcu) keep `place_pullup_bank` unchanged. (The earlier RADIAL push — place_pull_
resistors(depth=lane) — shorted on the io labels, CONCLUSIONS 2b; this is the VERTICAL-lane fix the
handoff called for, not a 1D radial push.)

RESULT: bq (0,5,8,8) → **(0,0,4,6)** — 0 lethal, 0 HARD, netlist-whole, MATCHING the hand build_bq
spread exactly. **5 of 6 loadable corpus fixtures are now 0-lethal/0-HARD** (i2c/mcu/bq/regulator/
mosfet); crystal alone keeps 1 HARD (a value-text graze in the tight Y1 column). Sandbox change is
auto.py only (8 hand builds byte-unchanged); no regression on the other 5 fixtures. NEXT: multi-IC
rail-handoff recogniser (powertree, needs a loadable fixture); named real parts e2e; auto.py on a
real solar_charger cluster; optionally the crystal value-graze.

---
## 2026-06-20 — multi-IC rail handoff (LM317 power tree) — ALL 7 fixtures auto-build

The last motif class without a recogniser: the cascaded power tree (build_powertree — two real
LM317s, V1 = U1.VOUT = U2.VIN). It is an AUTHORED spec (no gold), so build_auto gained a loadable
shim (`_load_spec`: fixture "powertree" → build_powertree.make_spec()).

Baseline through the existing recogniser: (0,4,3,8) netlist-whole — the fb_divider detector fired on
each ADJ divider but placed the side-pin vertical 2-R column ONTO the LM317 body (ADJ points
straight DOWN, VO right — not a connector's side FB pin). FIX: split divider detection by the tapped
pin's NAME. When it is "ADJ" (a real adjustable regulator — pin names now resolve via the extends
work), emit an `adj_divider` plan → `lm317_adj_divider` (R1/R2 stack right of VO, ADJ taps the
junction); connector-stub FB pins keep the generic fb_divider. The V1 rail handoff ties by net name
across U1.VO / Co1 / U2.VI (the inter-stage rail) — both LM317s carry the V1 label.

RESULT: powertree (0,4,3,8) → **(0,0,2,2)** netlist-whole, near the hand build (0,0,0,2). The two
LM317 stages read as a conventional adjustable cascade. ALL 7 loadable fixtures now auto-build
netlist-whole; 6/7 are 0-lethal/0-HARD (crystal alone keeps 1 HARD value graze). No regression —
regulator keeps fb_divider (its FB pin isn't named ADJ). auto.py + build_auto.py only.

MONTAGE for review: `_montage_motifs_20260620.py` tiles all 7 auto-built fixture renders (cropped to
content, captioned with the recognised motif + lex) → renders/motif-structure-montage-*.png. The
recogniser corpus now spans: connector pullup bank, bridge decaps, QFN decap-fan + twin-pullup +
indicator, crystal oscillator, fb-divider + series-indicator, nmos low-side switch (real MOSFET),
and the 2× LM317 rail handoff. NEXT: draw the rail handoff as a wire (taste rule #1, currently
by-name); named real LDOs/op-amps via the extends path; auto.py on a real solar_charger cluster.

---
## 2026-06-20 — review polish pass (bbox / wiring / taste from the montage)

User reviewed the 7-fixture montage and flagged six issues; fixes (commit 1a3de50, auto.py +
placer.py + motifs.py):
1. i2c — Cdec's GND glyph touched the nearest pull-up's +3V3 glyph (a CROSS-NET power-symbol
   overlap). Lifted the bulk decap clear (tangential 8.89 → 13.97); 2 such overlaps → 1.
   INVESTIGATION (the user's "why no lethal"): it IS detected — `inter_net_label_overlap`,
   "different nets" — but tiered SOFT, lumped with cosmetic label overlaps. A cross-net
   power-symbol GLYPH overlap is a real visual short and should be HARD/lethal: a production
   verification TIERING gap (not a missing detector). Noted for the product side.
2. mcu BOOT0 — a pull-up on a BOTTOM-half side pin rose its R body back UP into the pin field.
   NEW `pullup_vertical(rail_down=...)` + `place_pull_resistors` logic: a bottom-half pin fans
   the R DOWN past the last pin (rail down, signal up, shift below the bottom-most pin) — mirrors
   how a near-top pull (nRESET) clears above pin 1. (Pin-convention: signal = pin "2", or the
   netlist swaps.) build_mcu picks it up too. Costs 1 HARD (the rail glyph grazes the R value
   text) — accepted for the correct fan-out the user asked for.
3. powertree Co2 ↔ R1b — the LM317 OUTPUT cap (decap on the sampled output) is now CLAIMED by the
   adj_divider and hung straight DOWN off VO (clear of the divider column), not fanned radially
   onto R1b. + GND-DOWN taste (below).
4. regulator VIN/VOUT not wired — each power pin now gets a short rail WIRE stub to its symbol
   (a bare label on the pin tip read as unconnected); deduped per pin. (0,0,7,9) → (0,0,3,6).
5. TASTE decaps GND-down — `place_decoupling(side_vertical=True)` stands left/right-edge decaps
   upright (GND pin DOWN) instead of rotating flat. GATED to SPARSE ICs (≤4 pins): a dense QFN
   (bq) packs better flat and upright REGRESSED it (lethals). Applies to the LM317s.

FINAL: i2c (0,0,4,3) · mcu (0,1,3,6) · bq (0,0,4,6) · crystal (0,1,1,3) · regulator (0,0,3,6) ·
gate drive (0,0,1,1) · powertree (0,0,1,3). All 7 netlist-whole. Montage regenerated
(renders/motif-structure-montage-montsrc-20260620.png). Residual: i2c 1 cross-net soft (a
connector adjacent-power-pin pair, structural); mcu/crystal 1 HARD each. LESSON: the GND-down
taste CONFLICTS with dense-ring packing — a blanket rule regresses; gate it on edge density.
NEXT (product): promote cross-net power-symbol overlap to HARD/lethal in the verification tier.

---
## 2026-06-20 — review round 2 (zoomed): BOOT0 orientation + powertree output cap

Two follow-ups from a zoomed re-review:
1. mcu BOOT0 "points down" — round-1's rail_down made the pull-up's VDD point DOWN
   (unconventional). FIX: keep it rail-UP (VDD up) but drop the WHOLE R into the open space
   below the last pin and route the signal down to it (the around-body path); a wider gap (5.08)
   keeps the signal's vertical drop leg off the VDD glyph. nRESET above / BOOT0 below, both
   VDD-up and symmetric. mcu (0,1,3,6) → (0,0,3,5); build_mcu picks it up (0 HARD too).
2. powertree output cap "goes through wire" — a straight drop off VO put the cap body ON the
   ADJ→junction wire (which runs under VO across to the divider; ANY vertical drop from VO crosses
   that y-level). FIX: tap the VOUT rail corner and hang the cap one step PAST the divider, clear
   of the ADJ wire's span. Co1/Co2 now read right of their dividers. (0,0,1,3) → (0,0,1,1).

FINAL all 7 netlist-whole, 6/7 0-lethal/0-HARD: i2c (0,0,4,3) · mcu (0,0,3,5) · bq (0,0,4,6) ·
crystal (0,1,1,3) · regulator (0,0,3,6) · gate drive (0,0,1,1) · powertree (0,0,1,1). Montage
regenerated. Only crystal keeps 1 HARD (Y1-column value graze). LESSON: a pull-up below its IC pin
must stay rail-UP with the body dropped past the end (not rail-down) — orientation is part of taste.

---
## 2026-06-20 — "sandbox half" (3 parallel tracks: named real parts ✓, validate-at-scale ✓, i2c residual = NEGATIVE)

Paired with the PRODUCT half (cross-net power-symbol overlap → own LETHAL tier + ratcheted floor,
on `feat/cross-net-power-symbol-gate` off main, PR SR-71). Three tracks, parallelised:

**(B) NEXT #2 — named real parts end-to-end ✓ SHIPPED.** New op-amp inverting-amplifier recogniser
in `auto.py` `analyze` (`(2c)`: a net on ONE anchor pin + exactly TWO resistors, neither with a GND
leg (rejects fb_divider), Rf bridging to a net that ALSO lands on the SAME anchor (the OUT→− feedback
arc), Rin to an external non-rail input → `kind:"opamp_inv"`), + `_place_anchor` dispatch + an op-amp
V± supply handler (rail-marker each V pin + standalone net-tied bypass caps). New `motifs.py`
`opamp_inv_feedback_real` (inverting network around the real triangle). `build_opamp_real.py` swaps in
a REAL LM358 via the `(extends)` flattener. RESULTS: `build_auto.py opamp_inverter` 0-lethal/0-HARD
netlist-whole (was UNHANDLED Rin/Rf); the real-LM358 demo `(0,0,0,4)` cosmetic-only, netlist-whole,
matching the hand build. No regression — all 7 prior fixtures byte-stable, opamp_inverter NEWLY
covered. PRODUCT GAP found (not fixed, out of sandbox scope): `emit_part_symbol` hardcodes `(unit 1)`
+ serialize has no multi-unit support, so a bare real multi-gate op-amp leaves its shared V± power
pins unplaced; worked around by `fold_to_single_unit` at the experiment layer.

**(C) NEXT #3 — validate-at-scale ✓ REPORT.** Ran `auto.analyze`+`auto_build` on THREE real
solar_charger clusters (U3 BQ25622 charger, U4 MAX38641 buck, U5 TPS25810 USB) cut faithfully from
`solar_charger/extracted_with_purposes.json` (real per-sheet connectivity, not invented). All 3
FAIL `netlist_ok` — not because known motifs miswire, but because UNHANDLED parts fragment the nets
(the decap-fan + pull-up-bank recognisers transfer fine: U5 placed 6 decaps + a 4-wide bank lethal-
free). PRIORITISED GAPS (`design/greenfield/validate_at_scale_solar_2026-06-20.md`): P0 — (1) NO
`Device:L` recogniser at all (the buck inductor on SW→VOUT fragments the output net; needs a
switching-output-stage motif = inductor + output caps + FB tap as one block); (2) rail-anode/open-
drain status LEDs (indicator recogniser hard-requires a GND LED pin → charger PG/STAT LEDs fall
through); (3) BTST/boot + flying caps (IC-pin-to-IC-pin) unhandled. P1 — series/sense R between two
IC pins mis-classed as a failed pull. P2 — TestPoints/DNP float; the single-anchor fold meant the
multi-IC rail-handoff path was never exercised (worth a 2-IC cut). GEOM: legibility scales inversely
with single-edge/high-pin-count symbols (2-edge 21-pin TPS25810 → 0 lethal; mostly-single-edge 18-pin
BQ25622 → 12 lethal).

**(A) NEXT #4 — i2c cross-net power-symbol residual = NEGATIVE RESULT (deferred, research-grade).**
The lone sandbox cross-net overlap is i2c U1's pin1 (+3V3 rail glyph, from the supply decap) directly
beside pin2 (GND glyph), 2.54 mm apart on the connector's left edge — their tip glyphs overlap.
PROVEN over 3 attempts (on an isolated sandbox copy, so the real sandbox is untouched) that GENERIC
glyph relocation CANNOT fix it: the area is SATURATED — down hits the signal pins (pin3/4/5 →
wire_through_foreign_pin LETHAL), up hits the decap's + the pull-ups' own +3V3/GND glyphs (overlap +
wire_through_body). Every relocation traded the 1 SOFT overlap for ≥1 LETHAL. The hand-wired gold does
NOT add separated glyphs — it routes pin1/pin2 UP to JOIN the decap's EXISTING shared +3V3/GND rail
symbols (one glyph per net, the connector power pins tie into the decap node). So the real fix is a
STRUCTURAL motif-merge: the connector-decap placement must own the adjacent power pins and wire them
into its shared rails, dropping the per-pin tip glyphs — a coordination change between the decap motif
and the rail/gnd emission, not a post-pass. Deferred as the handoff already flagged ("structural,
wasn't worth the risk"); now with the concrete root cause + the gold's approach for a focused session.

NET: 8 fixtures auto-build netlist-whole (the 7 + opamp_inverter), real-part op-amp demo clean; the
recogniser's real-board gaps are enumerated (P0 = inductor/switching-output motif); the i2c residual's
fix is pinned to the decap-rail-merge. NEXT by payoff: the `Device:L` switching-output-stage motif
(unlocks real buck clusters — the biggest coverage gap), then the i2c decap-rail-merge, then the
product multi-unit-symbol serialize fix (unlocks real multi-gate op-amps/logic).

---
## 2026-06-20 — Device:L buck output-stage motif + single-edge IC placement (2 parallel tracks, MERGED)

Acting on the validate-at-scale gaps (user reviewed the 3 solar renders, chose "both in parallel").
Two tracks, each on an isolated sandbox copy, 3-way-merged into auto.py (disjoint regions, clean) +
verified combined.

**Track L — `buck_out` switching-output-stage recogniser (auto.py + motifs.py).** New `analyze`
detector `(4)`: for each unconsumed `Device:L`, classify its two sides (anchor pin? SW-named?). Two
branches — FULL stage (SW-named anchor pin → claims L + output caps + SW/OUT pins) and CUT-SW stage
(no SW pin in the cut, VOUT side on an anchor → anchors L on the OUT pin). New `motifs.buck_output_stage`
places the inductor HORIZONTAL one gap outboard of the SW pin (flipped by NET so the SW pin is inner),
runs a VOUT bus from the outer pin with a rail_marker, stands each output cap GND-down on the bus via
`cap_pin_to_gnd`, ties OUT→VOUT by name. RESULT — **cluster_u4 (MAX38641): lex (8,6,7,11) → (0,5,8,10),
lethals 8→0, shorts 1→0**; L3 placed in-line LX→L→VOUT, output node WHOLE [C21.1,C22.1,L3.1,U4.OUT]
(render-eyeballed: textbook buck output stage). Remaining u4 netlist diffs = TP6 testpoint + a
pre-existing R12 pullup pin-swap, NOT the inductor. Keys on `lib_of=="Device:L"` → 7 synthetic fixtures
BYTE-IDENTICAL.

**Track SE — single-edge / high-pin IC placement (placer.py + auto.py).** New `placer.single_edge_dominant`
predicate (exactly 2 pin-edges, busiest ≥6 pins, ALL appendage pins on one edge) + `place_single_edge_spread`
(greedy by-height lane assignment: each appendage reuses the innermost lane whose prev occupant is ≥10.16mm
away else opens the next lane out → staircase columns, no pile). Gated early-return in `_place_anchor`.
Predicate fires ONLY on U3 (every synthetic fixture is 1-edge or 3-edge → False; verified). RESULT alone —
**cluster_u3 (BQ25622): lex (12,19,14,31) → (2,12,7,9)** (lethal 12→2). 7 synthetic fixtures BYTE-IDENTICAL.

**COMBINED (the real test).** L's `buck_out` tripped SE's "no bespoke motif except fb_divider" exclusion,
so the spread fell back to the crammed fan. FIX: SE's gate now permits `buck_out` (treats it like fb_divider)
AND runs `buck_output_stage` alongside the spread. Combined **cluster_u3: (5,13,12,12), shorts 2→1** — L1
PLACED in-line + appendages spread (render-eyeballed: clearly better than baseline; the residual clutter is
now dominated by the UNHANDLED floaters — D5/D6 status LEDs, R29/R30 series-R, R8/R7 — sitting at spec
positions, i.e. the NEXT recogniser gaps, not placement). All 7 synthetic fixtures BYTE-IDENTICAL on the
combined tree (netlist_ok=True). No rogue subagent commits.

NET: U4 buck cluster now lethal-free with a whole output node; U3 inductor placed + appendages spread
(lethal 12→5). NEXT by payoff: rail-anode status-LED indicator recogniser (clears U3's D5/D6/R29/R30 — the
dominant remaining U3 clutter) + series/sense-R-between-two-IC-pins appendage; then U4's testpoint glyphs +
the R12 pullup pin-identity fix (would flip u4 netlist_ok); then the i2c decap-rail-merge.

---
## 2026-06-20 — edge-scoped density fallback via MEASURE-AND-CHOOSE (the non-brittle placer)

USER CONCERN: U3's "fan out the components" fix might be brittle — does it scale? It doesn't, and the
data says WHY. Investigation across all 12 solar clusters:

1. **`single_edge_dominant` (the U3 fix's gate) is brittle — confirmed with receipts.** It fired on
   exactly 1 of 5 dense anchors (only U3); the 48-pin MCU (busiest edge 23 pins) and U5 (12) both
   MISSED it (hard-coded "exactly 2 edges" / "all appendages on one edge"). A per-IC predicate = a
   U3-detector.
2. **Appendage COUNT does NOT separate clean from piling.** mcu packs **11** decaps on one edge CLEANLY
   (specialized bridge placer); u1 PILES at **3**. So a density threshold is exactly the brittle magic
   number the user feared. The real determinant: does a SPECIALIZED placer match (bridge/bank/
   place_decoupling encode taste and pack tighter than generic spreading), plus geometric overlap.
3. Built the non-brittle primitives: `placer.oversubscribed_edges` (GEOMETRIC per-edge overlap test —
   needs >1 lane, self-calibrating, no count threshold) + made `place_single_edge_spread` MULTI-EDGE.
   First pass fired the spread on every over-subscribed edge → **REGRESSED U5 (0,17)→(4,12) and U2
   (1,4)→(5,5)**: the spread REPLACES place_decoupling, whose flat radial beats the vertical spread on
   those distributed edges. Proven: the spread is NOT a universal placer.
   ⚠ NOTE: an EARLIER reading ("spread wrecked U5 0→6") was DOUBLY confounded by the opamp false
   positive (see that fix, commit c763893) — re-tested clean, the spread still hurts U5/U2, just less.
4. **RESOLUTION — measure-and-choose (`auto.auto_build_best`):** build the schematic BOTH ways
   (`allow_spread` off = specialized placers, on = spread) and keep the lower production lex. The spread
   is a FALLBACK used ONLY where it is measured to win — no threshold, and it can NEVER regress a cluster
   the specialized placers already pack (a losing spread is simply not chosen). Wired into both runners
   (build_auto + the solar validator); each prints `density spread chosen`.

RESULT — provably safe edge-scoped fallback:
| target | spread chosen | lex |
|---|---|---|
| 7 synthetic fixtures | NO | byte-identical |
| U5 (TPS25810) | NO | (0,17,9,23) — NOT regressed |
| U2 (charger) | NO | (1,4,5,8) |
| U4 (MAX buck) | NO | (0,5,8,10) |
| U3 (BQ, concentrated 1-edge) | **YES** | (5,13,12,12) — reproduces the old brittle gate, now via empirical choice |
| U1 (48-pin MCU) | **YES** | (2,34,29,40) — the better of two |

`single_edge_dominant` retired (kept in placer.py for reference, unused). The status-LED rail-anode
recogniser (correct logic but U3-placement-bound, +1 lethal in the saturated edge) was REVERTED from
this commit — deferred until the chain-placement is resolved; it's orthogonal to the fallback. NEXT:
status-LED on a clean target; series/sense-R + test-point recognisers; per-IC (not whole-schematic)
measure-and-choose for multi-anchor boards.
