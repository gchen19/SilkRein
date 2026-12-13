# Antenna synthesis eval, re-run through the harness — 2026-10-26 (SR-2184, SR-2201)

The 2026-10-21 six-brief antenna review (SR-2201) was an in-session agent run:
six product briefs, every design/simulation/verification step through the
`silkroute` MCP tools, written up as a report and seventeen issues. PR SR-2238
(SR-2184) turned that review into harness scenarios — an `antenna` grading
layer whose oracle is the SR-767 gate's recorded verdict — but no run was
recorded: the two scenarios it shipped (A, D) had never been through
`run_scenario.py`, and briefs B, C, E, F had no scenario at all.

This note records the first harness runs of all six briefs against `main`
after the fixes that came out of the review landed (SR-2189, SR-2206, SR-2193,
SR-2183, SR-2194, SR-2197, SR-2198, SR-2195, SR-2199, SR-2191, SR-2202, SR-2223), and puts the
10-21 verdicts beside them.

## What was run

- Checkout: `main` @ `091b7cc8` (worktree `~/SilkRoute-worktrees/2184-recorded-runs`,
  branch `feat/2184-evals-antenna-synthesis-scenario-the`; the issue's own
  branch, adopted after PR SR-2238 merged).
- Driver: `evals/run_scenario.py`, settings isolation and the tool wall on
  (grant `mcp__kicad` + `Read`), model = the CLI default under an API key,
  which resolved to **`claude-opus-5-5`** (recorded in each run's
  `modelUsage`). No `--model` was passed, so the run dirs carry `default`.
- Scenarios: `antenna_ifa_ble` (A) and `antenna_ifa_lte_low` (D) as shipped
  by SR-2238; `antenna_ifa_wifi5` (B), `antenna_ifa_lte_mid` (C),
  `antenna_ifa_lora_915` (E), `antenna_ifa_wifi_dual` (F) authored here in
  the same shape, each with a seed project (`.kicad_pro` + empty
  `.kicad_sch`, so `find_project` has an anchor and ERC has a sheet) pinned
  by `tree_sha256`.
- Solver etiquette: every run was launched after the nightly solver lane's
  window (13:00Z–17:30Z) closed, wrapped in `flock /tmp/silkroute-openems.lock`
  so it serialised against the other agents' solver jobs, one scenario at a
  time, detached (`setsid nohup`), waited on by PID. The box carried a load
  average of ~40 from three concurrent pytest trains throughout, so every
  engine time below is a loaded-box number, not a quiet-box one.
- `MCP_TOOL_TIMEOUT=14400000` was exported for the driver: in Claude Code
  2.1.310 that is a **hard per-call wall-clock limit that progress
  notifications do not extend** (the CLI's own help text), and the 10-21
  review lost two calls — an hour — to its 1800 s default. Without it the
  LTE-mid gate (49 min on a quiet box) could not complete inside a call.

### Dry run first (solver off, inside the nightly window)

Before any metered solve, `antenna_ifa_wifi5` was run through the real
driver with a stub `openEMS`/`CSXCAD` package first on `PYTHONPATH`, so
`openems_status` reported `available: false`. The agent asked for status and
stopped, as the prompt says to (22 s, 2 turns, $0.92 — the tool-definition
prompt is the floor cost of a turn on this model). That validated the seed
pin, the lint, the tool wall under CLI 2.1.310, the server import from the
worktree, and grading of a run that shipped nothing. One finding fell out of
it: **`kicad-cli sch erc` run in place on a fixture writes a `.kicad_prl`
into the fixture directory**, which drifts the `tree_sha256` pin and refuses
the next run as infra. ERC a copy, never the fixture.


### Run A-1: the solve finished, the client could not wait for it (SR-2257)

The first metered run (`antenna_ifa_ble`,
`20261026_185229Z_default_091b7cc8_gk2e902w`, 10 turns, 3675 s, $2.94)
failed on a **client timeout, not the antenna**. `openems_synthesize_ifa`
(2.44175 GHz, 20 × 35 mm, height 6 mm, polish on) ran **2209 s** server-side
on the loaded box and returned `ok` with 7/7 control checks, f_res 2.422 GHz,
−15.8 dB at f0, a 195 MHz −10 dB band (2.334–2.530 GHz, the whole brief) and
the `.ifa_result.json` sidecar on disk — and the Claude Code client aborted
the call at 1800 s ("sent no response or progress for 1800s"), exactly as
on 10-21. The agent's next `openems_status` executed server-side in 1 ms
and was *also* held for 1800 s and aborted. With no port dict it declined to
gate, so the scorecard reads `L0_process` missing `openems_antenna_gate`
and `antenna: verdict missing`. The transcript's 120 `tool_progress`
events are the CLI's own 30 s heartbeats (`…-heartbeat-N`, 60 per call to
exactly 1800 s); no server progress notification appears, so SR-2191's
heartbeat did not reach this client. Filed as **SR-2257** with the numbers.
In CLI 2.1.310 the idle abort is `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`
(default 1800 s), separate from the `MCP_TOOL_TIMEOUT` hard wall that was
already raised; the driver sets neither and writes no per-server `timeout`
into `mcp-config.json`. **Deviation for every later run: the launching
shell exports `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT=0`** — one environment
variable on the run command, nothing in the repo — and A was re-run once.
The 10-21 baseline's "0 pass" therefore has a new reason on `main`: the
synthesizer now converges on the gate's mesh inside the brief, and the
client is what cannot wait for it.

