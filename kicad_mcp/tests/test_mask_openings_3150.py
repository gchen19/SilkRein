"""SR-3150 (item 1) — a trace under a solder-mask opening is bare copper.

Since SR-3120 a declared solder mask was taken to cover every outer-layer trace.
The readers now test each routed outer-layer track against the openings on its
side of the board (``analysis.mask_openings``) and read the open length on the
bare-copper figure:

* what opens the mask — mask-layer graphics, pad apertures with their margins,
  a track that lists the mask layer, the stored fill of a mask-layer zone — is
  checked point by point against KiCad's own ``F.Mask`` gerber;
* the test is on the track's FULL WIDTH (a window narrower than the trace is
  "partly open" and stays on the masked figure);
* a net that is partly open is two sections: both figures and both lengths are
  reported, ``impedance_basis`` names the longer section, nothing is blended,
  and the delay is the sum of the two sections';
* with no mask declared, or no opening over a track, every figure is what it
  was.
"""
from __future__ import annotations

import math
import shutil
import subprocess

import pytest
from silkrein.core import sexpr
from silkrein.core.analysis.mask_openings import (
    TOL_MM,
    read_mask_openings,
    track_open_lengths,
)

from kicad_mcp.analysis.ibis_link import line_from_board
from kicad_mcp.analysis.impedance import (
    BASIS_BARE,
    BASIS_MASKED,
    _z0_for,
    analyze_impedance,
    analyze_length_match,
    layer_geometry,
    line_reading,
    masked_eps_eff_for,
    parse_stackup,
    propagation_delay_ps_per_mm,
    solve_width_for_geometry,
)
from kicad_mcp.analysis.pdn import _parse_pcb

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

_MASK = '(thickness 0.02) (material "solder mask") (epsilon_r 3.8)'
#: The width the fixtures route at: 54.5 ohm bare, 52.7 ohm masked on 0.2 mm of FR4.
W = 0.3


def _board(items: str, *, mask: str = _MASK, clearance: float = 0.0) -> str:
    """A 2-layer 40 x 30 mm board at (0, 0) with ``items`` on it. ``mask`` is
    what each mask layer of the stackup declares ('' declares nothing)."""
    return f'''(kicad_pcb
	(version 20241229)
	(generator "test_3150")
	(generator_version "9.0")
	(general (thickness 0.31) (legacy_teardrops no))
	(paper "A4")
	(layers
		(0 "F.Cu" signal)
		(2 "B.Cu" signal)
		(1 "F.Mask" user)
		(3 "B.Mask" user)
		(25 "Edge.Cuts" user)
		(35 "F.Fab" user)
	)
	(setup
		(stackup
			(layer "F.Mask" (type "Top Solder Mask") {mask or "(thickness 0.01)"})
			(layer "F.Cu" (type "copper") (thickness 0.035))
			(layer "dielectric 1" (type "core") (thickness 0.2) (material "FR4")
				(epsilon_r 4.4) (loss_tangent 0.02))
			(layer "B.Cu" (type "copper") (thickness 0.035))
			(layer "B.Mask" (type "Bottom Solder Mask") {mask or "(thickness 0.01)"})
			(copper_finish "None")
			(dielectric_constraints no)
		)
		(pad_to_mask_clearance {clearance})
	)
	(net 0 "")
	(net 1 "GND")
	(net 2 "SIG")
	(net 3 "REF")
	(net 4 "OTHER")
	(net 5 "CLK_P")
	(net 6 "CLK_N")
	(gr_rect (start 0 0) (end 40 30) (stroke (width 0.1) (type default)) (fill no)
		(layer "Edge.Cuts"))
	(zone (net 1) (net_name "GND") (layer "B.Cu")
		(polygon (pts (xy 1 1) (xy 39 1) (xy 39 29) (xy 1 29))))
{items}
)
'''


def _seg(x0, y0, x1, y1, net=2, layer='(layer "F.Cu")', width=W, extra=""):
    return (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width {width}) {layer} '
            f'{extra} (net {net}))\n')


def _rect(x0, y0, x1, y1, layer="F.Mask", fill="yes", width=0):
    return (f'\t(gr_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width {width}) '
            f'(type solid)) (fill {fill}) (layer "{layer}"))\n')


def _fp(ref: str, x: float, y: float, body: str, rot: float = 0, margin: str = "") -> str:
    return (f'\t(footprint "t:{ref}" (layer "F.Cu") (at {x} {y} {rot})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.Fab") (hide yes)\n'
            f'\t\t\t(effects (font (size 0.5 0.5) (thickness 0.08))))\n'
            f'\t\t{margin}\n\t\t{body}\n\t)\n')


#: SIG: 20 mm on F.Cu at y = 10; REF: the same line at y = 20 with nothing over it.
_LINES = _seg(10, 10, 30, 10) + _seg(10, 20, 30, 20, net=3)


def _write(tmp_path, name: str, items: str, **kw):
    path = tmp_path / f"{name}.kicad_pcb"
    path.write_text(_board(items, **kw))
    return path


def _net(rep: dict, name: str = "SIG") -> dict:
    return next(n for n in rep["nets"] if n["net"] == name)


