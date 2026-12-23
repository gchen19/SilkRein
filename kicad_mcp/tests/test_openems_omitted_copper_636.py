"""#636: copper the openEMS export leaves out is named, and a gate that solved an
antenna without part of its own copper does not pass it.

Through-hole pads, Bezier copper, text, a pad whose number its part uses again and
everything with no net were skipped with no word. No solver: the export's input stage
runs, the field solve is a double."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
from silkrein.em.openems import antenna_gate as ag
from silkrein.em.openems import run as run_mod
from silkrein.em.openems.export_stages import _export_inputs

from tests.conftest import requires_openems_bindings
from tests.test_antenna_gate import _series, _sweep_result
from tests.util.rebind import rebind_everywhere

FIXTURES = Path(__file__).parent / "fixtures"
IFA = FIXTURES / "openems_2442" / "ble_ifa.kicad_pcb"          # AE1 at y > 20, ground below
MATCHED = FIXTURES / "openems_2624" / "wifi5_matched.kicad_pcb"
F0, BAND = 2.45e9, [2.400e9, 2.4835e9]
PORT = {"at": [5.7838, 10.0], "width_mm": 2.949, "axis": "x"}
GROUND = (20.0, 8.0)           # far from the antenna, on every board here
NEAR = (12.0, 23.0)            # inside the arm, touching nothing drawn


def _pad(at, *, kind="smd", net='(net 2 "GND")', angle=0, layers='"F.Cu"', drill="", ref="J1"):
    return (f'(footprint "t:P" (layer "F.Cu") (at {at[0]} {at[1]}) '
            f'(property "Reference" "{ref}" (at 0 0) (layer "F.SilkS")) '
            f'(pad "1" {kind} rect (at 0 0 {angle}) (size 1.2 0.8) {drill} '
            f'(layers {layers}) {net}))')


def _curve(at):
    x, y = at
    return (f'(gr_curve (pts (xy {x} {y}) (xy {x} {y + 1}) (xy {x + 1} {y + 1}) (xy {x + 1} {y})) '
            '(stroke (width 0.3) (type solid)) (layer "F.Cu"))')


def _poly(at, net):
    x, y = at
    return (f'(zone {net} (layer "F.Cu") (polygon (pts (xy {x} {y}) (xy {x + 2} {y}) '
            f'(xy {x + 2} {y + 2}) (xy {x} {y + 2}))) '
            f'(filled_polygon (layer "F.Cu") (pts (xy {x} {y}) (xy {x + 2} {y}) '
            f'(xy {x + 2} {y + 2}) (xy {x} {y + 2}))))')


def _again(at):
    """A part's pad 1, and a stencil opening that carries the same number after it."""
    pad = _pad(at)
    paste = pad[pad.index("(pad"):].replace('"F.Cu"', '"F.Paste"')
    return pad[:-1] + paste


def _text(at, text="ANT", more=""):
    return (f'(gr_text "{text}" (at {at[0]} {at[1]}) (layer "F.Cu") '
            f'(effects (font (size 1 1) (thickness 0.2)) {more}))')


THT = {"kind": "thru_hole", "layers": '"*.Cu"', "drill": "(drill 0.5)"}
ITEMS = {
    # a through-hole pad is drawn since #659, unless it is turned or has no net
    "turned_tht_pad": lambda at: _pad(at, angle=45, **THT),
    "unnetted_tht_pad": lambda at: _pad(at, net="", **THT),
    "rotated_pad": lambda at: _pad(at, angle=45),
    "unnetted_pad": lambda at: _pad(at, net=""),
    "unnetted_track": lambda at: (f'(segment (start {at[0]} {at[1]}) (end {at[0] + 2} {at[1]}) '
                                  '(width 0.3) (layer "F.Cu"))'),
    "unnetted_zone": lambda at: _poly(at, '(net 0) (net_name "")'),
    "unnetted_via": lambda at: (f'(via (at {at[0]} {at[1]}) (size 0.6) (drill 0.3) '
                                '(layers "F.Cu" "B.Cu") (net 0))'),
    "curve": _curve,
    "repeated_pad": _again,
    "text": _text,
}
#: The kind of an item whose name here says more.
KIND = {"turned_tht_pad": "rotated_pad", "unnetted_tht_pad": "unnetted_pad"}
#: A word of each kind's line.
SAID = {"turned_tht_pad": "non-90° angles skipped", "unnetted_tht_pad": "pad(s) with no net",
        "rotated_pad": "non-90° angles skipped",
        "unnetted_pad": "pad(s) with no net", "unnetted_track": "track(s) with no net",
        "unnetted_zone": "pour(s) with no net", "unnetted_via": "via(s) with no net",
        "curve": "Bezier", "repeated_pad": "uses the pad number again",
        "text": "text(s) on a copper layer"}


