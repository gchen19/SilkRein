# ltm4644 — PCB placement reference (hand-authoring scaffold)

LTM4644 (Analog Devices), a **quad-output step-down µModule regulator**, 4 A per
output (5 A peak), 4 V–14 V input, 77-ball BGA (9 × 15 × 5.01 mm). Added 2026-06-17
as a **new corpus archetype: the µMODULE** — the switching controllers, power
FETs, **inductors** and support components are **all integrated inside the
package** (datasheet p1). See `design/datasheet_corpus_expansion_2026-06-16.md`.

## Why this part is here (what it stresses)
- **Regulator-in-package → NO board hot loop.** Unlike the discrete switchers
  (LT8640 buck, TPS61088/TPS61235 boost), there is **no board-level SW node, no
  board inductor, and no board commutation loop to minimize** — the high-di/dt
  loop is entirely internal. The recipe carries **no `hot_loop`, no SW `wide_net`,
  no SW→FB keepout** on purpose (`ltm4644.json` `_hot_loop_note`).
- **Four independent channels.** The board collapses to **per-channel
  decoupling**: one input ceramic at each VINx/GND, one output ceramic at each
  VOUTx/GND (p6 "directly between these pins and GND pins"), a VIN bulk cap (p1
  typical app "22 µF ×2"), and a per-channel FB resistor (p6: "an additional
  resistor between the FB and GND pins"). The internal 60.4 kΩ top FB resistor
  means only the bottom divider resistor is external.
- **Thermal/power-spreading vias + ground plane.** p26: "Place a dedicated power
  ground layer underneath the unit"; "use multiple vias for interconnection
  between top layer and other power layers" — these are **power/thermal-spreading
  vias** (conduction loss + heat spread), **not** commutation-loop return vias
  (the loop is internal). Modeled as the recipe's GND plane + `gnd_stitch`.
- **SGND single-point split.** p7: SGND (ball F7) "is connected to GND internally
  through single point. Use a separated SGND ground copper area … A second
  connection between the PGND plane and SGND plane is recommended on the backside
  … underneath the module." Modeled as the recipe's **SGND island pour** tied to
  GND at one point (the analog/power-ground split).

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor (neutral grid palette;
   U1 = the **real** LTM4644 BGA-77, with all 77 balls named by BGA coordinate).
2. Drag each part into the **datasheet-faithful** arrangement (Figure 32
   "Recommended PCB Layout", p26): per-channel input ceramic (C1–C4) **directly
   between its VINx and GND** balls; the VIN bulk cap (C5) on VIN1; per-channel
   output ceramic (C6–C9) **directly between its VOUTx and GND** balls; FB
   divider resistors (R1–R4) at each FBx, tucked toward the signal/SGND edge.
3. Large copper for the high-current VINx / GND / VOUTx; a dedicated GND plane
   under the module + multi-via stitching; a **separated SGND copper island**
   around the signal pins, tied to GND at one point under the module. Your
   eyeball is the bar.
4. (Ideal) route it + ground plane so it doubles as routing/SI ground truth.
5. Save. `derive_gold` measures it into the reference.

## Files
- `datasheet.pdf` — ADI "LTM4644/LTM4644-1" Rev G (pinout p6–7 + p33; layout
  Figure 32 / Layout Checklist p26). Co-located for self-containment.
- `spec.json` — datasheet-faithful quad-µModule typical-app. **Connectivity
  notes:** RUNx is tied **high to its own VINx** (always-enabled typical case);
  SGND (F7) is folded into the GND net (the SGND↔GND single-point tie is a
  PCB-layout concern carried by the recipe's SGND island pour, not a separate
  schematic net). This keeps the scaffold ERC-clean.
- `footprints/LTM4644_BGA77.kicad_mod` — the **REAL** vendored BGA-77 land
  pattern (LCSC **C108020**, easyeda2kicad BGA-77 L15.0×W9.0, 11 rows A–L × 7
  cols, 1.27 mm pitch). Pads named by **BGA coordinate** (A1…L7), matching the
  recipe `pin_map` exactly (VIN1=B3, VOUT1=A1, FB1=A7, GND=B1, SGND=F7, …).
  DRC-clean (0 violations).
- `footprints/LTM4644.kicad_sym` — the matching LCSC symbol (upgraded to
  KiCad-10 format), pins named by the **same** BGA coordinates so the schematic
  side resolves against the spec's ball-named nets.
- `good_placement.*` — the scaffold project (generated; **no `.kicad_prl`**).
- Recipe: `kicad_mcp/authoring/recipes/library/ltm4644.json` (DRAFT,
  provenance-tagged; µModule archetype).

## Gold-board shortcut
The datasheet lists **"Demo Boards and Gerber Files"** as a µModule design
resource (p36) and references "a test vehicle such as the demo board" (p17), but
**prints no specific DC#### demo-circuit number** in the body — do not cite one
as datasheet-verbatim. The in-datasheet layout reference is **Figure 32
("Recommended PCB Layout", p26)**. An ADI demo board / Gerber set (the DC2421A /
DC2378A µModule family on ADI's product page) is the gold-board candidate if a
fab-exact reference is wanted later.

## Status
Scaffold 2026-06-17: datasheet + spec + recipe DRAFT + **real vendored LTM4644
BGA-77 footprint + matching symbol** + scaffold project + render. Recipe binds
**15/0** (4 channels VIN1–4 / VOUT1–4 / FB1–4 + VIN1 bulk, 0 unresolved);
footprint DRC-clean; `parse_spec(strict=True)` OK; board DRC 0 errors; ERC 0
errors (`isolated_pin_label` on interface pins expected).
**GOOD placement: TODO (user).**
