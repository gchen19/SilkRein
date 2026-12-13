"""SR-3305 — the declared solder mask in the FDTD rigs, and feed widths solved under it.

The decision (12-10): the openEMS rigs of the antenna and distributed-element
paths draw the solder mask the stackup DECLARES, and feed widths are solved for
the masked figure. Antennas are expected to be under mask, so the coat covers
the radiator too — the emitted boards open the mask nowhere.

What is held here, without a solve:

* the coat is an effective medium in cells the mesh already has (no z cell
  smaller than before), it conserves the mask's thickness region by region,
  and a board that declares no mask exports exactly what it did;
* the board's mask openings (SR-3150) are carved out of the coat;
* a SR-3151 material warning reaches the export;
* the single lines of a distributed element, the IFA feed and the chip-antenna
  feed rule are solved / read on the masked figure where a mask is declared,
  bare copper where none is, and say which;
* the boards those paths emit declare the mask their copper was solved under.

The measured side (what the coat does to Z0 and eps_eff in FDTD, and what
meshing it instead would cost) is ``kicad_mcp/scripts/openems_3305_mask_shift.py``.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkroute.authoring.authoring import distributed_mask
from silkroute.core.analysis import line_models as lm
from silkroute.core.analysis.mask_declared import (
    mask_dict,
    mask_of,
    stackup_mask_lines,
)
from silkroute.core.analysis.tline import (
    BASIS_BARE,
    BASIS_MASKED,
    SolderMask,
    line_z0_for,
    parse_stackup,
    solve_width_for_z0,
)
from silkroute.em.openems import mask_coat
from silkroute.em.openems.ifa_geometry import (
    _feed_basis,
    _feed_geometry,
    _feed_width_mm,
    emit_ifa_board,
)

from kicad_mcp.authoring.distributed_elements import (
    emit_microstrip_board,
    synthesize_distributed_element,
)
from tests.conftest import requires_openems_bindings

JLC = SolderMask(0.01524, 3.8, 0.03048)
JLC_REQ = {"mask_thickness_mm": 0.01524, "mask_epsilon_r": 3.8,
           "mask_over_laminate_mm": 0.03048}
NOTCH = {"kind": "open_stub_notch", "frequency_hz": 2.4e9, "z0_ohm": 50.0,
         "stub_z0_ohm": 50.0, "stackup": {"height_mm": 0.8, "eps_r": 4.4}}


def _masked(req: dict, **mask) -> dict:
    return {**req, "stackup": {**req["stackup"], **(mask or JLC_REQ)}}


# --- the effective medium ----------------------------------------------------

def test_effective_medium_is_parallel_in_plane_and_series_through():
    assert mask_coat.effective_eps(3.8, 0.0) == (1.0, 1.0)
    par, perp = mask_coat.effective_eps(3.8, 1.0)
    assert par == pytest.approx(3.8) and perp == pytest.approx(3.8)
    par, perp = mask_coat.effective_eps(3.8, 0.25)
    assert par == pytest.approx(0.25 * 3.8 + 0.75)                 # capacitors in parallel
    assert 1.0 / perp == pytest.approx(0.25 / 3.8 + 0.75)          # ... and in series
    assert 1.0 < perp < par < 3.8


@pytest.mark.parametrize("copper_mm", [0.035, 0.018, 0.070])
@pytest.mark.parametrize("sheet", [False, True])
def test_the_coat_keeps_the_masks_thickness_in_every_region(copper_mm, sheet):
    """fill x cell height, summed over the cells, is the coat that is there:
    ``over_laminate`` beside the copper, ``thickness`` over it."""
    side = mask_coat.plan_side("F.Cu", JLC, z_face=1.0, sign=1, cell_a_mm=copper_mm,
                               sheet=sheet)
    f = side.fills()
    a, b = side.cell_a_mm, side.cell_b_mm
    assert f["laminate_a"] * a + f["laminate_b"] * b == pytest.approx(0.03048)
    over_copper = f["copper_a"] * a + f["copper_b"] * b
    assert over_copper == pytest.approx(0.01524)
    assert all(0.0 <= v <= 1.0 for v in f.values())
    if not sheet:
        assert f["copper_a"] == 0.0          # the slab is in cell A itself
    assert b >= copper_mm                    # the forced line is never a thinner cell
    assert side.cell_a == pytest.approx((1.0, 1.0 + copper_mm))
    assert side.z_line == pytest.approx(1.0 + a + b)


def test_the_bottom_side_is_the_mirror_image():
    side = mask_coat.plan_side("B.Cu", JLC, z_face=0.035, sign=-1, cell_a_mm=0.035,
                               sheet=False)
    assert side.cell_a == pytest.approx((0.0, 0.035))
    assert side.cell_b == pytest.approx((-0.035, 0.0))
    assert side.z_line == pytest.approx(-0.035)


# --- what a caller declares ---------------------------------------------------

def test_a_half_declared_mask_is_refused_not_read_as_bare():
    assert mask_of(None) is None
    assert mask_of({"thickness_mm": 0.02, "epsilon_r": 3.5}) == SolderMask(0.02, 3.5)
    assert mask_of(mask_dict(JLC)) == JLC
    for bad in ({"thickness_mm": 0.02}, {"epsilon_r": 3.5},
                {"thickness_mm": 0.0, "epsilon_r": 3.5},
                {"thickness_mm": 0.02, "epsilon_r": 0.5}):
        with pytest.raises(ValueError, match="thickness_mm > 0 and epsilon_r >= 1"):
            mask_of(bad)
    with pytest.raises(TypeError):
        mask_of("jlc")


def test_the_stackup_text_round_trips_through_the_board_reader(tmp_path: Path):
    front, back = stackup_mask_lines(JLC)
    board = tmp_path / "b.kicad_pcb"
    board.write_text("\n".join([
        "(kicad_pcb (version 20241229)", "\t(setup", "\t\t(stackup", *front,
        '\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))',
        '\t\t\t(layer "dielectric 1" (type "core") (thickness 0.8) (epsilon_r 4.4))',
        '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))', *back,
        "\t\t)", "\t)", ")"]))
    stack = parse_stackup(board)
    assert stack[0].mask == JLC and stack[-1].mask == JLC
    assert stack[0].mask.material_warning is None        # the SR-3151 string is ours
    assert stackup_mask_lines(None) == ([], [])


# --- distributed elements: the single lines -----------------------------------

def test_a_declared_mask_solves_every_single_line_for_the_masked_figure():
    bare = synthesize_distributed_element(NOTCH)
    masked = synthesize_distributed_element(_masked(NOTCH))
    assert bare["impedance_basis"] == BASIS_BARE and "solved_for" not in bare
    assert masked["impedance_basis"] == masked["solved_for"] == BASIS_MASKED
    assert masked["mask_model"] == lm.MASK_MODEL
    geo = {"kind": "microstrip", "height_mm": 0.8, "eps_r": 4.4,
           "copper_thickness_mm": 0.035, "mask": JLC.to_dict()}
    for role in ("through_line", "stub"):
        w_bare, w = bare[role]["width_mm"], masked[role]["width_mm"]
        assert w < w_bare                                 # the coat lowers Z0
        assert line_z0_for(geo, w) == pytest.approx(50.0, abs=0.01)
        assert line_z0_for(geo, w_bare) < 49.6            # what the bare width reads there
        # ... and the lengths ride on the masked line's permittivity
        assert masked[role]["eps_eff"] == pytest.approx(lm.microstrip_mask_eps_eff(
            w, 0.8, 0.035, 4.4, 0.01524, 3.8, 0.03048), abs=1e-4)
        assert masked[role]["eps_eff"] > bare[role]["eps_eff"]
        assert masked[role]["quarter_wave_mm"] < bare[role]["quarter_wave_mm"]
    assert not masked["warnings"]


def test_no_declared_mask_changes_nothing():
    """The bare path is the pre-SR-3305 one: the same solver call, no new key in
    the stackup record, no mask text in the board."""
    r = synthesize_distributed_element(NOTCH)
    assert r["through_line"]["width_mm"] == round(
        solve_width_for_z0(50.0, 0.8, 0.035, 4.4), 4)
    assert set(r["stackup"]) == {"height_mm", "eps_r", "copper_mm", "loss_tangent",
                                 "material"}
    assert "solder_mask" not in r


def test_a_mask_outside_the_models_range_is_said_not_solved():
    # 60 um over 35 um copper: mask/t = 1.71 > 1.5
    r = synthesize_distributed_element(
        _masked(NOTCH, mask_thickness_mm=0.060, mask_epsilon_r=3.8))
    bare = synthesize_distributed_element(NOTCH)
    assert r["impedance_basis"] == BASIS_BARE
    assert r["mask_status"] == "outside_model_range" and "mask/t" in r["mask_reason"]
    assert r["through_line"] == bare["through_line"] and r["stub"] == bare["stub"]
    assert any("outside the mask model" in w for w in r["warnings"])


def test_a_bandpass_has_its_coupled_sections_solved_under_the_mask_too():
    req = {"kind": "edge_coupled_bandpass", "frequency_hz": 2.4e9, "order": 3,
           "fractional_bw": 0.12, "family": "butterworth", "z0_ohm": 50.0,
           "stackup": {"height_mm": 0.8, "eps_r": 4.4}}
    bare, masked = (synthesize_distributed_element(r) for r in (req, _masked(req)))
    assert bare["ok"] and masked["ok"]
    assert masked["impedance_basis"] == BASIS_MASKED
    assert masked["coupled_sections_basis"] == BASIS_MASKED          # SR-3497
    assert any("coupled section" in w and "under the declared solder mask" in w
               for w in masked["warnings"])
    for sec_b, sec_m in zip(bare["sections"], masked["sections"], strict=True):
        assert sec_m["width_mm"] < sec_b["width_mm"] and sec_m["gap_mm"] > sec_b["gap_mm"]
        assert sec_m["length_mm"] < sec_b["length_mm"]
        assert sec_m["z0e_masked_ohm"] == pytest.approx(sec_m["z0e_ohm"], rel=5e-4)

    def feed_w(r: dict) -> float:
        return next(t["width"] for t in r["geometry"]["traces"] if t["role"] == "feed_in")
    assert feed_w(masked) < feed_w(bare)


def test_the_emitted_board_declares_the_mask_its_lines_were_solved_under(tmp_path: Path):
    bare = emit_microstrip_board(synthesize_distributed_element(NOTCH), tmp_path / "b.kicad_pcb")
    masked = emit_microstrip_board(synthesize_distributed_element(_masked(NOTCH)),
                                   tmp_path / "m.kicad_pcb")
    assert "Mask" not in Path(bare["path"]).read_text()
    text = Path(masked["path"]).read_text()
    assert '(39 "F.Mask" user)' in text and '(38 "B.Mask" user)' in text
    stack = parse_stackup(masked["path"])
    assert stack[0].mask == JLC and stack[-1].mask == JLC
    # nothing on the board opens the mask: no item lists a mask layer
    assert '"F.Cu" "F.Mask"' not in text and '(layer "F.Mask")' not in text


def test_distributed_mask_reads_bare_without_a_mask():
    su = {"height_mm": 0.8, "eps_r": 4.4, "copper_mm": 0.035}
    assert distributed_mask.resolve(dict(su)) == su
    assert distributed_mask.z0(1.2, su) == pytest.approx(lm.microstrip_z0_hj(1.2, 0.8, 0.035, 4.4))


# --- the IFA feed and its board ------------------------------------------------

def test_the_ifa_feed_is_the_width_that_reads_50_ohm_under_the_mask():
    bare = _feed_width_mm(50.0, 0.8, 4.4)
    assert bare == pytest.approx(solve_width_for_z0(50.0, 0.8, 0.035, 4.4))
    assert _feed_width_mm(50.0, 0.8, 4.4, mask=None) == bare
    masked = _feed_width_mm(50.0, 0.8, 4.4, mask=JLC)
    assert masked < bare
    geo = _feed_geometry(0.8, 4.4, mask=JLC)
    assert line_z0_for(geo, masked) == pytest.approx(50.0, abs=0.01)
    assert _feed_basis(0.8, 4.4, mask=JLC) == BASIS_MASKED
    assert _feed_basis(0.8, 4.4) == BASIS_BARE
    # a mask the model cannot read: bare width, and the basis says so
    thick = SolderMask(0.060, 3.8)
    assert _feed_width_mm(50.0, 0.8, 4.4, mask=thick) == pytest.approx(bare)
    assert _feed_basis(0.8, 4.4, mask=thick) == BASIS_BARE


def _ifa_result(mask: SolderMask | None) -> dict:
    from .test_openems_ifa import _dims, _layout
    d = _dims()
    setup = {"eps_r": 4.4, "h_mm": 0.8}
    if mask is not None:
        setup["solder_mask"] = mask_dict(mask)
    return {"dims": d, "layout": _layout(d), "setup": setup}


def test_the_ifa_board_declares_the_mask_the_tune_ran_under(tmp_path: Path):
    bare = emit_ifa_board(_ifa_result(None), tmp_path / "bare.kicad_pcb")
    assert bare["solder_mask"] is None
    assert "Mask" not in Path(bare["path"]).read_text()
    out = emit_ifa_board(_ifa_result(JLC), tmp_path / "masked.kicad_pcb")
    assert out["solder_mask"] == mask_dict(JLC)
    stack = parse_stackup(out["path"])
    assert stack[0].mask == JLC and stack[-1].mask == JLC
    text = Path(out["path"]).read_text()
    # the radiator, the feed and the pads stay under the mask: nothing opens it
    assert '"F.Cu" "F.Mask"' not in text and '(layer "F.Mask")' not in text
    # ... and the mask declaration is all the board gains: two layer-table
    # rows and the two stackup entries
    assert len([ln for ln in text.splitlines() if "Mask" in ln]) == 4
    assert len(text.splitlines()) == len(Path(bare["path"]).read_text().splitlines()) + 4


@requires_openems_bindings
def test_simulate_ifa_and_the_mcp_tool_take_the_declared_mask():
    import inspect

    from silkroute.em.openems import server
    from silkroute.em.openems.ifa_sim import simulate_ifa
    assert inspect.signature(simulate_ifa).parameters["solder_mask"].default is None
    assert inspect.signature(
        server.openems_synthesize_ifa).parameters["solder_mask"].default is None
    # a half-declared mask is an error result before any solve, not a raise
    # (the arm loop reads a raised ValueError as an unbuildable geometry)
    bad = simulate_ifa(solder_mask={"thickness_mm": 0.02})
    assert bad["ok"] is False and "epsilon_r >= 1" in bad["error"]


# --- the export ------------------------------------------------------------------

def _materials(csx) -> dict:
    out = {}
    for prop in csx.GetAllProperties():
        out[prop.GetName()] = prop
    return out


def _boards(tmp_path: Path) -> tuple[Path, Path]:
    bare = emit_microstrip_board(synthesize_distributed_element(NOTCH), tmp_path / "b.kicad_pcb")
    masked = emit_microstrip_board(synthesize_distributed_element(_masked(NOTCH)),
                                   tmp_path / "m.kicad_pcb")
    return Path(bare["path"]), Path(masked["path"])


@requires_openems_bindings
def test_a_board_with_no_declared_mask_exports_what_it_did(tmp_path: Path):
    from silkroute.em.openems.export import export_to_csxcad
    bare, masked = _boards(tmp_path)
    model = export_to_csxcad(bare)
    assert model.summary["solder_mask"] == {"modelled": False,
                                            "reason": mask_coat.NOT_DECLARED}
    assert model.mask_z_mm == []
    assert not [n for n in _materials(model.csx) if n.startswith("mask_")]
    # the bare-copper control of a masked board: the same, by request
    off = export_to_csxcad(masked, solder_mask=None)
    assert off.summary["solder_mask"]["modelled"] is False
    assert "left out" in off.summary["solder_mask"]["reason"]
    assert not [n for n in _materials(off.csx) if n.startswith("mask_")]
    with pytest.raises(ValueError, match="solder_mask must be"):
        export_to_csxcad(masked, solder_mask="yes")


@requires_openems_bindings
def test_the_export_draws_the_declared_coat_on_both_sides(tmp_path: Path):
    from silkroute.em.openems.export import export_to_csxcad
    _bare, masked = _boards(tmp_path)
    model = export_to_csxcad(masked)                       # PEC copper: 3-D slabs
    sm = model.summary["solder_mask"]
    assert sm["modelled"] is True and sm["model"] == mask_coat.MODEL
    top, bottom = sm["sides"]
    assert (top["layer"], bottom["layer"]) == ("F.Cu", "B.Cu")
    assert top["copper"] == "slab"
    zb, zt = model.layer_z_mm["F.Cu"]
    assert top["cell_a_mm"] == pytest.approx([zb, zt])
    assert top["cell_b_mm"] == pytest.approx([zt, zt + 0.035])
    assert top["fill"] == {"laminate_a": pytest.approx(0.03048 / 0.035, abs=1e-4),
                           "laminate_b": 0.0, "copper_a": 0.0,
                           "copper_b": pytest.approx(0.01524 / 0.035, abs=1e-4)}
    assert sorted(model.mask_z_mm) == pytest.approx([-0.035, zt + 0.035])
    mats = _materials(model.csx)
    lam = mats["mask_F_Cu_laminate_a"]
    assert lam.GetIsotropy() is False
    par, perp = mask_coat.effective_eps(3.8, 0.03048 / 0.035)
    assert [lam._GetMaterialPropertyDir("epsilon", i) for i in range(3)] == pytest.approx(
        [par, par, perp])
    # the laminate coat is one box per side; the copper coat is one polygon per
    # piece of outer copper drawn (2 tracks + 3 flat-end patches on top, the pour below)
    assert lam.GetQtyPrimitives() == 1
    assert mats["mask_F_Cu_copper_b"].GetQtyPrimitives() == model.summary["traces"] + \
        model.summary["graphic_polys"]
    assert mats["mask_B_Cu_copper_b"].GetQtyPrimitives() == 1
    assert "mask_F_Cu_copper_a" not in mats


@requires_openems_bindings
def test_sheet_copper_gets_its_coat_in_the_copper_cell(tmp_path: Path):
    """Lossy copper is a zero-thickness sheet on the laminate face (SR-1613), so
    the copper's own cell is empty above it and holds the coat over it."""
    from silkroute.em.openems.export import export_to_csxcad
    _bare, masked = _boards(tmp_path)
    model = export_to_csxcad(masked, copper_conductivity_s_per_m=5.8e7)
    top = model.summary["solder_mask"]["sides"][0]
    assert top["copper"] == "sheet"
    assert top["fill"]["copper_a"] == pytest.approx(0.01524 / 0.035, abs=1e-4)
    assert top["fill"]["copper_b"] == 0.0 and top["fill"]["laminate_b"] == 0.0
    assert model.mask_z_mm == []                      # nothing in cell B: no line
    mats = _materials(model.csx)
    assert "mask_F_Cu_copper_a" in mats and "mask_F_Cu_copper_b" not in mats


