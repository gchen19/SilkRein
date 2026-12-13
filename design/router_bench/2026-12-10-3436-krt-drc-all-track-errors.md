# SR-3436: `--all-track-errors` on KRT's own `kicad-cli pcb drc` calls. No difference on eleven boards; KRT reads only the unconnected list

**2026-12-10.** Base = `origin/main` @ `28fb94f32`. Head = base plus one line in
`silkroute.core.drc_canon_shim.main`: the wrapper on KRT's PATH appends
`cli.DRC_COMPLETENESS_ARGS` (`--all-track-errors`, SR-3423) to the `pcb drc` argv it
already rewrites. KRT pin `cc5208ca` (v0.22.1), Freerouting 2.5.0, kicad-cli 10.0.0.

Rows, the driver and the probe are in `2026-12-10-3436-krt-drc-all-track-errors/`.

## Result

- **Adoption rule (unconnected, DRC errors and vias no worse beyond the measured noise):
  met.** Head equals base on all three, on every board and both engines. The measured
  noise on those three is zero: base and base repeat agree exactly.
- **`krt`**: the routed copper is identical (same segments, vias and arcs) in base,
  base repeat and head on all eleven boards.
- **`krt_then_fr`**: unconnected, DRC errors and vias are identical on all ten boards.
  Track length moves by up to 0.6 mm between runs, and it moves as much between base and
  base repeat as between base and head. That is the Freerouting stage; it never runs
  through the shim.
- **The flag has nothing to act on in KRT.** KRT's `kicad-cli` DRC reader keeps only
  `unconnected_items`; no rip-up, repair or acceptance decision reads the violation
  list. See "What KRT does with its DRC report". So the change is harmless and has no
  measured or expected benefit; whether to merge it for consistency is the user's call.
- No run was cut off: the longest route took 400 s against a 3600 s budget (solar), and
  88 s against 1200 s on the other ten.

## Method

- **Boards.** The ten bench boards plus solar_charger. Pre-route boards come from the
  nightly lane's cache (`~/.runner-cache/router_bench`, `--reuse-pre`), copied into each
  arm's work folder; `pre_sha` is the same in all three arms for every board.
- **Arms.** `base`, `head`, `base2` (base repeat), each `scripts/router_bench.py run
  <board> --engines krt_pin,krt_then_fr` from its own tree (the `start` row names the
  `kicad_mcp` imported). Per board the three arms ran back to back, never concurrently.
  solar_charger ran `krt_pin` only; see "Not run".
- **Grading.** `router_bench.grade`: recipe pours, refill, `kicad-cli pcb drc` in place,
  net of the pre-route board. `u` = top-level `unconnected_items`, `e` = net-new error
  violations. The grade itself passes `--all-track-errors` in every arm (SR-3423).
- **Box.** Shared with CI. Each arm waited for 1-min load under 12, no Freerouting java
  on the box and no `openems-solver` job (`ci_solver_job.py`); load at start and end of
  each arm is in the table and in `loads.jsonl`. Runs were niced to 10.
  `SILKROUTE_FR_PASS_CAPS=off`.
- **Seeing KRT's calls.** `SILKROUTE_REAL_KICAD_CLI` pointed at a script that logs the
  argv and execs the real kicad-cli, in all three arms. KRT made 27 `pcb drc` calls per
  arm (one per KRT route on the ten boards, seven on solar): 0 of 27 carried the flag in
  base and base repeat, 27 of 27 in head (`krt_drc_argv_<arm>.tsv`).
- **Routed copper** is compared by a hash of every `segment` / `via` / `arc` with uuids
  removed (`analyze.py`).

## Table

u / e (kinds) · vias · track mm · route seconds. "KRT `pcb drc` calls" is calls (calls
with the flag) for base · base repeat · head, per board. Load is 1-min load at start→end
of the board's run, base · base repeat · head.

