"""#970 — a component hole of a JLCPCB HDI board is held to the rigid page's figures, and
the microvias, buried vias and through vias beside it keep their own.

``kicad-cli pcb drc`` after a refill, under the project files a build writes, is the oracle.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.authoring.authoring.return_path_sites import SiteChecker
from silkrein.core.authoring.component_hole_rule import RING_RULE, TRACK_RULE
from silkrein.core.authoring.fab_data_fields import FIELDS
from silkrein.core.authoring.pad_holes import BoardHoles
from silkrein.core.drc import run_drc
from silkrein.layout.authoring.recipes.hot_loop_drc import _guard_candidate_vias
from silkrein.route.autorouter.dsn_si import FixedVia

from kicad_mcp.authoring.board_spec import get_fab_profile

from ._hole_room_boards_904 import errors, pad, uid, with_vias, write_board

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
HDI, RIGID = "jlcpcb_hdi_6layer", "jlcpcb_4layer"
VIA, DRILL = 0.30, 0.15                 # the HDI profile's default via
#: kind -> (token, size, drill, layers, the layer its neighbour track is on)
VIAS = {"through": ("", 0.30, 0.15, "F.Cu B.Cu", "F.Cu"),
        "microvia": ("micro ", 0.225, 0.075, "F.Cu In1.Cu", "F.Cu"),
        "buried": ("buried ", 0.30, 0.15, "In1.Cu In2.Cu", "In1.Cu")}


def test_the_four_figures_are_the_rigid_pages():
    hdi, rigid = (get_fab_profile(k).capabilities.entries for k in (HDI, RIGID))
    for name in ("min_pth_annular_ring_mm", "min_pth_hole_to_track_mm",
                 "min_silk_text_height_mm", "min_silk_stroke_mm"):   # the stroke: #971
        assert name in FIELDS
        for part in ("published", "design_default", "source_url", "read", "quote"):
            assert getattr(hdi[name], part) == getattr(rigid[name], part), (name, part)


def _pin(x: float, y: float, *, ring: float, hole: float = 1.0) -> tuple:
    d = round(hole + 2 * ring, 4)
    return (x, y, 0, [pad("1", "thru_hole", 0, 0, (d, d), "PIN", drill=hole, shape="circle")])


def _drc(pcb: Path, *kinds: str) -> list[str]:
    res = run_drc(pcb, schematic_parity=False, refill_zones=True,
                  report_path=pcb.with_suffix(".drc.json"))
    assert res.report is not None, res.stderr
    return sorted(v["description"] + " | " + " / ".join(i["description"] for i in v["items"])
                  for v in res.report["violations"]
                  if v["severity"] == "error" and v["type"] in kinds)


# --- the rules, side by side on one board ------------------------------------------------

def _mixed(tmp_path: Path, via_gap: float) -> Path:
    """A pin with a track 0.27 mm from its hole, a second pin with a ring of 0.14 mm, and
    one via of each kind with a track ``via_gap`` from its hole."""
    pcb = write_board(tmp_path / "b.kicad_pcb", HDI, {
        "J1": _pin(8, 8, ring=0.15), "J2": _pin(8, 20, ring=0.14),
        "R1": (26, 26, 0, [pad("1", "smd", 0, 0, (0.5, 0.5), "SIG")])}, pour=None)
    text = pcb.read_text()
    sig = text.split('"SIG"')[0].rsplit("(net ", 1)[1].strip()
    rows, w = [], 0.1

    def track(x, y, layer):
        rows.append(f'\t(segment (start {x:.4f} {y - 1}) (end {x:.4f} {y + 1}) (width {w}) '
                    f'(layer "{layer}") (net {sig}) (uuid "{uid()}"))')

    track(8 + 0.5 + 0.27 + w / 2, 8, "F.Cu")
    for k, (token, size, drill, layers, layer) in enumerate(VIAS.values()):
        x, y = 16 + 4 * k, 8
        span = " ".join(f'"{ly}"' for ly in layers.split())
        rows.append(f'\t(via {token}(at {x} {y}) (size {size}) (drill {drill}) (layers {span}) '
                    f'(net 0) (uuid "{uid()}"))')
        track(x + drill / 2 + via_gap + w / 2, y, layer)
    pcb.write_text(text.rstrip()[:-1] + "\n".join(rows) + "\n)\n")
    return pcb


@needs_cli
def test_kicad_holds_each_kind_of_hole_to_its_own_distance(tmp_path):
    pcb = _mixed(tmp_path, via_gap=0.22)
    (pin,) = _drc(pcb, "hole_clearance")                    # no via among them
    assert "'pad_hole_to_track' clearance 0.2800 mm; actual 0.2700" in pin and "of J1" in pin

    TRACK_RULE.merge(pcb.with_suffix(".kicad_dru"), None)   # as built before
    assert _drc(pcb, "hole_clearance") == []


@needs_cli
def test_the_vias_do_have_a_rule_of_their_own_there(tmp_path):
    """The control: every kind of via is graded, at 0.20 mm and by the vias' rule."""
    said = [e for e in _drc(_mixed(tmp_path, via_gap=0.19), "hole_clearance") if "of J1" not in e]
    assert len(said) == len(VIAS)
    assert all("'via_hole_clearance' clearance 0.2000 mm; actual 0.1900" in e for e in said)


