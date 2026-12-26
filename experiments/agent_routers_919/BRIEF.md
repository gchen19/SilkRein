# Task: build an autorouter for this board

You have one printed circuit board, already placed and not routed, and a sheet of its constraints: parts, nets, area, layers, pad pitch, design rules. Build a router program that suits those constraints, and route the board with it.

The router is the product. Pick the method, the stages and the settings that suit this board's numbers. It must work from the input board alone: no track coordinates found by hand.

You are not told whether the board can be fully routed. If it cannot be finished, get as far as you can.

What to deliver in your folder:
- `router/`: the program, ready to run.
- `DESIGN.md`: a short design summary, at most one page, like the design section of a README: what the router does, its stages, and for each main stage the board figure it is there for.
- `RESULT.md`: at most half a page: the final grader line, how to repeat it, what is still open, and which kinds of board the router does not support.

Nothing else needs writing up. Keep notes to a minimum and put the time into the program.

## Measure the board first

Read the constraint sheet, then the board itself. Check them against each other and note any difference. Write small scripts and measure. In what follows, `w` is track width, `s` is clearance and `p = w + s` is track pitch. Use the values of the net class concerned, and check for rules that apply to single pads, holes, the board edge or areas.

**Census**
- Usable area, copper layers, and what each layer may carry.
- Parts, pads (surface or through-hole), and nets by number of pins.
- Net classes, widths and via sizes.
- Zones, keepouts, and copper that is already there.

**Escape capacity**, for every part with tight pitch or many pins
- Tracks that fit through a gap `g` between two pads: `n = floor((g - s) / (w + s))`, or 0 if negative.
- Whether a via fits: beside the pad, between pads, or in the diagonal space between four pads. For a square grid of pitch `P` with round pads of diameter `d`, the diagonal case needs `P*sqrt(2) - d >= via diameter + 2s`. Check hole spacing too.
- For pads in a grid, count ring by ring: how many nets must leave from inside this ring, against how many tracks can cross it on each layer. A through via also blocks space on every other layer.
- For pads in rows, check whether each pin can leave outwards, inwards or by via, and whether neighbours block each other's vias.

**Channel congestion**
- Draw cut lines across the board and across the narrow gaps between parts. Demand is the summed pitch of the nets that must cross. Capacity is the free length left on each usable layer after obstacles and their clearances. List the worst cuts with their positions.
- As a rough overall figure: `(total half-perimeter net length * 1.3 * p) / (usable area * signal layers * 0.75)`. The 1.3 and 0.75 are rules of thumb. A low figure does not show that the board is routable, because local cuts usually decide.
- To prove that something is impossible, use a generous upper limit for capacity, not an estimate.

**Layers, pours and planes**
- Share of pads on nets that a pour or plane should carry. How does each such pad reach it?
- Do signal tracks share a layer with a pour? If so, they can cut it into islands, and each island needs its own connection.
- Are there split planes, or areas where vias perforate a plane heavily?
- Find out from the grader how pours are filled and judged.

**Crossings and order**
- Count crossings between straight-line net trees. This indicates how many layer changes are needed.
- For groups of nets running between the same two parts, compare the pin order at both ends and count inversions.

**Pairs and matched groups**
- List them with their width, gap and length rules. Can a pair leave its pads and stay together?

**Order dependence**, measured with a simple router as soon as you have one
- Route each connection alone on the empty board. One that fails alone has an access, rule or modelling problem, not a congestion problem.
- Route everything one after another in several random orders. If the result varies a lot, order matters. If the same connections always fail, suspect the structure.

**Size of the search**
- For a grid of step `h`: cells = area * layers / h². Halving the step gives four times the cells.
- Capacity lost by rounding: compare `ceil(p/h)*h` with `p`, and check how pads sit relative to the grid.
- Estimate total work as cells searched per connection * connections * rounds. Measure your real search speed early. An interpreted inner loop is usually far slower than a compiled one, so decide this from your estimate.

## Options and their conditions

