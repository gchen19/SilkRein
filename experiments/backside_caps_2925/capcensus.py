"""Per back-side cap: is each pad joined on B.Cu (track chain / via in pad) to a same-net via,
and for the supply pad, is that via within one pitch of the decoupled ball."""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bga_baseline_2549"))
from bench import read_board  # noqa

def _in_pad(p, x, y, grow=0.0, rot=0.0):
    w, h = p["w"], p["h"]
    if round(rot) % 180 == 90:
        w, h = h, w
    return abs(x - p["x"]) <= w / 2 + grow and abs(y - p["y"]) <= h / 2 + grow

def census(pcb, placed: dict, pitch: float, ic="U1"):
    b = read_board(Path(pcb))
    import kicad_mcp.sexpr as sx
    root = sx.load(Path(pcb))
    rot_of = {}
    for fp in [c for c in root if isinstance(c, list) and c and str(c[0]) == "footprint"]:
        at = next(c for c in fp if isinstance(c, list) and str(c[0]) == "at")
        ref = next(str(c[2]) for c in fp if isinstance(c, list) and str(c[0]) == "property" and str(c[1]) == "Reference")
        rot_of[ref] = float(at[3]) if len(at) > 3 else 0.0
    balls = {p["pad"]: p for p in b["pads"] if p["ref"] == ic}
    bsegs = [s for s in b["segs"] if s["layer"] == "B.Cu"]
    rows = {}
    for ref, info in sorted(placed.items()):
        pads = [p for p in b["pads"] if p["ref"] == ref]
        rot = rot_of.get(ref, 0.0) - rot_of.get(ic, 0.0)
        out = {}
        sup_pad = (info.get("vias") or {}).get("supply", {}).get("pad", "").split(".")[-1]
        for p in pads:
            role = "supply" if p["pad"] == sup_pad else "ground"
            # flood on B.Cu from the pad, same net
            pts = [(p["x"], p["y"])]
            seen = set()
            front = [s for s in bsegs if s["net"] == p["net"] and (
                _in_pad(p, s["x1"], s["y1"], s["w"] / 2, rot_of[ref]) or _in_pad(p, s["x2"], s["y2"], s["w"] / 2, rot_of[ref]))]
            comp = []
            while front:
                s = front.pop()
                if id(s) in seen:
                    continue
                seen.add(id(s)); comp.append(s)
                for t in bsegs:
                    if id(t) in seen or t["net"] != p["net"]:
                        continue
                    if any(math.hypot(a[0]-c[0], a[1]-c[1]) < 1e-3 for a in ((s["x1"], s["y1"]), (s["x2"], s["y2"])) for c in ((t["x1"], t["y1"]), (t["x2"], t["y2"]))):
                        front.append(t)
            ends = [(s["x1"], s["y1"]) for s in comp] + [(s["x2"], s["y2"]) for s in comp]
            vias = [v for v in b["vias"] if v["net"] == p["net"] and (
                _in_pad(p, v["x"], v["y"], v["size"] / 2, rot_of[ref]) or any(math.hypot(v["x"]-e[0], v["y"]-e[1]) <= v["size"] / 2 for e in ends))]
            ball = balls.get(info["ball"])
            row = {"pad": p["pad"], "net": p["net"], "vias": len(vias), "bcu_track_mm": round(sum(math.hypot(s["x2"]-s["x1"], s["y2"]-s["y1"]) for s in comp), 3)}
            if vias:
                if role == "supply" and ball:
                    d = min(math.hypot(v["x"]-ball["x"], v["y"]-ball["y"]) for v in vias)
                    row["via_to_ball_mm"] = round(d, 3); row["within_pitch"] = d <= pitch + 1e-3
                d = min(math.hypot(v["x"]-p["x"], v["y"]-p["y"]) for v in vias)
                row["via_to_pad_mm"] = round(d, 3)
            out[role] = row
        rows[ref] = out
    n = len(rows)
    sup_ok = sum(bool(r.get("supply", {}).get("within_pitch")) for r in rows.values())
    sup_via = sum(bool(r.get("supply", {}).get("vias")) for r in rows.values())
    gnd_via = sum(bool(r.get("ground", {}).get("vias")) for r in rows.values())
    return {"caps": n, "supply_via_within_pitch_of_ball": sup_ok, "supply_has_via": sup_via,
            "ground_has_via": gnd_via, "rows": rows}

if __name__ == "__main__":
    pcb, res, pitch = sys.argv[1], sys.argv[2], float(sys.argv[3])
    placed = json.loads(Path(res).read_text())["placement"]["decouplers_under"]["placed_refs"]
    c = census(pcb, placed, pitch)
    print(json.dumps({k: v for k, v in c.items() if k != "rows"}))
    if len(sys.argv) > 4:
        print(json.dumps(c["rows"], indent=0))
