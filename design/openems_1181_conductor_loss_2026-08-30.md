# SR-1181 item 2 — what the copper costs, measured against what the laminate costs

**2026-08-30.** Items 1 and 3 of SR-1181 shipped in PR SR-1308: `simulate_ifa` /
`_build_ifa` take `copper_conductivity_s_per_m`, and `loss_model` reports the
conductor side alongside the substrate side. Item 2 was deliberately left with
the issue — it is a solve campaign, not a code change. This is that campaign.

Instrument: `kicad_mcp/scratchpad/ab_1181_conductor_grid.py`, four solves,
~34 min wall total.

## The grid

SR-744's converged 915 MHz coarse fold (arm 73.624 mm, tap arc 5.20 mm, 4 limbs
at 8 mm amplitude, ground 60×90), one rig, one knob at a time:

| | PEC copper | σ = 5.8e7 S/m, t = 35 µm |
|---|---|---|
| **lossless substrate** | `pec_lossless` | `cu_lossless` |
| **tan δ 0.02 (`constant_kappa`)** | `pec_lossy` | `cu_lossy` |

| arm | η_rad | realized gain | directivity | R(res) Ω | \|S11\|(f0) | BW₁₀ | wall |
|---|---|---|---|---|---|---|---|
| `pec_lossless` | **0.9989** | 0.828 dBi | 1.865 | 38.867 | −6.75 dB | 29.28 MHz | 508 s |
| `pec_lossy` | **0.8702** | 0.390 dBi | 1.863 | 42.639 | −7.41 dB | 34.77 MHz | 573 s |
| `cu_lossless` | **0.9604** | 0.678 dBi | 1.865 | 40.502 | −6.83 dB | 31.11 MHz | 566 s |
| `cu_lossy` | **0.8393** | 0.245 dBi | 1.863 | 42.341 | −7.47 dB | 34.77 MHz | 384 s |

**The two PEC cells are a control, not new data.** SR-593 measured them on this
exact geometry; the script asserts they reproduce rather than printing them for
a reader to eyeball:

| | SR-593 | this run | Δ |
|---|---|---|---|
| `pec_lossless` η_rad | 0.99871 | 0.99885 | +0.00014 |
| `pec_lossless` gain | 0.827 | 0.828 | +0.001 |
| `pec_lossless` R | 38.859 | 38.867 | +0.008 |
| `pec_lossy` η_rad | 0.86998 | 0.87021 | +0.00023 |
| `pec_lossy` gain | 0.389 | 0.390 | +0.001 |
| `pec_lossy` R | 42.641 | 42.639 | −0.002 |

`CONTROL vs SR-593: REPRODUCES`. So the σ arms are measuring copper, not drift.

The knob is also verified to have *acted*, per arm, by reading
`loss_model.pec_conductor` back off the result — a silently-ignored parameter
would otherwise look exactly like "conductor loss is negligible."

## 1. The issue's stated expectation was wrong, and the direction matters

SR-1181 predicted copper would be the **larger** term, reasoning from the shipped
coupon's closed form (α_c 6.51 vs α_d 2.98 dB/m at 1 GHz — conductor loss is
the bigger one down there) plus the small radiation resistance of a sub-GHz
meander. Measured on the antenna:

```
substrate alone  (pec_lossless -> pec_lossy)   -12.86 points of eta_rad
conductor alone  (pec_lossless -> cu_lossless)  -3.85 points
both             (pec_lossless -> cu_lossy)    -15.96 points
superposition residue (singles - both)          -0.76 points
```

**The laminate dominates the copper better than 3:1** on this antenna. The
coupon intuition does not transfer: a 50 Ω microstrip coupon concentrates its
current in a narrow trace over a thin dielectric, while the IFA's arm radiates
— most of the stored energy is in air and in the substrate under a much larger
effective area, so the dielectric term scales up and the conductor term does
not scale with it.

That does not make the conductor term negligible. **3.85 points of η_rad is
0.15 dB of realized gain**, and the two together take the fold from 0.828 to
0.245 dBi — **0.58 dB**, on a board whose whole margin at the SR-767 bar is
about 1 dB.

The **−0.76 point superposition residue** is the expected sign: η_rad =
R_rad/(R_rad + R_d + R_c) is a ratio, so two loss terms together cost slightly
less than the sum of the two measured separately. Attribution by subtraction is
therefore approximate at the ~0.8-point level — quote the corners, not the
difference of differences.

## 2. Loss improves the match here too — now confirmed for copper

SR-1182 established this for the substrate. The conductor half runs the same way,
smaller:

