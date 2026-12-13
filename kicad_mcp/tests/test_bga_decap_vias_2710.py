"""SR-2710 — a back-side decoupler under a BGA keeps off the other balls' escape
via sites, and ``report_bga_escape`` sees it.

Before: on the three SR-2549 fixtures 4 / 14 / 5 of the caps
``backside_decouplers`` put under U1 had a pad on the via site (the dogbone
cell centre, or the ball for a via-in-pad row) of a ball of another net — and
``report_bga_escape`` judged every site against U1's own lands only, so it
still said the field escapes. Now the placer reserves the report's own sites
(:func:`bga_escape.spec_via_sites`) and the report judges a site against every
other part's pad in the field: on a board placed the old way it names the cap
pad that blocks the ball.

Board-only builds, a few seconds each.
"""
from __future__ import annotations

import json
import warnings
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb import bga_escape as be
from kicad_mcp.authoring.pcb import decap_underside as du
from kicad_mcp.authoring.pcb.placement_board import (
    _FALLBACK_CLASS,
    _rotated_size,
    read_placed_board,
)

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
FIXTURES = ("bga100_stm32f103", "bga216_stm32f429_sdram", "ufbga81_stm32u073_hdi")


def _stock() -> bool:
    from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
    return resolve_library_footprint_path(
        "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm")[0] is not None


pytestmark = pytest.mark.skipif(not _stock(), reason="KiCad stock footprints not installed")


def _spec(name: str) -> dict:
    spec = json.loads((_FX / f"{name}.spec.json").read_text())
    spec["board"]["backside_decouplers"] = True
    return spec


def _build(spec: dict, out: Path, name: str) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = pb.build_project(spec, out, project_name=name, schematic=False)
    assert res["ok"], res.get("error")
    return res


def _sites_taken(pcb, spec: dict, refs) -> dict[str, list[str]]:
    """On the SAVED board: for each cap in ``refs``, the U1 balls of another
    net whose via site (the report's, computed WITHOUT the caps) a cap pad
    takes. Independent of the placer's own bookkeeping."""
    board = read_placed_board(pcb)
    floors, _ = be._board_floors(board.path)
    classes = {n: dict(_FALLBACK_CLASS, **c) for n, c in board.classes.items()}
    arr = next(a for a in be._arrays_from_board(board) if a.ref == "U1")
    blind = be._Array(arr.ref, arr.footprint, arr.side, arr.at, arr.balls, arr.to_world)
    planes = sorted({ly for z in board.pours for ly in z["layers"] if ly not in ("F.Cu", "B.Cu")})
    part = be._part(blind, classes, floors, spec["board"].get("fab_profile"),
                    list(board.copper_layers), planes, board.poured_nets(),
                    Counter(p.net for p in board.pads if p.net))
    by_num = {b.num: b for b in arr.balls}
    need = {board.parts[r].ref for r in refs}
    sites = [s for r in part["rows"] if (s := be._row_site(r, by_num[r["pad"]], set())) is not None]
    u1 = board.parts["U1"]
    out = {}
    for ref in sorted(need):
        lands = []
        for p in board.parts[ref].pads:
            w, h = _rotated_size(p.rect[2] - p.rect[0], p.rect[3] - p.rect[1], -u1.rot)
            lands.append(be.Ball(p.name, u1.to_local(*p.at), (w, h), False, p.net,
                                 str(board.net_class(p.net).get("name", "Default"))))
        hit = be.site_conflicts(sites, lands, classes, floors)
        if hit:
            out[ref] = [s.ball.num for s, _b in hit]
    return out


@pytest.mark.parametrize("name", FIXTURES)
def test_no_backside_cap_takes_another_balls_via_site(name, tmp_path):
    spec = _spec(name)
    res = _build(spec, tmp_path, name)
    under = res["placement"]["decouplers_under"]
    placed = under["placed_refs"]
    assert len(placed) >= 5, under
    assert _sites_taken(res["files"]["pcb"], spec, placed) == {}
    # every placed cap names the via each pad connects through
    for ref, row in placed.items():
        vias = row["vias"]
        assert vias["supply"]["ball"] == row["ball"], (ref, vias)
        assert vias["supply"]["site_local"] is not None, (ref, vias)
        assert vias["ground"]["net"] == "GND", (ref, vias)
    # the report on the built board: the caps are seen, and they cost no ball
    # its via (the verdict is the one the board has without them)
    rep = be.report_bga_escape(res["files"]["pcb"], spec=spec)
    u1 = next(p for p in rep["parts"] if p["ref"] == "U1")
    assert {s.partition(".")[0] for s in u1["field_pads_seen"]} >= set(placed)
    assert "blocked" not in u1["by_method"], u1["by_method"]


def test_the_report_sees_a_cap_on_a_via_site(tmp_path, monkeypatch):
    """The placer as it was (no sites reserved): the report now says which
    balls lose their via, and to which cap pad."""
    name = "bga100_stm32f103"
    spec = _spec(name)
    monkeypatch.setattr(du, "_via_sites", lambda *a, **k: {})
    res = _build(spec, tmp_path, name)
    placed = res["placement"]["decouplers_under"]["placed_refs"]
    taken = _sites_taken(res["files"]["pcb"], spec, placed)
    assert taken, "the old placement put no cap on a via site — the fixture moved"
    rep = be.report_bga_escape(res["files"]["pcb"], spec=spec)
    u1 = next(p for p in rep["parts"] if p["ref"] == "U1")
    assert u1["verdict"] == "blocked"
    against = set()
    for row in u1["rows"]:
        if row["method"] == "blocked":
            for m in ("dogbone", "via_in_pad"):
                b = row[m].get("binding") or {}
                against.add(str(b.get("against", "")).partition(".")[0])
    assert against & set(taken), (against, taken)


def test_a_via_on_a_cap_pad_of_another_net_is_a_short(tmp_path):
    """``via_site_checker`` (the fanout's legality check) sees the caps too."""
    name = "bga216_stm32f429_sdram"
    spec = _spec(name)
    res = _build(spec, tmp_path, name)
    pcb = res["files"]["pcb"]
    board = read_placed_board(pcb)
    check, _arrays = be.via_site_checker(pcb, board=board)
    named = []
    for ref in sorted(res["placement"]["decouplers_under"]["placed_refs"]):
        pad = next(p for p in board.parts[ref].pads if p.net == "GND")
        got = check("U1", "+3V3", pad.at[0], pad.at[1], 0.3, 0.15)
        assert got["fits"] is False, (pad.name, got)
        named.append(got["pad"] == pad.name)
    # a GND pad right under a GND ball is named as that ball; the rest by the cap
    assert any(named), named


def test_spec_via_sites_match_the_board_report(tmp_path):
    """The placer's sites (from the spec) are the built board's report's sites."""
    name = "ufbga81_stm32u073_hdi"
    spec = _spec(name)
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec
    sites = be.spec_via_sites(parse_spec(spec))["U1"]["sites"]
    res = _build(spec, tmp_path, name)
    rep = be.report_bga_escape(res["files"]["pcb"], spec=spec)
    rows = {r["pad"]: r for r in next(p for p in rep["parts"] if p["ref"] == "U1")["rows"]}
    assert len(sites) >= 20
    for s in sites:
        row = rows[s.ball.num]
        want = row["at_local"] if row["method"] == "via_in_pad" else row["dogbone"]["site_local"]
        assert row["method"] == s.method, s
        assert list(s.at) == pytest.approx(want, abs=1e-3), s
