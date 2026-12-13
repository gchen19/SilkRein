# N1+N2 — net-class cooperative route + escape-sensitivity gate (2026-06-20)

Follows the K1 finding (`design/k1_fanout_prepass_2026-06-20.md`): the dogbone
fanout's completion win is *KRT-router-specific*, so the cooperative model should
split **by net class** — KRT owns the fine-pitch escaped nets, FR routes the bulk
— rather than the FR-first "FR routes everything, KRT finishes residuals" policy.

## What was built
- **N1 — `cooperative.cooperative_route_netclass`**. Pipeline:
  1. **Fanout + fine-pitch net identification** (`generate_fanout` → the nets of
     the escaped pads).
  2. **KRT routes the fine-pitch nets** (`fanout_then_krt`).
  3. **FR routes the bulk** with the KRT fine-pitch copper **locked**: the DSN
     export turns `(locked yes)` → `(type fix)` so FR routes *around* it (never
     *from* escape vias — the failure mode that sank fanout→FR), and KiCad's SES
     import **preserves locked tracks**, so the exact KRT geometry (inner-layer
     via spans included) lands on the final board natively — no per-segment
     fixed-wire injection, no re-stamp. *(Verified empirically: locked copper
     survives the FR round-trip — 22/22 items on a probe board.)*
  4. Optional **KRT finish** on FR's residual (FR+KRT copper locked).
- **N2 — escape-sensitivity gate** (empirical, per-board, not a heuristic):
  - route the fine-pitch nets KRT **with vs without** the fanout; keep whichever
    routes more of them;
  - if KRT routes **zero** fine-pitch nets (escape-insensitive board), **fall
    back** to the FR-first `cooperative_route` — no `via_dangling` overhead.
- **N3 fixture** — `setup_n3_fixture.py` stamps the canonical escape-bound
  kit-dev (160 parts, 1095 nets, fine-pitch U102+U301) with realistic 4-layer
  fine-pitch rules (0.15/0.15, 0.45/0.2 via, valid board minima) so DRC is
  *meaningful* — the K1 kit numbers were connectivity-only (kit ships no project).

## Validation

### bq25622 (escape-insensitive control) — the gate fires correctly
`fine_pitch_nets = [BAT, BTST, PMID]`; KRT routes **0** of them (they're
power-plane nets), so the N2 floor **falls back** to `cooperative_route`
(`stage = no_fp_routed_fell_back:…`). netclass == cooperative — **no harm added**
on a board the split can't help. ✓

### kit_n3 (escape-bound, real fine rules) — the gate selects fanout, KRT wins big
| stage-2 gate | value |
|---|---|
| fine-pitch nets | 101 |
| KRT fp unrouted **without** fanout | 6 |
| KRT fp unrouted **with** fanout | **1** |
| → gate decision | **use fanout** (routes 100/101 fine-pitch nets) |

The N2 gate works exactly as designed: it measured that the fanout routes 100/101
fine-pitch nets (vs 95/101 without) and selected it. This is the K1 win realized
through the productized path, on a board with real rules.

### Stage 3 (FR routes the bulk) — FR times out
KRT routes the 101 fine-pitch nets fast (5 s, 2107 copper items locked). FR then
**times out at 901 s** routing the ~990 bulk nets *around* that locked copper at
0.15/0.15 — even though FR-only completes kit_n3 (the dense locked-copper obstacle
field is what kills it). **FR is the bottleneck for the bulk at fine rules**, the
same FR-at-fine-rules weakness K1 found (fanout→FR fine also timed out).

So the net-class split, *as built with FR-for-bulk*, does not complete on a dense
fine-rules board: KRT does the fine-pitch beautifully, but FR can't finish the
bulk around it in budget.

## The honest conclusion (a course-correction)
Measured all three on kit_n3 with **real fine rules** (the whole point of N3):

| kit_n3 @ fine 0.15/0.15 | connectivity issues | DRC viol | time | completes? |
|---|---|---|---|---|
| **FR-only** | **2** | **347** | slow | **yes — best** |
| net-class (KRT fp + FR bulk) | — | — | >901 s | **no — FR bulk times out** |
| fanout → KRT (whole board) | 16 | 1054 | 49 s | yes, fast but dirty |

**FR-only wins.** With real rules, FR routes kit_n3 with 2 connectivity issues and
347 DRC; KRT (even fanout-boosted, whole-board) is 8× worse on connectivity (16)
and 3× worse on DRC (1054), and the net-class split doesn't complete at all (FR
can't route the bulk around 2107 locked KRT items in budget).

This **walks back the K1 enthusiasm**: the K1 "win" (fanout→KRT 89→35 unrouted)
was **KRT-relative** — the fanout genuinely helps *KRT's own* routing — but KRT,
even boosted, is dirtier and worse-connected than FR. I never directly compared
fanout→KRT against FR *on the same metric at the same rules* until now; doing so
says **the strategy doc's premise holds even at fine rules: FR is the better
full-board router.**

### What this means for the strategy
- **Keep FR as the production full-board router** — including at fine rules. The
  net-class split is *not* a completion win on this evidence; it's net-negative
  (doesn't complete, and KRT's half is DRC-dirty).
- **KRT's real value stays where K1/diagnosis put it:** the *narrow* fine-pitch
  escape sub-problem and `diagnose_routability` → placement feedback — **not**
  bulk completion and not as an FR replacement. The K6 gate is **not** advanced.
- **The N2 gate is still the right instrument** and works (correct fallback on
  bq, correct fanout selection on kit) — it just now also needs to gate on
  *"does KRT's result beat FR-only?"*, and on this board the answer is no.
- **If KRT is ever to compete on completion, K4/K5 (de-loop / via-defect repair)
  are prerequisite** — the 1054 vs 347 DRC gap is KRT's copper quality, exactly
  the repair backlog. Until that closes, KRT-for-bulk is off the table.

### Honest caveat
This is **one** escape-bound board (kit_n3). FR is strong here. A different
fine-pitch-dense board could shift the balance — but the burden of proof is now
on finding one where KRT-with-fanout *beats FR-only end-to-end*, not just beats
KRT-only. On current evidence, it doesn't.

## Status
N1+N2 **built and regression-clean** (41 non-FR autorouter tests pass); the N2
gate is **validated** (correct fallback on bq, correct fanout selection on kit —
100/101 fine-pitch nets). But the N3 measurement says the net-class split is **not
a completion win**: FR-only beats it on the one escape-bound board with real
rules. The build stands as a correct, gated tool; the *recommendation* is to keep
FR as the production router and hold KRT to the fine-pitch-escape / diagnosis role
(K1) until its DRC quality (K4/K5) closes. This is an honest negative — the kind
the project treats as an instrument, not a finish line.

## Files
- `kicad_mcp/autorouter/cooperative.py` — `cooperative_route_netclass`, `_fine_pitch_nets`, `_fp_unrouted`
- `kicad_mcp/autorouter/fanout_prepass.py` — `fanout_then_krt` (reused)
- `renders/router_comparison-2026-06-20/setup_n3_fixture.py`, `bench_netclass.py`, `n3_fixture/`, `n3_boards/`
