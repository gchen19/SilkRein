# Phase 17 session-4 C1 — determinism (SR-41): SHIPPED (nearest-consumer snap)

**Status: build_sch determinism FIXED.** The naive fix (thread `stable_order=True`)
achieved corpus determinism but **regressed solar_charger** 0→7 LETHAL. The shipped
fix instead makes the snap's consumer choice **deterministic AND quality-driven** —
snap each cap to the same-subsystem mate whose shared power pin is *physically
nearest* (shortest stub) — which keeps solar at LETHAL 0 (HARD even improves 72→69),
makes all 8 corpus fixtures byte-identical across seeds, needs **no corpus
re-baseline**, and leaves the sch_gd pipeline untouched. The diagnosis that led here
is kept below.

## What shipped

- **`decoupler_snap._resolve_consumer`** (the one order-dependent line, `return
  subsys_mate`): when placement is known (`positions` + `catalog`) **and**
  `stable_order=False` (build_sch's snap), return the mate minimizing
  `(nearest-shared-pin distance, -pin_count, ref)` — a total order, deterministic,
  shortest-stub. New helper `_nearest_shared_pin_dist`. The two snap call sites now
  thread `positions`+`catalog`.
- **Gated on `not stable_order`** so the sch_gd pipeline (which passes
  `stable_order=True` and is baselined against net-node-first) is **byte-identical**
  — the scorecard/scaffold corpus is untouched. build_sch (`stable_order=False`,
  cluster umbrella passes a catalog) gets the nearest order.
- **`test_build_sch_determinism.py`** (+ `_build_sch_subprocess.py`): builds the 3
  decap fixtures under seeds {0,1,3,42} in subprocesses, asserts byte-identical —
  the SR-41 regression guard.

### Verified
- All 8 corpus fixtures byte-identical across seeds {0,1,2,3,7,42} (oracle +
  the new test). Previously-flaky `test_router_column_raking[mcu_quad_decoupling]`
  passes under every seed.
- `test_solar_charger_regression[charger_and_usb_pd]` lex (0,69,224,129) — LETHAL 0
  (was 0; net-node order was 7), HARD 72→69.
- No new failures across the build_sch/authoring sweep (the 12 failures there
  pre-exist on this branch — env/`FileNotFoundError`, unrelated).

### Still open
- **conftest `PYTHONHASHSEED` pin removal** (SR-41's secondary acceptance): build_sch
  is now deterministic, but removing the global pin would also run the sch_gd
  scorecard/scaffold selector under random seeds — its own potential hash-order is a
  separate concern. Removal needs a multi-seed sch_gd-gate validation first.

---

## Diagnosis (kept — how we got here)

The naive fix achieves determinism on the synthetic corpus but **regresses
solar_charger** (the exact risk SR-41 flagged, and — unlike SR-41's "four_sided still
fails" claim — this part is true).

## The oracle (reusable)

`kicad_mcp/scratch/c1_repro_20260607.py` (gitignored) builds each
`hand_authored_references` fixture under several `PYTHONHASHSEED` values in
subprocesses and diffs the emitted `.kicad_sch`, with UUID-normalization to separate
position non-determinism from UUID churn. Run:
`PYTHONPATH=. <venv>/python scratch/c1_repro_20260607.py driver <fixtures…>`.

⚠ **Harness gotcha (cost me a detour):** the output **stem feeds the deterministic
root UUID** (`project_name = out.stem` → `_sheet_uuid_for`). A seed-suffixed filename
(`fix.0.kicad_sch`) spuriously changes every UUID. Use a constant stem per fixture in
per-seed subdirs (the harness now does).

## Diagnosis (precise)

- **There is NO universal UUID bug.** UUIDs are deterministic UUIDv5; the apparent
  "every fixture's UUIDs differ" was the harness artifact above.
- **The bug is POSITION non-determinism, and only on the decap fixtures.** With a
  constant stem, across seeds {0,1,2,3,7,42}: `signal_bus_crossing` and
  `opamp_inverter` (no decaps) are **byte-identical**; `mcu_quad_decoupling`,
  `four_sided_chip`, `crystal_load_caps` **diverge** (whole-layout shifts, 100s of
  lines). This pins the cause to **decoupler-snap consumer resolution**
  (`decoupler_snap._resolve_consumer`'s hash-ordered `iter_refs = {ref for …}` in the
  `stable_order=False` path), exactly as SR-41 says.

## The naive fix works on the corpus — and regresses solar

Threading `stable_order=True` into all 3 snap call sites (`cluster_placer.py:537`,
`placement/__init__.py:267`, `placement/two_phase.py:533`) makes **all 8 corpus
fixtures byte-identical across all seeds** (SR-41's acceptance) and the raking guard
(`test_router_column_raking`) stays green. **Contrary to SR-41, threading it IS
sufficient for corpus determinism** (that claim was stale — the pin-aware path already
propagates `stable_order`).

**BUT** the deterministic net-node order differs from the previously-tuned seed-0
bare-set order on every fixture (9–201 lines), and on the real board it is **worse**:

```
test_solar_charger_regression[charger_and_usb_pd]:
  baseline (seed-0 bare-set) lex = (0, 72, 205, 133)   LETHAL 0
  net-node order           lex = (7, 84, 211, 116)   LETHAL 7  ← 7 wire_through_foreign_pin shorts
```

So `stable_order=True` trades a non-deterministic-but-good layout for a
deterministic-but-shorted one. **Not shippable as-is.**

## Why — and the real fix

`_resolve_consumer` returns *"the FIRST subsystem-mate sharing a non-GND net"*. When a
decap has **multiple** candidate consumer ICs in its subsystem, "first" is inherently
order-dependent — net-node order and hash order simply pick different ICs, and on
charger_and_usb_pd the net-node pick snaps 7 caps to a consumer whose pin column the
stub then rakes.

The fix is **not** to choose a deterministic *order* but to make the *choice*
well-defined by a meaningful **total-order key** — among subsystem-mate consumers,
prefer e.g. (highest pin-count / most-IC-like, then nearest shared-pin, then ref) —
so the result is deterministic AND quality-driven, tuned so charger_and_usb_pd stays
at LETHAL 0 (matching or beating the lucky seed-0 behaviour). Then:

1. Redesign `_resolve_consumer`'s tie-break to a total order (no bare-set "first").
   Audit the secondary sites the Explore sweep flagged (`orientation.py:73/76`
   `max(refs, key=…)` tie-breaks — verify `refs` is pre-sorted).
2. Tune against the **solar oracle** (`test_solar_charger_regression`) until
   charger_and_usb_pd LETHAL ≤ baseline, *and* the corpus is byte-identical across
   seeds.
3. **Re-baseline** the corpus fixtures + any committed references + the
   scorecard/scaffold floors against the new deterministic layout.
4. Remove the `tests/conftest.py` `PYTHONHASHSEED` pin; re-verify no flakiness.

## Risk/scope

Medium–high: the consumer-selection redesign changes placement for every board with
decaps, so it re-baselines the whole sch_gd corpus (scorecard ~25 min / scaffold ~63
min gates per memory) + solar. The anti-Goodhart bar is the solar LETHAL count, not
"looks the same".
