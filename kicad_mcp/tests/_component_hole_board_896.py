"""A ball field with a large plated pin in a notch of it, for #896: every via site beside
the pin is legal at the copper clearance and at the board's 0.25 mm hole rule, and too close for the
``pad_hole_to_track`` rule (0.28 mm) of a JLCPCB board.

The board's project files are the ones a build writes for the profile; only the default via
is set to 0.45 mm on a 0.30 mm hole, whose thin ring lets the hole rule bind first."""
from __future__ import annotations

import json
from collections import Counter
from itertools import count
from pathlib import Path

from silkrein.authoring.project_file import ensure_project_file
from silkrein.core.drc import run_drc

COPPER = {2: ["F.Cu", "B.Cu"], 4: ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]}
LAYERS = {"jlcpcb_2layer": 2, "jlcpcb_4layer": 4, "generic_2layer": 2,
          "jlcpcb_hdi_6layer": 4}
_IDS = {"F.Cu": 0, "B.Cu": 2, "In1.Cu": 4, "In2.Cu": 6}
VIA, DRILL, PITCH, LAND = 0.45, 0.30, 0.8, 0.36
AT = 15.0                       # the array's centre, both axes
PIN = (-2.4, 0.0)               # the pin, from the array's centre
SITE = 1.6                      # the cell centres beside the pin, from the pin's centre
#: From a via's hole at such a site to the pin's copper: over 0.25, under 0.28.
GAP = 0.265
_UID = count(1)


def _uuid() -> str:
    return f"00000000-0000-0000-0896-{next(_UID):012d}"


class _Nets:
    def __init__(self) -> None:
        self.ids = {"": 0}

    def __call__(self, name: str) -> str:
        return f'(net {self.ids.setdefault(name, len(self.ids))} "{name}")'


def _pad(num: str, kind: str, x: float, y: float, size: tuple, layers: str, net: str,
         drill: float | str = 0.0) -> str:
    hole = f"(drill {drill}) " if drill else ""
    return (f'\t\t(pad "{num}" {kind} (at {x:g} {y:g}) (size {size[0]:g} {size[1]:g}) {hole}'
            f'(layers {layers}) {net} (uuid "{_uuid()}"))')


def _part(ref: str, layer: str, x: float, y: float, pads: list[str]) -> str:
    return (f'\t(footprint "t:{ref}" (layer "{layer}") (uuid "{_uuid()}") (at {x:g} {y:g})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.Fab") (uuid "{_uuid()}"))\n'
            + "\n".join(pads) + ")")


def _ball(i: int, j: int) -> bool:
    """No ball in the notch: columns 0-2 of rows 2-5."""
    return not (i <= 2 and 2 <= j <= 5)


def ball_net(i: int, j: int) -> str:
    """GND beside the pin, a signal in the outer ring, nothing further in."""
    if i == 3 and 2 <= j <= 5:
        return "GND"
    return f"S{i}{j}" if i in (0, 7) or j in (0, 7) else ""


def _array(net) -> str:
    """8 x 8 balls without the notch."""
    pads = [_pad(f"{'ABCDEFGH'[j]}{i + 1}", "smd circle", (i - 3.5) * PITCH, (j - 3.5) * PITCH,
                 (LAND, LAND), '"F.Cu" "F.Mask"', net(ball_net(i, j)))
            for j in range(8) for i in range(8) if _ball(i, j)]
    return _part("U1", "F.Cu", AT, AT, pads)


def _far_ends(net) -> list[str]:
    """One SMD pad per ball net round the edge, so every ball has somewhere to go."""
    out = []
    for j in range(8):
        for i in range(8):
            if not _ball(i, j) or not ball_net(i, j):
                continue
            side = 2.0 if i < 4 else 28.0
            out.append(_part(f"T{i}{j}", "F.Cu", side, 3.0 + 3.0 * j + 0.7 * (i % 4), [
                _pad("1", "smd rect", 0, 0, (0.4, 0.4), '"F.Cu" "F.Mask"', net(ball_net(i, j)))]))
    return out


def pin_board(path: Path, profile: str, *, cap: bool = False, gap: float = GAP,
              pin_drill: float | str = 1.2) -> Path:
    net = _Nets()
    layers = COPPER[LAYERS[profile]]
    half = SITE - DRILL / 2 - gap
    items = [_array(net), *_far_ends(net), _part("J1", "F.Cu", AT + PIN[0], AT + PIN[1], [
        _pad("1", "thru_hole rect", 0, 0, (2 * half, 2 * half), '"*.Cu" "*.Mask"',
             net("PIN"), pin_drill)])]
    if cap:      # its GND pad nearest the cell centre beside the pin
        items.append(_part("C1", "B.Cu", AT - 0.45, AT, [
            _pad("1", "smd rect", 0, 0, (0.3, 0.3), '"B.Cu" "B.Mask"', net("GND")),
            _pad("2", "smd rect", 0.9, 0, (0.3, 0.3), '"B.Cu" "B.Mask"', net(""))]))
    table = " ".join(f'({_IDS[ly]} "{ly}" signal)' for ly in layers)
    pts = "(xy 1 1) (xy 29 1) (xy 29 29) (xy 1 29)"
    pour = "In1.Cu" if "In1.Cu" in layers else "B.Cu"
    body = [f'\t(net {i} "{n}")' for n, i in net.ids.items()] + [
        ('\t(gr_rect (start 0 0) (end 30 30) (stroke (width 0.1) (type solid)) '
         f'(layer "Edge.Cuts") (uuid "{_uuid()}"))'), *items,
        (f'\t(zone (net {net.ids["GND"]}) (net_name "GND") (layer "{pour}") (uuid "{_uuid()}") '
         '(hatch edge 0.5) (connect_pads (clearance 0.2)) (min_thickness 0.25) '
         '(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5) (island_removal_mode 1)) '
         f'(polygon (pts {pts})))')]
    path.write_text('(kicad_pcb\n\t(version 20241229)\n\t(generator "t")\n'
                    '\t(general (thickness 1.6))\n\t(paper "A4")\n'
                    f'\t(layers {table} (25 "Edge.Cuts" user) (35 "F.Fab" user) '
                    '(38 "F.Mask" user) (39 "B.Mask" user))\n'
                    '\t(setup (pad_to_mask_clearance 0))\n' + "\n".join(body) + "\n)\n")
    made = ensure_project_file(path, fab_profile=profile)
    assert made["ok"], made
    _thin_via(path.with_suffix(".kicad_pro"))
    return path


def _thin_via(pro: Path) -> None:
    data = json.loads(pro.read_text())
    data["board"]["design_settings"]["rules"].update(
        min_via_diameter=VIA, min_via_annular_width=0.075)
    (default,) = [c for c in data["net_settings"]["classes"] if c["name"] == "Default"]
    default.update(via_diameter=VIA, via_drill=DRILL)
    pro.write_text(json.dumps(data, indent=2))


def errors(pcb: Path) -> tuple[Counter, list[str]]:
    """KiCad's errors after a refill, by type, and every ``hole_clearance`` in words."""
    res = run_drc(pcb, schematic_parity=False, refill_zones=True,
                  report_path=pcb.with_suffix(".drc.json"))
    assert res.report is not None, res.stderr
    bad = [v for v in res.report["violations"] if v["severity"] == "error"]
    return Counter(v["type"] for v in bad), [
        v["description"] + " | " + " / ".join(i["description"] for i in v["items"])
        for v in bad if v["type"] == "hole_clearance"]
