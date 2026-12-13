# T3 — standing backlog (demand-driven; each a bounded loop sub-task)

The original kickoff's Tier 3. Lower priority than A1/B1/V/CI. Each sub-item
below is scoped so a loop can either land it or honestly declare NO-GO within a
hard budget. Shared setup + invariants per README. **Run one sub-item per loop**
(they're independent); don't bundle.

---
## T3a — doc-04B: 3+-pad stub layer-swaps (multipoint completion)
- **Goal:** improve multipoint completion (kit currently 195/208 pads) by letting
  a 3+-pad stub net swap a stub onto another layer to reach a stranded pad.
- **DONE:** multipoint_pads_connected up, DRC=0, connectivity not worse, tests
  green. **STOP:** ~6 iters with no gain → NO-GO note.
- **Start:** `layer_swap_optimization.py`, `layer_swap_fallback.py`,
  `mps_layer_swap.py`, `stub_layer_switching.py`, `diff_pair_multipoint.py`.
- **Dead-end:** self-contained in the layer-swap + multipoint reroute path; don't
  touch single-ended.
- **RESULT 2026-06-16 — NO-GO on kit (1 bounded probe).** The premise doesn't hold
  for kit. Of the 13 stranded multipoint taps, **8 are A1-skipped-dogbone nets**
  (`/xilinx/TCK`, `/IRQ-5`, `/IRQ-7`, `/DSCLK`, `/DSI`, `/DSO`, `/QSPI_CLK`,
  `/QSPI_CS2`) whose pad has **no escape via at all** — a stub layer-swap has nothing
  to swap. The other 5 (`/CLKMOD0`, `/VDDPLL`, `/UCTS1`, `/CANRX`, `/QSPI_CS1`) are in
  the congested U102/U301 fields item C handed to Tier-3 (T3f). And `mps_layer_swap.py`
  only **resolves same-layer crossings**, not stranded-pad reachability — it activates
  solely under `--ordering mps` (the baseline uses `--bus`). Probe with
  `--ordering mps --mps-layer-swap --mps-reverse-rounds --mps-segment-intersection`
  (routed to /tmp): **routed_single 184/207 = baseline (+0)** despite **12** layer
  swaps, and multipoint 196/220 vs baseline 195/208 — mps decomposes more nets as
  multipoint and leaves *more* pads unconnected (24 vs 13; 89% vs 94% rate). So the
  mps stub layer-swap nets **zero** completion gain on kit. Keep `mps_layer_swap` as a
  tool for genuinely **crossing-bound** boards; kit's residual is escape-less (A1) +
  congestion (C/T3f), not crossing-bound. No code shipped.

---
## T3b — doc-05B: `tune.py` cost-knob search (general tool)
- **Goal:** a small search harness over the route cost knobs (`--max-ripup`,
  `--ordering`, proximity/via costs) that reports the best completion per board.
- **DONE:** harness runs, emits a ranked table per board, finds ≥ baseline on the
  corpus. **STOP:** if no knob beats baseline on kit (expected per F5:
  `--max-ripup 10→30` + `inside_out` were BYTE-IDENTICAL 121/207), record that
  and keep it as a general tool for *other* boards only.
- **Start:** `route.py` CLI knobs; `net_ordering.py`; `routing_config.py`.
- **Dead-end:** low value for kit specifically (proven); don't over-invest there.
- **RESULT 2026-06-16 — DONE (tool shipped).** `tune.py` sweeps `route.py` over a
  grid of cost-knob combos and prints a ranked completion table per board
  (`routed_single`, then fewest failed, then most multipoint pads, then fewest
  vias), flagging whether any combo beats `baseline`. Route geometry args after a
  literal `--` pass through to every run; `--grid` picks a subset, `--list` shows
  the grid, `--timeout` bounds each combo. Validated with a 4-combo `--nets "/AN*"`
  sweep on kit-dogbone (~14 s → ranked table); on kit every combo ties (7/1) →
  "no combo beats baseline", reproducing the F5 knob-NO-GO. Logic unit-tested
  (`tests/test_tune.py`; gate 39→44/44) + `docs/tuning.md`. The harness is for
  characterising *other* boards — kit remains knob-NO-GO (geometry/congestion-bound,
  items A1/C/#5).

---
## T3c — re-test doc-02 push-and-shove on a TRACK-congested fixture
- **Goal:** decide if shove is ever worth it by testing on a genuinely
  *track*-congested board (NOT pad-pitch-bound like kit).
- **DONE:** a clear measured verdict (recovers N nets, or 0) on such a fixture.
  **STOP:** if no suitable fixture exists, note that and defer — do not test on
  kit (REFUTED: rip whole blocker net → 0/6, gap is pad-pitch-bound).
- **Start:** `docs/research/02_push_and_shove.md`; `stress-test-router` to find a
  track-congested board.
- **RESULT 2026-06-16 — DEFER (STOP clause).** Two grounded blockers. (1) **Shove is
  not implemented** — no shove code exists; doc-02 is a research doc (its proposed
  shove-lite / sub-grid passes are unbuilt). KRT's only escalation is
  rip-up-and-reroute, whose proxy (rip whole blocker net) is already characterized:
  0/6 on kit, and 0 recovered even at `--max-ripup N=10` on kit's dense fields per
  item C. (2) **No track-congested fixture is available** — in-repo: kit is
  pad-pitch-bound (refuted, not track-congested), interf_u routes fully,
  sonde/flat/lvds are small/diff; and the `stress-test-router` corpus
  (`$STRESS_DIR`) is **not provisioned** on this box (fetch needs network + `gh`
  auth + a hardcoded macOS KiCad-python normalize step). So the DONE ("a measured
  verdict on such a fixture") cannot be reached here. To revisit: provision the
  stress corpus, find a genuinely track-congested board, then either build doc-02's
  shove-lite or measure the rip-up proxy on it.

---
## T3d — prune → SilkRoute pipeline integration
- **Goal:** wire `prune_orphan_stubs` into the SilkRoute cooperative-route finish
  pass so post-route antenna cruft is pruned automatically.
- **DONE:** hook added at `kicad_mcp/kicad_mcp/autorouter/cooperative.py`
  (~L164, after the KRT finish pass), subprocess via the KRT venv like
  `routability.py`; solar_charger + a routed board show no regression.
- **STOP/trigger:** every real SilkRoute board tested so far has **0 removable
  orphans** (Freerouting leaves none; solar_charger 1181 segs clean). So the
  cheap interim is to add `prune_orphan_stubs --dry-run` to the
  `review-routed-board` QA skill and only do the full integration once a real
  board shows removable orphans. Don't build the integration speculatively.
- **Start:** `cooperative.py`, `routability.py` (subprocess pattern),
  `prune_orphan_stubs.py`.
- **RESULT 2026-06-16 — DONE (cheap interim).** Wired `prune_orphan_stubs.py
  --dry-run` into the `review-routed-board` QA skill (Step 1 + an explainer that it
  reports *safely-removable* stubs via the reachability gate and writes nothing; a
  "Removable stubs (prune)" report row; a conditional `--overwrite` next-action when
  `removable stubs > 0`). `--dry-run` already existed (no code change). The full
  `cooperative.py` (~L164) integration was deliberately **NOT** built — it stays
  gated on a real SilkRoute (Freerouting) board showing removable orphans, which
  hasn't happened (solar_charger clean); the dry-run in the QA skill is now the
  trigger signal. Verified output (interf_u_routed 42 removable / 9 gate-rejected;
  sonde_u_routed 0 → "Nothing to prune"). Gate 44/44 unchanged.

---
## T3e — doc-04A: blind/buried vias (HDI) — NOT ralph-loop-ready
- **Why excluded:** large, architectural (A* layer-pair state + stackup-span
  parsing), demand-driven, no fast machine-checkable convergence. Keep as a
  design item; only start when a real board needs HDI. If picked up, scope a
  *parsing + representation* slice first (read/emit blind/buried via spans), gated
  by round-trip byte-stability — that part IS loopable; the router integration is
  not.
- **Start:** `docs/research/04_via_topology.md` (section A).

## T3f — doc-05A: kit inner-layer congestion (handed off from item C, 2026-06-16) — NOT ralph-loop-ready
- **What:** the kit nets that get a clean dogbone but still fail to route — the
  residual after A1 (skipped dogbones) and the dogbone floor (184/207). From a
  fresh diagnostic route: the **4 single-ended placed-but-failed** nets are
  `/DTIN0, /URTS0, /URXD0, /URXD2` (failed_single 23 − the 27 skipped-dogbone
  nets), plus the multipoint-tap failures (`/CLKMOD0, /CANRX, /QSPI_CS1, /UCTS1,
  /VDDPLL`, …; 13 nets, 195/208 tap pads).
- **Why Tier-3 (item C's NO-GO verdict):** these are **congestion-bound, not
  rippable-blocker-bound**. In the route the grid router's own rip-up exhausted to
  the `--max-ripup 10` ceiling — ripping dozens of nets at every depth N=2..10
  (`/RSTI-`, `/RCON-`, `/IRQ-1`, `/XTAL`, `/QSPI_CS1`, `/DDAT0`, …) — and every
  reroute retry failed (`ripup_success_pairs=[]`, `rerouted_pairs=[]`,
  `layer_swaps=0`, `single_ended_target_swaps=[]`). The frontier is blocked by
  multiple nets near both source and target — no free corridor. So C's bounded
  levers are exhausted: **step 2 (raise max-ripup) is already maxed**; doc-02
  push-and-shove was REFUTED on kit (0/6, pad-pitch-bound); and A1 proved that
  changing the escape set *displaces* the global route net-negatively. Step 3
  (per-pin In1/In2 layer-bias) is the only untried lever, but `layer_swaps=0`
  means the router never found a beneficial swap, and a one-off bias risks the
  184 floor via displacement — it belongs in a **global congestion-aware
  layer-assignment solver (doc-05A)**, not a bounded loop.
- **Honest floor:** kit single-ended **184/207** (deterministic; reproduced
  2026-06-16 on silkroute `dc51084`). `--no-dogbone` control = 121 (per A1).
- **Start:** `docs/research/05_congestion.md` (doc-05A) — global congestion router
  / per-pin layer assignment; only worth it on a board where it pays off broadly,
  not for these 4 kit nets.
