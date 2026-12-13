# lt8640s — PCB placement reference (hand-authoring scaffold)

LT8640S, a 42V / 6A fully-integrated synchronous **buck** (step-down)
**Silent Switcher 2**, 24-lead 4×4 mm **LQFN** (laminate package with QFN
footprint) **with an exposed pad (pins 25-28) = GND**. Added 2026-06-17 as a
**corpus problem example**: the *integrated hot-loop* end of the symmetric-loop
archetype, and the controlled A/B against **lt8640** (same plain-buck topology,
nearly the same pin family, but here the fast VIN/BST/INTVCC bypass caps are
**integrated inside the package**). See
`design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses)
- **Silent Switcher 2 / integrated hot loop** → datasheet p15: "integration of
  ceramic capacitors into the package for VIN, BST, and INTVCC … keep all the
  fast AC current loops small." The dominant high-di/dt input loop is
  **internal**, so the part is advertised as layout-**insensitive** (p1:
  "Eliminates PCB Layout Sensitivity"). The **symmetry penalty is relaxed**:
  the external COPT1/COPT2 caps (one on each side, p16/p22) are *distributed
  bypass*, NOT a field-cancellation matched pair like the plain lt8640.
- **Exposed pad = GND** (datasheet p2: "EXPOSED PAD (PINS 25-28) ARE GND") —
  the canonical under-IC thermal-via field here lands on **GND**, not SW. The
  contrast: the plain lt8640 exposed pad is **SW**. No SW-pad thermal short to
  avoid; the cleaner thermal case.
- A/B vs lt8640: a layout that fails the strict lt8640 split-symmetric hot-loop
  check can still score **well** on this integrated-cap part. The rubric must
  learn the difference.

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette;
   U1 uses the vendored real **LT8640S_LQFN** — LCSC C514429, 24-lead 4×4 LQFN
   + center GND exposed pad).
2. Drag each part into the **datasheet-faithful** arrangement (Silent Switcher 2
   typical application / Low EMI PCB Layout, p16-17): VIN decouple caps C1/C2
   (COPT1/COPT2, <1µF) one on each side of U1, tight to VIN+GND; VIN bulk C3
   (≥2.2µF) near COPT1/COPT2; inductor L1 on the SW node; output cap C4 in the
   VOUT loop; BST cap C5 near BST; INTVCC cap C6 and BIAS cap C7; FB divider
   R1/R2 with phase-lead C8 — keep **FB and RT small and shielded from SW/BST**
   (p17). RT resistor R3.
3. Correct orientation (each part's active pad toward its IC pin), tight
   clusters, **thermal vias under the GND exposed pad** into the inner/bottom
   ground planes (p17). Your eyeball is the bar.
4. (Ideal) route it + ground plane so it doubles as routing/SI ground truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — ADI "LT8640S/LT8643S/LT8640SA/LT8643SA" Rev D (pinout p2;
  pin functions p12-13; Low EMI PCB Layout p16-17; Input Capacitors p22).
  Co-located for self-containment.
- `spec.json` — datasheet-faithful circuit. U1 = the vendored real LT8640S_LQFN.
- `footprints/LT8640S_LQFN.kicad_mod` — **VENDORED REAL** footprint from LCSC
  C514429 (easyeda2kicad auto-convert of ADI LT8640SEV#PBF). 24-lead 4×4 mm
  LQFN, 0.5 mm pitch, center exposed pad (pad 25) = GND. Pad numbers match the
  datasheet PIN CONFIGURATION (p2). DRC-clean; the `generate_part` validator's
  `pad_overlap` "errors" on the top/bottom-edge pads are a **rotation-blind
  false positive** — those pads are 90°/-90° rotated, so at 0.5 mm pitch they
  have 0.25 mm clearance (verified rotation-aware; `footprint_to_catalog_entry`
  returns zero warnings). No cleanup was needed.
- `good_placement.*` — the scaffold project (generated; neutral, unrouted).
- Recipe: `kicad_mcp/authoring/recipes/library/lt8640s.json` (DRAFT,
  provenance-tagged).

## Status
Scaffold 2026-06-17: datasheet + spec + recipe DRAFT + **vendored real
LT8640S_LQFN footprint** + scaffold project + render. Recipe binds 12/0;
footprint DRC-clean (0 errors). **GOOD placement: TODO (user).**
