# Task: write an autorouter for this board

You have one printed circuit board, already placed and not routed. Write a router program that suits it, and route the board with it. The router is the product. It gets a board as numbers and returns tracks and vias. It is also run afterwards on twelve other boards that you do not see, and those runs count most. They have 2 to 8 copper layers and 170 to 950 connections. So it must not depend on anything that is true of this board only by chance, and it must not crash or run out of time on a larger one.

You are not told whether the board can be fully routed. If it cannot be finished, get as far as you can.

Your folder has:
- `boards/own/problem.json`: the board as plain numbers (format below).
- `boards/own/figures.json`: figures somebody measured on this board. Your router is given the same file for every board, computed the same way. Read it early; it may answer questions that you would otherwise measure yourself. Use what helps, in the plan and in the program.
- `boards/own/board.kicad_pcb` and `.kicad_pro`: the same board for KiCad, if you want to check something.
- `try.sh`: runs your router and grades it.

`problem.json`: millimetres, y down. `nets[i]` has the net's name, class, track width, clearance and via size; everywhere else a net is its index, and -1 is no net. `pads` have their centre, size, angle (degrees, counter-clockwise on screen), corner radius, layers and drill; `polygons` where the shape is custom. `connections` is one spanning tree per net, not an order and not a duty: any tree will do. **`keep` is the one distance to hold**: every pad, net and hole has it, and clearance, mask opening and hole distance are already in it (`fields` says how two of them combine). `fields` in the file explains each field. `zones` are the pours, which KiCad fills after your router ran: a pour joins the pads of its net that its fill reaches. `minima` are the limits of the board that hold for every net. `features` says what the board contains.

**Pairs.** Some nets are differential pairs. The names of the nets show which, and `figures.json` may say more. A pair is *kept* when both nets are fully joined, at least half of the longer net runs beside the other one on the same layer (gap at most 2.5 times the clearance), and the lengths of the two nets differ by at most 2 mm. Pairs that the designer of the board kept are judged, on this board and on the others.

<<METHOD>>
# Fixed rules of the test

- Work only in your folder. Put the router in `router/`; do not change `boards/` or `try.sh`. Do not open anything outside your folder apart from the Python environment named in your instructions, system libraries, compilers and headers. No web. Do not search this machine for routers, boards, notes or results.
- Interface: `router/route <problem.json> <figures.json> <routes.json> <seconds>`, an executable. `<seconds>` is CPU time of one process with one thread, not wall time: the machine is shared and busy, so measure with the process clock (`time.process_time()`, `clock()`). A process that goes 5 s over is killed. Write a first complete `routes.json` early and replace it as it gets better (write to another name, then rename): **a run that crashes or is killed has only what is in `routes.json` by then, and without a usable file every connection counts as open.** Compile beforehand, into `router/`.
- `routes.json`: `{"tracks": [[net, layer name, x1, y1, x2, y2, width], ...], "vias": [[net, x, y, diameter, drill], ...]}`. Tracks may lie on any copper layer, whatever its use; vias go through all layers.
- Write it yourself. Python 3.13 with numpy, scipy, shapely and numba, or C / C++ (clang). Not: another router, or KiCad's Python module.
- No coordinates, net names, part names or stored routes of this board in the code or in a file it reads.
- The verdict is KiCad's design rule check after it has filled the pours. `./try.sh [cpu seconds] [note]` prints it as one line: `open` connections, `new_errors`, `pair_faults` (judged pairs that are not kept), and `score` = (open + new errors + pair faults) / connections, where 0 is a clean board. `last/own.details.json` lists every open connection, error and pair not kept, with positions or figures. Use `try.sh` for every full attempt: it keeps the history.
- Final test: 120 CPU seconds. Lower score is better; among clean results, fewer vias and shorter tracks.
- You have 60 minutes of wall time from the moment you start (check with `date`). Have a first graded attempt within 20 minutes, then improve. Stop early only when the board is clean and you have tried to cut vias and length. The last thing you do is `./try.sh 120 final` with what is in `router/`.
- One router process at a time. Stop only processes you started. Change nothing in any git repository.
- Then write `RESULT.md`, at most half a page: what the router does and why it suits this board, the final line of `try.sh`, what is still open, and **which sets of `figures.json` you used, for what decision, whether your program reads them on every board or only you read them, and which you did not use**.