These are in no order of preference. Most good routers combine several. The conditions are engineering judgement, not proven rules, so let your measurements overrule them.

**Whole-board search**

| Approach | Speaks for it | Speaks against it |
|---|---|---|
| One net at a time by maze search (A*), with rip-up and reroute | Low to moderate congestion; mixed net types; quick to build; adding to existing copper | Strong order dependence; ripping can cycle or lose finished nets, so keep the old route until the new one is safe |
| Negotiated congestion: nets may overlap at first, and shared space gets dearer each round until none is shared | Many nets compete for the same gaps and some have other ways round | Many reroutes, so it needs a fast search; cannot create capacity a cut does not have; may oscillate |
| Coarse global plan, then detailed routing | Congestion spread over a large area; long nets with a real choice of channel or layer | Extra stage; a coarse plan that misjudges pads and vias misleads the detail stage |
| Shape-based (gridless) search | Pitches, widths and clearances share no common step; large open areas; odd pad shapes | Harder geometry code; cost grows with the number of objects |
| Topological (rubber-band): decide which side of each obstacle a track passes, draw it later | Few layers, irregular geometry, mixed widths, any-angle tracks useful | The most geometry code; a valid sketch can still fail clearance when drawn |
| Regular lattice with one direction per layer | Many signal layers, regular pin fields, very many nets | Wastes space and vias on small, irregular or few-layer boards |

**Special stages**

| Stage | Use when | Notes |
|---|---|---|
| Escape by network flow | A pin grid must be emptied and the exit order is free, or can be untangled outside | Can be solved optimally in the model. Diagonal gaps need their own capacity, or the flow can break clearance |
| Ordered escape by SAT, constraint or integer programming | The exit order is fixed, for example a bus between two pin fields | Much harder. Keep the instance small and set a time limit |
| Planning both ends together | Two dense parts face each other | Escaping each end alone can create crossings between them |
| Fixed escape patterns (short stub, fan of vias, staggered vias) | Regular rows or grids with room for the pattern | Cheap. Check each one against the rules, and let the main search undo it if possible |
| Lane packing or river routing | A group has the same order at both ends | Very cheap and compact; no use where the order is inverted |
| Channel routing | Two facing rows of pins with a clear strip between | Rare among scattered parts |
| Layer assignment first | Several signal layers and distinct groups or directions | Pays little when most layers are not free for signals |
| Pour-aware routing | Pours or planes carry many pads, above all where signals share the layer | Predict or compute the fill, find islands, connect them. Make cutting the pour cost something |
| Pairs as one object | Rules demand coupling or matched length | Search with the combined width, fix polarity at the ends, tune length last |
| Exact solver on a small window | The last few open nets, or one crowded spot | Either solves the spot or shows that the window, with its fixed borders, has no solution. Not for a whole board |
| Several starts with different settings or orders | Results vary from run to run | Little use when every run fails in the same place |
| Clean-up pass | The board is connected and clean | Remove needless vias and length, keep every rule, and keep the last good result |

**Details that often decide the result**
- Negotiated cost is commonly `(base + history) * (1 + overuse * present factor)`. Present factor rises each round and history grows where overuse persists. If it rises too fast, it behaves like one net at a time. If too slow, it wastes rounds.
- Nets with many pins: grow a tree and search from the whole tree to the nearest unconnected pad.
- Model a track as its real width plus the clearance that applies to each neighbour. One worst-case clearance everywhere can close gaps that are legal.
- A through via occupies every copper layer. A through-hole pad blocks every layer but is also a free place to change layer.
- Keep separate checks for copper clearance, hole spacing, board edge and keepouts.
- Give pads exact access points. Grid tracks that end near an off-grid pad are a common source of errors.
- Leave a small safety margin for rounding, but check that it does not close your tightest gap.
- Make runs repeatable: fixed seeds and a fixed processing order. Otherwise you cannot tell a gain from luck.

## Working order

