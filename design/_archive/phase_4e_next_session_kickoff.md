# Phase 4e — next session kickoff (post `ec1f301`)

Continuing from `Phase 4e sub-slice 2: joint trace + boundary
optimizer scoring`. Three commits in this thread:

- `7d26d8e` — label resolver: shifts first, rotation as last
  resort only when fully clear.
- `7888a38` — Phase 4e sub-slice 1: trace optimizer (body-only
  score). Cut trace length in half on solar_charger; introduced
  label x label regression.
- `ec1f301` — sub-slice 2: joint score including pin_text +
  predicted labels + free-text. Cut total residual overlap from
  19 (body-only) to 14, but still 12 worse than no-optimizer (2).

## The thing that's still broken

Open `renders/phase_4d_two_phase/20260515-121752_joint_opt/`
overlays. The optimizer found better part positions for trace
length and HARD obstacle avoidance, but the rendered label
clusters still overlap each other. Pool counts:

| layout                     | sub_0 (l×b + l×l) | sub_1 | total |
|----------------------------|-------------------|-------|-------|
| no optimizer (strict_rot)  |    0+1            |  1+0  |   2   |
| joint opt (ec1f301)        |    0+5            |  2+7  |  14   |

The 14 residual overlaps are concentrated in two patterns:
1. Predicted label bbox the optimizer used UNDERESTIMATES the
   actual rendered footprint. The optimizer's
   `_predicted_label_bbox` returns a glyph-tight rectangle; the
   live emit path adds `LABEL_CONNECTION_PAD_MM = 2.54mm` on the
   wire side (and for global_labels, a hex-tag chevron).
2. The annotation_collisions resolver runs AFTER the optimizer
   and may rotate/shift labels into positions the optimizer
   didn't predict, occasionally pushing them into peers.

## Smallest first fix (likely high-leverage)

Match the optimizer's `_predicted_label_bbox` to what the live
parser sees. The obstacle_pool already builds correct label
bboxes via `_bboxes_for_label_rotations` — reuse that for plain
labels and `arrow_length_mm + lateral_mm` for hex labels. Two
file refs:

- `kicad_mcp/authoring/trace_solver/cluster_optimizer.py`
  function `_predicted_label_bbox` (lines ~90-115).
- `kicad_mcp/authoring/sch/annotation_collisions.py`
  function `_bboxes_for_label_rotations` (lines ~33-145) is the
  source of truth.

Use rotation=0 since the optimizer doesn't predict rotation
(the resolver rotates later). Pass connection_pad_mm,
arrow_length_mm, lateral_mm for the kind:

```python
from ..sch.annotation_collisions import (
    _bboxes_for_label_rotations,
    LABEL_CONNECTION_PAD_MM,
    GLOBAL_LABEL_ARROW_LENGTH_MM,
    GLOBAL_LABEL_LATERAL_MM,
)
```

For each emitter, distinguish plain vs global_label (`net_strategy`
already tracks this — pipe `kind` into `label_emitters` entries).

## Next-after-that

3. Performance: incremental scoring. Today's evaluate is O(parts +
   pin_text + labels + net_edges) per candidate. Solar_charger
   takes ~90s with `search_radius=3, max_iters=6`. To restore
   `search_radius=6, max_iters=16` (the pre-sub-slice-2 default),
   cache:
   - body-body collision count (changes only when the MOVED ref's
     body intersects a different ref's body).
   - per-net trace length + crossing count (changes only when the
     MOVED ref is in the net OR a non-endpoint body it crosses).
   - predicted-label collisions (change when MOVED ref's labels
     move).

4. Label fallback (task #18, still pending). Per user directive:
   "When there's no choice - a net label gets used, and space is
   made for it." The optimizer's residual `hard` count after
   convergence flags nets whose L-route still crosses a body.
   Drop those from `drawn_nets`, let the per-net emit loop emit
   per-pin labels for them. The annotation_collisions resolver
   makes space.

   Implementation site: after the optimizer block in
   `sch_writer.build_sch` (line ~1185 area), build a
   `unroutable_nets: set[str]` from the optimizer's final
   evaluation. Pass it into `_emit_wire_segments` (or filter
   `nets_for_solver` before MST).

5. Heavier soft penalty in the score. Today it's
   `(hard, soft, length)` lex — soft only matters as tiebreak
   after hard ties. A 1-grid length saving currently dominates a
   soft collision. Try `(hard, soft + length / STUB_LEN, length)`
   so a soft collision costs ~5mm of length.

## What NOT to do

- Don't run the FULL annotation_collisions resolver inside the
  optimizer's inner loop. Score-time prediction is the right
  granularity; the resolver's full pass is the final polish.
- Don't extend the optimizer to other parts' subsystems (no
  inter-cluster moves).
- Don't try rotation. Sub-slice 1 explicitly out-of-scope.

## Test contract

`tests/test_obstacle_pool.py +
test_trace_tighten_annotation_dedup.py +
test_keepout_annotation.py + test_authoring.py +
test_roundtrip_fidelity.py + test_keepout.py` must stay green.
Default-off (`use_trace_optimizer=False`) preserves the byte
canaries. Verified at HEAD: 119 passed, 2 xfailed.

## Memory pointers

- `[[project-phase-4d-bbox-correctness]]` — bbox accuracy work
  this all sits on top of.
- `[[project-phase-4d-trace-solver-shipped]]` — original trace
  solver pipeline; the optimizer wedges between FR/K placement
  and `solve_mst_pairs`.

## Verification recipe (paste-ready)

```
cd ~/SilkRoute
PYTHONPATH=kicad_mcp python3 scripts/two_phase_render.py \
    --mode phase_b --debug-overlay --label after_fix
PYTHONPATH=kicad_mcp python3 << 'EOF'
from pathlib import Path
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.geometry import bbox_overlap
import re, glob
latest = sorted(glob.glob("~/SilkRoute/renders/phase_4d_two_phase/*after_fix*"))[-1]
for sub in ['subsystem_0', 'subsystem_1']:
    pool = build_pool_from_sch(Path(latest)/f'{sub}.kicad_sch')
    label_kinds = {Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL}
    bodies = [o for o in pool.iter_obstacles() if o.kind == Kind.BODY]
    labels = [o for o in pool.iter_obstacles() if o.kind in label_kinds]
    lb = sum(1 for l in labels for b in bodies if bbox_overlap(l.bbox, b.bbox, margin=0.01))
    ll = sum(1 for i,a in enumerate(labels) for b in labels[i+1:] if bbox_overlap(a.bbox, b.bbox, margin=0.01))
    print(f'{sub}: lab×body={lb}, lab×lab={ll}')
EOF
```

Target: lab×body == 0 and lab×lab close to no-opt baseline (1) on
both sheets.
