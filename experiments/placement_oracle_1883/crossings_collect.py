"""SR-2081 — one row per recorded board that has a routed outcome: the shipped
``check_placement`` ratsnest count, the candidate normalisers, the outcome.

usage: crossings_collect.py <out.jsonl>

No board is routed here. Sources:

* ``experiments/authoring_ab_1792/runs*/<circuit>/<arm>/`` — the committed arm
  boards of SR-1792 rounds 1–5 with their ``eval_summary.json``. The placed /
  unrouted board is read when the arm kept one, else the routed board (the
  count reads pad centres only, so tracks do not change it).
* ``data/arms/*/final.place.json`` — the twelve SR-1883 agent placements, rebuilt
  through ``build_project`` exactly as ``build_board.py`` does; outcomes from
  ``data/round4_outcome.json`` (one main, one router, all twelve).
* the five ``place_board`` boards SR-1883 routed (rounds 1–4). Their boards were
  not kept, and ``place_board`` changed between rounds, so each is rebuilt by
  the package AS IT WAS at that round's main (``git archive <sha>`` into a temp
  directory, a child interpreter with that tree first on ``PYTHONPATH``) and
  then measured by today's reader. ``recorded_proto`` is the crossings figure
  the round's own RESULTS file printed, from the prototype counter in
  ``placement_report.py``; ``proto_crossings`` is that counter on the rebuilt
  board. Two of the five have a recorded figure (445, 577) and both reproduce
  exactly; a mismatch aborts the run. The other three are identified only by
  their outline (56 x 146, 65 x 66) and the round's main. Needs full history.

Every board goes through ``read_placed_board`` — the reader that handles both
net dialects (SR-1885).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

from kicad_mcp.authoring.pcb.placement_board import BoardUnreadable, read_placed_board
from kicad_mcp.authoring.pcb.placement_check import _mst_edges, _ratsnest

HERE = Path(__file__).resolve().parent
AB = HERE.parent / "authoring_ab_1792"


def measure(pcb: Path) -> dict:
    board = read_placed_board(pcb)
    rn = _ratsnest(board)
    excluded = set(rn["excluded_nets"])
    nets: dict[str, set] = {}
    for pad in board.pads:
        if pad.net and pad.net not in excluded and pad.layers:
            nets.setdefault(pad.net, set()).add((round(pad.at[0], 4), round(pad.at[1], 4)))
    edges = sum(len(_mst_edges(list(p))) for p in nets.values())
    o = board.outline
    return {"parts": len(board.parts), "crossings": rn["crossings"], "length_mm": rn["length_mm"],
            "excluded_nets": sorted(excluded), "nets": sum(1 for p in nets.values() if len(p) >= 2),
            "edges": edges, "pads": sum(len(p) for p in nets.values()),
            "outline_mm2": round((o[2] - o[0]) * (o[3] - o[1]), 1) if o else None}


def ab_rows() -> list[dict]:
    rows = []
    for arm_dir in sorted(p for p in AB.glob("runs*/*/*") if p.is_dir()):
        circuit, arm, rnd = arm_dir.parent.name, arm_dir.name, arm_dir.parent.parent.name
        summ = arm_dir / "eval_summary.json"
        cands = [arm_dir / f"{circuit}_placed.kicad_pcb", arm_dir / f"{circuit}.unrouted.kicad_pcb",
                 arm_dir / f"{circuit}_unrouted.kicad_pcb", arm_dir / "pcb_unrouted.kicad_pcb",
                 arm_dir / f"{circuit}.kicad_pcb"]
        pcb = next((c for c in cands if c.exists()), None)
        if pcb is None or not summ.exists():
            continue
        s = json.loads(summ.read_text())
        row = {"source": f"1792/{rnd}", "circuit": circuit, "arm": arm, "board": pcb.name,
               "spec_refs": s.get("refs"), "unconnected": s.get("unconnected"),
               "drc_errors": s.get("drc_errors")}
        try:
            row.update(measure(pcb))
        except BoardUnreadable as exc:
            row["unreadable"] = str(exc)[:200]
        rows.append(row)
    return rows


def arm_rows() -> list[dict]:
    from kicad_mcp.authoring import build_project
    spec0 = json.loads((HERE / "data" / "rp2040_min.spec.json").read_text())
    outcome = {r["arm"]: r for r in json.loads((HERE / "data" / "round4_outcome.json").read_text())}
    rows = []
    tmp = Path(tempfile.mkdtemp(prefix="crossings_2081_"))
    for d in sorted((HERE / "data" / "arms").iterdir()):
        place = json.loads((d / "final.place.json").read_text())
        spec = json.loads(json.dumps(spec0))
        spec.setdefault("board", {})["size_mm"] = list(place["board_mm"])
        out = tmp / d.name
        out.mkdir()
        (out / "rp2040_min.constraints.json").write_text(json.dumps({
            "version": 1, "fixed": [{"ref": r, "x_mm": float(x), "y_mm": float(y),
                                     "rotation_deg": float(rot), "lock": True}
                                    for r, (x, y, rot) in place["parts"].items()]}))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            build_project(spec, out, project_name="rp2040_min", schematic=False, place_board=True,
                          place_intent=False, generate_pours=True)
        o = outcome.get(d.name) or outcome[f"rec_{d.name}"]
        row = {"source": "1883/round4", "circuit": "rp2040_min", "arm": d.name,
               "board": "rebuilt from final.place.json", "spec_refs": len(spec0["parts"]),
               "unconnected": o["unconnected"], "drc_errors": sum(o["drc"].values()),
               "recorded_crossings": (o.get("check") or {}).get("crossings")}
        row.update(measure(out / "rp2040_min.kicad_pcb"))
        rows.append(row)
    return rows


# (main sha, outline, arm label, unconnected, DRC errors, crossings the round printed)
TOOL_BOARDS = (
    ("67e88527", "fixed", "tool r1, 64x36 (pads off the board)", 36, 12, 445),      # RESULTS.md §1
    ("0d046cca", "free", "tool r2, own outline 56x146", 18, 14, None),             # RESULTS_RERUN_1898.md
    ("bb3f4ed8", "fixed", "tool r3, 64x36", 26, 5, 577),                           # RESULTS_ROUND3_1915.md
    ("bb3f4ed8", "free", "tool r3, own outline 65x66", 2, 0, None),
    ("ba93b657", "fixed", "tool r4, 64x36 (pin-order, SR-1917)", 10, 0, None),       # RESULTS_ROUND4_1892.md
)
_BUILD = """
import json, sys, warnings
from pathlib import Path
from kicad_mcp.authoring import build_project
spec = json.loads(Path(sys.argv[1]).read_text())
if sys.argv[3] == "fixed":
    spec.setdefault("board", {})["size_mm"] = [64, 36]
