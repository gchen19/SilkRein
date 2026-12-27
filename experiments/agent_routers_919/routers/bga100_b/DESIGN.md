# Design

`router/route in.kicad_pcb out.kicad_pcb seconds`: `frontend.py` reads the board, the `.kicad_pro` net classes and
the `.kicad_dru` via rule; `core.cpp` routes on a 0.1 mm grid on F.Cu and B.Cu; `smooth.h` cleans up.

| stage | what it does | board figure it is there for |
|---|---|---|
| Clearance maps | For each object size (each track width, via) and layer: which grid points are legal, from exact rounded-rectangle pad shapes, holes, edge. Via hole spacing is separate. | 0.8 mm BGA with 0.5 mm balls: no track fits between balls (0.30 gap, 0.43 needed) and no via fits diagonally, but a 0.56 via in the pad clears its neighbours (0.27 >= 0.15). |
| Neck-down | Within 3 mm of a net's own pads it may use a narrower width, down to the board minimum, at a small penalty. | 0.5 mm pitch USB-C pads against 0.5 mm VBUS and 0.3 mm power tracks. |
| Plane connection | A GND or +3V3 SMD pad searches to the nearest new via site, existing same-net copper or through-hole pad, so pads share vias. | Two inner planes; 62 of 205 pads are on those two nets; only two signal layers. |
| Negotiated congestion | A* per net; shared space gets dearer each round (present factor x1.6, history) until there is none. Several orders and via costs. | 29 nets funnel into one BGA and one fine connector: local contention, little global congestion (25 mm wire per cm2). |
| Neighbourhood search | Rip 1-5 nearby nets, or up to 7 plane-pad stubs, and reroute with all else as a wall. Threshold acceptance, annealed in cycles; best state kept. Cost = length + 8 mm per via. | The board is connected within seconds, so almost all of the time can go on vias and length. |
| Any-angle clean-up | Corners are cut and pulled tight, each new segment checked against the exact shapes. | Sparse board with long runs: octile paths waste 3-4 %. |

Grid phase is chosen from the pad centres (BGA balls land on grid points); the step halves for pads finer than 0.45 mm
pitch. Seeds are fixed, but the search is bounded by time, so results vary slightly between runs.
