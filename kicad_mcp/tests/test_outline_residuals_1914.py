"""SR-1914 — residuals of the requested-outline check (SR-1899).

1. A board the BUILD placed inside a requested outline, whose parts collide
   (pads shorted / drawn courtyards overlapping), is not ``ok`` — it is a
   board of shorts (rp2040_min at 60 x 30: 12 overlaps, DRC 17
   ``shorting_items``), reported exactly like copper off the board. An overlap
   of the placer's spacing envelopes that KiCad DRC accepts stays a warning,
   and a hand-positioned board is never judged by the placer's model.
2. ``placement="global"`` arranges connectors on the board's edges too,
   instead of keeping its own one-column strip (61 pads off a 64 x 36 board),
   and hands a requested outline it cannot legalize inside to the cascade.
3. An explicit ``edge=`` / ``edge_connector`` faces a horizontal receptacle's
   mouth OFF the board (it faced the pads outward — the mouth inward).
4. A polygon outline is checked exactly: a notch narrower than a pad, between
   the pad's corners, was missed by the corner-in-polygon test.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

import kicad_mcp.tools.authoring as tools_authoring
import kicad_mcp.tools.placement as tools_placement
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board, placer_config
from kicad_mcp.authoring.pcb.footprint_registry import catalog_entry
from kicad_mcp.authoring.pcb.outline_fit import (
    apply_placement_verdict,
    check_outline_fit,
    placement_collisions,
)
from kicad_mcp.authoring.pcb.placer_constraints import _orient_pads_outward
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests._pads_only_footprint import PADS_ONLY_0603_KEY, pads_only_library_0603

_RP2040 = Path(__file__).resolve().parent / "fixtures" / "placement_1899" / "rp2040_min.json"
_USB = "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"
_EDGES = ("left", "right", "top", "bottom")
# An outline rp2040_min does not fit (SR-2828: it fits 56 x 30 DRC-clean now).
_TIGHT = (52, 28)
_OUT = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}


@pytest.fixture(scope="module", autouse=True)
def _pads_only_footprint(tmp_path_factory):
    """SR-2085: a library pass-through 0603 with no courtyard — the catalog
    ``"0603"`` carries one now, so "KiCad has nothing to compare" needs this."""
    with pads_only_library_0603(tmp_path_factory.mktemp("pads_only_1914")):
        yield


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


def _rp2040(size=None) -> dict:
    spec = json.loads(_RP2040.read_text())
    if size is not None:
        spec["board"]["size_mm"] = list(size)
    return spec


def _overlapping_by_hand() -> dict:
    """Two 0603s whose courtyards overlap, positioned by the spec."""
    return {
        "board": {"layers": 2, "size_mm": [20, 20]},
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "0603", "pcb_at_mm": [10, 10]},
            {"ref": "R2", "value": "1k", "footprint": "0603", "pcb_at_mm": [10.6, 10]},
        ],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}],
    }


# --- 1. overlaps inside a requested outline are not ok ------------------------

def test_a_placed_board_that_overlaps_inside_its_outline_is_not_ok(tmp_path):
    # 52 x 28: at 60 x 30 the only pad short was U1 on the top-edge USB-C, which
    # SR-2083 fixed; since SR-2828 (an SMD pass-through's envelope is its drawn
    # courtyard, not that + 0.275 mm a side) rp2040_min places DRC-clean down to
    # 56 x 30, and 52 x 28 is the first size that still shorts pads.
    res = build_pcb(_rp2040(_TIGHT), tmp_path / "b.kicad_pcb", place_board=True)
    n = res["placement"]["courtyard_overlaps"]
    assert n >= 1 and res["placement"]["legal"] is False
    assert res["ok"] is False and res["outline_ok"] is False
    fit = res["outline_fit"]
    assert fit["severity"] == "error"
    assert fit["placement_courtyard_overlaps"] == n
    assert len(fit["placement_overlap_refs"]) == n
    hits = fit["placement_collisions"]
    assert hits and {h["kind"] for h in hits} <= {"pads_short", "courtyards_overlap"}
    shorts = [h for h in hits if h["kind"] == "pads_short"]
    assert shorts and all(h["pads"] for h in shorts)
    assert f"{n} courtyard overlap" in res["reason"] and "52 x 28" in res["reason"]
    assert "shorted pads" in res["reason"] and "/".join(shorts[0]["refs"]) in res["reason"]
    assert any("PLACEMENT IS NOT LEGAL" in w for w in res["warnings"])
    assert (tmp_path / "b.kicad_pcb").exists(), "the board is still written"


def _two_0603(dx: float, nets=True, footprint="0603") -> tuple:
    spec = {
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": footprint, "pcb_at_mm": [10, 10]},
            {"ref": "R2", "value": "1k", "footprint": footprint, "pcb_at_mm": [10 + dx, 10]},
        ],
        "nets": ([{"name": "A", "nodes": [["R1", "2"]]},
                  {"name": "B", "nodes": [["R2", "1"]]}] if nets else []),
    }
    c = parse_spec(spec)
    score = {"violations": {"courtyard_overlaps": [
        {"kind": "courtyard_overlap", "refs": ["R1", "R2"], "detail": "", "value": 0.3}],
        "off_board_parts": []}}
    return c, score


def _fit():
    return {"ok": True, "severity": None, "outline_mm": [0, 0, 20, 20],
            "pads_off_board": 0, "refs_pads_off_board": []}


def _envelopes_overlapping_by(overlap: float, footprint: str) -> tuple:
    """Two 0603s side by side, spacing envelopes (pad union + 0.25 mm)
    overlapping by ``overlap`` mm — 0.5 - ``overlap`` of air between the pads."""
    r1 = _two_0603(0.0, footprint=footprint)[0].parts[0]
    x0, _y0, x1, _y1 = geom.courtyard_rect_world(r1, at=(0, 0), rot_deg=0)
    dx = (x1 - x0) - overlap
    pad_x1 = max(ctr[0] + sz[0] / 2 for _n, ctr, sz in catalog_entry(r1)["pads"])
    assert dx - 2 * pad_x1 == pytest.approx(0.5 - overlap)
    return _two_0603(dx, footprint=footprint)


def test_spacing_envelopes_touching_is_a_warning_not_a_failure():
    """Two courtyard-less 0603s whose DERIVED envelopes (pad union + 0.25 mm)
    overlap with 0.3 mm of air between their pads: no courtyard is written to
    the file, the pads clear — KiCad passes it, so ``ok`` must not fail on it."""
    c, score = _envelopes_overlapping_by(0.2, PADS_ONLY_0603_KEY)
    assert placement_collisions(c.parts, c.nets, [["R1", "R2"]]) == []
    fit = _fit()
    apply_placement_verdict(fit, score, c.parts, c.nets)
    assert fit["ok"] is False and fit["severity"] == "warning"
    assert fit["placement_courtyard_overlaps"] == 1
    assert fit["placement_overlap_refs"] == [["R1", "R2"]]
    assert fit["placement_collisions"] == []


def test_catalog_envelopes_overlapping_is_a_courtyard_overlap_and_fails():
    """SR-2085: the catalog ``"0603"`` at the same pitch. Its envelope IS the
    courtyard on the board, so the 0.2 mm is a KiCad ``courtyards_overlap``
    and the build is not ``ok`` — as it is for two library footprints."""
    c, score = _envelopes_overlapping_by(0.2, "0603")
    hits = placement_collisions(c.parts, c.nets, [["R1", "R2"]])
    assert hits == [{"refs": ["R1", "R2"], "kind": "courtyards_overlap"}]
    fit = _fit()
    apply_placement_verdict(fit, score, c.parts, c.nets)
    assert fit["ok"] is False and fit["severity"] == "error"
    assert fit["placement_collisions"] == hits


@pytest.mark.parametrize("overlap, hit", [(0.02, True), (0.005, False), (0.0, False)])
def test_catalog_courtyards_use_kicads_own_threshold(overlap, hit):
    """KiCad reports two courtyards from 0.01 mm of interpenetration (SR-2032);
    boxes that only touch are legal."""
    c, _score = _envelopes_overlapping_by(overlap, "0603")
    assert bool(placement_collisions(c.parts, c.nets, [["R1", "R2"]])) is hit


def test_pads_of_different_nets_interpenetrating_is_a_collision():
    c, score = _two_0603(1.4)       # R1 pad 2 lands on R2 pad 1
    hits = placement_collisions(c.parts, c.nets, [["R1", "R2"]])
    assert [h["kind"] for h in hits] == ["pads_short"] and ["2", "1"] in hits[0]["pads"]
    fit = _fit()
    apply_placement_verdict(fit, score, c.parts, c.nets)
    assert fit["severity"] == "error" and fit["placement_collisions"] == hits


def _kinds(hits) -> list:
    return [h["kind"] for h in hits]


def test_pads_of_one_net_or_of_no_net_overlapping_are_not_a_short():
    """Not a short — and, since SR-2009, not nothing either: these used to come
    back ``[]``, which is how two pad-only parts on one point were ``legal``.
    They do not fail the build (:func:`apply_placement_verdict` keeps to the
    two kinds above); they are what ``placement.legal`` and the labels read."""
    fp = PADS_ONLY_0603_KEY                         # no courtyard for KiCad to compare
    c, _score = _two_0603(1.4, nets=False, footprint=fp)        # no nets at all
    assert _kinds(placement_collisions(c.parts, c.nets, [["R1", "R2"]])) == ["pads_clearance"]
    # one pad netted, the other not: KiCad calls that ``clearance``, not a short
    c, _score = _two_0603(1.4, footprint=fp)
    assert _kinds(placement_collisions(c.parts, c.nets[:1], [["R1", "R2"]])) == [
        "pads_clearance"]

    def same_net(footprint):
        return parse_spec({
            "parts": [
                {"ref": "R1", "value": "1k", "footprint": footprint, "pcb_at_mm": [10, 10]},
                {"ref": "R2", "value": "1k", "footprint": footprint, "pcb_at_mm": [11.4, 10]}],
            "nets": [{"name": "A", "nodes": [["R1", "2"], ["R2", "1"]]}]})

    c = same_net(fp)
    assert _kinds(placement_collisions(c.parts, c.nets, [["R1", "R2"]])) == ["pads_overlap"]
    fit = _fit()
    apply_placement_verdict(fit, _two_0603(1.4)[1], c.parts, c.nets)
    assert fit["placement_collisions"] == [] and fit["severity"] == "warning"
    # SR-2085: the catalog family draws its courtyard, so each of the three is a
    # ``courtyards_overlap`` KiCad reports — and that one does fail the build.
    c, _score = _two_0603(1.4, nets=False)
    assert _kinds(placement_collisions(c.parts, c.nets, [["R1", "R2"]])) == ["courtyards_overlap"]
    c, _score = _two_0603(1.4)
    assert _kinds(placement_collisions(c.parts, c.nets[:1], [["R1", "R2"]])) == [
        "courtyards_overlap"]
    c = same_net("0603")
    assert _kinds(placement_collisions(c.parts, c.nets, [["R1", "R2"]])) == ["courtyards_overlap"]
    fit = _fit()
    apply_placement_verdict(fit, _two_0603(1.4)[1], c.parts, c.nets)
    assert _kinds(fit["placement_collisions"]) == ["courtyards_overlap"]
    assert fit["severity"] == "error"


def _soic_and_cap(cap_at) -> tuple:
    spec = {
        "parts": [
            {"ref": "U1", "value": "x", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
             "pcb_at_mm": [0, 0]},
            {"ref": "C1", "value": "100n", "footprint": "Capacitor_SMD:C_0402_1005Metric",
             "pcb_at_mm": list(cap_at)}],
        "nets": [{"name": "A", "nodes": [["U1", "1"]]}, {"name": "B", "nodes": [["C1", "1"]]}]}
    try:
        return parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")


def test_a_drawn_courtyard_is_compared_as_an_outline_not_a_bounding_box():
    """A stock SOIC courtyard is plus-shaped. A cap in its corner notch is
    inside the courtyard's BOUNDING BOX and outside the courtyard — KiCad
    passes it (measured: 2 corpus builds failed on the bbox, DRC clean)."""
    c = _soic_and_cap((3.2, 3.0))
    u1, c1 = c.parts
    rects = geom.library_courtyard_rects(u1, 0.0)
    assert rects is not None and len(rects) == 3
    bx0, by0 = min(r[0] for r in rects), min(r[1] for r in rects)
    bx1, by1 = max(r[2] for r in rects), max(r[3] for r in rects)
    cap = geom.library_courtyard_rects(c1, 0.0)[0]
    cap = (cap[0] + 3.2, cap[1] + 3.0, cap[2] + 3.2, cap[3] + 3.0)
    assert geom.aabb_overlap_area((bx0, by0, bx1, by1), cap) > 0.1      # in the bbox
    assert placement_collisions(c.parts, c.nets, [["U1", "C1"]]) == []  # not in the courtyard
    # into the body end of the courtyard: a real overlap, pads still clear
    c = _soic_and_cap((0.0, 2.9))
    assert placement_collisions(c.parts, c.nets, [["U1", "C1"]]) == [
        {"refs": ["U1", "C1"], "kind": "courtyards_overlap"}]


@pytest.mark.parametrize("rot", (0.0, 90.0, 180.0, 270.0))
def test_library_courtyard_rects_cover_the_drawn_outline(rot):
    u1 = _soic_and_cap((9, 9)).parts[0]
    rects = geom.library_courtyard_rects(u1, rot)
    area = sum((r[2] - r[0]) * (r[3] - r[1]) for r in rects)
    assert area == pytest.approx(7.4 * 4.92 + 2 * 4.4 * 0.24, abs=1e-6)
    assert geom.library_courtyard_rects(u1, 45.0) is None             # not exact ⇒ not judged
    pad_only = parse_spec({"parts": [{"ref": "R1", "value": "1",
                                      "footprint": PADS_ONLY_0603_KEY}],
                           "nets": []}).parts[0]
    assert geom.library_courtyard_rects(pad_only, rot) is None        # nothing in the file
    # SR-2085: a catalog footprint carries the one rectangle the emitter writes —
    # the placer's envelope at this rotation.
    catalog = parse_spec({"parts": [{"ref": "R1", "value": "1", "footprint": "0603"}],
                          "nets": []}).parts[0]
    assert geom.library_courtyard_rects(catalog, rot) == [
        pytest.approx(geom.courtyard_offset_rect(catalog, rot_deg=rot))]
    assert geom.library_courtyard_rects(catalog, 45.0) is None


def test_parts_on_opposite_sides_do_not_short_through_the_board():
    c, _score = _two_0603(1.4)
    from dataclasses import replace
    parts = [c.parts[0], replace(c.parts[1], layer="B.Cu")]
    assert placement_collisions(parts, c.nets, [["R1", "R2"]]) == []


def test_no_placer_verdict_changes_nothing():
    c, _score = _two_0603(1.4)
    fit = _fit()
    apply_placement_verdict(fit, None, c.parts, c.nets)
    assert fit == _fit()


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_the_overlap_verdict_is_a_real_drc_short(tmp_path):
    """The reason ``ok`` may fail on the placer's word: KiCad agrees."""
    res = build_pcb(_rp2040(_TIGHT), tmp_path / "b.kicad_pcb", place_board=True)
    assert res["ok"] is False
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), res["path"]], capture_output=True, check=False)
    kinds = Counter(v["type"] for v in json.loads(rep.read_text())["violations"])
    assert kinds["shorting_items"] + kinds["courtyards_overlap"] >= 1, kinds


