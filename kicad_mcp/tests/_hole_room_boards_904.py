"""Small boards for #904: a plated pin, round or slotted, where a via placer wants its via.

The project files are the ones a build writes for the profile (default via 0.60 / 0.30 mm,
0.15 mm clearance on JLCPCB)."""
from __future__ import annotations

import json
from collections import Counter
from itertools import count
from pathlib import Path

from silkrein.authoring.project_file import ensure_project_file
from silkrein.core.drc import run_drc, stage_design_rules

JLC = ("jlcpcb_2layer", "jlcpcb_4layer")
LAYERS = {"jlcpcb_2layer": 2, "jlcpcb_4layer": 4, "generic_2layer": 2, "oshpark_4layer": 4,
          "jlcpcb_hdi_6layer": 4}
_IDS = {"F.Cu": 0, "B.Cu": 2, "In1.Cu": 4, "In2.Cu": 6}
_UID = count(1)
#: what a via too close to a pad can be reported as
VIA_KINDS = {"hole_clearance", "hole_to_hole", "clearance", "shorting_items"}


def uid() -> str:
    return f"00000000-0000-0000-0904-{next(_UID):012d}"


def pad(num, kind, x, y, size, net, *, drill="", shape="rect", angle=0.0) -> dict:
    """``drill``: the text inside ``(drill …)``, so ``"oval 0.6 1.6"`` is a slot."""
    return {"num": num, "kind": kind, "x": x, "y": y, "size": size, "net": net,
            "drill": str(drill), "shape": shape, "angle": angle}


def write_board(path: Path, profile: str, parts: dict, *, size: float = 30.0,
                pour: str | None = "GND", net_class: dict | None = None) -> Path:
    """``parts``: ``{ref: (x, y, rot, [pad, …])}``; a pad's own angle excludes ``rot``."""
    ids = {"": 0}
    layers = (["F.Cu", "B.Cu"] if LAYERS[profile] == 2 else ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])

    def net(name: str) -> str:
        return f'(net {ids.setdefault(name, len(ids))} "{name}")'

    body = []
    for ref, (x, y, rot, pads) in parts.items():
        rows = []
        for p in pads:
            ly = '"F.Cu" "F.Mask"' if p["kind"] == "smd" else '"*.Cu" "*.Mask"'
            hole = f'(drill {p["drill"]}) ' if p["drill"] else ""
            tie = "" if p["kind"] == "np_thru_hole" else net(p["net"])
            rows.append(
                f'\t\t(pad "{p["num"]}" {p["kind"]} {p["shape"]} '
                f'(at {p["x"]:g} {p["y"]:g} {p["angle"] + rot:g}) '
                f'(size {p["size"][0]:g} {p["size"][1]:g}) {hole}(layers {ly}) {tie} '
                f'(uuid "{uid()}"))')
        body.append(
            f'\t(footprint "t:{ref}" (layer "F.Cu") (uuid "{uid()}") (at {x:g} {y:g} {rot:g})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.Fab") (uuid "{uid()}"))\n'
            + "\n".join(rows) + ")")
    if pour:
        s = size - 1
        body.append(
            f'\t(zone {net(pour).replace(chr(34) + pour + chr(34), "").replace(" )", ")")} '
            f'(net_name "{pour}") (layer "B.Cu") (uuid "{uid()}") (hatch edge 0.5) '
            '(connect_pads (clearance 0.3)) (min_thickness 0.25) '
            '(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5) (island_removal_mode 1)) '
            f'(polygon (pts (xy 1 1) (xy {s:g} 1) (xy {s:g} {s:g}) (xy 1 {s:g}))))')
    table = " ".join(f'({_IDS[ly]} "{ly}" signal)' for ly in layers)
    head = [f'\t(net {i} "{n}")' for n, i in ids.items()]
    path.write_text(
        '(kicad_pcb\n\t(version 20241229)\n\t(generator "t")\n\t(general (thickness 1.6))\n'
        f'\t(paper "A4")\n\t(layers {table} (25 "Edge.Cuts" user) (35 "F.Fab" user) '
        '(38 "F.Mask" user) (39 "B.Mask" user))\n\t(setup (pad_to_mask_clearance 0))\n'
        + "\n".join(head) + f'\n\t(gr_rect (start 0 0) (end {size:g} {size:g}) '
        f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") (uuid "{uid()}"))\n'
        + "\n".join(body) + "\n)\n")
    with_project(path, profile, net_class)
    return path


def with_project(path: Path, profile: str, net_class: dict | None = None) -> None:
    """Write the project files of ``profile``, over the bare ones ``build_pcb`` leaves."""
    for suffix in (".kicad_pro", ".kicad_dru"):
        path.with_suffix(suffix).unlink(missing_ok=True)
    made = ensure_project_file(path, fab_profile=profile)
    assert made["ok"], made
    if net_class:
        pro = path.with_suffix(".kicad_pro")
        data = json.loads(pro.read_text())
        rules = data["board"]["design_settings"]["rules"]
        rules.update({k: v for k, v in net_class.items() if k.startswith("min_")})
        (default,) = [c for c in data["net_settings"]["classes"] if c["name"] == "Default"]
        default.update({k: v for k, v in net_class.items() if not k.startswith("min_")})
        pro.write_text(json.dumps(data, indent=2))


def with_vias(pcb: Path, out: Path, vias, *, net: str = "GND", size=0.6, drill=0.3) -> Path:
    text = pcb.read_text()
    rows = "".join(
        f'\t(via (at {x:.6f} {y:.6f}) (size {size:g}) (drill {drill:g}) (layers "F.Cu" "B.Cu") '
        f'(net {text.split(chr(34) + net + chr(34))[0].rsplit("(net ", 1)[1].strip()}) '
        f'(uuid "{uid()}"))\n' for x, y in vias)
    out.write_text(text.rstrip()[:-1] + rows + ")\n")
    stage_design_rules(out, rules_from=pcb)
    return out


def errors(pcb: Path) -> tuple[Counter, list[str]]:
    """KiCad's errors after a refill on a via too near something, by type and in words."""
    res = run_drc(pcb, schematic_parity=False, refill_zones=True,
                  report_path=pcb.with_suffix(".drc.json"))
    assert res.report is not None, res.stderr
    bad = [v for v in res.report["violations"]
           if v["severity"] == "error" and v["type"] in VIA_KINDS]
    return Counter(v["type"] for v in bad), sorted(
        v["type"] + ": " + v["description"] + " | "
        + " / ".join(i["description"] for i in v["items"]) for v in bad)
