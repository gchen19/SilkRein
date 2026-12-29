# Result

`{"board": "bga100", "clean": true, "open_connections": 0, "new_errors": 0, "signal_tracks_on_plane_layers": 0, "vias": 47, "track_mm": 1060.82}` (871 s of 900)

Repeat: `./try.sh 900 final` (builds `router/core` with g++ if missing). Already clean at a 12 s limit; the rest of the
time only lowers vias and length (52 vias / 1063 mm at 12 s), and figures vary a little between runs.

Open: nothing for the grader. The two USB pairs are routed as separate nets: no coupling, gap or length matching.

Not supported: signal layers other than F.Cu/B.Cu; boards without their planes' layers as inner zones (F/B pours are
ignored); split planes; keepout areas; copper already in the input (it is not avoided); blind/micro vias; footprint-local
or other custom clearance rules beyond the generic via hole clearance; custom pad shapes (read as rectangles); large or
very dense boards (memory and time grow with area / step^2).
