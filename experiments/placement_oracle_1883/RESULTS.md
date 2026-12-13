# SR-1883 — does routability feedback help an agent place a board?

2026-10-03. Pre-registration and its one deviation: `PREREGISTRATION.md`.
Raw rows: `data/`.

## 1. Agent placement vs the placement tool

This was already answered by SR-1798 and SR-1810 (blind three-judge panels, 40–89
parts): a capable agent's placement beat every `place_board` placement, and the
autorouter was the one stage worth delegating to. This round adds a same-outline
number for one circuit.

`rp2040_min`, 40 parts, 2 layers, outline fixed at 64 × 36 mm:

| arm | placer | builds used | Freerouting left open | routed: unconnected | routed: DRC errors | primary (unc + DRC) | vias | ratsnest crossings |
|---|---|---|---|---|---|---|---|---|
| tool | `place_board`, no agent | 1 | 44 | 36 | 12 | **48** | 95 | 445 |
| blind_1 | agent, no scoring | 3 | 11 | 2 | 0 | **2** | 68 | 52 |
| blind_2 | agent, no scoring | 2 | 8 | 4 | 8 | **12** | 60 | 64 |
| blind_3 | agent, no scoring | 2 | 4 | 2 | 6 | **8** | 55 | 70 |
| oracle_1 | agent + report | 7 | 2 | 1 | 13 | **14** | 82 | 60 |
| oracle_2 | agent + report | 7 | 4 | 1 | 4 | **5** | 68 | 50 |
| oracle_3 | agent + report | 8 | 8 | 2 | 1 | **3** | 71 | 59 |

- **Correction (2026-10-03, SR-1898):** the `tool` board was not a legal 64 × 36
  board — 38 header pads lay outside the outline, which KiCad DRC does not flag
  (SR-1899). Read its 48 as "`place_board` cannot make this board at this
  outline", not as a routed score. See `RESULTS_RERUN_1898.md`.
- **Agent vs tool:** every agent placement, with or without the report, routes
  3–24× better than the tool's placement on the same outline (2–14 against 48).
  Consistent with SR-1798 / SR-1810. The tool arm ran on main, so it still carries
  the SR-1804 courtyard bug.
- **Report vs no report:** blind 2 / 8 / 12, report 3 / 5 / 14. The ranges
  overlap completely; by the pre-registered reading there is **no detectable
  effect at n = 3**. The same holds for what Freerouting alone left open
  (blind 4 / 8 / 11, report 2 / 4 / 8) and for vias and track length.
- The report arm cost about 2.5× the builds and about 35 % more tokens per
  agent (178–212 k against 134–154 k).
- No board routed clean at this size. None of the 32 DRC errors on the agent
  boards is a placement-shaped kind; they are via geometry, from two router
  defects. 14 are `drill_out_of_range`, which the SR-1864 investigation traced to
  Freerouting's own vias on the `DiffPair_USB` net class (SR-1895). 18 are
  `annular_width` / `hole_clearance` / `copper_edge_clearance`, the kinds the
  cooperative finish adds (SR-1864; the route result here does not record which
  stage added which, so that split is by kind, not measured per board). Together
  they put more variance into the primary than the arms differ by: oracle_1 is
  the board Freerouting came closest to finishing (2 open) and has the worst
  primary, with 13 such errors. Re-routing the same seven placements after
  SR-1895 and SR-1864 land would be a cleaner read.
- Among the six agent placements, ratsnest crossings (50–70) do not predict the
  outcome: the placement with 52 crossings left Freerouting 11 open, the one
  with 60 left it 2.

Limits: one circuit, one outline, one caller model, n = 3, one route per board,
agent boards routed with `engine="freerouting"` and the tool board with `best`
(deviation 1), box at load 45–80 throughout.

## 2. What the existing scorers say about the recorded boards (no LLM)

Every arm board from SR-1792 rounds 2–3, placement only, against the routed
outcome that round recorded (`data/step1.jsonl`).

