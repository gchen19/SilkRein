# Next-session scope — PCB pipeline (FR remediation + verification + generalization)

Scoped 2026-06-21 on `pcb-pipeline-dev @ b7d347f`. Continues the FR-routing
remediation. **A parallel agent owns the `pcb-route-feedback` worktree
(placement checks / the P0 loop)** — see the coordination section; do not
duplicate or clobber their work.

Toolchain (silkroute-machine skill): `kicad_mcp/.venv/bin/python`;
`export FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java`; parallel routes are
temp-isolated — bound concurrency `pytest -m freerouting -n 8 --dist=loadfile`
(~5–8 min vs 36 serial). Honesty bar: don't bless unrouted nets as goldens
(`datasheet_equivalence_is_the_bar`); the KRT/FR proxy is copper-context
sensitive (run on the board *as it will actually route*, pours present).

## Status going in
- Mode-B routing FIXED + shipped (`f1710ce`): `wide_net_escapes` flag — VOUT/SW
  now route wide. 2 of 4 gate failures resolved.
- P0 placement↔routing loop landed + routing-verified by the parallel agent
  (`route_feedback.py`; Goodhart-clean on the real bq route — see coordination).
- Remaining gate failures = **mode A** only: FR-engine `to_trace_entries` NPE on
  solar_charger + bq-6layer.

---

## P1 — Mode A: FR-version triage (chosen approach)
The NPE is FR-2.2.4-internal (`ShapeSearchTree.merge_entries_in_front`); the
mode-B-era capstones likely passed on an older FR. Goal: confirm whether 2.2.4
regressed and pin a known-good jar.

1. **Make the DSN export 2.1.0-compatible.** 2.1.0 currently dies at
   `export_dsn` (not the router) — find why (FR 2.1.0 vs our augmented DSN; the
   `profile.id`/2.2.x-specific bits in `autorouter/dsn*.py` + `freerouting.py`).
   This is the gating work — without it there's no older-FR A/B.
2. **A/B the failing boards** (solar_charger, bq-6layer) on 2.1.0 vs 2.2.4 via
   `FREEROUTING_JAR`. If 2.1.0 routes them → 2.2.4 regression confirmed.
3. **Decision:** if an older FR is clean, pin it (jar discovery / `FREEROUTING_JAR`
   default + the `_min_java_major` map) and document; if not, file upstream with
   the deterministic stack + minimal DSN repro (DSN-bisection method in
   `scratch/stall_diag_20260609/`) and mark the 2 tests xfail-with-reason.
   Cooperative routing does NOT help mode A (FR crashes in stage 1 — measured).

## P2 — Re-run the full freerouting gate (new baseline)
`pytest -m freerouting -n 8 --dist=loadfile` over the combined shipping config
(mode-B fix + P0 loop + current KRT). Confirm we're at **21/23** with only the 2
mode-A NPE left, and that the P0 loop / mode-B changes regressed nothing. Record
the baseline in the result doc. (Do this early — it's the honest "where are we.")

## P3 — Generalize the mode-B wide-net-escape fix
`wide_net_escapes` is opt-in and exercised by only 2 tests today.
- Validate it across the corpus (bq25622, adp5052, tps25810): does the escape
  generator resolve sensibly, and does it help/no-op cleanly per board?
- Decide whether to **default it on** for recipe builds (needs the freerouting
  gate + any golden regen; keep the byte-identical opt-out).
- **Synergy w/ the parallel thread:** their P0 loop hands off "VPULL-class
  IC-pad escapes" as a fanout/router job — the wide-net-escape mechanism is a
  candidate home for those. Coordinate before extending (see below).

## P4 — Grow the trustworthy corpus (P1 in the scope doc)
Push 2–3 more no-gold parts through blind-read → bind → grade + exercise the
live `extract_recipe` API path (never run in CI). De-risks overfitting to the 3
gold boards. Lower priority than P1–P3; pick up if the routing items stall.

---

## Coordination — the `pcb-route-feedback` worktree (parallel agent)

> **⇒ ACTION (2026-06-22): a handoff contract is now on the table — please
> accept/amend.** The placement lane drafted `design/placement_routing_handoff_
> contract_2026-06-22.md` with two decisions for THIS thread: **(1) the VPULL
> escape handoff** — bq's `VPULL` is loop-residual but is NOT a recipe `wide_net`,
> so `wide_net_escapes` doesn't cover it today; proposal is recipe-declared
> `escape_nets` (Option A) over the dynamic KRT-residual feed (Option B). **(2)
> the hot-loop return-via lever** — `return_vias`/`gnd_stitch` already exist but
> are opt-in and the loop metric doesn't credit a stamped via; ask is whether
> `return_vias` should default-on for poured recipe builds (your half) so the
> placement lane can recalibrate the loop metric to credit it (their half). Read
> it and reply in that doc before either side codes the seam.

`.claude/worktrees/pcb-route-feedback` (branch `pcb-route-feedback`, off our
line). **They own placement checks + the P0 loop.** Already shipped/landed:
- `route_feedback.py` + `refine_pcb_by_routability` (the P0 loop) + its hard-DRC
  guard — **on `pcb-pipeline-dev` already** (`c027e15`/`d78d199`).
- `scripts/preview_wiring.py` (wiring-preview render + FR-routed ground-truth
  companion, the Goodhart guard) — still on their branch.
- **They already routing-verified the loop**: on the real poured bq route KRT
  finds 0 placement-bound nets ⇒ the loop is inert (no Goodhart). So **don't
  redo P0 routing-verification** — consume their finding
  (`design/placement_routing_loop_p0_2026-06-21.md`).

Boundaries / shared surfaces:
- **`build_project` is shared.** Both threads add off-by-default flags
  (`route_feedback` theirs, `wide_net_escapes` mine) — additive, low collision,
  but rebase/pull their branch before editing `build_project` and keep flags
  independent.
- **The VPULL handoff is the seam.** Their loop deliberately leaves fine-pitch
  IC-pad escapes ("a fanout/dogbone job, not placement") to the router/escape
  thread. P3's wide-net-escape generalization should be designed *with* that
  handoff in mind — agree on whether escapes are recipe-`wide_nets`-driven (mine)
  or also cover their KRT-`placement_bound` residual nets.
- **Shared need: a congested fixture.** Both their loop and the escape work want
  a board whose *poured* placement still has placement-bound nets
  (`mcu_decoupling_congestion` needs a spec authored). Whoever authors it,
  share it.

## Branch / commit map
- `pcb-pipeline-dev @ b7d347f` (pushed) — this thread's base. Mode-B fix +
  gate + P0 loop all here.
- `pcb-route-feedback @ af01358` — parallel placement-checks thread (preview_wiring
  + P0 verification ahead of our branch).
- KRT submodule `e012c11`; KRT advanced only via the pointer-bump flow (KRT
  thread owns it).
