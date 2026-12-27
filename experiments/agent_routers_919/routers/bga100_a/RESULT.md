# Result

Last run (`./try.sh 900 final`, 892 s): **clean, 0 open connections, 0 new errors, 44 vias, 1060.75 mm of track**, no signal track on a plane layer.

Repeat: `./try.sh 900 final`, or `router/route boards/bga100.kicad_pcb out.kicad_pcb 900` and then `./grade.sh bga100 out.kicad_pcb`. The seed is fixed but the stages end by the clock, so vias and length differ a little between runs. Another 900 s run gave 45 vias and 1052 mm. The first complete board exists within a few seconds.

**Still open:** nothing. 44 vias is not proven minimal. One via is priced at 10 mm of track; `VIA_COST` changes that trade.

**To know before fabrication:** many vias sit in pads, in the BGA because nothing else fits, and also in some capacitor and resistor pads. They need filled and capped vias. Some GND and +3V3 pads share a via over a short track instead of having their own.

**Not supported**
- Coupled or length-matched pairs. The USB nets are routed as single tracks.
- Copper already on the board, and keepout areas: both are ignored.
- Custom rules: only the stricter board-wide values are used.
- Pours on outer layers (tracks may cut them), split planes, several nets on one plane layer.
- Blind or buried vias, and necking a track below its class width.
- Boards much larger than this one: the maps cover the whole board and the improvement loop is tuned for tens of nets, not hundreds.