`rp2040_min` (the only circuit where outcomes differ between agent arms):

| arm | board mm² | ratsnest crossings | ratsnest mm | routed: unconnected + DRC |
|---|---|---|---|---|
| A (Fable) | 3450 | 54 | 1145 | 0 |
| A (Opus) | 2353 | 62 | 960 | 0 |
| A (Sonnet) | 3696 | 93 | 1096 | 0 |
| E (Fable) | 2376 | 103 | 974 | 3 |
| E (Sonnet) | 3036 | 111 | 1058 | 8 |
| E (Opus) | 2304 | 120 | 949 | 10 |
| C (agent driving `place_board`) | 2816 | 306 | 1278 | 15 |
| E (Haiku) | 6300 | 487 | 5417 | 49 |
| B (one-shot `place_board`) | 13484 | 519 | 5410 | 32 |

- Cross-net ratsnest crossings order these nine boards almost exactly as the
  routed outcome does, and separate the automatic placer (300–500) from every
  capable agent (54–120) by 3–10×. Ratsnest length does not: the three boards
  with the shortest ratsnest are among the ones that failed to route clean.
- This is a between-arm comparison with confounds (the E boards went through
  the cooperative finish that SR-1864 describes; board areas differ). It shows
  the number tracks *gross* placement quality. It does not show it can rank two
  placements by the same agent — section 3 says it cannot.
- `afe4ch` routes clean for every capable arm (crossings 17–37; the one-shot
  board is at 293 and still routes, with 2.7× the track). `daq_node`: agent 156,
  arm E 284, one-shot 1711.

Two defects found on the way:

- **SR-1885** — on a board KiCad 10 has saved, the route-free scorers on main read
  zero nets and return `score 0, ok: true`. 21 of the 28 recorded boards scored
  as perfectly routable. The numbers above come from a parser that reads both
  net formats.
- `build_project(schematic=False)` still runs the schematic's multi-unit
  emission gate, so a board-only build of `afe4ch` is refused for a reason that
  only concerns the sheet (SR-1889).

## 3. What the agents did with the report

Three agents had `placement_report.py`. Their placements and first/final report outputs are in `data/arms/`.
(That is the report as it was at 09dcdeac. Since SR-2081 the file is a front for the shipped tools; the
sections this table found unused or misleading are gone from it.)
They agree section by section:

| report section | used? | what happened |
|---|---|---|
| `legality` (DRC kinds a placement owns) | **yes, all 3** | every first build had 7–12 courtyard overlaps or shorts; all were fixed from this list |
| `router_probe` — a named net failing | **yes, all 3, early** | a failing GPIO/USB/SWD net sent the agent to count tracks through a specific gap; 2–3 real moves each (cap out of a fan, column moved 0.5–1 mm) |
| `router_probe` — after the first fixes | no | failures moved around between runs (5 → 13 → 8 for small local edits); every one read `placement_bound: true`, `blockers: []`. Not actionable, and the label is probably wrong (a routing-order effect) |
| `blocked_escape_rings` | 2 of 3 | drove pad-row clearance moves, by trial: it names the IC, not the pad or the blocker |
| `what_if` rotate an IC | **yes, 2 of 3** | "rotate U2 by 90: −10/−12 crossings" made both agents re-derive the QSPI pin order and turn the flash |
| `what_if` swap capacitors | **misleading, all 3** | the top suggestion on nearly every run swapped the VBUS bulk cap with the 3V3 cap; most others swapped caps across rails |
| `totals` (ratsnest, crossings) | no | moved < 5 % across everything the agents did; went the wrong way for changes they judged improvements |
| `longest_nets`, `parts_on_crossed_nets` | no | restate the netlist (VBUS, +3V3, RUN are long because the headers put them there) |
| `most_crossed_nets` | mostly misleading | one straight ratsnest edge (VBUS to a far header pin) carried half of all crossings and cannot be placed away; it buried the fixable ones |

