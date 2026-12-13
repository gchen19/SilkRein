#!/usr/bin/env python3
"""Baseline the GENERIC placer on the synthesized filter corpus (SR-94).

The SR-94 scoping deliverable: run every checked-in filter fixture
(``tests/datasets/filter_corpus/``, from ``authoring.filter_fixtures``)
through the plain ``build_project(place_board=True)`` path — no recipes, no
filter lever — across ≥3 ``PYTHONHASHSEED`` values, compute the FM1-FM4
placement metrics (``authoring.filter_metrics``; the definitions there are
the contract), and print the per-fixture × per-seed table that future lever
sessions ratchet against. Measurement/report tool in the mold of
``validate_placer_vs_golds.py`` — not a gate.

Hash-seed handling: CPython's hash randomization can reorder placer-internal
dict/set iteration, so each (fixture, seed) build runs in a **fresh child
interpreter** with ``PYTHONHASHSEED=<seed>`` (this script re-invokes itself
with ``--single``). Metrics are pure geometry, so any variance across seeds
is the placer's, not the harness's.

Usage
-----
Full baseline (all fixtures × seeds 0,1,2), table to stdout::

    .venv/bin/python scripts/filter_placement_baseline.py [--seeds 0,1,2]
        [--out results.json] [--keep-boards DIR]

One fixture in-process (used as the seeded child; JSON to stdout)::

    PYTHONHASHSEED=1 .venv/bin/python scripts/filter_placement_baseline.py \
        --single lc_lp_1meg [--board-dir DIR]

Regenerate the checked-in fixture corpus from ``FILTER_CORPUS``::

    .venv/bin/python scripts/filter_placement_baseline.py --regen-fixtures

Render one schematic + one board per topology class (CLAUDE.md eyeball step;
outputs under ``kicad_mcp/renders/<cat>/<date>/filter-baseline/``)::

    .venv/bin/python scripts/filter_placement_baseline.py --render
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG_ROOT = HERE.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from kicad_mcp.authoring import filter_fixtures as ff  # noqa: E402
from kicad_mcp.authoring.filter_metrics import filter_metrics  # noqa: E402
from kicad_mcp.scratch_dir import out_dir_or_scratch  # noqa: E402

DEFAULT_SEEDS = (0, 1, 2)


def _single(name: str, board_dir: "Path | None") -> dict:
    """Build one fixture through the generic placer + measure. In-process."""
    fixture = ff.load_fixture(name)
    # --board-dir (i.e. --keep-boards) is the caller's; ours is scratch (SR-885).
    out = out_dir_or_scratch(board_dir, prefix=f"filter_baseline_{name}_")
    built = ff.build_fixture_board(fixture, out)
    metrics = filter_metrics(built["files"]["pcb"], fixture["circuit_spec"])
    metrics.update(name=name, sch=built["files"]["sch"],
                   hashseed=os.environ.get("PYTHONHASHSEED", "unset"))
    return metrics


def _run_seeded(name: str, seed: int, keep_boards: "Path | None") -> dict:
    """Spawn a fresh interpreter with PYTHONHASHSEED=<seed> for one fixture."""
    env = dict(os.environ, PYTHONHASHSEED=str(seed))
    cmd = [sys.executable, str(Path(__file__).resolve()), "--single", name]
    if keep_boards:
        board_dir = Path(keep_boards) / f"{name}_seed{seed}"
        cmd += ["--board-dir", str(board_dir)]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise RuntimeError(
            f"{name} seed={seed} failed:\n{proc.stdout}\n{proc.stderr}")
    return json.loads(proc.stdout.splitlines()[-1])


def _fmt(v, width=8, nd=2):
    if v is None:
        return " " * (width - 1) + "-"
    return f"{v:{width}.{nd}f}"


def _table(rows: list[dict]) -> str:
    lines = [
        "fixture       seed  FM1 loop mean/max (mm)  FM2 mono   "
        "FM3 io_min/gnd_sep (mm)  shared  FM4 sum (mm)",
        "-" * 108,
    ]
    for r in rows:
        loop = r["reactive_loop"]
        mono = r["monotonicity"]
        iso = r["io_isolation"]
        summ = r["summing_node"]
        lines.append(
            f"{r['name']:<13s} {r['hashseed']:>4s}  "
            f"{_fmt(loop['mean_mm'])} /{_fmt(loop['max_mm'])}   "
            f"{_fmt(mono['score'], 8, 3)}  "
            f"{_fmt(iso['io_min_mm'])} /{_fmt(iso['io_gnd_separation_mm'])}   "
            f"{str(iso['shared_return']):>6s}  {_fmt(summ['total_mm'])}"
        )
    return "\n".join(lines)


def _render(seeds_boards_dir: Path) -> None:
    """Render one schematic + one board per topology class (seed-0 build)."""
    from kicad_mcp.render_dir import category_render_dir
    from kicad_mcp.rendering import render_pcb, render_schematic

    per_class = {}
    for name, cls in ff.TOPOLOGY_CLASSES.items():
        per_class.setdefault(cls, name)  # first fixture of each class
    sch_dir = category_render_dir("schematic", "filter-baseline")
    pcb_dir = category_render_dir("pcb", "filter-baseline")
    for cls, name in sorted(per_class.items()):
        bdir = seeds_boards_dir / f"{name}_seed0"
        sch = bdir / f"{name}.kicad_sch"
        pcb = bdir / f"{name}.kicad_pcb"
        if not sch.exists():
            print(f"render: {name} board dir missing ({bdir}) — run the "
                  "baseline with --keep-boards first", file=sys.stderr)
            continue
        rs = render_schematic(sch, sch_dir / f"{name}.png", dpi=200)
        rp = render_pcb(pcb, pcb_dir / f"{name}.png", dpi=400, crop=True)
        print(f"rendered {cls}: sch={rs.get('png_path')} pcb={rp.get('png_path')}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--single", metavar="NAME",
                    help="build+measure one fixture in-process, JSON to stdout")
    ap.add_argument("--board-dir", type=Path, default=None,
                    help="with --single: build the board here (kept)")
    ap.add_argument("--seeds", default=",".join(map(str, DEFAULT_SEEDS)),
                    help="comma-separated PYTHONHASHSEED values (default 0,1,2)")
    ap.add_argument("--fixtures", default=None,
                    help="comma-separated fixture names (default: whole corpus)")
    ap.add_argument("--out", type=Path, default=None,
                    help="write full per-fixture×seed metrics JSON here")
    ap.add_argument("--keep-boards", type=Path, default=None,
                    help="keep built boards under DIR/<name>_seed<S>/")
    ap.add_argument("--regen-fixtures", action="store_true",
                    help="regenerate tests/datasets/filter_corpus/*.json")
    ap.add_argument("--render", type=Path, nargs="?", const=None, default=False,
                    metavar="BOARDS_DIR",
                    help="render one sch+pcb per topology class from a "
                         "--keep-boards dir (default: build seed-0 boards fresh)")
    args = ap.parse_args()

    if args.regen_fixtures:
        for p in ff.write_corpus():
            print(f"wrote {p}")
        return

    if args.single:
        print(json.dumps(_single(args.single, args.board_dir)))
        return

    if args.render is not False:
        # --render DIR reads the caller's boards; bare --render builds its own,
        # which is scratch once the PNGs are written (SR-885).
        boards = out_dir_or_scratch(
            args.render, prefix="filter_baseline_render_")
        if args.render is None:
            for name in ff.FILTER_CORPUS:
                _run_seeded(name, 0, boards)
        _render(Path(boards))
        return

    seeds = [int(s) for s in str(args.seeds).split(",") if s != ""]
    names = (args.fixtures.split(",") if args.fixtures
             else list(ff.FILTER_CORPUS))
    rows = []
    for name in names:
        for seed in seeds:
            rows.append(_run_seeded(name, seed, args.keep_boards))
            print(f"  measured {name} seed={seed}", file=sys.stderr)
    print(_table(rows))
    if args.out:
        args.out.write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n")
        print(f"\nfull metrics JSON: {args.out}")


if __name__ == "__main__":
    main()
