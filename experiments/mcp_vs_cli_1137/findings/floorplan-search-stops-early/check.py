"""The constraint floorplan (a spec with a `placement` block) on a 48-part board with room to spare."""
TITLE = "floorplan placer: on a 48-part board one search from one start ends far from the best its own cost knows"
# hpwl_mm of the board the CLI-only agent drew for this circuit, 2026-12-29, measured by geom.py.
# On commit 5d52647f the floorplan gives 1307.0 (variant 0) and 1134.8 (variant 1).
HAND, LIMIT = 789.8, 1.25
# where that agent put the terminals, relays, optocouplers and the driver: x, y from the board's corner, rotation
POSES = {"J1": (5.5, 12.0, 270), "J2": (5.5, 60.0, 270), "J3": (94.6, 20.48, 90), "J4": (94.6, 36.88, 90), "J5": (94.6, 53.28, 90),
         "J6": (94.6, 69.68, 90), "K1": (68, 13.75, 0), "K2": (68, 31.25, 0), "K3": (68, 48.75, 0), "K4": (68, 66.25, 0),
         "U1": (26, 9.73, 0), "U2": (26, 21.73, 0), "U3": (26, 33.73, 0), "U4": (26, 45.73, 0), "U5": (47, 29, 0)}

def judge(run, blocks):
    rows = []
    for i, block in enumerate(blocks):
        d = run.tmp / f"v{i}"
        spec = {**run.spec("b8_relay"), "placement": block}
        r = run.tool("build_project", {"spec": spec, "out_dir": str(d), "project_name": "b8_relay", "place_board": True, "schematic": False})
        if not list(d.glob("*.kicad_pcb")):
            return {"fixed": False, "measured": {"error": str(r.get("_error") or r.get("reason"))[:300]}, "want": "a board"}
        m = run.measure(d, "b8_relay")
        rows.append({"hpwl_mm": m["geom"]["hpwl_mm"], "ratio": round(m["geom"]["hpwl_mm"] / HAND, 2), "drc_errors": m["drc_errors"],
                     "ok": r.get("ok") is True, "pads_off_board": m["geom"]["pads_off_board"]})
    return {"fixed": all(r["ratio"] <= LIMIT and r["ok"] and not r["drc_errors"] and not r["pads_off_board"] for r in rows), "measured": rows,
            "want": f"length <= {LIMIT} x the hand-placed board for every variant tried, every build ok, no DRC error, no pad off the board"}

def check(run):
    return judge(run, [{}, {"variant": 1}])

def control(run):
    """The same board with the 15 big parts held where the agent put them: the placer seats the other 29."""
    return judge(run, [{"fixed": {r: {"at_mm": [x, y], "rotation_deg": a} for r, (x, y, a) in POSES.items()}}])