def test_the_auto_placed_default_is_judged_the_same_way(tmp_path):
    """SR-1794: no positions ⇒ the build places the board itself."""
    res = build_pcb(_rp2040(_TIGHT), tmp_path / "b.kicad_pcb")
    assert res["placement"]["auto_placed"]
    assert res["placement"]["courtyard_overlaps"] >= 1
    assert res["ok"] is False and "courtyard overlap" in res["reason"]
    assert res["outline_fit"]["placement_collisions"]


def test_a_hand_positioned_overlap_is_not_judged_by_the_placer_model(tmp_path):
    """Nothing was placed by the build ⇒ no placer verdict ⇒ ``ok`` stays the
    emitter's (pads on the board). KiCad DRC is the judge of a hand layout."""
    for mode in (None, False):
        res = build_pcb(_overlapping_by_hand(), tmp_path / f"b{mode}.kicad_pcb",
                        place_board=mode)
        assert "placement" not in res
        assert res["ok"] is True and res["outline_ok"] is True
        assert "placement_courtyard_overlaps" not in res["outline_fit"]


def test_a_legal_placed_board_keeps_ok_and_has_no_overlap_keys(tmp_path):
    res = build_pcb(_rp2040((64, 36)), tmp_path / "b.kicad_pcb", place_board=True)
    assert res["ok"] is True and res["outline_ok"] is True
    assert res["placement"]["legal"] is True and "reason" not in res
    assert "placement_courtyard_overlaps" not in res["outline_fit"]


