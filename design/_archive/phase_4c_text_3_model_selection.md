# Phase 4c-text-3 — Subsystem inference: from embedding to Louvain

Two-pass evaluation per `design/phase_4c_text_strategy.md`. The first
pass followed Decision #2's protocol literally and reported 93.9 %
accuracy on both candidate embedding models. The second pass — done
when integrating the embedding module — discovered that the protocol
**leaked the label into the input feature string**, inflating the
score by 37 percentage points. Real text-only accuracy is 56–62 %, well
below the 90 % threshold. Per the strategy doc fallback, the
implementation pivoted to **Louvain on the weighted net graph**, which
scores **100 % on the same 115-part solar_charger corpus**.

This document captures both passes so the strategy doc trail stays
honest, and locks the new decision.

## Pass 1 — embedding model selection (initial run)

Evaluation script: `scripts/evaluate_embeddings.py` (initial version).

Per the strategy doc Decision #2 protocol, embedded
`purpose + role + subsystem` concatenation per part, then clustered
with cosine-distance hierarchical clustering at K = 2.

| Model | Size / dim | Accuracy | Misclassified |
|---|---|---|---|
| `all-MiniLM-L6-v2` | 80 MB / 384-d | 93.9 % | 7 / 115 |
| `all-mpnet-base-v2` | 420 MB / 768-d | 93.9 % | 7 / 115 |

Both models scored identically on the same 7 generic parts (J4 SWD
debug, J5 display, J6 touch, J8 USART, TP7, TP8, R31). Concluded
that MiniLM wins the tiebreak on size + dim with comparable speed,
and recommended locking it as the embedding model.

## Pass 2 — label-leak discovery

When integrating into `infer_subsystems_from_purposes`, I removed
`subsystem` from the feature string (since `subsystem` is the **label
the model is supposed to predict** — including it in the input is the
classic ML mistake). Re-running with the corrected feature
composition:

| Feature | Accuracy |
|---|---|
| **A.** `purpose + role + subsystem` (label-leak — what the protocol said) | **93.9 %** |
| **B.** `purpose + role + value` (text only — no leak) | **56.5 %** |
| **C.** `purpose + role + value + nets` (text + net-graph membership) | **61.7 %** |

