# Next session — u3 buck topology (L1 at SW) + LEFT/RIGHT edge fans

**Status 2026-06-23.** Items 1 + 4 of `NEXT_SESSION_u3_buck_topology.md` are SHIPPED + gate-green
(`a26d5bf` SW-net reconcile, `d4000c5` GND pin + PMID stack; see the two `STATUS_u3_*` docs). Item 3
(balance the fan) was started and turned into a **topology correction** the user flagged in review.
This doc scopes the remaining work: it is a coupled placement problem, not a quick re-tune.

## The user's correction (the crux)

> "inductor and switching components are logically placed close to the switch pin (SW). SW should
> have connected up C4 (Net-(C4-Pad1)), which should then connect L1. SYS should just have VSYS
> component with C7 and C8. ERC passes, but motif construction is wrong, given that BQ25622 is a
> DC-DC charger."

Items 1's draw put **L1 at the SYS (output) pin** — electrically valid (ERC clean) but **wrong
topology for a buck**. The inductor + bootstrap belong on the **switch node at the SW pin**:

```
SW(16) ── Net-(C4-Pad1) ── C4(bootstrap) + L1 ── L1 ── +VSYS
SYS(9) ── +VSYS ── C7 + C8           (output caps only)
```

## What was built (WIP — REVERTED, saved as a patch)

`wip/sw_stub_topology_wip.patch` (apply with `git apply` from the worktree root) is a **working,
netlist-whole** implementation of the correct topology — a new **switch-side inductor stub** draw:

- **Recogniser** (`auto.py` inductor loop): when the output edge is saturated AND a real SW pin
  exists, emit a `{"kind":"buck_out","bridge":False,"draw":"sw_stub", sw_pin, sw_net, rail_pin,
  rail_net, out_caps, l_sw_pin}` plan (replacing the old "demote to L1-at-SYS" path). Consumes L1 +
  out_caps + both pins.
- **Draw** (`motifs.buck_output_stage`, new `draw=="sw_stub"` branch): place L1 off the SW pin; wire
  SW→L1.sw (the switch node); label L1's other pad `+VSYS`; drop a `Net-(C4-Pad1)` marker on the
  SW→L wire so the bootstrap cap's SW pad binds by name (without it the wire auto-names to
  `Net-(U3-Pad16)` and C4 islands — the first break I hit); then the SYS output stage: `+VSYS`
  marker at the SYS pin + the C7/C8 band below tied to `+VSYS`.

**Render confirmed the topology is correct** (L1 at SW→+VSYS, SYS carries only +VSYS/C7/C8, C4 on
BTST binds the SW node), `ELEC ok=True netlist_ok=True`.

### Why it was NOT shipped (the regressions to solve)

Moving L1 to the SW pin (the RIGHT edge) crowded an already-busy edge and changed the
measure-and-choose winner. u3 lex went `(0,3,6,29)` → `(0,6,8,27)`: still 0-lethal, but
- **status LED indicators FLOATED** (`floating_unplaced_part` u3 1→5: D5/D6/R29/R30) — the
  rail-anode indicators couldn't place cleanly on the crowded right edge so the variant floated them.
- **hard +3** (`label_inside_body`, `label_over_annotation ×3`) — the SW-node label + the +VSYS head
  label + L1 body pile into the i2c pull bank / PMID stack on the right.
- the LEFT fan is now FREE of L1 but **not yet re-balanced** (still a tall all-UP column).

These regress the oracle floor (floating) and the lex, so the patch can't land as-is.

## The remaining work — a LEFT *and* RIGHT edge fan, up/down

The real ask (user, this session): **both edges now need the up/down fan**, because the topology fix
moves load onto the right edge:

1. **LEFT edge (original item 3): balance UP/DOWN.** With L1 gone from the left, the SYS-edge channel
   zone is finally clear (L1's `+VSYS`/`Net-(C4-Pad1)` wires were the blocker — see
   `place_edge_fan`'s all-or-nothing `_blocked` check sending the whole DOWN group UP; diagnosis in
   the session log: DOWN box `[116.8,40.6,143.5,82.5]` was blocked by L1's body + its SYS/SW wires at
   y≈43, plus a self-reservation owner-string bug `edgefan:` vs `p1:edgefan:`). Once L1 is at SW,
   re-measure: the down region (y≈48–68, between the freed edge and the C7/C8 band) should hold
   ~half the appendages. Fix the `p1:` self-exclusion and let the down group fill the freed space.
2. **RIGHT edge: it is now ALSO saturated** and needs its own up/down fan. After the sw_stub move the
   right edge carries: L1 (off SW), the i2c pull bank (R7/R8), the STAT indicator (R30/D6), the PMID
   stack (C2/C3, item 4 — already diverted below), VBUS, GND glyph. That's a second dense column. The
   `place_edge_fan` machinery is edge-generic (it already takes an `edge` arg), so the integration in
   `_place_anchor` should fan BOTH saturated edges, not just the left — and the up/down split keeps
   each side short. The status indicators must stay PLACED (don't let the right-edge fan crowd them
   into floating again).

### Concrete plan

- **A. Apply the sw_stub patch** (`wip/sw_stub_topology_wip.patch`) — the topology layer is correct
  and netlist-whole; start from it.
- **B. Right-edge fan.** Confirm `saturated_edges` now flags `(1,0)` too (it did during item 4 before
  C2/C3 were diverted; with L1 added it should again). Wire `place_edge_fan` over EVERY saturated
  edge in the spread path of `_place_anchor` (the loop is already `for o in sorted(sat)`), and make
  the SW-node + +VSYS labels ride the fan cleanly (the `label_inside_body`/`label_over_annotation`
  came from L1's labels landing on the pull bank). Keep the indicator + PMID-band placers reservation-
  aware so they don't collide with the new right fan.
- **C. Left-edge re-balance.** Fix the `edgefan:` vs `p1:edgefan:` owner self-exclusion in
  `place_edge_fan` (the fan treats its own phase-1 reservation as an obstacle), then re-measure the
  DOWN region (now L1-free) and let the down group place. Make the `_blocked` test start at
  `base_row` (the body row), not `y_bot`, so the leg-zone congestion at y≈43 doesn't veto the whole
  group.
- **D. Keep indicators placed.** Re-baseline only after `floating_unplaced_part` is back to 1 (J7).

### Gates (every step)

`erc_floor` (u3 unconn≤1, netlist whole), `clutter_floor`, `oracle_floor` (floating back to 1 — do
NOT ship the floating regression), golden harness 18 synthetic byte-identical / 17 missing-canon, the
toys netlist-whole, and **eyeball u3** (the lex is blind to fan legibility). u2/u4 keep their top
bridge (output edges unsaturated → no sw_stub, no fan); u5 unchanged.

## How recognition vs draw work (for context)

Motif recognition (`auto.analyze`) is **netlist-graph pattern-matching on IC pin NAMES**, independent
of geometry/ERC: an inductor pad on a `SW`-named pin + the other on a rail = a switching stage; the
bootstrap is a `Device:C` on a `BTST`-named pin whose other pad names the switch node. **Draw
selection** is the separate geometric layer (top-bridge / sw_stub / cut-SW) — recognition was always
right; only the draw put L1 on the wrong pin. The fragility: it trusts the extractor's pin names +
net wholeness, which is why u3 needed the SW-net reconcile (item 1) before `SW` was even visible on
the inductor's net.
