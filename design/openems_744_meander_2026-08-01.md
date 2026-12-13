# SR-744 — meandered arm for sub-GHz IFAs: the fold works, the counterpoise is the wall

**2026-08-01.** SR-583 slice B shipped a quarter-wave IFA generator that lands
−36 dB at 2.45 GHz. Its named second half was a **meandered** arm for 868/915 MHz,
"where a straight λ/4 (82 mm) rarely fits". This is that geometry, what it
costs, and the honest state of the antenna-level acceptance.

## 1. The fold

`meander_arm_mm(arm_mm, trace_width_mm, n_limbs=, amplitude_mm=)` folds the arm
into a square-wave serpentine that **conserves the unfolded length**:

```
span  = arm_mm − n_limbs × amplitude_mm
pitch = span / n_limbs
gap   = pitch − trace_width          (>= 0.30 mm, SWRA117D's own meander)
```

At 868 MHz on FR4 0.8 mm with a 5 mm height, the synthesized arm is
**62.36 mm**. Folded at `n_limbs=8, amplitude=4 mm`:

| | straight | meandered |
|---|---:|---:|
| arm (electrical) | 62.36 mm | 62.36 mm |
| **linear span** | 62.36 mm | **30.36 mm** (48.7 %) |
| board | 64.96 × 36.30 mm | **40.00 × 40.30 mm** |

The board stops being arm-limited: at 40 mm long it is now sized by the
counterpoise, not the antenna. That is the whole point of the issue.

`n_limbs` is forced even so the arm ends on the baseline it started on; an odd
count leaves the tip a full amplitude off-axis, which is a different antenna
rather than a shorter one. The unfolded length is verified in the tests by
walking the **emitted rectangles**, not by re-evaluating the same formula.

## 2. What the fold costs — measured

Four solves, 868 MHz, same arm, two counterpoise sizes. All four are
`engine_health: decayed`, reached end criteria, no dropped primitives — so
these are physics, not rig artefacts.

| arm | counterpoise | Z_in @868 MHz | η_rad | realized gain |
|---|---|---:|---:|---:|
| straight | 30 × 40 mm | 1.84 − 78.4j Ω | 0.617 | −14.93 dBi |
| **meander** | 30 × 40 mm | 1.72 − 130.8j Ω | **0.267** | **−21.91 dBi** |
| straight | 60 × 90 mm | 1.99 − 22.2j Ω | 0.877 | −7.81 dBi |
| **meander** | 60 × 90 mm | 1.00 − 39.0j Ω | **0.626** | **−13.33 dBi** |

**The fold costs ~6.6 dB of realized gain and roughly halves radiation
efficiency**, consistently at both counterpoise sizes (0.617 → 0.267 and
0.877 → 0.626). That is the price of the 2× span reduction, and it is the
number the issue asked to be measured rather than assumed.

The counterpoise matters more than the fold: going 30 × 40 → 60 × 90 mm buys
**+7.1 dB** (straight) and **+8.6 dB** (meandered). At 868 MHz a 40 mm ground
plane is λ/8.6 — the antenna is small because the *board* is small, and the
arm's shape is second-order to that.

## 3. The antenna-level acceptance is NOT met, and the fold is not why

Every one of the four runs is essentially unmatched: |S11| at f0 between
−0.08 and −0.58 dB, no −10 dB band at all. The reason is visible in the
impedance and is the same in all four: **R at the antenna's own resonance is
2.5–4.5 Ω** against a 50 Ω port. The reactance says the same thing from the
other side — every run is capacitive at 868 MHz (X = −22 to −131 Ω), i.e. the
synthesized arm is short of resonance at this frequency.

Lengthening the arm is exactly what `tune_ifa` does, and it will move the
resonance onto 868 MHz. **It cannot fix a 3 Ω radiation resistance**, because
the arm is not the impedance knob — the feed tap is, and `tune_ifa` reports the
match rather than chasing it (deliberately, per slice B: both knobs move the
frequency, and only the arm has an exact law behind it).

So the acceptance bar "S11 ≤ −10 dB at f0 with the achieved bandwidth reported"
is **not claimed here**. What is shipped is the geometry, its guards, and the
measured cost of folding. Closing the match at 868 MHz needs a **tap sweep**
(`feed_frac`) on top of the arm loop — a two-variable search the generator does
not currently do, and the natural next slice.