@requires_openems_bindings
def test_the_mask_adds_no_smaller_z_cell(tmp_path: Path):
    """The cost rule: the coat's one forced line is a copper-thickness cell
    away from the copper, so the smallest z cell — which sets the timestep on
    a board with 35 um foil — is what it was."""
    import numpy as np
    from silkroute.em.openems.export import export_to_csxcad
    from silkroute.em.openems.mesh import build_general_mesh
    _bare, masked = _boards(tmp_path)
    cells = {}
    for key, kw in (("bare", {"solder_mask": None}), ("masked", {})):
        model = export_to_csxcad(masked, **kw)
        mesh = model.csx.GetGrid()
        build_general_mesh(mesh, model, resolution_mm=0.5, air_margin_mm=10.0)
        z = np.asarray(mesh.GetLines("z"))
        cells[key] = (float(np.min(np.diff(z))), len(z), z)
    assert cells["masked"][0] == pytest.approx(cells["bare"][0])
    assert cells["bare"][0] == pytest.approx(0.035)
    assert cells["masked"][1] - cells["bare"][1] <= 4
    zt = 0.035 + 0.8 + 0.035
    assert np.min(np.abs(cells["masked"][2] - (zt + 0.035))) < 1e-9


def _with_track_opening(board: Path) -> Path:
    """The through line re-declared as a KiCad 9 mask-exposed track."""
    text = board.read_text()
    first = next(ln for ln in text.splitlines() if ln.startswith("\t(segment"))
    out = board.with_name("open.kicad_pcb")
    out.write_text(text.replace(first, first.replace('(layer "F.Cu")',
                                                     '(layers "F.Cu" "F.Mask")')))
    return out


