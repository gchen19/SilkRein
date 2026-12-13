# Phase 4d-pmars-5 sub-kickoff — Stitch + build_via_pmars

Companion to `design/phase_4d_pmars_strategy.md`. Pmars-2 / -1 / -6 /
-3 / -4 are shipped (commits `0980208`, `d2a29eb`, `f139d0e`,
`f8d4c72`, `fd1e8c0`). This slice is the **visible payoff** —
composing matched-template layouts with residual generative output
through `build_project` so the user can finally render and evaluate.

## Why this slice

Until now PMARS produces only data structures. Pmars-5 turns those
into a `CircuitSpec` that flows through the existing
`build_project` → `kicad-cli sch erc` → `render_schematic` pipeline.
This is the first PMARS slice with **rendered PNGs** to evaluate.

## Module surface

`kicad_mcp/authoring/pmars/stitch.py`:

```python
@dataclass(frozen=True)
class StitchedBlock:
    """One adapted-template block placed on the sheet."""
    candidate_seed_ref: str
    template_id: str
    distance: float
    edits: tuple[EditOperation, ...]
    member_refs: tuple[str, ...]
    origin_mm: tuple[float, float]   # block's top-left in sheet coords

@dataclass(frozen=True)
class PmarsTrace:
    """Diagnostic record of what pmars-5 did to a spec."""
    blocks: tuple[StitchedBlock, ...]
    residual_refs: tuple[str, ...]
    unmatched_candidates: tuple[str, ...]   # candidates with no template match

def stitch(
    spec: CircuitSpec,
    corpus: tuple[Template, ...],
    *,
    block_spacing_mm: float = 30.0,
    block_origin_mm: tuple[float, float] = (50.0, 50.0),
    threshold: float = DEFAULT_MATCH_THRESHOLD,
) -> tuple[CircuitSpec, PmarsTrace]:
    """Run partition → match → adapt → stitch; return a CircuitSpec
    plus the trace.

    The returned spec carries `at_mm` pinned + `criticality="high"`
    on every part that landed in a matched block. Residual parts
    are pass-through. Caller hands the spec to `build_project`.
    """
```

Plus a thin convenience wrapper at `kicad_mcp.authoring.build_via_pmars`:

```python
def build_via_pmars(
    spec: dict | CircuitSpec,
    corpus_root: Path | str,
    out_dir: Path | str,
    *,
    project_name: str = "project",
    block_spacing_mm: float = 30.0,
    threshold: float = DEFAULT_MATCH_THRESHOLD,
    **build_project_kwargs,
) -> dict:
    """Load corpus, stitch, then build_project. Returns build_project's
    result dict augmented with `pmars_trace`."""
```

## Stitch algorithm

1. **Partition** `spec` via `partition_into_candidates`.
2. For each candidate (in deterministic order: priority then ref):
   - **Match** against the corpus (filtered to `seed_role` —
     templates with role=composite always eligible).
   - **Adapt** the matched template via `adapt_template_to_target`.
     Skip the candidate if box-count mismatch.
3. **Lay out blocks** — each adapted block is a `CircuitBuilder`
   with grid coords. Compute each block's bbox + place blocks on
   the sheet at `block_origin_mm + (i * block_spacing_mm, 0)` for
   horizontal lay-out. (V1 is single-row; multi-row + intelligent
   placement is a follow-up.)
4. **Pin part positions** — for each part `p` whose `ref` is in some
   block's `member_refs`:
   - `at_mm = block.origin_mm + (gx, gy) * grid_pitch_mm` from the
     block's `CircuitBuilder.box_positions[ref]`.
   - `criticality = "high"` — the existing placer (`PartSpec.criticality`
     handling in `place.py`) pins these positions exactly.
5. **Residual parts** stay unchanged — generative placer handles
   them. Author intent (existing `at_mm` set by the user) is
   preserved per Decision #3 of strategy doc.

## Conflict handling

A part may appear in a matched block AND have an author-set `at_mm`.
Per strategy-doc Decision #3 ("author intent always wins"), the
author's `at_mm` takes precedence — pmars-5 won't overwrite. Document
this in the trace: `StitchedBlock` records intended position; if
spec already pinned the part, the trace flags `pinned_by_author=True`
on the block.

For v1, simpler: pmars-5 simply doesn't pin if the spec already had
non-default `at_mm`. The default at_mm is `(100.0, 50.0)` per
`PartSpec.at_mm = (100.0, 50.0)` — anything else is treated as
author intent.

## Decisions locked

| # | Decision |
|---|---|
| 1 | **Single-row block layout in v1** — blocks placed at `(origin_x + i*spacing, origin_y)`. Multi-row + bin-packing deferred. |
| 2 | **`criticality="high"` is the pinning mechanism** — reuses the existing 4c-text-2 R23 path; pmars-5 doesn't introduce a new pinning surface. |
| 3 | **Author intent wins** — pre-existing non-default `at_mm` in the spec is not overwritten. |
| 4 | **Stitch is a CircuitSpec → CircuitSpec transformer.** It doesn't call `build_project` itself — that's `build_via_pmars`'s job. |
| 5 | **`build_via_pmars` accepts a corpus root path, not a pre-loaded corpus tuple.** Callers without a corpus to load (test cases) use `stitch` directly. |
| 6 | **PmarsTrace is informational, not control flow.** `stitch` always returns; the trace lets the caller introspect for tests / debug renders. |
| 7 | **Renders land in `renders/phase_4d_pmars/pmars_5_stitch/`** via `kicad_mcp.render_dir.render_dir("phase_4d_pmars", "pmars_5_stitch/<fixture>")`. |

## Tests

- `test_stitch_no_candidates_pass_through` — spec with no seeds → returned spec equals input; trace has empty blocks + all parts in residual.
- `test_stitch_single_block_pins_positions` — divider spec + matching template → stitched spec has `at_mm` set per template + `criticality="high"`.
- `test_stitch_residual_unchanged` — divider + 2 unrelated free passives → divider parts pinned, free passives untouched.
- `test_stitch_unmatched_candidate_falls_through` — candidate that matches no template → goes to residual; trace records `unmatched_candidates`.
- `test_stitch_author_at_mm_preserved` — pre-pinned part stays pinned (Decision #3).
- `test_build_via_pmars_smoke_render_canary` — divider fixture goes through `build_via_pmars` + `render_schematic`. Output PNG lands in `renders/phase_4d_pmars/pmars_5_stitch/divider_canary/`. ERC clean. Visual eyeball is the user's call.

## Out of scope

- Multi-row block layout / bin-packing.
- Block-vs-block overlap detection (deferred — relies on existing 4c-keepout passes which run inside `build_project`).
- Adapted-block layout polishing (e.g. de-overlapping a matched-template block's internal positions when the adapt edits push them out of bounds).
- Stitch on multi-sheet projects — v1 stitches single-sheet only.

## Exit criteria

- [ ] `stitch` is pure (no IO) — reads CircuitSpec + corpus, returns
      CircuitSpec + trace.
- [ ] `build_via_pmars` produces a `.kicad_sch` that renders cleanly
      (zero ERC errors) for the divider canary.
- [ ] Render PNG lands in
      `renders/phase_4d_pmars/pmars_5_stitch/divider_canary/`.
- [ ] No regression on existing 568-test suite.
