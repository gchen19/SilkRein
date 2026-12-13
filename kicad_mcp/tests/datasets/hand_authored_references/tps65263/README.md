# tps65263 — PCB placement reference (hand-authoring scaffold)

TPS65263, a 4.5–18 V input **triple-output synchronous buck PMIC**, VQFN-32 (RHB)
5×5 mm **with a central exposed thermal pad** (pad 33 here; the PAD has **no
internal electrical connection** — soldered to the PCB ground area for thermal
performance only, p5). Added 2026-06-16 as a **corpus problem example**: the
first **multi-switcher / multi-rail** part (corpus gap #3). See
`design/datasheet_corpus_expansion_2026-06-16.md` §Next #1.

## Why this part is here (what it stresses)
- **First multi-switcher / multi-rail.** THREE independent buck channels
  (LX1/LX2/LX3) on a shared input (VIN bias + PVIN1/2/3 power inputs): **three
  input hot loops** to minimize *independently*, **three switching nodes to
  isolate** from each other, per-channel FB/COMP/SS/BST support, and a high pin
  count (32 + thermal pad). The placement is a **multi-cluster** problem (one
  tight buck cluster per channel edge) and the rubric must score **per channel**.
- **INPUT hot loop, ×3.** A buck's high-di/dt loop is the *input*
  (Cin → PVINn → internal HS/LS FET → PGNDn → Cin). The datasheet states each
  loop in the pin table (p4-5: "Connect PGNDn pin as close as practical to the
  (–) terminal of PVINn input ceramic capacitor") and §9.4.1 (p37: "minimize the
  loop area formed by the bypass capacitor connections, the PVIN pins, and the
  ground connections").
- **Exposed thermal pad, thermal-only.** The under-IC via field here is the
  *thermal-dissipation* intent (gate C × gate D, scoping §1b), not a loop-via
  field: p37 mandates vias "directly under the TPS65263 device to provide a
  thermal path from the exposed thermal pad land to ground," sinking to the
  **bottom** ground plane (the reference is **2-layer**, p36 — no inner plane,
  so no inner-layer SW drop and none stated in the text; provenance §0.5).
- **I2C dynamic voltage scaling.** SDA/SCL with pull-ups to V7V (the internal
  LDO output). The datasheet *figure* (9-26) places I2C top-left, away from the
  switching nodes, but the *text* states no explicit "I2C-away-from-LX" rule —
  so that keepout is **figure-derived only**, not asserted as a text rule.

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette;
   U1 uses the generic catalog **QFN-32** — 8 pads/edge + center thermal pad 33).
2. Drag each part into the **datasheet-faithful** arrangement (SLVSCN0C layout /
   Fig 9-26), **one tight buck cluster per channel** fanned onto its own IC edge:
   - **Per channel n:** input cap (Cn+3) tight to PVINn+(–)-of-cap-to-PGNDn so the
     input loop area is minimal; inductor Ln on the LXn switching node, conductor
     area minimized; output cap Cn on the VOUTn rail, its ground on the *same*
     power-ground trace as the input cap (p37); bootstrap cap (Cn+7) BSTn→LXn; FB
     divider (Rn-pair) and COMP network (Rcomp+Ccomp) **close to the IC**, clear
     of every switching node (p37: "FB and COMP pins are sensitive to noise");
     SS cap (Cn+10) to ground.
   - **Shared:** V7V 10 µF bypass (C7) near pin 30; I2C pull-ups R10/R11 on
     SDA/SCL near V7V, top-left away from the LX nodes.
   - **Ground:** AGND routed **separately** from the high-current power grounds to
     the (–) terminal of the VIN bypass cap (p4); small-signal grounds to the
     analog ground path; thermal vias under the exposed pad to the bottom plane.
3. Correct orientation (each part's active pad toward its IC pin), tight clusters,
   the three switching nodes kept apart. Your eyeball is the bar.
4. (Ideal) route it + ground plane so it doubles as routing/SI ground truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — TI SLVSCN0C (pinout Table 6-1 p4-5; layout §9.4 p36-38,
  Fig 9-26). Co-located for self-containment.
- `spec.json` — datasheet-faithful triple-buck typical-application circuit
  (U1 = QFN-32; L1/L2/L3 + per-channel input/output/bootstrap/SS/comp caps + FB
  dividers + I2C pull-ups; full nets incl. GND tying AGND/PGND1-3/EPAD).
- `good_placement.*` — the scaffold project (generated, neutral palette).
- Recipe: `kicad_mcp/authoring/recipes/library/tps65263.json` (DRAFT,
  provenance-tagged; per-channel companions/hot-loop/keepout).

## Status
Scaffold 2026-06-16: datasheet + spec + recipe DRAFT + generic catalog QFN-32
footprint + scaffold project + renders. Recipe binds **33/0** (0 unresolved);
spec strict-parses; footprint **DRC-clean** (0 pad overlaps). Renders:
`renders/phase19/corpus-tps65263-2026-06-16/`. **GOOD placement: TODO (user).**

### DRAFT / fab follow-ups
- **Real RHB land pattern** (5×5 mm VQFN-32 exposed-pad geometry, paste mask,
  thermal-pad via field) is a **fab follow-up** — the generic QFN-32 ring
  (8 uniform pads/edge + 3.10 mm EP) is structurally adequate for the placement
  scaffold but is not the fab-exact land pattern.
- **Per-channel rubric.** The schema's scalar `hot_loop` / `keepout` fields each
  capture only CH1 (PVIN1/PGND1 loop, LX1 aggressor); the full three-channel
  structure (three input loops, three switching-node aggressors) is documented
  in the recipe `_notes` and is the gold board's / rubric's job.
- **Shared PVIN net.** The three PVINn input caps (C4/C5/C6) share the one VIN
  net, so the recipe can't bind "this cap to this channel" by net alone — the
  per-channel assignment (C4→CH1, C5→CH2, C6→CH3) is a gold-board placement (or
  per-cap net-split) refinement; the per-channel `side_hint` already biases it.
- **Ground separation.** AGND/PGND1-3/EPAD are merged into one GND net in the
  DRAFT spec for buildability; the analog/power ground separation + the
  single-point tie at the input bypass are recipe intent, realized on the gold
  board.
