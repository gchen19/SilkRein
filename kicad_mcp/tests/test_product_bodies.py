"""What surrounds a board in the solve (``silkroute.em.openems.bodies``) and the
mesh it needs: the spec, the refusals, the walls' mesh lines, the vias' lines."""
from __future__ import annotations

import inspect
import math
from pathlib import Path

import numpy as np
import pytest
from silkroute.em.openems.bodies import (
    MATERIALS,
    add_bodies,
    bodies_digest,
    bodies_from_enclosure,
    parse_bodies,
    resolve_material,
)
from silkroute.em.openems.mesh import add_outer_lines, pin_vias

BBOX, Z = (0.0, 0.0, 40.0, 20.0), (0.0, 1.6)
F0 = 2.45e9


def parse(*bodies):
    return parse_bodies(list(bodies), board_bbox_mm=BBOX, z_board_mm=Z, f_hz=F0)


class Csx:
    """Records what is drawn."""

    def __init__(self):
        self.drawn = []

    def _prop(self, name, **kw):
        outer = self

        class Prop:
            def AddBox(self, start, stop, priority=0):
                outer.drawn.append((name, kw, "box", start, stop, priority))

            def AddCylinder(self, start, stop, radius, priority=0):
                outer.drawn.append((name, kw, "cyl", start, radius, priority))
        return Prop()

    def AddMaterial(self, name, **kw):
        return self._prop(name, **kw)

    def AddMetal(self, name):
        return self._prop(name)


class Mesh:
    def __init__(self, **lines):
        self.lines = {k: list(v) for k, v in lines.items()}

    def GetLines(self, ax):
        return np.array(sorted(self.lines[ax]))

    def AddLine(self, ax, v):
        self.lines[ax] = sorted([*self.lines[ax], *np.atleast_1d(v)])


def draw(*bodies):
    csx = Csx()
    return csx, add_bodies(csx, list(bodies), board_bbox_mm=BBOX, z_board_mm=Z, f_hz=F0)


def test_z_is_measured_from_the_named_side_of_the_board():
    over, under = parse({"x_mm": [0, 5], "y_mm": [0, 5], "z_mm": [1, 3], "material": "abs"},
                        {"x_mm": [0, 5], "y_mm": [0, 5], "z_mm": [-5, -1], "z_ref": "bottom",
                         "material": "battery"})
    assert over["z"] == pytest.approx((2.6, 4.6))
    assert under["z"] == pytest.approx((-5.0, -1.0))


def test_loss_tangent_becomes_the_conductivity_that_gives_it():
    m = resolve_material({"eps_r": 3.0, "tan_delta": 0.01}, F0)
    assert m["sigma_s_per_m"] == pytest.approx(
        2 * math.pi * F0 * 8.854187817e-12 * 3.0 * 0.01)
    tissue = resolve_material("tissue", F0)          # IEEE 1528 at 2450 MHz
    assert (tissue["eps_r"], tissue["sigma_s_per_m"]) == (39.2, 1.8)


_BOX = {"x_mm": [0, 1], "y_mm": [0, 1], "z_mm": [1, 2]}


