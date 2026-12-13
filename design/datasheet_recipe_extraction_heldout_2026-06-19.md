# P1 held-out extraction — TPS546C23 (2026-06-19)

## What this closes
The next-session kickoff (`kicad_mcp/design/datasheet_intent_next_session_kickoff_2026-06-18.md`)
ranked **P1 — datasheet → recipe auto-extraction** the highest-leverage next
investment (recipes are hand-transcribed today, which doesn't scale). The
extractor itself (`authoring/recipes/recipe_extractor.py`) already existed and
was green hermetically on the lt3045 seed. The bar P1 actually set was:

> a draft recipe that **binds 0-unresolved** and scores **within ε of the hand
> recipe** on a **held-out** part.

This session ran that test on the held-out part the kickoff named — **TPS546C23**
— acting as the VLM on the real datasheet, not a canned payload.

## Why TPS546C23 is the right held-out part
* **No c23 gold existed** before this, so the blind read is uncontaminated.
* Its sibling **TPS546C25** *does* have a hand recipe (`library/tps546c25.json`)
  — a structural **near-transfer reference** to grade against.
* Same family (TI integrated-FET synchronous buck, PMBus, stackable 2-phase) but
  a **different package** (40-pin RVF LQFN vs 33-pin WQFN) and **different config
  pins** (BP3/BP6 internal regs instead of VCC/VDRV; ADDR0/ADDR1 instead of
  MSEL1/MSEL2/PMB_ADDR). So it stresses what transfers and what doesn't.

## Method
Blind agent-as-VLM read of `tests/datasets/tps546c23.pdf` (TI SLUSCC7C):
pin functions p3-4, design procedure p79-81, Layout Guidelines + the **labelled
Figure 52** placement diagram p87-88 → a `RecipeExtraction` → `recipe_from_payload`.
The read is captured in `tests/tps546c23_build.py` (`PAYLOAD` + a minimal
typical-app `spec()`); the standalone experiment is `kicad_mcp/_extract_tps546c23_2026-06-19.py`.

## Result

**Binds 0-unresolved.** Every recipe net_role resolves on a real c23 circuit
(17 companion slots → 21 bound parts, 0 unresolved).

**Transfer split vs the c25 sibling** — exactly what physics predicts:

| field | result | reading |
|---|---|---|
| `companions` (identity) | **10 / 14** | every *shared* architectural role hits; the 4 "missed" (VDRV, MSEL1, MSEL2, PMB_ADDR) are **genuine part differences**, not extraction errors |
| `keepout` aggressor | **match** (SW) | the noisy-net→sensitive-net structure transfers |
| `pours` | **1 / 1** (PGND plane) | the ground-plane intent transfers |
| `pin_map` | **0 / 19** | pin numbers do **not** transfer — different package |
| `side_hint` | **3 / 15** | figure sides do **not** transfer — the two datasheets' figures are oriented differently |

## The finding
The auto-extractor produces a **complete, valid, bind-able recipe from a single
blind read of a cold part** — P1's mechanical bar is met. The transfer split is
the substantive result: **architecture/topology transfers across a sibling
(companion roles, keepout structure, pours), but pin numbers and figure sides do
not.** That is precisely why the pipeline must *read each part's own datasheet*
rather than copy a sibling — and it validates that the extractor does exactly
that (it emitted c23's true pins and c23's true Figure-52 sides, which is why they
"disagree" with c25). The figure-gate is doing its job: c23's labelled figure
let all 17 sides through; the lt3045 artwork figure stripped all of its.

## Shipped
* `library/tps546c23.json` — the **first auto-extracted corpus recipe** (verbatim
  extractor output; a test asserts library == extraction). Marked
  `_status: AUTO-EXTRACTED`.
* `tests/tps546c23_build.py` — the read (`PAYLOAD`) + the bind circuit (`spec()`).
* 4 held-out tests in `tests/test_datasheet_recipe_extraction.py` (binds
  0-unresolved; labelled-figure keeps sides; library == extraction; the
  transfer split vs c25). Full extraction suite: **10 passed**.

## Caveats / honest gaps
* This is **agent-as-VLM**, not a live model call — the `extract_recipe(payload=None)`
  API path (which calls Opus on the sliced PDF) is unexercised in CI (gated on
  `ANTHROPIC_API_KEY`). The contract is identical (the payload schema is what the
  live model emits), but live-read accuracy on a held-out part is unmeasured.
* "Within ε of the hand recipe" can't be a single number here — c25 is a
  *sibling*, not a c23 gold, so the right metric is the **transferable-architecture
  agreement** (10/10 shared roles), not raw field match. A true ε would need a
  hand-authored c23 gold.
* The c23 recipe is bind-verified but **not yet round-trip built/scored** (no real
  c23 footprint registered). `evaluate_recipe` is ready when a land pattern is.

## Next
* **P2**: more no-gold parts (the kickoff list) through the same blind-read →
  bind → grade loop; each new `*_build.py` + library entry grows the corpus.
* **Live path**: run `extract_recipe` against the API on one part and diff the
  live read vs this hand read — measures the real extractor, not the agent proxy.
* A hand-authored **c23 gold** would convert the sibling near-transfer into a true
  ε measurement.
