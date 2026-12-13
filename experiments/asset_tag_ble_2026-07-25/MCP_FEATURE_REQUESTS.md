# MCP capability gaps found building the BLE asset tag

Everything here was hit while emitting, verifying and routing two real boards
(`boards/tag_int_antenna`, `boards/tag_pcb_antenna`). Each item has a
reproduction and the workaround actually used. Nothing is speculative.

Already filed from the first pass: **SR-491**, **SR-494** (both fixed + merged),
**SR-492**, **SR-493**, **SR-495** (fixed), **SR-496**, **SR-497**, **SR-505**.
The items below are **new** and not yet filed unless noted.

---

## A. Correctness — these produce wrong boards silently

### A1. A crystal is emitted SHORTED. `Device:Crystal*` bonds its two nets.

Severity: **highest**. Any oscillator emitted through `build_project` is
electrically wrong, and nothing in the default gate says so.

`Device:Crystal` has two pins that are **collinear and horizontal**
(local x = ±3.81, y = 0). The wire router draws a single wire from pin 1 to
pin 2 — straight through the body — and stamps both net labels on it:

```
(wire (pts (xy 97.7900 66.0400) (xy 105.4100 66.0400)))   <- pin1 -> pin2
(label "XL1" (at 105.4100 66.0400 0))                     <- lands on pin 2
(label "XL2" (at 110.4900 66.0400 0))                     <- same wire
```

KiCad agrees:

```
multiple_net_names: Both XL1 and XL2 are attached to the same items;
                    XL1 will be used in the netlist
```

Minimal repro: MCU + `Device:Crystal` + two load caps, XL1/XL2 declared as two
distinct nets. Also reproduces:

| variant | shorted? |
|---|---|
| `Device:Crystal`, as-is | yes |
| `rotation_deg = 90` / `270` | yes (rotation is ignored, see A2) |
| no load caps at all | yes |
| `Device:Crystal_GND24` | yes |
| same topology with vertical-pin `Device:R` | **no** |

So the trigger is the horizontal collinear pin pair, not the part type.

*Workaround used:* removed the 32.768 kHz crystal from the design and ran the
nRF52832 on its internal RC LFCLK — costing ~320 nA of sleep current on a
coin-cell tag, which is exactly the wrong trade to be forced into.

### A2. `PartSpec.rotation_deg` is silently ignored by the schematic emitter

Requested `rotation_deg=90` on a symbol; the emitted symbol keeps `(at … 0)`.
No warning. This is what makes A1 unworkaroundable — you cannot turn the
crystal to break the collinearity.

`pcb_rotation_deg` works (the PCB side honours it); only the schematic side
drops it.

### A3. A short can pass the "ERC-clean" gate

`multiple_net_names` is a **warning**, not an error. The project's own
completeness rule is ERC + netlist_ok, and a board with a shorted crystal
reports **0 ERC errors**. I reported these boards as ERC-clean earlier in the
session on exactly that basis, and was wrong.

Ask: treat `multiple_net_names` (and any other net-merging class) as a
completeness FAILURE in `enhanced_erc_report` / the authoring gate, or surface
`score_schematic`'s `net_merge` lethal in the `build_project` result the way
`lethal_wire_on_body` already is. `score_schematic` DID catch it —
`nets {XL1, XL2} are bonded on one wire component` — it just isn't on the
path anyone gates on.

### A4. Hierarchical sheets break schematic↔PCB net parity

With author-declared sheets, a net local to one sheet is emitted into the
schematic scoped (`/buzzer/BUZZ_DRV`) but into the PCB bare (`BUZZ_DRV`).
`kicad-cli pcb drc --schematic-parity` then reports one `net_conflict` per pad:

```
Pad net (BUZZ_DRV) doesn't match net given by schematic (/buzzer/BUZZ_DRV)
```

35 of them on variant A, 41 on B. The boards are *functionally* right — both
sides agree on topology — but parity is the check that proves it, and it is
unusable on any multi-sheet design. Also present with the auto-splitter, so
this is not specific to declaring sheets by hand.

---

## B. RF / controlled impedance — the emitter knows the intent, the tools don't

### B1. `impedance_targets` width never reaches the autorouter

The board declares `{net: RF_FEED, z0: 50, width_mm: 0.90}`. Freerouting routed
RF_FEED at the **0.25 mm default track width** — about 116 Ω on this stackup,
into a 50 Ω antenna, on a feed that is ~16 mm ≈ λ/4 at 2.45 GHz in FR4.

Nothing warned. The impedance intent is used to back-solve the stackup and then
dropped before routing.

Ask: emit per-net width into the DSN net class (Freerouting honours net-class
widths), or at minimum refuse/warn when a net with an impedance target gets
routed at a different width.

*Workaround used:* `scripts/route_rf.py` deletes the router's RF segments and
redraws the chain at 0.90 mm.

### B2. No neck-down: an impedance width cannot leave a fine-pitch pad

