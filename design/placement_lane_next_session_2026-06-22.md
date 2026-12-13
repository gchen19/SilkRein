# Placement-lane — next-session kickoff (planned 2026-06-21 for 2026-06-22)

Continuity doc for the **placement** thread (the route-feedback / placement-
correctness lane). The routing thread (FR remediation, mode-A/B) has its own
scope: `design/pcb_pipeline_next_session_scope_2026-06-21.md` — read its
**Coordination** section; do not duplicate or clobber its work.

Base: `pcb-pipeline-dev @ 181f9d5` (PR SR-75 merged). Toolchain: the
`silkroute-machine` skill (`.venv/bin/python`; `FREEROUTING_JAVA=~/.local/opt/
jdk25/bin/java`; `pytest -m freerouting -n 8 --dist=loadfile`). Honesty bar: the
KRT/FR proxy is copper-context-sensitive — run placement checks on the board *as
it will route* (pours present), never bless unrouted nets as goldens.

## What landed (this lane, merged)
- **P0 route-feedback loop** (`route_feedback.py`, `refine_pcb_by_routability`) +
  hard-DRC guard + `build_project(route_feedback=True)` (off by default).
- **Decap fan-out** — binder distributes a `decouple` group across the IC's power
  pins (per-pin), **default-on for the `decouple` role**, golden-safe
  (bq/tps/adp byte-identical; tps61235 VOUT *bulk* untouched). The MCU congestion
  fixture goes from 3 placement-bound nets → **0**.
- **Goodhart guard render** `scripts/preview_wiring.py` (airwire ratsnest +
  `--route` FR-routed ground truth, `--spec` any spec).
- Congestion fixture reconciled onto the routing thread's hand-authored
  reference (`tests/datasets/hand_authored_references/mcu_decoupling_congestion/`);
  the route-feedback test applies a tight `15×15` override for the congestion.

**Governing thesis (validated this arc):** correct placement *upstream* makes
congestion vanish and the route-feedback loop inert — the loop is a **backstop**
for residual fine-pitch IC-pad escapes; the higher-leverage investment is the
binder/placer producing a routable placement in the first place.

## Prioritized activities

### P1 — Validate the decap fan-out at scale (recommended first)
The fan is default-on but proven only on the synthetic MCU fixture (bq/tps/adp
have single-pin decouple nets → unaffected). Run it across the routing thread's
**15 pre-generated gold-candidate seeds** (`7f66b10`) + the genuine boards:
- Confirm the fan fires sensibly / no-ops cleanly per board (no regression).
- Find any *real* multi-power-pin part it helps (de-risk MCU-overfit).
- If a real board benefits, capture it as a fixture (eyeball via
  `preview_wiring.py`; verify on the real poured route, not a bare build).

### P2 — Placement-quality levers on the genuine boards
The open misses (from `[[pcb_pipeline_dev_20260620]]`): **proximity 0.91**
(decaps close but not satisfied) and **isolation margin 0.48** (SW↔SDA/SCL
clearance). These live in the intent objective / cascade. Measure-first, eyeball
every change (`preview_wiring.py`), and protect the real loop + figure (the
existing `intent_loop_gate` + figure-anchor) — don't trade routability for a
rubric tick (the proxy≠outcome lesson).

### P3 — VPULL→escape handoff (with the routing thread)
The loop deliberately leaves fine-pitch IC-pad escapes (bq VPULL) to the router.
The routing thread's `wide_net_escapes` mechanism is the candidate home. **Agree
on the contract before coding:** are escapes driven by recipe `wide_nets` (theirs)
or also by the loop's KRT `placement_bound` residual nets (the handoff)? Shared
surface = `build_project` (both add off-by-default flags — pull their branch,
keep flags independent).

> **CONTRACT OPENED (2026-06-22):** `design/placement_routing_handoff_contract_
> 2026-06-22.md` — decision-ready proposal sent to the routing thread (pointer
> added to their scope doc's Coordination section). Two seams: (1) VPULL escape
> (fact established: `VPULL` is NOT in bq's `wide_nets` `[VBUS,PMID,SW,BAT,SYS]`,
> so `wide_net_escapes` misses it → propose recipe `escape_nets`); (2) the
> hot-loop return-via lever folded in from P2 (`return_vias`/`gnd_stitch` exist
> but are opt-in + the loop metric ignores stamped vias). Awaiting their reply in
> the contract doc.

### P4 — route_feedback default-on? — DEFERRED (decided no for now)
The loop is a no-op on well-placed boards and only helps mis-placed ones (which
P1/P2 fix upstream). Default-on adds cost for ~no benefit. Revisit only if a
real board needs the backstop after P1/P2.

## Coordination / boundaries
- `build_project` shared: `route_feedback` (this lane) + `wide_net_escapes`
  (routing) — additive, off by default; rebase before editing, keep independent.
- Congestion fixture now canonical at `hand_authored_references/
  mcu_decoupling_congestion/` (has a gold-WIP placement for future grading).
- KRT submodule advances only via the routing thread's pointer-bump flow.
- Don't redo P0 routing-verification — consume
  `design/placement_routing_loop_p0_2026-06-21.md`.
