# sch_gd — taste + correctness kickoff (next-items from the 2026-06-08 corpus review)

The human review of `design/corpus_review_2026-06-08/` (gold vs current, all 8 fixtures)
surfaced **5 distinct problems**. This doc enumerates + prioritizes them; each has a focused
scope doc. The split is **correctness** (a real defect escaping the gate) → **placement /
de-crowding** (deterministic engine work) → **taste / semantics** (judgment — VLM-assisted).

| # | scope doc | fixture(s) | class | one-line |
|---|---|---|---|---|
| **A** | `sch_gd_scope_A_lethal_wire_hardening_2026-06-08.md` | crystal_rotated (+corpus) | **correctness** ⛔ | wire-on-body overlay + inter-net wire-on-wire crossing must be **LETHAL** (today they escape the lethal gate) |
| **B** | `sch_gd_scope_B_comb_functional_fanout_2026-06-08.md` | bq25622 | placement | the comb must **relax placement** so a functional sub-cluster (STAT_DRV LED + R3) lands on the **right side near its driving pin** (STAT/pin 10), not stranded top-left |
| **C** | `sch_gd_scope_C_cap_fanout_decrowd_2026-06-08.md` | dual_ldo (+bq) | placement | LDO cap banks must **fan out further** (gold spacing) — caps + labels currently overlap |
| **D** | `sch_gd_scope_D_port_intent_labels_2026-06-08.md` | opamp (+corpus) | taste 🎨 | express **connection-point intent**: `OUT` = output to another system, `V_IN`/`PINV` = inputs — readable directional port labels at the boundary |
| **E** | `sch_gd_scope_E_coupled_system_mirroring_2026-06-08.md` | signal_bus (+corpus) | taste 🎨 | when two ICs are **one coupled system**, place them adjacent + **mirror** one so pins face for direct wiring, instead of a long bus / exposed net labels (gold mirrors the MCU) |

## Priority + sequencing
1. **A first (correctness).** A defect that *should* be lethal but ships is the worst kind —
   it corrupts every "clean" claim and every gate downstream. Land the lethal promotion +
   fix the crystal_rotated residual before any taste work. Deterministic, no VLM.
2. **B, C (placement) next.** Both are "relax placement / fan out" engine work — related
   (de-crowding + functional-cluster placement). Deterministic; VLM only to *confirm* a
   spacing/placement reads better, not to drive it.
3. **D, E (taste) last, VLM-assisted.** These are genuine judgment calls (what intent a
   label conveys; whether two ICs are "one system" worth mirroring). Deterministic proxies
   are weak here; this is where the **VLM-as-auditor** (the closed-PR SR-44 capability) earns
   its place — as an *opt-in discovery/arbiter*, never a shipped deterministic default.

## Shared discipline (applies to every scope)
- **Anti-Goodhart**: every proxy/metric must measure the *real* defect/legibility, not "the
  lever is on." Gate every change lex-monotone (never trade a fix for a new lethal/HARD/
  visual-short/faithful-family regression); keep the other fixtures byte-identical unless the
  change is *meant* to move them (then re-baseline `_GD_FLOOR` explicitly).
- **Measure on the SERIALIZED artifact** (what KiCad draws, stubs included) — the
  geometry.wires-only blind spot is how A's defects escaped today.
- **Oracle-first**: iterate on `scratch/*` against `_run_once` (seconds); run the slow
  scorecard (~26 min) / scaffold (~50 min) gates SEQUENTIALLY only to confirm.
- **VLM is opt-in + paid** (~$4/corpus, ~70%/pairwise): use it to *discover* wins the metric
  is blind to (it found P1) and to *arbitrate* a taste call, then encode the deterministic
  proxy. Never put it in the shipped pipeline.

## VLM strategy across the 5
- A/B/C: **no VLM** — deterministic defect/placement metrics suffice.
- D: VLM to *confirm* a port-label-intent heuristic reads as intended (input vs output).
- E: VLM as *arbiter* — "is this one coupled system (mirror+adjacent) or two (bus/labels)?"
  is exactly the metric-blind judgment the VLM is good at; encode the deterministic trigger
  (e.g. two ICs whose only inter-cluster nets are a point-to-point bus → candidate to merge).

## Status of related prior scopes
- `sch_gd_bus_label_decrowd_scope_2026-06-08.md` (P1 follow-up): the aligned-bus column label
  crowding. **Partly SUPERSEDED by E** — if signal_bus mirrors+adjacent-places, there is no
  long bus to crowd. The label-decrowd still applies to comb lanes (C's domain). Fold it in.
- `sch_gd_visual_short_lethal_hardening_scope_2026-06-06`: made overlay-short + crossing a
  monotone *guard*, but crossing stayed SOFT and overlay-lethal stayed opt-in. **A escalates
  this**: promote them to genuine production LETHAL.
- P1 findings noted the signal_bus gold is 58 mm cluster-spread vs current 107 mm → **E** is
  the fix (mirror + compact), not just the bus alignment P1 shipped.