@pytest.mark.parametrize(("body", "says"), [
    ({"shape": "box", "x_mm": [0, 1], "y_mm": [0, 1], "z_mm": [1, 2], "materiel": "abs"},
     "materiel"),
    ({**_BOX, "material": {"eps_r": 3.0, "loss_tangent": 0.02}}, "loss_tangent"),
    ({**_BOX, "material": {"eps_r": 3.0, "tan_delta": 0.02, "sigma_s_per_m": 0.1}}, "not both"),
    ({**_BOX, "material": {"eps_r": math.nan}}, "eps_r"),
    ({**_BOX, "material": {"eps_r": None}}, "eps_r"),
    ({**_BOX, "x_mm": [0, math.inf], "material": "abs"}, "finite"),
    ({"shape": "housing", "material": "abs", "gap_top_mm": -3}, "gap_top_mm"),
    ({"shape": "housing", "material": "abs", "gap_bottom_mm": math.nan}, "gap_bottom_mm"),
    ({"shape": "housing", "material": "abs", "wall_mm": None}, "wall_mm"),
    ({"shape": "cylinder", "material": "abs", "center_mm": [1, math.nan], "diameter_mm": 3,
      "z_mm": [1, 2]}, "center_mm"),
    ({"shape": "blob", "material": "abs"}, "shape"),
    ({"x_mm": [1, 0], "y_mm": [0, 1], "z_mm": [1, 2], "material": "abs"}, "lo < hi"),
    ({"x_mm": [0, 1], "y_mm": [0, 1], "z_mm": [1, 2], "material": "unobtainium"}, "unknown"),
    ({"x_mm": [0, 1], "y_mm": [0, 1], "z_mm": [1, 2]}, "material"),
    ({"x_mm": [0, 1], "y_mm": [0, 1], "z_mm": [1, 2], "material": {"tan_delta": 0.1}}, "eps_r"),
    ({"shape": "housing", "material": "abs", "open_faces": ["lid"]}, "lid"),
    ({"shape": "housing", "material": "abs", "wall_mm": 0}, "wall_mm"),
])
def test_a_bad_body_is_refused_by_name(body, says):
    with pytest.raises(ValueError, match=says):
        parse(body)


def test_a_housing_is_six_walls_around_the_board_that_do_not_overlap():
    walls = parse({"shape": "housing", "material": "abs", "wall_mm": 2, "gap_xy_mm": 1,
                   "gap_top_mm": 3, "gap_bottom_mm": 1})
    vol = sum(math.prod(w[a][1] - w[a][0] for a in "xyz") for w in walls)
    inner = 42.0 * 22.0 * 5.6
    assert vol == pytest.approx(46.0 * 26.0 * 9.6 - inner)
    assert len(parse({"shape": "housing", "material": "abs", "open_faces": ["top"]})) == 5


def test_a_window_takes_its_own_volume_out_of_the_wall():
    h = {"shape": "housing", "material": "metal", "wall_mm": 2, "gap_xy_mm": 1,
         "gap_top_mm": 3, "gap_bottom_mm": 1}
    volume = lambda ws: sum(math.prod(w[a][1] - w[a][0] for a in "xyz") for w in ws)  # noqa: E731
    cut = parse({**h, "windows": [{"face": "x_max", "along_mm": [5, 14], "z_mm": [0, 2]}]})
    assert volume(parse(h)) - volume(cut) == pytest.approx(2 * 9 * 2)
    with pytest.raises(ValueError, match="cuts no wall"):
        parse({**h, "windows": [{"face": "x_max", "along_mm": [500, 510]}]})


def test_metal_through_the_board_is_a_short_unless_it_is_meant():
    shield = {"x_mm": [1, 5], "y_mm": [1, 5], "z_mm": [-1, 2], "material": "metal"}
    with pytest.raises(ValueError, match="touches_board"):
        draw(shield)
    csx, _ = draw({**shield, "touches_board": True})
    assert csx.drawn[0][-1] < 0
    # plastic over the whole board (potting) is allowed and loses to the laminate
    potted, _ = draw({"x_mm": [-1, 41], "y_mm": [-1, 21], "z_mm": [-3, 3], "material": "silicone"})
    assert potted.drawn[0][-1] < 0


def test_the_first_of_two_overlapping_dielectrics_wins():
    pytest.importorskip("CSXCAD")
    hand = {"x_mm": [42, 48], "y_mm": [5, 16], "z_mm": [2, 7], "material": "tissue"}
    wall = {"x_mm": [40, 50], "y_mm": [3, 18], "z_mm": [1, 8], "material": "abs"}
    clip = {"x_mm": [60, 61], "y_mm": [3, 18], "z_mm": [1, 8], "material": "abs"}
    for bodies, eps in (([wall, hand], 2.8), ([clip, hand, wall], 39.2)):
        prep, _ = meshed(bodies)              # its engine owns the geometry: keep it
        won = prep["model"].csx.GetPropertyByCoordPriority([45, 10, 6])
        assert won.GetMaterialProperty("epsilon") == pytest.approx(eps, abs=1.0)


