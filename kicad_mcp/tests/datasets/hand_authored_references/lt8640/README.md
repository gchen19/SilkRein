# lt8640 — PCB placement reference (hand-authoring scaffold)

LT8640/LT8640-1, a 42 V / 5 A fully-integrated **synchronous step-down (buck)**
**Silent Switcher**, 18-lead 3×4 mm QFN (UDCF) **whose exposed pad is SW** (not
GND). Added 2026-06-17 as a **corpus problem example**: the **first plain buck**
in the set (the most common regulator topology, previously untested), and the
introduction of a **new archetype — the SPLIT-SYMMETRIC HOT LOOP**. See
`design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses)
- **Split-symmetric hot loop (new archetype).** A buck's hot loop is the
  *input* commutation loop (input cap → VIN → internal high+low FETs → GND).
  This part realizes it **twice, symmetrically**: one 1 µF input cap at
  **VIN1/GND1**, a second at **VIN2/GND2** on the **opposite package edge**, so
  the two high-di/dt loops carry anti-parallel current and their magnetic fields
  **cancel** (the Silent Switcher trick). The intent is **not one small loop but
  two matched small loops** — the rubric's loop archetype must score this as a
  **matched pair** (both enclosed areas ≤ floor AND `|area_W − area_E|` small),
  which is new vs. every single-loop corpus part. Datasheet p14 names CIN1/CIN2
  explicitly and asks both loops "as small as possible." (Recipe `_hot_loop_note`.)
- **A/B vs. the boost parts** (TPS61235, TPS61088): a synchronous switcher where
  the hot loop is on the *input*, not the output — controlled contrast for the
  loop archetype.

## ⚠ Connectivity trap — the exposed pad is SW, NOT GND
The datasheet is explicit (p2): **"EXPOSED PAD (PINS 21, 22) ARE SW, SHOULD BE
SOLDERED TO PCB."** The two under-package pads (21/22) solder to the **SW**
copper for thermal + electrical (p11/p15) — they are **not** a ground return.
Mis-stitching them to GND is a **dead short**. (Contrast TPS59124/TPS56A37,
where the exposed pad *is* GND.) The **GND thermal-via array** belongs under the
**GND1/GND2 pins** (6/7, 10/11), extending the inner/bottom ground planes
(p15/p23) — a *distinct* under-IC copper intent from the SW exposed pad. So this
part has **two separate under-IC thermal-copper roles**: SW (exposed pad) and
GND (via farm at the GND pins).

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette;
   U1 uses the genuine **LT8640_UDCF** land pattern — 2 SW exposed pads 21/22
   under-package, depopulated pins 5/12).
2. The 12 companions sit in a neutral **labeled grid palette** (ref + value on
   silk, ratsnest showing the nets), IC at top-centre, generous Edge.Cuts, **no
   pours**.
3. Drag each part into the **datasheet-faithful** arrangement (ADI LT8640 Rev G
   layout, p14): the **SPLIT-SYMMETRIC** input caps — **C1 at VIN1/GND1** on one
   edge and **C2 at VIN2/GND2** on the opposite edge, each tucked as tight as
   possible to its pins so the two loops are small and matched; the 4.7 µF bulk
   cap C3 near VIN1/VIN2; the inductor L1 on the SW node; the BST cap C4 near
   BST/SW; the INTVCC cap C5 and BIAS cap C6; the FB divider R1/R2 + feedforward
   C8 and the RT resistor R3 **away from SW and BOOST** (p14: "keep the FB and RT
   nodes small so the ground traces shield them from the SW and BOOST nodes").
   Keep SW and BOOST nodes small. Your eyeball is the bar.
4. Correct orientation (each part's active pad toward its IC pin), tight
   clusters, **GND thermal-via array under the GND1/GND2 pins** into the inner +
   bottom ground planes (the SW exposed pad solders to SW copper — do **not**
   stitch it to GND). Your eyeball is the bar.
5. (Ideal) route it + the inner GND plane (p14 / Fig. 1: "GROUND PLANE ON LAYER
   2") so it doubles as routing/SI ground truth.
6. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — ADI "LT8640/LT8640-1" Rev G (pinout p2; layout p14;
  thermal/vias p15/p23). Co-located for self-containment.
- `spec.json` — datasheet-faithful buck circuit (4-layer). U1 = the genuine
  **LT8640_UDCF**. The split is in the two VIN input caps: **C1 → VIN1 (pin 4)**,
  **C2 → VIN2 (pin 13)** — opposite edges of the package (pin 4 is the +Y / bottom
  edge, pin 13 the −Y / top edge).
- `footprints/LT8640_UDCF.kicad_mod` — the **genuine** ADI/Linear UDCF land
  pattern ("20(18)-Lead Plastic Side Wettable QFN, 3×4 mm", LTC DWG 05-08-1617;
  pulled via generate_part LCSC tier, C580326 = LT8640EUDC#PBF). Has the correct
  **depopulated numbering (pins 5, 12 absent)** and exactly **two under-package
  SW exposed pads (21, 22)** — NOT the uniform KiCad stock UDC-QFN-20-4EP.
  DRC-clean. The 2-EP depopulated land pattern is load-bearing for the under-IC
  SW-copper geometry.
- `good_placement.*` — the scaffold project (generated; neutral palette, no
  `.kicad_prl`).
- Recipe: `kicad_mcp/authoring/recipes/library/lt8640.json` (DRAFT,
  provenance-tagged; the split is two VIN `decouple` companions with opposite
  `side_hint`).

## Status
Scaffold 2026-06-17: datasheet + spec + recipe **DRAFT** + **genuine LT8640_UDCF
footprint** + scaffold project + render. `parse_spec(strict=True)` passes; recipe
binds **0 unresolved** (the two VIN input caps anchor to **opposite edges** —
C1 → pin 4 (VIN1), C2 → pin 13 (VIN2) — via the split-rail binder); footprint
DRC-clean. **GOOD placement: TODO (user).**
