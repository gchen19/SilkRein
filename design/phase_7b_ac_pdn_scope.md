# Phase 7b-acpdn — AC PDN impedance profile (target-impedance method) scope

Status: **BUILT 2026-05-27** (option A+C confirmed) — shipped as
`kicad_mcp/analysis/ac_pdn.py` + `analyze_ac_pdn_tool`, 15 tests, PHASES
"7b-acpdn · DONE". This doc is the design record; the limitations it defers
(D1 spatial per-pin, D2 ngspice ladder, D3 MPN models, D4 shaped target, D5
auto-recommendation) remain open.

Status: SCOPE (drafted 2026-05-27). The strategic remaining "dry run" SI/PI
item from the 2026-05-27 backlog (see `[[project_spice_pdn_arc]]`). All the
other Tier 1/2 items shipped (`d3aede9` coupled PDN + ampacity, `b809ba9`
controlled impedance, `6709f93` per-segment ampacity, `8ea0c6c` reflection).
This one gets a scope doc first because it needs **one decision the others
didn't**: where decoupling-cap ESR/ESL come from.

## Why this is the strategic one

The repo has invested heavily in *placing* decoupling caps well — pin-local
decoupler router (`d67b7a3`), critical-net proximity rule (`5c8673a`),
cluster autoplacer. But nothing **verifies** the decoupling actually works in
the frequency domain. The target-impedance method is the standard answer:

> Keep the power net's small-signal impedance `Z(f)` below a target
> `Z_target = V_ripple_allowed / I_transient` across the band the load
> switches in. Anti-resonance peaks between caps (or between a cap and the
> VRM/plane inductance) are where boards fail.

This closes the decoupler arc: place caps → **prove Z(f) ≤ Z_target** → if a
peak pokes through, the report says which cap value / count / placement to add.
Entirely analytical (lumped RLC + a frequency sweep) — no field solver, no
openEMS. openEMS stays deferred.

## The model

`Z(f)` looking into a power net = the parallel combination of every branch
that shunts it to its return (GND):

| Branch | Model | Source of values |
|---|---|---|
| VRM / source | `R_vrm + jωL_vrm` (flat ESR, +20 dB/dec above the control-loop corner) | caller-supplied (datasheet) or a default `R_vrm≈2 mΩ`, `L_vrm≈1–5 nH` |
| Each decoupling cap | series **R-L-C**: ESR, ESL, C | C from the spec/netlist value; **ESR/ESL is the open question — see Decisions** |
| Plane capacitance | `C_plane = ε₀·εr·A/d` (one branch, near-zero ESR/ESL) | stackup (`parse_stackup`, already shipped) × overlapping power∥GND pour **area** (zone polygon area, already parsed in `pdn._Zone`) |
| Plane spreading / via / mounting L | small series L folded into each cap's ESL, or one lumped `L_plane` | analytical approximation |

Solve: `Y(f) = Σ 1/Z_branch(f)`, `Z(f) = 1/Y(f)`, swept (e.g. 10 kHz–1 GHz,
log). A single cap's `|Z|` bottoms at its ESR at the self-resonant frequency
`f₀ = 1/(2π√(L·C))` and rises inductively above it; two caps with different
SRFs create the classic **parallel anti-resonance peak** between them. Those
peaks vs. `Z_target` are the verdict.

## Decisions taken

| # | decision | rationale |
|---|---|---|
| 1 | **Lumped parallel-admittance solve in numpy** for V1 (not ngspice). `Z(f)=1/ΣYᵢ(f)`. | Exact for a board-level parallel PDN model, fast (vectorized over the freq grid), no ngspice dependency, trivially testable against `|Z|=√(ESR²+(ωL−1/ωC)²)`. The ngspice AC path (Decision D2) is only needed for distributed/ladder topologies. |
| 2 | **Flat `Z_target` from `(V_ripple, I_transient)`** with an optional per-decade override list. `Z_target = V_ripple / I_transient`. | The textbook first-order target. Frequency-shaped targets (rising above the loop bandwidth) are a refinement, not V1. |
| 3 | **Caps discovered from the spec/netlist** on the rail (reuse the 12a power-tree / `describe_net` plumbing the DC PDN already uses for source auto-resolution). | Consistent with `analyze_pdn`'s rail discovery; the agent declares the rail, we find its caps. |
| 4 | **Plane cap from stackup × pour area**, opt-in (`include_plane_cap=True`). | We already parse the stackup (`impedance.parse_stackup`) and zone outlines (`pdn._parse_zones` → polygon area). It's a real, often-dominant HF branch. Default on when both a stackup and a pour exist; degrade silently otherwise. |
| 5 | **Result mirrors the other 7b analyses**: `{ok, z_target_ohm, freq_hz:[...], z_ohm:[...], peak:{f, z}, margin, within_target, anti_resonances:[...], worst, warnings}`. | Same shape language as `analyze_pdn` / `check_ampacity` / `analyze_impedance` — the agent already knows how to read it. |

