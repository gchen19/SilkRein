"""Place -> route -> DRC on real boards: the human placement, today's placer and the floorplan.

    python bench.py CORPUS_DIR OUT_DIR BOARD ARM [ARM ...]

Arms: human | cascade | cascade_refine | floorplan:<variant>[:<moves>] | floorplan_free:... |
loop:<variants>:<rounds>. Connectors, holes and parts without a net
stay where the human put them (a user's mechanical brief), but for floorplan_free; every other part
is placed anew on the human's outline and side. The router (KRT) and the grading are the same for every arm.
One JSON line per arm goes to OUT_DIR/rows.jsonl.
"""

from __future__ import annotations

import collections
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "kicad_mcp")]

from decap_loop import decap_rows
from silkrein.core.cli import KiCadCli
from silkrein.layout.authoring.pcb.floorplan import problem_from_board, solve
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.route.autorouter.routability_backend import KiCadRoutingToolsBackend

HELD = re.compile(r"(J|X|USB|CON|CN|H|MH|SW|P|MK|BT|FID|TP|LOGO|G|KIBUZZARD|REF)\d*$")

#: Errors of a placement no routing can mend.
ILLEGAL = (
    "shorting_items",
    "clearance",
    "courtyards_overlap",
    "hole_clearance",
    "hole_to_hole",
    "copper_edge_clearance",
    "pth_inside_courtyard",
    "npth_inside_courtyard",
)


def held_refs(problem) -> list[str]:
    """What the user's mechanics fix: connectors, buttons, holes, artwork, and a part hung over the
    board's edge (a diode that looks out)."""
    from silkrein.layout.authoring.pcb.floorplan.brief import _box_at

    x0, y0, x1, y1 = problem.rect
    out = []
    for p in problem.parts:
        ax, ay = p.at
        a, b, c, d = _box_at(p, (ax, ay), p.rot)
        off = min(a - x0, b - y0, x1 - c, y1 - d) < -0.3
        nameless = p.ref in problem.stuck
        if off or nameless or HELD.match(p.ref) or not any(q.net for q in p.pads):
            out.append(p.ref)
    return out


def raise_modules(problem, src) -> list[str]:
    """Modules that stand on their pins with parts under them, which no file says and the user knows:
    those that draw no courtyard and that the author put something under. They take the room of
    their pads alone. The default placer has no way to be told."""
    from silkrein.layout.authoring.pcb.floorplan.brief import Brief
    from silkrein.layout.authoring.pcb.floorplan.cost import State
    from silkrein.layout.authoring.pcb.floorplan.problem import draws_no_courtyard
    from silkrein.layout.authoring.pcb.floorplan.shapes import blocks

    s, board = State(problem, Brief()), read_placed_board(str(src))
    bare = {ref for ref, bp in board.parts.items() if draws_no_courtyard(bp)}
    bare |= {
        f"{bp.ref}#{n}" for n, bp in enumerate(board.namesakes, 2) if draws_no_courtyard(bp)
    }
    out = []
    for i, p in enumerate(problem.parts):
        if sum(q.through for q in p.pads) < 4 or p.ref not in bare:
            continue
        under = s.meet[i] & ~s.across[i] & (s.solids.reach(s.solids.of(i)) > 0.5)
        clear = s.solids.reach(s.tails.of(i)) <= 0
        if (under & clear).any():
            out.append(p.ref)
    for ref in out:
        part = problem.by_ref[ref]
        part.solids = blocks(
            [
                (q.x - q.w / 2 - 0.15, q.y - q.h / 2 - 0.15, q.x + q.w / 2 + 0.15, q.y + q.h / 2 + 0.15)
                for q in part.pads
            ]
        )
    return out


def ground_of(problem) -> str:
    from silkrein.layout.authoring.pcb.floorplan.problem import is_ground

    count = collections.Counter(q.net for p in problem.parts for q in p.pads if is_ground(q.net))
    return max(sorted(count), key=count.get, default="")


def brief_of(board: str) -> dict | None:
    return json.loads((HERE / "briefs.json").read_text()).get(board)


