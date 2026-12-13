"""Insert an antenna keep-out rule area into an emitted .kicad_pcb.

A PCB antenna only radiates if the ground plane STOPS before it. The emitter's
built-in keep-out helper deliberately leaves ``copperpour`` ALLOWED (it exists to
keep victim *routing* out of a switcher node without deleting the return plane) —
the opposite of what an antenna needs. So this writes a rule area with copper
pour, tracks and vias ALL barred, on every copper layer, plus a matching
``.kicad_dru`` rule so ``kicad-cli pcb drc`` actually enforces it.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

KEEPOUT_NAME = "ANTENNA_KEEPOUT"


def _uuid_for(seed: str) -> str:
    h = hashlib.sha1(seed.encode()).hexdigest()
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def copper_layers(pcb_text: str) -> list[str]:
    """Copper layer names declared in the board's (layers …) block."""
    m = re.search(r"\n\t\(layers\n([\s\S]*?)\n\t\)", pcb_text)
    if not m:
        return ["F.Cu", "B.Cu"]
    names = re.findall(r'\(\d+ "([^"]+)" (?:signal|power|mixed|jumper)', m.group(1))
    return names or ["F.Cu", "B.Cu"]


def keepout_zone(rect: tuple[float, float, float, float], layers: list[str],
                 name: str = KEEPOUT_NAME) -> str:
    x0, y0, x1, y1 = rect
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    xy = "\n\t\t\t\t".join(f"(xy {x:g} {y:g})" for x, y in pts)
    layer_list = " ".join(f'"{l}"' for l in layers)
    uuid = _uuid_for(f"{name}/{rect}/{layers}")
    return (
        "\t(zone\n"
        "\t\t(net 0)\n"
        '\t\t(net_name "")\n'
        f"\t\t(layers {layer_list})\n"
        f'\t\t(uuid "{uuid}")\n'
        f'\t\t(name "{name}")\n'
        "\t\t(hatch edge 0.5)\n"
        "\t\t(connect_pads\n\t\t\t(clearance 0)\n\t\t)\n"
        "\t\t(min_thickness 0.25)\n"
        "\t\t(filled_areas_thickness no)\n"
        "\t\t(keepout\n"
        "\t\t\t(tracks not_allowed)\n"
        "\t\t\t(vias not_allowed)\n"
        "\t\t\t(pads allowed)\n"
        "\t\t\t(copperpour not_allowed)\n"
        "\t\t\t(footprints allowed)\n"
        "\t\t)\n"
        "\t\t(placement\n\t\t\t(enabled no)\n\t\t\t(sheetname \"\")\n\t\t)\n"
        "\t\t(fill\n\t\t\t(thermal_gap 0.5)\n\t\t\t(thermal_bridge_width 0.5)\n\t\t)\n"
        f"\t\t(polygon\n\t\t\t(pts\n\t\t\t\t{xy}\n\t\t\t)\n\t\t)\n"
        "\t)"
    )


def add_antenna_keepout(pcb_path: Path | str,
                        rect: tuple[float, float, float, float]) -> dict:
    """Append the keep-out rule area to the board. Returns a small report."""
    p = Path(pcb_path)
    text = p.read_text()
    if f'(name "{KEEPOUT_NAME}")' in text:
        return {"added": False, "reason": "already present"}
    layers = copper_layers(text)
    zone = keepout_zone(rect, layers)
    # insert before the final closing paren of the board
    idx = text.rstrip().rfind("\n)")
    if idx == -1:
        raise ValueError("could not find the board's closing paren")
    new = text[:idx] + "\n" + zone + text[idx:]
    p.write_text(new)
    return {"added": True, "rect": rect, "layers": layers}


def write_dru(pcb_path: Path | str, sensitive_nets: list[str]) -> Path:
    """A .kicad_dru rule so kicad-cli DRC enforces the keep-out for real.

    Everything EXCEPT the antenna's own feed net is barred from the area — the
    feed has to enter it, that is the point of the antenna.
    """
    p = Path(pcb_path)
    dru = p.with_suffix(".kicad_dru")
    allow = " || ".join(f"A.NetName == '{n}'" for n in sensitive_nets) or "false"
    body = (
        "(version 1)\n\n"
        f"# Nothing but the antenna feed may enter the {KEEPOUT_NAME} area: a PCB\n"
        "# antenna needs the ground plane and all foreign copper to stop short of it.\n"
        "(rule \"antenna_area_clear\"\n"
        f"\t(condition \"A.insideArea('{KEEPOUT_NAME}') && !({allow})\")\n"
        "\t(constraint disallow track via zone)\n"
        ")\n"
    )
    existing = dru.read_text() if dru.exists() else ""
    if "antenna_area_clear" in existing:
        return dru
    dru.write_text((existing.replace("(version 1)\n", "") + body) if existing else body)
    return dru


if __name__ == "__main__":
    import sys
    print(add_antenna_keepout(sys.argv[1], (0.0, 0.0, 21.5, 13.0)))
