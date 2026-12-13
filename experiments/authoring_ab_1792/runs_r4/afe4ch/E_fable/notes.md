# Arm E — "agent layout, MCP mechanics" — afe4ch (42 parts, 27 nets, 2-layer)

Model: claude-fable-5-1. Checkout: `~/SilkRoute`.
Work dir / deliverables: this directory (`runs_r4/afe4ch/E_fable`).

## Final numbers

Final, routed board (`finish.py`, 18:05):
- ERC (`kicad-cli sch erc --severity-all`, `erc.json`): **0 violations** (no errors, no warnings).
- DRC (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`, `drc.json`): **0 errors**,
  23 warnings (22 `silk_overlap`, 1 `silk_edge_clearance` — silkscreen cosmetics only);
  **unconnected items: 0**; **schematic parity items: 0**.
- Autoroute (`route_serial.py … best` → Freerouting): ok, drc_clean, unconnected_after 0, 27.8 s.
  (Pre-route DRC for reference, `scratch/drc_unrouted.json`: 0 errors, 45 silk warnings, 88
  unconnected, 0 parity.)
- `build_project` schematic report: lethal wire_on_pin 0, **visual_short 1** (one inter-net wire
  crossing: the ch4 GND bus × FB4 loop, see below), wire_on_body 1 (the same crossing); netlist
  partition exact (merged [], split []).
- `draw`: 38 entries, 38 posed, 0 declined, 0 drifted, 0 anomalies. Board placer: 42/42 locked
  anchors honoured, score (0,0,0,0) (constraint/courtyard/off-board/keepout), HPWL 154.2 mm,
  outline fit ok.
- Renders looked at: `sch.png`, `sch_hi.png` (final schematic), `pcb.png` (routed composite),
  `pcb_F_Cu.png` / `pcb_B_Cu.png` (per copper layer), `scratch/*/sch*.png`, `scratch/*/q_*.png`
  (iterations), `scratch/v5/pcb.png` (first clean placement).

## Files

- `afe4ch.spec.json` — the spec copy: parts/nets/values/pin→net untouched (U1 left as the single
  multi-unit entry; `build_project` expands it to the per-unit form itself). Added: `board`
  (`size_mm [60, 42]`, `origin_mm [0, 0]`, jlcpcb_2layer) and the 38-entry `draw` list.
- `make_spec.py` — generates the `draw` list (the schematic layout, as code, so it could be iterated).
- `afe4ch.constraints.json` / `make_constraints.py` — the board layout: all 42 footprints pinned
  (`lock: true`, x/y/rotation).
- `build.py` — the build call (`build_project(..., place_board=True, generate_pours=True,
  pour_thermal=False, auto_split=False, preserve_edits=False,
  sch_gd_levers={"label_outward_justify": True})`) + renders.
- `afe4ch.kicad_pro/.kicad_sch/.kicad_pcb` — final project, routed (`afe4ch_unrouted.kicad_pcb` is the
  pre-route board; `afe4ch.kicad_pcb.route.json` is the autoroute result).
- `erc.json`, `drc.json` (`kicad-cli pcb drc --schematic-parity --refill-zones`).
- Renders I looked at: `sch.png` / `sch_hi.png` (final schematic), `pcb.png` + `pcb_*.png` (final
  board, composite + per copper layer), `scratch/v*/…` (the iterations: baseline, v1..v8 and the
  parallel variants va..vj).
- `result.json` — the final `build_project` return (draw entry decisions, placement report).
- `run_meta.json`.

## How the layout was expressed

### Schematic (single sheet, A4 landscape, `auto_split=False`)

Everything is positioned by `draw` entries; the generic placer only supplies the pre-pose seed
positions that the chains then overwrite.

Skeleton (`place` entries, leader-first tree): `J1` ← sheet left; `U1#u1` right of J1 (gap 45.72,
`align pin:J1.1=U1.3`, `override`); `U1#u2..u4` stacked below each other (ink gap 27.94 ⇒ 38.1 mm
row pitch, `override` — the `opamp_noninverting` recognizer owns the units otherwise and declines
the place); one BAT54S above each unit, `mirror y` and `align pin:U1.<+in>=D.1` so its COM pin is
exactly above the chain node; `U2` right of `U1#u2` with `align pin:U1.7=U2.5` so channel 2's
output row is AIN1's row; `C10` above U2 on the AIN0 column; `U3` above U2; `D1` (rot 90) right of
U3 with `R17` above it (`align pin:D1.2=R17.2`); `J2` right of D1; `U1#u5` (the supply unit) right
of J2 with `C9` beside it.

