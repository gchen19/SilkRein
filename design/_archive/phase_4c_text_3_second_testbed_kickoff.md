# Next-session kickoff prompt — 4c-text-3 second-testbed validation

Copy the block below verbatim into the first message of the next
Claude Code session. Keep the `▎` prefixes — they render as a
callout.

This kickoff is **safe to run in parallel with the 4c-keepout
orchestration AND the 4c-text-4 self-review session**. It only
reads from existing inference code (no edits) and writes to a new
script + new corpus file. Zero conflict surface.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`,
▎ current main HEAD includes 4c-text-1/2/3 shipped and the
▎ 4c-keepout orchestration kickoffs. 344 schematic-side tests
▎ green; full suite passes. Python venv at `kicad_mcp/.venv/`.
▎
▎ Task: validate the 4c-text-3 subsystem-inference pipeline on a
▎ **second testbed**, confirming the solar_charger result
▎ generalizes. The 4c-text-3 model-selection report explicitly
▎ flagged this as the next concrete validation step before
▎ claiming the inference pipeline is "production-ready."
▎
▎ Solar_charger result: **100 % accuracy** on the per-sheet-deduped
▎ corpus, **81.7 %** on the merged-net round-trip. Goal for the
▎ second testbed: ≥ **75 %** on the merged-net topology
▎ (= the realistic baseline). Hitting that threshold confirms
▎ the Louvain-on-weighted-net-graph approach generalizes.
▎
▎ Read in order:
▎ 1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_text_3_shipped.md`
▎    — what shipped, including the `_build_net_graph` weighting
▎    trick (1/(N-1) so GND doesn't dominate) and the K=2 greedy
▎    merge step.
▎ 2. `design/phase_4c_text_3_model_selection.md` § "Next concrete
▎    step" — the second-testbed proposal lives here.
▎ 3. `solar_charger/extracted_with_purposes.json` — the corpus
▎    schema. Your second-testbed corpus follows the same shape.
▎ 4. `solar_charger/extracted_with_purposes.report.md` — the
▎    coverage + R22 FP-rate report. Your second-testbed equivalent
▎    drops at `kicad_demos/<testbed>/inference_validation.md`
▎    (see Companion files).
▎ 5. `scripts/roundtrip_solar_charger_inference.py` — the
▎    end-to-end harness. Your script for the second testbed
▎    mirrors its shape.
▎
▎ Then read the inference module + tests to confirm the API
▎ surface you'll consume:
▎ - `kicad_mcp/kicad_mcp/authoring/subsystem_inference.py` —
▎   `infer_subsystems_from_nets`, `InferenceResult`,
▎   `_build_net_graph`, `_greedy_merge_to_k`. Don't edit; just
▎   call.
▎ - `kicad_mcp/kicad_mcp/authoring/__init__.py` — confirms
▎   `infer_and_partition_subsystems_to_sheets` is the integration
▎   entry point.
▎ - `kicad_mcp/tests/test_subsystem_inference.py::test_solar_charger_corpus_100pct`
▎   — the pattern you'll mirror for the second-testbed corpus
▎   test.
▎
▎ Testbed candidates (pre-existing in the gitignored
▎ `kicad_demos/` directory):
▎ - **`kicad_demos/multichannel/`** — 1-sheet replicated multi-
▎   channel mixer. Single `multichannel_mixer.kicad_sch` +
▎   `channel_strip.kicad_sch` for the replicated channel.
▎   Smaller than solar_charger; faster to validate. Tests
▎   inference on a *replicated* multi-sheet pattern (different
▎   topology than solar_charger's 2-sheet split).
▎ - **`kicad_demos/complex_hierarchy/`** — multi-sheet
▎   hierarchical with `complex_hierarchy.kicad_sch` root +
▎   `ampli_ht.kicad_sch` sub-sheet. Tests inference on a
▎   genuinely different hierarchical structure.
▎ - **`kicad_demos/video/`** — different topology mix (per the
▎   model-selection report).
▎ - `references/OLINUXINO/HARDWARE/A64-OLinuXino/` — A64-
▎   OLinuXino reference, larger. Skip for v1; defer to a
▎   third-testbed validation if needed.
▎
▎ **Recommendation: pick `multichannel` first** (smallest,
▎ fastest to validate; tests the replicated-channel pattern
▎ which solar_charger doesn't have). If multichannel passes
▎ the threshold, optionally do `complex_hierarchy` next (same
▎ session) for a second data point. Don't try to cover all
▎ four — the goal is "confirm generalization," not "exhaustive
▎ benchmark."
▎
▎ Exit this session with:
▎
▎ - **Second-testbed corpus** at
▎   `kicad_demos/<testbed>/extracted_corpus.json`. Same schema
▎   as `solar_charger/extracted_with_purposes.json`:
▎   ```
▎   {
▎     "_meta": {...},
▎     "sheets": {
▎       "<sheet_name>": {
▎         "sheet": "...",
▎         "subsystem": "...",  # author's label = sheet name
▎         "part_count": N,
▎         "annotated_count": N,
▎         "coverage_pct": ...,
▎         "parts": [{"ref", "value", "footprint", "lib_id",
▎                    "at_mm", "rotation_deg", "subsystem", ...}],
▎         "nets": [...],
▎         "missing_purposes": [...]
▎       }
▎     }
▎   }
▎   ```
▎   **Skip the per-part `purpose` annotation** for second-testbed
▎   v1 — you don't have the author available for a hand-driven
▎   walkthrough. The corpus is purely for **subsystem inference
▎   validation**, not the embedding ground-truth re-run. Set
▎   `coverage_pct: 0` and leave `purpose` empty.
▎
▎ - **Extraction script** at
▎   `scripts/extract_<testbed>_corpus.py` — mirrors the shape
▎   of `scripts/annotate_solar_charger.py` but skips the
▎   per-part purpose dict. Just extracts each sheet via
▎   `extract_spec`, tags `subsystem` from the sheet name, writes
▎   to JSON. ~50 lines.
▎
▎ - **Round-trip script** at
▎   `scripts/roundtrip_<testbed>_inference.py` — mirrors
▎   `scripts/roundtrip_solar_charger_inference.py` exactly. Same
▎   pipeline: extract → merge cross-sheet nets → strip hints →
▎   `infer_and_partition_subsystems_to_sheets` → emit via
▎   `build_multi_sheet_project` → ERC → render. Bypass
▎   `build_project` (PCB strict-footprints will fail; same fix
▎   as solar_charger).
▎
▎ - **Validation report** at
▎   `kicad_demos/<testbed>/inference_validation.md` covering:
▎   - Testbed size: parts, nets, sheet count
▎   - Inference accuracy (best-permutation match against
▎     author's sheet partition) at K=2 / K=natural / K=author
▎   - Misclassifications: per-part list with author's-sheet vs
▎     predicted-sheet, plus an electrical justification when
▎     possible (e.g. "U5 follows control-signal connectivity to
▎     U1 across sheets")
▎   - ERC pass/fail on the emitted output
▎   - Render eyeball: legibility delta vs the author's original
▎   - **Verdict**: does the testbed validate the inference
▎     pipeline? (≥ 75 % accuracy + ERC clean = pass)
▎
▎ - **New test** in
▎   `kicad_mcp/tests/test_subsystem_inference.py`:
▎   `test_<testbed>_corpus_75pct` — load the new corpus,
▎   assert ≥ 75 % accuracy. `pytest.skipif` when corpus file
▎   isn't present (matches the pattern of
▎   `test_solar_charger_corpus_100pct`).
▎
▎ - **Update** the model-selection report
▎   (`design/phase_4c_text_3_model_selection.md`) with a new
▎   "Second-testbed validation" section pointing at the new
▎   `kicad_demos/<testbed>/inference_validation.md`. Brief —
▎   3-5 sentences. The validation report is the detailed artifact.
▎
▎ - **Save a memory record** at
▎   `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_text_3_second_testbed.md`
▎   with the validation result. Pointer for future sessions.
▎
▎ Don't touch:
▎ - `kicad_mcp/authoring/subsystem_inference.py` — read but
▎   don't edit. Validation is read-only on the inference module.
▎ - `kicad_mcp/authoring/__init__.py`,
▎   `kicad_mcp/authoring/sch_writer.py`,
▎   `kicad_mcp/authoring/pcb_writer.py` — keepout orchestration
▎   in flight is editing these. Stay clear.
▎ - `kicad_mcp/review/` (if 4c-text-4 session lands first) —
▎   not your territory.
▎ - `solar_charger/` — don't modify the existing corpus or
▎   report. Add ONLY new files under `kicad_demos/<testbed>/`.
▎ - The inference algorithm itself — if accuracy is poor on the
▎   second testbed, **don't fix it in this session**. Document
▎   the failure mode in the validation report and surface it as
▎   a follow-up. Algorithmic improvements need their own slice
▎   with its own tests.
▎
▎ Heads-up:
▎
▎ - **`kicad_demos/` is gitignored** (third-party demo files,
▎   ~340 MB). The extracted corpus + scripts go to
▎   `kicad_demos/<testbed>/extracted_corpus.json` and
▎   `kicad_demos/<testbed>/inference_validation.md`. They WILL
▎   NOT be committed (the gitignore catches them). The
▎   **scripts** at `scripts/extract_<testbed>_corpus.py` and
▎   `scripts/roundtrip_<testbed>_inference.py` ARE committed
▎   (under `scripts/` which isn't gitignored), so the next
▎   session can re-run them after `kicad-cli sch upgrade` on a
▎   fresh `kicad_demos/<testbed>/` checkout.
▎
▎ - **The new test references gitignored data**, so it must
▎   `pytest.skipif` cleanly when the corpus isn't present.
▎   Match the existing pattern at
▎   `tests/test_subsystem_inference.py::test_solar_charger_corpus_100pct`
▎   (which uses `pytest.skipif(not CORPUS_PATH.exists(), reason=...)`).
▎
▎ - **Demo-file version compatibility.** Some kicad_demos sheets
▎   are KiCad 6 / 7 era and need
▎   `kicad-cli sch upgrade <file>.kicad_sch` to be readable by
▎   our KiCad 10 emitter. If the testbed needs upgrading, run
▎   the upgrade first. Don't commit the upgraded files (still
▎   under `kicad_demos/`, still gitignored).
▎
▎ - **Replicated channels (multichannel) test a different
▎   inference shape.** Solar_charger's 2-sheet split is a clean
▎   spatial partition. Multichannel's `channel_strip.kicad_sch`
▎   is referenced multiple times via `(sheet_instances …)` and
▎   contains the same parts on each instance. Inference on the
▎   merged graph might collapse all channels into one cluster
▎   (because they share the cross-channel input/output bus).
▎   That's actually a *correct* electrical clustering. Document
▎   it as such; don't treat it as a misclassification.
▎
▎ - **Don't try to validate inference accuracy WITHOUT the
▎   author's partition.** The "author's sheet partition" is the
▎   ground truth. For multichannel: each `(sheet)` block in the
▎   root .kicad_sch points at one of two `.kicad_sch` files,
▎   and the author's intent IS those file boundaries. Use those
▎   as truth.
▎
▎ - **75 % isn't a guarantee — it's the bar.** If the testbed
▎   scores 50 % or 60 %, that's a real signal that the
▎   inference algorithm doesn't generalize cleanly. Don't try
▎   to "fix" it by tuning the algorithm; surface the failure
▎   as a real result. The inference still ships at 4c-text-3;
▎   future improvements are a separate slice.
▎
▎ - **Skip the "build the picturesque rendered output" step
▎   on the second testbed if it's too cramped to be useful.**
▎   Like solar_charger's 57-part subsystem, dense testbed
▎   sheets will render cramped without 4c-keepout. The render
▎   is for ERC-validation + eyeball, not aesthetic
▎   demonstration. Note the cramping in the validation report
▎   as expected pre-keepout behavior.

---

## Companion files referenced

- `design/phase_4c_text_3_model_selection.md` — the model-
  selection + first-testbed validation report. Append the
  second-testbed verdict here.
- `solar_charger/extracted_with_purposes.json` — the corpus
  shape to mirror.
- `solar_charger/extracted_with_purposes.report.md` — the
  validation report shape to mirror (drop the per-part
  purpose annotation section since you're not annotating).
- `scripts/annotate_solar_charger.py` — extraction script
  shape; your `scripts/extract_<testbed>_corpus.py` mirrors
  it minus the purpose dict.
- `scripts/roundtrip_solar_charger_inference.py` — round-
  trip harness shape; your
  `scripts/roundtrip_<testbed>_inference.py` mirrors it.
- `kicad_mcp/tests/test_subsystem_inference.py::test_solar_charger_corpus_100pct`
  — corpus test pattern.
- `kicad_mcp/kicad_mcp/authoring/subsystem_inference.py` —
  the inference module (read-only).
- `kicad_demos/<testbed>/` — your output dir (gitignored).
- `~/.claude/projects/-Users-user-SilkRoute/memory/reference_kicad_demos.md`
  — the existing memory note about kicad_demos as canonical
  model standards. Don't duplicate; add the second-testbed
  finding to the new memory file instead.
