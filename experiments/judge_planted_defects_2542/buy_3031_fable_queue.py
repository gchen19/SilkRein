"""SR-3031 — Fable on the two-layer boards, in the pre-registered order, until the cap stops it.

usage: buy_3031_fable_queue.py <out> --key-file F

Steps 4–6 of RESULTS_REST_3031.md section 2. Each round buys as many of the next pairs (of one
board) as fit twice in what is left — both orders of a pair are bought together, so no pair is left
with one order — through buy_3031.py, which sets --max-usd from the cap. When one pair no longer
fits twice, a last pair is bought one order at a time if the second order is expected to fit (if the
first then bills above TYPICAL the second is refused and that pair has one order: Fable absent on it).
"""
import json
import math
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import buy_3031  # noqa: E402

WORST = 0.2315            # judge_api.py's worst case for one Fable ballot on a one-image pair ($3.70 / 16)
TYPICAL = 0.09            # generous actual cost of one such ballot
QUEUE = [                 # (board, variant id | CONTROL pair id) — section 2's order
    *[("afe4ch", v) for v in ("power_narrowed__all", "power_narrowed__one_net", "ortho_jogs__all_nets", "ortho_jogs__3_nets",
                              "connector_inboard__one", "decap_far_open__10mm", "extra_vias__12", "extra_vias__4",
                              "gnd_pour_removed__all", "open_net__long", "open_net__short", "decap_far__10mm",
                              "decap_far__20mm", "decap_far__5mm")],
    *[("rp2040_min", v) for v in ("power_narrowed__all", "power_narrowed__one_net", "ortho_jogs__all_nets", "ortho_jogs__3_nets",
                                  "connector_inboard__one", "decap_far_open__10mm", "xtal_far__far", "gnd_cut_usb__slot",
                                  "extra_vias__12", "extra_vias__4", "decap_far__20mm", "decap_far__5mm")],
    ("rp2040_min", "CONTROL"), ("rp2040_min", "CONTROL"),
]


def pair_ids(out: Path) -> list:
    """The queue as (board, pair id). Reads `fixture` and `control` of the key, never the sides."""
    ids, controls = [], {}
    for board, v in QUEUE:
        key = json.loads((out / "pairs" / board / "key.json").read_text())
        if v == "CONTROL":
            pool = controls.setdefault(board, sorted(p for p, k in key.items() if k["control"]))
            ids.append((board, pool.pop(0)))
        else:
            ids.append((board, next(p for p, k in key.items() if k["fixture"] == v and not k["control"])))
    return ids


def have(out: Path, board: str, pid: str, run: str) -> bool:
    f = out / "judging" / board / run / "batch1" / ("j3.json" if run == "std" else "j3_mirrored.json")
    return f.exists() and pid in json.loads(f.read_text())


def buy(out, board, run, pairs, key_file):
    return subprocess.run([sys.executable, str(HERE / "buy_3031.py"), str(out), board, run, "fable", "--pairs", *pairs,
                           "--key-file", key_file]).returncode


def main(argv):
    out, key_file = Path(argv[0]).resolve(), argv[argv.index("--key-file") + 1]
    todo = [(b, p) for b, p in pair_ids(out) if not (have(out, b, p, "std") and have(out, b, p, "mir"))]
    while todo:
        left = 9.50 - buy_3031.spent(out)
        board = todo[0][0]
        run_of = [p for b, p in todo if b == board]
        k = min(math.floor(left / 2 / WORST), len(run_of))
        if k >= 1:
            if buy(out, board, "both", run_of[:k], key_file):
                return 1
        elif left >= WORST + TYPICAL:      # one order; the other still fits at its worst case if this one bills as usual
            p = run_of[0]
            for run in ("std", "mir"):
                if not have(out, board, p, run) and buy(out, board, run, [p], key_file):
                    return 1
            k = 1
        else:
            break
        todo = [(b, p) for b, p in todo if not (have(out, b, p, "std") and have(out, b, p, "mir"))]
    print(f"spent ${buy_3031.spent(out):.4f}; not bought: {todo}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
