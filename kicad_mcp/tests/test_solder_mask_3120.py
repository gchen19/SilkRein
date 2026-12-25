"""SR-3120 — solder mask on outer layers, and which dielectric an inner trace is in.

Before: every impedance figure was for bare copper, and an inner trace was
always embedded in the dielectric toward the top of the board.

The oracle is ``tests/_fd_line_oracle.py`` with a conformal mask layer and an
embedding choice; it shares nothing with the boundary-element models. The pass
rule, as fixed in the brief before any result was seen:

* the oracle's mask-off result agrees with the SR-3037 oracle to 0.5 %;
* masked single-ended and differential figures on every catalog outer layer,
  0.09-0.5 mm wide (gaps 0.1-0.3 mm), mask 10-40 um thick with dk 3.3-4.2, are
  within 3 % of the oracle;
* with no mask declared, every figure and every built file is unchanged;
* a solve on an outer layer whose stackup declares a mask targets the masked
  figure and says so; without one it says the figure is bare copper.
"""
from __future__ import annotations

import pytest
from silkrein.core.authoring.board_spec_mask import mask_declaration, resolve_mask

from kicad_mcp.analysis import line_models as lm
from kicad_mcp.analysis.impedance import (
    BASIS_BARE,
    BASIS_MASKED,
    SolderMask,
    _z0_for,
    analyze_impedance,
    declared_mask,
    differential_z0_for,
    embedded_side,
    impedance_basis,
    layer_geometry,
    line_reading,
    line_z0_for,
    mask_material,
    masked_z0_for,
    masked_zdiff_for,
    parse_stackup,
    solve_width_for_geometry,
    stack_layers,
)
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.board_spec import parse_board_spec, solve_impedance_stackup
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog, parse_catalog
from kicad_mcp.authoring.impedance_coupon import emit_impedance_coupons
from kicad_mcp.fab_stackup import impedance_table, render_order_note, stackup_record
from tests._fd_line_oracle import fd_z0

CATALOG = sorted(load_catalog())
#: (thickness over copper mm, dk): the corners and the middle of the pass rule's
#: 10-40 um x 3.3-4.2 box.
MASKS = ((0.010, 3.3), (0.040, 4.2), (0.020, 3.8), (0.010, 4.2), (0.040, 3.3))
JLC = SolderMask(0.01524, 3.8, 0.03048)


def _outer(name: str, mask: SolderMask | None) -> dict:
    return layer_geometry(stack_layers(load_catalog()[name].to_layers(), mask), "F.Cu")


def _oracle(geo: dict, width: float, mask: SolderMask | None, gap: float | None = None,
            n: int = 6) -> float:
    kw = {} if mask is None else {"mask": (mask.thickness_mm, mask.eps_r),
                                  "mask_base": mask.over_laminate_mm}
    return fd_z0("microstrip", width, geo["height_mm"], geo["copper_thickness_mm"],
                 geo["eps_r"], gap=gap, n=n, **kw)


# --- the oracle ------------------------------------------------------------------

@pytest.mark.parametrize(("w", "h", "t", "er", "gap", "main"), [
    (0.09, 0.0764, 0.035, 3.91, None, 60.129214),     # computed with the oracle
    (0.5, 0.2104, 0.035, 4.4, None, 41.884873),       # as committed on main
    (0.15, 0.1107, 0.0432, 3.23, 0.1, 47.690219),     # (933d1f1f), before SR-3120
    (0.3, 1.524, 0.0356, 4.5, 0.3, 65.933712)])
def test_the_oracle_without_a_mask_is_the_committed_oracle(w, h, t, er, gap, main):
    """Mask off, the mesh is the SR-3037 mesh: the same number to 6 decimals. With
    the mask's mesh lines in and its dielectric constant at 1 — the same
    physics on the mask's grid — it stays within the 0.5 % the brief allows."""
    assert fd_z0("microstrip", w, h, t, er, gap=gap) == pytest.approx(main, abs=1e-5)
    for tm, base in ((0.010, None), (0.040, None), (0.01524, 0.03048)):
        off = fd_z0("microstrip", w, h, t, er, gap=gap, mask=(tm, 1.0), mask_base=base)
        assert off == pytest.approx(main, rel=0.005)


