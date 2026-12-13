# Arm E — agent layout, MCP mechanics — rp2040_min (claude-fable-5-1)

Work dir: `experiments/authoring_ab_1792/runs_r6/rp2040_min/E_fable/`.
Everything here was produced through `rp2040_min.spec.json` (`draw` list + `board`),
`rp2040_min.constraints.json` (40 locked footprints) and tool arguments; no KiCad file was
hand-edited. `make_layout.py` is the generator (my layout, in one file); `build.py` the build
driver; `check_pcb.py` an offline courtyard-collision check I wrote against the placer's own
courtyard rects so I could iterate the board without a build; `finish.py` the post-route DRC/renders.

## Final numbers

* **ERC** (`erc.json`, `--severity-all`): **0 errors, 0 warnings**.
* **DRC** on the routed board (`drc.json`, `kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`):
  **0 errors, 25 warnings** (21 `silk_overlap` — reference/value silk of the 0603s overprinting each
  other, 3 `via_dangling`, 1 `track_dangling` — the stubs of the three nets below),
  **3 unconnected items** (SWDIO U1.25→J2.3, USB_DP U1.47→its via at R4, VBUS J3.19→the VBUS
  trunk), **0 schematic-parity items**.
* Routing: `autoroute` through `harness/route_serial.py`, engine `best` → Freerouting chosen,
  541 s wall, 672 track segments + 78 vias, 52/55 nets complete. A second pass from the routed board
  (`renders/pass2_krt_rejected/`) let `best` pick KRT: 0 unconnected but 246 DRC errors
  (199 clearance, 29 track_width, sub-fab vias) — fab-illegal, so it was rejected and the pass-1
  Freerouting board is the deliverable.
* Schematic build: 74 `draw` entries, 74 posed, 0 declined, 0 drift, `netlist_partition` exact
  (55 nets, 198 pins), 0 lethal wire-on-pin / visual-short / wire-on-body; build 32 s (the first
  bare build was 250 s — posed nets skip the router).
* Board: 46 × 60 mm, 2 layers, GND pour both sides, all 40 footprints locked (placement `legal`).
* Renders looked at: `renders/iter{1..4}_sch.png`, `_sch_hi.png` + crops, `iter{1..4}_pcb.png`,
  `final_pcb.png` (+ `_F_Cu`/`_B_Cu`, pour at 35 %), `final_sch.png`; `baseline/` is the no-`draw`
  build I started from (A2 sheet, everything label-rendered, 2 visual shorts).

## How the layout was expressed

**Schematic — every part placed by me (74 `draw` entries, 74/74 posed, 0 declined, 0 drift):**

* `place` for every multi-pin part and every cap: U1 is the hub; J3 right of U1 with
  `align pin:U1.2=J3.1` so the GPIO0 label rows face each other, J4 below J3; U2 (flash) left,
  `mirror y` so its pins face the MCU, `align pin:U1.56=U2.1` so the six QSPI rows line up;
  Y1 left on the XOUT row (`align pin:U1.21=Y1.3`); J2 (SWD) left, mirrored, on the SWCLK row;
  J1 (USB-C) above U2, U4 (ESD) right of J1 on the D+ row, U3 (LDO) above J1, D2/D1 right of
  U3; the 13 bypass caps as one row above the MCU (`C5 above U1, align pin:U1.23=C5.1`, then
  each cap `right` of the previous, gap 2.54) in the order 3V3 caps then the 1V1 caps.
* chains for every 2-pin part: RUN (`gap, shunt_up R8, gap, shunt_up SW2, gap, label`),
  QSPI_SS (`gap, shunt_up R7, gap, shunt_up R6, gap, label`) with SW1 `place left of R6,
  rot 180, align pin:R6.2=SW1.1`; crystal as a textbook Pierce drawing hanging off Y1.1/Y1.3
  (`shunt_down C1 … label XIN` / `shunt_down C2, series R1 … label XOUT`); LDO
  (`U3.3: gap, shunt_down C3, label` → VBUS glyph; `U3.2: … C4 … +3V3`); LEDs
  (`D2.2 face left: gap 12.7, series R10, label` → +3V3; `D1.2 … R9 … GPIO25`); CC pull-downs
  as `series` along their rows; USB series resistors `U4.6: gap 30.48, series R4, label`.
