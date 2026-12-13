# Next session — u3 fanout: fix the buck power-topology understanding

**Status 2026-06-23.** The saturated-edge 2D fan (Slices 3a–3d) landed and took u3 from
**5 lethals → 0** (clean up-fan on the left edge, status LEDs fan down, INT clears the i2c bank,
polarity fixed). HEAD `1b89f09` on `greenfield-sch-motifs`, all gates green. Render:
`kicad_mcp/renders/schematic/2026-06-23/review-post-3d/cluster_u3.png`.

But the fan is built on a **placement that doesn't understand the BQ25622 buck power path**, which
caps how good it can get. Three coupled problems (user review):

## 1. L1 (inductor) is mis-connected — it must bridge SW ↔ SYS(+VSYS)
The BQ25622 is a buck: the switch node **SW (pin 16, RIGHT edge)** drives the inductor **L1**, whose
other end is the system rail **SYS (pin 9, LEFT edge) = +VSYS**. So L1 is the SW→SYS power-path
bridge. Today the recogniser places L1 as a plain stub at SYS only and leaves **SW** as a separate
right-edge exit port — the inductor is NOT drawn as the SW↔SYS bridge. This is the same
"switching-output-stage" motif `buck_output_stage` already draws as a TOP BRIDGE for u2 (boost) /
u4 (buck), but u3's BQ took a different path (cut-SW / SYS-only) and never bridged SW→L1→SYS.
- **Fix**: recognise L1 on u3 as the buck inductor bridging SW(pin16)→SYS(pin9). SW and SYS are on
  OPPOSITE edges here, so it's not the simple adjacent-pin top bridge — it needs a bridge route
  across/around the IC (or relocate so SW and SYS face the inductor). Reuse/extend
  `buck_output_stage`'s bridge logic; the recogniser keys the inductor's rail-end by NET (robust to
  the polarity-regen pin renames — see `inductor_bridges_sw` oracle rule, already 0/green).

## 2. C7 / C8 (10µF) are the SYS output decaps — they float disconnected
C7/C8 (+VSYS, 10µF each) are the **SYS-pin output decoupling** but the placer drops them floating in
mid-sheet with bare +VSYS labels, not tied to the SYS node. They belong AT the SYS pin (the buck
output stack), GND-down, like a `_rail_cap_column` off SYS.
- **Fix**: place C7/C8 as SYS output decaps on the +VSYS/SYS node (they share the rail with L1's
  SYS end). This is the output-cap fan the buck stage already does for u4's OUT — apply it to u3's
  SYS. Once L1+C7+C8 form a coherent SYS output stage, they stop floating (oracle
  `floating_unplaced_part` may improve) and stop crowding the fan region.

## 3. The fan only went UP — it must balance UP and DOWN
`place_edge_fan` split the left edge into up/down groups (§D 2b), but on u3 **all 6 appendages were
forced UP** because the **down region is occupied by the buck SYS/L1 stage + bootstrap** (the
integration's own note). So the "2D fan" is currently a 1D up-column — taller and more label-stacked
than necessary (the residual SOFT clutter: the left-column value labels / `Net-(C4-Pad1)` stubs).
- **Fix**: this is DOWNSTREAM of #1/#2. Once L1/C7/C8 are a proper SYS output stage placed
  deliberately (likely below-right, by SW/SYS), the down region opens up and the fan can put ~half
  the appendages DOWN for an even, shorter distribution. Then re-tune the up/down split (it already
  supports it — `_reserve_phase1` reserves the buck band; make the fan's down-group respect that
  reservation and fill the remaining open down-space).

## 4. Connection bugs the motif misses (add to the fix)
Two more missing-connection bugs on u3, same "doesn't understand the power path" root:

- **Pin 15 GND is not connected to GND.** The BQ25622's **GND (pin 15, RIGHT edge)** has no GND
  connection in the build — it needs a GND glyph/wire like any IC ground pin. The placer connects
  the AGND/PGND-style pins on some ICs but missed U3.15 here. Fix: ensure the IC's GND pin(s) get a
  GND power symbol (the `gnd_pin_glyph` motif) — verify all of u3's ground pins are covered, not
  just pin 15.
- **PMID decaps C2 (10µF) + C3 (0.1µF) are missing.** **PMID (pin 17, RIGHT edge)** is the
  internal-rail node and needs its bypass pair C2/C3 placed + tied to PMID, GND-down — the motif
  doesn't place them. First CHECK cluster membership: C2 may be assigned to a different cluster in
  `cluster_assignments.json` (the D4→u5 case showed mis-assignment happens), so it may need a
  cluster fix before the decap recogniser can anchor it on PMID. Then place C2/C3 as the PMID
  decoupling stack (like the SYS C7/C8 stack in #2). Confirm netlist-whole after.

These are CONNECTIVITY fixes (an unconnected GND pin / unplaced PMID decaps), so they'll show in
`erc_floor` (unconnected) and the oracle `floating_unplaced_part` — good gates to drive them to 0.

## Sequencing for next session
The root is **#1 (buck topology recognition)** — fix it first; #2 (SYS decaps) falls out of the same
output-stage understanding; #3 (balanced fan) is then a re-tune once the down region is freed.
This is "the placer needs to understand the buck power path," not a fan-router tweak. Gate as
before: u3 stays 0-lethal + netlist-whole, golden 18 byte-identical, u2/u4/u5 unchanged, eyeball u3.
The machinery is all in place (`edge_fan.py`, `buck_output_stage`, the reservation layer, the
`leg_through_sibling_body` + `inductor_bridges_sw` oracle rules) — this is a recogniser/placement
understanding job, not new infrastructure.
