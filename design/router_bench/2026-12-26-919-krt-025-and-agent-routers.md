# #919: KRT 0.22.1 to 0.25.0, thirteen setups on three designs, and five routers written by agents (2026-12-26)

**Questions.** Is a newer KRT better than the pin? Which ready-made setup finishes the project's own designs? Can an
agent that gets one board's figures write a router that finishes it?

**Answers.**

- **Two layers: yes, clearly.** KRT 0.24.19 and 0.25.0 route 48 of 50 boards clean; the pin 0.22.1 routes 39. No new
  errors in either, 59 with the pin. The move itself is #908.
- **Four layers: fewer errors, not more clean boards.** 1 to 3 clean of 15 with every version; new errors fall from
  1442 to about 200. Trouting stays ahead there with 7 (`2026-12-23-658-four-layer-corpus.md`).
- **`rp2040_min`: no.** About 30 nets stay open with KRT alone in every version. Trouting with KRT or Freerouting after
  it leaves 2.
- **An agent can write a router that finishes its board, given the figures and a grader.** Each of the four designs was
  finished by the router written for it, two of them not in every run. No ready-made setup that ran finishes
  `rp2040_min` (13 tried) or the 216-ball board (7 tried).
- **Fitting the router to the board mattered less than expected.** All five came out as the same design: grid search,
  then rip-up and reroute until time is up. Two of them finish three of the four boards.

All tables below come from `tables.py` and the rows in `2026-12-26-919-krt-025-and-agent-routers/`. "a / b" is open
connections / new DRC errors; v is vias. Clean = 0 / 0.

## KRT versions

| KRT alone | boards | clean | all joined | open | new errors | route time, s |
| --- | --- | --- | --- | --- | --- | --- |
| two layers, 0.22.1 | 50 | 39 | 48 | 15 | 59 | 824 |
| two layers, 0.24.19 | 50 | 48 | 48 | 14 | 0 | 692 |
| two layers, 0.25.0 | 50 | 48 | 48 | 15 | 0 | 594 |
| four layers, 0.22.1 | 15 | 2 | 4 | 328 | 1442 | 3771 |
| four layers, 0.24.19 | 15 | 3 | 6 | 188 | 194 | 3189 |
| four layers, 0.25.0 | 15 | 1 | 4 | 191 | 206 | 3595 |

| KRT alone, open / new errors, vias, track | 0.22.1 | 0.24.19 | 0.25.0 |
| --- | --- | --- | --- |
| `ufbga81_stm32u073_hdi` | 10 / 4, 56 v, 536 mm | 6 / 0, 62 v, 608 mm | 4 / 0, 67 v, 646 mm |
| `bga100_stm32f103` | 1 / 0, 100 v, 1353 mm | 2 / 0, 97 v, 1236 mm | 1 / 0, 89 v, 1276 mm |
| `bga216_stm32f429_sdram` | 8 / 1, 153 v, 2141 mm | 3 / 0, 158 v, 2346 mm | 4 / 0, 154 v, 2307 mm |
| `rs485_node` | 0 / 1, 117 v, 1528 mm | 0 / 0, 118 v, 1541 mm | 0 / 0, 117 v, 1492 mm |
| `rp2040_min` | 29 / 0, 110 v, 1361 mm | 34 / 0, 93 v, 1234 mm | 31 / 0, 98 v, 1336 mm |

One run per board and version, KRT alone, all through SilkRein's own backend, with limits of 600 s per published board
and 600 to 900 s on the project's boards. The pin here is the fork at `2b2e1514`. The later pin `c99e05d5` (#770) gives the same
open / error counts on the three ball-grid boards (rows with `run: "current pin"`).

Two of KRT's boards ended at the limit, so their open counts say less: `kitspace_dropbot-front-panel` with 0.24.19 and
0.25.0 (137 open each), and `rp2040_min` with 0.24.19.