Per channel, three chains (same shape ×4, parametrised in `make_spec.py`):

- `+in` anchor: `gap 7.62` → `branch[[series R_in gap 2.54, label], [shunt_down C_f], [to D.3
  corner vh]]` — the node carries the filter cap down, the clamp COM straight up (the align above is
  what makes that a straight vertical), and the series input resistor onward to an `AINn_RAW` label.
- `out` anchor: `gap 2.54` → `branch[[series R_out gap 5.08, shunt_down C_aa, to U2.AINx corner vh
  (jog 5.08 / none / 5.08 / 7.62)], [shunt_down R_fb drop 13.97]]` — the anti-alias RC and a wired
  run into the ADC pin (inner channels' vertical legs further left than the outer ones so the four
  runs merge into a bus without crossing), and the feedback resistor hanging into the loop.
- `-in` anchor: `gap 1.27` → `branch[[shunt_down R_g], [to R_fb.2 corner vh jog -2.54]]` — the
  gain resistor to GND and the feedback loop drawn under the amplifier between C_f and R_g.

Other chains: `U2.2/10/9` → `gap 2.54/15.24/25.4`, `shunt_up` pull-up, `label` (staggered so each
pull-up clears the line above it and the label text of the line above); `U3.3`/`U3.2` → `gap 5.08`,
`shunt_down` C11/C12; `J1.1..4` → `gap 2.54/7.62/12.7/17.78`, `label` (a staircase, because four
2.54 mm-pitch global labels straight off the header pins get rotated/stacked by the label pass).
`captions: true` on every chain. `+5V`/`+3V3`/`GND` are left to the power pass (glyph per pin).

### Board (60 × 42 mm, `place_board=True`, every ref `lock: true`)

U1 (SOIC-14) at rot 270 so its long axis is horizontal: top row = pins 7..1 (channels B, A), bottom
row = pins 8..14 (channels C, D). Each channel is a tile mirrored about U1's axes: R_fb vertical
directly above/below the OUT pin, R_g horizontal beside it, R_out + C_aa outward along the pin row,
C_f vertical on the IN+ column, the BAT54S beside C_f with COM facing it. The four input series
resistors sit on their J1 pin rows next to the header (left edge, pin 1 at top). U2 (TSSOP-10) at
rot 270 so AIN0/AIN1 face the top channels and AIN2/AIN3 the bottom ones, I2C/ALERT toward J2
(right edge, rot 180 so SDA/SCL/ALERT reach their pins without crossing and +5V is at the bottom
next to the LDO). Pull-ups in a column between U2 and J2, each on its signal row. LDO (rot 180, VI
toward J2.1, tab toward the board), C11 by VI, C12 by the tab, LED + R17 on the bottom edge, C9 on
U1's V+ column, C10 under U2's VDD. Pours: GND (`generate_pours=True`, `pour_thermal=False`).

## Where the tools did NOT do what the layout said

1. **`place` of the op-amp units needs `override`** — the first build silently declined all four
   `U1#u<k>` placements ("recognizer opamp_noninverting already draws U1#u1") and every other
   placement/chain then landed relative to wherever the recognizer put the units (a mess). Fixed
   by `override: true`; the recognizer's AIN/AMP/FB poses are retracted per net and my chains
   claim them.