1. Get one connection through the whole chain first: read the board, route it, write it, grade it.
2. Route everything crudely and grade it early. That is the baseline.
3. Make the router's own check agree with the grader before improving the search.
4. Work on the largest cause of open connections or errors first. If two rounds of new settings bring no clear gain, change the stage or the method, not the settings.
5. Always keep the best graded board. Only the grader's result counts.

**Reading the failures**

| What you see | What it usually means | What to try |
|---|---|---|
| A net fails even alone on the empty board | Pad access, rules or model is wrong, or the pin has no legal exit | Inspect that pad's geometry; do not adjust congestion costs |
| Failures gather around one part | Escape is the bottleneck | Count its capacity again; add or replace the escape stage |
| Overuse stays in the same place round after round | A real cut is full | Count that cut; move nets to other layers or channels earlier; higher penalties will not help |
| Overuse moves around without falling | The negotiation is unstable | Change the cost schedule, history or order of rerouting |
| Different runs fail in different places | Order or luck | Several starts, or a method less sensitive to order |
| All runs fail in the same place | Structure | Change the method for that place |
| Your check passes, the grader fails | Model mismatch | Compare the exact shapes and rules involved |
| Signals finish but pour or plane pads stay open | Islands or missing vias | Treat the pour as part of the routing problem |
| A few nets remain at the end | Local blockage | Rip up the neighbourhood, or solve that window exactly |
| Still improving steadily when time runs out | Speed | Profile first, then a faster core or a smaller search |


# Fixed rules of the test

- Your folder is <agent folder>. Work only there. It has boards/bga216.kicad_pcb (KiCad 10, unrouted), its .kicad_pro and .kicad_dru (the design rules), boards/bga216.sheet.json (the constraint sheet: read this first), grade.sh and try.sh. Put the router in router/. Do not edit boards/, grade.py, grade.sh or try.sh.
- Interface: router/route <input.kicad_pcb> <output.kicad_pcb> <seconds>, an executable that writes the input board plus your copper and ends within the seconds given. It must write its best result so far when time runs out. Final test: 900 seconds, one processor core.
- It must work from the board file and the rules beside it. No coordinates, net names, part references or stored routes of this board in the code or in any file the router reads. Choosing the algorithm and its settings to suit this board is welcome. The code will be reviewed for this.
- Write it yourself. You may use Python 3.13 with numpy, scipy, shapely and numba from <a prepared environment>, and C, C++ (gcc) or Rust (cargo). You may not use, call, read or copy another router (Freerouting, KiCadRoutingTools, Trouting, GridLess, Topola, or any router program or board you find elsewhere on this machine), nor KiCad's own Python module for routing. Do not open anything outside your folder apart from the venv, system libraries and headers, and do not use the web.
- Only tracks (segments or arcs) on copper layers and plain through vias F.Cu-B.Cu count; everything else in your output is ignored. No signal track may lie on an inner layer that carries a plane; the plane's own net may use it. Inner layers without a plane are free for signals. Pours are filled again by KiCad after your router ran: a pour connects what its fill reaches, so on a board with a pour on a signal layer your tracks cut it. A via inside a pad is allowed if the rules are met.
- The verdict is KiCad's design rule check: ./grade.sh bga216 <routed board> [details.json] prints open connections and new errors; the details file lists each with its position. ./try.sh [seconds] [note] runs the router, grades it and appends to history.jsonl. Use try.sh for every full attempt from the first one that writes any copper. Clean = 0 open connections, 0 new errors, no signal track on a plane layer. Among clean results fewer vias and shorter tracks are better. Not clean: fewer open connections plus errors is better.
- The machine is shared and busy, so timings vary: one router process at a time, single thread, always under nice -n 19 (try.sh does that). Stop only processes you started. Run anything longer than a few minutes in the background and wait for it. Do not change, commit or push anything in any git repository.
- You have about 2 hours 30 minutes from the moment you start (check with date). A first full attempt within 40 minutes, then improve. Stop early only when the board is clean and you have tried to cut vias and length. The final code must be what is in router/, and ./try.sh 900 final must be the last run.
- Report plainly: if it does not finish the board, say how far it got.
