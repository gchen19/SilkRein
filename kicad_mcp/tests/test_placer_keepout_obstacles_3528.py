"""SR-3528 — the board placer keeps parts out of rule areas that bar footprints.

SR-3557 made ``check_placement`` report a part in a footprint's own "no
footprints" rule area; the placer still put one there (the fixture module with
12 or 24 loose parts: one part 2.0 mm inside ``no_parts``). The user's ruling:
real per-side obstacles in the legalizer, the snap repair and the refine score.

The fixture is SR-3557's (``fixtures/footprint_keepouts_3528``): ``Module`` draws
``no_parts`` on F.Cu and ``no_parts_both`` on F.Cu + B.Cu, and two areas that
allow footprints. Where an area lands is computed here from the library's
numbers (``_world`` of the SR-3557 test file: SR-3511's board-frame transform, the
back-side mirror included), never read back from the code under test.

The oracle for "is a part in an area" is ``check_placement`` on the emitted
board, which SR-3557 matched to kicad-cli 10.0.4; ``test_kicad_agrees`` re-takes
it with KiCad's own DRC on a CLI that checks keep-outs.
"""
from __future__ import annotations

import warnings
from pathlib import Path

import pytest
from silkroute.layout.authoring.pcb import footprint_geom as geom
from silkroute.layout.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from silkroute.layout.authoring.pcb.board_score import score_board
from silkroute.layout.authoring.pcb.keepout_field import KeepoutField, library_areas
from silkroute.layout.authoring.pcb.placement_check import check_placement
from silkroute.layout.authoring.pcb.placer_keepouts import (
    LegalizeKeepouts,
    keepout_field,
    placed_intrusions,
    resolve_intrusions,
    snap_blocker,
)
from silkroute.layout.authoring.pcb.placer_legalize import (
    _legalize,
    _snap_to_grid_keeping_courtyards,
)

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.cli import KiCadCli

from . import test_footprint_keepouts_3528 as fx

AREAS = fx.AREAS


@pytest.fixture(autouse=True)
def _own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(fx.FIXTURE / "lib"))


def _part(ref, name="Probe", **kw) -> dict:
    return {"ref": ref, "value": "X", "footprint": f"Keep3528:{name}", **kw}


def _spec(n: int, *, module: dict | None = None, extra: dict | None = None) -> dict:
    """The module and ``n`` loose two-pad parts on two nets (SR-3557's demo)."""
    refs = ["U1"] + [f"R{i}" for i in range(1, n + 1)]
    return {"parts": [_part("U1", "Module", **(module or {}))]
                     + [_part(r) for r in refs[1:]],
            "nets": [{"name": "A", "nodes": [[r, "1"] for r in refs]},
                     {"name": "B", "nodes": [[r, "2"] for r in refs]}],
            **(extra or {})}


def _circuit(spec: dict):
    """The parsed circuit, its library footprints registered in the catalog."""
    return parse_spec(spec)


def _area_rect(name: str, at=(0.0, 0.0)) -> tuple:
    x0, y0, x1, y1 = AREAS[name][0]
    return (x0 + at[0], y0 + at[1], x1 + at[0], y1 + at[1])


def _in_area(rect, area) -> bool:
    return (min(rect[2], area[2]) - max(rect[0], area[0]) > 1e-6
            and min(rect[3], area[3]) - max(rect[1], area[1]) > 1e-6)


def _rect(circuit_parts, ref, pos, rot=0.0):
    part = next(p for p in circuit_parts if p.ref == ref)
    return geom.courtyard_rect_world(part, at=pos, rot_deg=rot)


# --- the areas, from catalog geometry ---------------------------------------

def test_library_areas_are_the_footprint_barring_ones_only():
    c = _circuit(_spec(1))
    areas = {a.name: a for a in library_areas(c.parts[0].footprint)}
    assert set(areas) == {"no_parts", "no_parts_both"}       # not no_pour / no_tracks
    assert areas["no_parts"].sides == frozenset("F")
    assert areas["no_parts_both"].sides == frozenset("FB")
    assert library_areas(c.parts[1].footprint) == ()
    assert keepout_field([c.parts[1]], None) is None          # nothing to do: no field


