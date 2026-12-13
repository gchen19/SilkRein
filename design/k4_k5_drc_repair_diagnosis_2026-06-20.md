# K4/K5 — diagnosing KRT's DRC gap before building repair passes (2026-06-20)

Acts on the N3 finding (KRT-routed kit_n3 is DRC-dirtier than FR). Before building
the K4/K5 repair passes, I measured *what* the gap actually is — and the result
reframes how much K4/K5 can buy.

## Fair re-measurement (refilled + cosmetic-suppressed)
The headline "1054 vs 347 DRC" was **unfair**: the KRT board wasn't zone-refilled
(KiCad fill is subtractive — refill voids around copper) and both boards carry
~330 cosmetic non-routing violations (`lib_footprint_issues` from the uninstalled
kit-dev footprint lib, `text_height`, silk). After refilling both and suppressing
the cosmetic classes, the **real routing** defects are:

| kit_n3 @ fine rules | real routing defects | unconnected | breakdown |
|---|---|---|---|
| FR-only | **17** | 19 | 11 starved_thermal, 4 via_dangling, 2 edge |
| KRT (clearance 0.15) | **235** | 26 | **133 clearance**, **86 via_dangling**, 13 thermal, 3 track |
| KRT (clearance 0.25) | **96** | **79** | 6 clearance, **76 via_dangling**, 13 thermal, 1 track |

## Two distinct defect classes — and what each costs to fix
1. **133 clearance violations = a tunable margin/grid artifact, NOT shove.** Every
   one is a near-miss (actual 0.164–0.197 vs the 0.2 mm DRC default). KRT routed
   to the fixture netclass (0.15) on a 0.1 mm grid; DRC enforces 0.2. Re-routing
   at clearance 0.25 collapses them 133→6 — **but trades 53 more unrouted nets**
   (26→79) and +126 s. So clearance is tunable, *not free*: it trades against
   completion. (FR sidesteps this with `pad_dsn_clearances` margin + its own
   router; KRT has no equivalent margin knob wired into the cooperative path.)
2. **~80 via_dangling = the persistent, clearance-independent core defect.** Vias
   with copper on ≤1 layer (unused fanout escapes / dead-end transitions). They
   survive both clearance settings. KRT's existing `prune_orphan_stubs` does
   **not** touch them — it treats a via as a valid anchor (protects it). This is
   the genuine K4 target. (Parser confirms: of 426 vias, ~112 have copper on ≤1
   layer; 11 fully floating, 101 on exactly one layer.)

## What K4/K5 can — and can't — buy
- **K4 (dangling-via prune)** would remove the ~80 via_dangling. Best case:
  - at clearance 0.25: 96 → ~20 real defects, but **79 unconnected** (bad);
  - at clearance 0.15: 235 → ~149 real defects (clearance-dominated), 26 unconn.
- **Neither path reaches FR's 17 real / 19 unconnected.** KRT sits on a
  worse completion-vs-cleanliness frontier than FR on this board: you can buy
  clean clearance only by sacrificing completion, and dangling-via repair doesn't
  change that trade. **K4/K5 improve KRT's output but do not make it competitive
  with FR for bulk routing on kit_n3.**

## Implication for the strategy
This *cements* the N3 conclusion rather than overturning it: **FR stays the
production full-board router.** K4/K5 are still worth building **for KRT's own
roles** — the fine-pitch-escape pass (`fanout_then_krt`) and diagnosis produce
cleaner copper with a dangling-via prune — but they are **not** a path to KRT
replacing FR on completion. The clearance/completion frontier, not via litter, is
the wall, and it's the same shove-hard problem the strategy doc already flagged.

## K4 built + tested → the prune is the WRONG TOOL (the deciding result)
Built `prune_dangling_vias.py` (connectivity-model-aware, same one-model gate as
`prune_orphan_stubs`: remove a dangling via + its feeding stub only if the
pad-reachability partition is unchanged and the orphan count doesn't worsen).
Preserved as `renders/router_comparison-2026-06-20/k4_prune_dangling_vias.py`
(not shipped to the KRT submodule — see why below).

On the KRT-routed kit_n3 board:
- The safe gate accepted only **14 of 86** dangling vias for removal.
- Applying it was **net-neutral-to-harmful**: via_dangling 86→73 but
  **track_dangling 3→15** (removing the vias exposed dangling track ends), real
  routing defects 235→231. No improvement.

**Why — the dangling vias are incomplete-route symptoms, not litter.** Of the 102
nets carrying a dangling via, **87 are unrouted/incomplete** and only 15 are fully
connected. ~85% of the via_dangling defects are where KRT *gave up mid-route* — the
via is the stub of an unfinished connection. A prune can't fix an unfinished
route; removing the via just turns `via_dangling` into `track_dangling` (or an
unconnected pad). Only the ~15 connected-net cases are true litter, and even those
didn't remove cleanly (the gate's `find_net_orphans` model under-counts vs KiCad's
`track_dangling` DRC).

## Conclusion
**K4/K5 repair passes cannot close KRT's DRC gap — the gap is a routing-COMPLETION
gap, not a litter gap.** KRT's `via_dangling`/`clearance` defects are dominated by
(a) incomplete routes (85% of dangling vias) and (b) the clearance/completion
frontier — both are the hard routing problem, not something a deterministic
repair pass addresses. The honest result: **don't ship a dangling-via prune as a
"repair" — it regresses track_dangling and leaves the real defects untouched.**

This thoroughly cements the strategic picture:
- **FR stays the production full-board router** — at fat *and* fine rules.
- **KRT's leverage is its narrow wins** (fine-pitch escape via `fanout_then_krt`
  feeding KRT's own routing; `diagnose_routability` → placement). Not completion,
  not bulk, not FR replacement, and **not repairable into competitiveness**.
- The only thing that would move KRT's completion quality is **better routing**
  (more iterations / finer grid / negotiated-congestion planner = K6) — a large
  Rust bet the evidence still doesn't justify.
