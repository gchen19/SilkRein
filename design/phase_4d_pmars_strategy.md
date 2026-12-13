# Phase 4d-pmars — Hybrid corpus-based placement (PMARS) + generative fallback

Drafted 2026-04-26 after reviewing the tscircuit open-source schematic
pipeline (`schematic-match-adapt`, `schematic-corpus`). Companion to
`phase_4d_trace_solver_strategy.md`. This doc is **strategy only** —
no code shipped yet.

PMARS = **Partition / Match / Adapt / Refine / Stitch**. The
algorithmic core of tscircuit's `schematic-match-adapt`.

**Licensing:** tscircuit declares MIT at the project level
(https://tscircuit.com/ FAQ: "tscircuit is under the same
permissive MIT license as Node.js, React, and thousands of other
popular projects you are likely already using!"). Per-repo
declarations vary in completeness — `schematic-corpus` and
`schematic-trace-solver` ship explicit `LICENSE` files (MIT);
`circuit-json` and `circuit-to-svg` declare ISC in `package.json`;
`schematic-match-adapt` has no in-repo declaration. We treat the
project-level MIT statement as authoritative — we can port code
with attribution. (When porting, prefer repos with the strongest
in-repo declaration first, since those carry the cleanest
legal posture.)

## Why this exists

Two independent failure modes drove this strategy:

1. **The 4c-text-3 + 4c-keepout solar_charger render still doesn't
   look human-authored** — even with role inference engaged and
   keepout converging fully (zero residual overlaps), the layout
   reads as "parts arranged by force-directed solver" rather than
   "parts arranged by an experienced designer." Generative-without-
   examples plateaus short of the quality bar.
2. **The 57-part subsystem doesn't decompose into recognizable
   functional blocks** — Louvain subsystem inference (4c-text-3)
   identifies the subsystem boundary at the netlist level, but
   inside that subsystem the placer doesn't know that "TPS61235P + 4
   caps + L + R-divider" is a recognized boost-converter pattern.
   Without that structural recognition, the parts get spread by FR
   weights without forming the visually obvious sub-blocks a human
   would draw.

The tscircuit team solved both problems with the same insight:
**don't try to generate good layouts algorithmically — match against
a corpus of human-authored templates and adapt them**. Their
`findBestMatch` returns `null` when nothing in the corpus scores
within a similarity threshold, which assumes a fallback. That's the
hybrid.

## The hybrid in one diagram

```
                    ┌──────────────────┐
                    │  CircuitSpec     │
                    └────────┬─────────┘
                             ▼
                    ┌──────────────────┐
                    │  Partition       │  ◀── 4d-pmars-1
                    │  (sub-circuit    │
                    │   candidates +   │
                    │   residual)      │
                    └─┬─────────────┬──┘
        match-able    │             │  no template within threshold
                      ▼             ▼
              ┌────────────┐  ┌──────────────┐
              │  Match     │  │  Generative  │
              │  + Adapt   │  │  FR + K-pass │  ← unchanged 4c stack
              │  + Refine  │  │  + keepout   │
              └─────┬──────┘  └───────┬──────┘
              4d-pmars-2/3/4          │
                    │                 │
                    └────────┬────────┘
                             ▼
                    ┌──────────────────┐
                    │  Stitch          │  ◀── 4d-pmars-5
                    │  (place matched  │
                    │   blocks; lay    │
                    │   residual in    │
                    │   gaps)          │
                    └────────┬─────────┘
                             ▼
                    ┌────────────────────┐
                    │  Trace solver      │  ← 4d-trace-solver
                    │  (always-on)       │
                    └────────┬───────────┘
                             ▼
                       .kicad_sch emit
```

The **complexity threshold isn't a separate decision** — it's
emergent from the matching pipeline:

- Sub-circuit with `similarity_distance < MATCH_THRESHOLD` → corpus
  template wins
- Otherwise → falls through to generative

Adding more corpus templates lowers the threshold for what gets
matched. The corpus *is* the algorithm — quality scales with the
investment in template authoring, not with code changes.

## Current state inventory

### What's shipped (and works)

| Mechanism | Phase | What it does |
|---|---|---|
| Generative placer (FR + K11/K13/K14/K15) | 4c-1c | Force-directed + role-driven layout |
| Subsystem inference (Louvain) | 4c-text-3 | Identifies natural sub-circuit boundaries |
| Role inference | 4c-keepout-6 | Per-part role from lib_id + net topology |
| Body / annotation keepout | 4c-keepout-1/2/4 | Non-overlapping bodies + free-text |

### What's missing (the corpus gap)

| Gap | Symptom | What PMARS provides |
|---|---|---|
| **Pattern recognition** | TPS61235P + 4 caps + L + R-divider doesn't get laid out as a recognized boost converter | Match against `boost_converter` template; adopt its pin / cap orientation |
| **Stylistic conventions** | Power flows aren't visibly oriented top-to-bottom; signal flow isn't left-to-right | Templates encode conventions; matched blocks inherit them |
| **Reusable sub-circuit layouts** | Every emit re-derives layout from scratch | Cache hand-authored layouts; reuse forever |
| **Adapt ops** | Spec changes a part value or pin count → full re-layout | `adaptTemplateToTarget` makes targeted edits to a template |

K1, K2, K6 (long-running issues about subsystem-internal spacing
and bbox overlap) become solvable: the template *defines* the
intra-subsystem spacing; we don't have to derive it.

## What we adopt from tscircuit

| tscircuit primitive | SilkRoute equivalent / implementation |
|---|---|
| `InputNetlist` (boxes + connections + nets) | Adapt from `CircuitSpec`. Build a thin converter; don't change the spec. |
| `CircuitBuilder` (matchable layout primitive) | New module; chip = part, pin sides = lib_symbol pin layout, grid coords. |
| `findBestMatch` (similarity-distance per template) | Re-implement: normalize netlist, count matching issues, similarity = weighted sum. |
| `getMatchingIssues` | Re-implement: missing pin shape, wrong pin count per side, missing connection. |
| `adaptTemplateToTarget` | Re-implement: edit ops (add/remove pin, swap passive orientation, redraw connections). |
| `schematic-corpus` (90 designs) | Bootstrap with their MIT-licensed designs (translated to KiCad equivalents). Author SilkRoute-specific templates on top. |
| Partitioning (theirs is `// TODO`) | Build our own. They depend on external BPC-graph tools; we lean on subsystem inference + recurse on bounded regions. |

## Phasing

### 4d-pmars-1 — Partitioner (medium, ~1-2 sessions)

**Scope:** decompose a `CircuitSpec` into "match-candidate
sub-circuits" plus "residual." Sub-circuits are bounded by
subsystem (from 4c-text-3 inference) and further by recognizable
seed patterns (e.g., a power_mgmt IC + its surrounding decouplers
+ feedback divider).

**Implementation:**

- New module `kicad_mcp/authoring/pmars/partition.py`.
- Top-level: walk parts, group by subsystem (already populated by
  `infer_and_partition_subsystems_to_sheets`).
- Per-subsystem: identify "seed parts" (parts with role in
  `{mcu, power_mgmt, sensor}`). For each seed:
  - Walk net edges from the seed (BFS), include:
    - Decouplers on the seed's power pins (direct via K11)
    - Filter passives on the seed's signal nets
    - Resistor dividers (R + R sharing one node)
    - Inductors (filter / boost)
  - Stop expansion when a net leaves the subsystem OR when the
    part is itself a seed.
- The expanded set is one "match candidate." Remaining parts =
  residual.
- A part can belong to **at most one** match candidate. Ties
  broken by seed-role priority (mcu > power_mgmt > sensor).

**Tests:**

- 1-IC + 4 caps canary: candidate contains the IC + all 4 caps;
  residual is empty.
- 2-IC canary (sharing nothing): two separate candidates.
- 2-IC canary (sharing a net): the bridging passive belongs to
  the higher-priority seed; the lower-priority seed loses it.
- 100% residual canary: 8 free passives, no seeds. Residual = all
  8; no candidates.

**Exit criteria:**
- Pure function: `(spec) → (candidates: list[set[ref]], residual: set[ref])`.
- Coverage on solar_charger: ≥ 70% of parts land in some
  candidate (the rest go through generative).

### 4d-pmars-2 — InputNetlist + CircuitBuilder primitives (medium, ~2 sessions)

**Scope:** the matching/adaptation primitive. Mirrors tscircuit's
`InputNetlist` + `CircuitBuilder` shape but in our pure-Python
flavor.

**Implementation:**

- New module `kicad_mcp/authoring/pmars/netlist.py`:
  - `InputNetlist` dataclass: `boxes: list[Box]`, `connections:
    list[Connection]`, `nets: list[Net]`.
  - `Box`: `box_id`, `left_pin_count`, `right_pin_count`,
    `top_pin_count`, `bottom_pin_count`, `width_grid`,
    `height_grid`.
  - `Connection`: `connected_ports: list[PortRef]`.
  - `PortRef`: `box_id` + `pin_number` OR `net_id`.
- New module `kicad_mcp/authoring/pmars/builder.py`:
  - `CircuitBuilder`: holds box positions on a discrete grid,
    pin assignments per box-side, connection paths.
  - `from_netlist(netlist) -> CircuitBuilder`: empty layout
    skeleton.
  - `to_circuitspec() -> CircuitSpec`: translate back for
    emission.
- New module `kicad_mcp/authoring/pmars/normalize.py`:
  - `normalize_netlist(netlist) -> NormalizedNetlist`: sorts boxes /
    pins / connections deterministically so two structurally
    identical netlists produce byte-identical normalized output.
    Required for similarity scoring.

**Tests:**

- `InputNetlist` round-trip: build from CircuitSpec, convert back,
  expect equal nets / parts.
- Normalization deterministic: shuffle input, expect same
  normalized output.
- `CircuitBuilder` grid placement: place 3 boxes on a 5×5 grid,
  serialize to ASCII, expect stable representation.

**Exit criteria:**
- `(InputNetlist, CircuitBuilder)` are pure data; no I/O,
  deterministic.
- `to_circuitspec` + `from_netlist` round-trip preserves part
  count and net structure.

### 4d-pmars-3 — Match + similarity scoring (medium, ~1-2 sessions)

**Scope:** for each match candidate from 4d-pmars-1, find the best
template in the corpus (or `None` if nothing scores within
threshold).

**Implementation:**

- New module `kicad_mcp/authoring/pmars/matching.py`:
  - `find_matching_issues(candidate, template) -> list[Issue]`:
    detects missing pins, wrong pin count per side, missing
    connections, wrong passive orientation.
  - `compute_similarity_distance(issues) -> float`: weighted sum.
    Trivial issues (passive orientation) cheap; structural issues
    (missing connection) expensive.
  - `find_best_match(candidate, templates) -> Optional[TemplateMatch]`:
    iterate, pick lowest distance below `MATCH_THRESHOLD`.
- New module `kicad_mcp/authoring/pmars/corpus.py`:
  - Loads templates from a JSON manifest at `corpus/manifest.json`.
  - Each template: `{id, name, netlist: InputNetlist, layout:
    CircuitBuilder, source: "tscircuit/design008"|"silkroute"}`.

**Tests:**

- Identical match: candidate identical to a template. Expected:
  similarity_distance = 0.
- Missing-pin canary: template has 4 left pins; candidate has 3.
  Expected: 1 missing-pin issue, finite distance.
- No-match canary: candidate is structurally distinct from every
  template. Expected: `find_best_match` returns `None`.
- Tie-break: 2 templates equidistant. Expected: deterministic
  pick (first by template id).

**Exit criteria:**
- `find_best_match` is pure + deterministic.
- `MATCH_THRESHOLD` default tuned via solar_charger: 70-80% of
  partition candidates should match SOMETHING.

### 4d-pmars-4 — Adapt operations (large, ~2-3 sessions)

**Scope:** the matched template doesn't perfectly fit the
candidate. Apply edit operations to make it fit:

- Add a missing pin to a side
- Remove a redundant pin
- Swap a passive's orientation (R horizontal → R vertical)
- Redraw a missing connection
- Substitute a part value

**Implementation:**

- New module `kicad_mcp/authoring/pmars/adapt.py`:
  - `EditOperation` enum: `AddPinToSide`, `RemovePinFromSide`,
    `ChangePassiveOrientation`, `DrawLineBetweenPins`,
    `AddPassiveToPin`, `AddLabelToPin`, `RemoveChip`.
  - `compute_edit_operations(candidate, template) ->
    list[EditOperation]`: derives the minimal edit script.
  - `apply_edit(template, edit) -> template'`: applies one edit,
    returns new template (immutable).
  - `adapt_template_to_target(template, candidate) ->
    AdaptedLayout`: orchestrates the whole script.

**Tests:**

- Single-edit canary: candidate has 1 extra pin vs template.
  Expected: one `AddPinToSide` op; adapted layout has the pin.
- Passive-orientation: template has R horizontal; candidate's
  same R should be vertical. Expected: `ChangePassiveOrientation`.
- Multi-edit: 3 simultaneous discrepancies. Expected: 3 edits;
  adapted layout matches candidate.

**Exit criteria:**
- `apply_edit` is pure (returns new template, doesn't mutate).
- `adapt_template_to_target(t, c)` produces an `AdaptedLayout`
  whose netlist matches `c.netlist` exactly.

### 4d-pmars-5 — Stitch (medium, ~1-2 sessions)

**Scope:** combine matched + adapted blocks (from 4d-pmars-4) with
the residual (which goes through 4c generative path) into one
sheet.

**Implementation:**

- New module `kicad_mcp/authoring/pmars/stitch.py`.
- For each matched block: it has a self-consistent local layout in
  grid coords. Compute its bbox.
- Treat each block as a "macro part" in the existing K-series
  passes. K11 (decouplers), K13 (subsystem-bbox), K14 (lane-X)
  apply at the block level.
- Lay residual parts in the gaps between blocks via the existing
  FR + K-series.
- Final body-overlap audit (4c-keepout-1+2 audit) verifies blocks
  don't overlap each other or stray residual parts.

**Tests:**

- 1-block + 1-residual canary: block on the left, 1 residual part
  to the right. Expected: no overlap.
- 3-block canary: 3 matched blocks on the same sheet. Expected:
  K13-style separation between blocks; intra-block layout
  preserved.

**Exit criteria:**
- For every matched block, its internal positions are
  byte-identical to the adapted template's positions (modulo
  global translation).
- ERC stays clean; keepout warnings stay zero.

### 4d-pmars-6 — Corpus authoring (ongoing, multiple sessions)

**Scope:** build the actual corpus. **This is the bottleneck phase
— quality scales with corpus size.**

**Initial corpus targets** (priority order):

| Template | Why first |
|---|---|
| Bypass cap on a single power pin | Trivial; covers ~30% of solar_charger parts |
| LDO + input cap + output cap | Common; matches 4c-1c's regulator subsystem |
| Boost converter (IC + L + R-divider + caps) | TPS61235 in solar_charger |
| Battery charger IC + bulk caps | BQ25622 in solar_charger |
| USB-C front-end (receptacle + ESD + CC pull-downs) | Both J1/J2 in solar_charger |
| MCU + decoupler bank | STM32 in solar_charger |
| Resistor divider | Common |
| RC filter | Common |
| LED + current-limit R | 4 LEDs in solar_charger |
| Test point | Trivial; covers TP1-TP8 |

**Implementation:**

- Each template authored as a `.kicad_sch` (so KiCad-native);
  extracted via `extract_spec` to `InputNetlist`.
- Layout extracted via `extract_spec` (positions populate
  `at_mm` per the 4b-8 round-trip work).
- Stored in `corpus/<template_name>/`:
  - `template.kicad_sch` (the source)
  - `manifest.json` (metadata: name, role, seed-part lib_ids,
    description)
- Bootstrap: translate select tscircuit/`schematic-corpus` designs
  (MIT) — NOT all 90; pick ~10 that map to KiCad library symbols
  cleanly. Tag with `source: "tscircuit/designNNN"`.

**Tests:**

- Per-template extract round-trip: load template, extract netlist,
  match against itself, expect distance 0.
- Corpus-coverage smoke test: load all corpus templates, assert
  no duplicate names / IDs / lib_id signatures.

**Exit criteria:**
- Initial corpus ≥ 10 templates.
- ≥ 70% of solar_charger's partitioned candidates match some
  template.

## Testing strategy

Each sub-phase:

1. **Per-stage canary** — synthetic fixture isolating that stage's
   responsibility.
2. **Round-trip preservation** — when a candidate matches its own
   template, layout must be byte-identical to the template.
3. **Solar_charger benchmarks at every close** — track:
   - Partition coverage % (parts in candidates / total)
   - Match coverage % (candidates with finite distance / total)
   - Average similarity distance per match
   - Ratio of corpus-laid parts vs generatively-laid parts
   - ERC + keepout warning counts (must not regress)
4. **Visual regression** — pin reference renders per sub-phase
   close.

## Locked decisions

| # | Decision |
|---|---|
| 1 | **PMARS is OPT-IN, not the default.** Existing `build_project` / `infer_and_partition_subsystems_to_sheets` paths stay generative. PMARS is wired in via `infer_and_layout_via_pmars` (a new sibling function). |
| 2 | **The complexity threshold is emergent, not configured.** A sub-circuit uses corpus when it matches; falls to generative when it doesn't. We tune `MATCH_THRESHOLD` per testbed; we don't tag parts as "simple" or "complex" upfront. |
| 3 | **Author intent always wins.** A `PartSpec.at_mm` set by the caller pins the part. PMARS won't override pinned positions even if the matched template would place it elsewhere. (Decision #2 generalized from 4c-keepout.) |
| 4 | **Corpus templates are KiCad-native.** Each template is a `.kicad_sch` we author or extract. We do NOT author templates as Python data structures or JSON — round-trip from `extract_spec` is the format. |
| 5 | **Adapt operations are pure / immutable.** Each `apply_edit` returns a new template; doesn't mutate. Required for backtracking / multi-template tournament if we ever add it. |
| 6 | **MIT per tscircuit's project-level FAQ; per-repo declarations vary.** Port code with attribution where useful, preferring repos with explicit `LICENSE` files. `schematic-match-adapt`'s lack of an in-repo declaration is below the project-level MIT statement, but we still err toward originality + attribution there to keep legal posture clean. |
| 7 | **`schematic-corpus` is MIT (explicit LICENSE) — bootstrap from it.** Translate ~10 of their 90 designs to KiCad equivalents as our seed corpus. Attribute in `corpus/<template>/manifest.json` via `source: "tscircuit/designNNN"`. |

## Open questions

- **What's the right `MATCH_THRESHOLD`?** Per-issue weights × sum
  = distance. 0 means perfect match; ∞ means no shared
  structure. Recommended: tune so solar_charger's USB-C
  front-end matches with distance ~5-10; resistor-divider
  matches with distance < 2; full-board matches return None.
- **Should sheet boundaries be pre-set before partitioning, or
  emerge from match output?** A matched template might "want" its
  own sheet (e.g., a 30-part MCU subsystem). Recommended:
  partitioner respects existing sheet hints; PMARS works
  per-sheet. Multi-sheet templates deferred.
- **What happens when a part belongs to multiple match
  candidates?** Today's partitioner says one candidate wins.
  Could allow shared parts (boundary cap shared between regulator
  and MCU). Recommended: defer; one-candidate-per-part keeps
  semantics clean.
- **Corpus versioning** — when we improve a template, every
  matched layout in the wild changes. Recommended: tag templates
  with semver; `manifest.json` records template version per
  match. Migration is a separate concern.
- **Manual layout overrides** — author wants a specific corner of
  the schematic to look exactly a certain way. Today's
  `at_mm` + `criticality="high"` work. Recommended: extend to
  `pmars_template: "<name>@<version>"` to force a specific
  template even if a closer one exists.

## Out of scope

- Schematic *trace routing* — that's `phase_4d_trace_solver_strategy.md`.
  PMARS produces positions; the trace solver routes wires.
- 3D / mechanical placement (Phase 10c if/when it lands).
- PCB-side equivalents — corpus-based PCB layouts are a separate
  open problem; this phase is schematic-only.
- Auto-corpus-generation from existing designs (potentially via
  LLM extraction). Recommended: defer; ship hand-authored corpus
  first.
- Combining with embedding-based similarity (see Decision #2 of
  4c-text-3). The matching here is structural (netlist), not
  semantic (purpose strings). Different layer.

## Recommended ordering

4d-pmars-2 (primitives) → 4d-pmars-1 (partitioner) → 4d-pmars-6
(seed corpus, ~10 templates) → 4d-pmars-3 (matching) → 4d-pmars-4
(adapt) → 4d-pmars-5 (stitch)

Rationale:

- **4d-pmars-2** comes first — every other stage consumes its
  primitives. Standalone testable.
- **4d-pmars-1** gates everything else, but can ship before the
  corpus exists (test partitioner with a stubbed empty corpus).
- **4d-pmars-6 (corpus authoring)** unblocks 3/4/5. Realistic
  initial scope: 10 templates. More can be added incrementally.
- **4d-pmars-3 → 4 → 5** is the matching pipeline; ship in
  dependency order.

## Relationship to other phases

| Other phase | Relationship to 4d-pmars |
|---|---|
| 4c-1c (placer K-series) | **Fallback path.** When PMARS partitioning leaves residual or when matching returns None, residual goes through generative. K-series stays. |
| 4c-text-3 (subsystem inference) | **Pre-PMARS.** Subsystem boundaries inform the partitioner. |
| 4c-keepout-1/2/4/6 | **Composes with PMARS.** Keepout runs on the stitched output; doesn't care whether positions came from corpus or generative. |
| 4d-trace-solver | **Sibling, not coupled.** Trace solver runs after PMARS + stitch produces positions. Both phases independent. |
| Phase 6b (PCB autoroute) | Independent — schematic-side only. |

## Risk register

- **Corpus authoring is the critical bottleneck.** Quality
  ceiling = corpus size. Mitigation: invest in 4d-pmars-6 as an
  ongoing curated effort, not a one-shot phase. Bootstrap from
  tscircuit's MIT corpus to skip the cold-start.
- **Match scoring is hand-tuned.** Wrong weights produce wrong
  matches. Mitigation: regression suite of "expected match" cases
  per testbed; threshold tuned per release.
- **Stitch can fail to compose.** Block-vs-residual placement may
  produce bbox overlaps the K-series can't resolve. Mitigation:
  warn-and-best-effort per Decision #5 of 4c-keepout; bail to
  pure generative if PMARS can't compose.
- **License posture.** Project-level MIT per tscircuit FAQ; per-repo
  declarations vary. `schematic-match-adapt` has no in-repo LICENSE
  or `package.json` license field. Mitigation: prefer porting from
  repos with explicit MIT LICENSE files first; original
  implementation for `schematic-match-adapt`-flavored work where
  cleanroom legal posture is desired.

## Recommended next concrete action

Don't open a 4d-pmars sub-kickoff yet. **Ship 4d-trace-solver
first.** Reason: 4d-trace-solver fixes the single biggest visible
problem (label-and-stub clutter) and works without any PMARS
investment. It also produces the visual baseline we'd want to
evaluate PMARS against — without it, every PMARS render still
looks visually noisy regardless of placement quality.

Once 4d-trace-solver is shipped + integrated: open the
**4d-pmars-2 primitives** kickoff (smallest standalone slice).
Build out the corpus (4d-pmars-6) in parallel as ongoing
authoring work — this is a curation effort, not a coding effort,
and can run on a different timeline from the algorithmic phases.

Before any PMARS kickoff, confirm:
- License posture is still as cited (project-level MIT per FAQ;
  per-repo: MIT LICENSE files for trace-solver + corpus, ISC in
  package.json for circuit-json + circuit-to-svg, no in-repo
  declaration for match-adapt). Sanity-check by re-reading the
  upstream FAQ + repos at kickoff time.
- Whether to bootstrap from tscircuit corpus (yes recommended;
  we attribute via `manifest.json`).
- `MATCH_THRESHOLD` will be tuned, not pre-set.
