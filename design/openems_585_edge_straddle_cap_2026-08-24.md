# SR-585 — min_core_cells re-measured and re-keyed: it was the edge straddles

**2026-08-24.** The issue (filed 07-31) said the thin-core cap "works but is
blunt": keyed on core-z, converging via a global in-plane res drop that blew
solar's budget 12 → 32 M cells. Four mesh changes later (SR-794/SR-872/SR-723/SR-1073)
the kickoff said re-measure before believing it. Correct call, three times
over.

## 1. The cap as shipped no longer even runs

`rf_net_sparams(min_core_cells=2)` on the SR-378 validation coupon is
**rejected at the plan stage by SR-723's guard** ("keep lattice pitched
0.0025 mm"): at the capped res the trace is ≥ `corridor_cells` cells wide so
every track lattice is skipped and `min_step` stays `None` — and the two pad
lattices (steps `min(w,h)/3` = 0.10 and 0.18 mm, different origins) are then
never regridded against each other. Interleaved, they produce 2.5 µm line
pairs; pre-SR-723 those were silently chain-merged. Fixed in
`_corridor_refine_lines` (regrid against the finest pad lattice when no
track set the step).

## 2. The axis, measured cleanly (eps_th018, two-length de-embed, July protocol)

| leg | mesh change | εeff | Δ vs default |
|---|---|---|---|
| default (60 k) | — | **4.0043** | (July 4.004 — exact reproduction) |
| z ×2 | 6 cells/gap via keep z (the clean control July's `mesh_override` no-op wasn't) | 3.9826 | −0.5 % |
| y band | trace ± 1.0 mm @ 0.097 | 3.8823 | −3.0 % |
| pad bands | both launches ± 0.6 mm @ 0.097, x+y | 3.8846 | −3.0 % |
| combo | y ± 2.0 mm + pad x @ 0.097 | 3.8844 | −3.0 % |
| x global | whole line @ 0.097 | 4.0208 | +0.4 % |
| **edge straddles** | **5 keep lines per trace edge @ core_gap/2 pitch + floor 0.9·p/3** | **3.3739** | **−15.7 %** |
| July global mcc=2 | res 0.097 everywhere | 3.374 | −15.7 % |

The mesher has ALWAYS built ≥3 z cells per dielectric (`linspace(zb, zt, 4)`
predates the SR-378 ladder) — core-z was never under-resolved. **The entire
mcc convergence is the thirds-rule edge straddles tightening at the trace's
copper edges** — the edge-field singularity, ten mesh lines. Controls:
r′ = 0.065 (mcc3-equivalent) also reads 3.374 (converged plateau); with the
default CFL floor (0.0424) the ±⅓ offsets are merged away and the coupon
stalls at 3.66 — the floor must follow the straddles.

## 3. The re-key (shipped)

`min_core_cells` now lays `_corridor_edge_straddles` — 5 keep lines per
corridor copper edge at `core_gap/mcc` pitch, evicting pre-existing keep
lines inside each straddle span — and lowers the CFL floor to
`0.9·pitch/3`. **Global `resolution_mm` is untouched.** Plan reports
`core_gap_mechanism: "edge_straddles"` + `core_edge_straddles` counts;
diagonal segments are skipped and counted (their treatment stays the
diagonal lattice); a pitch the sliver merge cannot carry is refused with a
SR-723-style plan error, not silently merged.

End-to-end: `rf_net_sparams(min_core_cells=2)` on the coupon reads
**3.3746** at ~130 k cells (the old cap needed ~1 M+ on the coupon and blew
real boards past 12 M); the solar-region plan with the cap now FITS the
standard budget (test-pinned). Fixtures `eps_th018_L{30,10}.kicad_pcb`
(from the SR-302 sweep emitter) are committed under `examples/phase_7c_openems`
and the convergence is a solver-tier test.

## 4. Item 3 (coupon-vs-solar asymmetry)

Stands as SR-477 explained, now sharpened: the solar-pad launches contaminate
the two-length εeff by ~3 % on this coupon (the pad-band leg), a real but
minor term; the −16 % "excess" was the edge sampling. Solar's τ insensitivity
is physical (lumped return-path detour). No further probe needed.

## 5. New sharp edges (this session)

* **Interleaved keep-line families are mutually destructive**: two keep
  grids at different pitches over the same span survive the merge as
  neither (measured 46 requested → 6 surviving). SR-723 catches the plan-time
  detectable case; a caller-injected family still dies silently — filed as
  a follow-up issue. The straddle implementation evicts-then-lays to stay
  single-family.
* At 120 k timesteps the DEFAULT coarse coupon mesh is MUR-marginal
  (+36.6 dB tail rise, S +24 dB) — July's 60 k default legs never saw it.
  Budget per mesh class, and read the health verdict.
* `min_gap`'s keep-keep exemption did not protect the straddles in the
  measured no-override leg — treat the floor as authoritative and set it
  explicitly.
