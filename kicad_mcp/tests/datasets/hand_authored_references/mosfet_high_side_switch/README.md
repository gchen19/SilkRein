# mosfet_high_side_switch

The high-side inversion of `mosfet_low_side_switch` (research note
`design/greenfield/motif_library/research/bjt_mosfet_stages.md` §2): a
**standalone** high-side P-MOSFET switch. A logic-level gate-drive port
(`GATE_DRV`) drives `Q1` through the gate series-R `Rg`; the pull-**up** `Rpu`
(gate → `+12V` source rail) holds the P-FET **off** when the driver is hi-Z;
`Q1` switches a **grounded** load `RL` from the `+12V` rail so the load stays
referenced to GND.

This is the STANDALONE case — the gate is driven by a PORT label, **not** a
`>=3`-pin IC pin, so the `lane_arbiter` gate-drive detector does NOT fire. The
`MosfetHighSideSwitchPrimitive` (Tier-A) recognizes it and emits the canonical
drawing.

**What it exercises:** the orientation FLIP that is the whole risk of the
high-side stage — terminal resolution by NET ROLE on a real `Device:Q_PMOS`
(letter pads `G/S/D`) keying on **source-on-rail** (never a pad string); the
canonical vertical transistor with **source UP to the `+12V` rail, drain DOWN
to the grounded load**, gate from the side through `Rg`, and the pull-up `Rpu`
rising to the rail. Getting source-up wrong reads as a broken low-side switch,
so this is the inverse of the low-side fixture: source→`+V` here vs source→GND
there. The generic fallback mis-draws the inversion; the motif emits
`(0,0,*,*)`.