@requires_openems_bindings
def test_a_mask_opening_on_the_board_is_carved_out_of_the_coat(tmp_path: Path):
    from silkroute.em.openems.export import export_to_csxcad
    _bare, masked = _boards(tmp_path)
    closed = export_to_csxcad(masked)
    assert closed.summary["solder_mask"]["openings_carved"] == {"F.Mask": 0, "B.Mask": 0}
    assert "mask_F_Cu_opening" not in _materials(closed.csx)
    opened = export_to_csxcad(_with_track_opening(masked))
    assert opened.summary["solder_mask"]["openings_carved"]["F.Mask"] >= 1
    air = _materials(opened.csx)["mask_F_Cu_opening"]
    assert air.GetMaterialProperty("epsilon") == 1.0 and air.GetQtyPrimitives() >= 1


@requires_openems_bindings
def test_an_unparsed_mask_material_is_named_by_the_export(tmp_path: Path):
    """SR-3151: the over-laminate string edited away on one side. The coat is
    drawn on the one thickness the readers use, and the export says so."""
    from silkroute.em.openems.export import export_to_csxcad
    _bare, masked = _boards(tmp_path)
    text = masked.read_text()
    f_line = next(ln for ln in text.splitlines() if '(layer "F.Mask"' in ln)
    edited = masked.with_name("edited.kicad_pcb")
    edited.write_text(text.replace(
        f_line, f_line.replace("solder mask, 0.03048 mm over laminate", "Liquid Ink")))
    model = export_to_csxcad(edited)
    sm = model.summary["solder_mask"]
    assert [w["code"] for w in sm["solder_mask_warnings"]] == ["mask_material_unparsed"]
    assert any("does not state the solder-mask thickness" in w for w in model.warnings)
    top = sm["sides"][0]
    assert top["over_laminate_mm"] == pytest.approx(0.01524)        # the figure used


