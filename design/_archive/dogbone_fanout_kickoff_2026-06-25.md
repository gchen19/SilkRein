# Next-session kickoff: dogbone fan-out to planes (fix the pour/via machinery)

**Read first:** `design/dogbone_fanout_result_2026-06-24.md` (the diagnosis this
continues) and `design/inductor_orientation_result_2026-06-24.md` (the placement
that's already done). Branch: `pcb-pipeline-dev` (HEAD ~`9496452`).

## Goal

Make max38641 route to **0 unrouted** on its real **4-layer** stack by escaping the
power/return pads to PLANES through clean dogbone vias — the mechanism the
hand-authored `solar_charger` U4 layout uses (4-layer; +3V0/GND poured; 266 vias).
The placement is already correct (in-line SW→L→VOUT→Cout chain, both inductor pads
short — `cluster_output_caps`); the route is blocked by our pour/via EMISSION, not
placement.

## The blocker (measured this session)

Every plane build routes WORSE than the bare 2-layer (which is 1 unrouted):
- 4-layer + planes + `return_vias` + `wide_net_vias` → 12→7 (orphan 0.0005 mm via stubs)
- 4-layer + planes only, FR self-fans-out → 5–7 (FR won't cleanly drop pads onto the pour)

So the existing machinery regresses the route. Two root causes to fix.

## Repro (the harness to iterate against)

```python
# from kicad_mcp/, .venv/bin/python, FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java
import copy, json, tempfile, sys; from pathlib import Path
sys.path[:0]=[".","tests","scripts"]
from kicad_mcp.authoring import build_project
from kicad_mcp.autorouter import autoroute, FreeroutingJarBackend
from render_nogold_placements import LIB, _load
import max38641_build as m; m._register() if hasattr(m,"_register") else None
spec=copy.deepcopy(m._spec()); spec["board"]={"layers":4,"fab_profile":"jlcpcb_4layer"}
rec=json.loads((LIB/"max38641.json").read_text())
td=Path(tempfile.mkdtemp())
res=build_project(spec,td/"f",project_name="max38641",place_board=True,layout_recipes=[rec],
    extra_lib_symbols=getattr(m,"LIB_SYMBOLS",None),refine_seed=0,cluster_output_caps=True,
    generate_pours=True,pour_power_planes=True,return_vias=True,wide_net_vias=True)
ar=autoroute(Path(res["files"]["pcb"]),backend=FreeroutingJarBackend(),out_pcb=td/"r.kicad_pcb",
    timeout_s=180,options={"passes":30},verify=True)
print([" <-> ".join(i["description"][:50] for i in u["items"]) for u in ar["drc_after"]["unconnected_items"]])
```
Render to eyeball: `kicad_mcp/scripts/review_board.py` (per-layer PNGs); follow the
render-outputs skill. The 4-layer routed render from this session is at
`renders/pcb/2026-06-24/dogbone-fanout/`.

## The three fixes (in order)

1. **Clean pour→pad ties.** Verify the emitted +3V0/GND zones actually connect to
   the pads sitting on them (thermal-relief spokes or solid), so FR sees a pad as
   already on the plane and only needs a via — not a full surface route. Suspect the
   pad is currently isolated from the pour it overlaps. Pour/zone emission is in
   `kicad_mcp/authoring/pcb_writer.py` (zone emitter) + the pour specs from
   `recipes` (`generate_pours`/`pour_power_planes`/`compiled.pour_specs`). Check a
   pad-in-zone with `kicad-cli pcb drc` + open in KiCad: does the pad show connected
   to the plane (ratsnest gone) before routing?

2. **Real dogbone, not orphan stub.** Replace the degenerate-stub via stamping with
   a pad→neck→via→plane dogbone: a short fixed trace from the pad to a via whose
   (x,y) is INSIDE the plane pour, `(type fix)` so FR keeps it and routes the rest
   off-surface. Stamp for: the inductor +3V0 pad, the output-cap +3V0/GND pads, IC
   GND. The current stampers to refactor:
   - `_stamp_recipe_return_vias` / `recipes.generate_return_vias` — `__init__.py:223`
     (GND return vias — these leave the 0.0005 mm stubs).
   - `_stamp_recipe_wide_net_vias` — `__init__.py:312` (power-net island vias).
   - `_strip_orphan_gnd_vias` — `__init__.py:214` (the existing orphan cleanup; the
     real fix makes stripping unnecessary).

3. **Validate via-in-copper (generalize BUG-C).** Never stamp a via where the target
   net isn't actually poured at that (x,y,layer). The existing gate is
   `_pour_gate.gnd_plane_poured` + the BUG-C comment at `__init__.py:979-990`;
   generalize it from "is a GND plane poured anywhere" to "is net N poured at THIS
   via's (x,y) on a reachable layer."

## Success criteria

- max38641 4-layer routes to **0 unrouted**, DRC-clean (`kicad-cli pcb drc`).
- The route looks like the hand reference: LX short on top, +3V0 wide + plane-backed,
  GND pads via'd to plane (render review).
- Gold corpus byte-identical with the new stamping OFF / on the old paths (the bq
  force-path `return_vias` tests must stay green — run `test_route_feedback`,
  `test_sw_inner_via_stamping`, placement/corpus suites).
- Then enable the 4-layer + dogbone path for the no-gold buck gallery and re-render.

## Context already banked (don't redo)

- Placement is correct: `cluster_output_caps` (in-line chain), both inductor pads
  short (SW 1.86 mm, VOUT 1.89 mm) — `ccf527f`. Don't re-litigate placement.
- 2-layer no-plane gives 1 unrouted (the floor); the residual is the inductor
  +3V0-pad escape, which ONLY a plane fan-out closes.
- The B.Cu pad-mirror inconsistency (emitter vs `_parse_pads` vs KiCad export) is a
  separate known gap (`backside_relocation_result_2026-06-24.md`) — not needed here.