def test_both_faces_of_a_thin_wall_are_on_the_mesh_at_a_coarse_cell():
    # A 1.5 mm wall 0.5 mm out lost both faces when lines were kept a cell apart.
    _, rep = draw({"shape": "housing", "material": "abs", "wall_mm": 1.5, "gap_xy_mm": 0.5})
    model = type("M", (), {"board_bbox_mm": BBOX, "body_extent_mm": rep.extent,
                           "body_lines_mm": rep.lines})
    mesh = Mesh(x=np.arange(0, 40.1, 0.8), y=np.arange(0, 20.1, 0.8))
    clear = add_outer_lines(mesh, model, 0.1)
    assert {40.5, 42.0, -0.5, -2.0} <= set(np.round(mesh.GetLines("x"), 6))
    assert clear["x"] == (-2.0, 42.0)


def test_a_via_between_two_mesh_lines_gets_one_and_is_counted():
    barrels = [(1.5, 19.5, 0.175), (5.0, 5.0, 0.3)]
    lines = {"x": [1.0, 1.325, 1.675, 2.0, 5.1], "y": [4.9, 19.0, 19.325, 19.675, 20.0]}
    assert pin_vias(Mesh(**lines), barrels, pin=False) == {"off_mesh": 1, "pinned": 0}
    mesh = Mesh(**lines)
    assert pin_vias(mesh, barrels, pin=True) == {"off_mesh": 0, "pinned": 1}
    assert 1.5 in mesh.GetLines("x") and 19.5 in mesh.GetLines("y")
    assert pin_vias(mesh, barrels, pin=True) == {"off_mesh": 0, "pinned": 0}


ENC = {"internal_size_mm": [44, 24, 12], "standoff_height_mm": 3}


def test_an_enclosure_keeps_its_windows_and_its_frame():
    enc = {**ENC, "port_windows": [
        {"ref": "J1", "wall": "west", "center_mm": 7, "width_mm": 10, "z_mm": [3, 8]}]}
    [h] = bodies_from_enclosure(enc, board_bbox_mm=BBOX, z_board_mm=Z)
    assert h["gap_xy_mm"] == pytest.approx([2, 2, 2, 2])
    assert (h["gap_bottom_mm"], h["gap_top_mm"]) == pytest.approx((3, 7.4))
    [w] = h["windows"]
    # cavity y = 7 (up from the south wall) is board y = 20 + 2 - 7 = 15 (down)
    assert (w["face"], w["along_mm"]) == ("x_min", pytest.approx([10, 20]))
    assert w["z_mm"] == pytest.approx([-1.6, 3.4])
    assert parse(h)


def test_an_enclosure_keepout_must_say_what_it_is():
    enc = {**ENC, "keepouts": [{"name": "cell", "rect_mm": [2, 2, 12, 12], "z_mm": [0, 2]}]}
    with pytest.raises(ValueError, match="cell"):
        bodies_from_enclosure(enc, board_bbox_mm=BBOX, z_board_mm=Z)
    _, cell = bodies_from_enclosure(enc, board_bbox_mm=BBOX, z_board_mm=Z,
                                    keepout_materials={"cell": "battery"})
    assert cell["material"] == "battery"
    assert cell["y_mm"] == pytest.approx([10, 20])
    with pytest.raises(ValueError, match="batery"):
        bodies_from_enclosure({**ENC, "batery": 1}, board_bbox_mm=BBOX, z_board_mm=Z)
    with pytest.raises(ValueError, match="does not fit"):
        bodies_from_enclosure({"internal_size_mm": [30, 24, 12]}, board_bbox_mm=BBOX, z_board_mm=Z)


def test_the_digest_names_the_surroundings():
    a = [{"shape": "housing", "material": "abs"}]
    assert bodies_digest(None) is None and bodies_digest([]) is None
    assert bodies_digest(a) == bodies_digest([dict(reversed(a[0].items()))])
    assert bodies_digest(a) != bodies_digest([{"shape": "housing", "material": "pc"}])
    assert all("basis" in m for m in MATERIALS.values())