## THE open question — cap ESR/ESL data source (needs the user's call)

`C` is known from the part value. ESR + ESL are **not** in the spec today, and
they set where the cap stops helping. Options, cheapest first:

| Opt | source | accuracy | cost |
|---|---|---|---|
| **A** | **Per-package default table** (0402→ESL≈0.4 nH, 0603→0.8, 0805→1.0; ESR from C + dielectric-class heuristic) | coarse (±2–3×) but captures the *shape* + SRF ordering | zero-config, machine-independent — **recommended for V1** |
| B | Built-in small **MPN table** (e.g. common GRM/CL series) | good for listed parts | data-entry + maintenance |
| C | **Spec/caller override** — extend `PartSpec` (or a `cap_models={ref: {esr, esl}}` arg) | exact when the user knows | authoring work; `PartSpec.spice` already exists as a seam |
| D | Vendor **S-params / SPICE** via the Phase 10b datasheet/LCSC pipeline | best | heaviest; depends on live data |

**Recommendation:** ship **A** (per-package defaults) as the always-available
baseline **plus C** as an override hook (`cap_models=` arg, no spec-format
change needed for V1). B/D are later accuracy bumps. *Confirm A+C before build.*

## Second question — board-level vs spatial (per-pin) impedance

- **V1 (recommended): board-level lumped `Z(f)`** — one impedance for the rail
  (all caps in parallel). Answers "is there enough decoupling, and where are the
  anti-resonance peaks?" This is 90 % of the value and fully analytical.
- **Deferred: spatial / per-pin `Z(f,location)`** — caps help most near the pin
  they sit by; a far cap is isolated by plane spreading inductance. Doing this
  right reuses the **7b-planes mesh** (`_add_zones_to_graph`) but as an R+L (or
  RLC) mesh solved per frequency — a meaningful build, and the point where the
  cheap lumped model stops. Revisit after V1 if a design needs it.

## Deferred (explicit)

| # | item | reason |
|---|---|---|
| D1 | Spatial per-pin PDN impedance (plane-mesh RLC solve per frequency). | Big; reuses 7b-planes mesh. Lumped board-level first. |
| D2 | ngspice AC path for ladder/distributed PDN. | Lumped numpy sum covers the parallel model; ngspice only needed for series-ladder filters. The 7a AC backend is ready when wanted. |
| D3 | MPN-accurate cap models (table B) / vendor S-params (D). | Per-package defaults capture SRF ordering; accuracy bump later. |
| D4 | Frequency-shaped `Z_target` (rising above loop BW). | Flat target is the standard first cut. |
| D5 | Auto cap-value/count recommendation to flatten a peak. | Report the peak first; the "add 3× 100 nF 0402" suggestion is a follow-up once peaks are trustworthy. |

## Module layout

```text
kicad_mcp/analysis/ac_pdn.py            # NEW
├── CAP_ESL_BY_PACKAGE / _cap_esr()     # Decision #1 defaults (option A)
├── cap_impedance(f, c, esr, esl)       # series RLC |Z|, vectorized
├── vrm_impedance(f, r, l)
├── plane_capacitance(area_mm2, eps_r, d_mm)   # ε₀εrA/d  (Decision #4)
├── pdn_impedance_profile(              # the numpy parallel-admittance sweep
│     branches, f_grid) -> z(f)
└── analyze_ac_pdn(pcb_or_project, rail, *, v_ripple, i_transient,
        cap_models=None, include_plane_cap=True, f_start_hz=1e4,
        f_stop_hz=1e9, ...) -> dict     # discovers caps, builds branches, solves,
                                        #   finds peaks + margin vs Z_target

kicad_mcp/server.py                     # analyze_ac_pdn_tool
kicad_mcp/tests/test_ac_pdn.py          # ground truth (below)
```

## Validation plan (ground truth, no external data)

- **Single cap SRF + ESR floor:** `|Z|` minimum equals ESR, at
  `f₀ = 1/(2π√(LC))` — assert to tight tolerance.
- **Capacitive / inductive asymptotes:** `|Z|→1/(2πfC)` below SRF,
  `→2πfL` above.
- **Parallel caps lower `|Z|`** below resonance; N identical caps → `1/N`.
- **Anti-resonance peak** between a large + small cap appears between their
  SRFs and exceeds both individual `|Z|` there.
- **Plane capacitance:** `C = ε₀εrA/d` for a known area/stackup matches the
  hand calc; adding it pulls the HF impedance down.
- **Target verdict:** a rail with too little C breaches `Z_target`
  (`within_target=False`, peak reported); adding caps flips it.

## Exit criteria (for the build, not this doc)

`analyze_ac_pdn(project, "+3V3", v_ripple=0.05, i_transient=2.0)` returns a
`Z(f)` curve whose anti-resonance peak and `within_target` verdict match a
hand-built RLC model to within the per-package-ESL model's accuracy, on a
solar_charger rail — and adding a decoupling cap to the spec measurably lowers
the reported peak.