def _board(tmp_path, *items, base=IFA):
    text = base.read_text().rstrip()
    assert text.endswith(")")
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(text[:-1] + "\n".join(items) + "\n)\n")
    return pcb


def _inputs(pcb, **kw):
    warnings: list = []
    kw = {"region_mm": None, "margin_mm": 0.0, "pour_geometry": "auto", **kw}
    return _export_inputs(pcb, warnings=warnings, **kw), warnings


# --- the census ---------------------------------------------------------------

@pytest.mark.parametrize("kind", ITEMS)
def test_every_kind_left_out_is_named(tmp_path, kind):
    """A 4 mm connector pad beside the antenna went missing with no warning."""
    assert not any(word in w for w in _inputs(IFA)[1] for word in SAID.values())
    said = _inputs(_board(tmp_path, ITEMS[kind](GROUND)))[1]
    lines = [w for w in said if any(word in w for word in SAID.values())]
    assert len(lines) == 1 and lines[0].startswith("1 ") and SAID[kind] in lines[0]


def test_a_census_lists_place_net_and_totals_and_stays_short(tmp_path):
    from silkrein.em.openems.omitted_copper import ITEMS_PER_KIND, census
    pads = [_pad((14 + i, 8), angle=45, ref=f"J{i}", **THT) for i in range(ITEMS_PER_KIND + 5)]
    got = census(_inputs(_board(tmp_path, *pads, _curve(GROUND)))[0].omitted)
    assert got["counts"] == {"rotated_pad": ITEMS_PER_KIND + 5, "curve": 1}
    assert len(got["items"]) == ITEMS_PER_KIND + 1
    assert got["items"][0] == {"kind": "rotated_pad", "ref": "J0", "pad": "1", "net": "GND",
                               "layer": "B.Cu,F.Cu", "at": [14.0, 8.0]}
    assert json.loads(json.dumps(got)) == got


@pytest.mark.parametrize("item", [
    _pad(GROUND, kind="np_thru_hole", layers='"*.Cu"', drill="(drill 1.2)", net=""),
    _pad(GROUND, net="", layers='"F.Paste"'),
    _pad(GROUND, net="", layers='"In7.Cu"'),
    # a hole drawn in a polygon's points is no track of the board
    ('(zone (net 2) (net_name "GND") (layer "F.Cu") (polygon (pts (xy 20 8) '
     '(arc (start 22 8) (mid 23 9) (end 22 10)) (xy 20 10))))'),
], ids=["non_plated_hole", "paste_only", "layer_not_on_the_board", "arc_of_a_pour"])
def test_what_is_not_missing_copper_is_not_counted(tmp_path, item):
    assert _inputs(_board(tmp_path, item))[0].omitted == []


def test_a_pad_under_drawn_copper_of_its_own_is_not_counted(tmp_path):
    cover = '(segment (start 18 8) (end 22 8) (width 3) (layer "F.Cu") (net {}))'
    turned = _pad(GROUND, angle=45)
    assert _inputs(_board(tmp_path, turned, cover.format(2)))[0].omitted == []
    assert len(_inputs(_board(tmp_path, turned, cover.format(1)))[0].omitted) == 1


