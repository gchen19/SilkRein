# PCB pipeline lane — kickoff, 2026-08-29

**Written after:** epic SR-1221 closed (2026-08-27 → 08-29, 15 children, 17 PRs).
Supersedes `design/pcb_placement_kickoff_next_2026-08-22.md` for the
datasheet→footprint→placement→layout lane. Every number is from the merged
state on `main@00f8eb2b`, not from session memory. The worked evidence is
`design/pcb_pipeline_walkthrough_tps62130_2026-08-27.md`.

## What SR-1221 established

The agent-facing lane was run end-to-end on a part the repo had never seen
(TPS62130, 3×3 VQFN buck, SLVSAG7F). The rule-driven placement scored 0.79 on
the manufacturer's rules and **shorted three nets at placement time**; the
verdict machinery could not see it, and the bare (no-recipe) path placed a
9-part buck as a height-sorted grid. Every gap was fixed by measurement:

| what | before | after (`main@00f8eb2b`) |
|---|---|---|
| recipe source | ~100 lines of hand JSON per call | `register_layout_recipe` → library, auto-selected (SR-1232) |
| placement DRC (recipe arm) | 3 shorts + 1 clearance + 1 courtyard + 3 mask bridges | **0** (SR-1222 SR-1236 SR-1253 SR-1223) |
| DRC floors in `.kicad_pro` | none — KiCad built-ins judged every standard board | fab profile floors incl. hole-to-hole 0.5 mm (SR-1256 SR-1255) |
| EP thermal via field | 10 vias @ 0.418 mm pitch (fab reject, DRC *warned*) | 12 @ ≥0.975 mm, derived from the rules (SR-1255) |
| routed | 0 unconnected / 26 errors, `ok: true` | 0 / **0**, `drc_clean: True` (SR-1229) |
| passives | −120°/−135°, pads off the body | 0/90, pad angles stamped (SR-1223 SR-1253) |
| rule score | 0.786 with an unsatisfiable check and an N/A check | 0.820, 10/10 measured (SR-1225 SR-1226) |
| requested objective silently absent | `layout_recipes: {}` | `placement_mode` + warning (SR-1224) |
| PCB iteration | 49–63 s (sch_gd lever selection) | 2.7 s with `reuse_schematic=True` (SR-1231) |
| bare arm | grid, `decouplers_snapped: []` | 4 decouplers inferred from the netlist, HPWL 69.7 → 53.5 (SR-1230) |
| passive catalog | stops at 1206 | 1210/1812/2220/2512 (SR-1227) |
| `thermal_via_field` | not on the MCP surface | exposed; declared-but-unstamped reported (SR-1228) |

**The one-line lesson:** intent-score wins alone prove nothing (PR SR-297) — here
a *rule* score of 0.79 hid three shorts and a 0.118 mm drill gap. Every
"clean" claim in this lane is now made against `kicad-cli pcb drc` run **in
place** with the project file, counted **by type**, against the **fab floors
written into the project**, and branched on `drc_clean`.

## The loop an agent runs today (use it)

```
fetch datasheet → read §Layout / pin table (agent-as-VLM)
register_layout_recipe(recipe, name)                    # library entry, cites required
build_project(spec, out, place_board=True, use_library_recipes=True,
              place_considerations=True, thermal_via_field=True)   # ~60 s first time
build_project(..., reuse_schematic=True)                # 2.7 s per PCB iteration
kicad-cli pcb drc  (in place)  → 0 errors is the bar   # rules block is now real
autoroute(pcb, out) → branch on drc_clean, read drc_errors_by_type
scripts/review_board.py → LOOK (the −120° pads and the 0.4 mm via grid were
                           both found by eye, not by a gate)
```

Measurement layer: `scripts/pcb_bench.py --ratchet` (toys T1–T10; T10
`adjacent_pin_companions` is the SR-1222 canary), the 7-gold corpus hash compare
(`scratchpad/corpus_hash.py` pattern — recipe-only builds, hash the `.kicad_pcb`),
`grade_layout_considerations` with `n_applicable` read before the mean.

## Ranked lanes

