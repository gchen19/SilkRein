# Epic SR-121 — corpus routing-residual — NEXT KICKOFF (prepared 2026-07-02)

Read this first, then `gh issue view 121` and the per-slice issues. This is the
hand-off for the remaining slices after the 2026-07-01/02 session.

## Where things stand

| slice | issue | state | where |
|---|---|---|---|
| wide-vip In1-free guard | SR-117 | **DONE** — PR **SR-129** open (code+tests, FR-free) | `slice/117-widevip-in1-guard` |
| broaden EPAD `thermal_via_field` | SR-119 | **DONE** — PR **SR-130** open, FR-validated ×3 | `slice/119-thermal-via-field` |
| adp5052 PVIN stitch gaps | SR-116 | **diagnosed, fix not started** | this doc §A |
| tps65263 last-2 residual | SR-118 | not started (low-ROI FR tail) | this doc §B |
| lt7826 pivot | SR-120 | **blocked on a fixture** | this doc §C |

Both PRs target **`pcb-pipeline-dev`** (the epic base), not `main`. Merge/close
them before or alongside the remaining slices.

### What SR-130 actually shipped (important — it was amended)
FR validation showed the EPAD thermal field **does not transfer count-neutrally**:

| board | with field | without | verdict |
|---|---|---|---|
| lmr33630 | `[0,0,0]` | — | floor-0 WITH the field → tie is free ✅ |
| tps59124 | `[9,9,9]` | `[7,7,7]` | field costs **+2 unrouted** → **reverted** ❌ |
| tps7h4012 | n/a | n/a | not gallery-routable (no VOUT pin → `unresolved`); DRC tie only |

So PR SR-130 enables the field on **lmr33630 + tps7h4012 only**. **tps59124's EPAD is
still isolated** — a follow-up (needs a routing-neutral / sparser field that ties the
pad without blocking the 2 escapes). (PR title still says "3 bucks"; `gh pr edit` is
blocked by the classic-projects GraphQL error — the corrective PR comment is authoritative.)

## Environment for the next session

- Worktree used this session: `~/SilkRoute-epic121` (branches off `pcb-pipeline-dev`).
- Builds/DRC run via the **main** venv `~/SilkRoute/kicad_mcp/.venv/bin/python`
  from within the worktree — the `sys.path.insert(0, worktree_ROOT)` in the scripts makes
  `import kicad_mcp` resolve to the worktree copy (verified). No per-worktree venv needed
  for build/DRC/FR-count work.
- FR needs `FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java` (JDK 25 for FR 2.2.4).

## FR harness (now committed — don't lose it again)

`kicad_mcp/scripts/fr_residual_count.py` recreates the lost `_fr_board.py`. It routes a
board through the epic's exact gallery flow and prints the ×3 unrouted sample:

```
cd kicad_mcp
FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java \
  .venv/bin/python scripts/fr_residual_count.py adp5052 3
```

- `FANOUT=0` → single baseline route (skip the best-of via-in-pad search). **Use this for
  manufacturable claims** and for slow dense boards (tps59124 ≈ 9 min/route via the KRT finish).
- `THERMAL=0` → route without the EPAD thermal field (build_kw override, no recipe edit) so
  with/without-field runs go concurrently under matched contention.

### ⚠ Two traps this metric has (both bit us this session)
1. **The `after` count is short- AND DRC-blind** (`unconnected_items` only). `_route_best`
   with `try_fanout=True` optimizes it, so it picks `via-in-pad:full` and reports adp5052 = **2**
   — but only by stamping **28 non-HDI 0.15 mm microvia holes**. The honest manufacturable
   residual (FANOUT=0 baseline + DRC) is **7**. Always DRC the routed board; use FANOUT=0.
2. **FR count is contention-sensitive** (not just wall-time). Don't run FR while this box's
   self-hosted CI runner is active — check `pgrep -f 'Runner.Worker'` and load. CI on branch
   `ci/local-runner-setup` runs the fast suite on a ~6 h cadence, ~2 h 20 m each; it saturates
   the box (load ~30). Quiet gaps of ~3.5 h open between runs. `pgrep -af 'freerouting|fr_bench'`
   for other FR users too (never run alongside another FR tool — user rule).

---

## §A — SR-116 adp5052 PVIN plane-island stitch gaps (the biggest remaining win)

