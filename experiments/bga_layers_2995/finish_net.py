#!/usr/bin/env python3
"""SR-2995 — finish a routed bench board net by net with KRT, then grade it.

Starts from ``<work>/<fixture>/<src_arm>/routed.kicad_pcb`` and writes a new arm
directory ``<work>/<fixture>/<new_arm>/`` that ``bench.py`` and
``../bga_layers_2955/field_layers.py`` can read. Each step routes one net (or a
``+``-joined group) with KRT and every other piece of copper locked; the board's
plane layers are forbidden (``route_pcb`` adds the ``--layer-costs -1`` flags).
A step ``-NET`` first deletes that net's tracks and vias (rip-up). A step
``NET@x:y;x:y`` passes a KRT guide corridor (which KRT did not follow on this
board). ``BLOCK@x:y;x:y`` lays a locked no-net B.Cu obstacle and ``UNBLOCK``
deletes it by uuid; KRT rewrites the uuids, so ``UNBLOCK`` does not survive a
KRT step (tried once, recorded in the bench record). The last board is graded
the bench way: refill, then KiCad DRC against the pre-route board's rules, and
a row is appended to ``<work>/rows.jsonl``.

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/bga_layers_2995/finish_net.py \
        <work> bga100_stm32f103 krt_a krt_a_ord4 '-PA4,-PA1,PA5+PA6+PA2+PA1,PA4' ['{"escalation": "off"}']

``$PRE`` names the pre-route board whose rules grade the result (default: the
bench build).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bga_baseline_2549"))

import bench  # noqa: E402

from kicad_mcp.autorouter.residual_route import remove_guide_corridors  # noqa: E402
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend  # noqa: E402
from kicad_mcp.tools.routing import delete_tracks  # noqa: E402

BLK = "b10cb10c-0000-4000-8000-"


def _stage_rules(pre: Path, pcb: Path) -> None:
    for ext in (".kicad_pro", ".kicad_dru", ".kicad_prl"):
        if pre.with_suffix(ext).exists():
            shutil.copy2(pre.with_suffix(ext), pcb.with_suffix(ext))


def _obstacle(cur: Path, out: Path, step: str, i: int) -> None:
    txt = cur.read_text()
    if step == "UNBLOCK":
        txt = "\n".join(ln for ln in txt.split("\n") if BLK not in ln)
    else:
        pts = [tuple(map(float, q.split(":"))) for q in step[6:].split(";")]
        seg = "".join(
            f'\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.2) '
            f'(locked yes) (layer "B.Cu") (net 0) (uuid "{BLK}{i:04d}{k:08d}"))\n'
            for k, (a, b) in enumerate(zip(pts, pts[1:])))
        last = txt.rstrip().rfind(")")
        txt = txt[:last] + seg + txt[last:]
    out.write_text(txt)


def _route(be, cur: Path, out: Path, step: str, opts: dict) -> dict:
    o = dict(opts)
    if "@" in step:
        step, pts = step.split("@")
        o["guide_corridor"] = [tuple(map(float, p.split(":"))) for p in pts.split(";")]
    grp = step.split("+")
    t = time.time()
    r = be.route_pcb(cur, out, nets=grp, locked_nets=grp, options=o, timeout_s=600)
    if o.get("guide_corridor") and out.exists():
        remove_guide_corridors(out)
    keep = ("sub_rule_rescued", "min_clearance_used", "timed_out", "partial", "plane_layers")
    return {"net": step, "ok": r.ok, "reason": r.reason, "secs": round(time.time() - t, 1),
            "stats": {k: v for k, v in (r.stats or {}).items() if k in keep}}


def main(argv: list[str]) -> int:
    work, fx, src_arm, new_arm = Path(argv[0]), argv[1], argv[2], argv[3]
    steps = argv[4].split(",")
    opts = json.loads(argv[5]) if len(argv) > 5 else {}
    rip = [n[1:] for n in steps if n.startswith("-")]
    steps = [n for n in steps if not n.startswith("-")]
    pre = Path(os.environ["PRE"]) if os.environ.get("PRE") else bench._pre(work, fx)
    adir = work / fx / new_arm
    if adir.exists():
        shutil.rmtree(adir)
    adir.mkdir(parents=True)
    cur = adir / "start.kicad_pcb"
    bench._copy_board(work / fx / src_arm / "routed.kicad_pcb", cur, pre)
    if rip:
        ripped = adir / "ripped.kicad_pcb"
        dr = delete_tracks(str(cur), str(ripped), nets=rip, verify=False)
        print("ripped", rip, dr.get("removed"))
        bench._copy_board(ripped, cur, pre)
    be = KiCadRoutingToolsBackend()
    log = []
    for i, step in enumerate(steps):
        out = adir / f"step{i}.kicad_pcb"
        if step.startswith("BLOCK@") or step == "UNBLOCK":
            _obstacle(cur, out, step, i)
            row = {"net": step, "ok": True, "reason": "obstacle edit", "secs": 0, "stats": {}}
        else:
            row = _route(be, cur, out, step, opts)
        if row["ok"] and out.exists():
            _stage_rules(pre, out)
            cur = out
        log.append(row)
        print(json.dumps(row, default=str))
    bench._copy_board(cur, adir / "routed.kicad_pcb", pre)
    g = bench.grade_and_census(adir / "routed.kicad_pcb", pre, adir, fx)
    row = {"fixture": fx, "arm": new_arm, "from": src_arm, "nets": steps, "ripped": rip,
           "options": opts, "steps": log,
           **{k: g[k] for k in ("unconnected", "drc_errors", "drc_errors_by_type", "vias",
                                "track_mm", "track_mm_by_layer")}}
    with (work / "rows.jsonl").open("a") as fh:
        fh.write(json.dumps(row, default=str) + "\n")
    print(json.dumps(row, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