@pytest.mark.parametrize("module", sorted(fx.MODULES))
def test_areas_follow_the_owner_pose_and_side(module):
    """Front, front at 30°, back at 90°: each area's corners are where the
    board-frame transform puts them, and a back-side owner's F.Cu area bars
    the BACK."""
    x, y, rot, side = fx.MODULES[module]
    c = _circuit({"parts": [_part(module, "Module", layer=f"{side}.Cu")], "nets": []})
    field = KeepoutField(c.parts)
    got = {ob.name: ob for ob in field.obstacles(
        {module: c.parts[0]}, {module: (x, y)}, {module: rot})}
    for name in ("no_parts", "no_parts_both"):
        want, layers = fx._area_on_board(module, name)
        corners = sorted({(round(px, 5), round(py, 5))
                          for piece in got[name].pieces
                          for px, py in (piece.poly or (
                              (piece.box[0], piece.box[1]), (piece.box[2], piece.box[1]),
                              (piece.box[2], piece.box[3]), (piece.box[0], piece.box[3])))})
        assert corners == sorted((round(px, 5), round(py, 5)) for px, py in want)
        assert got[name].sides == {ly[0] for ly in layers}


def test_an_area_bars_only_its_side_and_never_its_owner():
    c = _circuit({"parts": [_part("U1", "Module"), _part("Pa"), _part("Pb", layer="B.Cu"),
                            _part("Pc"), _part("Pd", layer="B.Cu"), _part("Pe")],
                  "nets": []})
    by_ref = {p.ref: p for p in c.parts}
    pos = {"U1": (40.0, 40.0), "Pa": (48.0, 38.0), "Pb": (48.0, 38.0),
           "Pc": (32.0, 41.0), "Pd": (32.0, 41.0), "Pe": (38.5, 32.0)}
    rows = KeepoutField(c.parts).intrusions(by_ref, pos, {})
    assert [(r["ref"], r["keepout"], r["side"]) for r in rows] == [
        ("Pa", "no_parts", "F"),            # Pb is under it on the back: clear
        ("Pc", "no_parts_both", "F"), ("Pd", "no_parts_both", "B")]
    # U1's own courtyard reaches 1 mm into its no_parts_both: never a row.
    assert all(r["ref"] != "U1" for r in rows)


# --- (1) the legalizer -------------------------------------------------------

def _legalize_pair(fixed, probe_at=(48.0, 38.5)):
    c = _circuit(_spec(1))
    by_ref = {p.ref: p for p in c.parts}
    pos = {"U1": (40.0, 40.0), "R1": probe_at}
    half = {r: geom._envelope_half_extents(p, 0.0, 0.25) for r, p in by_ref.items()}
    field = KeepoutField(c.parts)
    _legalize(c.parts, pos, half, BoardPlacerConfig(), fixed=frozenset(fixed),
              keepouts=LegalizeKeepouts(field, by_ref, {}, None))
    return c, field, by_ref, pos


def test_legalizer_pushes_a_part_out_of_a_held_owners_area():
    c, field, by_ref, pos = _legalize_pair({"U1"})
    assert pos["U1"] == (40.0, 40.0)
    assert not field.intrusions(by_ref, pos, {})
    assert not _in_area(_rect(c.parts, "R1", pos["R1"]), _area_rect("no_parts", pos["U1"]))


def test_legalizer_moves_the_owner_when_the_part_is_held():
    """The area moves with its owner: a held part pushes the module away."""
    _c, field, by_ref, pos = _legalize_pair({"R1"})
    assert pos["R1"] == (48.0, 38.5) and pos["U1"] != (40.0, 40.0)
    assert not field.intrusions(by_ref, pos, {})


def test_legalizer_shares_the_push_between_two_free_parts():
    _c, field, by_ref, pos = _legalize_pair(())
    assert pos["U1"] != (40.0, 40.0) and pos["R1"] != (48.0, 38.5)
    assert not field.intrusions(by_ref, pos, {})


def test_legalizer_without_keepouts_leaves_the_part_in_the_area():
    """The control: the same call without the obstacles is the old behaviour."""
    c = _circuit(_spec(1))
    by_ref = {p.ref: p for p in c.parts}
    pos = {"U1": (40.0, 40.0), "R1": (48.0, 38.5)}
    half = {r: geom._envelope_half_extents(p, 0.0, 0.25) for r, p in by_ref.items()}
    _legalize(c.parts, pos, half, BoardPlacerConfig(), fixed=frozenset({"U1"}))
    assert pos["R1"] == (48.0, 38.5)
    assert KeepoutField(c.parts).intrusions(by_ref, pos, {})


