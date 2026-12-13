# sch_gd — next-session kickoff (2026-06-08)

## Where we are
- **Comb A1+B+D shipped**, `sch-gd-decrowd` → **PR SR-45 open to main (MERGEABLE)**.
  mcu comb AUTO-LANDS geometrically (overlay 6→0, wob 1→0, crossing 0, HARD 0 — beats
  gold's 2); Slice B (bulk cap outermost in a shared tooth → critical_attach_far 0);
  Slice D (topology-inferred supply + net-aware assignment → comb generalizes to real
  domain-rail QFNs, groundwork; boundary documented). Gates: test_comb 7 / scaffold 222
  / scorecard 79. See `project_sch_gd_comb_a1_mcu_autoland_20260607` (memory).
- **VLM-as-evaluator reviewed** (`sch-gd-bend-penalty`, PR SR-44 — review at
  `sch-gd-bend-penalty:design/sch_gd_vlm_evaluator_review_2026-06-08.md`, posted to SR-44):
  its headline (R1/R4 VLM-arbitrated mcu auto-land) is **superseded** by A1; its one
  novel finding (R3: signal_bus is more legible under a lever the geometric selector
  doesn't auto-take) is **P1 below**.

---

## ✅ P1 (headline) — SHIPPED 2026-06-08 (pin_anchor BUS override)

**Done.** The selector now auto-selects `{connection_aware_orient, pin_anchor}` for
signal_bus — R1-R4 stacked in one pin-order column = the VLM's parallel-bus win,
reproduced deterministically and VLM-free. Gates: test_pin_anchor_bus_override 4 /
scorecard 79 / scaffold 222; other 7 fixtures canon-byte-identical.

⚠ **The kickoff's proxy hypothesis was WRONG** (documented in
`design/sch_gd_pin_anchor_bus_override_2026-06-08.md`): the detour-span proxy is
*anti-correlated* — pin_anchor RAISES signal_bus span 43→79 mm (clusters ~107 mm apart;
gold 58 mm), so any aligned column has long bus wires. The proxy that works is
**bus-scatter** (`_signal_bus_scatter`: min-axis-spread of an ADJACENT-pin signal-resistor
group): 31.8 mm scattered → 0 aligned, and 0 on every other fixture (no bus / non-adjacent /
already aligned). The layout is electrically + faithfully clean (lethal/HARD/overlay/
crossing all 0); the cosmetic 5→9 + longer wires are the accepted report-only Tier-2 trade
(mirrors the comb's soft 7→12). Remaining gap to the gold profile (tidy AND short) is
**cluster compaction** — out of scope for a pin_anchor override.

### Original plan (for reference)

**The finding.** On `signal_bus_crossing` the VLM picks the `pin_anchor` layout — R1-R4
stacked in pin-order with a clean parallel bus — over the default's 2×2 resistor scatter.
It's a genuine legibility win, reproducible **without** the VLM (it IS the `pin_anchor`
lever): see `renders/sch_gd_comb_review_2026-06-08/signal_bus_pin_anchor.png` vs
`signal_bus_autoselect.png`. The geometric selector just never takes it.

**Why it's not "add pin_anchor to the candidate pool" (already tried, inert).** Per the
`_AUTO_LEVER_CANDIDATES` note in `glue.py` (experiment E1): `pin_anchor` is deliberately
NOT an auto-candidate because it only **raises honest area** (mcu 7.8→90, opamp 19.6→53.6)
and the cheap selector **minimises area**, so it'd never be picked even if listed. The
signal_bus tidiness (stacked resistors) is **invisible to the area objective.**

**The mechanism that fits (mirror the comb/orient overrides).** The comb also raises area
yet ships — via a **lazy override** (`_select_lever_combo`) gated on a specific legibility
signal (a residual visual short), self-gated to not regress the faithful family. P1 = a
**`pin_anchor` override** built the same way:
1. **Define a deterministic "signal-resistor rake/scatter" proxy** for the tidiness the
   VLM saw. Candidate: when ≥2 series/pull-up resistors connect a multi-pin IC's *adjacent
   signal pins*, the layout is "raked" if the resistors are scattered / their bus wires
   detour, and "tidy" if they're flush + in pin-order (the pin_anchor layout). Prior art
   to reuse: the **`detour_anchor` / wire-detour-span** work on `sch-gd-bend-penalty`
   (`_DETOUR_*`, `_max_wire_tree_span`) and `wire_over_pin_text`/crossing counts — measure
   which separates signal_bus default (high) from pin_anchor (low).
2. **Add a lazy `pin_anchor` override** in `_select_lever_combo`: when the proxy is high
   AND `_run_once(pin_anchor=True)` strictly reduces it AND holds the faithful electrical
   family (wofp/wops/wtb/wob, lethal, HARD — the comb-override's self-gate), accept it.
3. **Validate:** signal_bus auto-select → pin_anchor (stacked); the other 7 fixtures
   **byte-identical** (canon_compare); gates green.

⚠ **Anti-Goodhart:** the proxy must measure real legibility (resistor stack-order / bus
rake), not "pin_anchor is on." It must NOT fire on mcu/opamp (where pin_anchor sprawls and
regresses) — gate on the proxy + the faithful family, exactly like the comb override. The
end state: the VLM's signal_bus verdict is reproduced by a deterministic, free selector.

This is the concrete payoff of the VLM review: the eye found a win; P1 makes it shippable
without the eye.

---

## ✅ P2 — RESOLVED 2026-06-08: PR SR-44 CLOSED (not merged)
The decision is made — PR SR-44 is closed. Consistent with this session: P1 reproduced the
VLM's signal_bus finding **deterministically** (bus-scatter override), so the VLM is not
needed in the shipped pipeline. The VLM-as-evaluator + crossing-prefilter
(`vlm_select.py` + `test_vlm_select_crossing_filter.py`) remain on the closed-PR
`sch-gd-bend-penalty` branch if ever wanted as an opt-in audit tool; nothing on
`main` / `sch-gd-decrowd` depends on it. Original options below for the record.

- Close PR SR-44, **or** re-base it onto the post-SR-45 main: **drop R1/R4's mcu arbitration**
  (mcu is geometric now), **keep** R3's VLM-as-evaluator + the (still-uncommitted)
  crossing-prefilter (`vlm_select.py` + `test_vlm_select_crossing_filter.py`, sound work)
  as an explicitly **opt-in discovery/audit** capability — never a deterministic default
  (live, paid ~$4/corpus, ~70% per single pairwise).
- The VLM's durable value is as an **auditor** that surfaces wins the metric is blind to
  (it found P1). Keep it for that; don't put it in the shipped pipeline.

## P3 — Slice D research (deferred real-IC comb)
From `design/sch_gd_comb_slice_d_findings_2026-06-08.md`:
- **Centralized-GND tooth model** — let a tooth claim the board's single GND pad (route the
  gnd rail to it) so the comb works on real single-GND QFNs (bq25622's left-side caps).
- **comb ↔ bypass_rail arbitration** — bq25622's caps are BypassCapRail-owned; decide
  per-IC which motif wins (only relevant once a real IC needs the comb over the rail).
- **Wire comb into build_sch** — solar_charger is on the `build_sch` path; the comb only
  reaches `run_on_spec` today.

## Run env / gotchas
- venv `~/SilkRoute/kicad_mcp/.venv/bin/python`; `PYTHONHASHSEED=0`;
  `PYTHONPATH=<worktree>/kicad_mcp`. Iterate on `scratch/comb_oracle.py` (seconds).
- Gates SLOW + **SEQUENTIAL** (scaffold ~50 min, scorecard ~26 min; parallel OOMs the
  scaffold). `test_comb.py` is fast (~20 s). The `_select_lever_combo` orient/comb overrides
  are O(N²) — each selector call on a comb-bank fixture is minutes.
- Byte-identity: `scratch/canon_compare_20260607.py` (handles serializer wire-order
  nondeterminism — raw `diff` flags spurious reorders). Capture via
  `scratch/capture_serialized_20260607.py`.
- Pre-existing flaky: `test_connection_aware_orient.py::test_lever_off_is_byte_identical
  [signal_chain_3block]` (router nondeterminism; verified fail-then-pass on base).
