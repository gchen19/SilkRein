"""#243 — a return-path companion via goes only where it is legal.

``add_return_path_vias`` used to put every companion GND via at a fixed ``+x``
offset of ``radius_mm`` with no look at what was there. At the default
``radius_mm=0.5`` with 0.6 mm vias that overlapped the signal via's own copper,
and nothing stopped it landing on a foreign track, past the board edge or off
the pour. It now tries the cardinals, the diagonals, then rings out to
``2·radius_mm`` and takes the first site :class:`SiteChecker` calls legal, or
reports the via as skipped.

The DRC test is the oracle: KiCad's DRC after a zone refill, under the board's
own ``.kicad_pro``, must show no new error — and the control shows the same
DRC DOES flag the site the old code would have taken.
"""
from __future__ import annotations

import math
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from silkroute.authoring.authoring.return_path_sites import (
    SiteChecker,
    candidate_sites,
    read_site_rules,
)
from silkroute.authoring.project_file import ensure_project_file
from silkroute.core.analysis import pdn_parse
from silkroute.core.drc import run_drc
from silkroute.core.sexpr import insert_before_final_paren
from silkroute.layout.authoring.pcb_writer import _emit_via

from kicad_mcp.authoring.return_path import add_return_path_vias

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

_UID = iter(range(1, 10_000))


def _uuid() -> str:
    return f"00000000-0000-0000-0243-{next(_UID):012d}"


def _seg(a, b, layer, net, width=0.2) -> str:
    return (f'\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {width}) '
            f'(layer "{layer}") (net {net}) (uuid "{_uuid()}"))')


def _via(x, y, net) -> str:
    return (f'\t(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") '
            f'(net {net}) (uuid "{_uuid()}"))')


def _zone(layer, box, net=2, name="GND") -> str:
    x0, y0, x1, y1 = box
    pts = " ".join(f"(xy {x} {y})" for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
    return (f'\t(zone (net {net}) (net_name "{name}") (layer "{layer}") (uuid "{_uuid()}") '
            '(hatch edge 0.5) (connect_pads (clearance 0.2)) (min_thickness 0.25) '
            '(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5) '
            f'(island_removal_mode 1)) (polygon (pts {pts})))')


def _board(path: Path, items: list[str], *, size=(30, 20),
           pours=(("F.Cu", (1, 1, 29, 19)), ("B.Cu", (1, 1, 29, 19))),
           project: bool = True) -> Path:
    """A 2-layer board: HS_SIG (1), GND (2), OTHER (3); GND pours on both
    layers by default; ``items`` are extra board-level S-exprs."""
    w, h = size
    body = "\n".join([
        '\t(net 0 "")', '\t(net 1 "HS_SIG")', '\t(net 2 "GND")', '\t(net 3 "OTHER")',
        (f'\t(gr_rect (start 0 0) (end {w} {h}) (stroke (width 0.1) (type solid)) '
         f'(layer "Edge.Cuts") (uuid "{_uuid()}"))'),
        *items, *(_zone(ly, box) for ly, box in pours)])
    path.write_text(
        '(kicad_pcb\n\t(version 20241229)\n\t(generator "t")\n'
        '\t(general (thickness 1.6))\n\t(paper "A4")\n'
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
        '\t(setup (pad_to_mask_clearance 0))\n'
        f"{body}\n)\n")
    if project:
        made = ensure_project_file(path, fab_profile="generic_2layer")
        assert made["ok"], made
    return path


def _blocked_plus_x(path: Path, **kw) -> Path:
    """The signal via at (15, 10): its F.Cu trace leaves to -x, its B.Cu trace
    to -y, and an OTHER-net F.Cu track runs north-south at x = 15.9 — squarely
    across every +x site from 0.5 to 1.0 mm out."""
    return _board(path, [
        _seg((5, 10), (15, 10), "F.Cu", 1),
        _seg((15, 10), (15, 3), "B.Cu", 1),
        _via(15, 10, 1),
        _seg((15.9, 4), (15.9, 16), "F.Cu", 3),
    ], **kw)


def _errors(pcb: Path) -> Counter:
    res = run_drc(pcb, schematic_parity=False, refill_zones=True,
                  report_path=pcb.with_suffix(".drc.json"))
    assert res.report is not None, res.stderr
    return Counter(v["type"] for v in res.report.get("violations", [])
                   if v.get("severity") == "error")


# --- the candidate order -----------------------------------------------------

def test_candidates_are_cardinals_then_diagonals_then_rings():
    sites = candidate_sites(0.5)
    assert [s["kind"] for s in sites[:8]] == ["cardinal"] * 4 + ["diagonal"] * 4
    assert [(s["dx"], s["dy"]) for s in sites[:4]] == [
        (0.5, 0.0), (0.0, 0.5), (-0.5, 0.0), (0.0, -0.5)]
    assert all(math.isclose(math.hypot(s["dx"], s["dy"]), 0.5, abs_tol=1e-3)
               for s in sites[:8])
    radii = [s["radius_mm"] for s in sites[8:]]
    assert radii == sorted(radii) and min(radii) >= 0.5 and max(radii) == 1.0
    assert len({(s["dx"], s["dy"]) for s in sites}) == len(sites)   # no repeats


# --- the acceptance pair -------------------------------------------------------

def test_blocked_plus_x_gets_a_companion_elsewhere(tmp_path):
    inp = _blocked_plus_x(tmp_path / "in.kicad_pcb")
    out = tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["HS_SIG"])
    assert res["ok"] and res["added"] == 1 and res["skipped"] == []
    (via,) = res["added_vias"]
    gx, gy = via["at"]
    assert gx < 15.5, "the companion was put on the +x side, across the OTHER track"
    assert via["site"]["kind"] == "ring"
    # generic_2layer: 0.15 mm clearance, so two 0.6 mm vias need 0.75 mm.
    assert 0.75 < math.hypot(gx - 15, gy - 10) <= 1.0 + 1e-9