def test_the_oracle_embeds_an_inner_trace_where_it_is_told():
    """``embedded="h1"`` is the SR-3037 convention; ``"h2"`` moves the resin beside
    the copper to the other dielectric, and is the mirror image of ``"h1"``."""
    a = fd_z0("stripline", 0.09, 0.0764, 0.0152, 3.91, 1.265, 4.6)
    assert a == fd_z0("stripline", 0.09, 0.0764, 0.0152, 3.91, 1.265, 4.6, embedded="h1")
    b = fd_z0("stripline", 0.09, 0.0764, 0.0152, 3.91, 1.265, 4.6, embedded="h2")
    assert b == pytest.approx(
        fd_z0("stripline", 0.09, 1.265, 0.0152, 4.6, 0.0764, 3.91, embedded="h1"), rel=1e-6)
    assert 0.004 < 1 - b / a < 0.009            # measured: -0.67 %


# --- the pass rule: masked figures against the 2-D solver -------------------------

@pytest.mark.parametrize("name", CATALOG)
def test_masked_single_ended_reads_within_3_percent_of_the_2d_solver(name):
    for tm, er in MASKS:
        mask = SolderMask(tm, er)
        geo = _outer(name, mask)
        for w in (0.09, 0.2, 0.5):
            got = masked_z0_for(geo, w)
            assert got == pytest.approx(_oracle(geo, w, mask), rel=0.03), (name, w, tm, er)
            assert got < _z0_for(geo, w)[0]


@pytest.mark.parametrize("name", CATALOG)
def test_masked_differential_reads_within_3_percent_of_the_2d_solver(name):
    for tm, er in MASKS[:3]:
        mask = SolderMask(tm, er)
        geo = _outer(name, mask)
        for w, gap in ((0.09, 0.1), (0.2, 0.2), (0.5, 0.3)):
            got = masked_zdiff_for(geo, w, gap)
            assert got == pytest.approx(2 * _oracle(geo, w, mask, gap), rel=0.03), (
                name, w, gap, tm, er)


@pytest.mark.parametrize("name", CATALOG)
def test_the_mask_each_fab_publishes_reads_within_3_percent(name):
    """The catalog's own mask: JLCPCB's two thicknesses (0.6 mil on the copper,
    1.2 mil on the laminate), OSH Park's one, with dk 4.5 — above the brief's
    4.2, so it is held here on its own."""
    mask = load_catalog()[name].mask()
    assert mask is not None
    geo = _outer(name, mask)
    for w in (0.09, 0.15, 0.3, 0.5):
        assert masked_z0_for(geo, w) == pytest.approx(_oracle(geo, w, mask), rel=0.03)
    for w, gap in ((0.1, 0.1), (0.2, 0.15), (0.3, 0.3)):
        assert masked_zdiff_for(geo, w, gap) == pytest.approx(
            2 * _oracle(geo, w, mask, gap), rel=0.03)


@pytest.mark.parametrize(("w", "h", "t", "er", "gap", "mask_over_t", "dk", "base_frac"), [
    (0.09, 0.0764, 0.035, 3.91, None, 0.1, 1.5, None),    # the thinnest coat
    (0.5, 0.0764, 0.035, 3.91, None, 1.5, 5.0, None),     # the thickest, highest dk
    (0.15, 0.2, 0.0175, 4.4, None, 1.5, 3.8, 0.9),        # 0.5 oz, coat nearly planar
    (0.3, 0.2, 0.07, 4.4, None, 0.2, 3.3, 0.5),           # 2 oz
    (3.0, 1.5, 0.035, 4.5, None, 0.5, 3.8, 0.9),          # a wide trace on a 2-layer core
    (0.12, 0.1, 0.035, 10.2, None, 0.3, 5.0, 0.9),        # alumina-class laminate
    (0.1, 0.1, 0.035, 4.1, 0.02, 1.0, 4.2, None),         # the gap is filled with mask
    (0.15, 0.1, 0.0175, 4.1, 0.03, 0.5, 3.8, 0.9),
    (0.5, 0.2, 0.035, 3.5, 1.0, 1.0, 4.2, 0.05)])         # a thin coat on the laminate
