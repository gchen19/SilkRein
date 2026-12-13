# KRT next-improvement kickoffs (2026-06-15)

Each file here is a **self-contained, ralph-loop-ready** work item: a single
measurable goal, the exact validation commands, a machine-checkable DONE
condition, and an explicit STOP/escalate condition so an autonomous loop
terminates honestly. They follow on from PR SR-63 (backlog #1–#4 merged to `main`;
kit single-ended 121→184) — see `design/krt_improvements_session_2026-06-15.md`.

## Shared setup (every loop does this once, then resumes)
All work is in the KRT submodule `references/KiCadRoutingTools` (branch
`silkroute`). Per-checkout runtime is not version-controlled:
```bash
cd references/KiCadRoutingTools
git checkout silkroute
python3 -m venv .venv && .venv/bin/pip install -q numpy scipy shapely pytest
python build_router.py --from-source        # default download = wrong upstream fork
export PATH="$PWD/.venv/bin:$PWD:$PATH"      # test drivers shell out to python3
```
Validate by the **full loop** on the corpus, never the targeted metric alone:
`check_drc.py` + `check_connected.py` + `check_orphan_stubs.py`. Unit gate:
`.venv/bin/python -m pytest tests/ -q` (currently 25/25). Commit KRT on
`silkroute`, push, then bump the SilkRoute pointer (see
`design/krt_submodule_codev_2026-06-13.md`).

## The invariant every item shares (NEVER break)
- A new/changed pass must keep **DRC clean** (no new violation of any category),
  **connectivity unchanged-or-better**, **orphans not increased**, and be
  **byte-identical on inputs it shouldn't touch** (clean board / flag off).
- Gate edits exactly like F2 / `repair_self_loops.py`: reachability preserved +
  targeted defect strictly down + board-DRC no-regress.
- Date-stamp any render/scoreboard artifact (`YYYY-MM-DD`).

## Items, in recommended order
| # | File | Goal | Loop-fit |
|---|------|------|----------|
| A1 | `01_dogbone_placement.md` | recover the 45 skipped dogbones → kit 184→~200+ | ★★★ tight metric, ~11s loop |
| B1 | `02_extract_nets_parser.md` | name-only net refs (lvds → 0 nets) parse correctly | ★★★ machine-checkable |
| V  | `05_generalize_validate_dogbone.md` | dogbone generalizes; no corpus regression | ★★★ pass/fail |
| CI | `06_local_ci_gate.md` | local gate runs the suite + corpus loop | ★★★ deterministic |
| #5 | `03_escape_scoped_rules.md` | per-region 0.15 rules fit more escapes | ★★ research, bounded |
| C  | `04_inner_layer_congestion.md` | the 4 placed-but-failed nets | ★★ bounded slice |
| T3 | `07_standing_backlog.md` | doc-04B / 05B / 02-retest / prune-hook / 04A | ★/★★ per sub-item |

Recommended: **A1 → B1 → V → CI** are the high-confidence, fast-loop wins. Do
**#5 / C / T3** after, each with the hard iteration budget in its file.

## Grounding finding driving A1/#5/C
Of the 23 kit nets still failing after the dogbone fanout, **19 are nets whose
dogbone was SKIPPED for via-collision** (45 pads skipped total), only ~4 are
dogbone-placed-but-inner-routing-failed. So *fit more dogbones* (A1, then #5) is
the dominant lever; inner-layer congestion (C) is the smaller residual.
