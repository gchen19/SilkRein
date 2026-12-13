"""SR-2564 — a decoupler declared for a BGA ball: its distance is reported, and
it can be put on B.Cu under the ball.

Before: on the three SR-2549 fixtures every VDD cap landed 4-24 mm from the ball
its ``decouples`` names, on F.Cu, and was listed in ``decouplers_snapped``;
``check_placement`` said nothing. Now the placement report and
``check_placement`` carry the measured distance, a cap past the bound
(``decoupler_far_mm``, 3 mm) is in ``decouplers_far`` and a build warning
instead of ``decouplers_snapped``, and ``board.backside_decouplers`` (or a cap's
own ``"layer": "B.Cu"``) puts the cap under its ball on the back.

Board-only builds, about a second each.
"""
from __future__ import annotations

import json
import math
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb.decap_underside import plan_under, wanted_caps
from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.authoring.pcb.placement_check import check_placement
from kicad_mcp.authoring.pcb.placer_anchor_geom import _infer_decouples
from kicad_mcp.authoring.pcb.placer_types import BoardPlacerConfig
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
FIXTURES = ("bga100_stm32f103", "bga216_stm32f429_sdram", "ufbga81_stm32u073_hdi")


def _stock() -> bool:
    from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
    return resolve_library_footprint_path(
        "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm")[0] is not None


pytestmark = pytest.mark.skipif(not _stock(), reason="KiCad stock footprints not installed")


def _spec(name: str) -> dict:
    return json.loads((_FX / f"{name}.spec.json").read_text())


def _u1_caps(spec: dict) -> dict[str, str]:
    return {p["ref"]: p["decouples"] for p in spec["parts"]
            if str(p.get("decouples", "")).startswith("U1.")}


def _build(spec: dict, out: Path, name: str) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = pb.build_project(spec, out, project_name=name, schematic=False)
    assert res["ok"], res.get("error")
    return res


def _ball_distance(board, cap_ref: str, target: str) -> tuple[float, str]:
    """Cap pad on the ball's net to the ball, on the SAVED board."""
    ic_ref, _, ball = target.partition(".")
    b = next(p for p in board.parts[ic_ref].pads if p.num == ball)
    cap = board.parts[cap_ref]
    return min(math.dist(p.at, b.at) for p in cap.pads if p.net == b.net), cap.side


def test_a_far_decoupler_is_reported_far_not_snapped(tmp_path):
    """The headline: bga216's 19 VDD caps sat 13-24 mm out and were all
    listed as snapped."""
    name = "bga216_stm32f429_sdram"
    spec = _spec(name)
    res = _build(spec, tmp_path, name)
    pl = res["placement"]
    caps = _u1_caps(spec)
    assert len(caps) == 19
    assert pl["decoupler_far_bound_mm"] == 3.0
    for ref, target in caps.items():
        row = pl["decoupler_distances"][ref]
        assert row["to"] == target and row["layer"] == "F.Cu"
        assert row["distance_mm"] > 3.0, (ref, row)
        assert ref in pl["decouplers_far"] and ref not in pl["decouplers_snapped"]
    assert any(w.startswith("decouplers_far: ") for w in res["warnings"])
    # the placer's number is the board's number
    board = read_placed_board(res["files"]["pcb"])
    for ref, target in caps.items():
        d, _side = _ball_distance(board, ref, target)
        assert d == pytest.approx(pl["decoupler_distances"][ref]["distance_mm"], abs=1e-3)


def test_check_placement_surfaces_the_far_decouplers(tmp_path):
    name = "ufbga81_stm32u073_hdi"
    spec = _spec(name)
    res = _build(spec, tmp_path, name)
    chk = check_placement(res["files"]["pcb"], spec=spec, run_drc=False)
    dec = chk["decouplers"]
    assert set(dec["far"]) >= set(_u1_caps(spec))
    assert chk["counts"]["decouplers_far"] == len(dec["far"])
    assert chk["warnings"] >= len(dec["far"])
    # without the spec there is nothing declared to measure against
    assert "decouplers" not in check_placement(res["files"]["pcb"], run_drc=False)


