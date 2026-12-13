# KRT guide-corridor residual routing — measured NEGATIVE (2026-06-13)

**Question (phase18 #1 lead b):** can KiCadRoutingTools, steered by a user-drawn
guide corridor, close the ONE net Freerouting refuses on the BQ25622 floor-one
capstone (PMID pad 17), while respecting FR's already-routed copper?

**Verdict: NO — for this refusal.** KRT guide-corridor residual routing is
*mechanically* sound (locks respected, corridor steers A\*, runs <1 s) but
cannot close a refusal that is **clearance-bound geometry**, not routing-order
congestion. The BQ25622 PMID-17 residual is the former.

## Why (measured root cause)

PMID pad 17 of U1 (147.373, 104.587) must exit north toward its companion C1
PMID pad. The only opening is between two FR-committed vias — **VBUS via (right
edge x=147.272)** and **SW via (left edge x=147.472)** — a **0.200 mm clear
copper-to-copper gap**. At the board's 0.2/0.2 mm netclass rule, even a
zero-width conductor needs 0.4 mm there; a 0.1 mm track needs clearance ≤
0.05 mm. The exit is **~4× too tight** for the smallest practical conductor at
fab rules — which is exactly why Freerouting refuses it. A guide corridor only
biases A\*'s path; it cannot shrink clearance, so it has zero leverage on a
clearance-bound refusal.

## The three variants (FR floor = 1 unconnected, copper DRC-clean)

| variant | rule | result |
|---|---|---|
| A straight PMID17→C1 | 0.2/0.2 | KRT FAILED — its own diagnosis: "boxed in by static obstacles … not congestion … no rippable blockers" |
| B west detour | 0.2/0.2 | FAILED identically (detour hits BTST copper) |
| C narrow HDI | 0.1 track / 0.075 clr | KRT forced a path (dropped to In1.Cu) but produced **2 unconnected + 39 DRC errors incl. PMID↔GND shorts** — not a real closure |

## What this DID validate

- **The locked-copper fix is load-bearing and works.** KRT kept all 48 FR
  non-PMID segments + 45 vias (93 `(locked yes)` blocks) intact and **ripped
  nothing** — the "no rippable blockers" in variant A is KRT correctly seeing
  the VBUS/SW vias as immovable obstacles (only possible because it now parses
  `(locked yes)`; pre-fix it would have been blind to them).
- **The signal points back at placement/fanout**, consistent with the
  program's "loose placement is the named root cause" thesis: the only ways to
  close PMID-17 change the INPUT, never the router — widen the VBUS+SW fanout
  pinch to ≥0.6 mm, place an under-pad PMID escape via inside pad 17 *before*
  FR routes, or declare a true HDI rule (≤0.05 mm clr + 0.1 mm track).

## Artifacts

- `kicad_mcp/kicad_mcp/autorouter/residual_route.py` (committed) — reusable
  helpers: `add_guide_corridor` / `remove_guide_corridors` (User-layer
  `gr_line` polyline KRT stitches into a guide path) and `lock_routed_copper`
  (inserts `(locked yes)` between `(layer …)` and `(net …)`; excludes named
  nets). Kept for future residual attempts *after* a fanout/placement fix —
  the mechanism is sound; only this board's geometry defeats it.
- `kicad_mcp/scratch/exp_residual_guide_20260613.py` + `scratch/
  residual_guide_20260613/results.json` (gitignored scratch) — the experiment
  and per-variant KRT logs.

**Bottom line:** guide-corridor residual routing is a viable tool for
*congestion*-class FR refusals, not *clearance*-class ones. PMID-17 is
clearance-class; close it upstream in placement/fanout (the #1 mainline), not
with a router.
