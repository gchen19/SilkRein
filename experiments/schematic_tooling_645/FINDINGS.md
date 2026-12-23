# #645: findings before any paid run

Code measured: main `35ce34b5b1b02ad8e644f623073392afd22b2237`. Rule layout read and dry-run at
`387b44e20bf0db362e3df374b8f3c3530675dbf7`. AB = `experiments/authoring_ab_1792`.

## Recommendation

1. **The agent decides what is seen. The tool decides whether it is correct.** The agent's part: absolute position, rotation and mirror of
   every symbol; wire, name or power symbol per net, and per group of pins inside a net; where a name, caption or power symbol sits when the
   default is not good; notes and frames. The tool's part: grid, wire paths, junctions, no-connects, power flags, file format.
2. **One file in, one report out, a few seconds.** The report gives KiCad's netlist against the spec, ERC, every short and unjoined pin with its
   coordinates, every overlap with its coordinates, and a picture with a millimetre ruler. An electrically wrong sheet is refused. An ugly one is reported.
3. **Nothing the agent set is moved in silence.** What the agent left open gets a plain default, and the report names it.
4. **Start from a tool draft where the tool is good.** Up to 15 parts that is the rule layout. The agent then overrides what it wants.
   The old lever search should not run once the agent has given positions.
5. **Weak callers keep the one-shot path.**

