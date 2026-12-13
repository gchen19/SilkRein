# Phase 15 Slice 5 — integrate the placer through the public API

**Status: 5a–5d ALL DONE.** Branch `phase-15-placement-routability`. Makes the
validated routability machinery (slices 1–4) reachable from the agent-facing API
without constructing a `BoardPlacerConfig` by hand (5a), pins the default-strategy
decision (5b), closes the global placer's large-board residual so it is strictly
better than the cascade on both tested scales (5c), and proves the whole stack
end-to-end (5d). Integration + hardening, not research. See kickoff
`design/phase15_slice5_kickoff.md`.

## 5a — the placement-strategy seam

Before this slice the validated knobs (`global_place`, `fd_adaptive`,
`refine_objective`) were reachable only by passing a `BoardPlacerConfig` to
`board_placer.place_board(config=…)`. The public surface exposed almost none of
it: `pcb_writer.build_pcb` forwarded only `refine`; `authoring.build_project`
only `place_board` + `refine_board`; the MCP `build_pcb` tool exposed *nothing*
(not even `place_board`).

The seam is a **placement-strategy name** that selects a vetted bundle of those
knobs, so it crosses the MCP JSON boundary cleanly:

- **`board_placer.placer_config(strategy, *, refine=False, refine_objective="hpwl")
  -> BoardPlacerConfig | None`** — the factory. `"cascade"` with no refine and
  the default objective returns **`None`** so callers take the historical,
  byte-identical cascade path. `"global"` returns
  `BoardPlacerConfig(global_place=True, fd_adaptive=True, …)` — the slice-4-P2
  adaptive global placer. Unknown strategy raises `ValueError`.
- **Python API**: `build_pcb(…, placer: BoardPlacerConfig | None = None)` and
  `build_project(…, placer=None)`. When set, `placer` is authoritative for the
  floorplan (the standalone `refine` shorthand is ignored — set `refine` on the
  config). `placer=None` ⇒ byte-identical to pre-slice-5.
- **MCP tools**: a `placement: str = "cascade"` string param on `build_pcb`
  (which also gained the missing `place_board` flag), `build_project`, and
  `place_board`. A thin `server._placer_config(placement, refine=…)` maps the
  string → config via the factory.

### Why "global" does NOT carry the refine by default
The factory's `"global"` is the adaptive *placement alone* — `refine=False`.
Slice-4 P2 proved pairing the routability refine with the global placer on a
large board re-compacts the crowded spread seed and routes **dirty 108** (the
comfort gate is inactive on a spread seed). The `place_board` MCP tool still lets
a caller set `refine=True` (it's valid + useful for the *cascade* on small
boards), with a docstring warning against `placement="global", refine=True` at
scale.

### Default-safety (the non-negotiable)
Every default is unchanged: `placer=None` / `placement="cascade"` ⇒ the cascade
path runs exactly as before. Pinned by `test_board_placer_api.py`:
`build_pcb(place_board=True)` is **byte-identical** to `placer=None` and to the
explicit `"cascade"` config; and the `"global"` emit equals an externally-placed-
then-emitted board (proving build_pcb really runs the global placer) while
differing from the cascade. 12 new tests; full board suite green.

## 5b — defaults / when-to-use decision

The oracle (slice 4) says the strategy choice is **not** one-size-fits-all:

| board scale | global vs cascade | recommendation |
|---|---|---|
| small (≤~13 parts) | clean (dirty 0) **and** 30–69 % shorter | global is *strictly* better |
| large (~47 parts) | −39 % shorter **but** dirty 1 (cascade dirty 0, long) | not strictly better — a trade |

**Decision: keep `place_board=True` cascade-by-default; expose `"global"` as an
explicit strategy.** With slice 5c's +1 routing-margin band the global placer is
now **clean on the large board too** (mcu dirty 0, −36 % vs cascade) — so on both
scales we tested it is *strictly* better than the cascade. We still keep the
cascade the default rather than flip it silently: only two boards (buck, mcu)
back the strictly-better claim, and the cascade is the long-validated always-clean
path. The docstrings now describe `"global"` as clean + shorter on both scales,
so an agent can prefer it confidently; flipping the default is a follow-up once
more boards (especially other large ones) confirm the win.

## What shipped (5a + 5b)

- `board_placer.py`: `PLACEMENT_STRATEGIES` + `placer_config(…)` factory.
- `pcb_writer.build_pcb`: `placer=` param, authoritative when set.
- `authoring/__init__.build_project`: `placer=` param, forwarded to both
  `build_pcb` call sites.
- `server.py`: `_placer_config` helper; `placement` string on the `build_pcb`
  (+`place_board` flag it lacked), `build_project`, and `place_board` MCP tools;
  docstrings document the strategy trade.