| board | engine | base | base repeat | **head** | routed copper | KRT `pcb drc` calls (with flag) | 1-min load start→end |
|---|---|---|---|---|---|---|---|
| ams1117 | krt_pin | 0u / 0e · 2v · 14.23 mm · 5.4 s | 0u / 0e · 2v · 14.23 mm · 5.5 s | 0u / 0e · 2v · 14.23 mm · 9.4 s | identical | 2(0) · 2(0) · 2(2) | 9.14→13.16 · 9.15→13.18 · 11.52→19.56 |
| ams1117 | krt_then_fr | 0u / 0e · 2v · 14.23 mm · 15.8 s | 0u / 0e · 2v · 14.23 mm · 16.9 s | 0u / 0e · 2v · 14.23 mm · 16.3 s | identical | 2(0) · 2(0) · 2(2) | 9.14→13.16 · 9.15→13.18 · 11.52→19.56 |
| lm2662 | krt_pin | 0u / 0e · 2v · 23.24 mm · 5.1 s | 0u / 0e · 2v · 23.24 mm · 4.6 s | 0u / 0e · 2v · 23.24 mm · 4.6 s | identical | 2(0) · 2(0) · 2(2) | 10.89→11.42 · 10.87→8.86 · 11.42→10.87 |
| lm2662 | krt_then_fr | 0u / 0e · 2v · 23.29 mm · 17.3 s | 0u / 0e · 2v · 23.29 mm · 14.0 s | 0u / 0e · 2v · 23.29 mm · 13.5 s | identical | 2(0) · 2(0) · 2(2) | 10.89→11.42 · 10.87→8.86 · 11.42→10.87 |
| lmr33630 | krt_pin | 0u / 0e · 15v · 44.6 mm · 4.9 s | 0u / 0e · 15v · 44.6 mm · 5.3 s | 0u / 0e · 15v · 44.6 mm · 4.9 s | identical | 2(0) · 2(0) · 2(2) | 8.86→10.93 · 10.64→8.21 · 10.93→12.01 |
| lmr33630 | krt_then_fr | 0u / 0e · 15v · 45.32 mm · 14.7 s | 0u / 0e · 15v · 45.32 mm · 15.1 s | 0u / 0e · 15v · 45.31 mm · 14.8 s | 4eacab22a9 7710b55607 bbd03249fe | 2(0) · 2(0) · 2(2) | 8.86→10.93 · 10.64→8.21 · 10.93→12.01 |
| max38641 | krt_pin | 0u / 0e · 7v · 36.41 mm · 4.5 s | 0u / 0e · 7v · 36.41 mm · 5.4 s | 0u / 0e · 7v · 36.41 mm · 5.2 s | identical | 2(0) · 2(0) · 2(2) | 8.21→7.98 · 8.28→11.74 · 7.98→8.28 |
| max38641 | krt_then_fr | 0u / 0e · 7v · 37.29 mm · 14.5 s | 0u / 0e · 7v · 37.29 mm · 21.0 s | 0u / 0e · 7v · 37.29 mm · 14.3 s | identical | 2(0) · 2(0) · 2(2) | 8.21→7.98 · 8.28→11.74 · 7.98→8.28 |
| tps25810 | krt_pin | 0u / 0e · 8v · 25.08 mm · 5.2 s | 0u / 0e · 8v · 25.08 mm · 5.6 s | 0u / 0e · 8v · 25.08 mm · 5.9 s | identical | 2(0) · 2(0) · 2(2) | 11.74→13.95 · 10.21→11.50 · 11.64→10.21 |
| tps25810 | krt_then_fr | 0u / 0e · 8v · 25.77 mm · 15.2 s | 0u / 0e · 8v · 25.76 mm · 17.0 s | 0u / 0e · 8v · 25.76 mm · 18.3 s | 558ab17e82 9f50d35676 9f50d35676 | 2(0) · 2(0) · 2(2) | 11.74→13.95 · 10.21→11.50 · 11.64→10.21 |
| tps61235 | krt_pin | 0u / 0e · 10v · 53.07 mm · 5.9 s | 0u / 0e · 10v · 53.07 mm · 5.7 s | 0u / 0e · 10v · 53.07 mm · 5.8 s | identical | 2(0) · 2(0) · 2(2) | 11.50→11.63 · 10.69→17.46 · 11.63→10.69 |
| tps61235 | krt_then_fr | 0u / 0e · 10v · 53.36 mm · 18.3 s | 0u / 0e · 10v · 53.36 mm · 19.2 s | 0u / 0e · 10v · 53.39 mm · 18.9 s | 1d63c04f37 ec7e2f7241 bf9ac50ec5 | 2(0) · 2(0) · 2(2) | 11.50→11.63 · 10.69→17.46 · 11.63→10.69 |
| bq25622 | krt_pin | 1u / 0e · 16v · 41.86 mm · 10.7 s | 1u / 0e · 16v · 41.86 mm · 19.6 s | 1u / 0e · 16v · 41.86 mm · 9.7 s | identical | 2(0) · 2(0) · 2(2) | 9.00→7.88 · 8.27→16.66 · 7.88→8.27 |
| bq25622 | krt_then_fr | 1u / 0e · 16v · 43.64 mm · 28.1 s | 1u / 0e · 16v · 43.68 mm · 29.1 s | 1u / 0e · 16v · 43.64 mm · 29.4 s | a6a49a4fde d0d2c7c86a e307150a44 | 2(0) · 2(0) · 2(2) | 9.00→7.88 · 8.27→16.66 · 7.88→8.27 |
| adp5052 | krt_pin | 2u / 21e (hole_clearance×21) · 63v · 161.27 mm · 31.5 s | 2u / 21e (hole_clearance×21) · 63v · 161.27 mm · 28.8 s | 2u / 21e (hole_clearance×21) · 63v · 161.27 mm · 39.9 s | identical | 2(0) · 2(0) · 2(2) | 10.58→10.73 · 11.95→10.85 · 10.73→11.95 |
| adp5052 | krt_then_fr | 2u / 21e (hole_clearance×21) · 63v · 161.99 mm · 50.1 s | 2u / 21e (hole_clearance×21) · 63v · 162.53 mm · 48.0 s | 2u / 21e (hole_clearance×21) · 63v · 162.55 mm · 42.8 s | 97e7403131 5101e5452a 20f4f6b091 | 2(0) · 2(0) · 2(2) | 10.58→10.73 · 11.95→10.85 · 10.73→11.95 |
| tps65263 | krt_pin | 4u / 3e (hole_clearance×3) · 60v · 255.57 mm · 20.4 s | 4u / 3e (hole_clearance×3) · 60v · 255.57 mm · 20.8 s | 4u / 3e (hole_clearance×3) · 60v · 255.57 mm · 21.4 s | identical | 2(0) · 2(0) · 2(2) | 10.85→8.67 · 11.21→8.42 · 8.67→16.39 |
| tps65263 | krt_then_fr | 2u / 3e (hole_clearance×3) · 60v · 269.26 mm · 65.7 s | 2u / 3e (hole_clearance×3) · 60v · 269.29 mm · 87.8 s | 2u / 3e (hole_clearance×3) · 60v · 269.19 mm · 84.3 s | 08b4bed4e7 2223a97c99 c87463e0fe | 2(0) · 2(0) · 2(2) | 10.85→8.67 · 11.21→8.42 · 8.67→16.39 |
| tps546c23 | krt_pin | 0u / 10e (hole_clearance×10) · 25v · 166.44 mm · 7.9 s | 0u / 10e (hole_clearance×10) · 25v · 166.44 mm · 7.7 s | 0u / 10e (hole_clearance×10) · 25v · 166.44 mm · 8.0 s | identical | 2(0) · 2(0) · 2(2) | 8.42→9.36 · 8.25→7.19 · 9.36→12.14 |
| tps546c23 | krt_then_fr | 0u / 10e (hole_clearance×10) · 25v · 167.38 mm · 26.2 s | 0u / 10e (hole_clearance×10) · 25v · 167.49 mm · 26.1 s | 0u / 10e (hole_clearance×10) · 25v · 166.9 mm · 25.7 s | bcb0a1827c 41bf3012ec 7d920c247e | 2(0) · 2(0) · 2(2) | 8.42→9.36 · 8.25→7.19 · 9.36→12.14 |
| solar_charger | krt_pin | 16u / 82e (hole_clearance×65,hole_to_hole×1,starved_thermal×16) · 315v · 2360.46 mm · 386.6 s | 16u / 82e (hole_clearance×65,hole_to_hole×1,starved_thermal×16) · 315v · 2360.46 mm · 400.4 s | 16u / 82e (hole_clearance×65,hole_to_hole×1,starved_thermal×16) · 315v · 2360.46 mm · 334.0 s | identical | 7(0) · 7(0) · 7(7) | 9.36→7.26 · 8.31→11.12 · 7.26→17.62 |
| **total** | krt_pin | **23u / 116e** · 523v · 3182.2 mm · 488 s (n=11) | **23u / 116e** · 523v · 3182.2 mm · 509 s (n=11) | **23u / 116e** · 523v · 3182.2 mm · 449 s (n=11) | | | |
| **total** | krt_then_fr | **5u / 34e** · 208v · 841.5 mm · 266 s (n=10) | **5u / 34e** · 208v · 842.2 mm · 294 s (n=10) | **5u / 34e** · 208v · 841.5 mm · 278 s (n=10) | | | |

