# Hand-authoring PCB placement GOLDs — procedure (2026-06-21)

**Audience: you, on a machine with the KiCad 10 GUI.** This is the end-to-end
procedure to turn a corpus scaffold into a *trustworthy* PCB-placement gold. Pull
this branch on that machine and follow it.

Companion code:
- `kicad_mcp/scripts/derive_pcb_gold.py` — measures your hand-placed board into the
  frozen reference (steps 4–5 below). Validated: it re-derives the existing bq25622
  gold byte-for-byte (modulo the free-form `source` label).
- `kicad_mcp/tests/test_placement_suite.py` — the gate the golds feed.
- `kicad_mcp/authoring/recipes/placement_suite.py` — `derive_gold`, the metric suite.

---

## 0. Why this matters (the binding constraint)

Only **3** boards have a trustworthy hand-placed gold (`derived_reference.json`):
**bq25622, tps25810, tps61235**. Every other board under
`tests/datasets/hand_authored_references/` with a `good_placement.kicad_pcb` is an
**auto-placed neutral-grid placeholder — you cannot trust it** (it has no
`derived_reference.json`). The datasheet→placement rubric's geometric bands can't
tell "bad placement" from "miscalibrated band" without a reference, so **more
trustworthy golds is the single highest-value data investment** for the placement
work (see `memory/project_datasheet_sensitivity_20260617.md`,
`memory/project_datasheet_nogold_adp5052_20260617.md`).

A gold is **achievable by construction**: the GOOD board is built from the *same*
spec the auto-placer uses, so the suite's contract ("GOOD ≻ every programmatic
BAD") is a fair comparison.

---

## 1. What a "gold" actually is

Three artifacts, in order of importance:

1. **`good_placement.kicad_pcb`** — the board *you* hand-place in KiCad. The source
   of truth. Your eyeball is the bar.
2. **`derived_reference.json`** — the gold *measured* from (1) by `derive_gold`:
   each companion's pose relative to the IC (radius + angle + rotation), plus
   detected columns / interchangeable groups / series chains. **Never hand-edit
   this** — it is generated. `test_derived_reference_matches_frozen` re-derives it
   from the board and fails if the committed JSON drifts.
3. **`library/intent/<name>.json`** (optional) — the per-`(net_role, role)`
   *direction* distilled from the gold (radius dropped — the anti-Goodhart
   projection). A recipe names it via `intent_ref` to drive the placer toward the
   datasheet-faithful arrangement.

---

## 2. Pick which parts to author (priority order)

These fixtures already have a scaffold + datasheet but **no `derived_reference.json`**
— promoting any of them to a real gold directly grows the trustworthy corpus:

**Tier 1 — best archetype coverage (author these first):**
- `mcu_decoupling_congestion` — **NEW this session**, the congested fixture (synthetic
  QFN-32, 12 decaps + 4 pullups). Spec authored + verified; see its README. No
  datasheet — judge by decap-to-pin SI craft. Doubles as the route-feedback loop's
  congested board.