- `tests/test_board_placer_api.py`: 12 tests (factory mapping, byte-identical
  defaults, the global-emit equivalence proof, MCP-tool threading).

## 5d — end-to-end demo (the CLAUDE.md routing+fab loop)

`scratch/_slice5_e2e.py` drives the whole stack from the public seam:
`build_pcb(place_board=True, placer=placer_config(strat))` → emit the sibling
`.kicad_pro` net settings → `autoroute` (Freerouting) → `render_pcb`. Routed
k=3, median by dirty count (Freerouting is non-deterministic). Renders (date-
stamped): `renders/phase15/slice5-e2e-2026-06-03/{buck,mcu}_global_routed*.png`.

| board | strategy | dirty (runs) | via | len | vs cascade |
|---|---|---:|---:|---:|---|
| buck (8p) | cascade | 0 (0,0,0) | 0 | 125 | — |
| buck (8p) | **global** | **0 (0,0,0)** | 2 | **103** | **−18 %, clean** |
| mcu (47p) | cascade | 0 (0,0,0) | 100 | 2112 | — |
| mcu (47p) | **global** | **0 (0,0,0)** | 78 | **1344** | **−36 %, clean** |

Through the *public API* (`build_pcb(placer=placer_config("global"))`). With the
5c +1 margin band now baked into `"global"`, the mcu board routes **clean
(dirty 0)** end-to-end — strictly better than the cascade on both scales. (The
pre-5c `"global"` left mcu at dirty 1 / 1 unconnected; the table above is the
shipped, post-5c result.)

⚠ **Integration gotcha found + handled:** `build_pcb` emits *only* the
`.kicad_pcb`. DRC + the router read net-class clearances from the sibling
`.kicad_pro`; without it DRC falls back to defaults and over-reports (mcu cascade
showed a spurious dirty 28 → **dirty 0** once the pro was emitted). The agent
gets the pro automatically from `build_project`; a `build_pcb`-only PCB needs a
`build_pro` alongside before DRC/route. Noted so callers don't trust a bare
`build_pcb` board's DRC.

## 5c — close the global placer's large-board residual (mcu dirty 1 → 0)

The global placer left mcu at **dirty 1** — a single *unconnected* net (not a
clearance violation), consistent across 3 routes. This is a routing-channel-
margin shortfall, so the lever is simple: keep escalating the adaptive clearance
a band *past* the first 0-overlap (legal) band — more channel, slightly more
wire. Oracle (route ×3 median, mcu subset):

| `fd_adaptive_margin_bands` | clearance | dirty (runs) | len | vs cascade |
|---:|---:|---:|---:|---|
| 0 (slice-4 P2) | 2.5 | 1 (1,1,1) | 1283 | −39 %, +1 unconnected |
| **1** | 3.0 | **0 (0,0,0)** | 1344 | **−36 %, clean** |
| 2 | 3.5 | 2 (2,2,2) | 1383 | −34 %, dirty 2 |

**+1 band is the unique sweet spot** — it turns the lone residual clean while
staying −36 % shorter than the cascade (strictly better); +2 *over*-spreads and
re-erodes channels (dirty 2), the same too-much-clearance failure mode slice-3
warned about. This is the real route oracle (k=3 robust), not a pad proxy — so it
sidesteps the slice-4 "no proxy predicts the residual" trap by measuring the
route directly.

**Escalated-only + baked into `"global"`.** The margin is applied **only to a
board that had to escalate past the default band to become legal** (crowded /
large). A board legal at the default band is already comfortably spread and is
left untouched (margin 0) — so every small fixture (buck/dense/crossbar/bus) is
**byte-identical** to the bare slice-4 P2 global place. `placer_config("global")`
sets `fd_adaptive_margin_bands=1`; a bare `BoardPlacerConfig(fd_adaptive=True)`
keeps the default 0 (slice-4 P2 byte-identical). +2 tests. Caveat: validated on
the one large board we can route (mcu); the +1 heuristic is delicate (the +2
result proves it), so other large boards should be oracle-checked before trusting
it blindly.

## What shipped (5c)

- `board_placer.py`: `BoardPlacerConfig.fd_adaptive_margin_bands` (default 0);
  `_global_place_adaptive` escalates `eff_margin` bands past the first legal band,
  *escalated-only*; `placer_config("global")` sets it to 1.
- `tests/`: escalated-only byte-identical (force_directed); `"global"`
  byte-identical on a small board + carries margin 1 (placer_api).
- Scratch: `_slice5c_margin_oracle.py`.

## Slice-5 result

The validated placer is reachable from the public API (5a), the strategy default
is decided + documented (5b), the global placer is now **clean and shorter than
the cascade on both scales tested** (5c), and the whole stack is proven
end-to-end from the agent's seat (5d). Remaining (future slices): idea B
connection-aware orientation, more large-board oracle coverage to justify
flipping the default to `"global"`.