**Routed-board ground truth (FANOUT=0 baseline, DRC'd):** 7 unrouted + 1 DRC error. Breakdown:

| residual | count | class |
|---|---|---|
| `Zone [PVIN2] on F.Cu` disjoint pair | 2 | **F.Cu power-island stitch gap** |
| `Zone [PVIN4] on F.Cu` disjoint pair | 2 | **F.Cu power-island stitch gap** |
| `Zone [SW1] on F.Cu` disjoint pair | 2 | **F.Cu island stitch gap** |
| `Via [GND]` ↔ `Pad 2 [GND] of R10` | 1 | GND stitch |
| `FB5` (U1↔track), `FB1` (R1↔U1) | — | feedback-net escapes (in the 7) |
| DRC: "intersecting zones must have distinct priorities" | 1 | zone-priority emit bug |

**Two root causes, both located:**

1. **Zone-priority DRC** — `local_power_pour_specs` (`kicad_mcp/authoring/recipes/hot_loop.py:1521`)
   stamps every island at the *same* `priority` (default 5). adp5052 has 6 local power pours
   (PVIN1–5, VOUT5); overlapping hulls on F.Cu → the DRC error. Fix = distinct per-island
   priority, ideally **only bumped on actual overlap** so non-overlapping boards stay
   fill-identical. ⚠ Changing priority alters fill order on *every* board with local power
   pours (tps65263 etc.) → FR-revalidate those; not byte-identical.

2. **Disjoint F.Cu power-zone islands (the 6 unrouted, the real win)** — PVIN2/PVIN4/SW1 each
   show as an unconnected *zone↔zone* pair: the local F.Cu island isn't tied to the same net's
   other copper (its `wide_nets` inner-link landing / plane). The stitcher
   (`generate_wide_net_vias` + the `wide_nets` `inner_link` mechanism) isn't dropping a via
   that bridges each disjoint island to its net. Fix = ensure every `local_power_pours` island
   gets a stitch via to its inner-link (or merge co-net F.Cu islands before refill).

**Recipe facts** (`adp5052.json`): `pours` = **PGND only** (In1.Cu + B.Cu) — PVIN is NOT a
build-time plane; it's `local_power_pours` F.Cu islands + `wide_nets inner_link`. GND plane is
on **In1**, so wide-vip's F↔In1 microvia is (correctly) NOT used here (it'd land in the plane —
that's what PR SR-129's SR-117 guard now enforces automatically).

**Plan:** (a) fix the priority emit (overlap-aware); (b) make the island stitcher tie each
disjoint PVIN/SW island; (c) `FANOUT=0 fr_residual_count.py adp5052 3` + DRC → target **7 → ≤5**,
DRC-clean, no HDI; (d) confirm tps65263 and other local-power-pour boards didn't regress
(FANOUT=0 ×3 each). Judge on baseline+DRC, never the fanout best-of count.

## §B — SR-118 tps65263 last-2 residual (low-ROI, do last)

VOUT1 (F.Cu stub stops ~0.72 mm short of its F↔In1 microvia) + VOUT3 (routed on B.Cu but the
wide-vip microvia only spans F↔In1 → layer mismatch). Options in the issue: a direction-swept
fixed escape stub for VOUT1; an In1-preference hint or stacked microvia for VOUT3. Attempt only
after SR-116. FR-gated.

## §C — SR-120 lt7826 pivot (blocked on a fixture first)

`lt7826` has **no `spec.json`** under `tests/datasets/hand_authored_references/lt7826/`, so
`render_nogold_wiring._load("lt7826")` / the FR harness can't build it (`FileNotFoundError`).
The `LFCSP-19_LT7826` footprint IS in the catalog and `lt7826.json` recipe exists — only the
spec/fixture is missing. **Prereq task:** author `lt7826/spec.json` (+ any `derived_reference.json`).
Then: FR baseline ×3 (KRT's "9 failed" is optimistic — FR is ground truth); characterize EPAD?
half-bridge gate-escape auto-fire? which layer is the GND plane (In1-free for wide-vip?);
companion congestion (rank-wrap?). Apply transferable levers **per-lever-gated + FR-attributed**.

## Key lessons carried in
- A via/placement lever **does not blindly transfer between boards** — gate per-lever, FR-attribute
  each (thermal field: free on lmr33630, +2 on tps59124).
- The FR unrouted metric is **short/DRC-blind**; the best-of fanout will fake a low count with
  non-manufacturable microvias. Manufacturable = FANOUT=0 baseline + DRC-clean.
- Pushing to `pcb-pipeline-dev` / the CI branch wakes this box's self-hosted runner; FR counts
  taken during CI are confounded. Run FR in the inter-CI quiet gap.
