# SR-1182 — the gate grades the board the file describes

**2026-08-27.** SR-1182 was filed `needs-decision`: should the SR-767 antenna
gate's `RECIPE_DEFAULTS` declare a laminate loss tangent? It framed a
trade-off — accuracy against re-gating cost and solve time.

**It is not a trade-off, because the board already told us.**

## 1. What the decision actually was

`emit_ifa_board` writes this into every board it emits:

```
(layer "dielectric 1" (type "core") (thickness 0.8) (material "FR4")
       (epsilon_r 4.4) (loss_tangent 0.02))
```

KiCad writes the same for any real stackup. And `analysis.impedance.parse_stackup`
read `epsilon_r` while **silently dropping the `loss_tangent` one token to its
right** — `StackLayer` had no field for it. So `export_to_csxcad` never saw it,
`simulate_ports` never saw it, and the gate solved a board-shaped vacuum while
the file said FR4.

So the question was never "should the gate be lossy?". It was "should the gate
honour the file?", and that answers itself. A default that discards the board's
own declaration is not conservative; it is wrong in a direction nobody chose.

**Decision: `RECIPE_DEFAULTS["loss_tangent"] = "stackup"`** — use what the
board declares, fall back to lossless when it declares nothing, and keep
`loss_tangent=0` as the way to ask for a deliberate lossless run.

## 2. Why the "conservative default" argument was wrong on its own terms

The pre-SR-1182 caveat read:

> lossless substrate unless the run declared loss (SR-593): efficiency and
> bandwidth are upper bounds

Both halves true, and together misleading, because efficiency is the half that
happens to be conservative. Loss adds **series resistance**, so it walks R at
resonance *toward* the 50 Ω port. Measured on the SR-744 915 MHz fold (SR-593):

| | η_rad | R at res | mismatch η | \|S11\| at f0 | −10 dB BW |
|---|---|---|---|---|---|
| lossless | 0.9987 | 38.86 Ω | 0.789 | −6.75 dB | 29.3 MHz |
| FR4 0.02 | 0.8700 | 42.64 Ω | 0.819 | **−7.42 dB** | 34.8 MHz |

The match gets **better** with loss: |S11| 0.67 dB deeper, bandwidth 19 % wider.
**And |S11| is exactly what the gate grades.** So a lossless gate is:

* **optimistic** about efficiency and bandwidth — the documented half;
* **pessimistic** about the match of an *under-matched* antenna, which is the
  common sub-GHz case (SR-744 measured R of 2.5–4.5 Ω on straight 868 MHz arms).
  That is a wrong **REFUSE**;
* **optimistic** about an *over-matched* one (R > 50 Ω) — a wrong **PASS**, and
  `export_fab_package` *errors* on REFUSED while only warning on stale, so the
  wrong-PASS direction is the one that ships.

The caveat now says all of that, and says it differently depending on whether
the board declared a laminate the run ignored or declared none at all — because
"a lossless verdict that discarded data" and "a lossless verdict that had none"
are different things to a reader.

## 3. Measured on the gate itself

Two full SR-767 gate runs on the same emitted 915 MHz board, same recipe, one
knob (~64 and ~53 min):

| | in-band \|S11\| max | at f0 | min | BW at bar | passive max |
|---|---|---|---|---|---|
| lossless | **−4.86 dB** | −6.29 | −14.70 | 55.3 MHz | **+0.007 dB** |
| declared 0.02 | **−5.47 dB** | −6.97 | −17.62 | 63.5 MHz | **−0.231 dB** |

**The graded quantity moves 0.61 dB, in the predicted direction.** The bar is
−6 dB: lossless falls short by 1.14 dB, the declared laminate by 0.53 dB — the
board's own declaration closes **more than half** the distance to a PASS. Both
still REFUSE here (this board is a reconstruction of SR-744's converged geometry
without the SR-1127 polish stage, so it is genuinely off-target), so the verdict
does not flip on *this* board — but on any antenna sitting within ~1 dB of the
bar, which is where a tuned design lands, the two recipes disagree about PASS.
That is the wrong-REFUSE case, demonstrated rather than argued.

⚠ **And the lossless arm reads |S11| = +0.007 dB somewhere in the sweep** — an
*active* one-port, the SR-744 passivity tripwire — while the declared-laminate
arm is safely passive at −0.231 dB. The real laminate damps the marginal-MUR
ringing that produces those excursions. So honouring the board also removes a
class of rig artifact, which was not an argument anyone made for it.

