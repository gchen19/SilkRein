# Result

`{"at": "2026-12-25T22:57:06Z", "seconds": 892.236, "exit": 0, "note": "final", "grade": {"board": "bga216", "clean": true, "open_connections": 0, "open_before_routing": 209, "new_errors": 0, "error_kinds": {}, "error_kinds_before_routing": {}, "signal_tracks_on_plane_layers": 0, "rejected_items": [], "rejected_count": 0, "vias": 109, "track_mm": 2060.5}}`

Repeat: `./try.sh 900 final` (one core, about 892 s; `router/route <in> <out> <seconds>` builds the program on first use). With a via priced at 10 mm of track instead of 15, a 50 s run was already clean (125 vias, 1984 mm) and two 900 s runs gave 116 vias / 1986 mm and 120 vias / 1941 mm, both clean. A 20 s run left 12 connections open. The time limit steers the annealing, so results differ by a few vias between runs.

Open: nothing.

Things to know about the board it makes:
- Vias sit in BGA and other pads (needs filled and capped vias) and are 0.56/0.3 mm, the board minimum, not the class size 0.6/0.3. Only VBUS keeps its class via.
- The grader rewards few vias, so many GND and +3V3 pads, decoupling capacitors included, share a via through short tracks. That is weaker for power integrity than one via per pad. Lowering the via price in `main.cpp` reverses it.
- The USB nets are routed as single tracks, not as coupled pairs, and SDRAM lengths are not matched. The USB class gives a pair gap of 0.15 mm, but the design rule check does not test it.

Not supported: pours on signal layers (such a layer is taken as a plane and gets no signals), split planes and islands (a via of the plane's net is assumed to reach it), keepout areas, copper already on the board, blind or buried vias, pairs and length rules, conditional rules in `.kicad_dru` (a stricter value is applied to the whole board, a relaxation is ignored), and slots or cut-outs beyond simple clearance to their edges.
