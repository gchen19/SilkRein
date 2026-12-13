# tps7h4012 — PCB placement reference (hand-authoring scaffold)

TPS7H4012-SP / TPS7H4013, a **radiation-hardened** peak-current-mode
**synchronous buck** (integrated HS+LS FETs), 44-pin **HTSSOP (DDW) PowerPAD**
(6.1×14 mm, exposed thermal pad = pad 45). Vin 4.5–14 V, Vref 0.6 V (Vout set by
a divider into VSNS+), Iout 6 A (4012) / 3 A (4013), Fsw 100 kHz–1 MHz. Added
2026-06-16 as a **corpus problem example**. Provenance: TI **SNVSCU9B**, layout
guidelines p49 §10.4.1.

## Why this part is here (what it stresses)
- **First rad-hard / space-grade part** in the corpus — and the first to come in
  **two packages**: the 44-pin HTSSOP (DDW) PowerPAD modeled here, and a 20-pin
  ceramic **CFP (HLC)** space variant with a GND metal lid (pad 21), a different
  topology not modeled in this scaffold.
- **HTSSOP PowerPAD with an exposed thermal pad (pad 45, internally GND)** → the
  *thermal-via* intent: p49 connects the topside ground to the internal ground
  layers with vias *at the input bypass cap, at the output filter cap, and
  directly under the device* — a thermal path out of the PowerPAD (quote 1).
- **Three-way ground isolation** — the distinctive feature. The datasheet keeps
  **(a) analog GND** (pins 1,2 — the quiet reference; the VIN control-pin bypass
  cap returns here, *not* to power ground, quote 4), **(b) the topside PGND**
  (pins 16–22 — explicitly allowed to be *noisy*), and **(c) the thermal-pad
  ground** (pad 45, tied to GND only on the *inner* layers via the under-die via
  field, deliberately *not* required to touch the topside PGND, quote 2)
  separate. The pad-ground/topside-PGND isolation is what shields the
  device-reference ground from switch noise.
- **Heavily multiplied power pins** — SW = 23–34 (**twelve** pins), PVIN = 11–15,
  PGND = 16–22. Each group is one net; the inductor lands on the 12 SW pins with
  the SW copper area minimized (quote 5).
- **No dedicated VOUT/FB pin** — the output is sensed *only* through the resistor
  divider into **VSNS+ (pin 42)** at 0.6 V Vref. The feedback trace is run as far
  from the inductor / SW node / power traces as possible (quote 6). Likewise
  **no BOOT pin** (bootstrap is internal).
- **Named hot loop is the INPUT loop** (PVIN/PGND): p49 asks to minimize "the
  loop area formed by the bypass capacitor connections, the PVIN pins, and the
  ground connections" (quote 3).

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (scaffold TODO —
   generate from `spec.json`; the HTSSOP-44 DDW PowerPAD footprint must be
   registered first, see Status).
2. Datasheet-faithful arrangement (SNVSCU9B p49): input bypass caps C1/C2/C3
   tight to the PVIN pins (11–15) and ground, minimizing the input loop area;
   VIN control-pin cap C6 returning to the **analog** ground trace (pins 1,2),
   not the PVIN power ground; inductor L1 close to the SW pins (23–34) with the
   SW copper area minimized; output filter caps C4/C5 on VOUT; FB divider R1/R2
   into VSNS+ (pin 42) and the COMP network R3/C8 kept **away** from the SW node
   and inductor; RT resistor R4 on pin 4; SS_TR cap C9 on pin 40. Your eyeball is
   the bar.
3. Correct orientation (each part's active pad toward its IC pin), tight power
   clusters, thermal/return vias under the PowerPAD (pad 45) and at the input /
   output caps into the ground plane. On a real multi-layer board, keep analog
   GND / topside PGND / thermal-pad GND as three regions stitched only on the
   inner planes.
4. (Ideal) route it + ground plane so it doubles as routing/SI ground truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — TI SNVSCU9B (pinout + layout p49 §10.4.1). Co-located for
  self-containment.
- `spec.json` — datasheet-faithful circuit. `HTSSOP-44` is a **placeholder**
  footprint (the catalog lacks it — registration TODO); each multiplied power
  group (SW 23–34, PVIN 11–15, PGND 16–22 + pad 45) is wired onto one net. Parse
  with `strict=False` until the footprint is registered.
- `good_placement.*` — the scaffold project (TODO).
- Recipe: `kicad_mcp/authoring/recipes/library/tps7h4012.json` (DRAFT,
  provenance-tagged).

## Status
Scaffold 2026-06-16: datasheet + spec + recipe **DRAFT**. **Footprint
registration (HTSSOP-44 / DDW PowerPAD), scaffold project, GOOD placement: TODO
(user).** The three-way ground isolation is documented intent for a multi-layer
gold board; on the 2-layer scaffold here the split collapses onto a single B.Cu
plane.
