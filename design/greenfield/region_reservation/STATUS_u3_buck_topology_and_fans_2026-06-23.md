# Status — u3 buck topology (L1 at SW) + edge-fan/indicator follow-ons DONE

**2026-06-23, `greenfield-sch-motifs`.** Closes the work scoped in
`NEXT_SESSION_u3_buck_topology_and_fans.md`. The WIP `sw_stub` patch is landed (no longer a
saved patch) and the regressions it carried are resolved. u3 now builds with the **correct DC-DC
topology** — netlist-whole, 0 lethal, only J7 (DNP) floating — and all floors are green.

## What landed

1. **`sw_stub` topology draw (the patch).** The inductor + bootstrap belong on the **switch node
   at the SW pin**, not the output (SYS) pin. `auto.analyze` now emits a
   `{"kind":"buck_out","draw":"sw_stub", ...}` plan for a saturated-output buck whose SW pin is
   real; `motifs.buck_output_stage` draws L1 off the SW pin (SW→L→`+VSYS`), names the switch node
   on the SW→L wire so the bootstrap cap binds, and draws the C7/C8 output caps as a **separate
   rail stage at the SYS pin**. Render-confirmed: `SW(16)──L1──+VSYS`, `SYS(9)──+VSYS──C7/C8`,
   C4 on BTST binds the SW node.

2. **Indicators kept PLACED (the floating regression — the gating fix).** Moving L1 to the SW pin
   made the rail-anode-ON variant **break the netlist** (the D5/R29 PG-indicator chain placed
   locally IN the saturated LEFT-edge fan column and merged PG↔TS), so `auto_build_best` flipped to
   the rail-anode-OFF variant and **floated D5/D6/R29/R30** (oracle floating 1→5). Root cause: the
   indicator is placed BEFORE the fan draws, and `_railanode_local_clear` only scanned placed
   bodies/wires — blind to the fan's up-front `p1:edgefan:<edge>` **reservation**. Fix: make
   `_railanode_local_clear` reservation-aware (reject a local lane overlapping another motif's
   Phase-1 reservation). D5/D6 now fall back to the reservation-aware remote lane below the cluster,
   bound by the `BQ25622_PG` / `BQ25622_STAT` labels. **floating back to 1 (J7).**

3. **Edge-fan owner self-exclusion fix.** `place_edge_fan`'s `owner` was `edgefan:<edge>` but the
   reservation is `p1:edgefan:<edge>`, so `reservations_except(owner)` never matched the fan's OWN
   reservation — it treated its own reserved column as an obstacle. Fixed to the `PHASE1`-prefixed
   tag. (Correct in its own right; on u3 the left fan is still all-UP — see below.)