@needs_cli
def test_kicad_holds_only_the_component_hole_to_its_ring(tmp_path):
    """Every via here has a ring of 0.075 mm, half of what the pins are asked for."""
    pcb = _mixed(tmp_path, via_gap=0.22)
    (thin,) = _drc(pcb, "annular_width")
    assert "'pad_annular_ring'" in thin and "0.1500 mm; actual 0.1400" in thin and "of J2" in thin

    RING_RULE.merge(pcb.with_suffix(".kicad_dru"), None)
    assert _drc(pcb, "annular_width") == []


# --- the via placers beside a plated pad ---------------------------------------------------

@needs_cli
@pytest.mark.parametrize("gap, fits, fitted_before", [
    (0.110, False, False),               # 0.185 mm from the via's hole to the pin's copper
    (0.190, False, True),                # 0.265: over the board's 0.25, under 0.28
    (0.210, True, True)])                # 0.285
def test_the_via_readers_take_the_site_kicad_takes(tmp_path, gap, fits, fitted_before):
    """The profile's default via, ``gap`` from the copper of a pin with a wide ring."""
    pcb = write_board(tmp_path / "b.kicad_pcb", HDI, {
        "C1": (15, 15, 0, [pad("1", "smd", 0, 0, (0.3, 0.3), "GND")]),
        "J1": _pin(15 + VIA / 2 + gap + 0.8, 15, ring=0.3)})
    at = (15.0, 15.0)

    def readers() -> dict:
        kept = _guard_candidate_vias(pcb, [FixedVia(net="GND", at_mm=at)], None,
                                     via_size_mm=VIA, via_drill_mm=DRILL, declined=[])
        sites = SiteChecker(pcb, "GND", via_size_mm=VIA, via_drill_mm=DRILL)
        return {"BoardHoles": BoardHoles(pcb).via("GND", at, VIA, DRILL) is None,
                "recipe": bool(kept),
                "return_path": sites.check(*at, ["F.Cu", "B.Cu"], min_pours=0) is None}

    found, said = errors(with_vias(pcb, tmp_path / "s.kicad_pcb", [at], size=VIA, drill=DRILL))
    assert (not found) is fits, said
    assert readers() == dict.fromkeys(("BoardHoles", "recipe", "return_path"), fits)
    if not fits and fitted_before:
        assert found == {"hole_clearance": 1} and "pad_hole_to_track" in said[0]

    TRACK_RULE.merge(pcb.with_suffix(".kicad_dru"), None)
    assert set(readers().values()) == {fitted_before}
