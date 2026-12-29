# tps56a37 — PCB placement reference (hand-authoring scaffold)

TPS56A37, a 4.5-28V / **10A synchronous BUCK** in a TI **HotRod**
(flip-chip-on-leadframe) VQFN-HR-10. Added 2026-06-16 as a **corpus problem
example** — the first HotRod part and the first plain high-current buck. See
`design/datasheet_corpus_expansion_2026-06-16.md` §6.

## Why this part is here (what it stresses)
- **HotRod / flip-chip packaging:** there is **no central thermal pad** — the
  "thermal pad" is **exposed power pins** SW(6) + PGND(9) (datasheet paste rule
  p28: "PADS 6 and 9: 89% PRINTED COVERAGE BY AREA"). Thermal vias go under the
  **PGND pin-9 land** ("at least two vias", p20 #3), and switching current must
  **not flow under the device** (p20 #7). A distinct via archetype: vias under an
  exposed *power pin*, not a centre pad.
- **First buck → INPUT hot loop:** for a buck the high-di/dt loop is
  Cin→HS→LS→PGND, so `hot_loop = VIN/PGND` (deliberately unlike the boost recipes'
  VOUT/PGND). The input cap must hug VIN+PGND (p20 #4).
- **Star ground:** AGND(3)/PGND(9) joined by a single-point net tie on inner
  layer 1 (p20 #13), two inner PGND planes (SR-13/SR-14) — 4-layer 2-1-1-2oz.

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette).
2. Datasheet-faithful arrangement (SLVSHC9 §7.4.1 / Fig 7-18): input caps C1/C2
   tight against VIN+PGND (the hot loop); inductor L1 on SW, short+wide; output
   caps C3/C4 at L1's output; BOOT cap C5 across BOOT↔SW; FB divider R1/R2 + SS
   cap C6 kept **away** from the SW node. Thermal vias under the PGND-9 land.
   Your eyeball is the bar.
3. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — TI SLVSHC9 (pinout p3; layout p20). Co-located.
- `spec.json` — datasheet-faithful 4-layer buck circuit. Note: the IC has **no
  VOUT pin** (output is post-inductor); AGND merged into GND for buildability.
- `footprints/VQFN-HR-10_TPS56A37.kicad_mod` — **cleaned from LCSC C22392669**
  (matched "TI TPS56A37RPAR"). Pads 1-4 carry per-pad 90° rotation;
  `footprint_to_catalog_entry` applies it correctly (no real overlap — the
  `generate_part` validator's overlap warning is a **rotation-blind false
  positive**, worth fixing separately). Caveat: pad 8 (VIN custom polygon)
  degrades to a tiny catalog size — fidelity TODO.
- `symbols/TPS56A37RPAR.kicad_sym` — this repository's own symbol, written by
  `tests/_tps56a37_assets.py`: pin numbers, names and types from TI SLVSHC9
  (January 2024) Table 4-1 "Pin Functions", page 3; body and pin positions from our
  layout code. It replaced an LCSC/EasyEDA symbol, which `good_placement.*` still embed.
- `good_placement.*` — the scaffold project (generated).
- Recipe: `kicad_mcp/authoring/recipes/library/tps56a37.json` (DRAFT, provenance-tagged).

## Status
Scaffold 2026-06-16: datasheet + spec + recipe DRAFT + real cleaned footprint +
symbol + scaffold project + render. **GOOD placement: TODO (user).**
