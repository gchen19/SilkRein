# Root cause — cluster_u2 (TPS61235 boost) ERC failure

**Symptom:** `ELEC ok=False`, `unconnected=2`, `netlist_ok=False`. The clutter/oracle floors
pass it; the ERC floor (`erc_floor.py`) and the user's eyeball catch it.

## The break (from `netlist_diff`, confirmed against the cut spec)
The boost **input rail `+VSYS`** should be one net:
```
+VSYS  = { U2.3 (VIN), C9.1, C10.1, L2.2 }        # VIN + 2 input decaps + inductor INPUT pin
```
The emitter fragments it into three:
```
{ U2.3, C9.1 }     # only the FIRST input decap reaches VIN
{ C10.1 }          # second input decap  — ISLANDED
{ L2.2 }           # inductor input pin   — ISLANDED
```
`L2.2` and `C10.1` are the two `unconnected_wire_endpoint`s. (`Net-(L2-Pad1) = {L2.1, U2.2 SW}`
is fine — the switch side is wired; `J3` is a DNP connector, benign.)

## Why — two distinct recogniser/placer gaps
1. **Boost inductor return not wired (the P0 Device:L gap).** The output stage recognised as
   **`buck_out`** — but u2 is a **BOOST** (TPS61235), not a buck. In a buck the inductor's far
   end is the OUTPUT (already the anchor's driven node), so the motif only wires the switch side
   and assumes the far end is handled. In a **boost the inductor's far pin returns to the INPUT
   rail** (`L2.2 → +VSYS`). The `buck_out` motif has no notion of that return, so `L2.2` is
   never connected → islanded. This is the known "no Device:L / switching-stage recogniser"
   P0 gap, made concrete: the topology is direction-specific and the buck motif mis-models boost.
2. **Second same-rail input decap islanded.** `+VSYS` carries TWO input decaps (C9, C10). The
   decap handling connects ONE to the rail (C9) but the co-rail sibling (C10) gets no `+VSYS`
   connection → islanded. (The motif fans one decap per power pin/rail-side; a second decap on
   the same rail is dropped from the net.)

## Fix direction (NOT done — root-cause only)
- A real **switching-stage recogniser** that reads the inductor's two pins by ROLE from the
  anchor: one pin on the switch node (`SW`/`LX`), the other on either the input rail (boost) or
  the output rail (buck), decided by which IC pin the anchor exposes. Wire BOTH inductor pins to
  their named nets. (Ties into the existing `inductor_bridges_sw` oracle rule + the dcdc
  top-bridge work — but that bridge currently assumes the SW→output direction.)
- **Multi-decap-per-rail fan:** when N decaps share a power rail, every one must connect to the
  rail net (power symbol per cap, or a shared rail stub), not just the first.

## FIX STATUS (2026-06-21)
- **Gap 1 (inductor rail-end) FIXED** — `5e0c1cc`. Root cause was NOT the recogniser (which
  correctly classifies u2 as boost, rail_net=+VSYS) but the **serializer junction emitter**:
  `_junction_points_from` only dotted ≥3 coincident wire ENDPOINTS, missing T-junctions (a wire
  endpoint on another wire's MIDSPAN), which KiCad also needs a dot to bond. The boost inductor
  rail-end leg T's into the input-rail bus → islanded. Fix = net-aware T-junction detection (only
  bond same-net Ts). u2 `unconnected 2→1`; synthetics stay whole; zero golden regression.
- **Gap 2 (second input decap C10) OPEN** — the remaining `unconnected=1`. `place_decoupling`
  (placer.py:~521) carries the rail glyph only on the FIRST cap per `(net, pin)`; `+VSYS` is a
  NAMED rail (no `power_symbol_for` match → label path, not a power symbol), so the rail node is
  not consistently named and C10's label-only tie doesn't bind to the (unlabeled) `+VSYS`
  wire-net `{U2.3, C9.1, L2.2}`. FIX DIRECTION: either (a) wire every same-(net,pin) cap to the
  shared rail node (physical bond, label-free), or (b) make custom supply rails (`+VSYS`/`+3V0`/
  `+VDC`/`VBUS`) emit a power SYMBOL so the whole node binds by name (bigger — changes the E-A2
  named-rail-label convention + churns goldens). This is the **decap/label-binding family**, NOT
  the inductor stage.

## Relationship to the other broken clusters
Same family of gap: u4 (buck) islands the EN decap (C23) + mis-wires the RSEL divider (R12);
u5 (USB) islands 2 of 4 pull-ups (R23/R24) + the REF divider (R6) + the indicator R (R27). The
common thread is **appendage nets whose connection the recogniser assumes is expressed by drawn
copper but isn't** — partly the deliberate E-B1a/E-B1b label-suppression trade (clutter_floor
notes "those pins now read as unconnected in ERC"). The ERC floor now makes every one of these a
tracked, ratcheted debt; clearing them is the per-cluster "complete" milestone and the
precondition for stitching.
