# tps59124 — PCB placement reference (hand-authoring scaffold)

TPS59124 (RGER), a **dual** adaptive-on-time D-CAP synchronous buck
**controller**, 24-pin VQFN (RGE), 4×4 mm, with an exposed center PowerPAD
(pin 25). Added 2026-06-16 as a **corpus problem example**: the first
**dual-channel / multi-rail** part, the first **controller** (external FETs +
inductors), and the part that carries the **EPAD-is-not-PGND** thermal trap.
See `design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses)
- **First dual-channel / multi-rail part** → two *independent* channels (CH1
  1.05 V / CH2 1.5 V), each with its own EN / PGOOD / FB / TRIP / switch node
  (LL1 / LL2) and its own hot loop. The recipe/placer must keep the two
  channels' analog and switching groups on their own sides without
  cross-coupling — a stress the single-rail fixtures (ams1117, tps61088,
  tps61235, bq25622) can't pose.
- **First CONTROLLER (external power stage)** → unlike every prior corpus part
  the power FETs (Q1–Q4) and inductors (L1/L2) are **off-chip**. There is **no
  IC VIN pin**: the 3–28 V conversion input is the **high-side-FET drain**
  (net `VIN_PWR`), and the IC's only supply is the 4.5–5.5 V control rail
  (`V5IN`/`V5FILT`). The commutation loop lives on the external half-bridge —
  the IC participates only through its gate drivers (DRVHx/DRVLx) and the
  PGNDx return. This breaks the "SW node + inductor sit at the IC" assumption
  baked into the integrated-converter recipes (see the recipe's
  `_draft_external_halfbridge`).
- **EPAD-is-not-PGND trap** → the exposed PowerPAD (pin 25) must via-stitch to
  the internal **ground** plane for heat (datasheet p17(4): "two by two or more
  vias … 0,33-mm … to the internal ground plane"), **but** the same paragraph
  says "**Do NOT connect PGNDx to this thermal land underneath the package**."
  So the thermal-via intent fires on the pad → GND plane, while the PGND return
  is a *separate* copper path that must steer clear of the pad. This is the
  loop-vs-thermal separation (`design/strategic_via_stamping_scoping_2026-06-16.md`
  §1b) with an extra "PGND must not touch the pad" constraint — the part's
  defining layout hazard.

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (scaffold TODO —
   generate from `spec.json` once a real VQFN-24 footprint is registered).
2. Datasheet-faithful arrangement (SLUSA58 p1 typical application + p17 layout):
   - Per channel, build the external half-bridge tight: HS FET (Qx) drain on
     `VIN_PWR`, its source + LS FET drain + inductor near-end gathered on the
     **LLx** node "as short and wide as possible" (p17(1)); LS-FET source on
     PGNDx; input cap return + LS source + Vout-cap ground "gathered as close
     as possible" (p17(1)).
   - Keep all **sensitive analog** (VOx, VFBx, GND, ENx, PGOODx, TRIPx, V5FILT,
     TONSEL) **away** from the switching nodes (LLx, DRVLx, DRVHx, VBSTx) —
     p17(2). Split CH1 to one side, CH2 to the other; shield the FB traces over
     the internal ground plane.
   - Gate-drive traces (DRVHx/DRVLx) **short**, ≥ 0.65 mm (25 mils) — p17(3).
   - BST cap (C5/C6) across VBSTx↔LLx; FB divider (R5/R2, R6/R4) on VFBx away
     from the switch node; TRIP resistor (R1/R3) from TRIPx **to GND**, away
     from the switching node (p17(6)).
   - V5IN→V5FILT RC filter (R7 + C7): place the filter cap **within 12 mm** of
     the device (p17(5)).
   - **EPAD**: via-stitch pin 25 → ground plane for heat; **keep PGND1/PGND2
     OFF the pad** (p17(4)).
3. Correct orientation, tight per-channel clusters, two hot loops. Your eyeball
   is the bar.
4. (Ideal) route it + ground plane so it doubles as routing/SI ground truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — TI SLUSA58 (pinout p1; layout guidelines p17). Co-located
  for self-containment.
- `spec.json` — datasheet-faithful **dual-channel** circuit. Footprints are
  **placeholders** against the minimal catalog: `U1 = QFN-32` stands in for the
  genuine RGE VQFN-24 (24 pins + EPAD = pin 25 — QFN-32 is the only catalog QFN
  with ≥ 25 pads so the spec parses; pins 26–32 are unused). FETs `SOT-23-6`
  stand in for the datasheet's power MOSFETs (IRF7821 HS / IRF8113 LS, really
  PowerPAK/SO-8 class); FET pin model is a placeholder (pad 1 = source,
  2 = gate, 3 = drain). Inductors `1206`. The genuine 4×4 VQFN-24 (RGE)
  exposed-pad footprint is a **registration TODO**.
- `good_placement.*` — the scaffold project (TODO).
- Recipe: `kicad_mcp/authoring/recipes/library/tps59124.json` (DRAFT,
  provenance-tagged; several modeling choices marked `_draft_*`).

## Status
Scaffold 2026-06-16: datasheet + spec + recipe **DRAFT**. **Footprint
registration (real VQFN-24 + the power FETs), scaffold project, GOOD placement:
TODO (user).** The external-half-bridge modeling and the single-field
`hot_loop` / `keepout` / `local_power_pours` (which under-express a two-channel
part) are judgment calls flagged in the recipe — review before promoting out of
DRAFT.