* every GPIO, QSPI data, USB data and SWD pin of U1 ends in a `{"label": true}` chain: those
  nets are drawn BY NAME (Pi-Pico style), deliberately — see "where the tools did not do what
  the layout said".
* `override: true` on every entry: the recognizers that fired on the bare build (decoupler ×16,
  usb_front_end ×4, qspi_flash ×2, rc_lowpass, led_indicator) were retracted per net and my
  poses took over; `layer2.engaged` lists 72 `user_pose` emissions plus `led_indicator` and
  `qspi_flash` for what they still own (nothing of substance — their parts are all mine).
* `auto_split=False`, flat single sheet (the tool picked A4 for the content).

**Board — every footprint fixed:** `board.size_mm = [46, 60]`, `rp2040_min.constraints.json`
with `{ref, x_mm, y_mm, rotation_deg, lock: true}` for all 40 refs, `place_board=True`,
`generate_pours=True, pour_thermal=False` (chip passives on GND). Floorplan: USB-C centred on the
top edge (rot 180 so the footprint's "PCB Edge" line is at y=0), RP2040 centre, flash above-left
of its QSPI corner (SOIC rotated 90 so one pin row faces the MCU), crystal + C1/C2 + R1 below the
XIN/XOUT corner, 1x20 GPIO_A header down the left edge (pin 1 top, next to GPIO0-15 which exit
the QFN's left/bottom-left), 1x18 GPIO_B header down the right edge rotated 180 (pin 1 bottom,
next to GPIO16-29 which exit bottom-right/right), ESD array beside the D+/D- run with the 27 Ω
resistors in the run, CC pull-downs either side of it, LDO + 10 µF caps top-right, LEDs top-right,
BOOTSEL top-left by the flash, RUN + SWD on the bottom edge, 0603 bypass caps hugging the four
QFN sides (one per IOVDD pin, 1V1 caps at DVDD/VREG_VOUT, USB_VDD/ADC_AVDD/VREG_VIN caps along
the top). The placer reported `legal: True`, 0 overlaps, 40 locked anchors; its only findings are
the expected USB-C courtyard overhang.

## Where the tools did NOT do what the layout said (honest list)

1. **Bare-wire nets grow a global-label flag.** `single_sheet_global_labels="one"` (the default,
   and the thing that makes PCB net names match for `--schematic-parity`) puts one global label
   on every net, and on a net I had drawn as a bare wire it drops a flag "at a pin tip". In iter 1
   I had wired all 29 GPIOs straight into J3/J4 (`to` chains, rows aligned) and the six QSPI lines
   straight into the flash — all 35 chains posed, 0 drift — but the render showed the flags landing
   VERTICALLY on U1's pin tips and across neighbouring wires (GPIO1/2/3/10/11/12/13, SWCLK/SWDIO,
   QSPI flags over U2's pin names). I could not steer where that flag goes, so I changed the
   drawing to label-rendered GPIO/QSPI/SWD (29+5+2 `{"label": true}` chains). That is a legitimate
   style (the Pico schematic does it) but it is not the drawing I first chose; the tool's
   parity mechanism decided it. The same flag still lands vertically on short wired nets
   (BOOTSEL, CC1, CC2, LED_PWR, LED_STAT, XTAL_R) — 6 vertical flags in the final sheet.
2. **USB_CONN_DP/DM runs were dropped (`undrawn`)**: a chain can only keep a run on a net it
   reaches every pin of, and the `U4.6 → R4` run touches a 5-member net. So U4↔R4/R5 connect by
   per-pin labels (four "USB_CONN_Dx" labels around U4 plus two at R4/R5 plus four at J1). The
   claim rule makes any pose of a multi-drop net impossible unless it ends on `label`.
3. **Order-bound retry**: draw[37] (QSPI_SS run with R7/R6) declined in list order because
   draw[38]'s SW1 (placed relative to R6) had already been put where R7 later stood, and was
   re-run after the rest; SW1 then "followed" R6. Correct result, but the first-order pose was
   not honoured as listed.
4. **Things I could not express**: where the per-net global-label flag goes; the direction and
   stacking of power glyphs (the +3V3 glyphs on U1's USB_VDD/ADC_AVDD pins overprint each other,
   and the IOVDD pin-1 glyph is drawn pointing down into the pin); Reference/Value caption
   positions (several values overprint neighbours — "1k" on "12MHz", C2's "15pF" on J2, the cap
   bank values); the paper size (A4 chosen for the content; the sheet is dense); whether a label
   is a flag or a plain text label (mix of both on the same net).
5. **Board**: nothing moved — all 40 locked positions shipped exactly. What the tools did decide:
   the GND pours (both layers, solid), the net classes (DiffPair_USB clamped to the fab floor),
   and the routing (Freerouting, see numbers). My first two board drafts had 49 and 21 courtyard
   spacing violations by the placer's 0.25 mm-a-side rule; I fixed them with the offline check
   rather than by hand-moving parts in KiCad.

## Time spent

Start 10:41, end ≈12:15 local (`run_meta.json`): **~1 h 35 min** of agent work, of which ~14 min
was the two routing runs and ~5 min the four schematic builds. Roughly: 25 min reading the grammar,
symbol pin geometry and footprint pad geometry and designing both layouts on paper; 20 min writing
`make_layout.py` (74 draw entries + 40 board poses); 35 min of four build/render/inspect iterations
(iter1 wired GPIO/QSPI, iter2 switched them to names and respaced the board, iter3/4 nudged the
BOOTSEL/RUN corner and the USB block); 15 min routing + DRC + notes.

## Honest assessment

**It worked, with one large caveat.** Every position on both sheets is mine and shipped where I
put it: 74/74 poses honoured with zero drift, 40/40 footprints exactly where the constraints file
says, ERC 0/0, DRC 0 errors, parity 0, netlist exact. The mechanics really did the mechanics — wires,
labels, power glyphs, pours, net classes, the parity labels, the DSN/SES round trip — and once the
grammar was understood a full iteration costs ~45 s plus a look at the render, which is a good loop.

The caveat is that the tool layer still owns decisions a layout author expects to make, and it
decided two of mine the other way. (1) I wanted the 29 GPIOs and 6 QSPI lines drawn as straight
wires into aligned headers/flash; the per-net global-label flag the parity mechanism must place
landed vertically on pin tips and across neighbouring wires, and I had no handle on it, so the
shipped sheet is label-rendered Pico-style. It reads fine, but it is the tool's drawing of those
35 nets, not mine. (2) Multi-drop nets cannot be posed at all (claim rule), so the USB front end is
a label cloud around U4. Smaller losses: glyph direction/stacking (the overprinted +3V3 pair and the
inverted IOVDD glyph on U1), caption placement (several overprinted values), paper size, and the
flag-vs-text label mix. On the board the only thing not mine is the routing, and there Freerouting
left 3 of 55 nets open on a dense 2-layer QFN-56 board; the KRT alternative routed everything but
fab-illegally, and I had no per-net tool I was allowed to use to close the last three.

Cost-wise: ~1.5 h of agent time for a board a human would place in a similar time, but most of it
was spent learning what the tools would and would not honour rather than on the layout itself; a
second board with this grammar would take a third of that. Honest grade: the schematic is clean and
conventional, better than the bare build (which was A2-sized, scattered, with 2 visual shorts), but
not better than a careful human sheet; the PCB placement is sensible and tight, the routing is
92 % done and fab-legal.
