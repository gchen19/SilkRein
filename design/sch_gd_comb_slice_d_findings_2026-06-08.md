# Comb planner — Slice D findings (generalize to a real dense IC, 2026-06-08)

Slice D from `sch_gd_comb_next_dev_kickoff_2026-06-07.md`: *"validate the comb on a
real dense IC (solar_charger U2/U3 or a real bq25622 decap bank) to confirm the
per-side generalization + lane planner hold on production geometry."*

## Outcome: two corpus-safe generalizations + a documented boundary

### What shipped (commit on `sch-gd-decrowd`)
1. **Topology-inferred supply detection.** `_comb_replace_decaps` previously
   identified an IC's supply pins via `power_symbol_for(net)` — i.e. only generic
   power-GLYPH nets (VDD, VCC). Real ICs name their rails (bq25622: VBUS / PMID /
   SYS / REGN), which render as LABELS, so the comb saw **0 supply pins → no-op**.
   Now the bank's supply nets are inferred from the DECOUPLING TOPOLOGY (each bank
   cap's non-GND net), so the comb recognizes domain rails. On glyph-net fixtures
   the set is unchanged (their cap rails ARE VDD/VCC) → mcu/four_sided byte-identical.
2. **Net-aware cap→supply-pin assignment.** The assignment picked the geometrically
   nearest supply pin, net-blind. A multi-rail bank (bq25622) could then wire a cap's
   supply pad to a foreign-net pin (a cross-net short). Now candidates are restricted
   to supply pins on the cap's own net. Single-rail banks (mcu/four_sided) have one
   net → candidate set unchanged → byte-identical.

Validated by `test_comb_generalizes_to_real_domain_rail_ic`: called directly on
bq25622 the comb now fires and forms NET-CORRECT teeth (VBUS+GND C1/C2, PMID+GND C3).

### Corpus safety
The AUTO-SELECTED (shipped) output of all 8 fixtures is **byte-identical**:
- mcu / four_sided (comb-selected): comb output canon-identical (same supply nets).
- dual_ldo: the comb now fires as an explicit lever, but the selector picks
  `{align_decaps}` BOTH before and after (the comb override's guards reject it) — and
  `{align_decaps}` never invokes `_comb_replace_decaps`, so the build is unchanged.
- bq25622: its caps are owned by the BypassCapRail motif (`cap_refs` excludes
  `bypass_owned`), so the comb is a no-op in the pipeline regardless.
- crystal / opamp / signal_bus: comb output canon-identical.
Any non-comb auto-selected combo is byte-identical because the change is entirely
inside `_comb_replace_decaps` (comb_planner-gated).

## The boundary (why the comb is not yet production-ready for arbitrary QFNs)
1. **BypassCapRail owns the realistic case.** The corpus's one real dense IC
   (bq25622) is a right-edge ≥2-cap cluster → claimed by `use_bypass_rail`
   (default-on, gold-clean). The comb and bypass_rail are mutually exclusive (cap
   ownership), and bypass_rail wins there. So in the SHIPPED pipeline the comb only
   ever processes the synthetic mcu (single column) + four_sided (radial QFN).
2. **Centralized GND breaks the per-side tooth model.** A comb tooth pairs a supply
   pin with a gnd pin ON THE SAME SIDE. mcu has a GND between each VDD; four_sided
   has a GND per side. A real QFN often has ONE GND pad: bq25622's single GND (pin
   15, right side) lets only the right-side supply pins (VBUS, PMID) form teeth — the
   left-side caps (SYS, REGN) have no same-side GND and can't comb. A centralized-GND
   tooth model (route every tooth's gnd rail to the one GND pad) is the deferred
   production-generalization step.
3. **solar_charger is on a different code path.** `build_sch` (the hierarchical
   multi-sheet / cluster-architecture path solar_charger uses) does not reference
   `comb_planner` / `run_on_spec` at all — the comb is only reachable from
   `run_on_spec`. Exercising the comb on solar_charger would first require wiring it
   into the cluster path.

## Recommended next steps (deferred)
- **Centralized-GND tooth model**: relax the same-side-GND requirement so a tooth can
  claim the board's single GND pad (route the gnd rail to it). This is what unlocks
  real QFN single-GND parts.
- **Comb-vs-bypass_rail arbitration**: decide per-IC which motif wins (today
  bypass_rail unconditionally claims a right-edge cluster). Only relevant once a real
  IC needs the comb over the rail.
- **Wire the comb into build_sch** if a solar_charger IC is ever a comb candidate.

These are research-grade; the shipped Slice D work is the topology + net-aware
correctness groundwork, validated unit-level, with zero corpus auto-select change.