def test_a_crop_and_a_pad_free_export_count_only_what_they_would_draw(tmp_path):
    pcb = _board(tmp_path, *(make(GROUND) for make in ITEMS.values()))
    assert len(_inputs(pcb)[0].omitted) == len(ITEMS)
    assert _inputs(pcb, region_mm=(0, 10, 15, 28))[0].omitted == []
    assert {r.kind for r in _inputs(pcb, draw_pads=False)[0].omitted} == {
        k for k in ITEMS if not k.endswith("_pad")}


def test_the_drawn_pad_of_a_repeated_number_is_not_counted(tmp_path):
    """The exporter keeps a part's last pad of a number; the others went unnamed."""
    first = _pad(GROUND)
    twin = first[first.index("(pad"):-1]
    far = f'{first[:-1]}{twin.replace("(at 0 0 0)", "(at 3 0 0)")})'
    [row] = _inputs(_board(tmp_path, far))[0].omitted
    assert (row.kind, row.ref, row.at) == ("repeated_pad", "J1", GROUND)
    # one that lies in the pad that is drawn is no copper missing
    under = f'{first[:-1]}{twin.replace("(size 1.2 0.8)", "(size 2 2)")})'
    assert _inputs(_board(tmp_path, under))[0].omitted == []


@pytest.mark.parametrize(("item", "box"), [
    (_text(GROUND), (18.65, 7.5, 21.35, 8.5)),
    (_text(GROUND, more="(justify left)"), (20.0, 7.5, 22.7, 8.5)),
    (_text(GROUND, more="(justify left mirror)"), (17.3, 7.5, 20.0, 8.5)),
    (_text(GROUND).replace("(at 20.0 8.0)", "(at 20.0 8.0 90)"), (19.5, 6.65, 20.5, 9.35)),
    ('(gr_text_box "A" (start 20 8) (end 22 9) (layer "F.Cu"))', (20.0, 8.0, 22.0, 9.0)),
    # a footprint's text turns about it, and its angle is the board's
    (_pad(GROUND).replace("(at 20.0 8.0)", "(at 20.0 8.0 90)").replace(
        '(at 0 0) (layer "F.SilkS"))', '(at 2 0 90) (layer "F.Cu"))'), (19.5, 5.1, 20.5, 6.9)),
])
def test_a_text_is_placed_where_it_is_plotted(tmp_path, item, box):
    from silkrein.analysis.analysis.antenna_rules import _bbox
    [row] = _inputs(_board(tmp_path, item))[0].omitted
    assert row.kind == "text" and _bbox(row.polys[0]) == pytest.approx(box)
    assert row.ref == ("J1" if "footprint" in item else None)


@pytest.mark.parametrize("hide", ["(hide yes)", "hide"])
def test_a_hidden_or_silkscreen_text_is_not_counted(tmp_path, hide):
    silk = _text(GROUND).replace("F.Cu", "F.SilkS")
    assert _inputs(_board(tmp_path, _text(GROUND, more=hide), silk))[0].omitted == []


@requires_openems_bindings
def test_the_census_reaches_the_model_and_moves_nothing_it_draws(tmp_path):
    from silkrein.em.openems import export_to_csxcad

    def drawn(pcb):
        m = export_to_csxcad(pcb, draw_pads=True, honor_copper_keepouts=True)
        prims = [(p.GetName(), q.GetPriority(), str(q.GetBoundBox()))
                 for p in m.csx.GetAllProperties() for q in p.GetAllPrimitives()]
        return m, (prims, m.metal_edges_x, m.metal_edges_y)
    # a via inside the ground pour, or a pad inside the no-net one (the pour is laid beside
    # them for that), makes the fill stale, which does redraw the pours
    kinds = [k for k in ITEMS if k != "unnetted_via"]
    clean, base = drawn(IFA)
    model, same = drawn(_board(tmp_path, *(
        ITEMS[k](GROUND if k != "unnetted_zone" else (GROUND[0] + 5, GROUND[1])) for k in kinds)))
    assert same == base
    assert clean.summary["omitted_copper"] == {"items": [], "counts": {}}
    assert model.summary["omitted_copper"]["counts"] == Counter(KIND.get(k, k) for k in kinds)


