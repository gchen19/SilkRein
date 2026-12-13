# lm2662 — PCB placement reference (hand-authoring scaffold)

LM2662, a CMOS **switched-capacitor charge-pump** voltage converter, 8-pin SOIC
(D), wired as its headline **voltage inverter** application (VOUT = -V+). Added
2026-06-16 as a **corpus problem example** filling **gap #4**: the first
**inductor-less hot loop**. The high-di/dt path here is the **flying-capacitor**
switch path (CAP+/CAP-) + the output reservoir cap — there is **no SW
commutation node and no inductor at all**. See
`design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses) — the gate-B negative edge
- A fast **hot loop IS present** (datasheet p18 §11.1: *"The high switching
  frequency and large switching currents of the LM2662/LM2663 make the choice of
  layout important"*; the flying cap C1 switches at fOSC carrying the largest
  di/dt) — **but there is no SW node and no inductor.** The part *"uses two low
  cost capacitors … without the cost, size, and EMI related to inductor based
  converters"* (p1 §3).
- This is the **gate-B NEGATIVE EDGE** for the loop-via gate
  (`design/strategic_via_stamping_scoping_2026-06-16.md` §1, §3): the loop-via
  gate's gate-B structural proxy — *"an inductor/SW companion, or a `hot_loop`
  naming SW/PGND"* — must **NOT** fire here even though a fast loop exists. The
  recipe's `hot_loop` names **CAP+/CAP-** (not SW/PGND) and there is **no**
  `role:"inductor"` companion: both halves of the proxy are deliberately false.
  The whole reason this part is in the corpus is to prove the proxy does not
  over-fire merely because a hot loop is present.
- It is also neither a thermal-via case (no exposed pad on the D package) nor a
  loop-via case (gate A fails too — GND pours only on B.Cu, no inner plane). So
  it gets **ordinary `gnd_stitch` returns only**, with the CIN/COUT grounds
  joined at one point near the GND pin (p18 §11.1).

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette;
   U1 uses the generic catalog `SOIC-8` footprint — standard D land pattern, no
   exposed pad).
2. Drag each part into the **datasheet-faithful** arrangement (SNVS002E §11.1
   Layout Guidelines, p18): flying cap C1 tight across **CAP+(2)/CAP-(4)** with
   short wide traces (the hot loop); input cap C3 tight to **V+(8)/GND(3)**;
   output reservoir cap C2 tight to **OUT(5)/GND(3)**; CIN + COUT returns brought
   together at **one point** as close to the GND pin as possible.
3. Correct orientation (each cap's pads toward its IC pins), tight clusters,
   short wide traces. **No inductor, no diode** — a two-cap charge pump. Your
   eyeball is the bar.
4. (Ideal) route it + a B.Cu ground plane so it doubles as routing/SI ground
   truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — TI SNVS002E (pinout p3, table-verified; layout p18 §11.1).
  Co-located for self-containment.
- `spec.json` — datasheet-faithful **voltage inverter** circuit: U1 = `SOIC-8`,
  flying cap C1 (CAP+/CAP-), input cap C3 (V+/GND), output reservoir cap C2
  (OUT/GND), complete nets incl. the negative OUT rail + GND. Net nodes use IC
  **pin numbers** (default `Conn_01x08` symbol): V+=8, OUT=5, GND=3, CAP+=2,
  CAP-=4; FC(1) tied to V+ (150 kHz), LV(6) tied to GND, OSC(7) left open.
- `good_placement.*` — the scaffold project (generated).
- Recipe: `kicad_mcp/authoring/recipes/library/lm2662.json` (DRAFT,
  provenance-tagged).

## Status
Scaffold 2026-06-16: datasheet + spec + recipe DRAFT + generic `SOIC-8`
footprint + scaffold project + render. Recipe binds 3/0 (0 unresolved, 0
warnings); footprint DRC-clean. Renders:
`renders/phase19/corpus-lm2662-2026-06-16/`. **GOOD placement: TODO (user).**
**Follow-up:** fab-exact land pattern is the generic `SOIC-8` (topology-faithful,
not fab-exact); hand-authored gold board is the user's step.