- `lmr33630` — simple sync buck, the canonical "hot loop + inductor + FB divider".
- `tlv70033` / `ams1117` — small LDOs (different archetype from the switchers; the
  sensitivity study showed precision/LDO parts rank *differently* from switchers, so
  they're high-information).
- `lt3045` — precision LDO with a guard-ring (exercises the `guard_ring` primitive).

**Tier 2 — more switchers (breadth):**
- `lt8640` / `lt8640s` / `ltm4644` / `tps65263` / `tps59124` / `tps56a37` /
  `tps61088` / `tps7h4012` / `lm2662` / `tps546c25`.

Each fixture dir already has `datasheet.pdf` (where applicable), `spec.json`, and a
placeholder `good_placement.*`. Confirm a matching recipe exists at
`kicad_mcp/authoring/recipes/library/<recipe>.json` (usually same stem).

---

## 3. Re-seed the scaffold locally (do this once per part, before editing)

> **Pre-generated for you:** every target part already ships a
> `good_placement_wip.{kicad_pcb,kicad_sch,kicad_pro}` seed in its fixture dir
> (the `_wip` suffix marks "not yet hand-placed"). Just open the `.kicad_pro`,
> hand-place (§4), then **rename `good_placement_wip.*` → `good_placement.*`** and
> push to confirm completion. You can skip the re-seed script below unless you want
> a fresh seed from your own KiCad symbol libraries. (`ltm4644`'s vendored symbol
> is multi-unit and named `LTM4644EY#PBF`, remapped to `LTM4644:LTM4644` in the
> seed — fine for placement; mind it if you re-seed.)

The committed scaffolds were emitted in a sandbox; re-seed on your machine so the
board uses your real KiCad 10 footprints and you get a clean palette to drag from.
From the `kicad_mcp/` dir with the venv python:

```python
# scratch re-seed (adapt <name>/<recipe>); writes good_placement.* into the fixture dir
import json, shutil, tempfile
from pathlib import Path
from kicad_mcp.authoring import build_project

name = "lmr33630"           # the fixture
FIX  = Path("tests/datasets/hand_authored_references") / name
spec = json.loads((FIX / "spec.json").read_text())
tmp  = Path(tempfile.mkdtemp())
build_project(spec, tmp, project_name="good_placement", place_board=True)
for ext in ("kicad_pcb", "kicad_sch", "kicad_pro", "kicad_prl"):
    src = tmp / f"good_placement.{ext}"
    if src.exists():
        shutil.copy(src, FIX / f"good_placement.{ext}")
print("re-seeded", FIX)
```

(`mcu_decoupling_congestion` re-seeds the same way — pass
`layout_recipes=["mcu_decoupling_congestion"]` if you want the recipe's pours/keepouts
present in the scaffold, but the bare palette is fine to hand-place from.)

---

## 4. Hand-place the GOOD board (the actual work — KiCad GUI)

Open `good_placement.kicad_pro` → PCB editor. The parts sit in a neutral labeled
grid (ref + value on silk, ratsnest showing the nets), IC near the top, generous
Edge.Cuts, no pours. Drag each part into the **datasheet-faithful** arrangement.

**The contract — netlist frozen, only geometry changes.** Move/rotate parts only.
Never add, remove, or rewire a net; that invalidates the GOOD-vs-auto comparison.

**What "good" means (this is what the metrics measure):**
- **Decap → pin.** Each bypass cap hard against the power pin it bypasses, active
  pad facing the pin (inboard), GND pad outboard. Not on the IC body.
- **Orientation (M3).** Each part's active pad points at its IC pin; broadside
  tolerance is allowed (a sideways bulk cap is fine if its pad gap is within tol).
- **Tightness (M2).** Tight clusters, abutments — the hot loop especially
  (`PMID→SW→SYS` on a buck; inductor right at SW).
- **Structure (M4).** Output caps in a clean **column**; the FB divider as a
  **series chain** at the FB pin. `derive_gold` detects these automatically — if
  your caps line up, it records a column; if they scatter, it won't.
- **Datasheet figure.** If the part has a datasheet layout figure, match it (hot
  loop area, inductor side, keepout under SW). For `mcu_decoupling_congestion`
  (no datasheet) fan the 3 caps per power pin to the pin's outward direction and
  keep the IO pull-ups clear of the IO escape.
- **(Ideal) route it + add the ground plane** so the board doubles as routing/SI
  ground truth, like tps61235. Not required for the placement gold, but it makes
  the board usable by the M5 routability gate and the route-feedback loop.

Save (`Ctrl-S`). Eyeball it: `python kicad_mcp/scripts/review_board.py
tests/datasets/hand_authored_references/<name>/good_placement.kicad_pcb` →
composite + per-layer PNGs under `kicad_mcp/renders/pcb/<date>/`.

---

## 5. Derive the frozen gold (+ optional intent)

From `kicad_mcp/` with the venv python:

```bash
.venv/bin/python scripts/derive_pcb_gold.py <name> <recipe> --intent
# genuine parts whose footprint/symbol is vendored (not catalog) also need:
#   --register-module test_<name>_genuine
```

This binds the recipe (must be **0 unresolved** — it stops if not), measures the
board, writes `derived_reference.json`, and (`--intent`) distils
`library/intent/<name>.json`. Re-run after any board edit.

> Catalog-footprint parts (e.g. `mcu_decoupling_congestion` on `QFN-32`,
> `adp5052` on `QFN-48`) need no `--register-module`. Parts with a vendored
> footprint/symbol (e.g. the genuine bq25622 WQFN-HR18) need the part's
> `test_<name>_genuine.py` module to register it first.

---

## 6. Wire it into the gate

To make the new gold an active anti-Goodhart gate, add it to the suite:

1. **`tests/test_placement_suite.py`** → `REFS`: append
   `{"name": "<name>", "recipe": "<recipe>", "mod": "<register-module-or-None>"}`.
   The `mod` module must expose `_register()` (footprint+symbol) and optionally
   `LIB_SYMBOLS`. For a catalog-footprint part with no vendored symbol you may need
   a tiny `test_<name>_genuine.py` (model it on `test_adp5052_genuine.py`, which
   rides the synthetic catalog footprint).
2. If you wrote an intent json, add `"intent_ref": "<name>"` to the recipe and
   the suite's `test_shipped_intent_ref_registered_and_in_sync` will guard it.
3. Run the suite:
   ```bash
   .venv/bin/python -m pytest tests/test_placement_suite.py -k "<name>" -q
   # full (incl. the @freerouting M5 gate if the board is routed + ground-planed):
   .venv/bin/python -m pytest tests/test_placement_suite.py -m "" -q
   ```
   The gate asserts: the GOOD board scores itself perfectly (M1≈0, M3=1, M4=1), and
   ranks strictly above the auto-placement and the synthetic loose/misorient/scramble
   BADs on the metric that diagnoses each.

---

## 7. Per-part checklist

- [ ] Re-seeded locally (real footprints, palette).
- [ ] Netlist identical to `spec.json` (no adds/removes/rewires).
- [ ] Decaps hard against their pins, oriented; hot loop tight; output caps a column;
      FB divider a chain.
- [ ] (Ideal) routed + ground plane for routing/SI ground truth.
- [ ] Saved as `good_placement.kicad_pcb`; eyeballed via `review_board.py`.
- [ ] `derive_pcb_gold.py` run → `derived_reference.json` (+ `intent/<name>.json`).
- [ ] Registered in `test_placement_suite.py` REFS; suite green.
- [ ] Committed: `good_placement.*`, `derived_reference.json`, `intent/<name>.json`,
      any new `test_<name>_genuine.py`, README updated.

---

## 8. Commit + hand back

Commit per part (keeps the gold + its board together) and push so it lands back on
the dev box:

```bash
git add tests/datasets/hand_authored_references/<name> \
        kicad_mcp/authoring/recipes/library/intent/<name>.json \
        tests/test_placement_suite.py tests/test_<name>_genuine.py
git commit -m "feat(corpus): <name> hand-authored placement gold"
git push
```

Target: get the trustworthy gold count from **3 → 6–8**. That's what lets the
placement rubric be validated (not just self-consistent) and breaks the overfit to
the original three.