def test_overlaps_without_a_requested_outline_do_not_fail_ok(tmp_path, monkeypatch):
    """The rule is about a REQUESTED outline; a free outline keeps its shape."""
    spec = _rp2040()
    res = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=True)
    assert res["ok"] is True and "outline_fit" not in res


def test_build_project_carries_the_overlap_verdict(tmp_path):
    res = build_project(_rp2040(_TIGHT), tmp_path / "p", project_name="p",
                        schematic=False, place_board=True)
    assert res["ok"] is False and res["outline_ok"] is False
    assert "courtyard overlap" in res["reason"]


def test_mcp_build_pcb_seam(tmp_path):
    res = _fn(tools_authoring.build_pcb)(_rp2040(_TIGHT), str(tmp_path / "b.kicad_pcb"),
                                         place_board=True)
    assert res["ok"] is False and "courtyard overlap" in res["reason"]
    assert res["outline_fit"]["placement_courtyard_overlaps"] >= 1


def test_mcp_build_project_seam(tmp_path):
    res = _fn(tools_authoring.build_project)(
        _rp2040(_TIGHT), str(tmp_path / "p"), project_name="p", place_board=True)
    assert res["ok"] is False and res["outline_ok"] is False
    assert "courtyard overlap" in res["reason"]


def test_mcp_place_board_seam(tmp_path):
    res = _fn(tools_placement.place_board)(_rp2040(_TIGHT), str(tmp_path / "b.kicad_pcb"))
    n = res["board_score"]["summary"]["courtyard_overlaps"]
    assert n >= 1
    assert res["ok"] is False and res["outline_ok"] is False
    assert res["outline_fit"]["placement_courtyard_overlaps"] == n
    assert "courtyard overlap" in res["reason"]
    assert any("PLACEMENT IS NOT LEGAL" in w for w in res["warnings"])


