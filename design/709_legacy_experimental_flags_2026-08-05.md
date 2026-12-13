# SR-709 — validate-or-retire the ten legacy experimental schematic flags

**Date:** 2026-08-05 · **Tree:** `origin/main@e89eb16f` · **Verdict: KEEP all ten,
DOCUMENTED, behind a new gate-train `legacy` group.** Follow-ups: SR-881, SR-882.

> **Update 2026-08-14 (SR-881):** `use_emit_time_aware_placement` — the one
> retire candidate on evidence below — was RETIRED. Its 0/0 corpus-wide null
> result held for a structural reason: its exclusive site only fires when
> `honor_spec_positions` is NOT `True`, but every corpus caller
> (`tests/util/fixture_pool.py`) always builds round-trip
> (`honor_spec_positions=True`). A constructed fixture that relaxes that
> (dense 115-part board, fresh emission, `use_trace_solver=True`) does reach
> the branch — but on that fixture the wide cardinal search made per-pin
> label placement measurably WORSE (more wire/label/stub-segment overlaps in
> the corpus audit tool, `tests/util/pool_audit.py::count_overlaps_by_pair`)
> while the body-overlap count it targets was unchanged. Evidence supported
> removal, not promotion. See SR-881 for the fixture, the ON/OFF measurement,
> and the code removal. The table and per-flag verdicts below are left as
> the historical record of the 2026-08-05 measurement that produced SR-881 in
> the first place; nine of the ten flags are unaffected.

The issue expected the majority outcome to be *retire* — "no measured win on
record and sch_gd owns the concern". Measured rather than assumed, that premise
does not hold. This doc records the measurement, the per-flag verdict, and the
two real defects the measurement turned up.

---

## What the issue got right

> every flag is a live code path through sch_writer **that the gate train
> doesn't exercise in its ON state**

Correct, and worse than stated. The canonical train's 15 files —
`MAIN_FILES` + `test_sch_gd_scaffold.py` + `test_sch_gd_registry.py` — contain
**zero** imports or invocations of the legacy `build_sch` / `build_project`. The
four textual mentions across them are all inside comments. Meanwhile `CLAUDE.md`
says:

> **sch_gd work gates on the canonical train:** run
> `kicad_mcp/scripts/sch_gd_gate_train.sh` … before committing **any schematic-
> writer change**.

So a change to `sch_writer.py` — 4.9k lines, ten flags threaded through it —
gated on a battery that never executes it.

## What the issue got wrong

"No ON-state coverage" ≠ "no tests". The tests exist; they just had no lane.

`kicad_mcp/tests/util/fixture_pool.py`, the single shared
`spec.json → build_project → ObstaclePool` entry point for the toy-fixture audit
corpus, sets **four of the ten ON by default**:

```python
use_trace_solver: bool = True,
direction_aware_labels: bool = True,
use_bus_recognition: bool = True,
use_keepout_aware_power_placement: bool = True,
```

27 test files / 221 tests drive these paths.

---

## Measurement

Two independent signals, one run, `-n 8 --dist=loadfile`:

1. **Branch execution** — a `sys.monitoring` LINE probe on each flag's *gated
   body line* (not its `if`), returning `DISABLE` after the first hit so the
   answer is "was this branch ever taken?" at bounded cost. Sites derived by
   `ast`, then each line read back and confirmed by hand — the first pass had
   `direction_aware_labels` pointed at an `except Exception:` line and reported
   a false zero.
2. **Arrival** — `build_sch` wrapped to count calls receiving the flag `True`.

They disagree usefully: a flag can arrive `True` and never reach its branch, or
reach its branch without ever arriving (set by the umbrella, or by a test
calling a sub-module directly).

| flag | branch hits | arrived `True` | verdict |
|---|---:|---:|---|
| `use_trace_solver` | 26 | 100 | **keep** — the 4d trace-solver lane (SR-157); best-covered of the set |
| `use_keepout_aware_power_placement` | 20 | 63 | **keep** |
| `direction_aware_labels` | 7 | 67 | **keep** — label stub direction by pin side vs. always `+x` |
| `use_bus_recognition` | 5 | 63 | **keep** |
| `use_cluster_architecture` | 3 | 22 | **keep** — the umbrella / user-facing seam |
| `use_cluster_local_routing` | 3 | 0 | **keep** — reached only via the umbrella |
| `use_trace_optimizer` | 1 | 4 | **keep** — thin |
| `use_iterative_emit_refinement` | 1 | 0 | **keep** — reached via a direct `net_emission` call |
| `relocate_labels_off_foreign_wires` | 1 | 3 | **keep, emphatically** — see below |
| `use_emit_time_aware_placement` | **0** | **0** | **retire candidate** — see below |

