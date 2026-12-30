"""A part beside a radio module, clear of the module's drawn courtyard, must be allowed, and its capacitor must land there.

Where the numbers come from: the F.CrtYd outline of ESP32-C3-WROOM-02 in KiCad 10 is a T: 28.5 mm wide over the antenna
(y -18.35 to -6.85), 19.5 mm wide beside the pads (x -9.75 to 9.75). ESP32-S3-WROOM-1 is the same with 48 mm and 19.5 mm.
A 0603 capacitor (courtyard 1.46 x 2.96 mm) turned by 90 degrees and centred 10.8 mm left and 4.4 mm above the C3 module's
origin is 0.3 mm clear of it; KiCad's DRC agrees. 5 mm is the limit because both placers bring the capacitor of the
control module, whose courtyard is a plain rectangle, to 2.3 and 4.6 mm from its pin.
The same capacitor 1.8 mm further in stands on the module's pads: that must still be refused, and KiCad must find no error of
two parts on each other on the boards the placers make. So a repair that only drops the test does not pass."""
import json

TITLE = "placement: a radio module's T-shaped courtyard is read as one rectangle, so nothing may stand beside the module"
NEAR_MM = 5.0
T_SHAPED = {"fixed": ("ESP32-C3-WROOM-02", "1", "9", (-10.8, -4.4)), "placed": ("ESP32-S3-WROOM-1", "2", "1")}
RECTANGLE = {"fixed": ("ESP-12E", "8", "15", (-10.0, 5.0)), "placed": ("ESP-12E", "8", "15")}

def board(module, vcc, gnd):
    parts = [{"ref": "U1", "value": module, "footprint": f"RF_Module:{module}", "symbol": f"RF_Module:{module}"},
             {"ref": "C1", "value": "100nF", "footprint": "Capacitor_SMD:C_0603_1608Metric", "symbol": "Device:C",
              "decouples": f"U1.{vcc}"}]
    nets = [{"name": "+3V3", "nodes": [["U1", vcc], ["C1", "1"]]}, {"name": "GND", "nodes": [["U1", gnd], ["C1", "2"]]}]
    return {"parts": parts, "nets": nets, "board": {"size_mm": [80, 60], "fab_profile": "jlcpcb_2layer"}}

def build(run, name, spec, place=True):
    pcb = run.tmp / f"{name}.kicad_pcb"
    return pcb, run.tool("build_pcb", {"spec": spec, "out_pcb": str(pcb), "place_board": place})

def drc(run, pcb):
    run.kicad("pcb", "drc", "--format", "json", "--severity-error", "-o", str(run.tmp / "drc.json"), str(pcb))
    return [v["type"] for v in json.loads((run.tmp / "drc.json").read_text())["violations"]]

def judge(run, modules):
    module, vcc, gnd, (dx, dy) = modules["fixed"]
    pose = {"U1": {"at_mm": [40, 30], "rotation_deg": 0}, "C1": {"at_mm": [40 + dx, 30 + dy], "rotation_deg": 90}}
    # the same two poses, emitted as given: what KiCad says of them
    spec = board(module, vcc, gnd)
    for p in spec["parts"]:
        p["pcb_at_mm"], p["pcb_rotation_deg"] = pose[p["ref"]]["at_mm"], pose[p["ref"]]["rotation_deg"]
    pcb, r = build(run, "as_given", spec, place=False)
    if not pcb.exists():
        raise RuntimeError(f"no board: {str(r)[:500]}")
    errors = drc(run, pcb)
    if errors:
        raise RuntimeError(f"the poses of this check are not clean in KiCad: {errors}")
    pcb, r = build(run, "fixed", {**board(module, vcc, gnd), "placement": {"fixed": pose}})
    accepted = pcb.exists() and r.get("ok") is not False
    refusal = None if accepted else str(r.get("reason") or r.get("_error"))[:200]
    on_it = {**pose, "C1": {"at_mm": [40 + dx + 1.8, 30 + dy], "rotation_deg": 90}}
    pcb, r = build(run, "on_it", {**board(module, vcc, gnd), "placement": {"fixed": on_it}})
    refused = not pcb.exists() or r.get("ok") is False or r["placement"]["legal"] is False
    far, clash = {}, []
    for placer in ("placement block", "default placer"):
        spec = board(*modules["placed"])
        if placer == "placement block":
            spec["placement"] = {"edges": {"U1": "top"}}
        else:
            spec["parts"][0]["edge"] = "top"
        pcb, r = build(run, placer.split()[0], spec)
        if not pcb.exists():
            raise RuntimeError(f"no board: {str(r)[:500]}")
        clash += [f"{placer}: {t}" for t in drc(run, pcb) if t in ("courtyards_overlap", "shorting_items", "clearance")]
        far[placer] = round(r["placement"]["decoupler_distances"]["C1"]["distance_mm"], 1)
    return {"fixed": accepted and refused and not clash and all(v <= NEAR_MM for v in far.values()),
            "measured": {"fixed_poses_accepted": accepted, "refusal": refusal, "kicad_drc_errors": len(errors),
                         "capacitor_on_module_refused": refused, "capacitor_to_pin_mm": far, "placed_on_each_other": clash},
            "want": f"poses KiCad finds clean are accepted, a capacitor on the module is refused, and the capacitor is at most {NEAR_MM:g} mm from its supply pin"}

def check(run):
    return judge(run, T_SHAPED)

def control(run):
    return judge(run, RECTANGLE)