def test_a_back_side_part_is_not_pushed_by_a_front_only_area():
    c = _circuit({"parts": [_part("U1", "Module"), _part("R1", layer="B.Cu")], "nets": []})
    by_ref = {p.ref: p for p in c.parts}
    pos = {"U1": (40.0, 40.0), "R1": (48.0, 38.5)}          # under no_parts (F.Cu)
    half = {r: geom._envelope_half_extents(p, 0.0, 0.25) for r, p in by_ref.items()}
    field = KeepoutField(c.parts)
    _legalize(c.parts, pos, half, BoardPlacerConfig(), fixed=frozenset({"U1"}),
              keepouts=LegalizeKeepouts(field, by_ref, {}, None))
    assert pos["R1"] == (48.0, 38.5)
    pos["R1"] = (32.0, 41.0)                                # under no_parts_both (F+B)
    _legalize(c.parts, pos, half, BoardPlacerConfig(), fixed=frozenset({"U1"}),
              keepouts=LegalizeKeepouts(field, by_ref, {}, None))
    assert pos["R1"] != (32.0, 41.0) and not field.intrusions(by_ref, pos, {})


# --- (2) the grid snap --------------------------------------------------------

def test_snap_repair_step_does_not_land_in_an_area():
    """Two probes the snap rounds into each other beside ``no_parts``: the
    courtyard repair may not step one of them into the area."""
    c = _circuit(_spec(2))
    by_ref = {p.ref: p for p in c.parts}
    rot: dict = {}
    # R1 against the area's right edge (courtyard x 51..54), R2 right of R1 and
    # 0.2 mm into it after the snap; only R1 may step, and it lay to the left.
    before = {"U1": (40.0, 40.0), "R1": (52.5, 38.5), "R2": (55.52, 38.5)}
    after = {"U1": (40.0, 40.0), "R1": (52.5, 38.5), "R2": (55.3, 38.5)}
    free = dict(after)
    _snap_to_grid_keeping_courtyards(c.parts, before, free, rot, 0.5, {"R1"},
                                     two_pad=True, shallow_two_pad=True)
    assert free["R1"][0] < 52.5                      # control: it steps left, into the area
    assert KeepoutField(c.parts).intrusions(by_ref, free, rot)
    held = dict(after)
    field = KeepoutField(c.parts)
    _snap_to_grid_keeping_courtyards(
        c.parts, before, held, rot, 0.5, {"R1"}, two_pad=True, shallow_two_pad=True,
        blocked=snap_blocker(field, by_ref, held, rot))
    assert not field.intrusions(by_ref, held, rot)


def test_a_part_the_snap_rounded_into_an_area_steps_out_on_the_grid():
    c = _circuit(_spec(1))
    by_ref = {p.ref: p for p in c.parts}
    pos = {"U1": (40.0, 40.0), "R1": (52.5, 38.5)}          # courtyard x 51.0: touching
    field = KeepoutField(c.parts)
    assert resolve_intrusions(field, by_ref, pos, {}, pinned=frozenset(), step=0.5) is None
    pos["R1"] = (52.0, 38.5)                                # rounded 0.5 mm in
    done = resolve_intrusions(field, by_ref, pos, {}, pinned=frozenset({"U1"}), step=0.5)
    assert done["moved"] == {"R1": [0.5, 0.0]} and done["unresolved"] == []
    assert [r["ref"] for r in done["cleared"]] == ["R1"]
    assert pos["R1"] == (52.5, 38.5)


def test_the_guard_moves_the_owner_when_the_intruder_is_held():
    c = _circuit(_spec(1))
    by_ref = {p.ref: p for p in c.parts}
    pos = {"U1": (40.0, 40.0), "R1": (52.0, 38.5)}
    field = KeepoutField(c.parts)
    done = resolve_intrusions(field, by_ref, pos, {}, pinned=frozenset({"R1"}), step=0.5)
    assert list(done["moved"]) == ["U1"] and done["unresolved"] == []
    assert pos["R1"] == (52.0, 38.5) and not field.intrusions(by_ref, pos, {})