# --- the gate -----------------------------------------------------------------

def _gate(monkeypatch, pcb, **kw):
    """The gate on ``pcb`` with a good sweep, carrying the census the export takes."""
    sim = _sweep_result(_series(kw.get("f0_hz", F0), 45.0), kw.get("f0_hz", F0))
    sim["loss_model"] = {"copper_conductivity_s_per_m": 5.8e7, "loss_tangent": 0.02,
                         "dielectric_model": "kappa"}
    inputs, sim["warnings"] = _inputs(pcb)
    if hasattr(inputs, "omitted"):                # the tree before #636 has none
        from silkrein.em.openems.omitted_copper import census
        sim["omitted_copper"] = census(inputs.omitted)
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", lambda *a, **k: sim)
    return ag.antenna_gate(pcb, **{"antenna_ref": "AE1", "f0_hz": F0, "band_hz": BAND,
                                   "port": PORT, **kw})


@pytest.mark.parametrize("kind", [k for k in ITEMS if k != "repeated_pad"])
def test_copper_missing_from_the_antenna_voids_the_verdict(monkeypatch, tmp_path, kind):
    """The gate passed a solve that did not contain the pad over the radiator."""
    r = _gate(monkeypatch, _board(tmp_path, ITEMS[kind](NEAR)))
    assert r["passed"] is False
    assert any("left out copper of the antenna" in x for x in r["reasons"]), r["reasons"]
    zin = json.loads(ag.zin_path_for(r["pcb"]).read_text())["antennas"]["AE1"]
    assert any("left out copper" in x for x in zin["rig_reasons"])


def test_the_refusal_is_about_the_run_not_the_antenna(monkeypatch, tmp_path):
    r = _gate(monkeypatch, _board(tmp_path, ITEMS["curve"](NEAR)))
    # the static rules may refuse the board as well; the curve they do not see
    assert r["refused_on"] == "rig", r["reasons"]


@pytest.mark.parametrize("kind", ITEMS)
def test_copper_missing_elsewhere_is_a_warning_the_record_and_fab_keep(
        monkeypatch, tmp_path, kind):
    """It was in the nested ``sim_warnings`` at best, and in neither the record nor fab."""
    pcb = _board(tmp_path, ITEMS[kind](GROUND))
    r = _gate(monkeypatch, pcb)
    assert r["passed"] is True, r["reasons"]
    assert any(SAID[kind] in w for w in r["warnings"]), r["warnings"]
    fab = ag.check_antenna_verdicts(pcb, [{"ref": "AE1", "f0_hz": F0, "band_hz": BAND}])
    assert fab["ok"] is True, fab["antennas"]
    assert any(SAID[kind] in w for w in fab["warnings"])
    kept = json.loads(ag.verdict_path_for(pcb).read_text())["antennas"]["AE1"]["omitted_copper"]
    assert kept["counts"] == {KIND.get(kind, kind): 1}
    assert kept["on_antenna"] == [] and "items" not in kept


@pytest.mark.parametrize("net", ['(net 1 "RF_ANT")', '(net 3 "RF_IN")', '(net 2 "GND")'])
def test_a_connector_pad_away_from_the_antenna_is_a_note_on_any_net(monkeypatch, tmp_path, net):
    """Feed and ground pads at the far end of the board are behind the measured port."""
    assert net in MATCHED.read_text()
    r = _gate(monkeypatch, _board(tmp_path, _pad((8, 12), angle=45, net=net), base=MATCHED),
              f0_hz=5.5e9, band_hz=[5.4e9, 5.6e9])
    assert not any("left out copper" in x for x in r["reasons"])
    assert any("J1.1" in w for w in r["warnings"])


