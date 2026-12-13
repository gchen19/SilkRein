# SR-1898 — the SR-1883 placements again, on main after the five PCB fixes

2026-10-03, main at 0d046cca (SR-1891 courtyard model, SR-1897 default placement,
SR-1888 stitch grid, SR-1890 plane layers, SR-1896 finish adoption). No new agent
runs: the six `data/arms/*/final.place.json` placements were rebuilt and
re-routed. `rp2040_min`, 2 layers, 64 × 36 mm, `autoroute(engine="freerouting")`.
Every board was routed twice. Rows: `data/rerun_outcome.json`.

| board | before: unc + DRC | after: unconnected | after: DRC errors | after: unc + DRC | vias | track mm |
|---|---|---|---|---|---|---|
| blind_1 | 2 | 2 | 0 | **2** | 68 | 1156 |
| blind_2 | 12 | 4 | 4 | **8** | 57 | 1130 |
| blind_3 | 8 | 2 | 6 | **8** | 55 | 1154 |
| oracle_1 | 14 | 2 | 0 | **2** | 72 | 1084 |
| oracle_2 | 5 | 1 | 4 | **5** | 68 | 1139 |
| oracle_3 | 3 | 3 | 0 | **3** | 69 | 1099 |
| `place_board`, own outline (56 × 146 mm) | — | 18 | 14 | **32** | 135 | 3915 |
| `place_board`, 64 × 36 requested | (48) | not legal as placed — not routed | | | | |

## What changed
- **The finish no longer adds errors (SR-1864).** All 18 `annular_width` /
  `hole_clearance` / `copper_edge_clearance` errors are gone. oracle_1 went
  14 → 2: its finish is now refused (it closed nothing net of the rollback) and
  the Freerouting board ships. oracle_3 trades one error for one open net.
- **What is left is SR-1895.** Every remaining DRC error is `drill_out_of_range`,
  and the route result attributes all of them to Freerouting before the finish
  (`fr_drc_errors_by_type`) — the USB pair class's 0.2 mm via drill under a
  0.3 mm board minimum. Counting open nets only: blind 2 / 4 / 2, report
  2 / 1 / 3.
- **Report vs no report: still no detectable effect.** 2 / 8 / 8 against
  2 / 5 / 3; the ranges overlap.
- **Routing is deterministic.** Both routes of every board are identical to the
  last via, and Freerouting's own open count matches the first session on all
  six. One route per board is a complete sample of that placement; the 3–8
  nuisance SR-1720 measured is between placements, not between routes.

## The placement tool
- **Correction to SR-1883.** The `tool` board scored 48 there was not a legal
  64 × 36 board: 38 pads of the two 1×20 headers lay outside the outline. KiCad
  DRC has no off-board-footprint check, so the pre-routing gate read clean. On
  the new main the same call leaves 36 pads outside (J4 at y = 87.5) and now
  trips one `copper_edge_clearance`; `ok` is still true and nothing warns
  (SR-1899). `place_board` cannot make this board at this outline.
- **Given its own outline** it makes a 56 × 146 mm board — 3.6× the area, down
  from 56 × 240 before SR-1891 — which routes to 18 open + 14 errors with 3.4×
  the track of an agent placement. The agent placements, on the smaller fixed
  outline, are at 2–8.
- `build_project` with no `place_board` (the SR-1794 default) emits the
  byte-identical board to `place_board=True`.

## Also seen
- `autoroute` returns `ok: true` with `drc_clean: false`, 18 unconnected and
  14 DRC errors on the tool board (a warning names the errors). `ok` is not a
  fab-clean verdict; callers must read `drc_clean` and `unconnected_after`.

## Reading
The fixes removed the router-side noise that dominated SR-1883's primary; they did
not change its conclusions. The gap between an agent's placement and the tool's
is unchanged, and what stands between `place_board` and a usable board at a
requested size is connector handling (SR-1899), not courtyard geometry.
