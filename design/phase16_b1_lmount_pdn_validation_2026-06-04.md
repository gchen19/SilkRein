# Phase 16 B1 + B2 — decap mounting inductance vs the PDN oracle (validation + NO-GO)

**Status: DONE (validation slice). No placement change shipped — by design.**
B1 wired L_mount into the PDN oracle and refuted a scalar proxy; B2 then trialed
the decap-placement objective itself and found deterministic tiering a NO-GO (the
compact proximity snap is already near-optimal). See the B2 section at the end.
Off `phase16-electrical-placement-kickoff`. B1's job (per the kickoff) is to wire
placement-dependent mounting inductance `L_mount` into the analytic PDN cap model
and **run the proxy-vs-oracle ρ gate before any decap-placement objective is
written**. Thread C/RUDY nearly shipped in Phase 15 on a plausible-but-unvalidated
proxy; B1 applies the same gate to the PDN side.

> **Correction, 2026-12-18 (#285).** The ρ table and the peak heights below were
> read off an 80-point-per-decade grid. The peak is a sharp anti-resonance, so
> its sampled height was mostly where the grid fell. With peaks refined (and,
> the same to three digits, on a 100 000-per-decade sweep) the 80 placements
> read ρ = **0.93** parallel L, 0.79 sum, 0.71 HF-cap, 0.71 max √(L/C), 0.33
> max L. So conclusion 2 is wrong: the parallel effective L does rank the
> oracle. The B2 finding holds to within 2 %: all-near is the floor on three of
> the four test banks, and on the 2-cap bank the radial stack is 1.6 % lower.
> The five-fixture placement trial was not re-run.

## What was built

- `ac_pdn.mounting_loop_inductance(pin_to_cap_mm, cap_to_via_mm, *,
  plane_depth_mm, trace_width_mm, via_radius_mm, n_return_vias)` — closed-form
  loop inductance: a horizontal trace-over-plane term `μ₀·h·ℓ/w` (the
  placement-sensitive part) + a via-to-plane partial-inductance term. Monotone in
  distance and in plane depth (a 2-layer return is ~8× a 4-layer inner plane).
- `ac_pdn.mounted_cap_esl(package, …)` — `ESL_body + L_mount`.
- `analyze_ac_pdn(cap_geometry={ref: {pin_to_cap_mm, cap_to_via_mm, …}})` — folds
  each cap's `L_mount` into its branch ESL on a routed board. Default `None` ⇒
  package-only ESL, byte-identical to before. A `cap_models` esl override still
  wins.

## The measurement (80 seeded independent placements, 3-cap bank
100 nF/0402 + 1 µF/0603 + 10 µF/0805 + plane + VRM, 100 kHz–500 MHz)

| proxy (scalar reduction of L_mount) | Spearman ρ vs oracle peak \|Z\| |
|---|---|
| parallel effective L | **+0.12** |
| sum L | +0.13 |
| max L | +0.02 |
| HF-cap L | +0.09 |
| max √(L/C) | +0.09 |

Acid test (coordinated): peak |Z| **near (0.5 mm) = 18 Ω vs far (8 mm) = 130 Ω**
(7×, near lower). Single-cap: peak rises monotonically with distance.
Analytic oracle cost: **~136 µs/eval**.

## Conclusion

1. **The physics is real and correctly wired.** L_mount strongly and correctly
   moves the PDN oracle — a tight decap bank beats a loose one by 7×, and a
   single cap's peak |Z| is monotone in its loop. ✅
2. **A scalar L_mount proxy is REFUTED** as a placement objective (best ρ ≈ 0.13,
   far below a ship-worthy ~0.7). The peak |Z| is an **anti-resonance** whose
   frequency *moves* with L (177 MHz near → 96 MHz far) and whose magnitude is
   not a function of total/parallel/max loop inductance. "Minimise total loop
   inductance" would have been a RUDY — killed here before it shipped. ❌
3. **Use the analytic oracle directly.** Because `analyze_pdn_impedance` is itself
   cheap (~100 µs), B2 does **not** need a scalar proxy: its decap-placement
   objective should evaluate the analytic peak |Z| (with `L_mount` folded into
   each cap's ESL) per candidate placement. The geometric proxy's only job is to
   make that evaluation placement-aware, which it now does.

These are encoded as a durable, re-runnable gate in
`tests/test_loop_inductance_pdn.py` (the ρ-refutation is asserted `< 0.5`, so a
future better proxy clearing it is a deliberate signal to revisit).

## Caveats / remaining validation

- **openEMS cross-check not yet run.** The analytic-PDN-with-L_mount has been
  validated against itself (responds correctly), but not against the full-wave
  field oracle. The closed-form trace-over-plane magnitude likely *over*-estimates
  L_mount for wide power traces (narrow `trace_width_mm` default); openEMS on a
  handful of cases would calibrate the constant. **The sign/monotonicity (what
  B2's ranking needs) is right regardless of the constant** — calibration only
  shifts absolute |Z|, not the placement ordering. Do the openEMS calibration
  with/before B2, never in the loop.

## B2 (the placement objective) — measured, and it's a NO-GO for deterministic tiering

B2 implemented the obvious objective (HF-closest **tiering**: stack an IC's decaps
radially, smallest/HF cap nearest the pin, + power-pad-toward-IC orientation) and
ran it against the oracle. **The oracle rejected it.**

A direct placement trial (`place_board(decap_pdn=True)` vs the proximity snap,
peak |Z| via the L_mount → analytic-PDN pipeline) across 5 fixtures:

| fixture | baseline peak | tiered-stack peak | verdict |
|---|---|---|---|
| 3-cap (bulk-first spec order) | 31.9 Ω | 21.6 Ω | −32 % (a fluke — see below) |
| 3-cap (HF-first spec order) | 19.2 Ω | 21.6 Ω | **+12 % worse** |
| 2-cap | 38.1 Ω | 50.8 Ω | **+33 % worse** |
| 4-cap | 32.2 Ω | 39.1 Ω | **+22 % worse** |
| all-HF (3×100 nF) | 21.8 Ω | 57.5 Ω | **+164 % worse** |

The lone "win" was a fluke of the baseline's arbitrary cap ordering, not the
tiering principle. **Why tiering loses:** a radial stack *spreads* the bank —
later slots land at 7–13 mm, raising those caps' L_mount — whereas the reliable
lever (B1) is keeping *every* decap close. Measuring distance profiles directly,
**"all-near" (every cap at minimal distance) is the PDN floor in every bank — no
spread arrangement beats it** — and "compact tight cluster" isn't even reliably ≤
"spread" (the 2-cap case inverts, an anti-resonance). So there is no monotone
geometric tiering rule.

**Conclusion.** The existing compact proximity snap (`_snap_decouplers`, all caps
at `decoupler_proximity_mm`) already targets the PDN-optimal "every decap close",
so the deterministic tiering objective has nothing to add and the harmful
spread-stack was **reverted** (no `decap_pdn` lever ships). The refutation is
pinned by `test_loop_inductance_pdn.py::test_all_near_is_the_pdn_floor_no_tiering_gain`.

**If B2 is pursued later**, the only viable form is an *oracle-arbitrated compact
packing*: keep the bank tight (legalize-in-the-loop, the proximity snap's regime),
use `analyze_pdn_impedance` (~100 µs) to choose ordering/orientation among
*compact* candidates, and floor it at the baseline so it is never worse. The
marginal gain over the already-compact baseline lives in the anti-resonance noise,
so it needs the oracle as arbiter — never a scalar or a fixed geometric rule.
openEMS calibration of the L_mount constant (sign-invariant) remains the only
outstanding cross-check.
