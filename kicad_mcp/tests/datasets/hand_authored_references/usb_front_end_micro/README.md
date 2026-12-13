# usb_front_end_micro

USB micro-B device front end — the SR-392 `usb_front_end` motif's **minimal**
form: sub-block **(a)** alone.

A micro-B receptacle has no CC pins, and this fixture carries no ESD array, so
it pins the sub-blocks as independent — the data-pair match must fire without
either. It also pins two smaller contracts:

* the connector-side data nets are strict two-node here, so the label-bus
  emission has to be correct in the degenerate case as well as the
  four-pin-per-net case (`usb_front_end_c`);
* `J1`'s `ID` pin is deliberately floating (a device-only port, no OTG) and
  must not perturb the match.

## Residual HARD (pre-existing, not this motif's)

The shipped emit carries one `wire_through_own_power_body` on `U1`'s bottom-centre
`VSS` stub. It is **present with the motif disabled** (A/B in
`scratchpad/ab_usb_392.py`) and survives all 72 variants of the seed sweep, so it
is the generic power-router's own stub-relocation defect — the SR-200 / SR-247 class
("short-clearing levers route a power stub through their own glyph"), not a
usb_front_end defect.

Measured A/B (`scratchpad/ab_usb_392.py`): motif-OFF `(0, 1, 1, 3)` → motif-ON
`(0, 1, 1, 4)` — equal at lethal/HARD/SOFT, one extra cosmetic (the fanned label
bus). `usb_front_end_c` is where the pose pays: `(1, 0, 16, 20)` → `(0, 0, 14, 22)`,
a lethal removed. The gate here is therefore lethal-free plus no added HARD, with
`usb_front_end_c` carrying the full `(0, 0, …)` bar.