def test_mcp_place_board_seam_on_a_board_that_fits(tmp_path):
    res = _fn(tools_placement.place_board)(_rp2040((64, 36)), str(tmp_path / "b.kicad_pcb"))
    assert res["ok"] is True and res["outline_ok"] is True and "reason" not in res
    assert not any("PLACEMENT IS NOT LEGAL" in w for w in res.get("warnings", []))


# --- 2. the global placer puts connectors on the edges ------------------------

def test_global_rp2040_min_fits_the_requested_64_by_36(tmp_path):
    res = build_pcb(_rp2040((64, 36)), tmp_path / "b.kicad_pcb", place_board=True,
                    placer=placer_config("global"))
    assert res["outline_fit"]["pads_off_board"] == 0          # was 61
    assert res["placement"]["courtyard_overlaps"] == 0
    assert res["ok"] is True and res["outline_ok"] is True
    arr = res["placement"]["connector_arrangement"]
    assert arr["mode"] == "edges" and arr["fits"] is True
    assert len(set(arr["edges"].values())) >= 3
    # 64 x 36 is too tight for the relaxation's spread: said, not hidden
    gp = res["placement"]["global_place"]
    assert gp["fell_back_to"] == "cascade" and gp["global_lex_tuple"][1] >= 1


def _assert_connectors_on_edges(circuit, placed, w, h):
    by = {p.ref: p for p in circuit.parts}
    edges = placed.report["connector_arrangement"]["edges"]
    for ref, edge in edges.items():
        x0, y0, x1, y1 = geom.courtyard_rect_world(
            by[ref], at=placed.positions[ref], rot_deg=placed.rotations[ref])
        assert x0 >= 0 and y0 >= 0 and x1 <= w and y1 <= h, ref
        gap = {"left": x0, "top": y0, "right": w - x1, "bottom": h - y1}[edge]
        assert gap <= 1.0, (ref, edge, gap)
    assert _pads_outward_mm(by["J1"], placed.rotations["J1"], edges["J1"]) < -1.0