`arms/sheet_tool.py` is points 1 to 3 as a working prototype (about 620 lines on top of the product's symbol, routing and netlist code, no product change).
The smallest product interface is that file format plus one tool, `draw_schematic(spec, sheet) -> report`.

How sure: agent layout over the old automatic layout is well supported (27–2, below). That this interface closes the gap to a bare agent is **not known**;
it is what the pre-registered test is for. That layout must be the agent's job at all is **open**: Copper's automatic sheets and the rule layout
both look far better than the engine the note judged. That is my reading of the pictures, not a judged result.

## The note's claims

| claim | verdict | evidence |
|---|---|---|
| Agent layout beat automatic layout in 17 of 18 | **confirmed, but pooled** | AB/RESULTS_R3.md. It counts board cells too, and "agent layout" there is already the agent working through SilkRein. Under the later judging protocol three of those wins become ties (AB/RESULTS_REJUDGE_R1_R3.md) |
| | **better evidence exists** | `experiments/arm_e_1814/RESULTS.md`: pre-registered, schematics only, 29 sheets of 9 to 40 parts: agent 27, automatic 2. The same agent sheets lost to the human originals 8 to 20 |
| Bare agent won all seven schematic cells in round 7 | **confirmed** | AB/RESULTS_R7.md Q1, all 3–0. The bare sheets were made in rounds 2 and 3, not in round 7 |
| 89-part builds took 13–40 minutes, 2–4 tries | **confirmed as the arms reported it** | AB/RESULTS_R7.md Q4. Q5 of the same file says 5–40 min, on a shared machine. One cold build took 24 min here |
| Every SilkRein output in those rounds matched its netlist | **wrong if it includes round 7** | AB/RESULTS_R7.md Q3: Sonnet's daq_node had an open pin and a split net. True of rounds 1 and 2, which the evidence note covers |
| Bare agents spent most of their effort on mechanics | **confirmed as self-reported** | `design/authoring_approach_evidence_2026-09-29.md` §4.2 |
| One-shot was the only path Haiku could finish | **true for a whole project, wrong for a schematic** | AB/RESULTS_R3.md: Haiku 4.5 through SilkRein drew a netlist-exact afe4ch that beat the one-shot 3–0 (a tie when re-judged). It had no usable board |
| The judges' first complaints were overlapping labels and text | **confirmed** | AB/RESULTS_R7.md |
| Copper is "tool lays out the sheet" | **only its default** | it also takes positions, moves, wires and label positions |

### Round 7's friction, tried on main today

Raw answers: `results/decisions_small.json`, `results/decisions_medium.json` (script `decisions.py`).

| friction | today | what happened |
|---|---|---|
| no absolute positions | **half fixed** | `sch_at_mm` / `sch_rotation_deg`: 11 of 11 kept on a one-block sheet. **Refused for any multi-unit part**, so an op-amp sheet cannot be fully posed. afe4ch with every part but the op-amp pinned: all 41 kept in the file, then the build refused because net FB1 came apart. The prototype drew the same positions with an exact netlist |
| | | legacy `at_mm` is accepted and overridden: 0 of 11 kept on the small sheet, 0 of 46 on afe4ch |
| no wire or name choice per net | **still true** | `net_style` changes the kind of name, not whether there is a wire (labels 4 of 4 in all three settings). `connect_pins(mode="label")` on two wired pins is refused. Only `draw` chains give an indirect choice |
| cannot move label text | **still true** | no tool does it; a caption moved by hand is lost at the next build |
| recognisers claim parts first | **fixed on paper** | pins outrank them and the result lists `motifs_withdrawn`. No recogniser fired in our cases, so this was read in the code, not seen |
| power symbols cannot be steered | **half fixed** | `move_symbol` moves one; the next `build_project` puts it back |
| mirror | **no field in the spec** | `mirror_symbol` edits an existing sheet; `draw` has it relative to another part |

## How long one turn takes

Shared 24-thread machine; load is beside each number. `results/latency.json`, `results/prototype_latency.json`.

Seconds / one-minute load. Product at main; one process, default settings, no board placement.

| step | timer_555_pwm, 9 parts | lmr33630, 10 parts | rp2040_min, 40 parts | afe4ch, 42 parts | daq_node, 89 parts |
|---|---|---|---|---|---|
| cold build | 116 s / 16 | 1426 s / 14 | 329 s / 31 | 229 s / 65 | 1447 s / 16 |
| rebuild, same spec (cache) | 1.0 s / 15 | 1.4 s / 20 | 2.1 s / 22 | 1.5 s / 30 | 3.0 s / 18 |
| rebuild, one sch_at_mm changed | 113 s / 14 | 1163 s / 25 | 297 s / 21 | 218 s (refused: net_merged) / 28 | not waited for |
| move_symbol (one part, 5.08 mm) | 3.2 s / 14 | 5.0 s / 23 | 4.1 s / 22 | 3.2 s / 29 | 0.2 s (refused: would short) / 16 |
| render_schematic | 0.7 s / 15 | 0.8 s / 22 | 1.3 s / 22 | 1.2 s / 30 | 1.6 s / 17 |
| score_schematic (eyeball) | 0.1 s / 15 | 0.1 s / 22 | 0.5 s / 22 | 0.3 s / 29 | 0.8 s / 17 |
| kicad-cli erc | 2.7 s / 15 | 3.0 s / 22 | 2.5 s / 22 | 2.1 s / 29 | 2.4 s / 17 |
| kicad-cli netlist | 0.6 s / 14 | 0.7 s / 22 | 0.4 s / 22 | 0.6 s / 29 | 0.5 s / 16 |

Prototype, whole turn (draw, netlist, ERC, overlaps, render), three runs each: small, 11 parts: 4.5, 3.9, 4.5 s; 42 parts: 6.0, 4.9, 5.0 s; 89 parts: 5.0, 13.4, 7.1 s, at load 18 to 29.

So the cache makes a repeat fast but not an edit: changing one position runs the whole search again. Up to 30 parts the build tries many lever
settings, which is why a 10-part sheet can cost more than a 42-part one. ERC, netlist, render and score together take about 5 s.
The seconds the note asks for are already there for everything except the build.

## The other tools

Read from source at these commits. Only Copper was run.

| tool | commit, licence | how it lays out a schematic | the note's row |
|---|---|---|---|
| Copper 1.1.1 | `0c1b033c7b00eb4962af7b4404d2fb2b78671edf`, MIT | netlist in, sheet out, with idioms, scoring and a netlist check; also takes explicit positions | right for its default |
| Konnect | `676efce43c9779f9f9e59a9181cb0746c6452650`, AGPL-3.0 (its page says it is being archived for a closed successor) | the agent gives x, y, rotation, mirror; tools wire pins | right |
| CopperChat | `85ac835b00bcedb5749f26efa8f316c444b24c59`, GPL-3.0 | the agent places; `sch_find_space` finds room; its own router draws; KiCad's netlist is compared before and after each edit | right |
| Backplane | `08f3beb662654e51d6201524c5090b0dc35e5550`, MIT; its rules are in BackplaneWorks/kistack `58081a5bdfb6513918524bbd16a42a7d13b6b1ca` | edits saved by KiCad, `schematic_lint` for overlaps, "loop … at least 3-5 times" | right |
| Kelvin | `b6403f9cc951536a9a60bfd1d45b1212b7f0f8b8`, GPL-3.0-or-later | `crates/plugins/src/build.js`: symbols packed on shelves by kind, a name or power symbol at every pin, no wires between parts | answered: a netlist drawn as labels |
| KiCad AI Assistant | several projects use the name; none identified | – | **not verified** |
| KiGAD, PCBCraft | no public source found | – | **not verified** |

**Copper runs headless here**, from source, with nothing installed and no key. One call per sheet, netlist only: 5 to 36 s. By our own checker the
netlist is exact on all six stage-1 circuits, daq_node included. It fails ERC on all six, 2 to 15 errors: missing no-connect marks and power flags,
and two undriven pins. On daq_node it put the buck converter's output capacitors beside a GPIO header: tidy, but not how an engineer groups them.
Its own benchmark has an RP2040, an op-amp and an RS-485 board, so three of our four older circuits are of a kind it was tuned on.

## Against the owner's drafting rules and the rule layout

- The branch's rules O1–O14 (`experiments/rule_layout/OWNER_RULES.md`) are about what a reader sees and outrank the judges. They fit this design as the
  **check** the agent gets back, and as the draft for small sheets.
- They contradict "let the agent control the layout" where a rule is absolute: an agent may place a sheet the owner would not accept. The tool should
  report a broken rule by number and place, and the owner decides whether any of them refuses.
- The branch already points the same way: `hold()` keeps parts where a person put them and rewires around them. Its own small test had agent-placed sheets ahead of the
  rule layout 5–1, six sheets, a direction only.
- At this commit the rule layout draws sheets up to 15 parts. Larger ones still go to the old search. Its published 32–3 is for an earlier commit.
- A spec that carries an old `at_mm` goes to the old search too. The result says so, the drawing does not. The harness here strips such hints for every arm.

## Not verified

- No arm was run and nothing was judged, so nothing here says how P compares with A, K or R.
- The prototype was tried on three circuits: one drawn by me, two with positions taken from round-3 hand sheets. Those two came out electrically exact and
  with 15 or more text overlaps, because the hand sheets' text positions were not carried over.
- Its overlap report estimates text size; it can miss about a millimetre.
- Prototype sheets are one page, with no buses and no hierarchy.
- The latency numbers come from a machine other work was using.