def _figures(pcb) -> tuple[float, float, float, float]:
    """``(bare Z0, masked Z0, bare ps/mm, masked ps/mm)`` of the fixtures' line."""
    geo = layer_geometry(parse_stackup(pcb), "F.Cu")
    reading = line_reading(geo, W)
    return (reading["z0_ohm"], reading["z0_masked_ohm"],
            propagation_delay_ps_per_mm(_z0_for(geo, W)[1]),
            propagation_delay_ps_per_mm(masked_eps_eff_for(geo, W)))


#: Every key a masked outer-layer row carried before SR-3150, in order.
_ROW_KEYS = ["net", "kind", "layer", "width_mm", "height_mm", "eps_r", "z0_ohm",
             "impedance_basis", "mask", "z0_masked_ohm", "status", "target_ohm",
             "deviation_pct", "within_tolerance", "eps_eff", "delay_ps_per_mm",
             "length_mm", "delay_ps", "delay_basis", "eps_eff_masked",
             "delay_masked_ps_per_mm", "delay_masked_ps", "suggested_width_mm",
             "multi_layer", "reference_coverage"]     # the last since #861


# --- covered: nothing moves ---------------------------------------------------

def test_a_covered_net_reports_what_it_reported(tmp_path):
    """A mask, and openings that are not over the track (one beside it, one on
    the other side of the board, the landing pads of its own net): the row has
    the keys it had and reads the masked figure."""
    plain = _write(tmp_path, "plain", _LINES)
    pads = (_fp("J1", 10, 10, '(pad "1" smd rect (at 0 0) (size 1.5 1.5) '
                '(layers "F.Cu" "F.Mask") (solder_mask_margin 0.1) (net 2 "SIG"))')
            + _fp("J2", 30, 10, '(pad "1" thru_hole circle (at 0 0) (size 1.5 1.5) '
                  '(drill 0.8) (layers "*.Cu" "*.Mask") (net 2 "SIG"))'))
    busy = _write(tmp_path, "busy", _LINES + _rect(12, 12, 28, 14)
                  + _rect(12, 9, 28, 11, layer="B.Mask") + pads)
    a, b = analyze_impedance(plain), analyze_impedance(busy)
    for rep in (a, b):
        row = _net(rep)
        assert list(row) == _ROW_KEYS
        assert row["impedance_basis"] == row["delay_basis"] == BASIS_MASKED
        assert rep["mask_openings"]["checked"] is True
        assert rep["mask_openings"]["nets_under_an_opening"] == []
    assert a["nets"] == b["nets"] and a["worst"] == b["worst"]
    assert b["mask_openings"]["openings"] == {
        "F.Mask": {"graphic_rect": 1, "pad": 2}, "B.Mask": {"graphic_rect": 1, "pad": 1}}
    # the same line with no opening anywhere is the SR-3120 / SR-3147 reading
    bare, masked, _, masked_ps = _figures(plain)
    row = _net(a)
    assert row["z0_ohm"] == round(bare, 2) and row["z0_masked_ohm"] == round(masked, 2)
    assert row["deviation_pct"] == round((masked - 50.0) / 50.0 * 100.0, 1)
    assert row["delay_masked_ps"] == pytest.approx(20.0 * masked_ps, abs=0.006)
    lm = analyze_length_match(busy, {"g": ["SIG", "REF"]})
    assert lm["mask_openings"]["nets_under_an_opening"] == []
    assert [sorted(leg) for leg in lm["groups"][0]["legs"]] == [
        ["delay_basis", "delay_masked_ps", "delay_ps", "length_mm", "net"]] * 2
    assert lm["groups"][0]["skew_ps"] == 0.0
    line = line_from_board(str(busy), "SIG")
    assert line["z0_ohm"] == row["z0_masked_ohm"] and line["delay_ps"] == row["delay_masked_ps"]
    assert "mask_coverage" not in line and line["warnings"] == []


def test_a_board_that_declares_no_mask_is_not_read_for_openings(tmp_path):
    """No ``epsilon_r`` on the mask layers: bare copper everywhere, as before,
    whatever is drawn on ``F.Mask`` — and no ``mask_openings`` block."""
    plain = _write(tmp_path, "plain", _LINES, mask="")
    opened = _write(tmp_path, "opened", _LINES + _rect(9, 9, 31, 11), mask="")
    a, b = analyze_impedance(plain), analyze_impedance(opened)
    assert "mask_openings" not in a and "mask_openings" not in b
    assert a["nets"] == b["nets"]
    assert _net(b)["impedance_basis"] == BASIS_BARE and "mask_coverage" not in _net(b)
    la = analyze_length_match(plain, {"g": ["SIG", "REF"]})
    lb = analyze_length_match(opened, {"g": ["SIG", "REF"]})
    assert "mask_openings" not in lb and la["groups"] == lb["groups"]


# --- fully open ---------------------------------------------------------------