### A. SR-1312 — second fresh-part walkthrough — **START HERE**
n=1 is not evidence the fixes generalise. An LDO (SOT-23-5) plus a DPAK variant
exercises the paths TPS62130 did not: no EP / no switch node
(`path_short`/`plane`/`decouple`-only rules), a thermal tab, a 90° library
footprint, `_between_pins` with two adjacent GND pins. Same doc shape, every
defect its own child. Budget: an afternoon now that the loop is ~3 s/iteration.

### B. SR-1313 — the FR ×3 bench for three opt-in levers
`infer_decouples` (default on, routing arm unrun), `split_cap_roles_by_value`
(opt-in), `thermal_via_field` (opt-in) — one controlled-interleaved bench on the
four fast golds + TPS62130, DRC by type via SR-1229's verdict, decides three
default flips. SR-1154 (`power_flow`) rides the same harness. **Only one session
runs Freerouting at a time on this box.**

### C. SR-1314 — the bq25622 anomaly
The inferred bare cascade beats the recipe placement on its own headline rule
(input hot loop 6.98 vs 8.09 nH). A recipe that loses to the netlist on the
rule it exists for is a recipe bug or a grader bug; 20 minutes to name which.

### D. SR-1315 / SR-1316 — the two infra traps that cost the most time
KRT silently resolving 0.15.11 from a worktree (`krt_finish_failed` on a board
0.18.2 closes); the box-wide `gh` account flipping under a session (three times
in one day — watchers die, `claim.py` reports a false CLAIM LOST).

### E. Not this lane
SR-1199 / SR-1200 / SR-1202 (corpus gold parity, hand-reference DRC, the detached-DRC
helper) belong to another agent's arc; SR-1016 masks and SR-596 rotation packing
stay deferred.

## Standing bars (measured — do not relitigate)

* DRC **in place** (project file beside the board), **by type**, `--severity-all`,
  against a `.kicad_pro` that carries `design_settings.rules` — if it does not,
  the verdict is against KiCad's built-ins and means nothing (SR-1256).
* A toy is a canary only if it **fails on main** — the first T10 passed on main
  and was reshaped until it reproduced (`tight_decaps` was the trigger).
* Gold corpus byte-identity on every default-path change; a lever that moves a
  gold ships opt-in until FR ×3 says otherwise.
* Rule-score comparisons only at equal `n_applicable`: SR-1226 *lowered*
  `placement_mean` 0.786 → 0.729 by making an N/A check measurable — the
  better number was the lower one.
* The lint ratchet (`lint_ratchet.py --vs-base origin/main`) gates the push;
  plain `ruff` green is not enough (two PRs went up red on it).

## Traps recorded this arc

* `python some_script.py` from a worktree imports **main's** package via the
  editable finder (the script's dir is `sys.path[0]`); `python -` / `-m` /
  `PYTHONPATH=.` from `<wt>/kicad_mcp` import the worktree. Print
  `kicad_mcp.__file__` next to every probe result.
* A worktree's KRT submodule is empty → `~/.local/opt` KRT 0.15.11. Export
  `KICAD_ROUTING_TOOLS_DIR=~/SilkRoute/references/KiCadRoutingTools`
  and read `cooperative.backend` (SR-1315).
* `gh` "Could not resolve to a Repository" ⇒ `gh auth switch --user gchen19`;
  empty `gh pr checks` output is *unknown*, never "no pending" (SR-1316).
* A DRC report's `pos` is the marker, not a pad centre; `shorting_items` is a
  connectivity finding — reason from the rendered copper.
* Snapping inside `_orient_toward` moved three corpus golds and fixed nothing:
  its raw angle feeds other decisions. The fix for the diagonal passives was
  the auto GND-bridge's pin-pair choice (SR-1223), found with `sys.setprofile`
  on `rotations`, not by reading code.
* A background `sleep`/poll longer than ~1 h is killed; poll in ≤10-minute
  foreground slices or use a persistent Monitor keyed on state *changes*.

## References
`design/pcb_pipeline_walkthrough_tps62130_2026-08-27.md` (the evidence) ·
`design/pcb_placement_datasheet_research_2026-08-17.md` (the epic's analysis) ·
`design/pcb_placement_kickoff_next_2026-08-22.md` (the prior kickoff, SR-1009 lanes)