def test_the_mask_ratio_over_its_range(w, h, t, er, gap, mask_over_t, dk, base_frac):
    """The masked / bare RATIO against the oracle's, over ``MASK_LIMITS``."""
    tm = mask_over_t * t
    base = None if base_frac is None else base_frac * (t + tm)
    assert not lm.mask_out_of_range(t, tm, dk, base)
    oracle = (fd_z0("microstrip", w, h, t, er, gap=gap, n=8, mask=(tm, dk), mask_base=base)
              / fd_z0("microstrip", w, h, t, er, gap=gap, n=8))
    got = (lm.microstrip_mask_ratio(w, h, t, er, tm, dk, base) if gap is None
           else lm.microstrip_pair_mask_ratio(w, gap, h, t, er, tm, dk, base)[0])
    assert got == pytest.approx(oracle, rel=lm.MASK_RATIO_ACCURACY_PCT / 100)


def test_a_mask_of_air_changes_nothing_and_the_result_is_repeatable():
    args = (0.15, 0.0994, 0.035, 4.1)
    assert lm.microstrip_mask_ratio(*args, 0.02, 1.0) == 1.0
    assert lm.microstrip_pair_mask_ratio(0.15, 0.15, *args[1:], 0.02, 1.0) == (1.0, 1.0)
    first = lm.microstrip_mask_ratio(*args, 0.01524, 3.8, 0.03048)
    lm.microstrip_mask_ratio.cache_clear()
    assert lm.microstrip_mask_ratio(*args, 0.01524, 3.8, 0.03048) == first   # bit for bit
    assert 0.90 < first < 0.96
    # thinner coat, lower dk: closer to bare copper
    assert first < lm.microstrip_mask_ratio(*args, 0.01, 3.8) < lm.microstrip_mask_ratio(
        *args, 0.01, 3.3) < 1.0


def test_jlcpcbs_two_thicknesses_are_not_one():
    """Why the catalog carries both: read as ONE thickness, JLCPCB's coat is
    1-3 % off on a narrow trace whichever figure is taken (measured in the
    oracle: 0.6 mil everywhere reads +2.2 % at 0.09 mm, 1.2 mil -1.4 %)."""
    geo = _outer("JLC04161H-1080", JLC)
    true = _oracle(geo, 0.09, JLC)
    thin = _oracle(geo, 0.09, SolderMask(0.01524, 3.8))
    thick = _oracle(geo, 0.09, SolderMask(0.03048, 3.8))
    assert 0.015 < thin / true - 1 < 0.03 and 0.008 < 1 - thick / true < 0.02
    assert masked_z0_for(geo, 0.09) == pytest.approx(true, rel=0.02)


# --- what "declared" means ---------------------------------------------------------

def test_a_mask_is_declared_only_with_a_thickness_and_a_dielectric_constant():
    assert declared_mask(0.01, None) is None          # what a new KiCad board writes
    assert declared_mask(None, 3.3) is None
    assert declared_mask(0, 3.3) is None
    assert declared_mask(0.01, 3.3) == SolderMask(0.01, 3.3)
    # the second thickness rides in the layer's material string
    assert declared_mask(0.01524, 3.8, mask_material(JLC)) == JLC
    assert mask_material(SolderMask(0.02, 3.8)) is None
    assert declared_mask(0.02, 3.8, "Dry Film") == SolderMask(0.02, 3.8)