@needs_cli
def test_blocked_plus_x_companion_adds_no_drc_error(tmp_path):
    inp = _blocked_plus_x(tmp_path / "in.kicad_pcb")
    out = tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["HS_SIG"])
    assert res["added"] == 1
    assert ensure_project_file(out, rules_from=inp)["ok"]
    before, after = _errors(inp), _errors(out)
    assert after == before, f"new DRC errors: {after - before}"

    # ...and KiCad keeps the companion on GND. (A via that TOUCHES a foreign
    # track is not reported by KiCad 10's DRC at all: its loader re-nets the
    # via to the track's net. Measured while writing this test.)
    assert _via_nets(out)[tuple(res["added_vias"][0]["at"])] == "GND"

    # Control 1 — the DRC has teeth at this geometry: a GND via 0.05 mm from
    # the OTHER track's edge (touching nothing) is a clearance error.
    ctl = _with_gnd_via(inp, tmp_path / "ctl.kicad_pcb", 15.45, 10.7)
    assert sum((_errors(ctl) - before).values()) > 0

    # Control 2 — the site the old code took (fixed +x at radius_mm=0.5)
    # overlaps the signal via: a short KiCad reports.
    old = _with_gnd_via(inp, tmp_path / "old.kicad_pcb", 15.5, 10.0)
    assert (_errors(old) - before)["shorting_items"] >= 1


def _with_gnd_via(src: Path, dst: Path, x: float, y: float) -> Path:
    dst.write_text(insert_before_final_paren(src.read_text(), [
        _emit_via(2, x, y, size_mm=0.6, drill_mm=0.3)]))
    assert ensure_project_file(dst, rules_from=src)["ok"]
    return dst


def _via_nets(board: Path) -> dict:
    """``{(x, y): net}`` of every via after KiCad has loaded and re-saved it."""
    saved = board.with_name(board.stem + ".resaved.kicad_pcb")
    shutil.copy(board, saved)
    subprocess.run([shutil.which("kicad-cli"), "pcb", "upgrade", "--force", str(saved)],
                   check=True, capture_output=True, timeout=180)
    parsed = pdn_parse._parse_pcb(saved)
    return {(round(v.at[0], 4), round(v.at[1], 4)): parsed["net_names"].get(v.net_id)
            for v in parsed["vias"]}


def test_boxed_in_via_is_skipped_not_emitted(tmp_path):
    # An OTHER-net ring of tracks 0.9 mm round the signal via: nothing from
    # 0.5 to 1.0 mm out keeps clear of it.
    c, h = (15, 10), 0.9
    box = [(c[0] - h, c[1] - h), (c[0] + h, c[1] - h), (c[0] + h, c[1] + h),
           (c[0] - h, c[1] + h)]
    items = [_via(*c, 1)] + [_seg(box[i], box[(i + 1) % 4], ly, 3)
                             for ly in ("F.Cu", "B.Cu") for i in range(4)]
    inp = _board(tmp_path / "in.kicad_pcb", items)
    out = tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["HS_SIG"])
    assert res["added"] == 0 and res["added_vias"] == []
    (skip,) = res["skipped"]
    assert skip["via"] == [15.0, 10.0] and skip["net"] == "HS_SIG"
    assert skip["reason"] == "no_legal_site"
    assert skip["candidates_tried"] == len(candidate_sites(0.5))
    assert "clearance" in skip["blocked_by"] and "off_pour" not in skip["blocked_by"]
    assert any("no companion" in w for w in res["warnings"])
    assert out.read_text() == inp.read_text()


# --- each legality rule ------------------------------------------------------

