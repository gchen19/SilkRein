# SR-1892 — acceptance run for the placement tools (written before any arm ran, 2026-10-07)

Main at 0d4ec640. Protocol and harness as `PREREGISTRATION.md` (SR-1883) with the
changes below.

## Question
1. Do agents placing a board USE `describe_placement_context`,
   `check_placement` and `report_placement_channels`, and for which decisions?
   This is the acceptance criterion in SR-1892.
2. Does having them change the routed outcome against a concurrent blind arm?
   n = 3 per arm; SR-1892 already says an outcome claim needs more than that.

## Fixed conditions
`rp2040_min` (`data/rp2040_min.spec.json`), 40 parts, 2 layers, outline fixed
at 64 x 36 mm. An agent's only output is `{board_mm, parts: {ref: [x, y, rot]}}`;
`build_board.py` turns it into a board. At most 12 builds per agent. Caller
model: Opus 5.5, no sub-agents. No agent may run a router or
`diagnose_routability`.

## Arms
| arm | n | what the placer may use |
|---|---|---|
| `blind` (fresh: blind_4..6) | 3 | `build_board.py`, `kicad-cli pcb drc`, renders it looks at |
| `tools` (tools_1..3) | 3 | the same, plus `placement_tools.py context / check / channels` |
| recorded (blind_1..3, oracle_1..3) | 6 | no new agent: the SR-1883 placements, rebuilt and re-routed on this main |
| `place_board` | 1 | no agent, 64 x 36 requested |

The two fresh arms get the same brief except for the tools paragraph, and are
launched together.

## Outcome
Each final board is routed once with `autoroute(engine="freerouting")` under
the Freerouting lock and graded with `route_and_grade.py` (routing was
measured deterministic on this box in SR-1898). Primary: unconnected + DRC errors.
Secondary: Freerouting's own unrouted count, vias, track length, builds used,
tokens, and `check_placement` run by me on every final board (all arms).

## Reading the result
- Use: for each tools agent, the decision log it returns — which tool output
  changed which placement decision, which outputs it ignored or found wrong.
  A tool counts as used when at least 2 of 3 agents name a concrete move it
  caused.
- Outcome: `tools` better than fresh `blind` in all 3 x 3 cross pairs = an
  effect at this size. Overlapping ranges = no detectable effect at n = 3.
  The recorded arms are context for round-to-round drift, not part of the
  test.
- A final placement with DRC errors before routing is a failed run and is not
  routed.

## Known limits
One circuit, one outline, one caller model, n = 3, one route per board. The
`tools` arm reaches the tools through a command-line front for the library
functions, not through the MCP transport.
