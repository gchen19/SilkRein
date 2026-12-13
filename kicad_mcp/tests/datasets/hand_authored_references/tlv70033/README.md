# tlv70033 — PCB placement reference (hand-authoring scaffold)

TLV70033 (TLV700-family, 3.3 V fixed), a 200-mA **low-IQ LDO** in **SOT-23-5
(DDC)** — no exposed thermal pad. Added 2026-06-16 as the corpus's **second
LDO**, at the **tiny / low-power / handheld** end (vs AMS1117's 1-A SOT-223 with
a heat-dissipating tab). It broadens **package + dissipation** coverage. See
`design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses)
- **No switching commutation loop** (an LDO) → the loop-via gate stays OFF, same
  as AMS1117. Confirms the gating doesn't over-fire on a non-switcher.
- **Cap-stability placement dominates.** Both the 1-µF input and 1-µF output
  ceramics are part of keeping the regulator stable (the OUT cap is its frequency
  compensation, datasheet p13). Layout rule (p15, §10.1): *"Input and output
  capacitors should be placed as close to the device pins as possible"* and
  *"the ground connection for the output capacitor should be connected directly
  to the GND pin of the device."* This is the layout-critical concern — **not** a
  hot loop.
- **Thermal is MARGINAL** (the contrast with AMS1117). SOT-23-5 has **no exposed
  thermal pad** (thermal-via gate C OFF) and dissipation is small
  (Vin ≤ 5.5 V, Iout ≤ 200 mA; RθJA = 235.9 °C/W relies on free board area, not a
  tab). The datasheet's only thermal-via remark is soft (p16: *"plated
  through-holes … also improves heatsink effectiveness"*) plus the optional NC
  tie (p4). So this is the **loop-OFF, thermal-MARGINAL** corner — where AMS1117
  is loop-OFF, thermal-ON. No thermal-via field is asserted.
- **NC pin trap.** Pin 4 = N/C: *"No connection. This pin can be tied to ground
  to improve thermal dissipation."* (p4). It carries no signal; the scaffold ties
  it to GND (the datasheet's recommended option), the recipe adds no companion
  for it. Leaving it floating is equally valid. Do not route NC as a net.

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral palette scaffold,
   generated from `spec.json` with `place_board=True`).
2. Datasheet-faithful arrangement: input cap C1 close to IN+GND; output cap C2
   (1 µF, stability/frequency-compensation) close to OUT, with its GND directly to
   the device GND pin. R1 (EN pull-up to IN) near the EN pin. NC (pin 4) tied to
   GND. Tight cap-to-pin spacing is the bar — your eyeball is the metric.
3. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — TLV700 series, SLVSA00E Rev E (pinout p4 §5; layout p15 §10.1;
  caps p13 §8.2.2.1; thermal/dissipation p15-16 §10.3-10.4). Co-located.
- `spec.json` — datasheet-faithful circuit (`SOT-23-5` footprint; IN=1, GND=2,
  EN=3, NC=4, OUT=5; 1 µF input + 1 µF output caps; EN pull-up to IN; NC→GND).
- `good_placement.*` — the neutral-palette scaffold project.
- Recipe: `kicad_mcp/authoring/recipes/library/tlv70033.json` (DRAFT,
  provenance-tagged).
- Renders: `renders/phase19/corpus-tlv70033-2026-06-16/`.

## Status
Scaffold 2026-06-16: datasheet + spec + recipe DRAFT + neutral-palette scaffold +
renders. Recipe binds 0-unresolved; spec strict-parses; footprint DRC-clean.
**GOOD placement: TODO (user).** Footprint = generic catalog `SOT-23-5`
(topology-faithful 5-pad land, no exposed pad — correct for DDC); fab-exact land
dims are a follow-up.