# --- the IFA tuner's rig -----------------------------------------------------------

@requires_openems_bindings
@pytest.mark.parametrize("mesher", ["tuner", "gate"])
def test_the_tuner_rig_carries_the_coat_without_a_smaller_cell(mesher):
    import numpy as np
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS
    from silkroute.em.openems.ifa_sim import _build_ifa

    from .test_openems_ifa import _dims, _layout
    d = _dims()
    lay = _layout(d)
    z = {}
    for key, mask in (("bare", None), ("masked", JLC)):
        fdtd = openEMS(NrTS=10, EndCriteria=1e-3)
        fdtd.SetGaussExcite(2.45e9, 1.2e9)
        csx = ContinuousStructure()
        fdtd.SetCSX(csx)
        _build_ifa(fdtd, csx, d, lay, eps_r=4.4, h_mm=0.8, res_fine=0.6, res_bg=4.0,
                   margin=30.0, mesher=mesher, mask=mask)
        z[key] = np.asarray(csx.GetGrid().GetLines("z"))
        names = set(_materials(csx))
        coat = {n for n in names if n.startswith("mask_")}
        if mask is None:
            assert not coat
        else:
            assert coat == {"mask_F_Cu_laminate_a", "mask_F_Cu_copper_a",
                            "mask_B_Cu_laminate_a", "mask_B_Cu_copper_a"}
    cell = 0.035 if mesher == "gate" else 0.8 / 3.0
    for face in (0.8 + cell, -cell):                     # the coat's cells are mesh cells
        assert np.min(np.abs(z["masked"] - face)) < 1e-9
    assert float(np.min(np.diff(z["masked"]))) == pytest.approx(
        float(np.min(np.diff(z["bare"]))), rel=1e-6)


