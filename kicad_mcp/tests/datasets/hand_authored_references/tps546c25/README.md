# tps546c25 — PCB placement reference (hand-authoring scaffold)

TPS546C25, a 35-A/phase single-IC integrated-FET **synchronous buck** (D-CAP4),
33-pin **WQFN-FCRLF** (4×5 mm) **with an exposed PGND thermal pad** (pin 33,
under the IC). Added 2026-06-16 as a **corpus problem example**: the **most
complex part in the set** — the first **stackable multi-phase** regulator
(1×/2×/3×/4× up to 140 A via the ISHARE current-share + TRIGGER interleave
buses) **with PMBus telemetry** and **35 A of output copper**.

> **This entry is the SINGLE-PHASE (standalone) representative.** The
> multi-phase / stacking aspect is **DEFERRED / research-grade** — see *Why
> deferred* below. ISHARE (pin 1) and TRIGGER (pin 3) **float** here.

## Why this part is here (what it stresses)
- **Fires BOTH via gates at once** — the first corpus part that does. The
  **loop-via** gate fires (4-layer board with a solid inner GND plane × a real
  PVIN/PGND commutation loop), AND the **thermal-via** gate fires (exposed PGND
  pad × 35 A "high power density" dissipation). Datasheet p153 demands a dense
  via farm: **≥3 PVIN vias** on the PVIN pad, **≥9 PGND vias** on the thermal
  pad (under the IC), plus ≥4 PGND vias near the input-edge PGND pins and ≥2
  near the phase-edge PGND pin. (Gating split:
  `design/strategic_via_stamping_scoping_2026-06-16.md` §1b.)
- **Kelvin remote sense** — the first corpus part with a differential sense
  pair. VOSNS (+, pin 24) / GOSNS (−, pin 25) "must be a pair of PCB traces with
  at least 12 mil trace width, … Kelvin sensing, … stay away from … inductor and
  SW nodes," shielded with ground planes above and below (p153). Captured as a
  keepout + the inner GND plane; the 12-mil width + above/below shield is **not
  yet a realized primitive** (recipe `_remote_sense_note`).
- **Quiet AGND island** — AGND (pins 26/31) + the MSEL1/MSEL2/PMB_ADDR/VSEL(FB)
  strap returns form a quiet analog-ground island tied to the PGND plane through
  a net-tie or 0 Ω resistor on the bottom layer near the under-IC vias (p153).
  Modeled as intent only (recipe `_agnd_island_note`); AGND and PGND are merged
  into one GND net in this DRAFT spec.
- **PMBus** — three open-drain telemetry lines (PMB_CLK 27, PMB_DATA 28,
  SMB_ALERT# 29) with pull-ups, routed away from the SW node.

## ⚠ Datasheet error — trust the pin TABLE, not the layout prose
The **layout-section prose (p153)** cites pin numbers (e.g. "PVIN pin 20") that
**contradict Table 4-1** (pin 20 = BOOT; PVIN = 7/18/32). This is a **known
datasheet error**: the prose pin numbers in the layout section are unreliable.
Every pin number in `spec.json` and the recipe `pin_map` is transcribed from
**Table 4-1 (Pin Functions)**, never the prose. (Recorded in the recipe
`_provenance._pin_table_vs_prose_WARNING`.)

## Why the multi-phase / stacking is DEFERRED
The TPS546C25 stacks 1×/2×/3×/4× ICs to 140 A: one **primary** controls Vout,
the **secondaries** current-share over the **ISHARE** bus (pin 1) and interleave
their switching over the **TRIGGER** bus (pin 3). Modeling 2×/3×/4× — a
symmetric IC array, the ISHARE/TRIGGER inter-IC daisy-chain, per-phase input/
output cap banks, phase-to-phase thermal + current balance, and matched routing
between phases — has **no emitter support today** and is the corpus's hardest
open layout problem (multi-IC symmetric placement + inter-IC bus routing). It is
a **dedicated future phase**, not attempted here. This entry models a single IC
with ISHARE/TRIGGER floating (recipe `_multiphase_note`).

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette;
   U1 uses the WQFN-FCRLF-33 land with its 3 underneath lands visible).
2. Drag each part into the **datasheet-faithful** arrangement (SLVSH95A layout,
   pp.152-153): **all power components on the top side** (input caps C1–C4 tight
   to PVIN/PGND; the inductor L1 on the SW land 10–15; output bulk C5–C9 in the
   hot loop on VOUT/PGND). Keep the **VOSNS/GOSNS Kelvin pair** away from the SW
   node and shielded by the GND plane. Put the VSEL/FB divider (R3/R4) and the
   MSEL1/MSEL2/PMB_ADDR straps (R6/R7/R8) on the **quiet AGND island**. PMBus
   pull-ups (R1/R2/R9) on the signal side.
3. Correct orientation (each part's active pad toward its IC pin), tight
   clusters, **≥9 thermal/return vias under the PGND pad** to the inner + bottom
   GND planes, **≥3 vias on the PVIN pad**. Your eyeball is the bar.
4. (Ideal) route it + the inner GND plane so it doubles as routing/SI ground
   truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — TI SLVSH95A (pinout Table 4-1; layout pp.152-153).
  Co-located for self-containment.
- `spec.json` — datasheet-faithful **single-phase** circuit. AGND + PGND merged
  to one GND net (DRAFT simplification); VOSNS+ folded into the VOUT net (the
  +sense Kelvin-connects to the output node); GOSNS− is the separate divider
  Kelvin-ground return. ISHARE/TRIGGER float.
- `footprints/WQFN-FCRLF-33.kicad_mod` — this repository's own land, written by
  `tests/_ti_lands_1114_assets.py` from TI SLVSH95A drawing 4229673/A (PDF pages
  161-163): 9 left + 6 SW pins on one comb + 9 right + 6 top perimeter pads, and the
  **3 large power lands UNDERNEATH the package** (31/32/33), with TI's mask and paste.
  Not compared with a fabricated board. It replaced a hand-authored file whose pads
  were up to 0.51 mm from TI's (#1114).
- `good_placement.*` — the scaffold project (generated). U1 on both boards is this
  land, put there by the same script; the other parts are still where the scaffold
  put them.
- Recipe: `kicad_mcp/authoring/recipes/library/tps546c25.json` (DRAFT,
  provenance-tagged, single-phase).

## Status
Scaffold 2026-06-16: datasheet + spec + recipe **DRAFT** + **WQFN-FCRLF-33
footprint** + scaffold project + render, single-phase. Recipe
loads and binds clean (30 companions, 0 unresolved); footprint DRC-clean.
**GOOD placement: TODO (user).** Multi-phase / stacking: **DEFERRED (future
phase).**