def test_the_guard_says_what_it_could_not_clear():
    c = _circuit(_spec(1))
    by_ref = {p.ref: p for p in c.parts}
    pos = {"U1": (40.0, 40.0), "R1": (48.0, 38.5)}
    done = resolve_intrusions(KeepoutField(c.parts), by_ref, pos, {},
                              pinned=frozenset({"U1", "R1"}), step=0.5)
    assert done["moved"] == {} and done["cleared"] == []
    assert [(r["ref"], r["keepout_of"], r["keepout"], r["depth_mm"])
            for r in done["unresolved"]] == [("R1", "U1", "no_parts", 2.0)]
    assert pos == {"U1": (40.0, 40.0), "R1": (48.0, 38.5)}


# --- (3) the score the refine reads ------------------------------------------

def test_score_counts_an_intrusion_in_the_courtyard_tier():
    c = _circuit(_spec(1))
    outline = (20.0, 20.0, 70.0, 60.0)
    clear = score_board(c.parts, {"U1": (40.0, 40.0), "R1": (56.0, 38.5)}, {}, outline)
    assert clear.lex_tuple() == (0, 0, 0, 0) and clear.footprints_in_keepout == []
    assert "footprints_in_keepout" not in clear.to_dict()["summary"]      # shape kept
    inside = score_board(c.parts, {"U1": (40.0, 40.0), "R1": (48.0, 38.5)}, {}, outline)
    assert inside.lex_tuple() == (0, 1, 0, 0)
    assert inside.courtyard_overlaps == []                   # a row there is a pair of parts
    [v] = inside.footprints_in_keepout
    assert (v.kind, v.refs, v.value) == ("footprint_in_keepout", ["R1", "U1"], 2.0)
    assert inside.to_dict()["summary"]["footprints_in_keepout"] == 1
    assert inside.acceptance_key() > clear.acceptance_key()
    back = score_board(c.parts, {"U1": (40.0, 40.0), "R1": (48.0, 38.5)}, {}, outline,
                       back_refs={"R1"})
    assert back.lex_tuple() == (0, 0, 0, 0)                  # F.Cu area, part on the back


@pytest.mark.parametrize("n", [6, 12, 24])
def test_refine_keeps_parts_out(n):
    c = _circuit(_spec(n))
    placed = place_board(c, refine=True)
    assert placed.score.footprints_in_keepout == []
    assert placed.report["refine"]["enabled"] is True
    assert placed_intrusions(placed.apply_to(c)) == []


# --- the whole placer --------------------------------------------------------

def _build(spec, tmp_path: Path, name="b", **kw):
    out = tmp_path / f"{name}.kicad_pcb"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = build_pcb(spec, out, **kw)
    return res, out, check_placement(out, run_drc=False)


@pytest.mark.parametrize("n", [6, 12, 24])
def test_build_pcb_places_no_part_in_the_modules_areas(n, tmp_path):
    """SR-3557's measurement, now clean: 12 and 24 loose parts put R1 2.0 mm
    inside ``no_parts`` before this change."""
    res, _out, check = _build(_spec(n), tmp_path)
    assert check["footprints_in_keepout"] == []
    assert check["counts"]["courtyard_overlaps"] == 0
    assert res["placement"]["legal"] is True
    assert "footprints_in_keepout" not in res["placement"]


def test_build_pcb_on_a_requested_outline(tmp_path):
    res, _out, check = _build(
        _spec(24, extra={"board": {"size_mm": [60.0, 40.0], "layers": 2}}), tmp_path)
    assert check["footprints_in_keepout"] == []
    assert check["counts"]["courtyard_overlaps"] == 0 and check["counts"]["outside_outline"] == 0
    assert res["placement"]["legal"] is True


def test_a_board_level_area_is_an_obstacle_too(tmp_path):
    """``board.keepouts`` with ``footprints: "not_allowed"``: the placer did not
    read it either (four parts inside before this change)."""
    refs = [f"R{i}" for i in range(1, 13)]
    spec = {"parts": [_part(r) for r in refs],
            "nets": [{"name": "A", "nodes": [[r, "1"] for r in refs]},
                     {"name": "B", "nodes": [[r, "2"] for r in refs]}],
            "board": {"size_mm": [30.0, 20.0], "layers": 2, "keepouts": [
                {"name": "nofp", "rect_mm": [0, 0, 14, 9], "footprints": "not_allowed",
                 "tracks": "allowed", "vias": "allowed", "copperpour": "allowed"}]}}
    res, _out, check = _build(spec, tmp_path)
    assert check["footprints_in_keepout"] == []
    assert check["counts"]["courtyard_overlaps"] == 0 and check["counts"]["outside_outline"] == 0
    assert res["placement"]["legal"] is True