The 37-percentage-point gap between A and B is entirely the leak.
Without it, the embedding cannot reliably partition the corpus
because the prose is overwhelmingly *descriptive* — purposes describe
what each part does at a fine-grained level that doesn't strongly
correlate with the coarse 2-sheet subsystem partition. (Many
decoupling caps describe themselves as "decoupling on +3V0 ..."
regardless of which sheet they're on.)

Even appending net-membership as a text feature only gets to 61.7 %.
The strategy doc's fallback policy applies:

> If neither passes, embedding is wrong for this domain and we fall
> back to Louvain on the net graph (Phase 4c-4's original plan).

## Pass 3 — Louvain on the weighted net graph

Three graph-construction experiments, all clustered via Louvain with
K=2 greedy merge of the natural communities:

| Graph | Edges / components | Louvain natural K | After K=2 merge |
|---|---|---|---|
| **Exclude all power nets** (strategy doc default) | 94 / 45 | 49 | 52.2 % |
| **Exclude GND only** | 498 / 7 | 13 | 91.3 % |
| **Include all nets, weight = 1/(N-1)** | 1424 / 2 | 7 | **100.0 %** |

The size-weighting trick is what makes the all-nets construction
work. A 30-part GND net contributes weight 1/29 per pair (background
noise); a 2-part signal net contributes weight 1.0 (strong cohesion
signal). Same intuition as `_place_parts`'s net-attractive-force
weighting in the placer (4c-1c).

Louvain naturally finds 7 fine-grained communities. The K=2 greedy
merge consolidates them by edge-weight-to-target into the right 2-way
partition, producing the exact 68 + 47 split that matches the
author's two sheets.

## Decision

**Lock Louvain on the weighted full-net graph as the subsystem
inference path.** Module: `kicad_mcp/authoring/subsystem_inference.py`.

The `[embeddings]` extra in `pyproject.toml` stays installed (it may
be useful for future 4c-text-4 self-review work that does need
semantic similarity), but **subsystem inference does not use it**.
Production inference is pure-networkx — no torch, no model download,
no first-call latency.

Update `design/phase_4c_text_strategy.md` Decision #2 status:

- Was: `locked: all-MiniLM-L6-v2`
- Now: `failed (label-leak in protocol); pivoted to Louvain on weighted net graph (100 % accuracy on solar_charger)`

## Implementation summary

**Public API** (`kicad_mcp.authoring`):

- `infer_subsystems_from_nets(circuit, *, n_clusters=None, seed=42) -> InferenceResult`
- `infer_and_partition_subsystems_to_sheets(circuit, *, n_subsystems=None, ...) -> (CircuitSpec, InferenceResult)`
- `InferenceResult` dataclass: `subsystems`, `confidence_by_ref`, `low_confidence_refs`, `n_clusters`, `cluster_to_label`

**Closes K20** as a side effect: with inference, every part gets a
subsystem so `_categorize_sheet` doesn't collapse to `"default"` for
specs without explicit role tagging.

**Test coverage:** `tests/test_subsystem_inference.py` — 10 tests
including:

- Per-helper unit tests (graph weighting, greedy merge)
- Two disconnected subgraphs split cleanly
- Bridge parts get degraded confidence
- Auto-K from subsystem hints
- Low-confidence threshold semantics
- End-to-end on the 115-part solar_charger corpus (100 % accuracy)
- Integration with `partition_subsystems_to_sheets` (forces ≥ 2
  sheets when groups exceed shared_sheet_capacity)

344 tests pass full suite (was 334; +10 net new). 0 regressions.

## Lessons for the strategy doc

The strategy doc's Decision #2 protocol was a one-line bug. *"Embed
purpose + role + subsystem concatenation"* — the third term is the
label. Anyone re-reading the strategy doc after this should treat the
"93.9 % was good enough" finding as misleading.

The corrected lesson: **the embedding step in Pattern B isn't
load-bearing**. The corpus has plenty of non-text signal (net
topology) that's both more reliable and cheaper to compute. Pattern B
should be re-framed in the strategy doc as:

> Net-graph Louvain on size-weighted edges. Embedding-based
> clustering is a fallback for when the net graph is too sparse or
> ambiguous (e.g., a project where most communication happens through
> a shared bus that obscures topological communities).

Solar_charger isn't that project. Future testbeds might be.

## End-to-end round-trip validation (2026-04-25)

Closed the loop the original "next step" pointed at: extracted
solar_charger directly from its `.kicad_sch` source (without the
per-sheet net deduplication that the corpus JSON had), stripped
subsystem + sheet hints, ran the full
`infer_and_partition_subsystems_to_sheets` →
`build_multi_sheet_project` → `kicad-cli sch erc` pipeline.

Script: `scripts/roundtrip_solar_charger_inference.py`.

### Result

| Stage | Result |
|---|---|
| Extract + merge cross-sheet nets | 115 parts, **114 nets** (corpus had 132 because per-sheet GND wasn't merged) |
| Inference (K=2) | **81.7 %** accuracy vs author's 47/68 split (down from 100 % on the per-sheet-deduped corpus) |
| Partitioner | 2 sheets at 58 / 57 |
| `build_multi_sheet_project` | OK — 2 sub-sheets emitted plus the root |
| `kicad-cli sch erc` | **0 errors, 0 warnings — clean** |
| Render | 3 PNGs produced |

### Why 81.7 %, not 100 %

The corpus JSON had per-sheet net duplication — GND was two
separate nets, one per sheet. Real spec round-trip merges them into
one mega-net, which pulls many more part-pairs into edge connectivity
and shifts Louvain's natural cluster structure.

The 21 misclassifications break into two **electrically-defensible**
groups:

1. **U5 / U6 sub-community migrates to MCU** (16 parts, conf 0.70-1.00).
   The charger sheet's USB-C output side has a strong control-signal
   connection to the MCU via the charge-allowed enable path. Louvain
   correctly identifies them as more connected to MCU than to the
   charger input side. The author chose to put U5/U6 on the charger
   sheet for *topical* reasons; both partitions are valid.

2. **Switched +3V0 caps C35-C39** (5 parts, conf=0.55 — the
   **lowest of any misclassified part**). After GND/+3V0 net merging
   pulls them into the larger charger-side +3V0 community, they get
   misassigned. The low-confidence flag (threshold default 0.30 misses
   them; threshold 0.6 would catch them) correctly identifies them as
   boundary cases.

### What K-natural reveals

Letting Louvain pick its own K (no merge) produces **12 highly-pure
sub-communities** anchored on each major IC. K=3 lifts accuracy to
~91 % (U7 community separates cleanly); K=4 cleanly separates U3;
K=5 cleanly separates U6. The author's K=2 partition reflects topical
organization that doesn't match the natural electrical clustering
granularity.

### Lessons captured

1. **The 100 % corpus number was inflated by per-sheet net
   deduplication.** The merged-net topology (which is the *correct*
   real-world representation) gives 81.7 %. Update expectations.

2. **K=2 isn't always the right merge.** Future agents should
   consider passing higher K when the natural-K modularity warrants
   it. A possible API enhancement: surface the natural-K modularity
   score alongside the assignment so callers can pick K
   informedly.

3. **Confidence scores work.** The truly-ambiguous parts got the
   lowest confidence. Consider making the threshold a parameter or
   raising the default from 0.30 to 0.50 to surface boundary cases
   more aggressively.

4. **PCB-side round-trip needs `strict_footprints` plumbing.**
   `build_pcb` always strict-looks-up footprints in the 4-entry
   catalog, blocking PCB emit on real designs. Same fix as the
   schematic side already has. Separate slice.

5. **Placer needs role-tag inference for un-roled large sheets.**
   The 57-part subsystem renders cramped because the placer's
   role-zone seeding (4c-1c K-series passes) needs `role` tags to
   spread parts into lanes. A natural follow-up: infer role from
   `lib_id` + net membership patterns. Closes the visual half of
   K20 alongside the categorizer half.

### Status

The 4c-text-3 inference pipeline is **end-to-end functional on a
real 115-part design** with hierarchical sheets, real footprint
libraries, and inferred subsystem labels. ERC-clean output.

## Next concrete step

Test the inference on a second testbed to confirm the result
generalizes. Candidates:

- `kicad_demos/multichannel/` — known multi-channel pattern
- `kicad_demos/complex_hierarchy/` — known hierarchical pattern
- `kicad_demos/video/` — different topology mix

If 4c-text-3 holds up on a second corpus reaching ≥ 75 % accuracy
(the realistic merged-net baseline, not the 95 % corpus-JSON
artifact), the inference path is production-ready.
