"""The default board placer against the board an agent drew by hand for the same circuit."""
import statistics

TITLE = "placer: the default placer's connections are about twice as long as a hand-placed board's"
# hpwl_mm (half perimeter of every net's pads, ground left out) of the boards the CLI-only agents drew, 2026-12-29,
# measured by geom.py; specs/<brief>.json is the same circuit.
# On commit 5d52647f the default placer gives 184.0 / 298.0 / 309.2 and the floorplan 82.0 / 177.6 / 144.0.
HAND = {"b2_sensor": 126.1, "b3_photodiode": 138.7, "b4_lipo": 133.1}
LIMIT = 1.4  # times the hand-placed board, median of the three

def judge(run, block=None):
    rows = {}
    for b, hand in HAND.items():
        spec = run.spec(b)
        if block is not None:
            spec["placement"] = block
        d = run.tmp / b
        r = run.tool("build_project", {"spec": spec, "out_dir": str(d), "project_name": b, "place_board": True, "schematic": False})
        m = run.measure(d, b)
        rows[b] = {"hpwl_mm": m["geom"]["hpwl_mm"], "ratio": round(m["geom"]["hpwl_mm"] / hand, 2), "drc_errors": m["drc_errors"],
                   "ok": r.get("ok") is True, "pads_off_board": m["geom"]["pads_off_board"]}
    med = statistics.median(r["ratio"] for r in rows.values())
    return {"fixed": med <= LIMIT and all(r["ok"] and not r["drc_errors"] and not r["pads_off_board"] for r in rows.values()), "measured": {"median_ratio": med, **rows},
            "want": f"median length <= {LIMIT} x the hand-placed board, every build ok, no DRC error, no pad off the board"}

def check(run):
    return judge(run)

def control(run):
    """The same circuits with an empty `placement` block, which selects the constraint floorplan."""
    return judge(run, {})