# --- the chip-antenna feed rule ------------------------------------------------------

def _chip_board(tmp_path: Path, *, mask: bool, open_feed: bool = False) -> Path:
    from silkroute.em.openems.chip_antenna_static import emit_chip_antenna_board
    b = Path(emit_chip_antenna_board("2450AT18A100", tmp_path / "chip.kicad_pcb")["path"])
    text = b.read_text()
    if mask:
        front, back = stackup_mask_lines(JLC)
        text = text.replace('\t\t\t(layer "F.Cu" (type "copper")',
                            front[0] + '\n\t\t\t(layer "F.Cu" (type "copper")')
        text = text.replace('(layer "B.Cu" (type "copper") (thickness 0.035))',
                            '(layer "B.Cu" (type "copper") (thickness 0.035))\n' + back[0])
    if open_feed:
        text = "\n".join(
            ln.replace('(layer "F.Cu")', '(layers "F.Cu" "F.Mask")')
            if ln.startswith("\t(segment") else ln for ln in text.splitlines()) + "\n"
    b.write_text(text)
    return b


def _feed_rule(board: Path) -> dict:
    from silkroute.em.openems.chip_antenna_static import evaluate_chip_antenna
    return evaluate_chip_antenna(str(board), "2450AT18A100", "AE1")["rules"][
        "chip_feed_impedance"]