4. **Short switch-node name + clean label.** `reconcile_switch_node_nets` renames the merged switch
   node to the short canonical `"SW"` (the 13-char `Net-(C4-Pad1)` is wider than the SW-pin →
   inductor gap, so its label can't sit on the stub without grazing the inductor body + pin texts).
   Netlist-safe — the gate compares pin-set partitions, not names. The `sw_stub` draw places the
   short label one step out along the SW→L wire, clear of both the IC SW pin text (inboard) and the
   inductor (outboard). **Clears all 4 clutter regressions** (1 `label_in_body` + 3 `label_over_pin`,
   all that one label).

## The kickoff plan that was REFUTED

**Left-edge UP/DOWN re-balance (kickoff item 1 / plan C "down has room").** With L1 moved to the SW
pin, the SYS output stage (pin-9 `+VSYS` stub + C7/C8 band) now **genuinely occupies** the down-left
column. Forcing the down fan merges BAT↔+VSYS — the BAT decap (pin 8, the bottom fan pin, adjacent
to SYS pin 9) cannot fan downward without its channel leg crossing the SYS `+VSYS` stub. Verified
empirically (changing the `_blocked` test to start at `base_row` filled the down group but broke the
netlist). The **all-UP left fan is correct** here; the `_blocked` test stays anchored at `y_bot` so
the SYS-output obstacle correctly vetoes the down group. Documented in `edge_fan.py`.

**Right-edge fan (kickoff plan B).** Does not materialize: the right edge carries only 4 appendage
pins (`< min_count` 5; L1/`buck_out` and the PMID `decap_band` are not edge-counted), so
`saturated_edges` flags only the left edge. No right fan needed.

## Result

u3 lex **(0, 4, 6, 26)** — 0 lethal, netlist whole, `floating_unplaced_part` = 1 (J7 DNP).
vs the pre-topology baseline (0,3,6,29): +1 hard (one right-edge `label_over_annotation`, the
inherent cost of L1 + bootstrap + i2c pulls + PMID now sharing the right edge — not floor-tracked),
−3 cosmetic. The topology is correct.

Gates green: `oracle_floor` (u3 floating 1, `inductor_bridges_sw` 0), `erc_floor` (netlist whole,
unconn 0), `clutter_floor` (in_body 0 / over_pin 0 / value 2 — value_overlap **ratcheted 3→2**),
toys (buck_cutsw / bootstrap_cap / bq / powertree) netlist-whole, **u2/u4/u5 byte-identical**,
6/7 synthetics byte-identical (powertree differs only by pre-existing hash-seed `V1` label
ordering — identical elements/positions/netlist/lex). Render:
`kicad_mcp/renders/schematic/2026-06-23/u3-buck-sw-topology-fans/`.

## Files

`auto.py` (sw_stub plan + reservation-aware `_railanode_local_clear`), `motifs.py` (sw_stub draw +
short SW-node label), `edge_fan.py` (owner self-exclusion fix + `_blocked` rationale),
`_validate_solar_clusters_2026-06-20.py` (switch-node rename to `SW`), `oracle_floor.py` /
`clutter_floor.py` (debt comments + value_overlap ratchet).

---

## Follow-up (user feedback, same day): fan-DOWN + SW loop-back trace

Two follow-on requests after the first pass:

1. **Fan-DOWN pattern (clutter).** The first pass left the saturated left edge as a tall all-UP
   column — the down region was vetoed because the SYS `+VSYS` output stub sits one pitch below the
   bottom fan pin and a naive down leg merged BAT↔+VSYS. Fixed properly: `_blocked` now tests the
   BODY region (not the leg zone), and `_clear_base_ch` pushes each group's channel nest OUTBOARD
   of any foreign wire in its leg zone — so the down legs route AROUND the SYS stub instead of
   merging. The left edge now balances **3-up / 3-down, 0 leg-crosses** (was a 6-high pile);
   cosmetic 26→20. (`edge_fan.py`: `occ_wires`, `_clear_base_ch`, body-region `_blocked`, `base_ch`
   threaded through `_route_group`.)

2. **SW loop-back trace (user: "OK if the SW net trace loops back to the BTST cap pin — stress the
   buck converter logic").** Replaced the SW node's by-name label binding with a REAL wire: the
   bootstrap recogniser correlates C4 with the sw_stub buck (same switch net) and passes the SW IC
   pin; `bootstrap_cap` then draws C4's SW pad → up → over the IC top → down to the SW pin
   (T-joining the inductor stub). The buck's bootstrap loop is now explicit. The descent runs just
   outboard of the SW pin so it does NOT pierce the stacked PMID/VBUS pins; it does CROSS their two
   exit wires — 2 `inter_net_wire_crossing` (a harmless KiCad crossover, no junction → no real
   short; netlist stays whole). This is the accepted cost of drawing the long BTST↔SW loop in a
   symbol whose BTST (pin 1) and SW (pin 16) sit on opposite sides with L1 + PMID/VBUS boxing the
   switch node. (`auto.py` correlation + call sites; `motifs.py` `bootstrap_cap` `sw_ic_pin` route.)

**Result after follow-up:** u3 lex **(2, 4, 6, 21)** — the 2 lethal are the loop-back's two
crossovers (visual, not electrical). netlist whole, floating=1, indicators placed, fan balanced
up/down. Floors green (oracle/erc/clutter), toys netlist-whole, u2/u4/u5 + 6/7 synthetics
byte-identical (powertree only the pre-existing hash-seed `V1` order). If the two crossovers are
not wanted, dropping `sw_ic_pin` reverts to the clean by-name binding ((0,4,6,20), same loop
topology, bound by name) — flip in `_place_anchor`.

---

## Follow-up 2 (user feedback): C7/C8 decaps AT the SYS pin + LEDs WIRED to their nets

1. **C7/C8 as SYS-pin decaps (close + wired).** They decouple SYS, so they belong at pin 9, not a
   remote by-name band. New `motifs._sys_pin_decaps`: a vertical bypass pair in the gap just below
   the SYS pin (between the down-fan column and the IC body), tops bussed on +VSYS and the bus run
   UP to the pin (one +VSYS marker on the bus). The sw_stub draw calls it instead of
   `_buck_cut_sw_cap_band`. `critical_attach_far` stays at the baseline 2 (caps are now close).

2. **D5/D6 status LEDs WIRED to BQ25622_PG / BQ25622_STAT (user choice: accept crossovers).** The
   `rail_anode_indicator` remote branch now draws a REAL routed wire (pin row → chain column →
   down to the R drive pin) instead of by-name labels. `_railanode_remote_anchor` places the chain
   so the descent is clean: a BOTTOM-CORNER drive pin (STAT, nothing below it on its edge) drops
   straight down at the pin's x just below the body; a mid-edge pin (PG, with ILIM..SYS below)
   anchors PAST the edge content outboard, so the leg clears the pin stack + fan wires — it crosses
   them only PERPENDICULARLY (harmless crossovers), never THROUGH a pin or collinear (real shorts).
   `auto_build_best` now prefers a PLACED + WIRED indicator among the NETLIST-WHOLE builds (the
   netlist-whole filter still floats any placement that genuinely merges, so the connectivity guard
   is intact while the visual crossovers are accepted).

   **Side effect (flagged):** the wiring + selection change is shared, so u5's FAULT LED (D4) is
   now also WIRED to TPS25810_FAULT_N (was a clean by-name placement). u5 (0,11,3,18)→(3,10,3,19)
   — +3 crossovers (netlist whole, floors green). Consistent with the wire-the-LEDs intent; scope
   to u3 only if undesired.

**Result after follow-up 2:** u3 lex **(6, 4, 4, 24)** — the 6 lethal are all
`inter_net_wire_crossing` (the SW loop's 2 + the two LED wires' 4 crossovers; visual, netlist
whole). floating=1, indicators placed + wired, C7/C8 at the SYS pin, fan balanced. Floors green,
toys netlist-whole, u2/u4 + 6/7 synthetics byte-identical (powertree hash-seed `V1` only); **u5
intentionally changed** (FAULT LED wired).

---

## Follow-up 3 (user feedback): right-edge fan + D5 placed-far bug

**Algorithm review — what triggers a fanout.** Two gates:
* `oversubscribed_edges` (`placer.py`) — does the cluster take the spread path at all (a geometric
  one-lane-overflow test).
* `saturated_edges` (`edge_fan.py`) — which edge gets the 2D up/down fan: `count ≥ 5 AND
  count·VPITCH > 1.5·pin_span`.

The blind spot the user hit: the saturation `count` originally counted only the FAN-DRAWN kinds
(decap/pullup/fb_divider/gnd/indicator/bootstrap with a `pin`); it EXCLUDED `buck_out` (the SW
inductor) and `decap_band` (`_appendage_pin` → None). On u3's RIGHT edge those two (L1 at SW,
C2/C3 at PMID) plus the SW loop-back ARE the bulk of the crowding, so the edge counted only 4 (< 5)
and never fanned, while the left edge counted 8 and did. Fix: new `_edge_load_pin` counts the FULL
edge load (incl. the sw_stub inductor + the decap_band) for the saturation test only — the fan still
DRAWS just the pull-ups/gnd. The right edge now registers 6 → saturates → the i2c pull-ups (R7/R8)
fan out instead of piling at the SCL/SDA pins. A buck TOP BRIDGE (u2/u4, no sw_stub draw) is not
edge-counted, so they stay unfanned (byte-identical).

**D5 placed extremely far — root cause.** The remote LED anchor placed the chain "one step past the
leftmost placed body." But J7 (a DNP connector with no recogniser) keeps its ORIGINAL board
position down at the sheet bottom-left (x≈42), and the not-yet-laid-out PMID band (C2/C3) + sibling
D6 were still at their board coords too — so `min(body.x)` picked those strays and shoved D5 ~100 mm
out past them. Fix: (1) place the indicators LAST (after both fans + the decap bands), so every
other motif is at its REAL laid-out position when an indicator anchors; (2) exclude sibling
indicators + far-flung floaters from the extent scan. D5 now anchors just past PG's actual fan
(x≈85, was 42), wired up to PG.

**Result after follow-up 3:** u3 lex **(6, 3, 7, 23)** — 6 lethal are the same visual crossovers
(SW loop + LED wires); right edge fanned, D5 close. Floors green (clutter u3 value 2 ≤ debt 2; u5
value 5 < 6, improved), u2/u4 + 6/7 synthetics byte-identical, u5 wired (kept). The soft bump is
non-floor grazes from the PMID band + D6 sharing the below-right area.

---

## Follow-up 4 (user feedback): PLACE-AT-PIN redesign — kill the relocate-far mechanisms

User review: the placement layer had **relocate-far** mechanisms that disconnect a recognised part
from its pin — `decap_band` (PMID C2/C3 → a remote band below, tied back by a SEPARATE net label)
and the indicator **remote-lane** (D5/D6 → a far lane). Plus my own brittle additions (the
inclusive saturation count). Directive: **every appendage placed AT its own pin; no brittle
special cases; more fanout on the dense edges.**

Done in this pass:
- **Removed the `decap_band` divert.** C2/C3 are now ordinary `decap` appendages ON the PMID pin,
  fanned with the right edge and wired by their channel legs — no remote band, no separated
  `Net-(U3-Pad17)` label. (The divert existed only to dodge a saturated-fan crossing; the fan now
  handles it.)
- **Removed the inclusive `_edge_load_pin` saturation hack.** With C2/C3 as real decaps the right
  edge registers 6 appendages naturally (≥5) and fans on its own — no special-casing the buck /
  band.
- **Both saturated edges fan** (left + the busy right), so the right edge is spread, not piled at
  the pins. R7/R8 (pull-up / pull-to-GND) and C2/C3 all sit at their pins.

u3 lex **(8, 4, 6, 24)** — the 8 lethal are visual `inter_net_wire_crossing` (SW loop + LED wires +
the right-fan legs crossing them; netlist whole). Floors green (clutter value 2 ≤ 2), **all other
clusters + 7/7 synthetics byte-identical** (the redesign touches only u3). The fan removed two
brittle relocate-far mechanisms.

**Still open** (flagged to user): the right-edge up-group (C2/C3/R8 all on upper pins) fans into one
column and is tight — genuinely more spread needs either the 2-column split (gated at n≥5) or
relieving the edge's congestion; and D5 (indicator on the *fanned* left edge) still parks in a
remote lane rather than at PG. The edge is over-loaded (L1 + C2/C3 + 2 pulls + GND + indicator + 3
I²C exits + the SW loop on 9 pins).
