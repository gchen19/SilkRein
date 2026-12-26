# Result

The board is fully routed and clean. Last run, `./try.sh 900 final`, 874 s on a shared machine:

```
clean true, open_connections 0, new_errors 0, signal_tracks_on_plane_layers 0, vias 31, track_mm 1408.59
```

**Repeat it:** `router/build.sh` (needs g++ with C++20), then `./try.sh 900`. The search is seeded but runs against the clock,
so results vary a little. The three 900 s runs, not all with the same settings, gave 32 vias / 1460 mm,
29 / 1501 and 31 / 1409. With 8 s allowed the board was already clean, at 69 vias / 1564 mm.

**Still open:** nothing. Fewer vias are possible (29 were reached, with 92 mm more track), and no lower limit was proven.

**Things to know:** tracks run at any angle, not only 45 degrees. A few vias sit inside surface pads, which the rules
allow but which can need filled vias in assembly. Most ground pads are chained on the front to save vias.

**Not supported:** inner copper layers (left unused), more than one pour, keepout areas, copper already on the board,
parts of the outline drawn as arcs or circles, differential pairs and matched lengths, custom rules in `.kicad_dru`
(this board's one rule is looser than what the router keeps), blind vias. Oddly shaped pads are treated as boxes.
