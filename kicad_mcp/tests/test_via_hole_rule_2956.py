"""SR-2956 — JLC's 0.20 mm via-hole floor, emitted as a via-only ``.kicad_dru`` rule.

The board-wide ``min_hole_clearance`` stays at 0.25 mm (KiCad's one rule also
covers plated-pad holes, and JLC wants a PTH 0.28 mm from a track). The 0.20 is
a custom rule a via's hole gets. ``kicad-cli pcb drc`` is the oracle: on an HDI
LFBGA-100 build with no spec opt-in a 0.30/0.15 dogbone into the 0.8 mm /
0.50 mm field passes, and a PTH hole 0.22 mm from a track — or from a via's
copper — still fails.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.board_spec import parse_board_spec
from kicad_mcp.authoring.board_spec_fabs import FAB_PROFILES
from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape
from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.authoring.via_hole_rule import (
    VIA_HOLE_CONDITION,
    profile_via_hole_clearance,
    read_via_hole_clearance,
    via_hole_clearance_dru_rules,
    via_hole_clearance_mm,
)
from kicad_mcp.cli import KiCadCli
from tests.test_bga_escape_2550 import _LFBGA100, _coupon_spec, _seg, _stock, _via


def _board(profile, **rules):
    spec = {"layers": 6 if "6layer" in profile or "hdi" in profile else 4,
            "fab_profile": profile}
    if rules:
        spec["design_rules"] = rules
    return parse_board_spec(spec)


def test_jlc_profiles_get_the_via_rule_and_others_do_not():
    for key in ("jlcpcb_4layer", "jlcpcb_6layer", "jlcpcb_hdi_6layer"):
        assert via_hole_clearance_mm(_board(key)) == 0.20
        assert profile_via_hole_clearance(FAB_PROFILES[key]) == 0.20
    two = parse_board_spec({"layers": 2, "fab_profile": "jlcpcb_2layer"})
    assert via_hole_clearance_mm(two) == 0.20
    for key in ("generic_2layer", "pcbway_hdi_multilayer"):
        assert key in FAB_PROFILES
        assert via_hole_clearance_mm(_board(key)) is None
        assert via_hole_clearance_dru_rules(_board(key)) == []
    assert via_hole_clearance_mm(None) is None


def test_the_spec_opt_in_stands_alone():
    """``board.design_rules.min_hole_clearance_mm`` is the author's number for
    every hole: no via rule is written beside it, whichever way it points."""
    for value in (0.20, 0.30):
        assert via_hole_clearance_mm(_board("jlcpcb_hdi_6layer",
                                            min_hole_clearance_mm=value)) is None


def test_the_rule_text_and_its_reader(tmp_path):
    (block,) = via_hole_clearance_dru_rules(_board("jlcpcb_hdi_6layer"))
    assert block == ('(rule "via_hole_clearance"\n'
                     '\t(constraint hole_clearance (min 0.2mm))\n'
                     f'\t(condition "{VIA_HOLE_CONDITION}"))')
    dru = tmp_path / "b.kicad_dru"
    dru.write_text("(version 1)\n" + block + "\n")
    assert read_via_hole_clearance(tmp_path / "b.kicad_pcb") == 0.2
    assert read_via_hole_clearance(dru) == 0.2
    assert read_via_hole_clearance(tmp_path / "none.kicad_pcb") is None
    dru.write_text('(version 1)\n(rule "other"\n\t(constraint hole_clearance (min 0.1mm)))\n')
    assert read_via_hole_clearance(dru) is None


def _hole_errors(drc: dict) -> list[dict]:
    out = []
    for v in drc.get("violations", []):
        if v["severity"] == "error" and v["type"] == "hole_clearance":
            m = re.search(r"actual (-?[\d.]+) mm", v.get("description", ""))
            out.append({"items": [i.get("description", "") for i in v.get("items", [])],
                        "rule": v.get("description", ""),
                        "actual": float(m.group(1)) if m else None})
    return out


@pytest.mark.skipif(not _stock(), reason="KiCad stock libraries / kicad-cli not installed")
def test_hdi_lfbga100_dogbone_passes_drc_and_a_pth_still_fails(tmp_path):
    spec, balls = _coupon_spec(_LFBGA100, "jlcpcb_hdi_6layer", 6, None)   # no opt-in
    res = pb.build_project(spec, tmp_path, project_name="coupon", schematic=False,
                           place_board=True)
    assert res["ok"], res.get("error")
    pcb = Path(res["files"]["pcb"])
    # the board-wide rule did not move; the via rule is in the routing .kicad_dru
    pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    assert pro["board"]["design_settings"]["rules"]["min_hole_clearance"] == 0.25
    assert read_via_hole_clearance(pcb) == 0.2

    rep = report_bga_escape(pcb, spec=spec)
    (part,) = rep["parts"]
    rules = part["nominal"]["Default"]["rules"]
    assert (rules["via"], rules["drill"], rules["hole_clearance"]) == (0.3, 0.15, 0.2)
    dog = {r["pad"]: r for r in part["rows"]}[balls["N0"]]
    assert dog["dogbone"]["fits"]

    board = read_placed_board(pcb)
    pth = {p.num: p for p in board.parts["J1"].pads}["4"]    # 1.7 / 1.0 mm, no net
    (px, py), hole_r, w = pth.at, 0.5, 0.1
    gap = 0.22                                # inside the 0.20 .. 0.25 band
    via_x, via_y = 137.0, 112.5               # a free corner of the outline
    copper = (
        # the dogbone, at the site the tool chose
        _seg(dog["at"], dog["dogbone"]["site"], rules["track"], "N0")
        + _via(dog["dogbone"]["site"], rules["via"], rules["drill"], "N0")
        # a track 0.22 from the PTH's hole (its land is shrunk below)
        + _seg((px + hole_r + gap + w / 2, py - 0.3), (px + hole_r + gap + w / 2, py + 0.3),
               w, "N1")
        # a via's COPPER 0.22 from the PTH's hole; its ring keeps its own hole 0.32 from the
        # land, since KiCad reports a pair that misses both ways round once or twice
        + _via((px - hole_r - gap - 0.2, py), 0.4, 0.15, "N1")
        # a via's HOLE 0.22 from a track
        + _via((via_x, via_y), 0.3, 0.15, "N2")
        + _seg((via_x + 0.075 + gap + w / 2, via_y - 0.5),
               (via_x + 0.075 + gap + w / 2, via_y + 0.5), w, "N1"))
    text = pcb.read_text()
    # J1-4's land shrunk to 1.05 mm, so copper can come 0.22 from its 1.0 mm hole
    # without meeting the land first (the annular ring it then breaks is not under test)
    i = text.index('(pad "4" thru_hole circle')
    j = text.index("(size 1.7 1.7)", i)
    text = text[:j] + "(size 1.05 1.05)" + text[j + len("(size 1.7 1.7)"):]
    pcb.write_text(text[:text.rstrip().rfind(")")] + copper + ")\n")
    drc = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False).report
    errors = _hole_errors(drc)

    def hit(*needles):
        return [e for e in errors if all(any(i.startswith(n) for i in e["items"])
                                         for n in needles)]
    # the dogbone and the via-hole-to-track pair pass at 0.20 ...
    assert not [e for e in errors if any(i.startswith(("Via [N0]", "Track [N0]", "Via [N2]"))
                                         for i in e["items"])], errors
    # ... while both PTH-hole cases fail the rule for a component hole
    track = hit("Track [N1]", "PTH pad 4")
    via = hit("Via [N1]", "PTH pad 4")
    assert track and via, errors
    for e in track + via:
        assert e["actual"] == pytest.approx(gap, abs=2e-4)
        assert "rule 'pad_hole_to_track' clearance 0.2800 mm" in e["rule"]
