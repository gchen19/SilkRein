# Phase B human-review findings — defects the gates miss (next-session plan)

**Date:** 2026-06-03 · **Branch:** `sch-gd-placement-wip` (worktree `~/sch-gd-review`)
**Source:** user render review of `renders/phaseB-review-20260603/` (the corpus at Phase B HEAD
`e253033`). Each finding below was re-traced to the emitting geometry; metrics are from
`detect_wire_hygiene` + `run_on_spec` geometry + `kicad-cli sch erc`.

## Meta-finding (the important one)

The faithful gate now catches F1 (NC-pin) and F2 (different-net wire×stub crossings), but the
human eye immediately flags **five more classes of defect the scorer misses or under-weights**.
This re-confirms the metric-calibration result (lex ≠ legibility): several of these are
"should-have-been-LETHAL" to a human yet score as cosmetic/soft or are ratcheted as benign. None
of the flagged items is an actual KiCad ERC error (all fixtures ERC-clean) — they are **legibility
defects that read as electrical errors**, which is exactly what a schematic must not do.

---

## Findings (user observation → root cause → fix)

### A. signal_bus — "wire crossing to Cmcu/Cdac should be LETHAL"  ⟵ highest-value, smallest fix

**Root cause (retraced).** At each decap, the VCC and GND escape wires are routed in the **same
column** and overlap. Near Cmcu: `VCC (105.41,104.14)->(105.41,107.95)` sits **inside**
`GND (105.41,100.33)->(105.41,111.76)` — both at x=105.41, so GND passes straight through the VCC
segment for **3.81 mm**. Same at Cdac (x=189.23). KiCad keeps them separate (no junction dot at the
T-points → ERC 0/0), but **two different-net wires drawn on top of each other read as a short**.

**Scorer status.** Detected only as `collinear_wire_overlap = 2`, which is **NET-BLIND** and
**ratcheted as benign** (`_COLLINEAR_CEIL = {"signal_bus_crossing": 2}`, commented "VCC/GND rails
sharing an escape column"). The net-blindness is the bug: a *same-net* collinear overlap is merely
redundant, but a *different-net* one is a legibility-short.

**Fix (next session).** Make collinear-overlap **net-aware** (mirror the F2 work):
1. Add a `collinear_wire_overlap_diff_net` count to `wire_hygiene` (overlap span > 0.1 mm AND
   `na != nb`). Promote it to a HARD/LETHAL invariant (gold = 0). Keep the net-blind count for the
   same-net redundant case at a lower tier.
2. Then fix the routing: the cap's VCC and GND escapes must take **different columns** (the power
   placer / `restub` should not stack opposite-rail stubs on one x). This is the real fix; the
   detector promotion is the gate that proves it.

### B. crystal_rotated — "U1.5/U1.6 through Cvcc" + "U1.8 wire should be LETHAL"

**Root cause (retraced).** Two distinct things:
1. **U1.8 crossing** = the F2 residual (GND stub of pin 8 × the XTAL bus that wraps right past it,
   junction-free). Not an electrical short; placement-bound (see
   `design/phase_b_f2_deferred_2026-06-03.md`). The user reads the junction-free GND×XTAL cross as
   lethal — agreed, it is *legibility*-lethal.
2. **"through Cvcc"** = NO wire-through-body is detected (the XTAL wires don't cross Cvcc's body
   interior); it is the long `_ROTATED` XTAL bus routing visually adjacent to Cvcc. BUT there is a
   real underlying defect: **the oscillator template tags BOTH XTAL legs with one synthetic net**
   `XTAL:U1` (`layer2_templates/oscillator.py:48`: `netname = f"XTAL:{motif.chip_ref}"`). XTAL_IN
   and XTAL_OUT are *different* nets (XTAL1/XTAL2); collapsing them to one label means **net-exact
   crossing detection cannot tell the two legs apart** — an actual XTAL_IN×XTAL_OUT crossing inside
   the oscillator would be invisible (same "net"). This is a detector blind spot the user's eye
   surfaced via the U1.8 region.

**Fix (next session).**
1. **Tag oscillator wires per-leg**: `xtal_in_wires → motif.xtal_in_net`, `xtal_out_wires →
   motif.xtal_out_net` (instead of one `XTAL:U1`). `emit_oscillator` already knows which list is
   which; thread the net through. This makes oscillator crossings net-exact and removes the F2
   masking risk.
2. Promote different-net wire×stub crossing (F2) from cosmetic to HARD (legibility-lethal) once the
   residuals are re-placed — the user wants these to fail the gate.