Suite health, same 27 files, with `ci_deselect.py` applied:

```
212 passed, 4 xfailed, 3 xpassed, 0 failed
```

Unscoped it shows 2 failures — `test_trace_tighten_lib_symbol` and
`test_trace_tighten_chainless_label` — both already declared in the ledger.

Wall clock is load-dependent (`feedback/controlled_interleaved_ab_not_cross_load`):
**57 s** on an idle box, **3 m 20 s** under contention. Either way it is low
single-digit minutes against a 70–80 min full train.

---

## Per-flag verdict, in the issue's own terms

**Keep-documented ×10.** Every flag is documented inline at the `build_project`
signature with its measured hit counts, and the whole set now has the "one
ON-state smoke test so the path can't rot silently" the issue asked for —
delivered once as a gate-train group rather than ten times as individual tests.

**Retire ×0**, with one flag queued behind evidence (below).

The `use_cluster_architecture` umbrella is worth calling out as the thing that
makes the set coherent rather than ten independent knobs: `build_sch` turns it
into `use_cluster_local_routing` + `direction_aware_labels` +
`use_emit_time_aware_placement` + `use_cluster_first_placement`. Retiring any of
those three individually is really a change to the umbrella.

---

## Two defects the measurement turned up

### A. `use_emit_time_aware_placement`'s ON path never executes

Zero branch hits, zero arrivals, across all 221 tests — *including* the runs
where `use_cluster_architecture=True` explicitly sets it. Its only exclusive
site is inside `_label_clear_endpoint`, and the umbrella-ON fixtures never take
the label-fallback route that reaches it.

This is the one flag whose retirement the evidence would support — but "no test
reaches it" is not the same as "it does nothing", and the honest next step is a
fixture that reaches the branch, then a decision. Filed as **SR-881** rather than deleted on a null result.

### B. `relocate_labels_off_foreign_wires` is the only flag with a recorded
A/B win — and the only one `build_multi_sheet_project` doesn't thread

`.github/ci_deselect.py` carries the measurement, from the SR-797/SR-811 root-cause
work (P1: a mid-wire net label dropped at a detour vertical's midpoint, landing
on a *different* net's wire — the anchor is what bonds, not the crossing):

```
main                mcu 63 (6,31,136,52)  chg 65 (0,61,196,125)
+relocate_labels…   mcu 64 (5,31,136,53)  chg 66 GREEN (0,60,197,126)
⇒ relocate_labels_off_foreign_wires ALONE closes charger_and_usb_pd.
```

So it is the single flag in this set with a documented net-correctness win.
Retiring it would have deleted the guard for a declared known red.

And `build_multi_sheet_project` (`sch/hierarchy.py`) threads **nine** of the ten
to `build_sch` — this one is absent from both its signature and its call. No
comment explains the asymmetry; it reads as an omission from when the flag was
added on the flat path. It is reachable via the flat `build_project` path and
via `build_sch` directly (which is how the solar regression harness measured
it), so this is an inconsistency to close, not an unreachable win. Filed as
**SR-882**.

---

## Change landed with this doc

* `scripts/sch_gd_gate_train.sh` — new **`legacy`** group, the 27 files above,
  same `-n $NX --dist=loadfile` config, in `fast` *and* `full`.
* `authoring/project_builder.py` — the ten flags documented in place with their
  measured coverage, the umbrella relationship, and the two caveats above.
* `scripts/flagprobe_709.py` — the measurement instrument, so the table above is
  reproducible rather than a one-off claim. ⚠ It holds line numbers, which rot
  on any edit to `sch_writer.py` / `sch/hierarchy.py` / `sch/net_emission.py`:
  re-derive and read each site back before trusting a zero.

If a flag is later retired, its files come out of `LEGACY_FILES` in the same
commit.

## Deliberately not done

* **No deletion sweep.** Nine of ten paths are live and green; deleting them
  would delete ~30 test files of behaviour with no measured gain.
* **No promotion.** The issue rules it out and this measurement gives no reason
  to reopen it.
* **No new `strict_*`-style surfacing at the MCP layer.** Still legacy-only,
  still default-OFF; SR-710 makes `sch_gd` the default engine and these do not
  follow it there.
