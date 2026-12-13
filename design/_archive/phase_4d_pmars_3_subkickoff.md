# Phase 4d-pmars-3 sub-kickoff — Matching + similarity distance

Companion to `design/phase_4d_pmars_strategy.md`. Pmars-2 / pmars-1 /
pmars-6 are shipped (commits `0980208`, `d2a29eb`, `f139d0e`). This
slice ships the **matcher**: given a `MatchCandidate` and a corpus
(loaded via pmars-6), find the best-matching template or return
`None` if nothing scores within `MATCH_THRESHOLD`.

## Why this slice

Without matching, partitioning + the corpus are inert — the
partitioner produces candidates and the corpus loader produces
templates, but nothing connects them. Matching is the bridge:
candidates that match a template are eligible to inherit its layout
in pmars-5 (stitch). Matching is also the first slice that produces
a **measurable, observable** signal — for a given (testbed, corpus)
pair, what fraction of candidates match something? That metric is
what tells us whether the corpus is doing real work.

## Module surface

`kicad_mcp/authoring/pmars/matching.py`:

```python
@dataclass(frozen=True)
class Issue:
    """One mismatch between a candidate and a template."""
    kind: str           # "missing_pin" | "extra_pin" | "wrong_pin_count_per_side"
                        # | "missing_connection" | "extra_connection"
                        # | "different_topology"
    detail: str         # human-readable
    weight: float       # contribution to similarity_distance

@dataclass(frozen=True)
class TemplateMatch:
    template: Template
    issues: tuple[Issue, ...]
    distance: float

def find_matching_issues(
    candidate_netlist: InputNetlist,
    template: Template,
) -> tuple[Issue, ...]: ...

def similarity_distance(issues: tuple[Issue, ...]) -> float: ...

def find_best_match(
    candidate_netlist: InputNetlist,
    corpus: tuple[Template, ...],
    *,
    threshold: float = DEFAULT_MATCH_THRESHOLD,
    role_filter: Optional[str] = None,
) -> Optional[TemplateMatch]: ...
```

## Issue catalogue (locked)

| Issue kind | When fired | Default weight |
|---|---|---|
| `missing_pin` | Template's box has a pin that the candidate's same-shape box doesn't connect | 2.0 |
| `extra_pin` | Candidate's box has a connected pin that the template doesn't | 2.0 |
| `wrong_pin_count_per_side` | A box's per-side pin count differs (left/right/top/bottom) | 5.0 |
| `missing_connection` | Template has a connection between two pins that candidate's pins don't share | 3.0 |
| `extra_connection` | Candidate has a connection that the template doesn't | 1.0 |
| `different_topology` | After normalizing both, byte structure still differs (catch-all) | 10.0 |
| `box_count_mismatch` | Different number of boxes — categorically not a match | 100.0 |

Weights are tuned empirically; this is the strategy doc's "hand-tuned
weights" risk. Document them per-issue so future tuning is local.

`similarity_distance(issues) = sum(i.weight for i in issues)`.

## Box pairing — the hard part

To compute issues, we need a **box-to-box mapping** between candidate
and template. Pmars-2's normalize doesn't give us this (it's input-
order invariance only, see test `test_normalize_renames_box_ids`).

Pragmatic approach for v1:

1. **Filter by box count** — if `len(candidate.boxes) != len(template.boxes)`,
   emit a `box_count_mismatch` issue and stop. Distance ≫ threshold.
2. **Greedy shape-match** — sort both box lists by shape tuple
   `(left, right, top, bottom, width, height)`. Pair them in
   shape-sort order. Tie-break by `box_id` lex.
3. **Compute issues** against the greedy mapping. This is
   approximate; it can produce spurious "missing_pin" issues when
   two same-shape boxes pair to the wrong counterpart. The
   approximation is acceptable because:
   - Most templates have shape-distinct boxes (R + C + L all have
     different `box_id`s but identical shape; the matcher will
     tolerate this via similar weights).
   - Real-world mismatches are usually structural enough that
     greedy pairing's noise gets dwarfed by the actual difference.