def _spec(targets, **board):
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "J1", "value": "RF", "footprint": "0603", "at_mm": [110, 50]}],
        "nets": [{"name": "RF_FEED", "nodes": [["U1", "1"], ["J1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]}],
        "board": {"layers": 4, "controlled_impedance": True,
                  "impedance_targets": targets, **board}}


_MASK_LAYER = '(layer "F.Mask"\n\t\t\t\t(type "Top Solder Mask")\n\t\t\t\t(thickness 0.01)\n\t\t\t)'


def test_a_board_with_no_declared_mask_is_written_and_read_as_before(tmp_path):
    """The generic profile publishes nothing: the mask layer is the pre-SR-3120
    text, the stackup declares no mask, and the solve says its figure is bare
    copper — the same width as before."""
    r = build_project(_spec([{"net": "RF_FEED", "z0": 50, "layer": "F.Cu"}],
                            impedance_solve="width"),
                      tmp_path, project_name="g", schematic=False)
    text = (tmp_path / "g.kicad_pcb").read_text()
    assert _MASK_LAYER in text and "epsilon_r 3.8" not in text
    stack = parse_stackup(tmp_path / "g.kicad_pcb")
    assert all(ly.mask is None for ly in stack)
    t = r["controlled_impedance"]["targets"][0]
    assert t["solved_for"] == BASIS_BARE and "mask" not in t
    geo = layer_geometry(stack, "F.Cu")
    assert "mask" not in geo and impedance_basis(geo) == BASIS_BARE
    assert t["achieved_z0_ohm"] == pytest.approx(_z0_for(geo, t["width_mm"])[0], abs=0.01)
    assert line_reading(geo, 0.2) == {"z0_ohm": _z0_for(geo, 0.2)[0],
                                      "line_ohm": _z0_for(geo, 0.2)[0],
                                      "impedance_basis": BASIS_BARE}


def test_the_catalog_mask_is_declared_in_the_board_and_read_back(tmp_path):
    board = parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_4layer"})
    found = mask_declaration(board)
    assert found["source"] == "fab_catalog" and found["entry"] == "JLC04161H-3313"
    assert found["source_url"] == "https://jlcpcb.com/impedance"
    assert resolve_mask(board) == JLC
    build_project(_spec([], fab_profile="jlcpcb_4layer"), tmp_path, project_name="j",
                  schematic=False)
    text = (tmp_path / "j.kicad_pcb").read_text()
    assert ('(layer "F.Mask"\n\t\t\t\t(type "Top Solder Mask")\n\t\t\t\t(thickness 0.01524)\n'
            '\t\t\t\t(material "solder mask, 0.03048 mm over laminate")\n'
            '\t\t\t\t(epsilon_r 3.8)\n\t\t\t)') in text
    stack = parse_stackup(tmp_path / "j.kicad_pcb")
    assert stack[0].mask == JLC and stack[-1].mask == JLC
    assert layer_geometry(stack, "F.Cu")["mask"] == JLC.to_dict()
    assert "mask" not in layer_geometry(stack, "In1.Cu")


def test_the_spec_declares_its_own_mask_and_overrides_the_catalog():
    own = parse_board_spec({"layers": 2, "mask_thickness_mm": 0.02, "mask_epsilon_r": 3.5})
    assert mask_declaration(own) == {"thickness_mm": 0.02, "eps_r": 3.5, "source": "spec"}
    assert resolve_mask(parse_board_spec({"layers": 2, "mask_thickness_mm": 0.02})) is None
    both = parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_4layer",
                             "mask_epsilon_r": 3.4, "mask_over_laminate_mm": 0.025})
    assert resolve_mask(both) == SolderMask(0.01, 3.4, 0.025)
    # a thickness alone on a catalog board: that thickness, the fab's dk
    thick = parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_4layer",
                              "mask_thickness_mm": 0.02})
    assert resolve_mask(thick) == SolderMask(0.02, 3.8)
    # an explicit stackup is nobody's catalog entry
    explicit = parse_board_spec({
        "layers": 2, "fab_profile": "jlcpcb_2layer",
        "stackup": [{"name": "F.Cu", "kind": "copper", "thickness_mm": 0.035},
                    {"name": "dielectric 1", "kind": "dielectric", "thickness_mm": 1.5,
                     "epsilon_r": 4.5},
                    {"name": "B.Cu", "kind": "copper", "thickness_mm": 0.035}]})
    assert resolve_mask(explicit) is None


def test_every_catalog_fab_cites_where_its_mask_is_published():
    for name in CATALOG:
        m = load_catalog()[name].solder_mask
        assert m["source_url"].startswith("https://")
        assert m["retrieved"] in ("2026-12-01", "2026-12-24")
        assert m["published_as"]
    jlc, osh = load_catalog()["JLC-2L-1.6"], load_catalog()["OSHPark-4L-FR408HR"]
    assert jlc.mask() == JLC
    assert osh.mask() == SolderMask(0.0152, 4.5)      # one published thickness
    assert osh.solder_mask["epsilon_r_at_hz"] == 1e6  # … and a 1 MHz dk, said so