| arm | R(res) Ω | mismatch η | \|S11\|(f0) |
|---|---|---|---|
| `pec_lossless` | 38.867 | 0.78855 | −6.75 dB |
| `cu_lossless` | 40.502 | 0.79240 | −6.83 dB |
| `pec_lossy` | 42.639 | 0.81864 | −7.41 dB |
| `cu_lossy` | 42.341 | 0.82095 | −7.47 dB |

Series loss resistance walks R **toward** the 50 Ω port on this under-matched
antenna, so every loss term makes the graded |S11| **better**, and the −10 dB
bandwidth widens with it (29.28 → 34.77 MHz). Directivity is flat across all
four arms (1.865 → 1.863): **loss burns power, it does not reshape the
pattern** — the SR-593 finding, reproduced with a second loss mechanism.

## 3. What this means for the SR-767 gate — a bounded follow-up, not a scramble

The gate carries `RECIPE_DEFAULTS["loss_tangent"] = "stackup"` since SR-1182 but
has **no** conductivity key, so every verdict on record is still graded on PEC
copper. The honest size of that gap, from the table above:

* on the **graded quantity** (in-band |S11|): **0.08 dB** (−6.75 → −6.83).
  SR-1182's substrate change moved it 0.61 dB. So this is a real bias in the
  same direction — a PEC gate is *pessimistic* about an under-matched
  antenna's match — but roughly 8× smaller.
* on **η_rad**, which the gate reports but does not grade: **3.85 points**.

Cost is not the obstacle: `AddConductingSheet` is a property swap on conductors
already being created, and the σ arms here ran at 566 s and 384 s against the
PEC arms' 508 s and 573 s — inside the run-to-run spread on a loaded box.

Filed separately rather than folded in here, because it is a default change
that turns every recorded verdict stale (the SR-1182 blast radius, again) and
deserves its own measurement on a board near the bar (**SR-1345**) — this one
refuses on both arms and cannot show a verdict flip.

## 4. The one confounder in this table

Three arms resonate at 887.55 MHz; `cu_lossy` lands at 885.72 MHz — one sweep
bin lower (bin ≈ 1.83 MHz at `band_span=0.45`, `n_band=451`). Far-field metrics
are read at f0 = 915 MHz for all four, so `cu_lossy`'s pattern is sampled 1.83
MHz further from its own resonance than the others'. That is SR-1183's confounder
in miniature. It is small — the three co-resonant arms carry the substrate and
conductor attributions on their own, and `cu_lossy` only enters the
superposition residue — but the residue is the number it could move, so do not
read −0.76 as exact.

## What did NOT change

The `simulate_ifa` / `simulate_ports` default is still PEC
(`copper_conductivity_s_per_m=None`). Every antenna result that does not pass σ
still reports an η_rad that is an upper bound, now by a **measured** 3.85 points
on this class of board rather than an unquantified one. `loss_model.caveat`
says so per run, and since SR-1308 the substrate and conductor halves compose
instead of one clobbering the other.

## Follow-up (SR-1345, 2026-09-06): the gate grades σ = 5.8e7 by default

Decided and shipped as the conductor half of SR-1182:

* `RECIPE_DEFAULTS["copper_conductivity_s_per_m"] = 5.8e7` (annealed copper,
  `DEFAULT_COPPER_CONDUCTIVITY_S_PER_M`). It is a **constant**, not a
  `"stackup"` sentinel: a `.kicad_pcb` stackup declares copper *thickness*
  (which the skin-effect sheet already uses), never conductivity. An explicit
  override, or `None` for a deliberate PEC run, is honoured and forwarded by
  the MCP tool (`openems_antenna_gate(copper_conductivity_s_per_m=…)`).
* The sidecar's `loss_model` records the conductor the solve actually drew —
  `copper_conductivity_s_per_m` and `pec_conductor`, the same two keys the
  IFA rig writes — beside the substrate block, and `caveats` gains a
  conductor line telling which case the verdict is in.
* **Stale rule.** `_loss_model_stale` now compares the recorded conductor
  against the gate's current default (resolved at call time from
  `RECIPE_DEFAULTS`, so the two cannot drift): PEC recorded vs σ now, σ
  recorded vs PEC now, or two different σ (rel. tolerance 1e-6, since the
  value round-trips through JSON) all report `stale` with a reason naming
  both values. A `loss_model` with no conductor key at all — every verdict
  recorded before SR-1345 — was PEC, and reads stale. When both halves are
  stale the substrate reason is the one reported (it is the larger term).
  Stale stays in `warnings`, not `errors`, so fab is prompted, not blocked.
* **Remaining acceptance item:** re-gate on a board within ~0.1 dB of the
  −6 dB bar. The SR-744 fold refuses on both arms and cannot show a flip.