def test_a_fully_open_net_reads_the_bare_figure(tmp_path):
    pcb = _write(tmp_path, "open", _LINES + _rect(9, 9, 31, 11))
    bare, masked, bare_ps, _ = _figures(pcb)
    rep = analyze_impedance(pcb, tolerance_pct=0.5)
    row, ref = _net(rep), _net(rep, "REF")
    assert rep["mask_openings"]["nets_under_an_opening"] == ["SIG"]
    assert row["mask_coverage"] == "open"
    assert row["mask_open_length_mm"] == pytest.approx(20.0, abs=TOL_MM)
    assert row["mask_covered_length_mm"] == pytest.approx(0.0, abs=TOL_MM)
    assert "other_section" not in row and "mask_partly_open_length_mm" not in row
    # both figures stay on the row; the basis says which is the line's
    assert row["z0_ohm"] == round(bare, 2) and row["z0_masked_ohm"] == round(masked, 2)
    assert row["impedance_basis"] == BASIS_BARE and ref["impedance_basis"] == BASIS_MASKED
    assert row["deviation_pct"] == round((bare - 50.0) / 50.0 * 100.0, 1)
    assert ref["deviation_pct"] == round((masked - 50.0) / 50.0 * 100.0, 1)
    assert bare > masked * 1.02
    # the delay is the bare one, and the masked figure still rides beside it
    assert row["delay_basis"] == BASIS_BARE
    assert row["delay_line_ps"] == row["delay_ps"] == pytest.approx(20 * bare_ps, abs=0.006)
    assert row["delay_masked_ps"] == ref["delay_masked_ps"] > row["delay_ps"]
    # the suggested width is the one whose BARE impedance is the target
    geo = layer_geometry(parse_stackup(pcb), "F.Cu")
    assert not row["within_tolerance"] and not ref["within_tolerance"]
    assert row["suggested_width_mm"] == round(
        solve_width_for_geometry({**geo, "mask": None}, 50.0), 3)
    assert ref["suggested_width_mm"] == round(solve_width_for_geometry(geo, 50.0), 3)
    assert row["suggested_width_mm"] > ref["suggested_width_mm"]
    assert rep["worst"]["net"] == "SIG" and rep["worst"]["mask_coverage"] == "open"
    line = line_from_board(str(pcb), "SIG")
    assert line["impedance_basis"] == line["delay_basis"] == BASIS_BARE
    assert line["z0_ohm"] == row["z0_ohm"] and line["delay_ps"] == row["delay_ps"]
    assert line["eps_eff"] == row["eps_eff"] and line["mask_coverage"] == "open"


# --- partly open: two sections, nothing blended ---------------------------------

@pytest.mark.parametrize(("x1", "leads"), [(18.0, BASIS_MASKED), (22.0, BASIS_BARE)])
def test_a_partly_open_net_reports_both_sections_and_the_longer_one_leads(
        tmp_path, x1, leads):
    """A rectangle from before the track's start to ``x1``: ``x1 - 10`` mm open,
    the rest covered. 8 of 20 mm: the masked figure leads; 12 of 20: the bare."""
    pcb = _write(tmp_path, "half", _LINES + _rect(5, 9, x1, 11))
    bare, masked, bare_ps, masked_ps = _figures(pcb)
    open_mm, rest = x1 - 10.0, 30.0 - x1
    rep = analyze_impedance(pcb)
    row = _net(rep)
    assert row["mask_coverage"] == "mixed"
    assert row["mask_open_length_mm"] == pytest.approx(open_mm, abs=TOL_MM)
    assert row["mask_covered_length_mm"] == pytest.approx(rest, abs=TOL_MM)
    assert row["length_mm"] == 20.0
    # no blended impedance: the two figures are the two sections'
    assert row["z0_ohm"] == round(bare, 2) and row["z0_masked_ohm"] == round(masked, 2)
    assert row["impedance_basis"] == leads
    lead_z, other_z = (masked, bare) if leads == BASIS_MASKED else (bare, masked)
    assert row["deviation_pct"] == round((lead_z - 50.0) / 50.0 * 100.0, 1)
    other = row["other_section"]
    assert other["basis"] == (BASIS_BARE if leads == BASIS_MASKED else BASIS_MASKED)
    assert other["z0_ohm"] == round(other_z, 2)
    assert other["length_mm"] == pytest.approx(min(open_mm, rest), abs=TOL_MM)
    assert other["deviation_pct"] == round((other_z - 50.0) / 50.0 * 100.0, 1)
    # the verdict is the leading section's; the other carries its own
    mid = (abs(bare - 50.0) + abs(masked - 50.0)) / 2 / 50.0 * 100.0
    tight = _net(analyze_impedance(pcb, tolerance_pct=mid))
    lead_ok = abs(lead_z - 50.0) < abs(other_z - 50.0)
    assert tight["within_tolerance"] is lead_ok
    assert tight["other_section"]["within_tolerance"] is (not lead_ok)
    # the delay is a sum over the sections, and says so
    assert row["delay_basis"] == "mixed"
    assert row["delay_line_ps"] == pytest.approx(
        open_mm * bare_ps + rest * masked_ps, abs=0.012)
    assert row["delay_ps"] < row["delay_line_ps"] < row["delay_masked_ps"]
    assert row["delay_ps"] == pytest.approx(20 * bare_ps, abs=0.006)
    assert row["delay_masked_ps"] == pytest.approx(20 * masked_ps, abs=0.006)
    assert "other_section carries the shorter" in rep["impedance_basis_note"]


