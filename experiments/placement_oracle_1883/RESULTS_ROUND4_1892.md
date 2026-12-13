# SR-1892 — round 4: acceptance run for the placement tools

2026-10-07, main at ba93b657, KRT v0.22.1 (the pinned version). Pre-registration:
`PREREGISTRATION_ROUND4_1892.md`. Rows: `data/round4_outcome.json`;
placements and the `check_placement` output for each final board:
`data/arms/`; the agents' reports, condensed: `data/round4_agent_notes.md`.

## 1. Did the agents use the tools?

Three agents had `describe_placement_context`, `check_placement` and
`report_placement_channels` (through `placement_tools.py`); three had
neither. Same brief otherwise, launched together.

| | blind_4 | blind_5 | blind_6 | tools_1 | tools_2 | tools_3 |
|---|---|---|---|---|---|---|
| builds used (of 12) | 3 | 3 | 3 | 3 | 3 | 3 |
| first build | 9 DRC errors | throwaway grid, refused | 6 courtyard overlaps | legal | legal | legal |
| tool calls (context / check / channels) | — | — | — | 1 / 3 / 3 | 1 / 3 / 3 | 1 / 3 / 3 |
| tokens | 152 k | 162 k | 127 k | 138 k | 165 k | 164 k |
| final board: DRC errors, `check_placement` | 0, legal | 0, legal | 0, legal | 0, legal | 0, legal | 0, legal |

By the pre-registered rule (a tool is used when at least 2 of 3 agents name a
concrete move it caused):

| tool | used? | what it changed |
|---|---|---|
| `describe_placement_context` | **yes, 3 of 3** | Every rotation and both header positions were derived from `frame`, `origin`, `pads` and `courtyard` before the first build; all three first builds were legal (0 of 3 in the blind arm). `consequences` (GND poured on B.Cu only) and `net_classes` (VBUS 0.5 mm) changed spacing beside the MCU and the edge channels in all three. Two agents called it the most useful of the three. |
| `report_placement_channels` | **yes, 3 of 3** | Each acted on one `gaps … fits: false` finding next to an IC (caps moved out of an escape, the crystal group shifted, the flash moved 0.8 mm). One turned the flash on `pin_order.rotate`. One moved a capacitor on `power_pins.nearest`. |
| `check_placement` | **no** | It reported `legal: true` on all nine builds, so it never located anything. All three valued it as confirmation (and for `outside_outline`, which KiCad DRC lacks); one said it let them stop at 3 builds. |

The blind arm did the same work by hand. All three spent build 1 learning
footprint geometry, two wrote their own courtyard checker, and two read the
pour layer and the net classes out of the emitted board and `.kicad_pro`.
"Footprint geometry up front" and "the rules" were the top two requests in
SR-1883; neither appears in any tools-arm wish list this round.

What the tools agents found wrong, by how many said it:

- **`pin_order` crossings (3 of 3).** The count is the same whichever way the
  flash faces, it does not say which nets cross, and it does not separate a
  crossing forced by the pinout (RUN to J4.14) from one placement can fix. One
  agent spent a build on it and reverted.
- **`sides[].side` is footprint-local (3 of 3).** Confusing once the part is
  rotated; all three read `faces` instead.
- **`power_pins.enclosed` and `via_room.blocked` (3 of 3).** True and
  inherent to the package, or always empty. No move.
- **`courtyard_clearance_mm: 0.25` (3 of 3).** Not clear whether the courtyard
  boxes already include it (the tool's docstring says they do; its output does
  not). One agent's
  own pre-check, built from those boxes, cost it area around J1.
- **Empty `gaps` on the MCU's two header-fan sides (1 of 3).** "No problem" and "not analysed" look the
  same, and parts standing inside a fan are not reported. tools_2's three open
  nets are GPIO22/23/24, in the fan where it stood R9/D1 and C8 (the cause is
  my reading of the board, not measured).
- `context.board.size_mm` is null, so nothing is board-relative (2 of 3).
- A `gaps` finding assumes tracks leave straight out between the two
  neighbours; two agents judged theirs a false positive and moved anyway.

Still wanted by all six, with or without tools: how the router behaves — whether
it hops to B.Cu under the pour, puts vias beside QFN pads, routes GND or leaves
it to the pour, and whether an edge channel behind a header is usable.

## 2. Routed outcome