def test_global_rp2040_min_connectors_are_on_the_edges_and_the_usb_faces_out():
    circuit = parse_spec(_rp2040((64, 36)))
    placed = place_board(circuit, config=placer_config("global"))
    _assert_connectors_on_edges(circuit, placed, 64, 36)


def test_global_relaxation_itself_places_around_edge_connectors():
    """80 x 50 has room: the force-directed arm keeps the board (no fallback),
    with the connectors on the edges and nothing overlapping or off it."""
    circuit = parse_spec(_rp2040((80, 50)))
    placed = place_board(circuit, config=placer_config("global"))
    assert "fell_back_to" not in placed.report["global_place"]
    assert placed.report["global_place"]["enabled"] is True
    assert placed.score.lex_tuple()[:3] == (0, 0, 0)
    assert len(set(placed.report["connector_arrangement"]["edges"].values())) >= 3
    _assert_connectors_on_edges(circuit, placed, 80, 50)
    for p in circuit.parts:
        x0, y0, x1, y1 = geom.courtyard_rect_world(
            p, at=placed.positions[p.ref], rot_deg=placed.rotations[p.ref])
        assert x0 >= 0 and y0 >= 0 and x1 <= 80 and y1 <= 50, p.ref


def test_global_free_outline_is_not_one_long_column():
    """No requested outline: the column made a 38 x 130 mm board with two
    connectors off its edge."""
    placed = place_board(parse_spec(_rp2040()), config=placer_config("global"))
    x0, y0, x1, y1 = placed.outline_bbox
    assert max(x1 - x0, y1 - y0) < 75, (x1 - x0, y1 - y0)
    assert placed.score.lex_tuple() == (0, 0, 0, 0)
    assert "fell_back_to" not in placed.report["global_place"]


