# ams1117 — PCB placement reference (hand-authoring scaffold)

AMS1117-3.3, a 1-A **LDO** linear regulator, SOT-223 with a heat-dissipating tab
(pin 2 / VOUT). Added 2026-06-16 as a **corpus problem example**: the first
non-switching power part, and the part that **isolates the thermal-via intent
from the loop-via intent**. See `design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses)
- **No switching commutation loop** → the loop-via gate must stay OFF (a negative
  control that the gating doesn't over-fire).
- **But it dissipates real power** (up to 1.2 W) through its tab → the
  *thermal-via* gate fires (datasheet p5: "the heat dissipation capability of the
  PC board and its copper traces is used as a heat sink … junction-to-tab
  15 °C/W"). It is the only part where thermal fires while loop stays off — it
  isolates the two intents (`design/strategic_via_stamping_scoping_2026-06-16.md`
  §1b).

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (scaffold TODO — generate
   from `spec.json`).
2. Datasheet-faithful arrangement: input cap C1 close to VIN+GND; output cap C2
   (22 µF, stability/frequency-compensation) close to VOUT. The VOUT **tab** sits
   on a generous copper area (the heat sink); add thermal vias from the tab to the
   ground/heat-sink plane. Your eyeball is the bar.
3. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — AMS1117 series (pinout p1; thermal p5). Co-located.
- `spec.json` — datasheet-faithful circuit (`SOT-223` footprint; pin 2 = VOUT = tab).
- `good_placement.*` — the scaffold project (TODO).
- Recipe: `kicad_mcp/authoring/recipes/library/ams1117.json` (DRAFT, provenance-tagged).

## Status
Scaffold 2026-06-16: datasheet + spec + recipe DRAFT. **Scaffold project, GOOD
placement: TODO (user).**

## 2026-11-17 — GOOD board moved onto the real SOT-223 land (SR-2715)
The catalog `SOT-223` became KiCad's `SOT-223-3_TabPin2` land (lead column + a
separate tab pad, both numbered 2). The original hand placement put C2 above the
lead row and C1 below it, which on the real package puts one of them on the
moulded body and the tab, so it was re-laid on the new land, keeping its
intent: U1 rotated 90° (leads along the bottom edge, tab up), and both caps in
one row on the lead side. C2 sits under pins 1-2 with its GND pad by pin 1.
C1 sits under pins 2-3 with its VIN pad on pin 3 and its GND pad turned back
toward pin 1. Every rule in `layout_considerations` scores 1.00. The routing
was redone to match: VIN and VOUT run straight to their caps, the tab is tied
to lead 2, and a GND bus runs under the caps to pin 1.
DRC is clean and
the board is fully connected. `derived_reference.json` was regenerated with
`scripts/derive_pcb_gold.py ams1117 ams1117`.
