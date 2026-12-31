# tps61088 — PCB placement reference (hand-authoring scaffold)

TPS61088, a 10-A fully-integrated synchronous **boost** converter, 20-pin VQFN
(RHL) **with an exposed PGND thermal pad** (pin 21). Added 2026-06-16 as a
**corpus problem example**: the first exposed-pad part, and the controlled A/B
against tps61235 (same boost topology, opposite exposed-pad / SW-via situation).
See `design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses)
- **Exposed thermal pad** → the *thermal-via* intent (datasheet p23: "high power
  density device … thermal vias underneath the thermal pad"), which is **distinct
  from** the *loop-via* return intent (BQ25622). See the gating split in
  `design/strategic_via_stamping_scoping_2026-06-16.md` §1b.
- A/B vs tps61235: figure-looking SW-inner features must be judged by the **text**,
  not generalized (`design/strategic_via_stamping_scoping_2026-06-16.md` §0.5).

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette;
   U1 uses the RHL0020A land — 2/8/2/8 pin edges + center thermal pad).
2. Drag each part into the **datasheet-faithful** arrangement (SLVSCN0 layout /
   typical application): input cap C1 tight to VIN+GND; output caps C2/C3 in the
   hot loop on VOUT/PGND; inductor L1 on the SW node; BOOT cap C4 near BOOT;
   VCC cap C5; FB divider R1/R2 and COMP network R3/C6 away from the SW node.
3. Correct orientation (each part's active pad toward its IC pin), tight clusters,
   thermal vias under the PGND pad to the ground plane. Your eyeball is the bar.
4. (Ideal) route it + ground plane so it doubles as routing/SI ground truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — TI SLVSCN0 (pinout p3; layout p23). Co-located for self-containment.
- `spec.json` — datasheet-faithful circuit. U1 = the RHL0020A land.
- `footprints/RHL0020A.kicad_mod` — this repository's own land, written by
  `tests/_ti_lands_1114_assets.py` from TI drawing 4219071/A (TPS61088-Q1 datasheet
  SLVSE52A, PDF pages 32-34; 3.5×4.5 mm VQFN): the **non-uniform** pin layout — 2 pins
  per SHORT edge (1,20 top; 10,11 bottom), 8 per LONG edge (2-9 left, 12-19 right),
  and thermal pad 21 (PGND) with two fingers at each end, with TI's mask and paste.
  Not compared with a fabricated board. The fingers are 0.185 mm from pads 1, 10, 11
  and 20, which this design's own rules allow. It replaced a hand-authored file whose
  pads were up to 0.15 mm from TI's (#1114), and which until #573 was mirrored.
  U1 in both `good_placement*` boards is this land, put there by the same script; the
  other parts are still where the scaffold put them.
- `good_placement.*` — the scaffold project (generated).
- Recipe: `kicad_mcp/authoring/recipes/library/tps61088.json` (DRAFT, provenance-tagged).

## Status
Scaffold 2026-06-16: datasheet + spec + recipe DRAFT + **RHL0020A
footprint** + scaffold project + render. Recipe binds 11/0; footprint DRC-clean.
**GOOD placement: TODO (user).**