@pytest.mark.parametrize("structure", ["dipole", "monopole"])
def test_the_shield_lands_of_the_synthesizers_own_ufl_are_a_note(monkeypatch, tmp_path, structure):
    """A u.FL numbers both its shield lands 2, and the exporter draws the last one."""
    from silkrein.em.openems import planar_antenna as pa
    pcb, sub = tmp_path / "ufl.kicad_pcb", pa.resolve_substrate("fr4")
    pa.emit_planar_antenna_board(pa.antenna_layout(structure, F0, sub, feed="ufl"), sub, pcb)
    r = _gate(monkeypatch, pcb, port=pa.gap_port_from_board(pcb))
    assert r["passed"] is True, r["reasons"]
    assert any("J1.2" in w for w in r["warnings"])


@pytest.mark.parametrize(("at", "refused"), [("20 8 0", False), ("12 23 0", True)])
def test_the_antennas_own_name_in_copper_counts_only_on_the_antenna(
        monkeypatch, tmp_path, at, refused):
    name = '(property "Reference" "AE1" (at 1.5 30.1802 0) (layer "F.SilkS")'
    text = IFA.read_text()
    assert text.count(name) == 1
    pcb = tmp_path / "n.kicad_pcb"
    pcb.write_text(text.replace(name, f'(property "Reference" "AE1" (at {at}) (layer "F.Cu")'))
    r = _gate(monkeypatch, pcb)
    assert any("text(s)" in w for w in r["warnings"])
    assert any("left out copper of the antenna" in x for x in r["reasons"]) is refused


@pytest.mark.parametrize("joined", [False, True])
def test_a_chip_antennas_no_connect_land_is_a_note_until_copper_meets_it(tmp_path, joined):
    """The product's own chip-antenna boards leave the land without a net, as the
    datasheet asks. A track that runs onto it is copper of the antenna."""
    from silkrein.em.openems.chip_antenna_static import emit_chip_antenna_board
    from silkrein.em.openems.omitted_copper import census, gate_view
    pcb = tmp_path / "chip.kicad_pcb"
    emit_chip_antenna_board("2450AT18A100", pcb)
    [land] = [r for r in _inputs(pcb)[0].omitted if r.kind == "unnetted_pad"]
    if joined:
        x, y = land.at
        pcb.write_text(pcb.read_text().rstrip()[:-1] + f"(segment (start {x} {y}) "
                       f'(end {x} {y - 2}) (width 0.3) (layer "{land.layers[0]}") (net 0))\n)\n')
    seen = gate_view(census(_inputs(pcb)[0].omitted), pcb, "AE1")
    assert any("AE1.2" in w for w in seen["warnings"])
    assert any("AE1.2" in r for r in seen["reasons"]) is joined


# --- an antenna no footprint names --------------------------------------------

def _hand_drawn(tmp_path, *items):
    """The IFA as board graphics on a feed track, with no AE1 and no rule area."""
    text = IFA.read_text()
    a, k = text.index("\t(footprint "), text.index('\t(zone (net 0) (net_name "")')
    b, m = text.index("\n\t)\n", a) + 3, text.index("\n\t(gr_line", k)
    arms = [ln.strip().replace("fp_poly", "gr_poly") for ln in text[a:b].splitlines()
            if "fp_poly" in ln and '"F.Cu"' in ln]
    assert len(arms) == 3
    arms.append('(gr_line (start 5.7838 19.8) (end 5.7838 21) (stroke (width 1) (type solid)) '
                '(layer "F.Cu"))')                       # what AE1's feed pad joined
    drawn = tmp_path / "hand_base.kicad_pcb"
    drawn.write_text(text[:a] + "\n".join(arms) + text[b:k] + text[m:])
    return _board(tmp_path, *items, base=drawn)


def _area(x0, y0, x1, y1):
    return ('(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (keepout (tracks not_allowed) '
            '(vias not_allowed) (pads allowed) (copperpour not_allowed) (footprints allowed)) '
            f'(polygon (pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))))')