def test_a_catalog_mask_without_a_dielectric_constant_is_refused():
    import json

    from kicad_mcp.authoring.fab_stackup_catalog import CATALOG_PATH, CatalogError
    doc = json.loads(CATALOG_PATH.read_text())
    doc["fabs"]["jlcpcb"]["solder_mask"]["epsilon_r"] = None
    with pytest.raises(CatalogError, match="epsilon_r"):
        parse_catalog(doc)
    del doc["fabs"]["jlcpcb"]["solder_mask"]          # publishing nothing is fine
    assert parse_catalog(doc)["JLC-2L-1.6"].mask() is None


# --- solves target the masked figure, and say so ----------------------------------

def test_the_width_solve_targets_the_masked_impedance():
    """JLC04161H-3313 F.Cu, 50 ohm: 0.175 mm bare copper (SR-3037), 0.155 mm under
    JLCPCB's mask — and the oracle, with the mask, reads that width as 50."""
    t = solve_impedance_stackup(parse_board_spec({
        "layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
        "impedance_solve": "width",
        "impedance_targets": [{"net": "S", "z0": 50, "layer": "F.Cu"}]}))["targets"][0]
    assert t["status"] == "solved" and t["solved_for"] == BASIS_MASKED
    assert t["mask"] == JLC.to_dict()
    assert t["width_mm"] == pytest.approx(0.155, abs=0.002)
    assert t["achieved_z0_ohm"] == t["achieved_masked_ohm"] == pytest.approx(50.0, abs=0.1)
    assert t["achieved_bare_ohm"] == pytest.approx(53.2, abs=0.2)
    assert t["analysis_z0_ohm"] == pytest.approx(t["achieved_z0_ohm"], abs=0.02)
    assert t["model"]["mask_model"]["name"] == lm.MASK_MODEL
    geo = _outer("JLC04161H-3313", JLC)
    assert _oracle(geo, t["width_mm"], JLC) == pytest.approx(50.0, rel=0.03)
    # the bare-copper width, on the same layers with no mask declared
    assert solve_width_for_geometry(_outer("JLC04161H-3313", None), 50.0) == \
        pytest.approx(0.175, abs=0.001)


def test_an_inner_layer_solve_has_no_mask_to_speak_of():
    t = solve_impedance_stackup(parse_board_spec({
        "layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
        "impedance_solve": "width",
        "impedance_targets": [{"net": "S", "z0": 50, "layer": "In1.Cu"}]}))["targets"][0]
    assert t["status"] == "solved" and "solved_for" not in t and "mask" not in t
    assert t["width_mm"] == pytest.approx(0.130, abs=0.002)        # as SR-3037


def test_the_height_solve_targets_the_masked_impedance():
    r = solve_impedance_stackup(parse_board_spec({
        "layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
        "impedance_solve": "height",
        "impedance_targets": [{"net": "S", "z0": 50, "layer": "F.Cu", "width_mm": 0.2}]}))
    t = r["targets"][0]
    assert t["ok"] and t["solved_for"] == BASIS_MASKED
    assert t["achieved_z0_ohm"] == t["achieved_masked_ohm"] == pytest.approx(50.0, abs=0.1)
    assert t["achieved_bare_ohm"] > 52.0
    bare = solve_impedance_stackup(parse_board_spec({
        "layers": 4, "controlled_impedance": True,
        "impedance_solve": "height",
        "impedance_targets": [{"net": "S", "z0": 50, "layer": "F.Cu", "width_mm": 0.2}]}))
    assert bare["targets"][0]["solved_for"] == BASIS_BARE
    # under a mask the same width needs MORE dielectric for the same impedance
    assert t["solved_height_mm"] > 0.12 > 0.1