Scope honesty: these two runs were driven with an explicit `loss_tangent=0.02`,
because they predate the sentinel landing. What they establish is the
**physics** of the decision. The `"stackup"` plumbing is verified separately —
`export_to_csxcad(board, loss_tangent="stackup")` on this same file resolves to
`0.02` and reports `dielectric: lossy (constant kappa)`, while the unchanged
default reports `lossless` and still surfaces `declared_loss_tangent: 0.02`.

## 4. Which model, and why it is nearly free

`constant_kappa`, on SR-1183's measurement rather than on taste:

* over an antenna's ±45 % window all three models **coincide at f0**, which is
  where the verdict is graded;
* `constant_kappa` gets the **level** right to ~1 % against the closed form,
  while the dispersive fits carry a **~10 % realized-loss bias** that grows
  with mesh refinement (SR-1183);
* it costs one extra `kappa` on a material that is already being created — no
  pole stack, no auxiliary differential equations. The dispersive path measured
  ~4.4× the wall clock of a lossless arm on the same cell count.

So the "solve cost" arm of the original trade-off is empty for this choice.

## 5. The staleness hole, which was the real hazard

The verdict sidecar is keyed by the board's **SHA-256 and f0**. Nothing else.
So a change to *what was simulated* — including this one — left every recorded
verdict looking current, and a lossless verdict is not comparable to one
measured on the declared laminate.

`check_antenna_verdicts` now compares the recorded `loss_model` against what
the board declares and reports **stale** when they disagree. A verdict recorded
before `loss_model` existed carries no key at all and is treated as lossless,
which is what it was — so the pre-SR-1182 sidecars go stale rather than silently
passing.

⚠ **Blast radius, deliberately bounded.** Every verdict recorded before this
change was lossless, so this turns all of them stale at once. `stale` lands in
`warnings`; `refused` lands in `errors`, and `errors` is what
`export_fab_package` blocks on. So this prompts a re-gate without bricking an
existing fab bundle — pinned by a test, because a correctness fix that breaks
builds is its own bug.

## 6. Scope: the default changed for the GATE, not for everything

`export_to_csxcad` / `simulate_ports` / `simulate_net` gained the sentinel but
their default stays `None` = lossless. The Phase 7c coupon fixtures all declare
`(loss_tangent 0.02)`, so flipping the global default would have silently made
every SI measurement lossy — including SR-593's and SR-1183's, whose numbers are
recorded in two design docs. One knob, one caller, one behaviour change.

## 7. Sharp edges

* ⚠ **A board can declare several dielectrics at different tan δ.** The
  exporter carries one scalar per solve, so `"stackup"` takes the **largest**:
  of the available scalars, the lossiest is the one that cannot flatter a
  verdict. Per-layer loss is a real refinement and is not this issue.
* ⚠ **`loss_tangent=0` and `loss_tangent=None` are now different things.**
  `None` means "nobody said" and stays lossless; `0` means "deliberately
  lossless" and survives a default flip. The exporter reports
  `declared_loss_tangent` either way, so a lossless result can always be read
  as a choice rather than as missing data.
* ⚠ **The sentinel is resolved inside the export**, so downstream code must
  read the *resolved* value from `model.summary["loss_model"]`, never the
  argument it was passed — `simulate_ports` builds its tan δ profile from the
  summary for exactly this reason.
* ⚠ The emitted IFA board hardcodes `(loss_tangent 0.02)` regardless of what
  the tune simulated, so a lossless tune emits a board claiming FR4. Now that
  the gate reads the field, that inconsistency has teeth — worth its own issue.

## 8. Entry points

| path | what |
|---|---|
| `kicad_mcp/analysis/impedance.py` | `StackLayer.loss_tangent`, `parse_stackup` |
| `kicad_mcp/openems/export.py` | `_resolve_loss_tangent`, `declared_loss_tangent` in the summary |
| `kicad_mcp/openems/antenna_gate.py` | `RECIPE_DEFAULTS`, `_loss_caveat`, `_declared_tan_delta`, `_loss_model_stale` |
| `kicad_mcp/tests/test_openems_1182_gate_declared_laminate.py` | the decision, pinned |
| `design/openems_1183_debye_realization_bias_2026-08-26.md` | why `constant_kappa` |