def poses_for(arm: str, src: Path, problem, held) -> tuple[dict, dict]:
    if arm == "human":
        return {}, {}
    if arm.startswith("floorplan"):
        kind, variant, *rest = arm.split(":")
        if kind == "floorplan_free":  # nothing is told but the outline: connectors find an edge
            held = {r for r in held if not any(q.net for q in problem.by_ref[r].pads)}
        brief = None
        if kind == "floorplan_brief":  # what the author knew and the netlist does not say
            brief = brief_of(src.stem)
        s = solve(
            problem, brief, hold=held, variant=int(variant), moves=int(rest[0]) if rest else None
        )
        return (
            {r: [*s.positions[r], s.rotations[r]] for r in s.positions if r not in held},
            {
                "legal": s.legal,
                "cost": s.cost,
                "over_limit": s.report["links_over_limit"],
                "placer_overlaps": len(s.report["overlaps"]),
            },
        )
    from cascade_arm import cascade_poses

    return cascade_poses(src, held, refine=arm.endswith("refine")), {}


def drc(cli_pcb: Path) -> dict:
    out = cli_pcb.with_suffix(".drc.json")
    subprocess.run(
        [
            "kicad-cli",
            "pcb",
            "drc",
            "--severity-error",
            "--format",
            "json",
            "-o",
            str(out),
            str(cli_pcb),
        ],
        check=True,
        capture_output=True,
        timeout=300,
    )
    d = json.loads(out.read_text())
    # mask windows drawn on the board, not in a footprint, belong to the author's own placement and
    # stay behind when the parts move: counted apart, in every arm
    art = [
        v
        for v in d["violations"]
        if v["type"] == "solder_mask_bridge"
        and any(re.fullmatch(r"\w+ on [FB]\.Mask", i["description"]) for i in v["items"])
    ]
    kinds = collections.Counter(
        v["type"] for v in d["violations"] if v["severity"] == "error" and v not in art
    )
    # a pad the stitching pass left off the ground pour is a via to add; an open signal is a
    # placement the router could not finish
    on_ground = sum(
        any(re.search(r"\[[^\]]*gnd[^\]]*\]", i["description"], re.IGNORECASE) for i in u["items"])
        for u in d["unconnected_items"]
    )
    names = sorted(
        {
            m
            for u in d["unconnected_items"]
            for i in u["items"]
            for m in re.findall(r"\[([^\]]+)\]", i["description"])
            if not re.search("gnd", m, re.IGNORECASE)
        }
    )
    return {
        "unconnected": len(d["unconnected_items"]),
        "ground_open": on_ground,
        "open_nets": names,
        "signal_open": len(d["unconnected_items"]) - on_ground,
        "kinds": dict(kinds),
        "mask_art": len(art),
    }


def own_baseline(src: Path, out: Path, board: str, ground: str) -> Path:
    """The human's placement, stripped and poured like every arm, not routed."""
    base = out / board / "baseline.kicad_pcb"
    if not base.exists():
        base.parent.mkdir(parents=True, exist_ok=True)
        (out / board / "none.json").write_text("{}")
        subprocess.run(
            [
                "/usr/bin/python3",
                "-I",
                str(HERE / "apply_poses.py"),
                str(src),
                str(out / board / "none.json"),
                str(base),
                ground,
            ],
            check=True,
            capture_output=True,
        )
        for ext in (".kicad_pro", ".kicad_dru"):
            if src.with_suffix(ext).exists():
                shutil.copy(src.with_suffix(ext), base.with_suffix(ext))
    return base