@pytest.mark.parametrize("name", FIXTURES)
def test_backside_decouplers_land_under_their_ball(name, tmp_path):
    spec = _spec(name)
    spec["board"]["backside_decouplers"] = True
    res = _build(spec, tmp_path, name)
    pl = res["placement"]
    caps = _u1_caps(spec)
    under = pl["decouplers_under"]
    # SR-2709: the caps the spec leaves undeclared (VDDA, bulk) are inferred onto
    # U1's balls and asked for too; every DECLARED cap must land, and only an
    # inferred one may be unfit (a 0603/0805 bulk cap that does not fit) —
    # SR-2710: or a declared one whose every pose takes another ball's escape
    # via site (bga216's C18, on L8 between three more +3V3 caps).
    inferred = {r for r, v in (pl.get("decouples_inferred") or {}).items()
                if v.startswith("U1.")}
    assert under["requested"] == len(caps) + len(inferred), under
    blocked = {r for r, why in under["unfit"].items() if "escape via site" in why}
    assert set(caps) - blocked <= set(under["placed_refs"]), under
    assert len(set(caps) & blocked) <= 1, under["unfit"]
    assert set(under["unfit"]) <= inferred | blocked, under["unfit"]
    board = read_placed_board(res["files"]["pcb"])
    u1 = board.parts["U1"]
    pitch = max(wanted_caps(parse_spec(spec), BoardPlacerConfig(backside_decouplers=True)).values())
    dist = {}
    for ref, target in caps.items():
        if ref in blocked:
            continue
        d, side = dist[ref] = _ball_distance(board, ref, target)
        assert side == "B", ref
        # was 4.0-23.6 mm on F.Cu; three pitches on each axis since SR-2710
        assert d <= 3 * pitch * math.sqrt(2) + 1e-3, (ref, d)
        # inside the BGA's own footprint
        cx, cy = u1.to_local(*board.parts[ref].at)
        x0, y0, x1, y1 = u1.courtyard_local
        assert x0 <= cx <= x1 and y0 <= cy <= y1
    chk = check_placement(res["files"]["pcb"], spec=spec, run_drc=False)
    assert chk["counts"]["courtyard_overlaps"] == 0, chk["courtyard_overlaps"]
    assert chk["counts"]["pad_conflicts"] == 0, chk["pad_conflicts"]
    # a cap past the 3 mm bound (bga216's C19 at 3.39, under the ball's
    # neighbour's neighbour) is still reported far — on B.Cu, under the array
    far = set(chk["decouplers"]["far"]) & set(dist)
    assert far == {r for r, (d, _s) in dist.items() if d > 3.0}, (far, dist)
    assert len(far) <= 1, far


def test_one_cap_can_ask_for_the_back_itself(tmp_path):
    """``"layer": "B.Cu"`` on one cap moves that cap only; a B.Cu cap on a
    part that is not an area array (the SDRAM's TSOP) is left alone."""
    name = "bga216_stm32f429_sdram"
    spec = _spec(name)
    by = {p["ref"]: p for p in spec["parts"]}
    by["C6"]["layer"] = "B.Cu"
    sdram_cap = next(r for r, p in by.items() if str(p.get("decouples", "")).startswith("U4."))
    by[sdram_cap]["layer"] = "B.Cu"
    c = parse_spec(spec)
    assert wanted_caps(c, BoardPlacerConfig()) == {"C6": pytest.approx(0.8)}
    res = _build(spec, tmp_path, name)
    assert set(res["placement"]["decouplers_under"]["placed_refs"]) == {"C6"}
    d, side = _ball_distance(read_placed_board(res["files"]["pcb"]), "C6", "U1.F4")
    assert side == "B" and d <= 2.0


def test_a_cap_with_no_room_is_reported_unfit():
    """Forty caps on one ball: the ones that do not fit within two pitches are
    named, not stacked."""
    spec = _spec("bga100_stm32f103")
    tmpl = next(p for p in spec["parts"] if p["ref"] == "C1")
    vdd = next(n for n in spec["nets"] if ["C1", "1"] in n["nodes"] or ["C1", "2"] in n["nodes"])
    gnd = next(n for n in spec["nets"] if n is not vdd and (
        ["C1", "1"] in n["nodes"] or ["C1", "2"] in n["nodes"]))
    cap_pad = "1" if ["C1", "1"] in vdd["nodes"] else "2"
    for k in range(40):
        ref = f"C{900 + k}"
        spec["parts"].append({**tmpl, "ref": ref})
        vdd["nodes"].append([ref, cap_pad])
        gnd["nodes"].append([ref, "2" if cap_pad == "1" else "1"])
    c = parse_spec(spec)
    want = wanted_caps(c, BoardPlacerConfig(backside_decouplers=True))
    poses, unfit = plan_under(c, want)
    assert poses and unfit
    assert len(poses) + len(unfit) == len(want)
    assert all("no room under U1" in why for why in unfit.values())


def test_an_off_axis_array_keeps_its_caps_on_top():
    """The offsets are planned in the IC's frame at a quarter turn; an IC the
    cascade leaves at 45 degrees gets a normal placement of the WHOLE circuit
    and every planned cap named in ``unfit``."""
    from kicad_mcp.authoring.pcb.decap_underside import place_with_underside
    from kicad_mcp.authoring.pcb.placer_types import BoardPlacement
    c = parse_spec(_spec("bga100_stm32f103"))
    calls: list[int] = []

    def place(circ):
        calls.append(len(circ.parts))
        return BoardPlacement(positions={p.ref: (0.0, 0.0) for p in circ.parts},
                              rotations={"U1": 45.0}, outline_bbox=(0, 0, 1, 1),
                              score=None, report={})

    pl = place_with_underside(c, BoardPlacerConfig(backside_decouplers=True), None, place)
    caps = set(_u1_caps(_spec("bga100_stm32f103")))
    # SR-2709: the inferred caps on U1's balls are planned under it as well.
    caps |= {r for r, v in _infer_decouples(list(c.parts), c.nets, None).items()
             if v.startswith("U1.")}
    # The first pass places the circuit without the caps that were PLANNED under
    # U1; an inferred bulk cap may find no room there (SR-2828: caps are spaced by
    # the courtyard KiCad grades), so it can stay in that pass.
    assert len(calls) == 2 and calls[1] == len(c.parts)
    assert len(c.parts) - len(caps) <= calls[0] < len(c.parts)
    under = pl.report["decouplers_under"]
    assert under["placed"] == 0 and set(under["unfit"]) == caps
    assert not pl.backside_refs