U1's pads are on 0.65 mm pitch — ANT (pin 6) at y = 8.90, GND (pin 7) at
y = 9.55. A 0.90 mm trace centred on ANT spans y[8.45, 9.35] and lands 0.025 mm
from pin 7:

```
clearance: netclass 'Ground' clearance 0.1500 mm; actual 0.0250 mm
```

This is not a layout mistake, it is geometry: you can never leave a 0.65 mm-pitch
pad at a 0.90 mm width. Real designs taper — narrow at the pad, widening once
clear. There is no way to express that.

Ask: a `neck_down` / taper concept on impedance-controlled nets
(`{width_mm, pad_width_mm, taper_len_mm}`), honoured by the router and the DRC
width check.

*Workaround used:* `route_rf.py` emits the first 1.20 mm at 0.30 mm, then widens.

### B3. Zone keep-outs are all-or-nothing once exported to DSN

The antenna keep-out has to bar the ground pour and foreign routing, but must
let the antenna's own feed in. The `.kicad_dru` rule expresses that exactly:

```
(condition "A.insideArea('ANTENNA_KEEPOUT') && !(A.NetName == 'RF_ANT')")
```

but the DSN export is a blanket `(keepout … tracks not_allowed)` with no per-net
exception, so Freerouting is barred from the one region the feed must enter and
leaves `RF_ANT` unrouted, reporting it as *placement-bound*.

Ask: carry the per-net exception into the DSN keep-out (DSN supports net-scoped
keepouts), so the router can finish an antenna feed. Relates to the declarable
keep-outs in SR-496 / PR SR-508 — worth designing the net exception in now.

### B4. An antenna keep-out can silently orphan the antenna's own ground pad

First keep-out rectangle covered `x < 21.5`, which swallowed `E1` pad 2 at
x = 19.1 — the monopole's **counterpoise**. The pour could not reach it:

```
Zone [GND] on F.Cu  <->  PTH pad 2 [GND] of E1     (missing connection)
```

An antenna with no ground reference, reported only as one unremarkable
unconnected item among many. A keep-out that isolates a pad of the very
footprint it exists to protect is worth a specific warning.

---

## C. Routing / pours

### C1. Pour islands: neither setting is right

After routing, variant A has 3 × `Zone [GND] on F.Cu ↔ Zone [GND] on F.Cu`
unconnected — F.Cu pour fragments with no via reaching them.

- `island_removal_mode 0` (what the emitter writes): islands kept → 3
  unconnected items.
- `island_removal_mode 1`: islands dropped → 3 unconnected **plus** 9
  `isolated_copper` warnings. Strictly worse; reverted.

Ask: have the stitching-via generator seed a via into every pour island that
would otherwise be isolated. The information is available at fill time.

### C2. `generate_stitching` places vias on top of mounting holes

Observed 1 via per board landing inside the `MountingHole` NPTH →
`hole_clearance` (actual 0.0000 mm) + `hole_to_hole`. Filed as an aside on SR-495;
the pour knobs half of that issue is fixed and merged, this half is not.

---

## D. Schematic legibility (partly covered by SR-396)

Best achieved on this design, after moving from the auto-splitter to
author-declared functional sheets and dropping the crystal:

| | auto-split + crystal | author sheets, no crystal |
|---|---|---|
| variant A `wire_on_body` / `visual_short` | 22 / 3 | **15 / 1** |
| variant B `wire_on_body` / `visual_short` | 20 / 2 | **16 / 1** |

The residue is concentrated on the 52-pin module: `wire_over_pin_text` is the
single largest class (108 across sheets), and the `radio` sheet still auto-splits
into `radio_p1`/`radio_p2` because U1 alone overflows. 18 of the module's 52 pins
are GND, and each gets its own power glyph — `dense_anchor_cluster: 11 power_symbol
'GND' anchors chain-clustered within 15 mm`. Measurements posted to SR-396.

Ask (beyond SR-396's quad-carrier pose): a way to collapse many same-net power
pins on one IC into a shared bus/stub instead of N independent glyphs.

---

## Filed 2026-07-25

| item | issue | kind |
|---|---|---|
| A1 crystal emitted shorted | **SR-542** | bug |
| A3 shorted schematic passes the ERC gate | **SR-543** | bug |
| B1 impedance width never reaches the router | **SR-544** | bug |
| A4 hierarchical sheets break parity | **SR-545** | bug |
| B2 no neck-down at fine-pitch pads | **SR-546** | enhancement |
| B3 + B4 per-net keep-out exception, orphaned pad warning | **SR-547** | enhancement |
| A2 `rotation_deg` silently ignored | **SR-548** | bug |
| C1 + C2 stitching: islands + mounting holes | **SR-549** | enhancement |
| D collapse same-net power pins on one IC | **SR-550** | enhancement |

Also commented on **SR-496** so the `allow_nets` exception gets designed into
PR SR-508 before it lands, and on **SR-396** with the legibility measurements.