`autoroute(engine="freerouting")`, one route per board, graded against the
original project rules.

| board | Freerouting left open | unconnected | DRC errors | **unc + DRC** | vias | track mm | ratsnest crossings |
|---|---|---|---|---|---|---|---|
| blind_4 | 5 | 0 | 5 | **5** | 68 | 1203 | 87 |
| blind_5 | 1 | 0 | 0 | **0** | 38 | 1101 | 74 |
| blind_6 | 6 | 1 | 1 | **2** | 79 | 1221 | 89 |
| tools_1 | 5 | 2 | 0 | **2** | 67 | 1227 | 88 |
| tools_2 | 7 | 3 | 0 | **3** | 67 | 1206 | 67 |
| tools_3 | 4 | 0 | 2 | **2** | 71 | 1231 | 70 |
| recorded blind_1 / 2 / 3 | 6 / 6 / 9 | 1 / 5 / 6 | 0 | **1 / 5 / 6** | 62 / 56 / 79 | | 73 / 83 / 89 |
| recorded oracle_1 / 2 / 3 | 10 / 6 / 5 | 2 / 1 / 2 | 0 | **2 / 1 / 2** | 68 / 66 / 61 | | 79 / 68 / 78 |
| `place_board`, 64 × 36 | 11 | 10 | 0 | **10** | 74 | 1229 | |

- **No detectable outcome effect.** Fresh blind 0 / 2 / 5, tools 2 / 2 / 3: the
  ranges overlap, so by the pre-registered reading there is nothing to claim at
  n = 3. The tools arm is tighter and the blind arm holds both the best and the
  worst fresh board.
- **blind_5 is the first board in this series to route clean** (0 open, 0
  errors, 38 vias against 56–79 everywhere else). Its agent kept capacitors out
  of both header fans and put the spare +3V3 capacitors on the header's own
  power pins. That is a floorplan choice no tool here suggests.
- **Every DRC error on a fresh board is `copper_edge_clearance`, and all of
  them are Freerouting's own** (present before the finish). Three of six
  boards have them — the ones whose agents left a channel behind the headers.
  Filed as SR-1981. Counting open nets only: blind 0 / 0 / 1, tools 2 / 3 / 0.
- **The recorded placements reproduce round 3 exactly** (1 / 5 / 6 and
  2 / 1 / 2), so nothing in main moved the router for those boards.
  `place_board` at the requested outline is at 10 (31 in round 3, before
  SR-1917).
- Ratsnest crossings again do not order the agent boards (the clean board has
  74, the 3-open board 67).

## 3. Exploratory, not pre-registered: the edge-clearance option

The three boards with edge errors, re-routed with
`board_edge_clearance_mm=0.5`:

| board | default: unc + DRC | with the option: unc + DRC |
|---|---|---|
| blind_4 | 0 + 5 | 1 + 0 |
| blind_6 | 1 + 1 | 0 + 0 |
| tools_3 | 0 + 2 | 4 + 8 (Freerouting shorts CC1 to USB_CONN_DM at the USB-C connector) |

It removes the edge errors and on tools_3 makes Freerouting short two nets
beside an edge-mounted connector (SR-1981).

## 4. What this settles

- Items 1 and 3 of SR-1892 pass the acceptance criterion: agents use them, for
  named decisions. Item 2 (`check_placement`) was not needed by agents that
  had item 1, on this circuit. It stays worth having as the gate on a placement
  nobody has looked at, which is what it found on the SR-1883 tool board.
- The tools did not reduce builds or tokens: every agent stopped at 3 builds.
  What changed is what the first build was for.
- Next for the channel report, in the order the evidence supports: analyse the
  fan between an IC side and the header it feeds, including parts standing in
  it; name the nets behind a `pin_order` count and drop the forced ones;
  board-frame side names.
- An outcome claim still needs more than n = 3, and SR-1981 fixed first: the
  edge errors are a larger share of the primary than the arms differ by.

## Deviations and limits
- The first pass of all 13 routes ran with the worktree's KRT submodule at
  v0.22.0 instead of the pinned v0.22.1. Found from the route result's own
  drift warning; every board was re-routed at the pin and every primary is
  identical. The first pass is kept as `data/round4_outcome_krt0220.json`.
- One circuit, one outline, one caller model, n = 3, one route per board. The
  tools were reached through a command-line front, not the MCP transport.
- The decision logs are the agents' own accounts.