def test_global_mcp_place_board_seam(tmp_path):
    res = _fn(tools_placement.place_board)(_rp2040((64, 36)), str(tmp_path / "b.kicad_pcb"),
                                           placement="global")
    assert res["ok"] is True and res["outline_ok"] is True
    assert res["report"]["connector_arrangement"]["fits"] is True


def test_global_keeps_its_column_when_the_column_fits():
    """A board the column already serves is untouched (no plan, same poses)."""
    spec = {
        "board": {"layers": 2, "size_mm": [40, 30]},
        "parts": [
            {"ref": "J1", "value": "IN", "role": "connector",
             "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"},
            {"ref": "R1", "value": "1k", "footprint": "0603"},
            {"ref": "R2", "value": "1k", "footprint": "0603"},
        ],
        "nets": [{"name": "A", "nodes": [["J1", "1"], ["R1", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["J1", "3"], ["R2", "2"]]}],
    }
    placed = place_board(parse_spec(spec), config=placer_config("global"))
    assert "connector_arrangement" not in placed.report
    assert placed.score.lex_tuple()[:3] == (0, 0, 0)


# --- 3. explicit edge= faces a horizontal receptacle's mouth off the board ----

def _pads_outward_mm(part, rot, edge) -> float:
    """Pad centroid, measured from the courtyard centre, along the edge's
    outward normal. A horizontal receptacle's pads are at its BACK, so this is
    negative when the mouth faces off the board."""
    pts = geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot)
    x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=rot)
    cx = sum(p[0] for p in pts.values()) / len(pts) - (x0 + x1) / 2
    cy = sum(p[1] for p in pts.values()) / len(pts) - (y0 + y1) / 2
    nx, ny = _OUT[edge]
    return cx * nx + cy * ny


