# Motif-library close-out — the 5 partially-built items (SR-403)

Date: 2026-07-19. Verified against the tree at `origin/main@1883cfcc`, not against
the sprint log.

**Headline correction to the issue.** SR-403 frames these as orphans and dead code,
and proposes deleting three of them. That premise does not survive contact with
the tree: **four of the five carry live, passing test coverage**, and two of the
"orphan fixtures" have committed emit goldens, which enrolls them in the
byte-identity harness and the corpus lethal floor. Deleting them removes working
coverage rather than removing a liability. Dispositions below are therefore
mostly *document-and-close*, and each one records the evidence so the next person
does not re-litigate it.

---

## 1. `series_vref` — KEEP as generic-fallback coverage; close the "implement it" question

Issue's claim: "fixture was authored and then nothing consumed it… carrying an
unused fixture that ~15 test modules could pick up is its own small liability."

Measured:

```
tests/datasets/hand_authored_references/series_vref/spec.json   present (4 parts, ADR420)
tests/goldens/sch_gd_emit/series_vref.canon.sch                 present
tests/goldens/sch_gd_emit/series_vref.combo.json                present
grep -rn "series_vref" --include=*.py kicad_mcp/ tests/          (no matches)
```

The ~15 test modules do **not** merely "could pick it up" — they already do.
Fixture enrollment is `CORPUS.glob("*/spec.json")` (`verification/golden.py:65`),
so `series_vref` is live in `test_golden_harness.py` (byte-identity),
`test_sch_gd_corpus_lethal_floor.py` and `test_sch_gd_registry.py` (combo lock).
Having a committed `.canon.sch` + `.combo.json` means its generic-fallback emit is
pinned.

That is exactly the coverage the L1-L6 fallback work (SR-102) wants: a shape with
**no** Primitive, whose fallback emit is locked against regression. It is worth
more unclaimed than claimed.

**Disposition: keep the fixture, do not implement a `series_vref` motif now, and
close the item.** The absence of a recognizer is the point. If a motif is ever
added, its acceptance bar is that the committed golden changes deliberately.

## 2. `_back_to_back_fet_pair` — KEEP, recognizer-only by decision

Issue's claim: "detector exists with zero callers… the function is dead code…
close it and delete the dead detector."

Measured: no *production* caller, but not dead —

```
kicad_mcp/authoring/sch_gd/layer3_judgment/detectors.py:324  def _back_to_back_fet_pair
tests/test_back_to_back_fet.py                               8 tests, PASSING
tests/datasets/hand_authored_references/back_to_back_fet/    spec.json + committed goldens
```

`tests/test_back_to_back_fet.py` asserts both the positive (`== ("Q1","Q2")`) and
the no-false-positive cases. SR-104 recorded this as shipped "recognizer-only, no
lever" because the corpus already emitted it clean, and that reasoning still
holds: the fixture carries no lethal/HARD, so a lever would have nothing to buy.

**Disposition: keep.** A tested recognizer with a committed clean fixture is a
guard against a future placement regression, not dead weight. Docstring amended
in place to say so, so this does not come back as "uncalled function".

## 3. `_open_drain_pullup` — KEEP, same situation

```
kicad_mcp/authoring/sch_gd/layer3_judgment/detectors.py:277  def _open_drain_pullup
tests/test_open_drain_pullup.py                              8 tests, PASSING
```

The issue is right that `pullup_column` shipped by extending the existing lever
rather than consuming this detector, so it is the leftover of a superseded
approach. But it is a *tested* leftover that encodes a real discriminator the
lever does not: gating on the pin **type** (`open_collector`/`open_emitter`/
`tri_state`), which is what separates a genuine open-drain output from a
threshold divider that also puts a comparator pin on a rail-fed net (research #3
risk 1). `pullup_column` keys on geometry (a fan of same-rail companions) and
would not rediscover that.

**Disposition: keep, docstring amended.** Wiring it into `pullup_column` is a
behaviour change that needs its own measurement and is explicitly *not* free —
note that SR-391 (`i2c_pullup_pair`) lands on the same lever, so that issue is the
right place to decide whether this discriminator gets consumed.

## 4. `mosfet_gate_drive` — REAL open work, correctly scoped as a variant flag

This is the one item with genuine remaining work.

```
tests/datasets/hand_authored_references/mosfet_gate_drive/   spec.json + hand_wired.kicad_sch + README
kicad_mcp/.../layer2_templates/lane_arbiter.py:94            _detect_gate_drive_motif  (lane grouping only)
legibility_floor_baseline.json: mosfet_gate_drive
    combo {"pin_anchor": true}  counts {"wire_through_own_power_body": 1}  total 1
```

Confirmed: no motif poses it, and it carries exactly the 1
`wire_through_own_power_body` the issue describes. The issue's own suggestion is
right — this belongs as a variant flag on the existing
`mosfet_low_side_switch` / `mosfet_high_side_switch` Primitives (gate series R +
pull-down R + FET + optional flyback diode), not as a new motif.

**Disposition: leave open, keep as its own issue.** It is not a close-out item; it
is a motif-sized piece of work. It also has a hand-wired reference to grade
against, which makes it a good standalone task.

## 5. `bandpass` — measurement done, nothing to do in sch_gd

The issue asks whether a cascaded band-pass "comes out clean" from the existing
`rc_lowpass` / `rc_highpass` / `t_filter` / `ferrite_bead_pi` / `lc_output_filter`
primitives, or needs arbitration.

Measured: the question is aimed at the wrong layer. Band-pass is handled in the
**filter synthesis** stack, not by sch_gd motif composition, and it is green:

```
kicad_mcp/authoring/filter_fixtures.py:109   lc_bp_10meg  (order-3 Butterworth BP)
kicad_mcp/authoring/filter_fixtures.py:120   mfb_bp_10k   (order 2 -> two Geffe stages)
kicad_mcp/authoring/filter_synthesis.py:279  bandpass pole synthesis
kicad_mcp/authoring/design_architect.py:919  active bandpass -> MFB (SR-96)
tests/test_lc_bandpass_label_short.py + tests/test_filter_recognize.py   20 tests, PASSING
```

`test_filter_recognize.py::test_passive_lever_tightens_loop_and_isolation` already
covers `lc_bp_10meg` on the passive lever, and PR SR-376
(`fix/151-lc-bandpass-short`) landed a label-short fix on this exact fixture.

**Disposition: close as already-measured.** No sch_gd arbitration is required
because no sch_gd motif claims a band-pass; the shape is synthesized, not
recognized.

---

## Summary

| item | issue proposed | actual disposition | why |
|---|---|---|---|
| `series_vref` | implement or delete | **keep, don't implement** | committed goldens = live fallback coverage (SR-102) |
| `back_to_back_fet_switch` | delete dead detector | **keep** | 8 passing tests + clean committed fixture |
| `_open_drain_pullup` | delete or wire up | **keep**, decide in SR-391 | 8 passing tests; encodes a pin-TYPE discriminator `pullup_column` lacks |
| `mosfet_gate_drive` | variant-flag extension | **leave open** — real work | carries a measured `wire_through_own_power_body` |
| `bandpass` | measure | **close** | lives in filter synthesis, 20 tests green |

Net: 4 of 5 close without code change; 1 (`mosfet_gate_drive`) is genuine
remaining work that should keep its own issue.
