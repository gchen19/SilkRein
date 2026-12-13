# SR-767 — the antenna gate: a verdict, recorded, and a refusal at fab

**2026-08-22.** Every piece of the antenna loop existed and the SR-651 board
still shipped resonating 14 % high with every tool reporting nothing. This
note is the gate that refuses it — what it grades, why that and not something
else, and what it measured on the two acceptance boards.

## 1. What the gate is

`openems_antenna_gate(pcb, antenna_ref, f0_hz, port, band_hz, s11_max_db,
resonance_tol_pct, …)` (`kicad_mcp/openems/antenna_gate.py`):

1. **Static rules** — SR-583 C1-C3 (keepout declared / matches the footprint's
   own hint / clear of foreign copper) and SR-745 D1 (reference substrate).
   A failing rule is a refusal reason in its own right.
2. **One-port sweep** with the SR-651 recipe as defaults (PML_8, λ0/4 air on
   every side, 0.30 mm / 0.10 mm floor, 1e-5 ring-down, 90 k timesteps,
   fills honoured via SR-712). The sweep is 0.4–1.45 × f0.
3. **Verdict** — `antenna_verdict()` over the full-resolution `Z_in(f)`:
   * in-band |S11| (derived from Z_in against the port's Z0) must stay at or
     below the declared bar across the declared band;
   * the nearest resonance feature — dip, series crossing **or** anti-crossing,
     whichever is nearest f0 — must sit within the declared tolerance;
   * a rig failure (|S11| > 0 dB), an unhealthy engine verdict, or a failed
     rule refuses regardless.
4. **Record** — `<board>.antenna_verdict.json` beside the board, keyed by
   antenna reference, carrying the board's SHA-256.
5. **Fab** — `export_fab_package(antennas=[{ref, f0_hz}])` checks the record
   against the board: missing / stale / rules-only **warn**, REFUSED is an
   **error** (`ok=False`), and `antenna_gate.json` lands in the bundle.
   `build_project` with `spec["rf"]["antennas"]` runs the static stage and
   puts it in the result beside the isolation verdict (SR-749's placement).

## 2. Why the verdict is the in-band match, not "the resonance"

Three measurements made the choice:

* **The resonance's kind depends on the feed.** SR-1056 measured the same IFA
  fundamental as a dip at X ≈ −20 Ω with no zero crossing from a near-short
  tap, and as a clean series crossing with no dip from a tap 7 mm along the
  arm. The SR-651 antenna's only feature was a *parallel* crossing (Re Z =
  99 Ω). Any rule of the form "the resonance is the <kind> nearest f0" is
  wrong for one of those feeds.
* **In a lossless model every accepted watt radiates** (Prad = Pacc), so
  radiated power cannot discriminate a radiating mode from a feed-line one.
* **What the radio cares about is |S11| across the band at its own Z0** —
  and every feed reads that the same way. So the bar is the declared in-band
  match; the resonance is reported as the nearest candidate of any kind and
  graded against a tolerance, because "where it went" is what a retune needs
  to know (the SR-651 study's +14 % is that number).

Thresholds default to the usual small-antenna bar (−6 dB ≈ VSWR 3:1, ±5 %)
and come from the caller; the spec's `rf.antennas` entries are the authority.

## 3. Measured

**Retuned geometry → PASS.** `tune_ifa(2.45 GHz, tune_tap=True)` converged in
2 solves (0.0 % detuning, −36.8 dB at f0 on the tuner's own sweep);
`emit_ifa_board` wrote it; the gate ran its own SR-651-recipe sweep on that
file (2.13 M cells, engine `decayed`, 28 min on the loaded box):

| | |
|---|---|
| in-band \|S11\| max (2.400–2.4835 GHz) | **−14.21 dB** (bar −6 dB) |
| \|S11\| at f0 | −20.77 dB |
| nearest resonance feature | `s11_minimum` at 2.4941 GHz, R = 52.1 Ω, **+1.8 %** (tol ±5 %) |
| bandwidth at the −6 dB bar | 573 MHz |
| static rules | C1/C2/D1 `skipped` (no footprint — a synthesized IFA is board copper), C3 `pass` |
| verdict / fab check | **PASS** / `passed` |

The first run of this acceptance was REFUSED — by C3, which counted the
IFA's own `gr_poly` radiator as an intruder because the named footprint
owns no copper. Fixed in `antenna_rules._rule_clear`: copper graphics are
attributable only by owner, so with no footprint copper the graphics term is
reported *not graded* (tracks/vias/pads still are) instead of failing the
antenna on itself. The sweep numbers were identical across both runs.

**Current geometry → REFUSED.** The as-shipped `tag_pcb_antenna` board:

| | |
|---|---|
| static rules | C1 declared **fail** (93.2 % of the radiator barred), C2 matches **fail** (4.85 / 2.75 / 5.05 mm past the footprint's own outline), C3 clear pass, D1 substrate **fail** (0.58 mm 2-layer vs the 1.14 mm 4-layer reference) |
| in-band \|S11\| max | **−2.48 dB** at 2.4022 GHz (bar −6 dB); −3.39 dB at f0 |
| features in the window | −7.4 dB dip at 2.2957 GHz (−6.3 %), −7.1 dB dip at 2.5566 GHz (+4.4 %, nearest f0, R = 39 Ω, X = −42 Ω), a −1.4 dB dip at **2.7881 GHz (+13.8 %)** — the SR-651 study's resonance, anti-crossing at 1.43 GHz |
| run | 9.08 M cells, 90 000 steps (the cap), engine `ringing` (final −17.8 dB, tail −0.75 dB/k), 2.4 h on a loaded box |
| verdict | **REFUSED** — four reasons, the in-band match first |

Two honest notes. The run reached the step cap ringing rather than the
1e-5 criterion — the SR-651 study's own observation ("the resonance location
is robust, the dip smears") — and the gate does not treat `ringing` as
unhealthy (`healthy` stays True); a *failed* engine verdict would have been
a fifth reason. And this process started before this branch was rebased onto
SR-1073, so it imported the outline-plus-carve exporter: the same model the
SR-651 study measured. The fill-faithful export changes the mesh by the
keepout boundary only (SR-712's measurement) and does not change this verdict.

The study's single number (+14 %) is in the candidate list at +13.8 %, but
the gate did not need it: in-band |S11| at −2.5 dB fails the bar on its own,
and the nearest feature rule would have passed (+4.4 %). That is the point of
grading the match — a detuned antenna can still put a shallow dip near f0.



## 4. What the gate does not do

* **It does not synthesize or retune.** A REFUSED report carries the
  detuning sign and magnitude; `openems_synthesize_ifa` / `tune_ifa` is the
  retune path for the synthesized IFA, and a vendor footprint's retune is the
  vendor's tuning table against the substrate rule's finding.
* **Efficiency is not gated.** Every run is on a lossless substrate (SR-593);
  an efficiency floor would be a bound on a bound. The report's `caveats`
  say so.
* **Free space only.** No enclosure, hand, battery — FDTD is a design aid,
  not a VNA (the SR-651 study's own caveat, carried into every verdict).
* **The static rules need a footprint reference.** A synthesized IFA is
  `gr_poly` copper with no footprint, so C1–C3/D1 report `skipped` on it;
  the sweep still grades it.
