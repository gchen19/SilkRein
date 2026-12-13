# Schematic writer: architecture rethink (2026-06-10)

Companion: `sch_writer_redesign_experiments_2026-06-10.md` (the decision experiments).
Scope guard: the `sch-gd-streamline-phase0` agent owns the lever-registry refactor
(slices 1–4). This doc deliberately does NOT redesign that; it covers the level above —
what the schematic writer *is*, how hierarchy fits, and which strata get retired.

## 1. As-built: three strata, one contract

| Stratum | Size | Role today |
|---|---|---|
| `sch_writer.py` (legacy) | 4,342 lines | **Production default.** `build_sch` monolith: placement → net-strategy dict → opt-in trace_solver → emission loop with mutable obstacle accumulators → post-hoc audits. 28 kwargs. |
| `authoring/sch/` | 14,406 lines | Shared machinery (placement, trace_solver, boundary_score, hierarchy, partition). Both engines lean on it unevenly. |
| `sch_gd/` | ~11k lines (glue.py 5,370) | **Opt-in engine.** Layered IR (judgment → templates → geometry → invariants), unified occupancy, faithful serialized scoring, lever selector. Single-sheet only. |

Hierarchy (sheets, hier/global labels, root sheet) lives **only in stratum 1**
(`hierarchy.py`, `partition.py`); sch_gd has no multi-sheet concept.

## 2. Diagnosis — the actual diseases (not the symptoms)

- **D1 — Two engines, one contract.** Every layout fix lands twice or the engines
  diverge. sch_gd can't become the default (C1/SR-41 determinism, no hierarchy, no
  lock/edit-preservation), so the worse engine stays load-bearing.
- **D2 — Order-dependence is the bug generator.** Legacy: `net_strategy` patched in
  3 stages; label/power emission accumulators make loop order load-bearing. sch_gd:
  8 sequential selector overrides mutate a running `chosen` (orient×mirror fights;
  4/4 lane-arbiter attempts regressed). Same disease, both engines.
- **D3 — Two scoring surfaces.** Honest in-memory pool vs serialized lex disagree
  (pool is blind to serialize-stage HARDs and can hallucinate HARDs). Anything gated
  on the pool is structurally untrustworthy.
- **D4 — Repair instead of constraints.** `wire_cleanup`, `_repair_floating_pins`,
  annotation collision-shift, `power_glyph_refine`, PWR_FLAG post-loop search — each
  a last-actor pass over finished geometry. Each new defect kind spawns a new pass;
  passes then fight (the lane-arbiter wall is this disease at composition scale).
- **D5 — Hierarchy is bolted on.** Partition → per-sheet `build_sch`; root sheet uses
  a hardcoded 2D grammar, not the placer; extractor can't unify cross-sheet labels
  (no round-trip); the spec expresses `subsystem`/`sheet` tags but not intent
  (power tree, signal chain, interface direction beyond per-net `driver`).
- **D6 — Flags as architecture.** 28 `build_sch` params + umbrella flags + lever
  kwargs. Determinism is patched per-bug (PYTHONHASHSEED pin, nearest-consumer snap)
  instead of guaranteed by construction.

## 3. Target architecture: one compiler-shaped engine, hierarchical-first

```
spec ──▶ S0 Canonical DesignGraph ──▶ S1 Hierarchy plan ──▶ S2 Per-sheet layout (recursive)
                                                              │  judgment → templates →
                                                              │  geometry → invariants
         S4 Serialize + lock  ◀── S3 Select (registry, ──◀────┘
                                   one faithful score)
```

- **S0 — Canonicalize at entry.** Sort/normalize the spec into a `DesignGraph` once
  (parts, nets, typed intent: subsystems, power tree edges, signal chains, external
  interfaces, motif annotations). All downstream iteration orders derive from this
  canonical form → entry-order independence for free (validated 13/17 by the
  streamline experiments; phase0 slice in flight).
- **S1 — Hierarchy plan is IR, not a pre-pass.** Output = a tree of `SheetPlan`s with
  **typed ports** (direction from power-tree/driver inference). Partition heuristics
  (Louvain + thresholds) stay, but emit a plan object that S2 consumes — not a
  rewritten CircuitSpec.
- **S2 — Sheet = block, recursively.** The unit of layout is one sheet, laid out by
  the sch_gd layered pipeline. A child sheet is abstracted to its parent as a
  *virtual symbol* (its ports = pins, its bbox = body). The **root sheet is laid out
  by the same engine** — sheet boxes are bodies, hier pins are pins — retiring the
  hardcoded root 2D grammar. Hierarchy support then costs one abstraction
  (sheet→virtual-symbol), not a parallel code path.
- **S3 — One selection mechanism, one score.** Declarative improvement registry
  (phase0's direction) + **global lex-best selection** over the candidate set, scored
  ONLY on the serialized artifact. The honest pool survives, at most, as the area
  objective — never a gate. (Both measured, not assumed: E1 found the cascade leaving
  −5 SOFT on the table on 2/8 fixtures; E2 found the pools missing 1–3 serialized
  LETHALs on 3/8.)
- **S4 — Lock keyed on identity, not floats.** Edit preservation compares IR-level
  part identity + grid-quantized position, not SHA256 of raw floats (kills the
  4-decimal-drift false-edit class).

**Principles** (each is the antidote to one disease): one engine (D1); canonical
orders + pure stage contracts (D2, D6); single faithful score (D3); constraints in
the objective, not post-hoc repair — a defect kind that matters becomes an occupancy
cost/hard constraint at placement/routing time, and the repair pass that previously
hid it is deleted (D4); hierarchy as recursion (D5).

## 4. Retirement path for the legacy engine

Gated by experiments (see companion doc), in order:

1. **Parity gate** — sch_gd per-sheet ≤ legacy on lethal/HARD across the corpus +
   cross-sheet specs (E4: **passed 9/9 sheets**, toy scale) **and** byte-determinism
   (E3: drift localized to router tie-breaks + serialize-stage iteration — placer is
   already byte-stable; fix those two, then this gate closes). Until both: legacy stays.
2. **Hierarchy via recursion** — multi-sheet specs route through S1+S2; legacy
   `hierarchy.py` becomes serialization-only (sheet blocks, instance UUIDs).
3. **Default flip** — `engine="sch_gd"` becomes default; legacy behind a flag for one
   phase; trace_solver/boundary_score remain as shared libraries, the `build_sch`
   monolith body is deleted.

## 5. Non-goals here

Phase0 registry mechanics (other agent, in flight); PCB-side authoring; VLM-in-the-loop
selection (settled: discovery-only — objective must be deterministic and precede search).
