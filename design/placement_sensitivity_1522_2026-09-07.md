# Placement sensitivity to a small footprint change (SR-1522)

**2026-09-07.** SR-1463 corrects the `LQFN-40_RVF` land — pads move 0.30 mm outward
on every side, so U1's courtyard grows 0.6 × 0.6 mm. That change is small, local
and provably correct; the placement response was a whole-board reshuffle that
tripped three placement gates several steps downstream. SR-1522 asks whether that
is a tps546c23 quirk or a corpus-wide property.

**It is corpus-wide.**

Harness: `kicad_mcp/scripts/placement_sensitivity.py`.

## Null control first

Same spec, same land, built twice: **max displacement 0.000 mm** on every board
tried. The placer is deterministic, so every millimetre below is caused by the
0.6 mm change and nothing else. Without this the survey would be measuring
run-to-run noise. It is gated per-PR in
`tests/test_placer_determinism_1522.py`.

## One IC's land grown 0.6 mm — the SR-1463 analogue

| board | parts | >0.5 mm | >2 mm | max mm | footprint |
|---|--:|--:|--:|--:|---|
| tps65263 | 31 | 30 | **25** | **30.60** | QFN-32 |
| tps546c23 | 18 | 18 | 16 | 27.70 | LQFN-40_RVF |
| tps59124 | 24 | 24 | 21 | 23.79 | QFN-24 |
| adp5052 | 34 | 30 | 3 | 22.71 | QFN-48 |
| tps7h4012 | 15 | 11 | 2 | 14.55 | HTSSOP-44 |
| lmr33630 | 10 | 10 | 6 | 4.79 | SOIC-8-EP |
| mcu_decoupling_congestion | 17 | 1 | 0 | 1.12 | QFN-32 |
| lm2662 | 4 | 0 | 0 | 0.50 | SOIC-8 |

6 of 8 boards move a part >2 mm; 5 of 8 move one >10 mm; median max displacement
**18.63 mm**. **tps546c23 is not special and not even the worst** — `tps65263`
reshuffles harder.

The two calm boards are the useful counterexamples: `mcu_decoupling_congestion`
(1.12 mm) and `lm2662` (0.50 mm) absorb the same perturbation. Both are
low-density relative to their outline, which is the obvious hypothesis for what
protects them — **untested**.

## Second arm, deliberately not pooled

On 13 boards the largest *catalogued* land is a passive (the IC's land is
registered at runtime, not in `FOOTPRINT_CATALOG`), so the perturbation grows
**every instance** of that package — a much larger input change than SR-1463's.
Reported separately: 4/13 move a part >2 mm, median max 1.11 mm.

## Caveat on magnitude

The harness drives `build_pcb(place_board=True, refine=True)` — no recipe, no
`refine_seed=5` — which is **not** the `build_project` path the three gates use,
and is far cheaper (sub-second per board against ~14 min per gate). Absolute
millimetres here are therefore not comparable with the gates' thresholds or with
the figures in SR-1522's body; the instrument is consistent *across boards*, which
is what a general-vs-specific question needs. Confirming two or three rows on the
`build_project` path would tighten it.

## Consequence

Nudging tps546c23 until its `< 5.0 mm` gate goes green would treat one symptom of
a property the whole corpus has. The durable options are a placement objective
that is stable under small courtyard changes, or gates that assert the *property*
(input caps seated near the VIN pin) in a form that survives a re-basin.
Refs SR-1463, SR-1275, SR-1009.
