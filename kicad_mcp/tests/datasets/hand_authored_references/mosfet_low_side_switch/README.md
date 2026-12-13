# mosfet_low_side_switch

The keystone discrete-transistor motif (research note
`design/greenfield/motif_library/research/bjt_mosfet_stages.md` §1): a
**standalone** low-side N-MOSFET switch. A logic-level gate-drive port
(`GATE_DRV`) drives `Q1` through the gate series-R `Rg`; the pull-down `Rpd`
holds the FET off when the driver is hi-Z; `Q1` sinks an inductive load `L1`
(relay/solenoid coil) from the `+12V` rail to GND, with flyback diode `D1`
across the load (cathode=`+12V`, anode=`DRAIN`) clamping back-EMF.

This is the STANDALONE half of the §1 split — the gate is driven by a PORT
label, **not** a `>=3`-pin IC pin, so the `lane_arbiter` gate-drive detector
does NOT fire (that path owns the MCU-pin-adjacent case in `mosfet_gate_drive`).
The `MosfetLowSideSwitchPrimitive` (Tier-A) recognizes it and emits the
canonical drawing.

**What it exercises:** terminal resolution by NET ROLE on a real
`Device:Q_NMOS` (letter pads `G/S/D`), never by pad string; the canonical
vertical transistor (drain UP to the load, source DOWN to GND, gate from the
LEFT through `Rg`); the flyback diode drawn beside the load reverse-biased
rail-to-drain (cathode up); a clean shared-GND drop for source + pull-down.
The generic fallback ships a lethal wire crossing here `(1,0,0,4)`; the motif
emits `(0,0,*,*)`.
