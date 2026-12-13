# fb_divider occupancy-aware pose (SR-401) + shared pose_corridor — closeout 2026-07-23

Picks up `design/sch_gd_motif_pose_kickoff_2026-07-23.md` (Lanes A + C).
Branch `feat/401-fb-divider-pose`, commit `dc684374` off `origin/main@41c78660`.

## What shipped

**Lane C — `pose_corridor.py`.** SR-419's occupancy-corridor search was living
inside `compensation_network.py`. Extracted verbatim into a shared
`layer2_templates/pose_corridor.py`:

- `build_occupancy(ctx, exclude_bodies, exclude_pins, own_pin)` — bodies +
  foreign pin tips + a ray along each pin's outward unit (`_STUB_REACH=15.24`).
- `candidates(node, outward)` — corridor candidates, down-first then short-tap.
- `plan_collides(plan, pool, net, own_pin)` — boolean (first-clear search).
- `plan_cost(plan, pool, net, own_pin)` — NEW: a comparable badness score so a
  motif can pick the LEAST-occupied corridor when none is fully clear. Body
  overlap via `Occupancy.cost` (area×tier-weight); each foreign pin/stub a wire
  crosses adds `_WIRE_CROSS_COST=100` (it's the lethal `inter_net_wire_crossing`
  the pose exists to avoid). A clear plan scores 0.0, so min-cost reproduces
  first-clear when a clear corridor exists and degrades gracefully otherwise.
- `orient` / `pad_world` — the role-pad orientation helpers.

`compensation_network` now calls these and is **byte-identical** — 18/18 comp
tests pass (golden + the SR-419 pose assertions).

**Lane A — fb_divider.emit occupancy pose.** Replaced the fixed 12.7 mm column
with a min-cost corridor search against the pool (exempt: our own R_top/R_bot/
C_ff bodies+pins and the anchor IC's BODY; keep every other IC pin). Multi-channel
PMICs decline (detect flags >1 divider, emit returns empty). C_ff moved OUTBOARD.

## Measured (dev gate, `--combo fb_divider=1 --compare-default`)

Registry accept = strictly fewer serialized (lethal, HARD) (`_fb_divider_improves`).

```
WINS (accepted):
  tps7h4012  (1,0,5,19) -> (0,0,4,18)   LETHAL cleared, ZERO added HARD  (old pose was (0,1): +1 HARD)
  tps56a37   (3,3,5,16) -> (0,3,9,23)   three LETHALs cleared
  lt8640     (0,2,3,19) -> (0,1,3,17)   a HARD cleared (C_ff variant)
DECLINE (byte-identical in auto — registry keeps default):
  lmr33630   (1,3) -> (1,3)   FB pin faces the input-cap cluster; no clean corridor
  lt8640s    default (0,0) -> trigger never fires
  lt3045     not a divider (SET resistor) -> detect declines
  tps61088   (0,4) -> (0,6) forced -> declined (not < chosen)
  tps61235   (0,1) -> (0,3) forced -> declined
  regulator_with_fb_and_indicator  (0,1) -> (0,5) forced -> declined
MULTI-CHANNEL (byte-identical, hash-verified):
  adp5052 / tps65263 / tps59124   detect flags, emit declines -> SR-402
```

`divider_as_floaters` -> 0 on all three accepted carriers (test asserts it).

## Why lmr33630 (a named SR-401 carrier) declines rather than "wins"

Its FB pin faces LEFT into the C1/C2/VIN input-cap cluster (render:
`renders/schematic/2026-07-23/lmr33630-fbd-eyeball/`). No corridor near the pin is
clear; the old fixed pose "cleared" the lethal only by adding **7**
`wire_through_own_power_body` HARDs — the exact anti-goal
([[zero_wire_defects_and_render_diagnostics]]). Min-cost can't strictly beat
default (1,3), so the registry keeps default: byte-identical, honest. A true
lmr33630 win needs the caps relocated too — beyond a single motif's pose.

## Safety

- Registry strict (lethal,HARD) accept ⇒ the lever can only improve or no-op the
  auto pick, **never regress**.
- Floor is default-combo (fb_divider is opt-in) ⇒ unaffected.
- No fb_divider goldens exist; no carrier golden combo includes fb_divider or
  compensation_network ⇒ emit-golden harness identical to main.

## Next

- **SR-402 multi_channel_repeat** — the multi-channel carriers (29% of floor
  residue) now decline cleanly, ready to delegate per-channel to the fixed poses.
- Consider adding the anchor IC's power-symbol bboxes to the pool so the search
  can see `wire_through_own_power_body` directly (would help crowded carriers).

## Process notes

- Worktree `SilkRoute-407` had no `.venv`; `PYTHONPATH=$PWD` + primary venv works
  in-process. For the gate train's subprocess scaffold tests, made a real
  worktree venv (`cp -r` primary `.venv` + `pip install -e . --no-deps` repoints
  the editable finder at the worktree — verified import resolves without
  PYTHONPATH). Run: `PYTEST=$PWD/.venv/bin/pytest scripts/sch_gd_gate_train.sh fast`.
- Box was heavily contended (3+ parallel agents running golden harness + trains).