def test_the_length_match_and_the_ibis_line_take_the_sectioned_delay(tmp_path):
    pcb = _write(tmp_path, "half", _LINES + _rect(5, 9, 18, 11))
    _, _, bare_ps, masked_ps = _figures(pcb)
    row = _net(analyze_impedance(pcb))
    rep = analyze_length_match(pcb, {"g": ["SIG", "REF"]})
    assert rep["mask_openings"]["nets_under_an_opening"] == ["SIG"]
    assert "delay_line_ps" in rep["delay_basis_note"]
    group = rep["groups"][0]
    sig, ref = group["legs"]
    assert sig["delay_basis"] == "mixed" and ref["delay_basis"] == BASIS_MASKED
    assert sig["mask_open_length_mm"] == pytest.approx(8.0, abs=TOL_MM)
    assert sig["mask_covered_length_mm"] == pytest.approx(12.0, abs=TOL_MM)
    assert sig["delay_line_ps"] == row["delay_line_ps"]
    assert "delay_line_ps" not in ref and "mask_coverage" not in ref
    # two legs of one length and one width: the skew is the opening's 8 mm
    assert group["length_spread_mm"] == 0.0 and group["skew_bare_ps"] == 0.0
    assert group["skew_ps"] == pytest.approx(8.0 * (masked_ps - bare_ps), abs=0.021)
    assert group["skew_ps"] > 0.5 and group["delay_basis"] == BASIS_MASKED
    assert analyze_length_match(pcb, {"g": ["SIG", "REF"]},
                                tolerance_ps=group["skew_ps"] / 2)["all_matched"] is False
    assert analyze_length_match(pcb, {"g": ["SIG", "REF"]},
                                tolerance_ps=group["skew_ps"] * 2)["all_matched"] is True

    line = line_from_board(str(pcb), "SIG")
    assert line["z0_ohm"] == row["z0_masked_ohm"] and line["impedance_basis"] == BASIS_MASKED
    assert line["delay_ps"] == row["delay_line_ps"] and line["delay_basis"] == "mixed"
    assert line["delay_bare_ps"] == row["delay_ps"]
    assert line["eps_eff"] == row["eps_eff_masked"]
    assert line["mask_open_length_mm"] == row["mask_open_length_mm"]
    assert line["other_section"] == row["other_section"]
    (warning,) = line["warnings"]
    assert "ONE section" in warning and "not simulated" in warning
    assert str(row["other_section"]["z0_ohm"]) in warning


# --- what opens the mask ---------------------------------------------------------

def test_an_aperture_only_pad_opens_the_mask_and_a_landing_pad_does_not(tmp_path):
    """A pad on ``F.Mask`` alone, 6 x 1 mm along the track: 6 mm open. The
    track's own end pad — copper, the track's net, a 0.5 mm mask margin — is
    its landing: the 1.25 mm of track inside that aperture is not a line."""
    aperture = _fp("AP1", 20, 10, '(pad "" smd rect (at 0 0) (size 6 1) (layers "F.Mask"))')
    landing = _fp("J1", 10, 10, '(pad "1" smd rect (at 0 0) (size 1.5 1.5) '
                  '(layers "F.Cu" "F.Mask") (solder_mask_margin 0.5) (net 2 "SIG"))')
    pcb = _write(tmp_path, "pad", _LINES + aperture + landing)
    row = _net(analyze_impedance(pcb))
    assert row["mask_open_length_mm"] == pytest.approx(6.0, abs=TOL_MM)
    assert row["mask_covered_length_mm"] == pytest.approx(14.0, abs=TOL_MM)
    assert row["mask_coverage"] == "mixed" and row["impedance_basis"] == BASIS_MASKED
    # the same aperture on a pad of ANOTHER net does open the mask over the track
    foreign = landing.replace('(net 2 "SIG")', '(net 4 "OTHER")')
    other = _net(analyze_impedance(_write(tmp_path, "foreign", _LINES + foreign)))
    assert other["mask_open_length_mm"] == pytest.approx(1.25, abs=TOL_MM)
    only_landing = analyze_impedance(_write(tmp_path, "landing", _LINES + landing))
    assert "mask_coverage" not in _net(only_landing)


def test_pad_margins_follow_kicads_precedence(tmp_path):
    """Pad, else footprint, else board; none on a pad with no copper layer."""
    def pad(n, x, extra="", layers='"F.Cu" "F.Mask"'):
        return (f'(pad "{n}" smd rect (at {x} 0) (size 2 1) (layers {layers}) '
                f'{extra} (net 4 "OTHER"))')
    items = (_fp("A", 5, 5, pad(1, 0) + pad(2, 5, "(solder_mask_margin 0.3)")
                 + pad(3, 10, "(solder_mask_margin 0)")
                 + pad(4, 15, "(solder_mask_margin 0.3)", '"F.Mask"'))
             + _fp("B", 5, 15, pad(1, 0) + pad(2, 5, "(solder_mask_margin -0.2)"),
                   margin="(solder_mask_margin 0.2)"))
    doc = sexpr.loads(_board(items, clearance=0.1))
    front = read_mask_openings(doc).by_side["F.Mask"]
    assert len(front) == 6

    def reach(cx: float, cy: float) -> float:
        """How far past the pad's 1 mm half-length the aperture at (cx, cy) goes."""
        (o,) = [o for o in front if o.contains(cx, cy)]
        lo, hi = 0.0, 2.0
        while hi - lo > 1e-6:
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if o.contains(cx + mid, cy) else (lo, mid)
        return lo - 1.0

    assert reach(5, 5) == pytest.approx(0.1, abs=1e-5)      # the board's
    assert reach(10, 5) == pytest.approx(0.3, abs=1e-5)     # the pad's own
    assert reach(15, 5) == pytest.approx(0.0, abs=1e-5)     # an explicit zero
    assert reach(20, 5) == pytest.approx(0.0, abs=1e-5)     # no copper: no margin
    assert reach(5, 15) == pytest.approx(0.2, abs=1e-5)     # the footprint's
    assert reach(10, 15) == pytest.approx(-0.2, abs=1e-5)   # negative shrinks


