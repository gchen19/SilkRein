import json, sys
SPEC = "vme_wren_power_supply_2_sheet.spec.json"
s = json.load(open(SPEC))
G = 10.16  # spacing between shunt caps
GO = 30.48  # output caps: room for their (very long) value captions
GB = 27.94  # input bank

# The library symbols here have their origin ON pad 1 (pads at 0 and 7.62), not
# centred, so the shunt verb's default half-span drop lands pads off the node.
def dn1(ref):   # shunt_down, pad1 on the node, pad2 (GND) below
    return {"shunt_down": ref, "drop_mm": 0, "mirror": "x"}
def dn2(ref):   # shunt_down, pad2 on the node, pad1 (GND) below
    return {"shunt_down": ref, "drop_mm": 7.62}
def up1(ref):   # shunt_up, pad1 on the node, pad2 above
    return {"shunt_up": ref, "drop_mm": 0}

def chan(anchor, others, fb, boot_cap, ind, caps):
    """Inductor placed level with the PHASE pin; the switch-node pose hangs off
    the inductor's pad 1 (toward the IC), the output pose off its pad 2."""
    place = {"place": ind, "relative_to": "IC31", "side": "right", "gap_mm": 10.16,
             "align": f"pin:IC31.{anchor}={ind}.1", "rotation": 0}
    sw = {"anchor": f"{ind}.1", "override": True, "chain":
          [{"gap_mm": 5.08}, up1(boot_cap),
           {"branch": [[{"to": f"IC31.{p}"}] for p in [anchor] + others]}]}
    out = []
    for i, c in enumerate(caps):
        out.append({"gap_mm": 5.08 if i == 0 else GO})
        out.append(dn1(c))
    out.append({"gap_mm": 7.62})
    if fb is None:
        out.append({"label": True})
    else:
        out.append({"branch": [[{"label": True}], [{"to": f"IC31.{fb}"}]]})
    vo = {"anchor": f"{ind}.2", "override": True, "captions": True, "chain": out}
    return [place, sw, vo]

def bank(caps):
    ch = [{"gap_mm": 12.7}]
    for i, c in enumerate(caps):
        if i: ch.append({"gap_mm": GB})
        ch.append(dn1(c))
    return ch + [{"gap_mm": 5.08}, {"label": True}]

draw = [
    {"place": "IC31", "relative_to": "sheet", "side": "left", "rotation": 0},
    # ---- left: 12 V input bank off VIN_A, bus down to the other VIN pins
    {"anchor": "IC31.39", "override": True, "captions": True,
     "chain": bank(["C333", "C332", "C335", "C334", "C337", "C336", "C339", "C338"])},
    # VDRV: decap then 2R2 from 5VREG
    {"anchor": "IC31.47", "override": True, "chain":
        [{"gap_mm": 33.02}, dn1("C288"), {"series": "R213", "gap_mm": 8.89},
         {"gap_mm": 2.54}, {"label": True}]},
    # 1V8 internal reg decap
    {"anchor": "IC31.21", "override": True, "chain": [{"gap_mm": 5.08}, {"series": "C290", "mirror": "y"}]},
    # LDO feedback divider: R215 to GND below, R214 up toward VO_LDO
    {"anchor": "IC31.24", "override": True, "chain":
        [{"gap_mm": 20.32}, {"branch": [[dn1("R215")], [up1("R214")]]}]},
    # LDO output 0V85: into the divider top, then the output cap + name
    {"anchor": "IC31.23", "override": True, "chain":
        [{"gap_mm": 20.32}, {"branch": [[{"to": "R214.2"}],
                                         [{"gap_mm": 17.78}, dn1("C291"), {"gap_mm": 5.08}, {"label": True}]]}]},
    # VDDIO decap
    {"anchor": "IC31.20", "override": True, "chain":
        [{"gap_mm": 20.32}, dn2("C347"), {"gap_mm": 5.08}, {"label": True}]},
    # ADDR_PROT strap
    {"anchor": "IC31.55", "override": True, "chain":
        [{"gap_mm": 20.32}, dn2("R216"), {"gap_mm": 15.24}, dn2("C292")]},
    # MTP strap
    {"anchor": "IC31.54", "override": True, "chain":
        [{"gap_mm": 20.32}, dn2("R217"), {"gap_mm": 15.24}, dn2("C295")]},
    # ---- right: four buck channels; boot cap stands between PHASE row and BOOT row
    *chan(36, [37], 41, "C120", "L15", ["C231", "C161", "C160"]),
    *chan(34, [35], None, "C298", "L16", ["C311", "C310", "C309"]),   # MGT_1V8 also feeds VIN_LDO on the left: cannot be claimed
    *chan(9, [8, 10], 15, "C299", "L17", ["C314", "C313", "C312"]),
    *chan(6, [5, 7], 56, "C300", "L18", ["C317", "C316", "C315"]),
]
s["draw"] = draw
# The post-template decoupler de-collision (_spread_decoupler_caps) re-spaces every
# part that LOOKS like a decoupler, user-posed or not, to clear its (very long) value
# text -- it moved posed caps up to 47 mm. Declaring the buck bulk caps and the two
# strap caps by their actual role takes them out of that pass.
ROLE = {**{r: "filter" for r in ["C160", "C161", "C231", "C309", "C310", "C311", "C312", "C313",
                               "C314", "C315", "C316", "C317", "C332", "C333", "C334", "C335",
                               "C336", "C337", "C338", "C339"]},
        "C292": "filter", "C295": "filter"}
for p in s["parts"]:
    if p["ref"] in ROLE: p["role"] = ROLE[p["ref"]]
json.dump(s, open(SPEC, "w"), indent=1)
print(len(draw), "entries")
