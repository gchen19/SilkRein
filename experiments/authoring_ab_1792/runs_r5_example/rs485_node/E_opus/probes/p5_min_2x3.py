"""Probe P5: smallest spec that reproduces the default-build refusal seen on rs485_node's ISP header (J2, 2x3):
a +5V wire run down through the stubs of the pins below it on the same side."""
import json, os, traceback
from kicad_mcp.tools import authoring
HDR = "Connector_PinHeader_2.54mm:PinHeader_{}_P2.54mm_Vertical"
def spec(extra_parts=(), extra_nets=()):
    parts = [{"ref": "J2", "value": "ISP", "symbol": "Connector_Generic:Conn_02x03_Odd_Even", "footprint": HDR.format("2x03"), "role": "connector"},
             {"ref": "J9", "value": "HOST", "symbol": "Connector_Generic:Conn_01x06", "footprint": HDR.format("1x06"), "role": "connector"}] + list(extra_parts)
    nets = {"MISO": [["J2", "1"], ["J9", "1"]], "+5V": [["J2", "2"], ["J9", "2"]], "SCK": [["J2", "3"], ["J9", "3"]],
            "MOSI": [["J2", "4"], ["J9", "4"]], "RESET": [["J2", "5"], ["J9", "5"]], "GND": [["J2", "6"], ["J9", "6"]]}
    for n, nodes in extra_nets: nets.setdefault(n, []).extend(nodes)
    return {"board": {"layers": 2, "fab_profile": "jlcpcb_2layer"}, "parts": parts, "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}
C = "Capacitor_SMD:C_0603_1608Metric"
variants = {"a_two_headers": spec(),
            "b_plus_decap": spec([{"ref": "C1", "value": "100nF", "symbol": "Device:C", "footprint": C}], [("+5V", [["C1", "1"]]), ("GND", [["C1", "2"]])])}
for name, sp in variants.items():
    out = f"probes/p5_{name}"; os.makedirs(out, exist_ok=True); json.dump(sp, open(f"{out}/spec.json", "w"), indent=1)
    try:
        r = authoring.build_project(sp, out, "p5", preserve_edits=False)
        print(name, "ok", r["ok"], "wire_on_pin", r["lethal_wire_on_pin"], "visual_short", r["lethal_visual_short"]["total"], "lever", r["lever_selection"])
        authoring.render_schematic(f"{out}/p5.kicad_sch", f"{out}/sch.png", dpi=150)
    except Exception as e:
        print(name, "RAISED", type(e).__name__, str(e)[:300])