BLE = Path(__file__).parent / "fixtures" / "openems_2442" / "ble_ifa.kicad_pcb"


def meshed(bodies, **over):
    """The finished mesh of the BLE board with ``bodies``, no engine run."""
    pytest.importorskip("CSXCAD")
    from silkroute.em.openems import run_ports
    from silkroute.em.openems.quick_solve import quick_recipe
    given = {**quick_recipe(2.44e9), "f_max_hz": 3.5e9, "lambda_frac": 50, "bodies": bodies,
             "mesh_override": None, "mesh_keep": None, "region_mm": None,
             "stitch_crop_nets": None, "signal_layer": "F.Cu", "ref_layer": "B.Cu",
             "driven_port": 0, **over}
    takes = inspect.signature(run_ports._prepare_sim).parameters
    port = {"at": [5.7838, 10.0], "width_mm": 2.949, "axis": "x"}
    prep = run_ports._prepare_sim(BLE, [port], **{k: v for k, v in given.items() if k in takes})
    if not prep["ok"]:
        return prep, None
    grid = prep["model"].csx.GetGrid()
    return prep, {ax: np.array(grid.GetLines(ax)) for ax in "xyz"}


@pytest.mark.parametrize("x_mm", [
    [40 + 1 / 3, 52 + 2 / 3],               # lines rounded to 1e-6: 2.35 and 3.33 mm short
    [35.6, 52.6],                           # its line gave way to one 0.06 mm outside
    [35.30000000000001, 52.30000000000001],  # a last bit off its line
])
def test_a_battery_starts_where_it_is_drawn(x_mm):
    _, lines = meshed([{"x_mm": x_mm, "y_mm": [3, 18], "z_mm": [-3.3, 2.1],
                        "material": "battery"}])
    inside = lines["x"][(lines["x"] >= x_mm[0]) & (lines["x"] <= x_mm[1])]
    assert inside.min() - x_mm[0] < 0.1 and x_mm[1] - inside.max() < 0.1


def test_a_metal_post_beside_the_board_reaches_the_mesh():
    _, lines = meshed([{"shape": "cylinder", "center_mm": [45, 14.3], "diameter_mm": 3,
                        "z_mm": [-3, 4], "material": "metal"}])
    x, y = np.meshgrid(lines["x"], lines["y"])
    assert np.count_nonzero(np.hypot(x - 45, y - 14.3) <= 1.5) > 20


def test_ghosts_and_bodies_are_on_one_mesh():
    bodies = [{"shape": "housing", "material": "abs"},
              {"x_mm": [35.6, 52.6], "y_mm": [3, 18], "z_mm": [-3.3, 2.1], "material": "battery"}]
    _, real = meshed(bodies)
    _, ghost = meshed([{**b, "ghost": True} for b in bodies])
    assert all(np.array_equal(real[ax], ghost[ax]) for ax in "xyz")


def test_a_housing_round_a_cropped_board_and_a_bad_number_are_refusals():
    housing = {"shape": "housing", "material": "abs"}
    prep, _ = meshed([housing], region_mm=(2, 6, 12, 14))
    assert not prep["ok"] and "whole board" in prep["error"]
    prep, _ = meshed([{**housing, "wall_mm": None}])
    assert not prep["ok"] and "wall_mm" in prep["error"]


def test_a_port_across_a_gap_without_its_gap_is_not_a_vertical_one():
    from silkroute.em.openems.run_ports import _resolve_port
    port = {"at": [1, 1], "width_mm": 1, "direction": "x"}
    with pytest.raises(ValueError, match="gap_mm"):
        _resolve_port(port, None, "F.Cu", "B.Cu")
    with pytest.raises(ValueError, match="width_mm"):
        _resolve_port({**port, "gap_mm": 1, "width_mm": math.nan}, None, "F.Cu", "B.Cu")
