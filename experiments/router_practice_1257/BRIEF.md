# Task: write an autorouter

<<BOARDS>> Write a router program and route <<IT>> with it. The router is the product. It gets a board as numbers and returns tracks and vias. It is run afterwards on twelve other boards that you do not see, and **only those runs count**. They have 2 to 8 copper layers and 160 to 950 connections. So it must not depend on anything that is true of <<THIS>> only by chance, and it must not crash or run out of time on a larger one.

You are not told whether <<EACH>> can be fully routed. If one cannot be finished, get as far as you can.

Your folder has:
<<FOLDERS>>- In each: `problem.json`, the board as plain numbers (format below); `figures.json`, figures somebody measured on that board (your router is given the same file for every board, computed the same way); `board.kicad_pcb` and `.kicad_pro`, the same board for KiCad, if you want to check something.
- `try.sh`: runs your router on a board and grades it.

`problem.json`: millimetres, y down. `nets[i]` has the net's name and class; everywhere else a net is its index, and -1 is no net. `pads` have their centre, size, angle (degrees, counter-clockwise on screen), corner radius, layers and drill; `polygons` where the shape is custom. `connections` is one spanning tree per net, not an order and not a duty: any tree will do. <<RULES>> `fields` in the file explains each field. Read all of it: the other boards have things that <<THIS>> may not have. `zones` are the pours, which KiCad fills after your router ran: a pour joins the pads of its net that its fill reaches. `features` says what the board contains.

**Pairs.** Some nets are differential pairs. The names of the nets show which. A pair is *kept* when both nets are fully joined, at least half of the longer net runs beside the other one on the same layer (gap at most 2.5 times the clearance), and the lengths of the two nets differ by at most 2 mm. Pairs that the designer of the board kept are judged, <<HERE>> and on the others. `pairs` in the line of `try.sh` is how many of a board are judged; it can be 0, while ten of the twelve others have some.

<<METHOD>>
# Fixed rules of the test

- Work only in your folder. Put the router in `router/`; do not change `boards/` or `try.sh`. Do not open anything outside your folder apart from the Python environment named in your instructions, system libraries, compilers and headers. No web. Do not search this machine for routers, boards, notes or results.
- Interface: `router/route <problem.json> <figures.json> <routes.json> <seconds>`, an executable. `<seconds>` is CPU time of one process with one thread, not wall time: the machine is shared and busy, so measure with the process clock (`time.process_time()`, `clock()`). A process that goes 5 s over is killed. Write a first complete `routes.json` early and replace it as it gets better (write to another name, then rename): **a run that crashes or is killed has only what is in `routes.json` by then, and without a usable file every connection counts as open.** Compile beforehand, into `router/`.
- `routes.json`: `{"tracks": [[net, layer name, x1, y1, x2, y2, width], ...], "vias": [[net, x, y, diameter, drill], ...]}`. Tracks may lie on any copper layer, whatever its use; vias go through all layers.
- Write it yourself. Python 3.13 with numpy, scipy, shapely and numba, or C / C++ (clang). Not: another router, or KiCad's Python module.
- No coordinates, net names, part names or stored routes of a board in the code or in a file it reads.
- The verdict is KiCad's design rule check after it has filled the pours. `./try.sh <board> [cpu seconds] [note]` prints it as one line: `open` connections, `new_errors`, `pair_faults` (judged pairs that are not kept), and `score` = (open + new errors + pair faults) / connections, where 0 is a clean board. `last/<board>.details.json` lists every open connection, error and pair not kept, with positions or figures. Use `try.sh` for every full attempt: it keeps the history.
- Final test on each of the twelve boards: 120 CPU seconds. Lower score is better; among clean results, fewer vias and shorter tracks.
- You have 60 minutes of wall time from the moment you start (check with `date`)<<SHARE>>. Have a first graded attempt within 20 minutes, then improve. The last thing you do is `./try.sh b1 120 final` with what is in `router/`.
- One router process at a time. Stop only processes you started. Change nothing in any git repository.
- Then write `RESULT.md`, at most half a page: what the router does, the final line of `try.sh`, what is still open, how you made sure that it works on boards you do not see, and where the program takes the distances from that it holds.
