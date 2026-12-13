# Status — u3 item 1 (L1 SW↔SYS buck bridge) DONE

**2026-06-23, `greenfield-sch-motifs`.** Item 1 of `NEXT_SESSION_u3_buck_topology.md` is
landed and gate-green. See that doc for the full scope; this records how #1 was resolved.

## Root cause — not geometry, a split net

The handoff framed #1 as "draw a bridge across/around the IC (SW pin 16 RIGHT, SYS pin 9 LEFT,
opposite edges)." But u2 (boost) and u4 (buck) already TOP-BRIDGE across opposite left/right
edges and stay clean — opposite edges were never the blocker. The blocker was a
**net-fragmentation extraction artifact** (same class as the STAT/CE split that
`reconcile_split_pin_nets` repairs):

```
Net-(C4-Pad1)   = [C4.1, L1.2]        # the switch node, as the inductor + bootstrap cap see it
Net-(U3-Pad16)  = [U3.16 (SW)]        # the BQ's SW pin, split off into a DEAD single-node stub
```

The SW pin was electrically **disconnected** from the inductor in the emitted schematic
(different labels), so the buck recogniser couldn't see SW→L→SYS and the inductor drew as a
cut-SW stub with `U3.16` floating as a bare exit port.

## Fix — reconcile the switch node + saturation-gate the draw

1. **`reconcile_switch_node_nets`** (in `_validate_solar_clusters_2026-06-20.py`, beside the
   STAT/CE reconcile; runs in `build_subspec` when `reconcile=True`). Finds the switch node by
   its canonical signature — a net carrying BOTH a `Device:L` pad AND a `Device:C` pad whose
   other pad is on a BTST-named IC pin (the bootstrap cap) — and merges each isolated SW-named
   IC pin net into it. u3: `Net-(U3-Pad16)` → `Net-(C4-Pad1)` = `[C4.1, L1.2, U3.16]`.
   Conservative: only fires on an isolated single-node SW-pin stub with exactly one switch node
   in the cut. u2/u4 (SW already on the multi-node inductor net) and u5 (no switcher) untouched.

2. **`_output_edge_saturated` demote** (in `auto.py`, the inductor recogniser). Once the SW pin
   joins the inductor net, the recogniser WOULD flip to the top-bridge draw — which collides
   with u3's saturated SYS edge (verified empirically: 10 lethals, the VOUT fan + rail leg split
   the output node). So a buck whose OUTPUT edge is saturated (≥5 appendage pins on that edge AND
   demand > 1.5·pin_span — the SLICE3 criterion, counted straight from the netlist so it's
   recogniser-order-independent) is **demoted to the cut-SW labelled-node draw**. The reconciled
   SW pin stays an exit port carrying the SW-node net, so it binds the inductor's labelled stub
   by name. Measured: u2 VIN/VOUT = 3/4 appendage pins, u4 OUT = 3 → keep top bridge; u3 SYS = 9
   → demote.

**Design choice:** for an opposite-edge SATURATED buck the SW node is a labelled stub (standard
datasheet practice), NOT a wire snaked across the IC. Electrically identical, visually cleaner,
and it reuses the proven gate-green cut-SW draw.

## Result

u3 SW switch node now unifies `U3.16 ↔ L1.2 ↔ C4.1` (render: `Net-(C4-Pad1)` bound at the SW
pin, the bootstrap cap, and the inductor stub), with C7/C8 the +VSYS output stack. The geometry
is **byte-identical to baseline** (u3 lex `(0,4,7,26)`) — a pure connectivity-correctness win.

Gates green: erc_floor 10/11 (u3 unconn=1 = J7 DNP, netlist_ok=True), clutter_floor, oracle_floor
(`inductor_bridges_sw` still 0), golden harness 18 synthetic byte-identical / 17 pre-existing
missing-canon, toys (buck_cutsw / bootstrap_cap / bq / powertree) netlist-whole, u2/u4 still
bridge, u5 unchanged. Renders: `kicad_mcp/renders/schematic/2026-06-23/u3-buck-sw-reconcile/`.

## Remaining (independent of #1)

#2 SYS output decaps (C7/C8 are in the cut-SW below-band, label-bound — confirm vs the
"floating" concern), #3 balanced up/down fan, #4 GND pin 15 + PMID C2/C3 decaps. None depend on
this change.
