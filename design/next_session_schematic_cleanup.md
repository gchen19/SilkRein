# Next-session prompt: continue schematic cleanup

Paste into a new Claude Code session at `~/SilkRoute`.

---

We're continuing schematic-emission cleanup on the kicad_mcp /
solar_charger pipeline. The core foundation is shipped — boundary
tiers, cluster real-estate (cluster_first + paper-boundaries +
auto-split), trace paths (route_2node_wire candidate-detour +
give-up-to-label fallback). What remains is **fixing visible bugs
in the rendered output**.

## First step: read the authoritative state

Read `project_current_state_20260519.md` in memory. It lists
features in HEAD (with commit hashes you can verify) and the
identifiable bugs from the prior session. Trust that entry over
any older session memory — earlier "shipped" / "improved" claims
in those retros were either working-tree-only or based on lex
tuples that didn't match the visual render.

## Second step: render and look

Before you do anything, run:

```
PYTHONHASHSEED=0 .venv/bin/python -c "
from kicad_mcp.authoring.sch_writer import build_sch
from kicad_mcp.authoring.sch_extractor import extract_spec
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.rendering import render_schematic
from pathlib import Path
import json, sys; sys.path.insert(0, 'kicad_mcp')

REPO = Path('.')
assigns = json.loads((REPO / 'solar_charger/cluster_assignments.json').read_text())
out_dir = REPO / 'renders/baseline-$(date +%Y%m%d)'
out_dir.mkdir(parents=True, exist_ok=True)
for sheet in ('mcu_touch_display', 'charger_and_usb_pd'):
    src = REPO / f'solar_charger/{sheet}.kicad_sch'
    spec = extract_spec(src)
    cmap = assigns['sheets'].get(sheet, {})
    for p in spec['parts']: p['subsystem'] = cmap.get(p['ref'], sheet)
    circuit = pcb_writer.parse_spec(spec, strict=False)
    out = out_dir / f'{sheet}.kicad_sch'
    build_sch(circuit, out, preserve_edits=False, strict_footprints=False,
              extra_lib_symbols=spec.get('_lib_symbols', {}),
              use_cluster_architecture=True)
    s = score_schematic(out)
    render_schematic(str(out), str(out.with_suffix('.png')))
    print(f'{sheet}: {s.lex_tuple()}')
"
```

**Open the resulting PNGs and look at them.** The lex tuple is a
signal but it doesn't catch visual crowding. The user has been
emphatic about this — don't claim "improvement" based on numbers
alone.

## Third step: pick ONE visible bug

The current_state entry lists six bugs in priority order. Don't
try to fix more than one at a time. The two highest-priority
visible bugs:

1. **cluster_u3 dense knot on charger** (top-left of
   `charger_and_usb_pd.png`). Many decoupler caps stacked near
   the charger IC with overlapping bodies and labels piled on
   top. The boundary scorer reports a "good" number for this
   sheet but the render says otherwise. Compare against
   `solar_charger/charger_and_usb_pd.kicad_sch` (hand-authored
   source) rendered the same way to see what "good" looks like.

2. **F1 fixture chain regression**
   (`tests/datasets/wire_length_min/F1_two_chain_clusters.spec.json`).
   3 chips in a row in the spec; cluster_arch packer lays them
   out vertically (HPWL 101→193 mm worse). Lower-impact than #1
   but isolated and reproducible — easier to land a clean fix.

## Workflow rules — read these before touching code

- **Render and eyeball every change.** See
  `feedback-render-and-eyeball` and
  `feedback-dont-trust-lex-tuple-alone`. The lex tuple is a
  gate, not proof.

- **Run the regression test before committing.**
  ```
  pytest kicad_mcp/tests/test_solar_charger_regression.py -v
  ```
  See `feedback-solar-charger-regression-check`. This is the
  emission-aware gate that the optimizer's internal safety-net
  isn't. If solar_charger lex regresses, don't commit.

- **Commit incrementally.** The parallel agent (datasheet
  extraction work) modifies the same files. An uncommitted
  fix in `sch_writer.py` got overwritten last session — the
  give-up-to-label code was lost and re-committed 24 hours
  later. Don't sit on working-tree changes.

- **Show side-by-side renders to the user** before claiming
  improvement. Two PNGs — before and after — at the same dpi.

## What NOT to do

- Do NOT re-enable `use_trace_optimizer` in the
  `use_cluster_architecture` umbrella. It's reverted in commit
  `cc11dba` for a reason — predictive divergence between the
  optimizer's L-route heuristic and actual emission. The
  optimizer's safety-net rolls back against ITS OWN counters,
  not against `boundary_score` on the emitted schematic, so it
  can accept "improvements" that the renderer shows as worse.
  If you want to re-attempt coupling, the safety-net needs to
  re-score the actual emitted `.kicad_sch`.

- Do NOT claim "shipped" based on a single lex-tuple
  measurement. Numbers can go down while the render gets worse
  (this happened multiple times last session, documented in
  `feedback-dont-trust-lex-tuple-alone`).

- Do NOT chase the F1 fixture's HPWL number in isolation —
  fixing it via the optimizer regressed solar_charger. Fix the
  underlying placer behavior (`Cluster.pack` doesn't minimize
  HPWL for chain topology) if you go after F1.

## Useful pointers

- Code: `kicad_mcp/authoring/sch/` (cluster_placer, cluster,
  cluster_sheet_planner, routing, geometry, label_direction).
  `kicad_mcp/authoring/sch_writer.py` is the orchestrator.
- Tests: `kicad_mcp/tests/test_solar_charger_regression.py`,
  `test_within_cluster_wire_length.py`,
  `test_dense_corpus_score.py`.
- Hand-authored reference: `solar_charger/*.kicad_sch` — what
  "good" looks like for comparison renders.
- Render dir: `renders/cluster_first/AC_restored-20260519/` is
  the last baseline rendered; new renders should go under
  `renders/<phase>/<YYYYMMDD>-<label>/`.

Start by reading `project_current_state_20260519.md`, then run
the build+render snippet, then describe what you see in the
charger PNG before proposing any fix.