The three blind agents each used 2–3 of their 12 builds; the report agents used
7–8. Every one of the six, with or without the report, converged on the same
floorplan (MCU rotated 90° at the centre, headers on the long edges in pin
order, USB left, flash lower-left).

What all six asked for and did not have, most-requested first:

1. **The rules and the copper they are placing into**, before the first build:
   netclass widths, clearances, via sizes, and which layers carry the pour (it
   is B.Cu only, so every SMD GND pad needs a via and room for one). Six of six.
2. **Footprint geometry up front** — origin, pad positions, courtyard box per
   part. Six of six spent their first build discovering it.
3. **Channel capacity**: tracks that must pass through a named gap versus tracks
   that fit. All three report agents did this arithmetic by hand, and the one
   gap an agent got wrong was found only indirectly through the probe.
4. **Probe failures with a location**: which pad, boxed in by what (a footprint
   pad or a track the probe laid), and the probe's run-to-run noise floor.
5. **Crossings net of forced layer changes** — drop edges ending on a
   through-hole pin or on a net that must hop anyway, so the remainder is what
   placement can fix.
6. **Which capacitor serves which pin**, and each power pin's distance to its
   capacitor — which would also stop `what_if` proposing cross-rail swaps.
7. **Via room at each SMD GND/power pad** and whether a pad enclosed by a
   fan-out has any way out.

## 4. Recommendation

**Who places.** The agent. On every comparison so far its placement beats the
placement tool, here by 3–24× on the routed outcome at the same outline. The
MCP's part is to carry the placement faithfully (the `constraints.json` locks
did: no agent reported a drifted pose in 29 builds), route it, and verify it.

**Does a routability score help the agent place?** Not measurably, in the form
prototyped here. A capable agent already lands the floorplan without it; scalar
totals do not move under the edits an agent makes, and the probe's per-net
verdicts were unstable and unlocated. What did change decisions was specific and
local: legality, a named net failing at a named pin, a named IC's pin order.

**What the MCP should serve instead** (follow-up SR-1892), cheapest first:

1. `describe_placement_context(spec)` — before the first placement, no board
   needed: per-part origin, pad positions and courtyard box; netclass widths,
   clearances and via sizes; which layers are poured. Asked for by six of six
   agents; costs nothing to compute.
2. `check_placement(board)` — legality only, with refs and coordinates:
   courtyard overlaps, shorts, parts off the outline (the prototype missed a
   courtyard 0.03 mm past the edge). This is the part of the report every agent
   used.
3. Channel report — for each IC side and each gap between obstacles: tracks
   that must pass against tracks that fit at the netclass rules, and via room
   at each SMD power/GND pad. This is the arithmetic the agents did by hand; it
   is route-free and local, which is what made the useful probe hits useful.
4. Router probe with locations — keep it, but return the pad, the blocking
   object and its coordinates, and say when a failure moved between two runs of
   the same board. `placement_bound: true` with `blockers: []` should not be
   emitted at all.
5. A gross-quality gate, not a score to optimise: ratsnest crossings separate
   automatic and weak-model placements from capable ones by 3–10× (section 2),
   so "crossings far above the norm for this part count" is a useful warning on
   a placement nobody has looked at. It is not a ranking signal between two
   reasonable placements.
   Calibrated across four circuits in `RESULTS_CROSSINGS_2081.md` (SR-2081).

Not worth building: scalar totals as an optimisation target, the
longest/most-crossed-net lists, and geometry-only what-if swaps of small parts.
The one what-if that paid — re-orienting an IC against its neighbour's pin
order — belongs in item 3 as a pin-order check.

**Prerequisites.** SR-1885 (the existing scorers return a perfect score on any
board KiCad has saved) has to be fixed before any scoring tool ships, and SR-1864 and
SR-1895 before the next routed comparison.
