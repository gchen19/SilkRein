# Rule layout against direct drawing: look, speed and cost (2026-12-23)

**On the 9-part 555 blinker the rule layout meets the owner's aesthetic requirements, in about 30 % of the time and
60 % of the cost of an agent that writes the `.kicad_sch` itself.** One circuit, two runs per arm.

Rule layout: #366, commit `c220f542` (not merged). Circuit: the README demo's spec, `blinker.spec.json`.

## Look

- The owner saw the rule sheet beside a directly written one, with the names on them, and said that the rule layout
  "also meets aesthetic requirements". This is an acceptance of this sheet, not a blind preference.
- All sheets here: netlist equal to the spec, 0 ERC violations. The search engine on `main` (`7c074277`) also passes both, but leaves
  the LED away from its resistor. `score_schematic` does not see that: it gives `main` 1 soft + 2 cosmetic, the rule sheet 1 + 3.
- Left on the rule sheet: RESET has its own VCC symbol instead of the rail (O2, reported by the build); OUT, DISCH and
  LED_A are unnamed, so the board calls them `Net-(U1-OUT)` and so on.

## Speed and cost, 555, fresh Opus 5.6 agents

| | rule 1 | rule 2 | direct 1 | direct 2 | mean rule | mean direct |
|---|---|---|---|---|---|---|
| Wall time, s | 26.1 | 27.0 | 87.5 | 93.6 | 26.6 | 90.6 |
| Output tokens | 1,519 | 1,545 | 10,102 | 10,576 | 1,532 | 10,339 |
| Cost, USD | 0.474 | 0.470 | 0.803 | 0.734 | 0.472 | 0.769 |
| Cost above start-up, USD | 0.166 | 0.162 | 0.495 | 0.426 | 0.164 | 0.461 |
| Looks at a picture | 2 | 2 | 4 | 2 | | |

- Start-up is the 61,600 tokens of instructions and tool lists that each agent loads before it works ($0.31, the same in both arms).
- The tool itself takes 5.7 to 6.5 s per cold build (5 runs), with a board, and no tokens. Its sheet is byte-identical each time; the
  direct sheets differ from run to run.
- USD is computed from the transcripts at list price: $4 input, $20 output, $5 cache write, $0.20 cache read per million tokens.

## Larger circuits

Direct figures are arm A of #645 stage 1 (Opus 5.5, its branch). **They are agent time and cost; the rule column is tool time alone.**

| circuit | parts | direct | rule layout |
|---|---|---|---|
| USB hub flash | 9 | 4.7 min, $1.09 | 3.5 s, layout only |
| solar charger buck | 14 | 4.7 min, $1.00 | 3.4 s, layout only |
| rp2040_min | 40 | 9.4 min, $1.99 | 30 s build, forced |
| rs485_node | 45 | 11.0 min, $2.34 | 18 s build, forced |
| afe4ch | 42 | 8.6 min, $1.78 | refused by its own check (O3); the search engine drew it, 75 s |
| daq_node | 89 | 16.5 min, $3.86 | layout alone 37 s; full build not finished at the 100 s cap |

- Above 15 parts the default goes to the search engine; "forced" is `sheet_layout="rule"`.
- The owner has not judged the forced sheets. Both match their netlist with 0 ERC errors. By eye rp2040_min is orderly with long wires;
  rs485_node is hard to follow, with many long detours. The acceptance above does not carry over to them.

## Limits

- Two runs per arm on one small, well-known circuit. The 555 is a development fixture of the rule layout, so it favours the rule arm.
- The spec was a file for both arms. Over MCP the agent also writes the spec into the call, which these numbers leave out.
- The rule agents were told not to pose parts. If the sheet were not acceptable, fixing it would cost more turns; that is not measured.
- Shared machine. The large builds ran four at a time while the agents worked.

`data.json` holds every row; `sheets/` the drawings.