def test_the_chip_feed_rule_reads_the_line_under_the_declared_mask(tmp_path: Path):
    bare = _feed_rule(_chip_board(tmp_path, mask=False))
    assert bare["impedance_basis"] == BASIS_BARE and "z0_bare_ohm" not in bare
    masked = _feed_rule(_chip_board(tmp_path, mask=True))
    assert masked["impedance_basis"] == BASIS_MASKED
    assert masked["z0_bare_ohm"] == bare["z0_ohm"]
    assert masked["z0_ohm"] < bare["z0_ohm"]
    assert masked["width_for_target_mm"] < bare["width_for_target_mm"]
    assert "under the declared solder mask" in masked["note"]
    # the board opens the mask over the whole feed: bare copper is the line (SR-3150)
    opened = _feed_rule(_chip_board(tmp_path, mask=True, open_feed=True))
    assert opened["impedance_basis"] == BASIS_BARE
    assert opened["z0_ohm"] == bare["z0_ohm"]
    assert opened["mask_open_mm"] > 0 and "opens the solder mask" in opened["mask_reason"]


def test_the_measured_shift_table_in_the_module_is_the_scripts():
    """The numbers in ``mask_coat``'s docstring are measurements; the script
    that made them is named there and exists."""
    script = Path(__file__).resolve().parents[1] / "scripts/openems_3305_mask_shift.py"
    assert script.is_file()
    assert "openems_3305_mask_shift.py" in mask_coat.__doc__