def test_a_track_that_lists_the_mask_layer_is_open_and_keeps_its_copper_layer(tmp_path):
    """KiCad 9 writes a mask-exposed track ``(layers "B.Cu" "B.Mask")``. It is
    open over its whole length — its own width is exactly the opening — and it
    is still a B.Cu track (it used to parse as F.Cu)."""
    pcb = _write(tmp_path, "own", _seg(10, 10, 30, 10, layer='(layers "B.Cu" "B.Mask")')
                 + _seg(10, 20, 30, 20, net=3, layer='(layer "B.Cu")'))
    (sig, ref) = _parse_pcb(pcb)["tracks"]
    assert sig.layer == ref.layer == "B.Cu"
    rep = analyze_impedance(pcb)
    row = _net(rep)
    assert row["layer"] == "B.Cu" and row["mask_coverage"] == "open"
    assert row["mask_open_length_mm"] == pytest.approx(20.0, abs=TOL_MM)
    assert row["impedance_basis"] == BASIS_BARE
    assert rep["mask_openings"]["openings"]["B.Mask"] == {"track": 1}
    assert "mask_coverage" not in _net(rep, "REF")


def test_an_arc_track_that_lists_the_mask_layer_is_open_on_its_chord(tmp_path):
    """The reader measures an arc track on its chord; the arc's own opening
    must not leave that chord partly covered."""
    arc = ('\t(arc (start 10 10) (mid 20 6) (end 30 10) (width 0.3) '
           '(layers "F.Cu" "F.Mask") (net 2))\n')
    row = _net(analyze_impedance(_write(tmp_path, "arc", arc)))
    assert row["mask_coverage"] == "open" and row["length_mm"] == 20.0
    assert row["mask_open_length_mm"] == pytest.approx(20.0, abs=TOL_MM)


def test_a_pair_names_each_open_leg_and_goes_bare_only_when_both_lead(tmp_path):
    legs = _seg(10, 10, 30, 10, net=5) + _seg(10, 10.5, 30, 10.5, net=6)
    both = analyze_impedance(_write(tmp_path, "both", legs + _rect(9, 9, 31, 11.5)),
                             diff_spacing_mm=0.2)
    (pair,) = both["diff_pairs"]
    assert pair["impedance_basis"] == BASIS_BARE
    assert pair["z0_diff_ohm"] > pair["z0_diff_masked_ohm"]
    assert pair["mask_open_length_mm"] == {
        "CLK_P": pytest.approx(20.0, abs=TOL_MM), "CLK_N": pytest.approx(20.0, abs=TOL_MM)}
    assert pair["skew_ps"] == 0.0
    # one leg under a 6 mm window: the pair stays on the masked figure, the
    # open length is named, and the skew is the window's
    one = analyze_impedance(_write(tmp_path, "one", legs + _rect(14, 9, 20, 10.2)),
                            diff_spacing_mm=0.2)
    (pair,) = one["diff_pairs"]
    assert pair["impedance_basis"] == BASIS_MASKED
    assert pair["mask_open_length_mm"] == {"CLK_P": pytest.approx(6.0, abs=TOL_MM)}
    assert pair["skew_ps"] > 0.3 and pair["skew_bare_ps"] == 0.0
    covered = analyze_impedance(_write(tmp_path, "cov", legs), diff_spacing_mm=0.2)
    assert "mask_open_length_mm" not in covered["diff_pairs"][0]


def test_an_opening_on_the_other_side_of_the_board_is_not_over_the_track(tmp_path):
    pcb = _write(tmp_path, "b", _LINES + _rect(9, 9, 31, 11, layer="B.Mask"))
    assert "mask_coverage" not in _net(analyze_impedance(pcb))


def test_the_stored_fill_of_a_mask_zone_opens_and_an_unfilled_one_is_named(tmp_path):
    zone = ('\t(zone (net 0) (net_name "") (layer "F.Mask") (hatch edge 0.5)\n'
            '\t\t(connect_pads (clearance 0)) (min_thickness 0.1) (filled_areas_thickness no)\n'
            '\t\t(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))\n'
            '\t\t(polygon (pts (xy 14 9) (xy 19 9) (xy 19 11) (xy 14 11)))\n{fill}\t)\n')
    fill = ('\t\t(filled_polygon (layer "F.Mask") (island yes)\n'
            '\t\t\t(pts (xy 14 9) (xy 19 9) (xy 19 11) (xy 14 11)))\n')
    filled = analyze_impedance(_write(tmp_path, "filled", _LINES + zone.format(fill=fill)))
    assert _net(filled)["mask_open_length_mm"] == pytest.approx(5.0, abs=TOL_MM)
    assert filled["mask_openings"]["openings"]["F.Mask"] == {"zone_fill": 1}
    assert "not_read" not in filled["mask_openings"]
    unfilled = analyze_impedance(_write(tmp_path, "unfilled", _LINES + zone.format(fill="")))
    assert "mask_coverage" not in _net(unfilled)
    assert unfilled["mask_openings"]["not_read"] == {"zone_without_stored_fill": 1}