def test_board_edge_is_respected(tmp_path):
    # Signal via 1.2 mm from the right edge: +x sites would sit inside the
    # 0.5 mm copper-to-edge clearance (or past the edge).
    full = (0, 0, 30, 20)          # pours to the edge, so only the edge rule binds
    inp = _board(tmp_path / "in.kicad_pcb", [_via(28.8, 10, 1)],
                 pours=(("F.Cu", full), ("B.Cu", full)))
    res = add_return_path_vias(inp, tmp_path / "out.kicad_pcb", ["HS_SIG"])
    (via,) = res["added_vias"]
    rules = res["rules"]
    assert 30 - via["at"][0] >= 0.3 + rules["edge_clearance_mm"]


def test_off_pour_sites_are_refused(tmp_path):
    # GND pours only cover y <= 10.3 on B.Cu: the companion must take a site
    # inside BOTH pours, i.e. on the -y side.
    inp = _board(tmp_path / "in.kicad_pcb", [_via(15, 10, 1)],
                 pours=(("F.Cu", (1, 1, 29, 19)), ("B.Cu", (1, 1, 29, 10.3))))
    res = add_return_path_vias(inp, tmp_path / "out.kicad_pcb", ["HS_SIG"])
    (via,) = res["added_vias"]
    assert via["at"][1] < 10.3


def test_a_single_reference_pour_layer_is_skipped(tmp_path):
    inp = _board(tmp_path / "in.kicad_pcb", [_via(15, 10, 1)],
                 pours=(("F.Cu", (1, 1, 29, 19)),))
    res = add_return_path_vias(inp, tmp_path / "out.kicad_pcb", ["HS_SIG"])
    assert res["added"] == 0
    assert res["skipped"][0]["reason"] == "no_reference_pour"


def test_board_rules_set_the_clearance(tmp_path):
    # A Default netclass clearance of 0.35 mm puts the nearest legal pitch at
    # 0.6 + 0.35 = 0.95 mm from the signal via.
    inp = _board(tmp_path / "in.kicad_pcb", [_via(15, 10, 1)])
    pro = inp.with_suffix(".kicad_pro")
    import json
    data = json.loads(pro.read_text())
    for cls in data["net_settings"]["classes"]:
        cls["clearance"] = 0.35
    pro.write_text(json.dumps(data))
    assert read_site_rules(inp).pair_clearance("GND", "HS_SIG") == 0.35
    res = add_return_path_vias(inp, tmp_path / "out.kicad_pcb", ["HS_SIG"])
    (via,) = res["added_vias"]
    assert math.hypot(via["at"][0] - 15, via["at"][1] - 10) >= 0.95


def test_dru_minimum_applies_to_every_pair(tmp_path):
    inp = _board(tmp_path / "in.kicad_pcb", [_via(15, 10, 1)])
    inp.with_suffix(".kicad_dru").write_text(
        '(version 1)\n(rule "hv"\n\t(constraint clearance (min 0.35mm))\n'
        '\t(condition "A.NetClass == \'HV\'"))\n')
    rules = read_site_rules(inp)
    assert rules.pair_clearance("GND", "HS_SIG") == 0.35
    assert "dru" in rules.source
    res = add_return_path_vias(inp, tmp_path / "out.kicad_pcb", ["HS_SIG"])
    (via,) = res["added_vias"]
    assert math.hypot(via["at"][0] - 15, via["at"][1] - 10) >= 0.95


def test_hole_to_hole_counts_same_net_holes(tmp_path):
    # A GND via 1.3 mm out at +x does not "cover" the signal via (2·radius is
    # 1.0) but its hole still keeps the companion away from it.
    inp = _board(tmp_path / "in.kicad_pcb", [_via(15, 10, 1), _via(16.3, 10, 2)])
    checker = SiteChecker(inp, "GND", via_size_mm=0.6, via_drill_mm=0.3)
    assert checker.check(15.85, 10, ["F.Cu", "B.Cu"]).startswith("hole_to_hole")
    res = add_return_path_vias(inp, tmp_path / "out.kicad_pcb", ["HS_SIG"])
    assert res["added"] == 1 and res["added_vias"][0]["at"][0] < 15.5


def test_foreign_pour_is_an_obstacle(tmp_path):
    # An OTHER pour over the +x half on B.Cu (outline only, no fill stored, so
    # the outline is its copper). Measured on solar_charger: a GND via left
    # inside a stale +BATT fill is LOADED BY KICAD ON +BATT — no DRC error, the
    # stitch silently becomes a power via. So the companion goes to -x.
    inp = _board(tmp_path / "in.kicad_pcb", [
        _via(15, 10, 1), _zone("B.Cu", (15.4, 1, 29, 19), net=3, name="OTHER")])
    res = add_return_path_vias(inp, tmp_path / "out.kicad_pcb", ["HS_SIG"])
    (via,) = res["added_vias"]
    assert via["at"][0] + 0.3 + 0.15 <= 15.4