@pytest.mark.parametrize("kind", ["turned_tht_pad", "text"])
@pytest.mark.parametrize("ground", ["GND", "SGND"])
def test_a_screws_rule_area_is_not_the_hand_drawn_antennas(monkeypatch, tmp_path, kind, ground):
    """With no footprint to name, every rule area on the board was the antenna's."""
    pts = "".join(f"(xy {x} {y})" for x, y in
                  ((1, 5), (23, 5), (23, 7), (3, 7), (3, 21.5), (1, 21.5)))
    short = (f'(zone (net 2) (net_name "GND") (layer "F.Cu") (polygon (pts {pts})) '
             f'(filled_polygon (layer "F.Cu") (pts {pts})))')         # from the arm to the screw
    pcb = _hand_drawn(tmp_path, ITEMS[kind](GROUND), short, _area(17, 5, 23, 11),
                      _area(0, 20, 35, 28.9))
    pcb.write_text(pcb.read_text().replace('"GND"', f'"{ground}"'))
    r = _gate(monkeypatch, pcb, antenna_ref="ANT1")
    assert r["passed"] is True, r["reasons"]
    assert any(SAID[kind] in w for w in r["warnings"])


@pytest.mark.parametrize("area", [(0, 20, 35, 28.9), (10, 21.5, 20, 28.9)])
@pytest.mark.parametrize("kind", ["turned_tht_pad", "text"])
def test_the_rule_area_over_the_hand_drawn_antenna_is_its_own(monkeypatch, tmp_path, kind, area):
    """Its graphics carry no net: the arm is the antenna's because it meets the feed."""
    pcb = _hand_drawn(tmp_path, ITEMS[kind](NEAR), _area(*area))
    r = _gate(monkeypatch, pcb, antenna_ref="ANT1")
    assert r["passed"] is False and r["refused_on"] == "rig"
    assert any("left out copper of the antenna" in x for x in r["reasons"])


def test_a_solve_without_a_census_is_graded_as_before(monkeypatch):
    sim = _sweep_result(_series(F0, 45.0), F0)
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", lambda *a, **k: sim)
    r = ag.antenna_gate(IFA, antenna_ref="AE1", f0_hz=F0, band_hz=BAND, port=PORT,
                        write_verdict=False)
    assert r["passed"] is True and r["omitted_copper"] is None


def test_an_item_past_the_short_list_still_voids_the_verdict(monkeypatch, tmp_path):
    """The result lists ten of a kind; the gate reads them all from the board."""
    far = [_pad((14 + i, 8), angle=45, ref=f"J{i}") for i in range(12)]
    r = _gate(monkeypatch, _board(tmp_path, *far, _pad(NEAR, angle=45, ref="J99")))
    assert any("left out copper" in x and "J99.1" in x for x in r["reasons"]), r["reasons"]


def test_the_library_antennas_through_hole_short_is_no_longer_missing():
    """TI's SWRA117D footprint grounds its radiator through a plated pad (#659)."""
    from silkrein.em.openems.omitted_copper import census, gate_view
    tag = (Path(__file__).resolve().parents[2] / "experiments" / "asset_tag_ble_2026-07-25"
           / "boards" / "tag_pcb_antenna" / "tag_pcb_antenna.kicad_pcb")
    view = gate_view(census(_inputs(tag)[0].omitted), tag, "E1",
                     radiator_bbox=[5.15, 3.05, 19.55, 8.45], recipe={"draw_pads": True})
    assert view["record"]["on_antenna"] == [] and view["reasons"] == []
    assert view["record"]["counts"]                       # the rest is still named


def test_a_record_from_before_659_still_names_its_through_hole_pads():
    from silkrein.em.openems.omitted_copper import recorded_warnings
    [line] = recorded_warnings({"counts": {"tht_pad": 1}, "refs": {"tht_pad": ["E1.2"]}})
    assert "through-hole pad(s) not drawn" in line and "E1.2" in line
