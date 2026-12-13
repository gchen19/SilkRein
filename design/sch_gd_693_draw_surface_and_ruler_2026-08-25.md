# SR-693 — the spec-level `draw` surface and the ruler that decides whether it helps (2026-08-25)

Issue SR-693 (deferred since SR-688; unblocked, never started). This lands v0 of
the user/agent-facing schemdraw-style surface and — the part that matters —
the **metric** for "did a pose improve the schematic".

## Why now: the sonde_u measurement (SR-1125 session, 2026-08-24)

The "generic" comparison was run first: an LLM placed all 25 parts of
sonde_u by reading the netlist and let the only path that honours spec
positions (`engine="legacy", honor_spec_positions=True`) wire them. Result:
netlist-correct, lex **(22,129,91,76)**, every net a label, zero wires. A
placement skeleton with no way to say *how the wires go* is worse than
sch_gd's own (10,45,12,34). The missing piece is a drawing vocabulary, not a
better placer.

## The surface (v0)

```json
"draw": [
  {"anchor": "U1.6",  "chain": [{"gap_mm": 7.62},  {"shunt_down": "C2"}, {"series": "R11"}]},
  {"anchor": "U1.8",  "chain": [{"gap_mm": 15.24}, {"shunt_down": "C5"}, {"series": "R12"}]},
  {"anchor": "U1.11", "chain": [{"gap_mm": 25.4},  {"shunt_down": "C4"}, {"series": "R13"}]}
]
```

`layer2_templates/user_pose.py` resolves each entry through the SR-688
`PoseFrame` (anchor pin → outward axis quantized to ±X; `series` lies on the
axis with its near pad toward the node and advances the node; `shunt_down`/
`shunt_up` hang a 2-pin part off the node; `gap_mm` walks the axis). It is
schemdraw-sequential: the node moves past a series part, so a shunt on the
input node is written BEFORE the series part.

Contracts (all measured by `tests/test_user_pose_693.py`):

* absent `draw` ⇒ byte-identical (the primitive detects nothing);
* a net is CLAIMED only when the pose wired EVERY member pin — otherwise the
  parts are still placed as posed but the router owns the net (SR-1149: a
  template that claims a net promises to draw all of it);
* an unresolvable pose (vertical entry pin, unknown ref, non-2-pin part,
  unknown verb) DECLINES with a diag record and emits nothing;
* **an earlier motif that posed the same parts is retracted wholesale.**
  Measured necessity: on the toy, `rc_lowpass` also fired; user_pose won
  R1's position but rc_lowpass's R-mid wire — computed for ITS placement —
  stayed and dangled from R1's far pad, bonding MID to SIG at the anchor tip;
  the SR-271 fuse gate then gave MID up to labels. `apply_templates` had no
  per-motif bookkeeping ("later wins" was positions only); it now keeps
  `_emitted` and `_retract_overlapping` runs for `user_pose` only.

## The ruler — `scripts/draw_ab.py`

Emit A (no `draw`) and B (with), same spec, same `_run_once` entry, and read
four things in a fixed precedence:

| tier | what | rule |
|---|---|---|
| 1 | **correctness** — ERC errors + kicad-cli netlist partition vs spec | a GATE: B must hold what A held ⇒ else **REFUSED** |
| 2 | **legibility** — ship-frame `diagnose` lex (L,H,S,C) | lexicographic, with a veto: a lethal or hard RISE is never traded away |
| 3 | **drawn-ness** — fraction of signal nets rendered wire/template | reported with every verdict; the thing a pose is FOR |
| 4 | **honoured** — max drift (mm) of posed refs at ship | 0.0 or the verdict says "pose drifted" |

Why this ruler and not the lex alone: the lex is silent on *drawn-ness* (the
legacy hand layout was label-soup and legal), a raw lexicographic compare
hides a +30 SOFT behind a −1 HARD (so the delta is printed), and a pose the
pipeline silently undoes is not a feature (drift). Why not "gap to hand
gold": there is no gold for a held-out board, and the goal of a pose is to
let the user *be* the gold.

## Measured (sonde_u, held-out, merged with SR-1125's fix)

| draw | A lex | B lex | netlist | drawn | verdict |
|---|---|---|---|---|---|
| gap 7.62 on all three legs | (10,46,13,33)* | (5,44,5,45) | B: C4.1 merged into GND | 12→11 | **REFUSED** |
| 15.24 on the right-side legs | (10,45,12,34) | (4,39,7,43) | B: C5's GND pad on the U1.11 wire | 12→12 | **REFUSED** |
| 15.24 / 25.4 (staggered) | (10,45,12,34) | **(5,42,7,39)** | exact both | 12→11 | **IMPROVED** |

\* pre-SR-1125 tree; A itself was 42/41 there.

Both refusals were authoring errors the gate caught before they shipped —
which is the whole point of tier 1 — and both are things a v1 pose should
decline on its own (SR-1191, occupancy self-check). The drawn-ness dip is the
whole-emission retraction of `bypass_rail`'s 5-net row when C5 is re-posed
(SR-1192). Render: `kicad_mcp/renders/schematic/2026-08-25/sonde_u_draw_ab4/`.
The toy (`tests/test_user_pose_693.py`'s spec) reads **WORSE by 1 SOFT** —
`rc_lowpass` already draws it canonically and the pose does not own its
captions (`annotation_hints` unset in v0) — exactly what the ruler should
say when the motif library already knows the shape.

## What v0 cannot say (the next vocabulary)

sonde_u's remaining residue is J1's DB25 label soup and the U2/R2/R14/C3
stack — connector fan-outs and multi-branch nodes. The chain grammar has no
`branch`/`to`/`label` verbs and no way to pose a multi-pin part; those are
the SR-693 v1 vocabulary, to be added only with a measured IMPROVED card each.