def run(corpus: Path, out: Path, board: str, arm: str, given: dict | None = None) -> dict:
    src = corpus / board / f"{board}.kicad_pcb"
    work = out / board / arm.replace(":", "_")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    values = json.loads(
        subprocess.run(
            ["/usr/bin/python3", "-I", str(HERE / "values.py"), str(src)],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()[-1]
    )
    problem = problem_from_board(str(src), values=values)
    held, ground = held_refs(problem), ground_of(problem)
    raised = raise_modules(problem, src)
    t = time.time()
    if arm.startswith("loop") and given is None:
        return run_loop(corpus, out, board, arm, problem, set(held))
    poses, info = (given, {}) if given is not None else poses_for(arm, src, problem, set(held))
    row = {
        "board": board,
        "arm": arm,
        "parts": len(problem.parts),
        "held": len(held),
        "raised": raised,
        "place_s": round(time.time() - t, 1),
        **info,
    }
    (work / "poses.json").write_text(json.dumps(poses))
    pre, routed = work / "pre.kicad_pcb", work / "routed.kicad_pcb"
    subprocess.run(
        [
            "/usr/bin/python3",
            "-I",
            str(HERE / "apply_poses.py"),
            str(src),
            str(work / "poses.json"),
            str(pre),
            ground,
        ],
        check=True,
        capture_output=True,
    )
    for ext in (".kicad_pro", ".kicad_dru"):
        if src.with_suffix(ext).exists():
            for q in (pre, routed):
                shutil.copy(src.with_suffix(ext), q.with_suffix(ext))
    row["placed"] = drc(pre)
    board_read = read_placed_board(str(pre))
    loops = decap_rows(board_read)
    row["decaps"], row["decap_pin_mm"], row["decap_loop_mm"] = loops
    p2 = problem_from_board(board_read)
    from silkrein.layout.authoring.pcb.floorplan import Brief
    from silkrein.layout.authoring.pcb.floorplan.cost import State

    s = State(p2, Brief())
    row["ratsnest_mm"], row["crossings"] = round(sum(s.net_len)), int((s.cross > 0).sum() // 2)
    human = drc(own_baseline(src, out, board, ground))["kinds"]
    illegal = {
        k: v - human.get(k, 0) for k, v in row["placed"]["kinds"].items() if v > human.get(k, 0)
    }
    row["illegal"] = {k: illegal[k] for k in ILLEGAL if k in illegal}
    if row["illegal"]:  # the rule of placement_oracle_1883: it is not routed
        return _log(out, row)
    t = time.time()
    res = KiCadRoutingToolsBackend().route_pcb(
        pre,
        routed,
        nets=[n for n, at in problem.nets().items() if n != ground and len(at) > 1],
        options={"grid_step": 0.05, "max_ripup": 8, "stitch_planes": True},
        timeout_s=900,
    )
    row["route_ok"], row["route_s"] = bool(res.ok), round(time.time() - t, 1)
    if not res.ok:
        row["reason"] = str(getattr(res, "reason", ""))[:200]
    if routed.exists():
        if src.with_suffix(".kicad_pro").exists():
            shutil.copy(src.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
        try:
            KiCadCli().refill_zones(routed, rules_from=pre)
        except Exception as e:
            row["refill_note"] = str(e)[:100]
        row["routed"] = drc(routed)
        text = routed.read_text()
        row["vias"] = len(re.findall(r"^\s*\(via\s", text, re.MULTILINE))
        # errors that are the board's own (the human's file before routing) are not the arm's
        over = {
            k: v - human.get(k, 0)
            for k, v in row["routed"]["kinds"].items()
            if k != "starved_thermal"
        }
        row["errors_over_human"] = {k: v for k, v in over.items() if v > 0}
        row["score"] = row["routed"]["signal_open"] + sum(row["errors_over_human"].values())
    return _log(out, row)


def run_loop(corpus, out, board, arm, problem, held) -> dict:
    """``loop:<variants>:<rounds>``: each try is routed and graded like any arm; the best is logged."""
    from silkrein.layout.authoring.pcb.floorplan.loop import Verdict, place_and_route

    _, variants, rounds = arm.split(":")
    tries: dict[str, dict] = {}

    def judge(sol, name):
        poses = {r: [*sol.positions[r], sol.rotations[r]] for r in sol.positions if r not in held}
        row = run(corpus, out / "tries", board, f"{arm} {name}".replace(" ", "_"), poses)
        tries[name] = row
        if row["illegal"]:
            return Verdict((1000, sum(row["illegal"].values()), 0, 0))
        q = row["routed"]
        return Verdict(
            (
                q["signal_open"],
                sum(row["errors_over_human"].values()),
                q["ground_open"],
                row["vias"],
            ),
            tuple(q["open_nets"]),
        )

    t = time.time()
    _, log = place_and_route(
        problem, brief_of(board), judge, variants=int(variants), rounds=int(rounds), hold=held
    )
    kept = [r["try"] for r in log if r["kept"]][-1]
    return _log(
        out,
        {**tries[kept], "arm": arm, "kept": kept, "tries": log, "loop_s": round(time.time() - t)},
    )


def _log(out: Path, row: dict) -> dict:
    with open(out / "rows.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
    return row


if __name__ == "__main__":
    for a in sys.argv[4:]:
        try:
            print(
                json.dumps(
                    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3], a)
                ),
                flush=True,
            )
        except Exception as e:
            import traceback

            traceback.print_exc()
            print(
                json.dumps(
                    {"board": sys.argv[3], "arm": a, "crash": f"{type(e).__name__}: {e}"[:300]}
                ),
                flush=True,
            )