@pytest.mark.parametrize("edge", _EDGES)
def test_explicit_edge_faces_the_usb_mouth_off_the_board(edge):
    usb = next(p for p in parse_spec(_rp2040()).parts if p.ref == "J1")
    assert usb.footprint == _USB
    rot = _orient_pads_outward(usb, edge)
    assert _pads_outward_mm(usb, rot, edge) < -1.0, (edge, rot)   # was +2.28


@pytest.mark.parametrize("edge", _EDGES)
def test_explicit_edge_usb_end_to_end(edge, tmp_path):
    """Through the spec: ``edge=`` pins J1 flush on that edge, pads inboard."""
    spec = _rp2040((80, 60))
    for p in spec["parts"]:
        if p["ref"] == "J1":
            p["edge"] = edge
    circuit = parse_spec(spec)
    placed = place_board(circuit)
    j1 = next(p for p in circuit.parts if p.ref == "J1")
    assert _pads_outward_mm(j1, placed.rotations["J1"], edge) < -1.0
    x0, y0, x1, y1 = geom.courtyard_rect_world(
        j1, at=placed.positions["J1"], rot_deg=placed.rotations["J1"])
    gap = {"left": x0, "top": y0, "right": 80 - x1, "bottom": 60 - y1}[edge]
    assert 0.0 <= gap <= 1.0, gap


@pytest.mark.parametrize("fp", [
    "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical",
    "Connector_PinHeader_2.54mm:PinHeader_1x20_P2.54mm_Vertical",
    "Connector_PinHeader_2.54mm:PinHeader_2x05_P2.54mm_Vertical",
])
@pytest.mark.parametrize("edge", _EDGES)
def test_explicit_edge_on_a_symmetric_header_is_unchanged(fp, edge):
    """Pin order along the edge must not flip for a part with no mating side:
    the rotation is the pre-SR-1914 one (pad centroid, from the ORIGIN, outward)."""
    spec = {"parts": [{"ref": "J1", "value": "H", "footprint": fp}], "nets": []}
    try:
        part = parse_spec(spec).parts[0]
    except Exception:                                   # footprint not in this catalog
        pytest.skip(f"{fp} not registered")
    horiz = edge in ("top", "bottom")
    base = 0.0
    for rot in (0.0, 90.0):
        x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=rot)
        if ((x1 - x0) >= (y1 - y0)) if horiz else ((y1 - y0) >= (x1 - x0)):
            base = rot
            break
    nx, ny = _OUT[edge]

    def dot(rot):
        pts = geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot)
        return (sum(p[0] for p in pts.values()) * nx
                + sum(p[1] for p in pts.values()) * ny) / len(pts)

    want = base + 180.0 if dot(base + 180.0) > dot(base) + 1e-9 else base
    assert _orient_pads_outward(part, edge) == want % 360.0


# --- 4. a polygon outline is checked exactly ---------------------------------