def test_what_is_not_read_is_named_not_treated_as_covered_in_silence(tmp_path):
    text = ('\t(gr_text "OPEN" (at 20 10 0) (layer "F.Mask")\n'
            '\t\t(effects (font (size 3 3) (thickness 0.8))))\n')
    custom = _fp("C1", 5, 25, '(pad "1" smd custom (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask") '
                 '(net 4 "OTHER") (options (clearance outline) (anchor rect)) (primitives))')
    rep = analyze_impedance(_write(tmp_path, "text", _LINES + text + custom))
    assert "mask_coverage" not in _net(rep)
    assert rep["mask_openings"]["not_read"] == {"gr_text": 1}
    # #311: a custom pad is read as its copper (here the anchor alone: it has
    # no primitives), so it is no longer approximated
    assert rep["mask_openings"].get("approximated", {}) == {}
    assert "vias are not read" in rep["mask_openings"]["rule"]


# --- the geometric rule: the track's full width -----------------------------------

def test_a_window_narrower_than_the_trace_is_partly_open_and_reads_as_covered(tmp_path):
    """A 1 mm trace under a 0.5 mm-tall window: the side walls stay coated, so
    no length is read on the bare figure — and the row says the window is
    there. One as tall as the trace (to the tolerance) opens it."""
    wide = _seg(10, 10, 30, 10, width=1.0) + _seg(10, 20, 30, 20, net=3, width=1.0)
    narrow = _write(tmp_path, "narrow", wide + _rect(14, 9.75, 19, 10.25))
    rep = analyze_impedance(narrow)
    row, ref = _net(rep), _net(rep, "REF")
    assert row["mask_coverage"] == "partly_open"
    assert row["mask_open_length_mm"] == 0.0
    assert row["mask_partly_open_length_mm"] == pytest.approx(5.0, abs=TOL_MM)
    assert row["mask_covered_length_mm"] == pytest.approx(20.0, abs=TOL_MM)
    assert rep["mask_openings"]["nets_under_an_opening"] == ["SIG"]
    extra = {"net", "mask_coverage", "mask_open_length_mm", "mask_covered_length_mm",
             "mask_partly_open_length_mm"}
    assert {k: v for k, v in row.items() if k not in extra} == {
        k: v for k, v in ref.items() if k != "net"}
    exact = _write(tmp_path, "exact", wide + _rect(14, 9.5, 19, 10.5))
    row = _net(analyze_impedance(exact))
    assert row["mask_open_length_mm"] == pytest.approx(5.0, abs=TOL_MM)
    assert "mask_partly_open_length_mm" not in row


def test_a_diagonal_track_is_split_where_its_whole_width_enters_the_opening(tmp_path):
    """A 45-degree track of width w crossing the vertical edge x = 20 of an
    opening: the cross-section is wholly inside w / 2 further along (tan 45),
    and partly inside for w around the edge."""
    w, items = 0.4, _seg(10, 10, 30, 30, width=0.4) + _rect(20, 0, 40, 40)
    doc = sexpr.loads(_board(items))
    (track,) = _parse_pcb_text(tmp_path, items)
    open_mm, partly = track_open_lengths(track, read_mask_openings(doc))
    half = 10.0 * math.sqrt(2.0)
    assert open_mm == pytest.approx(half - w / 2, abs=2 * TOL_MM)
    assert partly == pytest.approx(w, abs=3 * TOL_MM)


def _parse_pcb_text(tmp_path, items: str):
    path = tmp_path / "t.kicad_pcb"
    path.write_text(_board(items))
    return _parse_pcb(path)["tracks"]


# --- KiCad's own plot is the oracle ----------------------------------------------

