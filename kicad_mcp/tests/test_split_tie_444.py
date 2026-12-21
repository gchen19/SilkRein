"""#444: the ``shape="split"`` tie joins the two regions at the tie pad.

The split pour is two same-net regions and one tie track. With a ``tie_pad``
inside the main region, the track used to start at the pad and run over the
main region's own copper, so the regions really met where the track left the
main region, not at the pad. That is the flaw #391 fixed for the necktie slot;
the fix here reuses its channel (:mod:`.necktie_channel`).

Measured on ``datasets/phase17_split_ground`` (aggressor U1.2, victim U2.4,
transfer impedance referenced at the tie pad), before the fix:

* tie pad C2.2 (2 mm inside the main region): solid 0.0789 mOhm, split 0.0079;
* tie pad C1.2 (behind the regulator): solid 0.1587, split 0.2880 (worse
  than no split at all).

After it both are 0: the isolated region hangs off the tie pad alone.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes.coupling_grader import grade_ground_coupling

_SPEC = Path(__file__).parent / "datasets" / "phase17_split_ground" / "spec.json"
_ISO = ["U2.4", "R1.2", "C3.2"]


def _circuit():
    return parse_spec(json.loads(_SPEC.read_text()), strict=True)


def _split(tmp: Path, tie_pad: str, layers=("F.Cu",)) -> tuple[Path, dict]:
    pcb = tmp / f"split_{tie_pad}.kicad_pcb"
    res = build_pcb(_circuit(), pcb, pour_specs=[
        {"net": "GND", "layers": list(layers), "shape": "split",
         "isolate_pads": _ISO, "tie_pad": tie_pad, "style": "solid"}])
    return pcb, res


def _solid(tmp: Path) -> Path:
    pcb = tmp / "solid.kicad_pcb"
    build_pcb(_circuit(), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "plane", "style": "solid"}])
    return pcb


def _zt(pcb: Path, ref: str) -> float:
    g = grade_ground_coupling(pcb, return_net="GND", aggressor_pad=("U1", "2"),
                              victim_pad=("U2", "4"),
                              reference_pad=tuple(ref.split(".", 1)))
    assert g.reachable, g.note
    return g.transfer_impedance_ohm


def _gnd_outlines(text: str) -> list[list[tuple[float, float]]]:
    return [[(float(a), float(b)) for a, b in
             re.findall(r'\(xy ([-\d.]+) ([-\d.]+)\)', m.group(1))]
            for m in re.finditer(r'\(net_name "GND"\).*?\(polygon\s*\(pts\s*([^\n]*)',
                                 text, re.DOTALL)]


def _inside(p, poly) -> bool:
    x, y = p
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


@pytest.mark.parametrize("tie_pad", ["C2.2", "C1.2"])
def test_main_pour_stays_off_the_split_tie(tmp_path, tie_pad):
    """No point of the tie track outside the tie pad lies on the main region's
    pour, so the tie meets the main copper at the pad and nowhere else."""
    pcb, res = _split(tmp_path, tie_pad)
    assert not res.get("pour_skipped"), res.get("pour_skipped")
    text = pcb.read_text()
    main = _gnd_outlines(text)[0]
    segs = [tuple(map(float, m.groups())) for m in re.finditer(
        r'\(segment\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\(end ([-\d.]+) ([-\d.]+)\)', text)]
    assert segs
    from silkroute.layout.authoring.pcb.necktie_channel import pad_boxes_on_layer
    star = pad_boxes_on_layer(_circuit(), "F.Cu")[tie_pad][1]
    on_main = []
    for x1, y1, x2, y2 in segs:
        for k in range(201):
            p = (x1 + (x2 - x1) * k / 200, y1 + (y2 - y1) * k / 200)
            for dx, dy in ((0.25, 0), (-0.25, 0), (0, 0.25), (0, -0.25), (0, 0)):
                q = (p[0] + dx, p[1] + dy)      # the track's edges, 0.5 mm wide
                if star[0] <= q[0] <= star[2] and star[1] <= q[1] <= star[3]:
                    continue
                if _inside(q, main):
                    on_main.append(q)
    assert on_main == [], on_main[:5]
    # The tie still starts at the pad and ends on the isolated region.
    assert (segs[0][0], segs[0][1]) == pytest.approx(
        ((star[0] + star[2]) / 2.0, (star[1] + star[3]) / 2.0), abs=1e-3)
    assert _inside((segs[-1][2], segs[-1][3]), _gnd_outlines(text)[1])


@pytest.mark.parametrize("tie_pad", ["C2.2", "C1.2"])
def test_split_isolates_at_the_tie_pad(tmp_path, tie_pad):
    """Referenced at the tie pad, the victim sees no aggressor current: the
    split beats the solid plane by far (before #444 the C1.2 split was worse
    than the solid plane, 0.288 against 0.159 mOhm)."""
    pcb, _res = _split(tmp_path, tie_pad)
    split, solid = _zt(pcb, tie_pad), _zt(_solid(tmp_path), tie_pad)
    assert solid > 0.0
    assert split < 0.01 * solid, (split, solid)


def test_split_tie_not_isolated_is_reported(tmp_path):
    """A tie the channel cannot isolate (here: the SMD tie pad has no copper on
    B.Cu) keeps the old tie and says so in ``pour_skipped`` and ``warnings``."""
    pcb, res = _split(tmp_path, "C2.2", layers=("F.Cu", "B.Cu"))
    skipped = [s for s in res.get("pour_skipped", [])
               if s["reason"] == "split-tie-not-isolated"]
    assert len(skipped) == 1, res.get("pour_skipped")
    assert "B.Cu" in skipped[0]["detail"], skipped
    assert any("split tie runs over the main region" in w
               for w in res.get("warnings", [])), res.get("warnings")
    assert len(_gnd_outlines(pcb.read_text())) == 4


def test_split_without_tie_pad_is_unchanged(tmp_path):
    """No ``tie_pad``: the tie is the one short segment from the main region's
    edge, as before."""
    pcb = tmp_path / "notie.kicad_pcb"
    res = build_pcb(_circuit(), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "split",
         "isolate_pads": _ISO, "style": "solid"}])
    assert not res.get("pour_skipped")
    text = pcb.read_text()
    assert text.count("(segment") == 1
    assert "(start 111.9000 50.9525)" in text and "(end 119.0800 50.9525)" in text


def test_split_board_with_deep_tie_is_drc_clean(tmp_path):
    from kicad_mcp.cli import KiCadCli
    pcb, _res = _split(tmp_path, "C1.2")
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False, refill_zones=True)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors
    gnd_open = [u for u in report.report.get("unconnected_items", [])
                if any("[GND]" in i.get("description", "") for i in u.get("items", []))]
    assert gnd_open == [], gnd_open
