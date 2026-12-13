"""tps546c23 build helper — the held-out P1 extraction fixture.

Carries the agent-as-VLM read of tests/datasets/tps546c23.pdf (``PAYLOAD``, a
:class:`RecipeExtraction` dict) and a minimal, datasheet-faithful c23 circuit
(``spec()``) wired so every recipe net_role names a real net the IC touches —
so the extracted recipe binds with ZERO unresolved roles independent of
footprint detail. Mirrors the ``_register``/``_spec`` shape of the genuine-test
helpers; no custom symbol/footprint load is needed (stock catalog parts only).

Provenance + the held-out write-up:
  design/datasheet_recipe_extraction_heldout_2026-06-19.md
  kicad_mcp/_extract_tps546c23_2026-06-19.py (the standalone experiment).
"""
from __future__ import annotations

# The blind read of tps546c23.pdf — pin functions p3-4, design procedure
# p79-81, Layout Guidelines + the LABELLED Figure 52 placement diagram p87-88.
PAYLOAD = {
    "part_value_regex": "TPS546C23",
    "pin_map": {
        "PVIN": "21", "SW": "8", "PGND": "13", "VOUT": "33", "AGND": "38",
        "DRGND": "26", "BOOT": "7", "AVIN": "29", "BP3": "27", "BP6": "28",
        "FB": "36", "COMP": "37", "EN": "40", "RT": "1",
        "ADDR0": "3", "ADDR1": "2", "PMB_CLK": "5", "PMB_DATA": "4",
        "SMB_ALERT": "6", "RSP": "33", "RSN": "34", "DIFFO": "35",
        "PGD": "30", "SYNC": "39", "ISHARE": "31", "VSHARE": "32",
    },
    "companions": [
        {"net_role": "VIN", "role": "bulk", "side_hint": "N",
         "max_dist_mm": 2.5, "gnd_stitch": True},
        {"net_role": "VIN", "role": "decouple", "side_hint": "N",
         "max_dist_mm": 1.0, "gnd_stitch": True},
        {"net_role": "VOUT", "role": "output", "side_hint": "SE",
         "max_dist_mm": 1.5, "gnd_stitch": True},
        {"net_role": "VOUT", "role": "bulk", "side_hint": "SE",
         "max_dist_mm": 2.5, "gnd_stitch": True},
        {"net_role": "SW", "role": "inductor", "side_hint": "S", "max_dist_mm": 2.0},
        {"net_role": "BOOT", "role": "boot", "side_hint": "S", "max_dist_mm": 1.0},
        {"net_role": "BP6", "role": "decouple", "side_hint": "NW",
         "max_dist_mm": 1.0, "gnd_stitch": True},
        {"net_role": "BP3", "role": "decouple", "side_hint": "NW",
         "max_dist_mm": 1.0, "gnd_stitch": True},
        {"net_role": "AVIN", "role": "decouple", "side_hint": "NW",
         "max_dist_mm": 1.0, "gnd_stitch": True},
        {"net_role": "FB", "role": "resistor", "side_hint": "W", "max_dist_mm": 2.0},
        {"net_role": "COMP", "role": "resistor", "side_hint": "W", "max_dist_mm": 2.0},
        {"net_role": "RT", "role": "resistor", "side_hint": "W", "max_dist_mm": 2.0},
        {"net_role": "ADDR0", "role": "resistor", "side_hint": "SW", "max_dist_mm": 2.0},
        {"net_role": "ADDR1", "role": "resistor", "side_hint": "SW", "max_dist_mm": 2.0},
        {"net_role": "PMB_CLK", "role": "pullup", "side_hint": "SW", "max_dist_mm": 2.5},
        {"net_role": "PMB_DATA", "role": "pullup", "side_hint": "SW", "max_dist_mm": 2.5},
        {"net_role": "SMB_ALERT", "role": "pullup", "side_hint": "SW", "max_dist_mm": 2.5},
    ],
    "keepout": {"aggressor": "SW", "victims": ["RSP", "RSN", "FB"]},
    "guard_ring": None,
    "pours": [{"net_role": "PGND", "shape": "plane"}],
    "currents": {"VOUT": 35.0, "SW": 35.0, "VIN": 14.6},
    "figure_type": "labelled",
    "notes": ("Figure 52 is a LABELLED placement diagram → sides trustworthy. "
              "VOUT mapped to RSP=33 (remote-sense tap). Stand-alone: "
              "ISHARE/VSHARE float."),
}


def spec() -> dict:
    """A minimal typical-application c23, every recipe net_role a real IC net."""
    U = "U1"
    parts = [{"ref": U, "value": "TPS546C23",
              "footprint": "LQFN-40_RVF", "symbol": "Connector_Generic:Conn_01x41"}]
    nets: dict[str, list] = {}

    def add(net, *nodes):
        nets.setdefault(net, []).extend(nodes)

    for p in (21, 22, 23, 24, 25):
        add("VIN", [U, str(p)])
    for p in (8, 9, 10, 11, 12):
        add("SW", [U, str(p)])
    add("VOUT", [U, "33"], [U, "34"])
    add("BOOT", [U, "7"]); add("AVIN", [U, "29"])
    add("BP6", [U, "28"]); add("BP3", [U, "27"])
    add("FB", [U, "36"]); add("COMP", [U, "37"]); add("RT", [U, "1"])
    add("ADDR0", [U, "3"]); add("ADDR1", [U, "2"])
    add("PMB_CLK", [U, "5"]); add("PMB_DATA", [U, "4"]); add("SMB_ALERT", [U, "6"])
    for p in (13, 14, 15, 16, 17, 18, 19, 20, 26, 38):
        add("GND", [U, str(p)])

    n = [0]
    def cap(net):
        n[0] += 1; r = f"C{n[0]}"
        parts.append({"ref": r, "value": "10uF", "footprint": "0805"})
        add(net, [r, "1"]); add("GND", [r, "2"])
    m = [0]
    def res(net, to="GND"):
        m[0] += 1; r = f"R{m[0]}"
        parts.append({"ref": r, "value": "10k", "footprint": "0402"})
        add(net, [r, "1"]); add(to, [r, "2"])

    cap("VIN"); cap("VIN")
    cap("VOUT"); cap("VOUT")
    parts.append({"ref": "L1", "value": "300nH", "footprint": "1206"})
    add("SW", ["L1", "1"]); add("VOUT", ["L1", "2"])
    n[0] += 1; cb = f"C{n[0]}"
    parts.append({"ref": cb, "value": "0.1uF", "footprint": "0402"})
    add("BOOT", [cb, "1"]); add("SW", [cb, "2"])
    cap("BP6"); cap("BP3"); cap("AVIN")
    res("FB", to="VOUT"); res("COMP"); res("RT")
    res("ADDR0"); res("ADDR1")
    res("PMB_CLK", to="VIN"); res("PMB_DATA", to="VIN"); res("SMB_ALERT", to="VIN")

    return {"board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
            "parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}