def test_the_differential_solve_targets_the_masked_impedance(tmp_path):
    spec = _spec([{"netclass": "DiffPair_USB", "zdiff": 90, "gap_mm": 0.15}],
                 fab_profile="jlcpcb_4layer", impedance_solve="width")
    spec["nets"] += [{"name": "USB_D+", "nodes": [["U1", "3"], ["J1", "3"]]},
                     {"name": "USB_D-", "nodes": [["U1", "4"], ["J1", "4"]]}]
    from kicad_mcp.authoring.diff_pair_impedance import solve_diff_pair_classes
    board = parse_board_spec(spec["board"])
    classes = [{"name": "DiffPair_USB", "track_width": 0.2, "diff_pair_width": 0.2,
                "diff_pair_gap": 0.15}]
    [rec] = solve_diff_pair_classes(board, classes, [])
    assert rec["solved_for"] == BASIS_MASKED and rec["mask"] == JLC.to_dict()
    assert rec["achieved_zdiff_ohm"] == rec["achieved_masked_ohm"] == pytest.approx(90, abs=0.3)
    assert rec["achieved_bare_ohm"] > 94
    geo = _outer("JLC04161H-3313", JLC)
    assert 2 * _oracle(geo, rec["width_mm"], JLC, 0.15) == pytest.approx(90.0, rel=0.03)
    bare = solve_width_for_geometry(_outer("JLC04161H-3313", None), 90.0, 0.15)
    assert rec["width_mm"] < bare - 0.015          # narrower than the bare-copper pair


# --- readers report both figures and say which is the line's ----------------------

@pytest.fixture(scope="module")
def masked_board(tmp_path_factory):
    out = tmp_path_factory.mktemp("masked")
    r = build_project(_spec([{"net": "RF_FEED", "z0": 50, "layer": "F.Cu"}],
                            fab_profile="jlcpcb_4layer", impedance_solve="width"),
                      out, project_name="m", schematic=False)
    return out / "m.kicad_pcb", r


def test_the_coupon_and_analyze_impedance_read_the_masked_line(masked_board, tmp_path):
    pcb, r = masked_board
    width = r["controlled_impedance"]["targets"][0]["width_mm"]
    c = emit_impedance_coupons(
        pcb, tmp_path / "coupon.kicad_pcb", run_drc=False,
        classes=[{"name": "RF", "z0_ohm": 50, "layer": "F.Cu"},
                 {"name": "USB", "kind": "differential", "z0_ohm": 90, "gap_mm": 0.15,
                  "layer": "F.Cu"},
                 {"name": "INNER", "z0_ohm": 50, "layer": "In1.Cu"}])
    assert c["ok"], c
    rf, usb, inner = c["classes"]
    assert rf["width_mm"] == pytest.approx(width, abs=0.001)
    assert rf["impedance_basis"] == usb["impedance_basis"] == BASIS_MASKED
    assert rf["analyzed_ohm"] == rf["masked_ohm"] == pytest.approx(50.0, abs=0.2)
    assert rf["bare_ohm"] == pytest.approx(53.2, abs=0.3)
    assert usb["analyzed_ohm"] == usb["masked_ohm"] == pytest.approx(90.0, abs=0.5)
    assert usb["bare_ohm"] > 94
    assert "impedance_basis" not in inner and "masked_ohm" not in inner
    assert rf["within_tolerance"] and usb["within_tolerance"] and inner["within_tolerance"]

    rep = analyze_impedance(c["coupon_pcb"], targets={"RF": 50.0}, diff_spacing_mm=0.15)
    assert rep["impedance_basis"] == BASIS_MASKED
    assert rep["solder_mask"] == {"F.Cu": JLC.to_dict(), "B.Cu": JLC.to_dict()}
    assert "z0_masked_ohm is the line's impedance" in rep["impedance_basis_note"]
    net = next(n for n in rep["nets"] if n["net"] == "RF")
    assert net["impedance_basis"] == BASIS_MASKED and net["mask"] == JLC.to_dict()
    assert net["z0_ohm"] == pytest.approx(53.2, abs=0.3)             # bare copper
    assert net["z0_masked_ohm"] == pytest.approx(50.0, abs=0.2)
    assert abs(net["deviation_pct"]) < 0.5 and net["within_tolerance"]   # on the masked
    inner_net = next(n for n in rep["nets"] if n["layer"] == "In1.Cu")
    assert "impedance_basis" not in inner_net and "z0_masked_ohm" not in inner_net