with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    build_project(spec, Path(sys.argv[2]), project_name="rp2040_min", schematic=False,
                  place_board=True, place_intent=False, generate_pours=True)
"""


def tool_rows() -> list[dict]:
    sys.path.insert(0, str(HERE))
    from placement_report import analyse, load
    repo = HERE.parents[1]
    tmp = Path(tempfile.mkdtemp(prefix="crossings_2081_tool_"))
    rows = []
    for sha, mode, label, unc, drc, recorded in TOOL_BOARDS:
        tree = tmp / sha
        if not tree.exists():
            tree.mkdir()
            tar = subprocess.run(["git", "-C", str(repo), "archive", sha, "kicad_mcp/kicad_mcp"],
                                 capture_output=True, check=True).stdout
            subprocess.run(["tar", "-x", "-C", str(tree)], input=tar, check=True)
        out = tmp / f"{sha}_{mode}"
        out.mkdir()
        subprocess.run([sys.executable, "-c", _BUILD, str(HERE / "data" / "rp2040_min.spec.json"),
                        str(out), mode], check=True, capture_output=True,
                       cwd=str(tmp),      # ``-c`` puts the cwd first on sys.path
                       env={**os.environ, "PYTHONPATH": str(tree / "kicad_mcp")})
        pcb = out / "rp2040_min.kicad_pcb"
        row = {"source": "1883/place_board", "circuit": "rp2040_min", "arm": label,
               "board": f"rebuilt by place_board at {sha}", "spec_refs": 40,
               "unconnected": unc, "drc_errors": drc, "recorded_proto": recorded,
               "proto_crossings": analyse(load(pcb)[0])[1]}
        if recorded is not None and row["proto_crossings"] != recorded:
            raise SystemExit(f"{label}: rebuilt board reads {row['proto_crossings']} crossings, "
                             f"the round recorded {recorded} — not the board that was routed")
        row.update(measure(pcb))
        rows.append(row)
    return rows


if __name__ == "__main__":
    rows = ab_rows() + arm_rows() + tool_rows()
    Path(sys.argv[1]).write_text("".join(json.dumps(r) + "\n" for r in rows))
    for r in rows:
        print(json.dumps(r))
