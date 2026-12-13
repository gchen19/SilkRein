# Phase 4c-text — Text-driven closed-loop strategy

Drafted 2026-04-25. Companion to `phase_4c_intent_scope.md` (R1..R21
rule engine) and `phase_4c_phasing.md` (testbed-driven rollout).

This doc is **strategy only** for the un-implemented slices, and
**status of record** for the shipped ones. It defines a text-space
layer of `.kicad_sch` annotations that the agent uses to both
*express* design intent and *evaluate* whether the emitter honored
it. The goal is to close the agentic loop: the agent's prose becomes
both the spec and the success criterion.

## Phase status

| Sub-phase | Status | What landed | Pointer |
|---|---|---|---|
| **4c-text-1** | **shipped** (2026-04-25) | `PartSpec.placement_hint` (R22) + regex parser + soft/hard force-directed wiring + parser-on-both at 1.0×/0.5× + soft-cap validator (Decision #1) + net-purpose hidden-by-default (Decision #4) + `MCP_*` prefix convention (Decision #5) + `NetSpec.show_purpose` opt-in. 22 new tests. 20 % FP rate on synthetic corpus; **0 % cue-fire rate on real human-author prose** (115-string solar_charger corpus) — under 25 % pivot threshold by a wide margin. | `renders/phase_4c_text_1/surface_report.md` ; `solar_charger/extracted_with_purposes.report.md` ; `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_text_1_shipped.md` |
| **4c-text-2** | in flight | Tier 2 + Tier 3 driver/consumers + R8 driver-aware shape upgrade + `MCP_*` BOM stripper. R23/R24/R25 in the rules table. | `design/phase_4c_text_2_kickoff.md` |
| **4c-text-3** | **shipped + round-trip validated** (2026-04-25, pivoted) | Subsystem inference via **Louvain on weighted net graph** — pivoted from embedding-based after the model-selection protocol's label-leak surfaced (real text-only accuracy was 56–62 %, not 93.9 %). Corpus-direct accuracy: 100 % (per-sheet-deduped nets); end-to-end round-trip on the real merged-net spec: **81.7 %** with ERC-clean output (the 18 % miscategorization is electrically defensible — U5/U6 follow control signals to MCU; switched +3V0 caps follow rail topology to charger). Pure networkx — no torch / model dep. `infer_subsystems_from_nets` + `infer_and_partition_subsystems_to_sheets` shipped; closes K20 as side-effect. 10 new tests. | `design/phase_4c_text_3_model_selection.md` (model selection + round-trip validation report) ; `kicad_mcp/kicad_mcp/authoring/subsystem_inference.py` ; `tests/test_subsystem_inference.py` ; `scripts/roundtrip_solar_charger_inference.py` |
| **4c-text-4** | pending | Self-review sub-agent (Pattern C). LLM-driven mismatch detection, three-tier confidence (Tier 1+2 ship; Tier 3 deferred until logged data exists). | strategy doc §4c-text-4 below |

## Why this exists

The R1..R21 rule engine reads structured fields (role, subsystem,
direction, net_style, dnp) and produces visual primitives. That
covers about 70% of what makes a schematic legible. The remaining
30% is *rationale* — the kind of comment a senior engineer leaves in
a design review:

> "C12 is the bulk cap; place it before the LDO so the inrush
> current path is short."

Today that information lives in three places, each lossy:

- The agent's transient context (lost between sessions)
- A separate design-notes Markdown file (drifts out of sync with
  the schematic)
- Comments in the spec JSON (never reach the schematic)

R21 (Phase 4c-annotate, shipped as `bc00235`) introduced
`PartSpec.purpose` and `NetSpec.purpose` — free-form prose that
round-trips through `.kicad_sch` as native primitives. R21 is the
storage layer; this doc defines what to *do* with it.

## The closed loop, in one diagram

```
       ┌──────────────────────┐
       │ agent writes spec    │
       │  (parts, nets,       │
       │   purpose strings)   │
       └──────────┬───────────┘
                  │
                  ▼
       ┌──────────────────────┐
       │ rule engine emits    │
       │  .kicad_sch with     │
       │  layout informed by  │
       │  parsed purposes     │
       └──────────┬───────────┘
                  │
                  ▼
       ┌──────────────────────┐
       │ render PNG +         │
       │  ERC + extract back  │
       └──────────┬───────────┘
                  │
                  ▼
       ┌──────────────────────┐
       │ agent self-reviews:  │ ◀──── new step the loop unlocks
       │  for each purpose    │
       │  string, does the    │
       │  layout match?       │
       └──────────┬───────────┘
                  │
       ┌──────────┴───────────┐
       │                      │
   matches                mismatch
       │                      │
       ▼                      ▼
    commit              revise spec
                        (loop)
```

The novel piece is the **self-review step**. The rule engine alone
gives ERC-clean as the success criterion; ERC-clean doesn't mean
*legible*. Purpose strings let the agent express what *legible*
means for this design, then check after-the-fact whether the emit
honored it.

## The text-space fields

R21 ships `purpose` on parts and nets. This doc proposes a richer
catalog of text fields, each with a clear consumer (rule engine,
self-review, or both). All fields are optional; missing ones leave
behavior unchanged. All round-trip through `.kicad_sch` via
`(property …)` or prefix-tagged `(text …)`.

### Tier 1 — shipped (R21, 4c-annotate)

| Field | Carrier | Used by | Status |
|---|---|---|---|
| `PartSpec.purpose` | `(property "Purpose" "...")` on symbol | Self-review (does layout match?); also fed into the R22 placement parser at half weight (Decision #6). | **shipped** in 4c-annotate; parser-fed in 4c-text-1 |
| `NetSpec.purpose` | `(text "Purpose: <name>: ..." …)` near label | Self-review. Hidden by default (Decision #4); `NetSpec.show_purpose=True` opts in to a visible legend. | **shipped** in 4c-annotate; hide-by-default added in 4c-text-1 |

### Tier 2 — partially shipped (4c-text-1) + in-flight (4c-text-2)

| Field | Carrier | Consumer | Status |
|---|---|---|---|
| `PartSpec.placement_hint` | `(property "MCP_PlacementHint" "...")` (hidden, prefix-stripped from BOM) | rule engine R22 — regex parser extracts soft + hard cues into the force-directed placer | **shipped** in 4c-text-1 |
| `PartSpec.criticality` | `(property "MCP_Criticality" "high\|medium\|low")` (hidden, prefix-stripped from BOM) | rule engine — high pins `at_mm` exactly, medium boosts attractive-edge weights 1.5×, low is metadata-only | in flight (4c-text-2) |
| `NetSpec.length_class` | `(property "LengthClass" "short\|matched\|long_ok")` (no prefix — interesting to humans) + `(netclass_flag "<class>" …)` on a wire endpoint | rule engine + PCB — schematic hint that propagates to PCB autoroute via the netclass_flag primitive (R12 was deferred; R24 closes it) | in flight (4c-text-2) |

### Tier 3 — `driver`/`consumers` in-flight (4c-text-2); rest pending

| Field | Carrier | Consumer | Status |
|---|---|---|---|
| `NetSpec.driver` | `(property "Driver" "<ref>/<pad>")` on first label endpoint (no `MCP_` prefix — connectivity intent is reviewable by humans) | rule engine R8 — explicit driver wins over shape inference (output on driver's sheet, input on every other participating sheet); resolves the R8 deferred direction-inference work from 4c-3b | in flight (4c-text-2) |
| `NetSpec.consumers` | `(property "Consumers" "<ref>/<pad>,...")` (no prefix) | self-review — compares documented consumer list against actual nodes; flags missing/extra connections | in flight (4c-text-2) |
| `PartSpec.alternates` | `(property "Alternates" "JSON: [...]" )` (no prefix) | self-review + BOM | pending (no slice assigned) |
| `ProjectSpec.design_intent` | `(text_box "DesignIntent: ..." …)` on root sheet | self-review — project-level rubric ("this is a low-power solar-charged sensor; battery first, MCU second") | pending (no slice assigned) |

### Tier 4 — proposed for 4c-text-3 (the agentic critic)

| Field | Carrier | Consumer | Why |
|---|---|---|---|
| `PartSpec.assumes` | `(property "Assumes" "...")` | self-review | Captures what the agent *thought* was true when it placed the part: "assumes external pull-up on SDA via R12". Self-review checks the assumption — does R12 exist? Is it on SDA? |
| `PartSpec.rationale_history` | `(property "RationaleHistory" "JSON")` | introspection | Append-only log of why the agent made each spec change. Lets a future session understand *why*, not just *what*, was done. |
| `NetSpec.expected_topology` | `(property "Topology" "star\|daisy\|bus\|tree")` | rule engine + self-review | The agent declares the topology it intended; the renderer can warn if the placed wire actually goes daisy when star was specified. |

## How the rule engine consumes text

Three patterns, in order of cost:

### Pattern A — Regex-driven structured cue extraction

For Tier 2 placement_hint and similar fields with a small grammar:

```
Pattern              Extracts to placer
─────────────────────────────────────────
"near U7"           attractive edge to U7's centroid, weight 0.8
"within N mm of X"  attractive edge to X with distance penalty above N
"top edge"          fixed-Y constraint at sheet top + sheet_h * 0.1
"avoid right side"  forbidden region: x > sheet_w * 0.7
"adjacent to <ref> pad <pad>" snap to pad coord ± 2 mm
```

40–60 lines of regex + a small grammar table. No ML.

### Pattern B — Embedding-based clustering for subsystem inference

For Tier 1 purpose strings without explicit subsystem tags:

- Embed each part's purpose with a small model (sentence-transformers
  `all-MiniLM-L6-v2`, ~80 MB, fast on CPU)
- Cluster via cosine similarity on the part graph
- Compare clusters to net-graph communities (Phase 4c-4 Louvain)
- High agreement → confident subsystem assignment
- Low agreement → flag to the agent for explicit annotation

Replaces the planned 4c-4 inference work. Reuses the embedding for
self-review (see below).

### Pattern C — LLM-driven self-review

For Tier 4 rationale fields and end-of-loop sanity:

After emit + render, the agent (or a sub-agent) is given:

- The rendered PNG
- The full spec with purposes
- A rubric: *"For each part with a purpose, does the rendered position
  honor it? For each net with a purpose, does the connectivity
  match?"*

The sub-agent returns a list of mismatches. The main agent decides
which to act on, revises the spec, and re-emits. This is the closing
of the loop.

This pattern doesn't need any new infrastructure beyond what
`render_schematic` + `describe_part` / `describe_net` already provide.
The agent's reading of the PNG plus the textual context is sufficient.

## What "closed-loop" means in practice

A session looks like:

1. **Author** — agent emits initial spec from a high-level description
2. **Build** — `build_project` runs; produces `.kicad_sch` + `.kicad_pcb`
3. **Verify** — ERC + DRC pass / fail (existing)
4. **Render** — `render_schematic` produces PNG (existing)
5. **Reflect** *(new)* — agent reads its own purposes back via
   `describe_part` / `describe_net`, compares to PNG and to the spec's
   `expected_topology` / `Consumers` / `Assumes` fields
6. **Revise or commit** — if reflection finds mismatches, agent
   revises spec (preserving purposes through the lockfile) and goes
   back to step 2; otherwise commits

Step 5 is what unlocks "agentic creativity in this craft" — the agent
isn't just emitting and hoping; it's grading its own output against
the rubric *it itself wrote*. The text fields are how that rubric
gets carried forward across emit ↔ extract cycles.

## Failure modes and mitigations

**Hallucinated purposes that don't match reality.** An agent could
write `"placed near U7 for short trace"` when the part is actually 30 mm
from U7. Mitigation: self-review explicitly compares purpose claims to
emitted geometry and flags mismatches as errors. Treat purpose as a
*claim* the agent is making, which the build step gets to verify.

**Purpose drift on edits.** Agent edits the placement, doesn't update
the purpose. Mitigation: self-review catches the mismatch at emit
time. Bonus: `RationaleHistory` field captures the agent's reasoning
about *why* it changed the placement, which often reveals a stale
purpose.

**Verbosity inflation.** Agent writes 3-paragraph purposes when one
sentence would do. Mitigation: render rule (≤ 60 chars visible, > 200
moved to property only) discourages overlong inline strings. Self-
review prompt limits the rubric to actionable claims.

**Cost.** Embedding model loads + sub-agent self-review calls add
latency to the build loop. Mitigation: embeddings cache to disk;
self-review is opt-in (only on commit, not on every iteration).
Embedding cache invalidates only when purpose text changes.

**Conflict with rule-engine determinism.** Test fixtures rely on
byte-identical re-emit. Self-review and embedding-based inference
must be opt-in and disabled by default in tests, gated behind
`CircuitSpec.layout_options.text_driven_layout: bool = False` until
the corpus stabilizes.

## Phasing

This strategy unfolds across 3–4 sub-phases, sized for one to two
sessions each. Each phase ships incrementally; none requires the
later phases to land first.

### 4c-text-1 — placement_hint regex parser (small, ~1 session) — **SHIPPED**

Landed Pattern A in one session (2026-04-25). See
`renders/phase_4c_text_1/surface_report.md` for the full slice-close
report and the memory record at
`~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_text_1_shipped.md`.

Shipped:

- `PartSpec.placement_hint: Optional[str]` field. Round-trip via
  `(property "MCP_PlacementHint" …)` (per Decision #5; agent-
  only, stripped from BOM).
- Soft-cap validation: warn above 200 chars, reject above 500
  (Decision #1). Same cap applies to `purpose`.
- Hidden-by-default emission (Decision #4): `(hide yes)` on the
  property's effects.
- A new `_parse_placement_hint(text: str, refs: set[str]) -> list[PlacementConstraint]`
  helper that returns soft constraints from a small grammar.
- The parser runs on **both** `placement_hint` and `purpose`
  (Decision #6) — explicit channel for precision, embedded cues
  for natural prose. Cues from `purpose` get half the weight of
  cues from `placement_hint` (the explicit channel is more
  trusted).
- Wiring into `_place_parts`'s force-directed pass — constraints
  become extra attractive edges or hard pin constraints.
- Tests: 5+ canaries (`"near U7"`, `"top edge"`, `"avoid right"`,
  `"within 2 mm of C5 pad 1"`, `"adjacent to U3 pad 4"`) verify
  the placer's output coordinates respect the hint within ±5 mm.
- Cap-violation test: a 600-char placement_hint raises
  `ValueError` from `parse_spec`.
- Net-purpose hide test: existing 4c-annotate `(text "Purpose:
  ...")` output gets `(hide yes)` retrofitted; rendered PNG no
  longer shows the prose.

Out of scope: embedding model, self-review, criticality.

### 4c-text-2 — driver/consumers + criticality + length_class + MCP_* BOM stripper (small, 1 session) — **IN FLIGHT**

Kickoff doc at `design/phase_4c_text_2_kickoff.md`. Lands the rest of
Tier 2 and the Tier 3 driver/consumers, plus closes the BOM-stripping
loose end from 4c-text-1 (Decision #5). Ships:

- `NetSpec.driver`, `NetSpec.consumers`, `PartSpec.criticality`,
  `NetSpec.length_class`.
- `R8` direction inference upgraded: explicit driver wins over
  shape inference (closes the deferred work from 4c-3b).
- `criticality="high"` parts pinned to exact `at_mm` coordinates
  during force-directed placement; `criticality="medium"` boosts
  attractive-edge weights 1.5×.
- `length_class` propagates to PCB via `netclass_flag` (existing R12
  primitive, currently deferred — R24 closes it).
- `MCP_*` BOM stripper in `cli.py::export_bom`: post-processes
  kicad-cli's CSV output to drop columns whose headers start with
  `MCP_` (Decision #5). `Purpose` / `LengthClass` / `Driver` /
  `Consumers` survive (no prefix); `MCP_PlacementHint` /
  `MCP_Criticality` get stripped.

### 4c-text-3 — embedding-based subsystem inference (medium, 2–3 sessions)

Lands Pattern B. Ships:

- Sentence-transformer dependency (added to `requirements.txt`,
  optional via extras).
- `infer_subsystems_from_purposes(circuit) -> dict[str, str]` helper.
- Integrated into `partition_subsystems_to_sheets` as a fallback
  when explicit subsystems are missing.
- Embedding cache at `<project>/.kicad_mcp_embed_cache.json`.
- Tests: golden cluster on a synthetic spec with 8 parts, 3 themes.

This subsumes part of Phase 4c-4 (auto-inference fallback). The
remaining 4c-4 scope (un-annotated full-board inference) becomes
"4c-4 minus the Louvain dependency, since embeddings already cluster
well enough."

### 4c-text-4 — self-review sub-agent (medium, 2 sessions)

Lands Pattern C. Ships:

- New `kicad_mcp.review.self_review(project_path) -> list[Mismatch]`
  helper.
- Calls a sub-agent (Claude API or local) with the rendered PNG +
  spec + rubric.
- Mismatches surface as a JSON list the calling agent can
  programmatically act on.
- Opt-in via `--review` flag on the build CLI; not run during tests.

This phase is more research-grade than the prior three — the rubric
prompt is the hard part. Treat the first version as a baseline to
iterate on.

### Out of scope for this strategy doc

- 3D-model awareness (Phase 10c).
- Routing-quality feedback (Phase 6c when it lands).
- Real-time UI for purpose editing. CLI + spec edit + re-emit is the
  loop for v1.
- Cross-design analogy / "have you used a circuit like this before"
  (interesting but adds a vector store dependency that's hard to
  maintain).

## Resolved decisions (was: open questions)

These were the open questions when this doc was first drafted; they
got resolved in the design conversation that followed and are now
captured as locked decisions. Decisions #1, #4, #5, #6 are
**implemented in 4c-text-1** (see surface report); #2 and #3 are
strategy commitments awaiting the slice that consumes them.

### 1. Field length limits + verbosity impact

**Storage limit.** KiCad's `(property "..." "...")` accepts UTF-8
strings of effectively unbounded length — the format spec doesn't
impose a cap, dynamic allocation throughout. Practical ceiling is
file-size budget: `.kicad_sch` files start to feel sluggish past
~5 MB, which translates to roughly 10 KB of property text per part
across a 500-part design. **For a single field on a single part,
anything up to ~2 KB is safe.**

**LLM behavior is the real constraint.**

- *Reading purposes back.* A 500-char purpose is ~125 tokens *per
  part*. A 100-part design with verbose purposes everywhere can
  burn 30 K tokens just on prose during a self-review pass — half
  a Claude API call's prompt budget gone before the rubric starts.
- *Writing purposes.* Long purposes drift. *"This is the bulk
  decoupling capacitor for U7's VDD supply pin, sized at 10 µF
  based on the BQ25622 datasheet..."* (280 chars) compresses to
  *"Bulk decoupling for U7 VDD; bottom layer for low loop area"*
  (60 chars) without losing actionable information.

**Decision: spec validator enforces a soft limit per field — warn
above 200 chars, reject above 500.** Force the agent to compress.
Long-form rationale (datasheet refs, design history, paragraph
prose) goes in `rationale_history` (Tier 4) which is structurally
a JSON list of dated entries — each entry capped, the list grows
over time. Agent gets prose space without breaking the per-field
limit.

### 2. Embedding model choice — empirical, not theoretical

The size × speed × quality tradeoff:

| Model | Size | Speed (CPU, 100 parts) | Quality on engineering text |
|---|---|---|---|
| `all-MiniLM-L6-v2` | 80 MB | ~0.3 s | Adequate. Trained on Q&A + general web. |
| `all-mpnet-base-v2` | 420 MB | ~1.5 s | Better. Catches subtler distinctions. |
| `text-embedding-3-small` (OpenAI API) | 0 MB local | ~0.5 s + network | Best, but adds API dependency for a single feature. |

**Decision: pick by experiment, not by reading model cards.**
Concrete protocol — Phase 4c-text-3 first action:

1. Take solar_charger's 115 parts after R21 + R7 annotation.
2. Embed `purpose + role + subsystem` concatenation with both
   `MiniLM` and `mpnet`.
3. Cluster each result via cosine-distance hierarchical clustering,
   cut at the level that gives 4 clusters (matching the author's
   4-sheet partition).
4. Score: how many parts land in the cluster the human assigned?

Whichever scores ≥ 90% wins. If both pass, pick `MiniLM` (smaller,
faster — agent overhead matters when self-review fires every
iteration). If neither passes, embedding is wrong for this domain
and we fall back to Louvain on the net graph (Phase 4c-4's original
plan). One-time evaluation; ship the chosen model as a fixed
dependency.

### 3. Self-review confidence — three-tier dynamic tuning

A single global threshold can't work — a 5-part LED indicator
tolerates more layout sloppiness than a 200-part SBC where signal
integrity matters. Three layered tunings:

**Tier 1 — per-design baseline.** `ProjectSpec.review_strictness:
"low" | "medium" | "high"`, default `"medium"`:
- `low`: act on confidence ≥ 0.85 only
- `medium`: ≥ 0.70
- `high`: ≥ 0.55

The agent picks based on `design_intent` ("low-power IoT prototype"
→ low; "automotive ECU" → high). Coarse dial.

**Tier 2 — per-rubric category.** Different mismatch types warrant
different thresholds even within one design. The sub-agent emits
both `confidence` and `category`; main agent uses
`category_thresholds[mismatch.category]`:
- `connectivity_violation` → 0.0 (always act)
- `placement_critical` (e.g. decoupling not adjacent to IC) →
  strictness floor − 0.10
- `placement_cosmetic` (e.g. label position 2 mm off) →
  strictness floor + 0.20
- `style_drift` → 0.95 (only near-certainty)

**Tier 3 — adaptive feedback.** Each commit logs which mismatches
were acted on and which were skipped. After ~10 commits per
category, compute the actual hit rate and adjust per-category
thresholds. Slow learning loop, lives in
`<project>/.kicad_mcp_review_calibration.json`.

**Decision: ship Tier 1 + Tier 2 in 4c-text-4 v1; defer Tier 3
until we have logged data.** Don't ship adaptive tuning without
evidence to tune against.

### 4. Visibility — hidden by default

**Decision: all MCP-generated text hidden by default via
`(effects (font ...) (hide yes))`.** Currently
`_emit_custom_properties` already emits `(hide yes)` on Subsystem /
Role / Purpose properties; rev R21's net-purpose `(text …)`
emission to also default to hidden.

Add `NetSpec.show_purpose: bool = False` opt-in for the rare case
where the agent wants the prose visible (e.g. *"system reset,
active-low"* as a legend). Default is hidden — the field exists
for the agent loop, not for human readers of the rendered PDF.

This also resolves the previous "rendering threshold for long
purposes" question by punting on it: there's no threshold because
we don't render purposes by default. If `show_purpose=True` is set,
render verbatim and let the agent deal with overflow. Revisit a
"smart truncation" rule later if the use case actually appears.

### 5. BOM exclusion via `MCP_` prefix convention

The BOM is for the manufacturer; placement-and-rationale fields
are for the design loop. Mixing them clutters the BOM, leaks
design IP into a doc shared with vendors, and makes diffs noisy.

**Decision: properties prefixed with `MCP_` are layout/agent-only;
the BOM exporter strips them.**

| Field | Property name | In BOM? |
|---|---|---|
| `purpose` (rationale a human reviewer should see) | `Purpose` | yes |
| `placement_hint` | `MCP_PlacementHint` | no |
| `criticality` | `MCP_Criticality` | no |
| `assumes` | `MCP_Assumes` | no |
| `rationale_history` | `MCP_RationaleHistory` | no |
| `Subsystem`, `Role` (4c-3a) | (no prefix — already shipped) | yes |

Implementation: ~20-line post-processor in `cli.py::export_bom`
that strips `MCP_*` columns before the CSV is written.

The split clarifies the mental model: `Purpose` is *"rationale a
human reading the schematic should see"*; `MCP_*` is *"context the
agent uses internally."* Two audiences, two namespaces.

### 6. `purpose` and `placement_hint` — keep separate, but parse both

**Decision: keep them as distinct fields. The placement parser
runs on BOTH `placement_hint` (high-signal explicit channel) and
`purpose` (embedded cues fallback).**

Why separate stays better than merge:

*Pro merge:* one field is less cognitive overhead for the agent;
cues stay co-located with rationale; existing R21 specs benefit
without migration.

*Con merge — and this wins:* parser hits more false positives
(*"similar to the part near U7 in the prior revision"* extracts
`near U7` as a directive); self-review can't easily separate
*"did the placement hint get honored?"* from *"does the purpose
match the layout?"*; length-cap pressure increases when one field
carries both why and where.

**The parser-on-both compromise gets the best of both worlds.**
Explicit `placement_hint` is the precise channel for agents that
want to be exact. Embedded cues in `purpose` are the fallback for
naturally-written prose. The agent learns the structured channel
through usage but isn't required to use it from day one.

The risk is asymmetric: separating later (extracting
`placement_hint` retroactively from `purpose` strings) is harder
than running the parser on both fields from day one. Keep them
separate.

## Locked decision summary

| # | Decision | Status |
|---|---|---|
| 1 | Soft cap purpose-style fields at 200 chars; reject at 500. Long rationale goes in `rationale_history` (JSON list, Tier 4). | **shipped** in 4c-text-1 (`_validate_text_field`, applies to `purpose` AND `placement_hint`) |
| 2 | Test `MiniLM` and `mpnet` on solar_charger; pick whichever scores ≥ 90% on cluster-vs-author match. Ship as a fixed dep. | **failed → pivoted to Louvain on weighted net graph** (4c-text-3 ran 2026-04-25). Initial run reported 93.9 % but the protocol's `purpose + role + subsystem` feature string leaked the label. Real text-only accuracy is 56–62 %, well below threshold. Per the strategy doc fallback, switched to Louvain on the weighted full-net graph (edges sized `1/(N-1)` so GND doesn't dominate); scores **100 %** on the same corpus. Pure networkx — no torch / model dep. See `design/phase_4c_text_3_model_selection.md` for the full audit trail. |
| 3 | Three-tier strictness: per-design baseline + per-category thresholds + adaptive feedback (defer Tier 3 until logged data exists). | pending (4c-text-4) |
| 4 | Hide all MCP-generated text by default. Opt-in `NetSpec.show_purpose=True` for the legend case. | **shipped** in 4c-text-1 (net-purpose `(text …)` defaults to `(hide yes)`; `MCP_*` properties also hidden) |
| 5 | `MCP_` prefix convention. Post-processor strips `MCP_*` columns from BOM output. `Purpose` (no prefix) stays in BOM. | prefix convention **shipped** in 4c-text-1; BOM post-processor in flight (4c-text-2) |
| 6 | Keep `placement_hint` and `purpose` separate. Run the placement parser on both — explicit channel for precision, embedded cues for natural prose. | **shipped** in 4c-text-1 (parser invoked at 1.0× on `placement_hint`, 0.5× on `purpose`). Validated on 115-string solar_charger corpus: parser-on-purpose is essentially silent (0 cue-fires) on natural descriptive prose because authors write *what each part does*, not *where it goes*. That's the right behavior — the parser is silent until invited. The 25 % pivot threshold is comfortably safe. |

## Recommended next concrete action

4c-text-1 shipped. **Currently in flight: 4c-text-2** — kickoff at
`design/phase_4c_text_2_kickoff.md`. After 4c-text-2 closes, the
next prerequisite for 4c-text-3 (embedding-based subsystem
inference) is a manual R21 annotation campaign on solar_charger so
the embedding model has ground truth to score against.

## Relationship to shipped work

| Shipped slice | What it gave 4c-text |
|---|---|
| R7/R16 (custom properties) | The carrier for all Tier 2/3/4 fields |
| R21 (Phase 4c-annotate) | The first prose carrier (purpose); validates that round-trip works |
| `describe_part` / `describe_net` | The agent's read-path during self-review |
| `render_schematic` (Phase 4b-2) | The visual artifact self-review judges against |
| Phase 4c-4 (inference) | Replaceable by 4c-text-3 embedding clustering |

## Why not just put this in `phase_4c_intent_scope.md`?

The intent scope doc lives in *rules* — deterministic transformations
from spec to primitive. The text-driven loop is qualitatively
different: it's a probabilistic feedback mechanism with embeddings
and LLM self-review, neither of which fits "trigger → emit →
intent." Keeping it in its own doc lets the rule engine stay
auditable while the text loop iterates separately.

When 4c-text-1 ships, the placement_hint parser becomes a determini­
stic rule (call it R22) and gets added to `phase_4c_intent_scope.md`.
The fuzzier parts (R23 self-review, etc.) stay here.