def test_the_order_note_and_its_table_say_which_figure_they_report(masked_board):
    pcb, _ = masked_board
    rec = stackup_record(pcb, "jlcpcb_4layer")
    imp = rec["impedance"]
    assert imp["impedance_basis"] == BASIS_MASKED and imp["solder_mask"] == JLC.to_dict()
    assert "under the solder mask the board's stackup declares" in imp["model"]
    [ref] = imp["reference"]
    assert ref["impedance_basis"] == BASIS_MASKED
    assert ref["masked_ohm"] == pytest.approx(50.0, abs=0.1) and ref["bare_ohm"] > 52.5
    [cls] = imp["classes"]
    assert cls["board_ohm"] == cls["masked_ohm"] and cls["bare_ohm"] > 52.5
    [row] = impedance_table(rec)
    assert row["impedance_basis"] == BASIS_MASKED
    assert row["computed_z_ohm"] == row["masked_z_ohm"] and row["bare_z_ohm"] > 52.5
    note = render_order_note(rec, "m")
    assert "under the solder mask" in note and "bare copper" in note
    assert "solder mask: 0.01524 mm over the copper, 0.03048 mm over the laminate" in note
    assert "retrieved 2026-12-24" in note


def test_a_board_without_a_mask_gets_a_bare_copper_note(tmp_path):
    build_project(_spec([{"net": "RF_FEED", "z0": 50, "layer": "F.Cu"}],
                        impedance_solve="width"),
                  tmp_path, project_name="g", schematic=False)
    rec = stackup_record(tmp_path / "g.kicad_pcb", None)
    assert rec["impedance"]["impedance_basis"] == BASIS_BARE
    assert rec["impedance"]["solder_mask"] is None
    assert "bare copper with no solder mask" in rec["impedance"]["model"]
    rep = analyze_impedance(tmp_path / "g.kicad_pcb")
    assert rep["impedance_basis"] == BASIS_BARE and rep["solder_mask"] is None
    assert "bare copper" in rep["impedance_basis_note"]


def test_recommend_stackup_checks_widths_under_the_candidates_mask():
    from kicad_mcp.authoring.stackup_recommend import recommend_stackup
    spec = _spec([{"net": "RF_FEED", "z0": 50, "layer": "F.Cu"}], fab_profile="jlcpcb_4layer")
    rep = recommend_stackup(spec)
    rows = [t for c in rep["candidates"]
            for t in (c["checks"]["impedance"].get("targets") or [])]
    assert rows and all(t["solved_for"] == BASIS_MASKED for t in rows if t["feasible"])
    solved = next(t for t in rows if t["feasible"])
    assert solved["achieved_masked_ohm"] == pytest.approx(50.0, abs=0.1)
    assert solved["achieved_bare_ohm"] > solved["achieved_masked_ohm"] + 1.0


def test_a_mask_the_model_cannot_read_is_said_not_guessed():
    """A coat far thicker than the copper is outside ``MASK_LIMITS``: no masked
    figure, the reason, and the basis falls back to bare copper."""
    stack = stack_layers(load_catalog()["JLC04161H-3313"].to_layers(), SolderMask(0.2, 3.8))
    geo = layer_geometry(stack, "F.Cu")
    assert impedance_basis(geo) == BASIS_BARE and masked_z0_for(geo, 0.2) is None
    read = line_reading(geo, 0.2)
    assert read["z0_masked_ohm"] is None and read["mask_status"] == "outside_model_range"
    assert "mask/t" in read["mask_reason"]
    assert read["line_ohm"] == read["z0_ohm"] == line_z0_for(geo, 0.2)


# --- which dielectric an inner trace is embedded in --------------------------------

def test_the_prepreg_side_is_where_an_inner_trace_is_embedded():
    assert embedded_side("prepreg", "core") == 0
    assert embedded_side("core", "prepreg") == 1
    # not recorded, or the same on both sides: the rule before the type was read
    for pair in (("core", "core"), ("prepreg", "prepreg"), (None, None), (None, "prepreg"),
                 ("core", None)):
        assert embedded_side(*pair) == 0


def _inner(name: str):
    """``(layer, geometry, type above, type below)`` per inner layer, the types
    read off the catalog rows — not through the code under test."""
    entry = load_catalog()[name]
    stack = stack_layers(entry.to_layers())
    rows = entry.rows
    out = []
    for i, row in enumerate(rows):
        if row["kind"] == "copper" and 0 < i < len(rows) - 1:
            out.append((row["name"], layer_geometry(stack, row["name"]),
                        rows[i - 1]["type"], rows[i + 1]["type"]))
    return out