def test_a_board_level_area_on_a_fitted_outline_is_not_recentred_away(tmp_path):
    """No ``size_mm``: the build recentres a placed floorplan on the sheet, which
    moves the parts and not a board-level area. With such an area the build does
    not recentre, so the parts stay where the placer cleared them. The area
    sits on the middle of the A4 sheet, where a recentre lands the parts."""
    refs = [f"R{i}" for i in range(1, 13)]
    spec = {"parts": [_part(r) for r in refs],
            "nets": [{"name": "A", "nodes": [[r, "1"] for r in refs]},
                     {"name": "B", "nodes": [[r, "2"] for r in refs]}],
            "board": {"layers": 2, "keepouts": [
                {"name": "nofp", "rect_mm": [128, 90, 168, 120], "footprints": "not_allowed",
                 "tracks": "allowed", "vias": "allowed", "copperpour": "allowed"}]}}
    res, _out, check = _build(spec, tmp_path)
    assert check["footprints_in_keepout"] == []
    assert check["counts"]["courtyard_overlaps"] == 0
    assert res["placement"]["legal"] is True


def test_no_legal_placement_is_a_named_refusal(tmp_path):
    """The module and a part inside its ``no_parts``, both held where the spec
    put them: the placer cannot clear it, and says so three ways."""
    spec = _spec(8, module={"pcb_at_mm": [40.0, 40.0]})
    spec["parts"][1]["pcb_at_mm"] = [48.0, 38.5]
    out = tmp_path / "held.kicad_pcb"
    with pytest.warns(UserWarning, match="footprint keep-out: UNRESOLVED"):
        res = build_pcb(spec, out)
    placement = res["placement"]
    row = {"ref": "R1", "keepout": "no_parts", "keepout_of": "U1", "side": "F",
           "depth_mm": 2.0}
    assert placement["legal"] is False
    assert placement["footprints_in_keepout"] == [row]
    assert placement["footprint_keepouts"]["unresolved"] == [row]
    assert placement["board_score"]["summary"]["footprints_in_keepout"] == 1
    [note] = [w for w in res["warnings"] if w.startswith("footprint keep-out: UNRESOLVED")]
    assert "R1 in U1 'no_parts' (2 mm)" in note
    # … and the rest of the board is still kept out of both areas.
    rows = check_placement(out, run_drc=False)["footprints_in_keepout"]
    assert [(r["ref"], r["keepout"]) for r in rows] == [("R1", "no_parts")]


def test_a_circuit_with_no_area_has_no_field_and_no_report_key(tmp_path):
    refs = [f"R{i}" for i in range(1, 9)]
    spec = {"parts": [_part(r) for r in refs],
            "nets": [{"name": "A", "nodes": [[r, "1"] for r in refs]}]}
    c = _circuit(spec)
    assert keepout_field(c.parts, c.board) is None
    placed = place_board(c)
    assert "footprint_keepouts" not in placed.report
    assert "footprints_in_keepout" not in placed.score.to_dict()["summary"]


# --- KiCad's own verdict ------------------------------------------------------

@fx.needs_cli
@pytest.mark.parametrize("n", [12, 24])
def test_kicad_agrees(n, tmp_path):
    """kicad-cli 10.0.4 ``items_not_allowed`` names no footprint on the placed
    board (10.0.0 checks no keep-out flag, so it cannot say: ``KICAD_BIN``
    picks a CLI that does)."""
    cli = KiCadCli()
    if cli.version().startswith(fx._KEEPOUT_BLIND_CLI):
        pytest.skip(f"kicad-cli {cli.version()} checks no keep-out flag (SR-769)")
    _res, out, _check = _build(_spec(n), tmp_path)
    rows = cli.drc(out, report_path=tmp_path / "drc.json",
                   schematic_parity=False).report["violations"]
    assert [v for v in rows if v["type"] == "items_not_allowed"
            and v["items"][0]["description"].startswith("Footprint")] == []
    assert [v for v in rows if v["type"] == "courtyards_overlap"] == []