⚠ Note which detector fired: three of the four runs reported `f_res_from:
im_z_zero_crossing` and one `argmin_s11_fallback`. Both are the documented
"this antenna does not work yet" signals — `argmin |S11|` is not a resonance
detector on an unmatched antenna, and `Im(Z)=0` is wrong the other way once
matched. The meander's 606 MHz crossing carries **R = 290 Ω**, i.e. it is an
*anti*-resonance, not the series resonance — comparing it to the straight
arm's 1.07 GHz crossing (R = 2.5 Ω) would be comparing two different things.
That is why no scaling-law departure is quoted from these four runs — it is
measured separately, by the tuner, in §4.

## 4. The scaling law does NOT transfer — and that is the headline

The issue asked the load-bearing question: the tuner assumes
`f_res ∝ 1/(L+H)` in the **unfolded** length, and *"a meander's mutual coupling
between adjacent limbs breaks that to some degree. Measure how far."*

`tune_ifa(f0=868 MHz, max_iter=4)` on the folded arm, 60 × 90 mm counterpoise:

| iteration | arm (unfolded) | measured f_res |
|---:|---:|---:|
| 0 | 62.36 mm | 1.2152 GHz |
| 1 | 89.30 mm | 1.1632 GHz |
| 2 | 121.37 mm | 1.1605 GHz |
| 3 | 163.96 mm | 0.6344 GHz |

```
converged: false
scaling_law: product_spread 58.20 %   (straight arm: 3.9 %; the bar is <= 5 %)
```

**The arm grew 2.6× and the resonance moved 4 %.** For a straight arm a 75 %
length change moved it 56 %. The folded arm's resonance is very nearly
*insensitive* to unfolded length over this range: the coupling between adjacent
limbs, not the copper walked, is setting the frequency. The tuner therefore
runs away — it keeps lengthening an arm that will not respond — and correctly
reports `converged: false` rather than emitting a geometry it never validated.

So the answer to the issue's question is the unfavourable branch: **the
correction step needs a meander-aware term**, and the existing arm loop must not
be pointed at a folded arm until it has one. That is why `meander_arm_mm`'s
docstring says so directly rather than leaving it to be discovered.

Two honesty notes on that 58 %:
* every point used the `Im(Z)=0` / `argmin |S11|` fallback on an unmatched
  antenna, so some of the spread is the detector moving between series and
  anti-resonance, not the meander. The first three points do not depend on that
  reading: 2.6× of length for 4 % of frequency is far outside any detector
  ambiguity.
* `n_limbs` and `amplitude` were held fixed while the arm grew, so the span grew
  too — the *fold ratio* changed along the sweep. A cleaner law-sweep holds
  compression constant and varies the fold, and is the measurement to do once
  the runs are matched.

## 5. Traps that did not bite, and why

* **The sliver class.** A meander's limbs are parallel conductors a fraction of
  a millimetre apart — the geometry that produced a 19 nm forced-line collision
  and a 5.6e-17 s CFL timestep in slice B. Measured here: timestep
  **5.77e-13 s**, i.e. normal. The fold rounds every coordinate once inside
  `rects_from`, the way `_ifa_layout` already documents, and the existing
  `merge_close_lines` pass covers the rest.
* **Dropped primitives.** `no_dropped_primitives` passed on all four runs — the
  17-rectangle arm survives meshing intact.
* **Simulated ≠ emitted.** The arm is now a *list* of rectangles in the layout
  (`arm_rects`), and both `_build_ifa` and `emit_ifa_board` walk that list, so a
  fold cannot exist in the model but not the board. `arm` is retained as the
  bounding box for callers that only want the extent.

## 6. Next

1. **A meander-aware correction term** — §4 is the blocker for using `tune_ifa`
   on a folded arm at all, and it is measured, not suspected.
2. **Tap sweep** (`feed_frac`) alongside the arm loop — the missing knob for the
   match at 868 MHz. Slice B already measured that the tap moves the band centre
   26 % and the bandwidth 2.5×, so it cannot be swept independently of the arm;
   it is a two-variable search, not two one-variable ones.
3. **Re-measure the law at constant compression** once runs are matched, so the
   series resonance is unambiguous and the fold is the only variable.
4. **η_rad is an upper bound** — lossless substrate (SR-593), and a meander is
   where that matters most because its higher Q concentrates current.