2. **Channel 4 GND bus (1 inter-net crossing, the only lethal left).** On the fourth (last) row
   only, the power pass wires C7's and R15's GND pads together into one bus with one glyph on the
   left (`routing | GND | 1bend | 11.4mm, OVERLAPS`) instead of a glyph per pin as on rows 1-3;
   that bus crosses the FB4 loop leg I drew. Identical geometry on rows 1-3 gets two glyphs.
   Tried and did not help: R_g gap 0/1.27/2.54, jog −2.54/−3.81, R_fb drop 12.7/13.97, C7
   drop 6.35, chain order (ch4's FB chain first), row pitch 35.56/38.1, levers
   `joint_power_annotation`, `power_avoid_wires`. The diag shows `decoupler_decollide C7
   held_on_foreign` ("placed ON U1 body" — the SOLVE-frame position, pre-pose) which is the only
   row-specific difference I could find; I could not express "glyph per pin here" in the grammar.
3. **Un-posed parts are obstacles at their SEED positions.** Chain order matters in a non-obvious
   way: with a different entry order (`CH_REV`, `OUT_GAP=3.81` variants) chains declined with
   "posed body C4 covers foreign pin tip R12.2" / "runs through the body of C2" — parts of a
   channel that had not been posed yet were sitting (from the generic solve) where another
   channel's chain wanted to draw. The shipped order (ch1→ch4, input/output/feedback) has 0
   declines, but that was found by trial, not by reading the grammar.
4. **Connector labels.** Per-pin labels on a 2.54 mm-pitch header are rotated/stacked by the label
   pass (J1 rot 0: AIN3/AIN4 vertical; J1 rot 90: a label drawn up through the body). The
   `label_outward_justify` lever (not on by default above the 30-part size gate) was needed to
   stop J1/J2 labels growing INTO the connector bodies; the J1 staircase chains were the workaround
   for the stacking. J2 still shows a mix of one global + plain labels (that is the "one global
   label per net" parity mechanism, not something the grammar controls).
5. **Net-name labels.** `single_sheet_global_labels="one"` adds one global label per bare-wire net
   for PCB parity (AIN1_F, AMP1, FB1, ADC1 …); they are placed by the serializer (vertical, on a
   pin tip) and cannot be positioned from the spec. They add clutter (e.g. `ADC3` lands on the ADC
   bus near U2, `AINn_F` squeezed between R_in and the COM wire).
6. **Power-pass choices I could not make:** the `+3V3` rail between U1E's V+ and C9 is drawn as a
   wire + one glyph (rail_group), the BAT54S anode GND is drawn with a short wire then a glyph; the
   `LED_PWR` parity label position; where the PWR_FLAGs go.
7. **Board placer score vs my coordinates.** The placer's scorer wants ≥0.5 mm between courtyards
   (its 0.25 mm clearance on each part), so my first, tighter layout reported 27
   `locked_overlap` constraint violations although nothing overlapped physically; re-spaced to a
   clean (0,0,0,0) score. Locked coordinates were honoured exactly (0 drift) once the outline was
   explicit.
8. Nothing was moved by the tools after posing: `draw.drift = {}` for all 38 entries, 42/42
   locked anchors honoured.

## Routing

The route was launched through the serialized wrapper
(`harness/route_serial.py afe4ch_unrouted.kicad_pcb afe4ch.kicad_pcb best`) at 17:20 with
`FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java` set inline on the launch command.
That is a mistake with THIS wrapper: `foreign_fr()` = every `pgrep -af java` line containing
"freerouting" except the wrapper's own pid — the launch shell's command line contains both
strings, so every wrapper in the box-wide queue (three other arms' wrappers were queued on the
flock ahead of mine: pids 1888741 daq_node, 1900997 / 1908381 rp2040_min) sees my launch shell as
a foreign Freerouting user and waits; mine waits on the flock behind them: a deadlock until my
launch shell (pid 1914236) / wrapper (pid 1914237) are gone. My attempt to kill my own two
processes and relaunch via `route.sh` (which exports the JDK path inside the script so no command
line carries it) was denied by the sandbox policy, and so was inspecting them.
`route.sh` is left here as the exact relaunch; `finish.py` then runs DRC (parity + refill),
renders the routed board (composite + per copper layer) and writes the numbers into this file.

**Status at 17:45: the autoroute had not started — `afe4ch.kicad_pcb` is still the
UNROUTED board (identical to `afe4ch_unrouted.kicad_pcb`), `route.log` is empty, no
`afe4ch.kicad_pcb.route.json`.** To finish: kill pids 1914237 and 1914236, run `./route.sh`
(it blocks on the queue, then routes), then
`PYTHONPATH=~/SilkRoute/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python finish.py`
(DRC with parity + refill into `drc.json`, routed renders, numbers into this file, run_meta end_time).

**Resolution:** the coordinator removed the two stuck processes; `./route.sh` was relaunched at ~17:50 and routed
the board in 27.8 s (Freerouting, drc_clean, 0 unconnected); `finish.py` then produced `drc.json` (0 errors, 23 silk
warnings, 0 unconnected, 0 parity items) and the routed renders `pcb.png` / `pcb_F_Cu.png` / `pcb_B_Cu.png`.

## Time spent

Start 16:30 (run_meta). Rough split of the agent work:
- ~25 min reading the grammar, `build_project` docstring, constraints loader, symbol pin geometry
  and footprint pad geometry (needed to decide orientations/alignments by numbers, not by eye);
- ~15 min baseline build + planning the schematic rows / the board tiles on paper;
- ~45 min schematic iteration: 8 builds (v1..v8) + 10 parallel single-change variants (va..vj),
  10-20 s each; most of it spent on the ch4 GND-bus defect (not fixed) and the connector labels;
- ~15 min board: constraints file, two placement builds (first one had 27 scorer overlaps);
- the rest: final build, ERC, DRC, renders, notes. Routing: see below.

## Honest assessment

**It works, and the division of labour is the right one — but the grammar is a thin layer over a
pipeline that still has opinions, and reading those opinions back costs most of the time.**

What went well:
- Every part's position on both sheets really is mine: 38/38 draw entries honoured with 0 drift,
  42/42 board anchors honoured exactly. Net naming, ERC-correct connectivity (0 ERC violations,
  netlist partition exact), the PCB netlist/parity, pours and routing were entirely the tools'.
- The `place` + `align` + chain vocabulary is expressive enough for a textbook 4-channel AFE sheet:
  straight COM drop from the clamp onto the node, a bus of four wired runs into the ADC without a
  crossing, feedback loops, staggered pull-ups — all stated as geometry relative to pins, which is
  how I think about a schematic anyway. The result is on one A4 page, reads top-to-bottom per
  channel, and the per-entry `decision/rationale` report made every decline explainable.
- On the board, pinning by footprint origin + rotation with the pad geometry dumped from the
  catalog is precise and the placer stayed out of the way (explicit outline ⇒ no re-centring).

What did not:
- The one lethal left (ch4 GND bus crossing the FB4 loop) is a pass I could neither predict nor
  switch off: identical geometry on three rows gets glyph-per-pin, the fourth gets a GND wire. ~12
  single-change variants, two levers, and a diag dump later I still could not express "do not wire
  GND here". That is the cost model in one line: a human would fix it in 5 seconds in KiCad; here
  it survives to the deliverable.
- Discovering the mechanics' defaults the hard way: `override` is needed on `place` for an IC a
  recognizer "owns" (first build was silently relative to the recognizer's placement); un-posed
  parts are obstacles at their seed positions (chain ORDER decides declines); labels grow into
  connector bodies unless `label_outward_justify` is pinned (and above the 30-part size gate no
  lever is selected for you); the board scorer's clearance is 0.25 mm per courtyard. None of this
  is in the grammar doc as a checklist; each cost one build + a render to notice.
- Things the grammar cannot say and the serializer decides: where the parity net-name labels go
  (the vertical `AMP1`/`FB1`/`AIN1_F` glyphs are the busiest thing on the page), power-glyph
  stubs/rails, caption positions on `place`d parts (D5's `BAT54S` value sits on FB3's loop wire).
- Routing: the serialized wrapper's foreign-Freerouting check matches any process whose command
  line contains "java" and "freerouting" — launching it with an inline `FREEROUTING_JAVA=…` (as the
  machine skill suggests) makes the launch shell itself look like a foreign Freerouting user and
  stalls the whole queue (see "Routing" below).

Net: as a way to make an LLM's layout decisions land in real KiCad files with the mechanics
guaranteed (names, ERC, parity, pours, DRC-checked routing), it is far better than hand-writing
S-expressions and the output is legible. As a *drawing* surface it is about 80 % there: the last
20 % is the pipeline's own passes second-guessing posed geometry in ways the author can see only
in the render and cannot always veto. Budget-wise, ~2.5 h for a 42-part board, of which maybe
45 min was layout thinking and the rest was learning/fighting the mechanics.