def _notched(notch_x0, notch_x1, depth=3.0):
    """20 x 20 board with a slot cut in from the top edge."""
    return [[0, 0], [notch_x0, 0], [notch_x0, depth], [notch_x1, depth],
            [notch_x1, 0], [20, 0], [20, 20], [0, 20]]


def _wide_pad_spec(at) -> dict:
    return {
        "board": {"layers": 2},
        "parts": [{"ref": "C1", "value": "10u", "footprint": "1206", "pcb_at_mm": list(at),
                   "rotation_deg": 90}],
        "nets": [],
    }


def test_a_notch_narrower_than_a_pad_is_not_missed():
    """A 0.3 mm slot through a pad, between its corners and clear of its
    centre: every corner (and the centre) is on the board, the pad is cut."""
    part = parse_spec(_wide_pad_spec((10, 2.5))).parts[0]
    # rotated 90: pads at y = 1.0 and 4.0, each 1.8 wide (x 9.1 … 10.9)
    poly = _notched(10.4, 10.7)                      # slot from the top edge to y = 3
    fit = check_outline_fit([part], (0, 0, 20, 20), poly)
    assert fit["ok"] is False
    row = fit["parts"][0]
    assert row["ref"] == "C1" and row["finding"] == "pad_over_edge"
    assert len(row["pads_over_edge"]) == 1 and row["pads_off_board"] == []
    assert row["sides"] == {}                        # inside the bbox: a polygon-only finding
    from kicad_mcp.authoring.pcb.outline_fit import outline_fit_warnings
    assert any("cut-in of the outline polygon" in w for w in outline_fit_warnings(fit))
    # the same part clear of the slot is clean
    clear = parse_spec(_wide_pad_spec((10, 10))).parts[0]
    assert check_outline_fit([clear], (0, 0, 20, 20), poly)["ok"] is True


def test_a_polygon_corner_poking_into_a_courtyard_is_caught():
    """A concave corner inside the courtyard, all four courtyard corners on the
    board (an L-board's inner corner under the part)."""
    part = parse_spec(_wide_pad_spec((10, 10))).parts[0]
    x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(10, 10), rot_deg=90)
    # a thin sliver cut from the right edge to the middle of the courtyard
    ym = (y0 + y1) / 2
    poly = [[0, 0], [20, 0], [20, ym - 0.05], [(x0 + x1) / 2, ym - 0.05],
            [(x0 + x1) / 2, ym + 0.05], [20, ym + 0.05], [20, 20], [0, 20]]
    fit = check_outline_fit([part], (0, 0, 20, 20), poly)
    assert fit["ok"] is False and fit["parts"][0]["ref"] == "C1"


def test_a_part_flush_inside_a_polygon_is_still_clean():
    """Exactness must not turn 'touching the edge' into 'over the edge'."""
    part = parse_spec(_wide_pad_spec((10, 10))).parts[0]
    x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(10, 10), rot_deg=90)
    poly = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    assert check_outline_fit([part], (x0, y0, x1, y1), poly)["ok"] is True
    # and a rectangle given as a polygon agrees with the same rectangle as a bbox
    spec_poly = [[0, 0], [20, 0], [20, 20], [0, 20]]
    assert check_outline_fit([part], (0, 0, 20, 20), spec_poly) == \
        check_outline_fit([part], (0, 0, 20, 20), None)


def test_polygon_outline_end_to_end_through_build_pcb(tmp_path):
    spec = _wide_pad_spec((10, 2.5))
    spec["board"]["outline_polygon"] = _notched(10.4, 10.7)
    res = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=False)
    assert res["outline_ok"] is False and res["ok"] is True      # over the edge, not off it
    assert res["outline_fit"]["parts"][0]["ref"] == "C1"
    assert res["outline_fit"]["pads_over_edge"] == 1


def test_global_config_alias_matches_the_flag():
    """``placer_config("global")`` is what the MCP seam passes."""
    assert isinstance(placer_config("global"), BoardPlacerConfig)
    assert placer_config("global").global_place is True