_ORACLE_ITEMS = (
    _seg(2, 10, 38, 10) + _seg(4, 19.272, 28, 28.008, net=3) + _seg(2, 28, 38, 28, net=4, width=0.6)
    + _seg(30, 2, 38, 2, net=4, layer='(layers "F.Cu" "F.Mask")', extra="(solder_mask_margin 0.1)")
    + _rect(3, 9, 6, 11) + _rect(7, 9, 9, 11, fill="no", width=0.4)
    + '\t(gr_poly (pts (xy 10 9) (xy 12 9.5) (xy 12 11) (xy 10 10.2)) (stroke (width 0.1) '
      '(type solid)) (fill yes) (layer "F.Mask"))\n'
    + '\t(gr_line (start 13 9.9) (end 16 10.1) (stroke (width 0.6) (type solid)) '
      '(layer "F.Mask"))\n'
    + '\t(gr_circle (center 18 10) (end 19 10) (stroke (width 0) (type solid)) (fill yes) '
      '(layer "F.Mask"))\n'
    + '\t(gr_circle (center 21.5 10) (end 22.5 10) (stroke (width 0.5) (type solid)) (fill no) '
      '(layer "F.Mask"))\n'
    + '\t(gr_arc (start 24 10) (mid 25 9) (end 26 10) (stroke (width 0.5) (type solid)) '
      '(layer "F.Mask"))\n'
    + '\t(gr_curve (pts (xy 27 9.5) (xy 28 11.5) (xy 29 8.5) (xy 30 10.5)) (stroke (width 0.5) '
      '(type solid)) (layer "F.Mask"))\n'
    + _fp("AP", 33, 10, '(pad "" smd rect (at 0 0 30) (size 3 1) (layers "F.Mask"))'
          '(pad "" smd roundrect (at 3 0 30) (size 2 1.2) (layers "F.Mask") '
          '(roundrect_rratio 0.25))'
          '(fp_rect (start -1 3) (end 2 5) (stroke (width 0) (type solid)) (fill yes) '
          '(layer "F.Mask"))', rot=30)
    + _fp("P", 6, 20, '(pad "1" smd rect (at 0 0) (size 2 1) (layers "F.Cu" "F.Mask") '
          '(net 4 "OTHER"))'
          '(pad "2" smd oval (at 4 0 90) (size 2 1) (layers "F.Cu" "F.Mask") '
          '(solder_mask_margin 0.25) (net 4 "OTHER"))'
          '(pad "3" smd roundrect (at 8 0) (size 2 1) (layers "F.Cu" "F.Mask") '
          '(roundrect_rratio 0.25) (net 4 "OTHER"))'
          '(pad "4" smd circle (at 12 0) (size 1.2 1.2) (layers "F.Cu" "F.Mask") '
          '(solder_mask_margin -0.1) (net 4 "OTHER"))'
          '(pad "5" thru_hole circle (at 16 0) (size 1.6 1.6) (drill 0.8) '
          '(layers "*.Cu" "*.Mask") (net 4 "OTHER"))'
          '(pad "6" smd rect (at 20 0) (size 2 1) (layers "F.Cu") (net 4 "OTHER"))'
          '(pad "7" thru_hole oval (at 24 0 30) (size 2.4 1.2) (drill 0.6 (offset 0.5 0.2)) '
          '(layers "*.Cu" "*.Mask") (net 4 "OTHER"))',
          rot=-20, margin="(solder_mask_margin 0.15)")
    + '\t(zone (net 0) (net_name "") (layer "F.Mask") (hatch edge 0.5)\n'
      '\t\t(connect_pads (clearance 0)) (min_thickness 0.1) (filled_areas_thickness no)\n'
      '\t\t(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))\n'
      '\t\t(polygon (pts (xy 14 26) (xy 19 26) (xy 19 29.5) (xy 14 29.5)))\n'
      '\t\t(filled_polygon (layer "F.Mask") (island yes)\n'
      '\t\t\t(pts (xy 14 26) (xy 19 26) (xy 19 29.5) (xy 14 29.5)))\n\t)\n'
)


def _kicad_mask(gerber, raster):
    """KiCad's gerber rasterised primitive by primitive (gerber y is board -y).
    A stroked arc is drawn as capsules along it: ``to_arc_poly`` has no form
    for the disc KiCad plots as a zero-inner-radius arc."""
    import gerbonara
    from gerbonara import graphic_primitives as gp
    from gerbonara.utils import MM

    mask = raster.new()
    for obj in gerbonara.rs274x.GerberFile.open(gerber).objects:
        for prim in obj.to_primitives(unit=MM):
            assert prim.polarity_dark
            if isinstance(prim, gp.Circle):
                raster.circle(mask, prim.x, -prim.y, prim.r)
            elif isinstance(prim, gp.Line):
                raster.capsule(mask, (prim.x1, -prim.y1), (prim.x2, -prim.y2), prim.width)
            elif isinstance(prim, gp.Arc):
                r = math.hypot(prim.x1 - prim.cx, prim.y1 - prim.cy)
                a0 = math.atan2(prim.y1 - prim.cy, prim.x1 - prim.cx)
                a1 = math.atan2(prim.y2 - prim.cy, prim.x2 - prim.cx)
                sweep = (a0 - a1) % (2 * math.pi) if prim.clockwise else (a1 - a0) % (2 * math.pi)
                sign = -1.0 if prim.clockwise else 1.0
                pts = [(prim.cx + r * math.cos(a0 + sign * sweep * k / 90),
                        -(prim.cy + r * math.sin(a0 + sign * sweep * k / 90)))
                       for k in range(91)]
                raster.polyline(mask, pts, prim.width)
            elif isinstance(prim, gp.Rectangle):
                c, sn = math.cos(prim.rotation), math.sin(prim.rotation)
                raster.polygon(mask, [
                    (prim.x + u * c - v * sn, -(prim.y + u * sn + v * c))
                    for u, v in ((-prim.w / 2, -prim.h / 2), (prim.w / 2, -prim.h / 2),
                                 (prim.w / 2, prim.h / 2), (-prim.w / 2, prim.h / 2))])
            else:
                poly = prim if isinstance(prim, gp.ArcPoly) else prim.to_arc_poly()
                if any(poly.arc_centers or []):
                    poly = poly.approximate_arcs(max_error=raster.px / 4.0)
                raster.polygon(mask, [(x, -y) for x, y in poly.outline])
    return mask