3. The U1.8 residual itself is placement-bound (re-place the crystal so XTAL2 doesn't wrap past the
   GND pin) — Phase C/D.

### C. four_sided + mcu — "decap on Vcc not directly wired to the power pin on each side"

**Root cause (retraced).** Each decoupler connects to the IC through a **VCC power-symbol label**
(global net) rather than a short DIRECT wire to the adjacent power pin on that side
(`wire_label.classify_net` rule #2: any power/ground net → POWER glyph at every consumer pin). So a
QFN ringed by decaps shows four caps each tied to a floating "VCC" glyph instead of reading as
"this cap decouples THIS pin." four_sided's C2 also takes a long right-side detour.

**Fix (next session) = kickoff Phase C "local-power-hop → wire".** A power/ground net keeps the
POWER glyph for the *global rail*, but the immediate **cap→nearest-power-pin hop** (local, short,
in-cluster) draws as a WIRE with a single feeder glyph, oriented to the pin on that side. This is
also what `sch-gd-orientation` (connection-aware decap orientation) is built for — coordinate.

### D. dual_ldo — "U1 should follow U2's decap layout but didn't"

**Root cause (retraced).** U2's decaps (C5/C6) are cleanly spread with tidy GND drops; U1's
(C1/C2/C3) are crowded into a tight vertical stack with **overlapping Value labels** ("C2/C1",
"1uF" collisions). Same subsystem type, asymmetric quality — the placer produces inconsistent decap
clusters (U1 has 3 caps and got a crowded stack; U2 has 2 and stayed clean). The crowding is a real
legibility cost the lex soft/cosmetic under-weights (label-over-label is barely scored).

**Fix (next session).** Decap-cluster **consistency**: the bypass-rail / decap-row motif should fire
for U1's 3-cap cluster the same way it stays clean for U2, with label-collision avoidance. Part of
Phase C cap-coordination; gate on a `label_over_label` / annotation-overlap HARD so a crowded stack
fails.

### E. opamp_inverter — "resistor oddity"

**Root cause (retraced).** Rf/Rin are not in the canonical inverting-amp arrangement (Rf should be
**horizontal above the inverting input**, Rin **inline with the (−) pin**); here Rf is vertical at
top and Rin's Value label is cramped/rotated against its body. The force placer has no idiom for
"feedback R above the inverting input."

**Fix (next session) = kickoff Phase D analog idioms.** A small library of topology-recognized
sub-circuit templates (like the oscillator template) that emit *placement + orientation* for
recognized motifs (R from OUT→(−) + R from input→(−) = inverting amp). Gate emit-and-score.

---

## Prioritized next-session plan

1. **Net-aware collinear overlap** (Finding A) — smallest, highest-value: a different-net collinear
   overlap is a legibility-short. Add the net-aware detector + HARD gate (mirror F2), then fix the
   VCC/GND escape-column routing. ~1 slice.
2. **Oscillator per-leg net tagging** (Finding B.1) — small detector-truth fix (`oscillator.py:48`);
   removes the XTAL_IN/OUT masking blind spot. ~½ slice. Pairs with promoting F2 → HARD.
3. **Local-power-hop → wire** (Finding C) — Phase C; the decap-direct-wire fix for four_sided/mcu.
   Coordinate with `sch-gd-orientation`. Medium.
4. **Decap-cluster consistency + label-collision HARD** (Finding D) — Phase C. Medium.
5. **Analog-idiom templates** (Finding E) — Phase D. Large; opamp first.
6. **F2 residual re-placement** (Finding B.3) — crystal_rotated/mcu, placement-bound. Medium.

⭐ The through-line: **promote legibility-grade defects (different-net collinear overlap,
different-net crossings, wire-grazes, crowded labels) from cosmetic/soft to HARD**, net-aware, so
the gate matches the human "that reads as a short / that's unreadable" judgment. This is the direct
continuation of the faithful-gate thesis and should be coordinated with the parallel
`sch-gd-metric-calibration` (gold-oracle recalibration) and `sch-gd-orientation` branches.

## Verification commands (re-create)

- Renders: `scripts/_render_phaseB_review.py` (crops to circuit; reuses emitted `.kicad_sch`).
- Net-aware collinear / short check: `run_on_spec` → per-wire `(a,b,net)` → collinear-overlap with
  `na != nb` (signal_bus shows VCC~GND 3.81 mm ×2). ERC: `kicad-cli sch erc --severity-all` (0/0).
- Oscillator net tag: `grep -n 'XTAL:' layer2_templates/oscillator.py` (line 48).
