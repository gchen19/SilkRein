# Phase 4d-pmars-1 sub-kickoff — Partitioner

Companion to `design/phase_4d_pmars_strategy.md`. Pmars-2 (primitives)
is already shipped at commit `0980208`. This slice ships the
**partitioner** — the function that decomposes a `CircuitSpec` into
match-candidate sub-circuits + residual.

## Why this slice

Match candidates are the input unit for matching (pmars-3) and adapt
(pmars-4). Without a partitioner, the matcher would have to compare
against *whole-board* templates, and the corpus would have to grow
with the cardinality of every possible board. Partitioning into seed-
centred sub-circuits makes the corpus tractable: ~10 templates can
match the high-frequency patterns (decoupler banks, regulator + caps,
boost converter, USB-C front-end) that show up in dozens of designs.

## Scope

One module under `kicad_mcp/authoring/pmars/`:

| Module | Exports | Lines (target) |
|---|---|---|
| `partition.py` | `MatchCandidate`, `PartitionResult`, `partition_into_candidates` | ~250 |

Plus tests in the existing `test_pmars_primitives.py` (the file is
still well under the 600-line resplit threshold per pmars-2 Decision
#6) — and a benchmark assertion against the solar_charger spec.

## Algorithm

```
partition_into_candidates(spec) ->
    PartitionResult(candidates=[MatchCandidate(seed_ref, member_refs, role)],
                    residual_refs=[...])
```

Steps:

1. **Run role_inference**. Reuses the existing
   `kicad_mcp/authoring/role_inference.py` — no duplication. Authors
   who set `PartSpec.role` explicitly keep that role (Decision #2 in
   role_inference is generalised here).
2. **Pick seeds** in priority order: `mcu` > `power_mgmt` > `sensor`.
   Sensors aren't yet a role in `ROLE_ENUM` — for now treat sensors
   as `power_mgmt` parts that aren't otherwise classified, OR add
   `sensor` to the enum if needed (Decision #3 below).
3. **For each seed** (in priority order, then by ref-sort for
   determinism), run a bounded BFS from the seed across the netlist:
   - Add the seed to the candidate.
   - For each net the seed touches, walk its other endpoints. Add a
     part to the candidate if its role is one of:
     - `decoupling` (cap on a power pin),
     - `filter` (inductor / RC),
     - `passive` (R/C/L sharing a net with the seed),
     - `protection` (TVS, fuse, ESD).
   - **Stop expansion** when:
     - The other endpoint's role is itself a seed role (don't merge
       two MCUs into one candidate),
     - The other endpoint is already in another candidate (one-
       candidate-per-part wins; ties broken by seed-priority).
4. **Residual** = every part not in any candidate.

## Data model

```python
@dataclass(frozen=True)
class MatchCandidate:
    seed_ref: str               # the seed part's ref
    seed_role: str              # "mcu" | "power_mgmt" | "sensor"
    member_refs: tuple[str, ...]  # includes seed_ref; sorted

@dataclass(frozen=True)
class PartitionResult:
    candidates: tuple[MatchCandidate, ...]
    residual_refs: tuple[str, ...]
```

Ordering:
- `candidates` sorted by `(priority(seed_role), seed_ref)` —
  deterministic + readable.
- `residual_refs` sorted lex.

## Tests

Per the strategy doc, four canaries:

1. **Single seed + 4 caps** — IC + 4 decouplers; expect one candidate
   with all 5 parts; residual empty.
2. **Two non-overlapping seeds** — two MCUs + their respective
   decouplers; expect two candidates; residual empty.
3. **Two seeds sharing a passive** — two MCUs sharing one R; the R
   binds to the higher-priority MCU (lex-first if both are MCUs);
   the other MCU's candidate doesn't include the R.
4. **100% residual** — 8 free passives, no seed roles; one candidate
   per BFS tree of passives if any, otherwise empty candidates +
   8-element residual. Per spec: residual case = empty candidates.

Plus a benchmark on a solar_charger-derived spec (extracted via
`extract_multi_sheet_spec`) asserting **≥70% of parts land in some
candidate** (the strategy doc's exit criterion).

## Decisions locked

| # | Decision |
|---|---|
| 1 | **Reuse `role_inference.infer_roles_from_topology`.** Don't reimplement seed detection in this module. Author intent (`PartSpec.role`) wins per role_inference's own Decision #2. |
| 2 | **Seed priority: `mcu` > `power_mgmt` > `sensor`.** Tie-break by ref lex order. |
| 3 | **`sensor` as a seed role: add to ROLE_ENUM** if needed during implementation. The strategy doc names it but `ROLE_ENUM` doesn't yet include it. If the role is needed for solar_charger-coverage pass, add it; otherwise leave to a follow-up. (Confirm at coverage benchmark.) |
| 4 | **One-candidate-per-part.** A passive shared between two seeds binds to the higher-priority one (Decision #2 of strategy-doc). Open-question "shared boundary cap" deferred. |
| 5 | **No expansion across seeds.** BFS stops when a hop would land on another seed-role part. Prevents merging unrelated subsystems through e.g. a shared GND. |
| 6 | **Power/ground nets aren't followed.** Most boards have GND + VCC connecting everything; following them would put every passive into the first MCU candidate. Detection: net is "power-like" if its name matches `^(GND|VCC|VDD|VSS|\+\d|3V3|5V|VBUS|VBAT|...)$` or it has ≥ N nodes (default N=8). Document the heuristic in code; tune via solar_charger benchmark. |
| 7 | **Subsystem boundaries are advisory, not hard.** If the input spec already has subsystems populated (4c-text-3 Louvain), seeds + members can cross subsystem boundaries — the matcher cares about local netlist structure, not Louvain's clusters. Subsystem assignment will be reconciled at pmars-5 stitch. |

## Out of scope

- Per-side pin assignment from `lib_symbol` (deferred to pmars-3).
- Matching candidates against a corpus (pmars-3).
- Multi-seed candidates (one seed per candidate by Decision #4).
- Substituting seed roles via the spec (the spec already supports
  `PartSpec.role`; partition reads it).

## Exit criteria

- [ ] `partition_into_candidates(spec) -> PartitionResult` is pure +
      deterministic.
- [ ] All 4 canary tests pass.
- [ ] Solar_charger benchmark: ≥70% of parts in some candidate.
- [ ] No regression on existing 517-test suite.