The two newer versions are **upstream as released**, without the fork's changes. `solder_mask_bridge` and ring
rules (#446) were on for every version.

## Thirteen setups on three designs

| setup | rs485_node | rp2040_min | bga100_stm32f103 |
| --- | --- | --- | --- |
| `tool:trouting` | 1 / 0, 120 v, 1335 mm | 4 / 0, 245 v, 2329 mm | 12 / 0, 73 v, 666 mm |
| `tool:krt` | 0 / 0, 117 v, 1492 mm | 31 / 0, 98 v, 1336 mm | 1 / 0, 89 v, 1276 mm |
| `tool:krt_guarded` | 0 / 0, 133 v, 1469 mm | 29 / 0, 108 v, 1331 mm | 1 / 0, 96 v, 1377 mm |
| `fr` | 0 / 0, 75 v, 1486 mm | 14 / 0, 139 v, 2158 mm | 17 / 0, 58 v, 756 mm |
| `tool:gridless` | 0 / 2, 67 v, 1531 mm | 10 / 206, 163 v, 3054 mm | 2 / 236, 129 v, 1201 mm |
| `tool:freerouting` | 0 / 0, 72 v, 1493 mm | 12 / 0, 137 v, 2125 mm | 3 / 0, 84 v, 1056 mm |
| `tool:trouting_then_krt` | 0 / 0, 122 v, 1301 mm | 2 / 0, 251 v, 2339 mm | 8 / 0, 81 v, 826 mm |
| `tool:trouting_then_fr` | 0 / 0, 122 v, 1301 mm | 2 / 0, 254 v, 2383 mm | 8 / 0, 79 v, 819 mm |
| `tool:krt_then_fr` | 0 / 0, 117 v, 1492 mm | 31 / 0, 99 v, 1337 mm | 1 / 0, 89 v, 1290 mm |
| `tool:krt_then_trouting` | 0 / 0, 117 v, 1492 mm | 32 / 0, 100 v, 1293 mm | 0 / 0, 90 v, 1333 mm |
| `tool:fr_then_trouting` | 0 / 0, 72 v, 1493 mm | 9 / 0, 164 v, 2475 mm | 3 / 0, 84 v, 1062 mm |
| `tool:gridless_then_fr` | 0 / 63, 95 v, 1654 mm | 28 / 35, 110 v, 1862 mm | 3 / 13, 85 v, 1083 mm |
| `tool:gridless_then_trouting` | 0 / 3, 98 v, 1448 mm | no board | 12 / 1, 76 v, 685 mm |

KRT 0.25.0 in every row that uses KRT, Freerouting 2.6.0, Trouting 0.5.1 (`f9c630f`), GridLess 0.2.0 (`22e9a10`).

- **`krt_then_trouting` on `bga100_stm32f103` is clean by KiCad's rules, but runs 6 pieces of signal track through a
  plane layer.** Two repeats gave the same board (`run: "repeat"`).
- Setups that start with Trouting had 1800 to 2400 s on `rp2040_min` and the others 900 to 1200 s, because Trouting
  returns nothing when time runs out.

## Five routers written by agents

| router | rs485 | rp2040 | bga100 | bga216 |
| --- | --- | --- | --- | --- |
| `bga216` | 22 open | 47 open | clean 1 of 1, 42 v, 1140 mm | clean 2 of 3, 110 v, 2045 mm |
| `bga100_a` | clean 1 of 1, 43 v, 1351 mm | 17 open | clean 3 of 3, 45 v, 1051 mm | clean 1 of 1, 120 v, 1967 mm |
| `bga100_b` | clean 1 of 1, 43 v, 1372 mm | 2 open | clean 3 of 3, 45-48 v, 1069 mm | 2 open |
| `rs485` | clean 3 of 3, 30-32 v, 1456 mm | crashes | crashes | crashes |
| `rp2040` | clean 1 of 1, 38 v, 1311 mm | clean 4 of 5, 90-104 v, 2078 mm | clean 1 of 1, 41 v, 1339 mm | 1 open |

Source, brief and the agents' own notes: `experiments/agent_routers_919/`. A router is named for the board it
was written for; `bga100_a` and `bga100_b` come from two different Claude models. Vias are the range and track the median of the clean runs. Open counts are the best run.

**Set-up.** Each agent got one placed board, a sheet of its figures (parts, nets, area, layers, pad pitch, rules) and
`BRIEF.md`. It chose the method, wrote the program, and could have KiCad grade it on that same board as often as it
liked (5 to 23 times, 1 to 2.5 h). The `rp2040` router is from an earlier round with a longer brief and was cut off
after 69 minutes.

**An earlier build.** `agent_routers.jsonl` also has ten rows named `rp2040 (earlier build)`, the program that agent had
compiled 12 minutes before its last change to the source. That build is not in the repository, so the table leaves it
out. It did about as well: clean in 4 of 5 runs on `rp2040_min` with 79 to 98 vias, clean on the RS-485 and 100-ball
boards, 1 open on the 216-ball board.

**Runs.** 890 s, one core, a single thread. Ready-made setups had 600 to 2400 s and could use all four cores.

**Checks.** A separate agent read the code and found no stored routes and nothing copied from the ready-made routers.
It also renamed, reordered and shifted each board: four routers still finished, and the 216-ball one left one
connection open, as in 1 of its 3 runs on the original. The 21 clean boards checked by kicad-cli alone: 0 open, 0 errors.

**What clean does not mean here.**

- USB pairs run as two separate tracks, and SDRAM lengths are not matched.
- On the 216-ball board 134 surface pads for power and ground share 9 to 11 vias; KRT uses 36 to 40. The brief ranked
  fewer vias higher, and this weakens the supply.
- Vias in pads: 31 of 45 on the 100-ball board (KRT 44 of 89, Trouting 51 of 73). They need filling and capping.
- None handles pairs, length rules, keepouts or copper already on the board. The RS-485 router crashes on the other
  three boards.

## Method and limits

- **Boards.** The 50 two-layer boards are the `pr50` subset of `pcbworld-d3`, the 15 four-layer ones `pcbench-4l`
  (`kicad_mcp/scripts/corpora/`). Their files are not in this repository, only their results. The other boards are built from specs in
  `experiments/authoring_ab_1792/specs/` and `kicad_mcp/tests/datasets/bga_2549/`.
- **Grade.** `router_bench.grade`: refill, then KiCad 10.0.9's DRC against the original project, net of the bare board.
- **One run per cell** unless a count is given. A tiny change can move a dense board by several errors, so a gap of one
  or two boards is no gap.
- **Load.** Two to four routes ran at a time on a four-core machine. A setup that hit its limit might do better alone.
- **Code.** The three-design rows of Trouting, Freerouting alone and GridLess were made between `46449ad2` and
  `d64ee9bf`, the KRT rows with `862e67de`.
- **Setting.** Freerouting ran with `SILKREIN_FR_PASS_CAPS=off`, so its pass count was not capped; `reproduce.py` sets
  the same.

## Run it again

    bash experiments/agent_routers_919/setup_routers.sh
    kicad_mcp/.venv/bin/python experiments/agent_routers_919/reproduce.py rs485_node -e krt freerouting
    bash experiments/agent_routers_919/route_made.sh rs485 rs485_node

Five routes repeated from an empty folder (KRT on `rs485_node`, `bga100_stm32f103` and `bga216_stm32f429_sdram`,
`tool:freerouting` on the first, GridLess on the second) gave exactly these numbers.
