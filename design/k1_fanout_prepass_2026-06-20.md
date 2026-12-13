# K1 — fanout-first pre-pass: implementation + re-measurement (2026-06-20)

Builds the highest-leverage KRT change from
`design/krt_autorouter_strategy_2026-06-20.md` §K1: escape fine-pitch pads with
KRT's dogbone fanout, lock that copper, and let Freerouting route the
*coarsened* board. This doc records what was built and the honest re-measurement
that is the **A-vs-B gate** (cooperative-augment vs FR-replacement).

## What was built
- **`kicad_mcp/autorouter/fanout_prepass.py`** — runs KRT's `qfp_dogbone_fanout`
  via subprocess, diffs the new escape copper by UUID, and returns it two ways:
  - `FixedWire`/`FixedVia` for the proven DSN `(type fix)` injection path (so FR
    *keeps* the escape copper instead of ripping it — exported board copper comes
    through as `(type route)` = rippable, which is why a naïve "fanout then
    export" fails);
  - `FanoutCopper` with **exact** geometry (size/drill/layers) for stamping the
    final board — the generic `stamp_fixed_wiring` hardcodes 0.6/0.3 F.Cu/B.Cu
    vias, which would mislocate a dogbone.
- **Design-rule awareness** (`board_design_rules`): via/track geometry defaults
  to the board's `Default` netclass. *Measured necessity:* a hardcoded 0.4/0.2
  dogbone via tripped bq25622's 0.6/0.3 netclass min-hole/via/track rules → **18
  phantom DRC errors**. Deriving from the netclass removed all 18.
- **Keep-out awareness** (`keepout_disallowed_nets`): nets a `.kicad_dru`
  `disallow track via` rule bars are auto-excluded from the fanout. *Measured
  necessity:* bq25622's `ko_L1_SDA`/`ko_L1_SCL` keep-outs → 2 `items_not_allowed`
  errors from escape vias landing in the forbidden zone; exclusion removed both.
- **`orchestrator.autoroute(..., fanout_prepass=True, fanout_options=...)`** —
  the as-specified-in-the-doc variant (fanout → **FR**). Default-off,
  byte-identical when off. Runs the pre-pass before DSN export, merges its
  `(type fix)` copper into the existing injection, stamps exact geometry after
  `import_ses`. *Kept as the FR baseline; the measurement below shows it does not
  pay off — see `fanout_then_krt`.*
- **`fanout_prepass.fanout_then_krt(pcb, out_pcb, ...)`** — the variant the
  evidence demands (fanout → **KRT**): stamp the locked escape copper, then KRT
  routes outward from the via landings. This is the configuration that banks the
  dogbone win (kit 96→145 nets). *Defaults the KRT grid to route.py's own
  0.1 mm / 3-ripup rather than `route_pcb`'s 0.05 mm / 8 — the finer grid is ~4×
  slower and times out a 1095-net board.*

Self-tested: rule derivation, keep-out detection, fanout geometry, and the
parse→stamp roundtrip all pass.

## Re-measurement — the gate (`route → refill → check_connected → DRC`)
Honest full loop (zones refilled — on a 4-layer board most connectivity is
realized through planes, so an unfilled board reads as massively unconnected).

### bq25622 (24-pin QFN + EP charger; canonical head-to-head)
| Rules | Variant | unrouted nets | DRC viol | dogbones |
|---|---|---|---|---|
| fat (netclass) | FR-only | 6 | 1 | — |
| fat (netclass) | fanout+FR | 6 | 4 | 3 |
| fine 0.15/0.15 | FR-only | 6 | 1 | — |
| fine 0.15/0.15 | fanout+FR | 6 | 6 | 5 |

**bq25622 is escape-insensitive at every rule size.** Its 6 unrouted residuals
are the **high-current power nets** (VBUS/PMID/SW/SYS/BAT) that are meant to be
*plane*-connected, not track-routed — fanout escapes *signal* pads, which FR
already routes by other means, so the escape vias end up **dangling**
(`via_dangling` is exactly the K1-added DRC). This is the doc's thesis made
concrete: *the binding constraint here is not pad-escape, so removing it doesn't
help.* It also shows K1 must not be applied blindly — on an escape-insensitive
board it is pure overhead. (A natural follow-up: drop an escape via when FR
doesn't pick it up on the inner layer — "use-it-or-lose-it" pruning.)

### kit-dev-coldfire-xilinx_5213 (160 parts, 1095 nets, fine-pitch U102+U301)
The canonical K1 board (KRT's own 121→184 dogbone win). 76 dogbones placed.

**The decisive result — the fanout's value is router-specific.** Routing the same
escaped board with each engine:

| router (same board, ± fanout) | rules | result |
|---|---|---|
| **KRT**-only | default | 120 nets routed / **89 unrouted** |
| **KRT** from fanout (`fanout_then_krt`) | default | **174 routed / 35 unrouted (−54)** ✓ |
| FR-only | default | completes; DRC 346 / unconn 18 |
| FR from fanout | default | completes; DRC 408 / unconn 63 (worse) ✗ |
| FR-only | fine 0.15/0.15 | completes; DRC 347 / unconn 19 |
| FR from fanout | fine 0.15/0.15 | **TIMES OUT at 600 s** ✗✗ |

(Net counts via KRT `check_connected` — full-connectivity nets. route.py's
single-ended `JSON_SUMMARY` tells the same story: 96→145 routed.)

The dogbone fanout **dramatically helps KRT** (+49 nets, reproducing the doc's
121→184), because KRT's grid A\* **routes outward from the inner-layer escape
vias** — the fanout removes the pad-pitch obstacle KRT was stuck on. But handed
the *same* locked escape copper, **Freerouting gets worse, not better**: at fat
rules it congests (DRC 346→408), and at fine 0.15/0.15 rules the extra locked
copper makes its search so much harder that it **times out** (no result in 600 s
vs a clean completion FR-only). FR does not pick up nets from pre-placed
inner-layer vias the way KRT does. (The default-rules FR DRC counts are noisy —
kit ships no project, so DRC runs against KiCad defaults — but the *direction* is
unambiguous, and the fine-rules timeout is decisive.)

## Interpretation
- The **mechanism is proven correct**: FR keeps the `(type fix)` escape copper,
  the exact geometry lands on the final board (locked), and — once geometry is
  netclass-derived and keep-outs respected — the escape copper is DRC-clean.
- **The fanout is real, but its payoff is KRT-router-specific.** K1 as the
  strategy doc specified it — *"KRT escapes the pads, FR routes the coarsened
  board"* — does **not** hold on the evidence: FR does not exploit pre-placed
  escape vias. The +49-net win is **fanout → KRT**, not **fanout → FR**.
- **This reshapes the cooperative model.** The right pairing is *KRT fanout +
  **KRT** routes the escaped fine-pitch nets* (FR still routes the bulk/coarse
  nets it's strong at), not *KRT fanout + FR routes everything*. That is a
  cooperative *division of labor by net class*, and it is the configuration that
  actually banks the dogbone win. cooperative.py already has the FR-bulk +
  KRT-finish skeleton; K1's escape copper should feed **KRT's** finish pass.
- **Escape-sensitivity gates application.** bq25622 (power-plane-bound) shows
  zero gain at any rule size — K1 must only fire on boards with genuine
  fine-pitch escape pressure (a cheap pre-check: does fanout place dogbones that
  the router otherwise can't escape?), or it is pure `via_dangling` overhead.

## Bottom line for the strategy doc
K1's *mechanism* is built and correct, but its *specified wiring* (fanout → FR)
is **refuted** — the dogbone win is KRT-router-specific. The committed
cooperative model should be updated: **KRT fanout + KRT routes the escaped
fine-pitch nets; FR routes the bulk.** The `fanout_then_krt` path implements
this; the next step is to fold it into `cooperative.py` as a *net-class* split
(escaped fine-pitch nets → KRT, the rest → FR) rather than the current
whole-board FR-then-KRT-finish. The K6 (FR-replacement) gate is **not** advanced
by this result: FR is still the better *bulk* router; what changed is that KRT —
not FR — must consume the fanout.

## Files
- `kicad_mcp/autorouter/fanout_prepass.py` (new: `generate_fanout`,
  `board_design_rules`, `keepout_disallowed_nets`, `stamp_fanout`,
  `fanout_then_krt`), `orchestrator.py` (the fanout→FR hook)
- `renders/router_comparison-2026-06-20/bench_k1.py` (honest-loop bench)
- `renders/router_comparison-2026-06-20/make_fine_rules.py` (fine-rules variant)
- `renders/router_comparison-2026-06-20/k1_{1,2}_*.png` (escape-copper renders)
- `renders/router_comparison-2026-06-20/k1_boards/` (routed outputs + summary)