@needs_cli
def test_the_openings_are_the_apertures_of_kicads_own_mask_gerber(tmp_path):
    """Plot ``F.Mask`` with kicad-cli, rasterise the gerber's own primitives,
    and compare with this module's reading of the same board: every graphic,
    pad shape, margin level, footprint rotation, the mask-exposed track and
    the zone fill. Then the same for the open length along each of the four tracks."""
    pytest.importorskip("gerbonara")
    np = pytest.importorskip("numpy")
    from silkrein.core.copper_raster import Raster

    pcb = _write(tmp_path, "oracle", _ORACLE_ITEMS, clearance=0.05)
    out = tmp_path / "g"
    out.mkdir()
    res = subprocess.run(["kicad-cli", "pcb", "export", "gerbers", "--layers", "F.Mask",
                          "-o", str(out), str(pcb)], capture_output=True, text=True,
                         check=False)
    (gerber,) = list(out.glob("*F_Mask*"))
    assert res.returncode == 0, res.stderr

    px = 0.02
    raster = Raster(0, 0, 40, 30, px)
    kicad = _kicad_mask(gerber, raster)
    openings = read_mask_openings(sexpr.load(pcb))
    front = openings.by_side["F.Mask"]
    assert openings.counts()["F.Mask"] == {
        "graphic_arc": 1, "graphic_circle": 2, "graphic_curve": 1, "graphic_line": 1,
        "graphic_poly": 1, "graphic_rect": 3, "pad": 8, "track": 1, "zone_fill": 1}
    assert openings.not_read == {} and openings.approximated == {}

    ny, nx = kicad.shape
    mine = np.zeros_like(kicad)
    for o in front:
        i0, i1 = max(int(o.bbox[0] / px) - 1, 0), min(int(o.bbox[2] / px) + 2, nx)
        j0, j1 = max(int(o.bbox[1] / px) - 1, 0), min(int(o.bbox[3] / px) + 2, ny)
        for j in range(j0, j1):
            for i in range(i0, i1):
                if not mine[j, i] and o.contains((i + 0.5) * px, (j + 0.5) * px):
                    mine[j, i] = True
    open_px = int(kicad.sum())
    assert open_px * px * px > 60.0                    # KiCad really opened the mask
    # the two disagree only on pixels a boundary passes through
    differ = mine ^ kicad
    edge = np.zeros_like(kicad)
    for dj in (-1, 0, 1):
        for di in (-1, 0, 1):
            edge |= np.roll(np.roll(kicad, dj, 0), di, 1) ^ kicad
    assert not (differ & ~edge).any()
    assert int(differ.sum()) < 0.002 * open_px

    def kicad_open(x: float, y: float) -> bool:
        return bool(kicad[min(int(y / px), ny - 1), min(int(x / px), nx - 1)])

    # … and along each track: the length whose whole width KiCad opened
    for track in _parse_pcb(pcb)["tracks"]:
        (x0, y0), (x1, y1) = track.start, track.end
        length = math.hypot(x1 - x0, y1 - y0)
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        half = track.width_mm / 2 - TOL_MM
        ds, want = 0.005, 0.0
        for k in range(int(length / ds)):
            s = (k + 0.5) * ds
            cx, cy = x0 + ux * s, y0 + uy * s
            if all(kicad_open(cx - uy * d, cy + ux * d)
                   for d in (0.0, half, -half, half / 2, -half / 2)):
                want += ds
        got, _ = track_open_lengths(track, openings)
        assert want > 3.0
        if track.width_mm == 0.6:
            # KiCad's plot also opens the aperture of pad 7, which is on this
            # track's own net: its landing, not a line (the zone's 5 mm is)
            assert got == pytest.approx(5.0, abs=TOL_MM) and want - got > 1.5
            continue
        assert got == pytest.approx(want, abs=0.15), (track, got, want)


def test_a_roundrect_aperture_follows_the_plotting_kicad():
    """#100: a 2 x 1 roundrect (rratio 0.25) grown by 0.15 mm. KiCad 10.0.0 plots
    the corner recomputed from the grown size (0.25 * 1.3 = 0.325 mm); 10.0.4 on
    offsets the pad (0.25 + 0.15 = 0.40 mm). The outer box is 2.3 x 1.3 in both.
    Measured from each release's own F.Mask aperture (``%ADD…RoundRect``)."""
    from silkrein.core.copper_geometry import plot_rules_for

    doc = sexpr.loads(
        '(kicad_pcb (footprint "x:y" (layer "F.Cu") (at 0 0) (solder_mask_margin 0.15)'
        ' (pad "3" smd roundrect (at 0 0) (size 2 1) (layers "F.Cu" "F.Mask")'
        ' (roundrect_rratio 0.25))))')
    for kicad, radius in (("10.0.0", 0.325), ("10.0.4", 0.40), ("10.0.9", 0.40)):
        (o,) = read_mask_openings(doc, rules=plot_rules_for(kicad)).by_side["F.Mask"]
        assert o.hw == pytest.approx(radius), kicad
        xs = [p[0] for p in o.rings[0]]
        ys = [p[1] for p in o.rings[0]]
        assert max(xs) + o.hw == pytest.approx(1.15), kicad
        assert max(ys) + o.hw == pytest.approx(0.65), kicad
