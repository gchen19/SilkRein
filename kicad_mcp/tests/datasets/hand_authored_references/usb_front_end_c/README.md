# usb_front_end_c

USB-C device front end — the SR-392 `usb_front_end` motif's full form:
sub-blocks **(a)** matched series-R data pair, **(c)** ESD array, **(e)**
5.1 k CC pulldown twin.

What it exercises:

* the role anchor comes from **stock** pin names on both ends of the pair —
  `Connector:USB_C_Receptacle_USB2.0_16P`'s `D+`/`D-` and `CC1`/`CC2`, and the
  MCU's multi-function `PA12/USB_DP` (slash-split by `pin_roles`);
* the connector-side data nets carry **four extra pins each** (the receptacle's
  doubled A6/B6 rows plus the USBLC6-2 pass-through pair), so the motif's
  connector-side handling has to be a label bus, not a two-node assumption;
* the CC lanes are gated on the **5.1 k twin** — the value equality *and* the
  exact 5.1 k magnitude are the sink advertisement (onsemi AN-5086), and they
  are what keeps a bare pair of pulldowns from reading as a CC pair.

The visual convention asserted: series pair horizontal on the runs out of the
MCU's USB pins (DP above DM, matching the symbol's pin order), connector side
carried by a label bus, CC pulldowns as vertical resistors clear of the
receptacle body with their GND far sides left to the power router.