Engines: `krt_pin` = krt 0.22.1; `krt_then_fr` = krt 0.22.1 + freerouting 2.5.0.

## What KRT does with its DRC report

Paths are in `references/KiCadRoutingTools` at `cc5208ca`.

- KRT product code runs `kicad-cli pcb drc` in three places:
  `py_router/kicad_oracle.py:322` (`kicad_unconnected`), `py_tools/kicad_unconnected.py:98`
  and `py_tools/fill_for_delivery.py:80`.
- Every routing-path consumer goes through `kicad_oracle.kicad_unconnected`:
  `route.py:3795`, `route.py:4630` (`oracle_reconnect`), `repair_planes.py:2383` and
  `:3654`, `check_connected.py:2098`.
- `kicad_unconnected` returns only links built from `data.get('unconnected_items')`
  (`kicad_oracle.py:352`). The `violations` key is never read. The two `py_tools` sites
  do the same (`kicad_unconnected.py:107`, `fill_for_delivery.py:84`).
- Before that call KRT stages the board beside a project whose rule severities are all
  `ignore` except `unconnected_items` (`_IGNORE_SEVERITIES`, `kicad_oracle.py:102`;
  `_fast_connectivity_project`, `:202`), so `clearance` and `hole_clearance` are not
  reported at all.
- KRT's clearance and short checks during routing are its own geometry
  (`py_router/check_drc.py`), not kicad-cli.

**Direct probe** (`probe.py`, `probe.jsonl`): KRT's own staging and argv, through the base
shim twice and the head shim once, on five KRT-routed boards (adp5052, tps65263,
tps546c23, bq25622, solar_charger). The unconnected list is the same in all three and the
report holds 0 violations in all three, including adp5052, whose verdict has 21
`hole_clearance` errors. Wall time 2.6–4.8 s, no difference.

## Not run

- **solar_charger `krt_then_fr`.** Its KRT stage is the `krt` run above, which came out
  identical, and its Freerouting stage does not go through the shim.
- Boards with a short on them: `shorting_items` and `tracks_crossing` are not in KRT's
  ignore list, so there the flag could lengthen a report KRT does not read. Not measured;
  no bench board has one.