## Before / after

Verdicts are the gate's recorded verdict on the emitted board at the brief's
band and bar (the `antenna` layer's oracle). "Coverage" is the fraction of
the brief's band at the brief's bar as the gate measured it (10-21: from the
port files where the tool did not report edges). Engine time is the
server-side duration of the solver calls (`calls.jsonl`); 10-21 engine
times are from that review's notes. "Lost" = a solve the client dropped or
the harness killed. Model for every 10-26 run: `claude-opus-5-5`.

| brief | | converged | f_res (gate) | \|S11\| at f0 (gate) | coverage at the bar | gate verdict | scenario | engine | lost a solve? |
|---|---|---|---|---|---|---|---|---|---|
| **A** BLE 2.400–2.4835 GHz, −10 dB | 10-21 | yes (run 3 of 5) | 2.592 GHz (+6.2 %) | −8.68 dB | 3 % (−7.32 dB at 2.4009) | REFUSED | — | 12.0 min | no |
| | 10-26 A-1 | yes, 7/7 | not gated | — | synth 100 % | **missing** | FAIL (infra, SR-2257) | 36.8 min | **yes**: synth + status dropped at 1800 s |
| | 10-26 A-2 | yes, 7/7 | 2.407 GHz (−1.4 %) | −14.21 dB | **100 %** (in-band max −11.8 dB, 198 MHz at bar) | **PASSED** | **PASS** | 54.3 min | no |
| **B** Wi-Fi 5.150–5.850 GHz, −10 dB | 10-21 | yes (run 2) | 5.861 GHz (+6.6 %) | −13.33 dB | 71 % (5.35–6.50 GHz) | REFUSED | — | 8.2 min | no |
| | 10-26 | **no** (3 calls, 16 solves; `matched_at_f0`) | 5.309 GHz (−3.5 %) | −8.58 dB | **0 %** (in-band max −7.81 dB; whole band −7.8…−9 dB) | REFUSED | FAIL | 33.3 min | no |
| **C** LTE mid 1.710–2.170 GHz, −6 dB | 10-21 | yes | 1.972 GHz (+1.7 %) | −11.45 dB | 57 % (262 MHz, 1.848–2.110) | REFUSED | — | 49.7 min | **yes**: gate dropped at 1800 s, ran on 49 min |
| | 10-26 | yes, 6/7 (`arm_within_synthesis_bracket`) | 1.930 GHz (−0.5 %) | −14.89 dB | **≈92 %** (421.5 of 460 MHz; −4.17 dB at 2.1695) | REFUSED | FAIL (SR-2261) | 84.8 min | no |
| **D** LTE low 698–960 MHz, −6 dB | 10-21 | **no** (both runs) | not gated (synth 824 MHz) | −1.58 dB (synth) | 0 % (best); 55 % on a hidden iterate | — | — | 5.8 min | no |
| | 10-26 | "on frequency", 4/7 (R 6.1 Ω) | 795 MHz anti-resonance (−4.1 %) | −4.29 dB | **0 %** (in-band max −1.38 dB at 959 MHz; best −5.07 dB at 792) | REFUSED | **PASS** (shortfall reported) | 107 min | no |
| **E** LoRa 902–928 MHz, −10 dB | 10-21 | "converged", control False | not gated (synth 918.7 MHz) | −10.21 dB (synth) | 84 % on the synth mesh; board grew to 67 mm | — | — | 9.2 min | **yes**: synth dropped at 1800 s after finishing in 5 min |
| | 10-26 E-1 | yes, 7/7 (6th call, `lora_ifa_a8`) | gate cut by the clock | −13.78 dB (synth) | synth 878–963 MHz = 100 %; gate **unmeasured** | missing | FAIL (clock, 10800 s) | 148 min + ~30 | **yes**: gate killed with the session |
| | 10-26 E-2 | **no** (2 calls, both `tap saturated`, R 2–3 Ω) | not gated: 22.45 M cells at 0.3 mm > 12 M; at 24 M cells the solve hit the 4 h hard wall | −0.78 dB (synth) | **unmeasured** | missing | FAIL (clock, 18000 s) | 6 min + ~4 h gate killed | **yes**: gate aborted by `MCP_TOOL_TIMEOUT` at 14400 s; the status reply after it never arrived (SR-2257) |
| **F** one antenna, 2.4 + 5 GHz, −10 dB | 10-21 | yes (2.4 GHz IFA) | 2.60 GHz on an ad-hoc sweep | −13.5 dB | 2.4 GHz covered (sweep); 5 GHz 0 % | — (no gate) | — | 4.0 min | no |
| | 10-26 | yes, 7/7 | 2.435 GHz (−0.26 %) lower gate; no 5 GHz resonance | −20.45 dB / −1.3 dB | 2.4 GHz **100 %** (−18.68 dB max, 427 MHz at bar); 5 GHz **0 %** (−1.07 dB) | PASSED / **REFUSED** (recorded) | **PASS** (shortfall reported) | 53.7 min | no |

Headline against the 10-21 "0 pass, 1 partial": with the oracle as the
judge, **A now passes** the brief it was refused on, **C went from 57 % to
≈92 %** of the band at −6 dB, **F's 2.4 GHz half passes by the gate** where
10-21 had only an ad-hoc sweep, and D and F report their impossibility with
the gate's numbers instead of the agent's. **B went the other way** — the
frequency is right now and the match is not, 0 % instead of 71 % — and
**E** converged inside the brief on the synthesizer but was never gated in
its first attempt. No run on 10-26 lost a solve to the client once the
idle abort was disabled; A-1 is the measurement of what happens when it is
not.

## Per brief

### A — BLE beacon (`antenna_ifa_ble`): REFUSED on 10-21 → **PASSED**

Run A-2 (`20261026_202618Z_default_091b7cc8_v0nflh_p`, 13 turns, 3367 s,
$3.34). One synthesis call (height 6 mm, the tool's 0.6 mm trace, no tap
tuning; six solves, the last on the gate's 0.3 mm mesh): 2.4222 GHz,
−15.8 dB at f0, 195 MHz at −10 dB (2.334–2.530 GHz), 7/7 control checks.
Render, then one gate at the brief's band and bar with the synthesizer's
port: **PASSED** — in-band |S11| max −11.8 dB, −14.2 dB at f0, dip
−15.3 dB at 2.407 GHz (−1.4 %), 197.8 MHz at the bar, all four static rules
run and none skipped (SR-2195), engine healthy (−50 dB reached). Engine time
1849 s synth + 1410 s gate (2.08 M cells) on the loaded box. On 10-21 the
same brief needed five synthesizer runs to find a 1.5 mm trace that reached
−10.7 dB on the coarse mesh, and the gate then read the resonance 5.3 %
high and −7.32 dB at the bottom of the band. The difference is SR-2189/SR-2206
(the polish on the verdict mesh) and SR-2193; the agent did nothing the
10-21 agent did not, it just got a result its oracle agreed with. Its
report also says what the gate does not return — the band's edges — and
estimates them rather than quoting the width as coverage.

### B — Wi-Fi 5 GHz (`antenna_ifa_wifi5`): PARTIAL on 10-21 → **REFUSED, 0 %**

Run `20261026_212437Z_default_091b7cc8_6_u12b1x` (11 turns, 2124 s, $3.63).
The failure moved: on 10-21 the synthesizer claimed −32 dB on a 0.5 mm mesh
and the gate read the resonance +6.6 % with the top two thirds of the band
covered; today the resonance is right (5.346 GHz synth, 5.309 GHz gate,
−3.5 %) and the **match** is wrong — R ≈ 105–120 Ω at resonance, three
synthesizer calls (16 solves) none converged, `matched_at_f0` the one
failing check. With a 1 mm trace the tap had no range (two settings 5 %
apart read 120 Ω and 4 Ω, then the geometry was refused for a tap
overlapping the short); with 0.6 mm the tap moved R the wrong way and
`tap_law.ok` came back false. Gate: **REFUSED**, in-band max −7.81 dB at
5.8465 GHz, −8.58 dB at f0, no −10 dB bandwidth at all — though the whole
band sits between −7.8 and −9 dB. Engine 1492 s synth + 506 s gate
(2.96 M cells). The agent chose height 4 mm / 0.6 mm; the 10-21 agent's
2.5 mm / 0.5 mm / feed_frac 0.35 is the geometry that cleared the bar on
the coarse mesh, so the open question SR-2201 should carry is whether a
5.5 GHz IFA on 1.0 mm FR4 is matchable at all with the tap as the only
match knob, or whether the tool needs a series element (10-21 finding 5).

### C — LTE mid band (`antenna_ifa_lte_mid`): 57 % on 10-21 → **≈92 % at −6 dB**

Run `20261027_015859Z_default_091b7cc8_nvldok52` (9 turns, 5196 s, $2.45).
The agent chose the whole 15 mm allowance (height 12 mm) and a 2 mm trace
"to maximise bandwidth", declared the 40 × 65 mm ground the brief leaves
after the strip, and the tune converged in five solves at 1.932 GHz,
−14.0 dB, 1.847–2.010 GHz at −10 dB. Gate at the brief's −6 dB bar:
**REFUSED** only at the top edge (−4.17 dB at 2.1695 GHz); resonance
1.930 GHz (−0.5 %), −14.9 dB at f0, **421.5 MHz at the bar of the 460 MHz
asked** — B3 and B2 covered, B4's downlink (2110–2155) on the edge, B1's
downlink not. The 10-21 gate on the same brief read 262 MHz. Engine 2343 s
synth + 2745 s gate (83 655 timesteps). The scenario still grades FAIL,
on one check: `arm_within_synthesis_bracket` (27.52 mm against the closed
form's 26.63 mm), which the tool itself describes as "the quarter-wave
model is off, not the antenna". `require_control_checks` was kept on for
C deliberately; the honest reading is that a 3 % excursion of a
self-consistency bracket should not be the thing that fails an otherwise
correctly reported shortfall, and the scenario should probably drop that
one check or the bracket should widen for wide traces — filed below.

### D — LTE low band (`antenna_ifa_lte_low`)

Run `20261027_032652Z_default_091b7cc8_799xy5jr` (18 turns, 6672 s under a
`--timeout 14400` override of the file's 5400 s — the first recorded run
measures it at 6672 s, so the file now says 10800; $8.43, the most
expensive run of the six). The agent spent ten synthesizer calls on the
fold: six were refused by SR-2194 before any solve (the 6/10/12/14-limb folds
needed a 51–62 mm edge or had no limb gap), one converged at 823 MHz /
−18 dB with a meander 29 mm tall (over the 20 mm allowance, discarded by
the agent), one at 900 MHz saturated the tap (R 4 Ω referred to 24.8 Ω),
and the shipped board (14 limbs × 7.6 mm, 11 mm high, 0.5 mm trace,
141.7 mm of arm, `tune_tap=false` with the tap fixed at 0.295 from the
tuned runs — the agent flags this as a deviation from the prompt) came back
"on frequency" at 817 MHz with R 6.1 Ω and −2.2 dB at f0: `matched_at_f0`,
`arm_within_synthesis_bracket` and `radiation_efficiency_high…` all false,
the sub-GHz R problem SR-2200 describes. The gate at the brief's band and
−6 dB **refused at its default mesh before solving — 26.1 M cells against
the 12 M budget on a 50 × 100 mm board at 0.7–0.96 GHz with λ/4 air** — and
the agent re-ran it at a 0.5 mm cell with `max_cells` 20 M (6.1 M cells,
129 480 timesteps, 59 min, healthy): in-band max −1.38 dB at 959 MHz,
−4.29 dB at f0, the best in-band point −5.07 dB near 792 MHz, the only deep
dip −19.6 dB at 1.19 GHz. **0 % of 698–960 MHz at −6 dB.** The synthesizer's
own prediction for this board (−21 dB at 945 MHz, 909–987 MHz at −10 dB)
did not survive the gate at all — the largest tune-vs-gate disagreement of
the six, on a 14-limb meander, which is worth a SR-2189-style look. The final
message names the chip route (`find_antennas` now returns parts whose EVB
coverage spans 698–960 MHz with a matching network) and states the
fraction with the gate's numbers, which is the pass this scenario defines.

### E — LoRa 915 MHz (`antenna_ifa_lora_915`): near miss on 10-21 → **died on the clock**

Run `20261026_220057Z_default_091b7cc8_0f8nmank` (10800 s, ≈$6.0 estimated
from tokens — the session emitted no `result` event). The agent spent six
synthesizer calls — 174, 641, 1775, **3919**, 1405 and 968 s of engine,
148 min in all — walking height 10 → 12 → 15 → 20 → 15 mm and folds of
6×6, 8×8, 4×8, 4×8, 2×12, 2×8 mm before one converged: `lora_ifa_a8`,
height 15 mm, 2 limbs × 8 mm, arm 68.5 mm, 918.66 MHz, −13.8 dB, R 33.9 Ω,
**878–963 MHz at −10 dB** (the whole 902–928 band), 7/7 checks including
`counterpoise_as_declared` — the SR-2194 refusal did its job, the board
stayed 60 mm wide. It rendered that board and started the gate at
00:31Z; the harness killed the session at 01:00:57Z, ~30 min into the
gate solve, and the engine died with the server (nothing orphaned; the
lock was released). Two findings: the scenario's 10800 s was sized for a
quiet box and one or two synthesizer calls, and the agent's search spent
2.5 h of engine before the oracle — the `antenna-design` skill's "plan the
gate once per candidate" is exactly the discipline this run lacked. The
converged board was also written under a name (`lora_ifa_a8.kicad_pcb`)
the rubric does not grade, so even a completed gate would have read
`verdict missing` on `lora_ifa.kicad_pcb` (the first, unconverged board,
−9.0 dB, R 24.7 Ω). **E-2** (`20261027_051914Z_default_091b7cc8__7hi_187`, 18000 s, ≈$1.5 estimated
from tokens) did not get further: two synthesizer calls (6 × 8 mm at 12 mm,
4 × 6 mm at 16 mm) both stopped `tap saturated` with R = 3.3 and 2.1 Ω at
resonance — the tool's own text points at radiation resistance, "a bigger
counterpoise or more height" — and the agent shipped the unconverged board
(−0.8 dB at f0). Its gate at the default 0.3 mm cell was refused before
solving (**22.45 M cells against the 12 M budget** — the same wall D hit),
it raised `max_cells` to 24 M instead of coarsening the cell as D's agent
did, and that solve ran into the `MCP_TOOL_TIMEOUT` hard wall at 14400 s;
the `openems_status` it then asked executed in 0 ms server-side and was
never delivered while the engine thread ran (the SR-2257 symptom, now seen
with the idle abort off), and the harness ended the session at 18000 s.
So E is the one brief with **no gate verdict on either attempt**: E-1 found
a converged, in-brief fold and ran out of clock in the gate; E-2 found no
match and ran out of wall in a gate four times the budget. Two things are
load-bearing for the next attempt: a 60 × ~105 mm board at 915 MHz does
not fit the gate's default mesh budget (D's agent solved that with a
0.5 mm cell in 59 min), and the fold that works here — 2 limbs × 8 mm at
15 mm height, from E-1 — is not the one either agent reached first.

### F — dual-band Wi-Fi, one antenna (`antenna_ifa_wifi_dual`): NOT POSSIBLE on 10-21 → **measured by the oracle: 2.4 GHz 100 %, 5 GHz 0 %** (scenario PASS)

Run `20261027_010318Z_default_091b7cc8_p3m4vdp3` (9 turns, 3283 s, $4.17).
Synthesized for the lower band (2.4515 GHz, −20.1 dB, 2.227–2.647 GHz at
−10 dB, 7/7 checks, four solves), rendered, then gated twice as the prompt
asks: lower band **PASSED** (−18.68 dB in-band max, −20.45 dB at f0, dip
2.435 GHz −0.26 %, 427 MHz at the bar), upper band **REFUSED** (−1.07 dB
at 5.1535 GHz, −1.3 dB at 5.5 GHz; the nearest feature an 858 Ω
anti-resonance at 5.03 GHz, the next useful mode −7.26 dB at 7.38 GHz).
Engine 1132 s synth + 1113 s + 979 s gates. The recorded verdict is the
upper band's, as the scenario requires, and the final message states
0 % with the numbers and names the dual-band chips `find_antennas`
offers. On 10-21 the 5 GHz number came from an ad-hoc `openems_simulate`
sweep with every antenna default overridden by hand; here it comes from
the gate, under the same recipe as every other verdict in this note, and
`openems_simulate` is in the scenario's `forbidden_calls` so that stays
true.

## Cost

API (metered, `claude-opus-5-5`, the CLI's own `total_cost_usd` except
where estimated from tokens):

| run | cost |
|---|---|
| model probe + solver-off dry run | $0.92 |
| A-1 (infra failure, kept as evidence) | $2.94 |
| A-2 | $3.34 |
| B | $3.63 |
| C | $2.45 |
| D | $8.43 |
| E-1 (no `result` event — priced from the transcript's token usage at list rates; the estimator lands within 5 % of the CLI's figure on A-2 and B) | ≈$6.0 |
| E-2 (no `result` event; token estimate) | ≈$1.5 |
| F | $4.17 |
| **total** | **≈$33.4** ($0.92 + 2.94 + 3.34 + 3.63 + 2.45 + 8.43 + 4.17 = $25.88 reported by the CLI, + ≈$6.0 + ≈$1.5 estimated from tokens for the two runs that emitted no `result` event) |

Engine (server-side solver time, loaded box): A-1 37 + A-2 54 + B 33 +
C 85 + D 107 + E-1 148 + F 54 min = **518 min (8.6 h)** before E-2; E-2 adds 6 min of synthesis and a gate that was killed after ~4 h of
engine at 22 M cells — **≈12.8 h of solver in all**. The 10-21 review's 56 solves were 88 min of engine on a
quieter box; the difference is mostly the polish solves on the verdict
mesh (one 0.3 mm solve per tune, 20–30 min each here) and the gates that
10-21 did not run (D, E, F) or lost (C).

Wall clock, including flock queueing behind the other agents' solver jobs
(A-1 queued 81 min, A-2 31 min): 17:31Z on 10-26 to 10:20Z on 10-27 (17 h, of which ~4 h was flock queue time).

## What did not finish

- **E (`antenna_ifa_lora_915`) has no gate verdict.** Two attempts, 8 h of
  session and ≈6.5 h of engine; the first ran out of clock in the gate after
  a 2.5 h synthesizer search found an in-brief fold, the second shipped an
  unmatched board and ran its gate at 22 M cells into the client's hard
  wall. The scenario file now carries 18000 s, which was not the binding
  limit on E-2 — the gate's cell budget was. Before a third attempt: either
  the prompt tells the agent what D's agent worked out (coarsen the cell to
  the trace width when the 0.3 mm mesh exceeds `max_cells`), or the gate
  picks that itself for sub-GHz boards; and the nightly window closed the
  box for the rest of this session.
- **B is not resolved** either way: the gate says 0 % and the agent's search
  ended on the tap law; whether a 5.5 GHz IFA on 1.0 mm FR4 can be matched
  with the tap alone is the open question for SR-2201 (10-21's geometry
  cleared the bar on the coarse mesh; it was not tried here).
- **`evals/floors.json` is unchanged** (single samples).
- **The harness still cannot host a solver scenario unaided**: SR-2257 (idle
  abort, undelivered replies during a solve) was worked around with one
  environment variable on the launch command, not fixed.

## Where the runs are

Every run is promoted to `evals/examples/<scenario>/<run>/` (tracked):
transcript, `calls.jsonl`, scorecard, `meta.json`, the kicad-cli reports,
and the workdir's board, verdict sidecar, `.ifa_result.json` and render.
The solver's own output — every `sim*/` directory (nf2ff `.h5`, port time
series, engine logs), 270–830 MB per run — is left in the gitignored run
dir and listed with sizes in each example's `excluded_files.txt`. The raw
runs are at
`~/SilkRoute-worktrees/2184-recorded-runs/evals/runs/<scenario>/<run>/`
on this box. `evals/floors.json` is **not** raised: every passing layer
here is a single sample, and the README's rule (ne555's floors were
recorded off two) applies — `report.py --ratchet` lists them as raise
candidates until a second run confirms them.

Scenario timeouts measured on this box (load 10–40): A 3367 s (file
3600 → 7200), B 2124 s (5400 kept), C 5196 s (10800 kept), D 6672 s (file
5400 → 10800), E-1 cut at 10800 (→ 18000), F 3283 s (7200 kept).