@pytest.mark.parametrize("name", [n for n in CATALOG if load_catalog()[n].layers > 2])
def test_every_inner_layer_is_embedded_by_type_and_reads_like_the_2d_solver(name):
    """Every inner layer, both halves of the board (SR-3037 held the top half,
    where the old rule was right except on In2 of a 6-layer board)."""
    for layer, geo, above, below in _inner(name):
        want = 1 if (above, below) == ("core", "prepreg") else 0
        assert geo["embedded_in"] == want, (name, layer)
        (h1, h2), (e1, e2) = geo["heights_mm"], geo["eps_r_sides"]
        t = geo["copper_thickness_mm"]
        for w in (0.09, 0.3):
            oracle = fd_z0("stripline", w, h1, t, e1, h2, e2, embedded="h2" if want else "h1")
            assert _z0_for(geo, w)[0] == pytest.approx(oracle, rel=0.03), (name, layer, w)


def test_a_mirrored_inner_layer_reads_the_same_as_its_twin():
    """In2 of a 4-layer board is In1 upside down: before, its side walls were
    put in the 4.6 core and it read 0.2-0.7 % low."""
    stack = stack_layers(load_catalog()["JLC04161H-1080"].to_layers())
    in1, in2 = layer_geometry(stack, "In1.Cu"), layer_geometry(stack, "In2.Cu")
    assert (in1["embedded_in"], in2["embedded_in"]) == (0, 1)
    for w in (0.09, 0.2, 0.5):
        assert _z0_for(in2, w)[0] == pytest.approx(_z0_for(in1, w)[0], rel=1e-9)
        assert differential_z0_for(in2, w, 0.15) == pytest.approx(
            differential_z0_for(in1, w, 0.15), rel=1e-9)
    # What In2 reads with the copper in the core (the rule before SR-3120),
    # against the oracle with the copper in the prepreg. The oracle moves
    # 0.68 % between the two embeddings. The model's charge weighting moved
    # 2.0 % at SR-3120; since SR-3149 it weights by field energy and moves what the
    # oracle does.
    old = lm.offset_stripline(0.09, 1.265, 0.0764, 0.0152, 4.6, 3.91)[0]
    new = _z0_for(in2, 0.09)[0]
    oracle = fd_z0("stripline", 0.09, 1.265, 0.0152, 4.6, 0.0764, 3.91, embedded="h2")
    swapped = fd_z0("stripline", 0.09, 1.265, 0.0152, 4.6, 0.0764, 3.91, embedded="h1")
    assert 0.005 < new / old - 1 < 0.009
    assert new / old == pytest.approx(oracle / swapped, abs=0.001)
    assert abs(new / oracle - 1) < 0.01


def test_a_board_file_records_the_type_the_embedding_is_read_from(tmp_path):
    build_project(_spec([], fab_profile="jlcpcb_4layer"), tmp_path, project_name="j",
                  schematic=False)
    stack = parse_stackup(tmp_path / "j.kicad_pcb")
    assert [ly.dielectric_type for ly in stack if ly.kind == "dielectric"] == [
        "prepreg", "core", "prepreg"]
    assert layer_geometry(stack, "In2.Cu")["embedded_in"] == 1


def test_a_coat_the_panels_cannot_be_laid_on_is_an_error_not_a_number():
    with pytest.raises(ValueError, match="lower than the mask over the copper"):
        lm.microstrip_mask_ratio(0.2, 0.1, 0.035, 4.1, 0.01, 3.8, 0.05)
    with pytest.raises(ValueError, match="positive"):
        lm.microstrip_pair_mask_ratio(0.2, 0.15, 0.1, 0.035, 4.1, 0.0, 3.8)
    # … and a solve under a mask the model cannot read keeps the bare-copper height
    from kicad_mcp.analysis.impedance import solve_height_for_z0
    assert solve_height_for_z0(50.0, 0.2, 0.035, 4.1, mask=SolderMask(0.2, 3.8)) == \
        solve_height_for_z0(50.0, 0.2, 0.035, 4.1)
    assert solve_height_for_z0(50.0, 0.2, 0.035, 4.1, mask=JLC) > \
        solve_height_for_z0(50.0, 0.2, 0.035, 4.1)
