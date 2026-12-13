# SR-1883 — pre-registration (written before any arm ran, 2026-10-03)

## Question
Does a placement score the agent can iterate against make an agent's board
placement route better, and which parts of that score does the agent use?

## Fixed conditions
- Circuit: `rp2040_min` (40 parts, QFN-56, the SR-1798 spec), 2 copper layers,
  **outline fixed at 64 × 36 mm**. Chosen because the recorded SR-1810 arm-E
  boards at this size (64–66 × 36) did not route clean (1–6 unconnected), while
  every `afe4ch` arm routes to 0 — `afe4ch` is at ceiling and cannot show a gain.
- The agent's only output is `{ref: [x, y, rotation]}`. `build_board.py` turns it
  into a board through `build_project(schematic=False)` with every part locked
  and a GND pour. No agent writes KiCad files and no agent routes.
- Caller model: the session default (Opus 5.5), no sub-agents.
- At most 12 builds per agent.

## Arms
| arm | n | what the placer may use |
|---|---|---|
| `blind` | 3 | `build_board.py`, `kicad-cli pcb drc`, renders it looks at |
| `oracle` | 3 | the same, plus `placement_report.py` (route-free totals, where the crossings are, what-if moves, and `--probe` = the KRT diagnostic) |
| `tool` | 1 | no agent: `build_project(place_board=True)` on the same outline |

Neither agent arm may run a router (`autoroute`, Freerouting, KRT `route.py`,
`diagnose_routability`); the oracle arm reaches the KRT diagnostic only through
`placement_report.py --probe`.

## Outcome
Each final board is routed once with `autoroute(engine="best")` under the box's
Freerouting lock, then graded by `kicad-cli pcb drc --refill-zones` against the
ORIGINAL project rules (the `.kicad_pro` is restored after routing, SR-1864).

Primary: `unconnected + DRC errors` on the routed board (lower is better).
Secondary: Freerouting's own unrouted count before the cooperative finish, via
count, track length.

## Reading the result
- `oracle` better than `blind` on the primary in all 3×3 cross pairs, or by rank
  sum with no overlap: the oracle helps at this size.
- Overlapping ranges: no detectable effect at n = 3. SR-1720 measured 3–8
  unconnected of pure placement nuisance on frontier boards, so a difference of
  one or two items is not a result.
- A placement that is not legal before routing (courtyard overlap, part off the
  board) is recorded as a failed run, not routed.
- Each oracle agent also reports which report sections changed a decision and
  what it wanted that the report did not have. That is evidence about the tool's
  design, not about the outcome.

## Known limits
One circuit, one board size, one caller model, n = 3, one route per board. The
box was heavily loaded during the run, so wall-clock numbers are not comparable
with earlier rounds.

## Deviation 1 (recorded 2026-10-03, before any agent board had been routed)
The box ran at load 45–80 for the whole session. `engine="best"` on the `tool`
board was still in its second arm after 36 minutes, which put seven boards at
about five hours. The six agent boards are therefore routed with
`engine="freerouting"` (one arm, the production default), interleaved
blind/oracle so load drift is not confounded with the arm. The `tool` board keeps
its `best` route. No outcome had been seen when this was decided.
