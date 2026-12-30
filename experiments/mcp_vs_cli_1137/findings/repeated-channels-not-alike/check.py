"""Four equal relay channels (relay, its output terminal, LED, resistor) on one driver: 17 parts on 100 x 80 mm."""
TITLE = "floorplan placer: equal channels are each laid out in their own way"
KEEP = {"U5"} | {f"{p}{n}" for p, first in (("K", 1), ("J", 3), ("D", 10), ("R", 9)) for n in range(first, first + 4)}
CHANNELS = [(f"K{n}", f"J{n + 2}") for n in range(1, 5)]  # K1_COM, K1_NO, K1_NC run from K1 to J3, and so on
# From relay to terminal the CLI-only agent's board has (26.6, 6.73), (26.6, 5.63), (26.6, 4.53), (26.6, 3.43) mm, relays all at 0.
SPREAD = 8.0  # mm; twice and more what that board needs, because the terminals have a pitch of their own
HAND = {"K1": (68, 13.75, 0), "K2": (68, 31.25, 0), "K3": (68, 48.75, 0), "K4": (68, 66.25, 0),
        "J3": (94.6, 20.48, 90), "J4": (94.6, 36.88, 90), "J5": (94.6, 53.28, 90), "J6": (94.6, 69.68, 90)}

def judge(run, block):
    s = run.spec("b8_relay")
    s["parts"] = [p for p in s["parts"] if p["ref"] in KEEP]
    nets = [{"name": n["name"], "nodes": [x for x in n["nodes"] if x[0] in KEEP]} for n in s["nets"]]
    s["nets"] = [n for n in nets if len({r for r, _ in n["nodes"]}) > 1]
    s["placement"] = block
    d = run.tmp / "b"
    r = run.tool("build_project", {"spec": s, "out_dir": str(d), "project_name": "b8_relay", "place_board": True, "schematic": False})
    if not list(d.glob("*.kicad_pcb")):
        return {"fixed": False, "measured": {"error": str(r.get("_error") or r.get("reason"))[:300]}, "want": "a board"}
    m = run.measure(d, "b8_relay"); at = m["geom"]["poses"]
    way = {k: [round(at[j][0] - at[k][0], 1), round(at[j][1] - at[k][1], 1), (at[j][2] - at[k][2]) % 360] for k, j in CHANNELS}
    spread = [round(max(w[i] for w in way.values()) - min(w[i] for w in way.values()), 1) for i in (0, 1)]
    turns = {w[2] for w in way.values()}
    return {"fixed": max(spread) <= SPREAD and len(turns) == 1 and r.get("ok") is True and not m["drc_errors"] and not m["geom"]["pads_off_board"],
            "measured": {"spread_mm": spread, "relay_to_terminal_dx_dy_turn": way, "drc_errors": m["drc_errors"],
                         "ok": r.get("ok") is True, "pads_off_board": m["geom"]["pads_off_board"]},
            "want": f"the four terminals stand the same way to their relays, within {SPREAD} mm, one rotation"}

def check(run):
    return judge(run, {})

def control(run):
    """Relays and terminals held where the agent put them."""
    return judge(run, {"fixed": {r: {"at_mm": [x, y], "rotation_deg": a} for r, (x, y, a) in HAND.items()}})