A future slice (pmars-3.5 or pmars-4 prep) can replace greedy with
**Hungarian assignment** or **iterative WL refinement** if the
empirical match accuracy demands it.

## Default threshold

`DEFAULT_MATCH_THRESHOLD = 8.0`.

Calibrated against the seed corpus (resistor_divider + rc_filter):

- Identical-match: distance 0 → matches.
- Resistor divider with one extra pin: distance ~2 → matches.
- RC filter compared as a divider: 1 missing connection (different
  shunt vs series shape) → distance ~3 → matches (false positive,
  acceptable for v1; tighten when corpus grows).
- Whole solar_charger sheet against either seed: distance ≫ 100 →
  no match.

The threshold WILL be tuned. Ship it as a module-level constant
and document the tuning process in the kickoff. Per strategy-doc
Decision #6, the threshold tunes per testbed; this default is
the **starting** value, not a fixed bound.

## Decisions locked

| # | Decision |
|---|---|
| 1 | **Greedy shape-match for box pairing in v1.** Hungarian / WL refinement deferred until empirical evidence shows greedy is wrong. |
| 2 | **Per-issue weights are module-level constants** (`MISSING_PIN_WEIGHT = 2.0` etc.) — easier to tune than a config dict. |
| 3 | **`role_filter` is optional and case-sensitive.** Callers (pmars-1's `MatchCandidate.seed_role`) pass through; templates with `role="composite"` always match the filter. |
| 4 | **`find_best_match` ties broken by template id lex.** Strategy-doc Decision: deterministic pick, first by template id. |
| 5 | **`find_best_match(threshold=∞)` returns the closest match regardless of score** — useful for "what's the closest thing in the corpus?" debug queries. The default threshold filters in production. |
| 6 | **Pure functions, no IO.** Loading the corpus is pmars-6's job; matching just consumes already-loaded `Template` objects. |
| 7 | **Don't re-implement normalize.** Use `normalize_netlist` to canonicalize both sides before greedy pairing; saves us from input-order false positives. |

## Tests

- `test_match_identical` — candidate is a copy of the template's
  netlist → distance 0, no issues.
- `test_match_extra_pin` — add a pin to candidate; expect
  `extra_pin` issue, finite distance.
- `test_match_missing_pin` — remove a pin; expect `missing_pin`.
- `test_match_box_count_mismatch_blocks_match` — candidate has 3 boxes,
  template has 2 → distance ≫ threshold → `find_best_match` returns
  None (under default threshold).
- `test_find_best_match_picks_lowest_distance` — 2 templates, one
  closer; expect closer one.
- `test_find_best_match_role_filter_applied` — seed_role="filter"
  should not match a `role="passive"` template.
- `test_find_best_match_returns_none_above_threshold` — candidate
  unrelated to any template; expect None.
- `test_find_best_match_threshold_inf_returns_closest` — same input
  as above, but `threshold=float("inf")` returns the closest
  template anyway.
- `test_match_solar_charger_partition_against_seed_corpus` —
  benchmark on solar_charger: how many of pmars-1's candidates
  match a seed template? Recorded as informational; assert ≥ 0
  (no hard floor; corpus too small to enforce).

## Out of scope for pmars-3

- Hungarian assignment / WL refinement for box pairing.
- Adapt operations (pmars-4).
- Stitching matched blocks into a sheet (pmars-5).
- Visual rendering of matched candidates (pmars-5 territory).

## Exit criteria

- [ ] `find_matching_issues` + `similarity_distance` + `find_best_match`
      pure + deterministic.
- [ ] All canary tests pass.
- [ ] Benchmark output recorded in test stdout for solar_charger
      against seed corpus.
- [ ] No regression on existing 547-test suite.
