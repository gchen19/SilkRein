# lt3045 — PCB placement reference (hand-authoring scaffold)

LT3045, a 20 V / 500 mA **ultralow-noise / ultrahigh-PSRR precision LDO**
(0.8 µV RMS, 76 dB PSRR at 1 MHz), 10-Lead 3 × 3 mm DFN (DD) **with an exposed
GND thermal pad** (pin 11). Added 2026-06-17 as a **corpus problem example**:
the first *precision / noise-isolation* archetype — unlike the plain
ams1117/tlv70033 LDOs, it stresses the SET guard ring, Kelvin (4-terminal)
sensing, and star ground. See
`design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses)
- **High-impedance SET reference node** → the *guard-ring* intent (datasheet p15:
  "encircling the SET pin with a guard ring … ideally tied to the OUT pin";
  p16: "leakages of 100 nA into or out of the SET pin creates a 0.1 % error").
  RSET + CSET sit on the quiet SET node, grouped **away from** the noisy VIN
  decouple.
- **Kelvin / 4-terminal sensing** (p13/p16): OUTS senses directly at COUT and
  the load; the RSET ground side and RILIM are Kelvin'd to the GND pin; the
  GND sides of CSET / COUT / CIN tie together at a **star** near the part.
- **Exposed pad = GND** (pin 11, "must be soldered to PCB", p2) → the
  *thermal-via* intent (p22: "plated through-holes can also be used to spread
  the heat"). Because the EP **is** GND, the heat-sink copper and the ground
  return are the **same** copper — no loop-vs-thermal SW/GND split (cf. lt8640).
- **No hot loop**: a linear regulator has no switching commutation loop, so the
  *loop-via* gate stays OFF — the loop-via negative control (like ams1117).

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette;
   U1 uses the vendored real DFN-10-1EP land pattern with center GND thermal pad).
2. The 8 companions sit in a labeled grid palette (ref + value on silk, ratsnest
   showing the nets), IC at top, generous Edge.Cuts, **no pours**. Drag each into
   the **datasheet-faithful** arrangement (LT3045 / DC2491A demo, Figure 8): CIN
   (C1) tight to VIN+GND (W); COUT (C2, stability-critical) on the OUT node (E)
   with OUTS Kelvin'd directly to it; RSET (R1) + CSET (C3) on the quiet SET node
   (S), guard-ring-able and away from VIN; RILIM (R2) Kelvin'd to the GND pin (SW);
   PG divider R3/R4 + PG pull-up R5 by PGFB/PG.
3. Correct orientation (each part's active pad toward its IC pin), tight clusters,
   the GND-side star (CSET/COUT/CIN grounds tied together), thermal vias under the
   GND pad to the ground plane. Your eyeball is the bar.
4. (Ideal) route it + ground plane so it doubles as routing/SI ground truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — ADI LT3045 Rev D (pinout p2/p12-13; layout p15-22, Figure 8).
  Co-located for self-containment.
- `spec.json` — datasheet-faithful circuit. U1 = the vendored real footprint;
  binds **0 unresolved** against the `lt3045` recipe (keepout victims SET / OUTS /
  PGFB all resolve).
- `footprints/LT3045_DFN10.kicad_mod` — **vendored REAL land pattern**, from the
  KiCad stock `Package_DFN_QFN:DFN-10-1EP_3x3mm_P0.5mm_EP1.65x2.38mm` (free stock
  tier via `generate_part`). The blank paste-only subdivision apertures were
  stripped so **every pad is numbered** (1-10 + EP 11); pad numbering matches the
  recipe pin_map. DRC-clean (no pad overlaps).
- `good_placement.*` — the scaffold project (generated; no `.kicad_prl`).
- Recipe: `kicad_mcp/authoring/recipes/library/lt3045.json` (DRAFT, provenance-tagged).

## Status
Scaffold 2026-06-17: datasheet + spec + recipe DRAFT + **vendored real DFN-10-1EP
footprint** + scaffold project + render. Recipe binds 9 nets / **0 unresolved**;
footprint DRC-clean; scaffold DRC 0 errors / 0 warnings, ERC 0/0.
**GOOD placement: TODO (user).**
