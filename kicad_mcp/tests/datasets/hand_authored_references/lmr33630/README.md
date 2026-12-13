# lmr33630 — PCB placement reference (hand-authoring scaffold)

LMR33630, a 3.8-36 V input, 3-A fully-integrated **synchronous buck** in an
8-pin **HSOIC (DDA)** package with a **centre PowerPAD** exposed thermal pad
(= AGND, pin 9 on the SOIC-8-EP footprint). Added 2026-06-16 as a **corpus
problem example** filling **gap #2**: the canonical **plain buck** (the corpus
had boost / buck-boost / switch / charge-pump / LDO but no jellybean buck), AND
an **SO-package centre PowerPAD** — distinct from the QFN exposed pads and from
TPS56A37's HotRod exposed-**power-pin** lands. See
`design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses)
- **Centre PowerPAD on an SO package** = AGND **and** heat-sink (datasheet p5:
  "This pad must be soldered to a ground plane to achieve good electrical and
  thermal performance"). On a **4-layer** board (this spec) the PowerPAD via
  field fires **BOTH** §1b gates: the **thermal-via** gate (exposed pad ×
  dissipation, ~3 A) **and** the **loop-via** gate (inner GND plane × buck
  commutation loop). On a 2-layer variant only the thermal gate fires (B.Cu is a
  valid heat-sink plane; no inner plane to return into). See
  `design/strategic_via_stamping_scoping_2026-06-16.md` §1b.
- **hot_loop = the INPUT loop** for a buck. Datasheet p33 §10.1 names it
  verbatim: "the most critical PCB feature is the loop formed by the input
  capacitor or input capacitors, and power ground" (Fig 10-1). The high-di/dt
  path is Cin → VIN → internal HS FET → SW → internal LS FET → PGND → Cin — the
  **input** side, opposite the boost recipes' VOUT/PGND hot loop.
- **FB-away-from-SW**: the VOUT→feedback-divider trace "must not be routed near
  any noise source (such as the SW node)" (p33 pt 4) → keepout {SW → FB}.

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette;
   U1 = SOIC-8-EP, pins 1-8 + centre PowerPAD pad 9).
2. Drag each part into the **datasheet-faithful** arrangement (SNVSAN3F Fig 10-2
   HSOIC layout example): input caps C1/C2 tight to VIN(2)+PGND(1); output caps
   C5/C6 + inductor L1 on the SW(8)→VOUT side; BOOT cap C3 close to BOOT(7)/SW(8)
   with short wide traces; VCC cap C4 by VCC(6); FB divider R1/R2 by FB(5), away
   from the SW node.
3. Correct orientation (each part's active pad toward its IC pin), tight input
   loop, an array of thermal/return vias under the PowerPAD to the inner +
   bottom GND planes (p34: "minimum 4 × 3 array of 10-mil thermal vias …
   evenly distributed under the PAD"). Your eyeball is the bar.
4. (Ideal) route it + inner GND plane so it doubles as routing/SI ground truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — TI SNVSAN3F (pinout Table 6-1 p5; layout §10.1/§10.1.1 p33-34;
  HSOIC layout example Fig 10-2 p35; DDA0008J package outline + land pattern
  p54-55). Co-located for self-containment.
- `spec.json` — datasheet-faithful 12 V→5 V @ 400 kHz buck (p21-23 design
  example). U1 = generic catalog **SOIC-8-EP**. 4-layer board.
- `good_placement.*` — the scaffold project (generated).
- Recipe: `kicad_mcp/authoring/recipes/library/lmr33630.json` (DRAFT,
  provenance-tagged).

## Footprint note (fab follow-up)
U1 uses the **generic catalog `SOIC-8-EP`**, already parameterised for the
DDA0008J land pattern: pad length 1.55 mm, pad width 0.6 mm, 1.27 mm pitch,
5.4 mm span — these **match the datasheet land pattern (p55) exactly**. The
exposed pad is modelled as 3.0 × 3.0 mm vs the real ~2.6 × 3.1 mm thermal pad
(solder-mask opening up to 2.95 × 4.9 mm). Topology-faithful, **not fab-exact**;
the real DDA land pattern (and the on-pad thermal-via array geometry) is a fab
follow-up.

## Status
Scaffold 2026-06-16: datasheet + spec + recipe DRAFT + generic SOIC-8-EP
footprint + scaffold project + render. Recipe binds clean; footprint DRC-clean;
spec strict-parses. **GOOD placement: TODO (user).**
