"""Issue SR-763 (epic SR-758) — stencil/paste review + tombstoning risk.

Three acceptance bullets, one section each:

* **(a) tombstoning.** A 0402 with one land tied SOLID into a GND pour and the
  other on a 0.2 mm trace is flagged; switching the pour to thermal relief
  clears it. The relief half is the important one — a risk detector that never
  turns off is a wall, not a signal.
* **(b) missing paste.** An SMD pad carrying copper with no ``*.Paste`` layer
  is an **error** in ``validate_against_fab`` (opt-in), because the stencil has
  no aperture over it and the assembler cannot print solder there at all.
* **(c) window-paning.** A large exposed pad gets a suggestion carrying the
  **segment geometry** — board-frame centres, sizes, per-segment area ratio —
  so it is applicable, not advice.

Fixtures are hand-written minimal ``.kicad_pcb`` text rather than emitter
output: the checks key on pad layer lists, zone ``connect_pads`` modes and
track widths, and the fixtures need all three dialled independently. The one
place that has to agree with the emitter — what "thermal relief" looks like in
a written zone — is bound by ``test_emitter_zone_modes_round_trip``, which
parses ``pcb_writer._emit_zone`` output with the detector's own reader.
"""
from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis import stencil
from kicad_mcp.authoring.board_spec import (
    get_fab_profile,
    parse_board_spec,
)
from kicad_mcp.authoring.pcb.assembly_review import validate_against_fab
from kicad_mcp.authoring.pcb_writer import _emit_zone, build_pcb, parse_spec
from kicad_mcp.cli import KiCadCli

# KiCad's stock 0402 land (the emitter's own ``_PASSIVE_FAMILIES`` entry):
# 0.54 x 0.64 mm pads on a 1.06 mm pitch.
_P0402_W, _P0402_H, _P0402_PITCH = 0.54, 0.64, 1.06

_HEADER = """(kicad_pcb
\t(version 20241229)
\t(generator "test_stencil_paste")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(31 "B.Cu" signal)
\t\t(36 "B.SilkS" user)
\t\t(37 "F.SilkS" user)
\t\t(38 "B.Mask" user)
\t\t(39 "F.Mask" user)
\t\t(40 "B.Paste" user)
\t\t(41 "F.Paste" user)
\t\t(44 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "GND")
\t(net 2 "SIG")
"""

_NET_IDS = {"": 0, "GND": 1, "SIG": 2}


def _pcb(tmp_path: Path, *body: str, name: str = "b.kicad_pcb") -> Path:
    out = tmp_path / name
    out.write_text(_HEADER + "\n".join(body) + "\n)\n")
    return out


def _pad(number: str, dx: float, dy: float, w: float, h: float, net: str, *,
         layers: str = '"F.Cu" "F.Paste" "F.Mask"', extra: str = "") -> str:
    return (f'\t\t(pad "{number}" smd roundrect (at {dx} {dy}) '
            f'(size {w} {h}) (layers {layers}) (roundrect_rratio 0.25) '
            f'(net {_NET_IDS[net]} "{net}"){extra})')


def _footprint(ref: str, x: float, y: float, *pads: str,
               rot: float = 0.0, attr: str = "smd",
               lib: str = "kicad_mcp:R_0402", extra: str = "") -> str:
    at = f"(at {x} {y} {rot})" if rot else f"(at {x} {y})"
    return "\n".join([
        f'\t(footprint "{lib}"',
        '\t\t(layer "F.Cu")',
        f"\t\t{at}",
        f"\t\t(attr {attr}){extra}",
        f'\t\t(property "Reference" "{ref}" (at 0 -1 0) (layer "F.SilkS"))',
        *pads,
        "\t)",
    ])


def _chip_0402(ref: str, x: float, y: float, *, net1: str, net2: str,
               paste1: bool = True, paste2: bool = True,
               extra1: str = "", extra2: str = "", extra: str = "") -> str:
    half = _P0402_PITCH / 2.0
    full = '"F.Cu" "F.Paste" "F.Mask"'
    bare = '"F.Cu" "F.Mask"'
    return _footprint(
        ref, x, y,
        _pad("1", -half, 0.0, _P0402_W, _P0402_H, net1,
             layers=full if paste1 else bare, extra=extra1),
        _pad("2", half, 0.0, _P0402_W, _P0402_H, net2,
             layers=full if paste2 else bare, extra=extra2),
        extra=extra,
    )


def _zone(net: str, layer: str, rect: tuple[float, float, float, float], *,
          thermal: bool) -> str:
    """A pour over ``rect`` = (x0, y0, x1, y1); ``thermal`` picks the tie mode.

    Mirrors ``pcb_writer._emit_zone`` exactly: thermal relief writes
    ``(connect_pads (clearance …))`` with no mode token, a solid tie writes
    ``(connect_pads yes …)``.
    """
    x0, y0, x1, y1 = rect
    pts = " ".join(f"(xy {x} {y})" for x, y in
                   ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
    connect = ("(connect_pads (clearance 0.3))" if thermal
               else "(connect_pads yes (clearance 0.3))")
    return "\n".join([
        "\t(zone",
        f'\t\t(net {_NET_IDS[net]})',
        f'\t\t(net_name "{net}")',
        f'\t\t(layer "{layer}")',
        "\t\t(hatch edge 0.5)",
        f"\t\t{connect}",
        "\t\t(min_thickness 0.25)",
        "\t\t(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))",
        f"\t\t(polygon (pts {pts}))",
        "\t)",
    ])


def _segment(start: tuple[float, float], end: tuple[float, float],
             width: float, net: str, layer: str = "F.Cu") -> str:
    return (f"\t(segment (start {start[0]} {start[1]}) (end {end[0]} {end[1]}) "
            f'(width {width}) (layer "{layer}") (net {_NET_IDS[net]}))')


def _kinds(review: dict) -> list[str]:
    return [f["kind"] for f in review["findings"]]


def _of_kind(review: dict, kind: str) -> list[dict]:
    return [f for f in review["findings"] if f["kind"] == kind]


# --- (a) tombstoning: solid plane tie vs a hair-thin trace ------------------


def _tombstone_board(tmp_path: Path, *, thermal: bool,
                     light_track_mm: float = 0.2,
                     name: str = "tomb.kicad_pcb") -> Path:
    """R1 (0402) at (20, 15): pad 1 on GND inside a full-board F.Cu GND pour,
    pad 2 on SIG with a single ``light_track_mm`` trace running away east."""
    half = _P0402_PITCH / 2.0
    return _pcb(
        tmp_path,
        _chip_0402("R1", 20.0, 15.0, net1="GND", net2="SIG"),
        _zone("GND", "F.Cu", (0.0, 0.0, 40.0, 30.0), thermal=thermal),
        _segment((20.0 + half, 15.0), (30.0, 15.0), light_track_mm, "SIG"),
        name=name,
    )


def test_tombstone_flagged_solid_plane_vs_thin_trace(tmp_path: Path):
    pcb = _tombstone_board(tmp_path, thermal=False)
    review = stencil.review_stencil_paste(pcb)
    found = _of_kind(review, "tombstone_thermal_imbalance")
    assert len(found) == 1, review["findings"]
    f = found[0]
    assert f["severity"] == "warning"
    assert f["ref"] == "R1"
    assert f["detail"]["package"] == "0402"
    assert f["detail"]["heavy_pad"] == "1"
    assert f["detail"]["heavy_tie"] == "plane_solid"
    assert f["detail"]["heavy_zone_net"] == "GND"
    assert f["detail"]["light_pad"] == "2"
    assert f["detail"]["light_tie"] == "track"
    assert f["detail"]["light_track_mm"] == pytest.approx(0.2)
    assert "tombstone" in f["message"].lower()


def test_thermal_relief_clears_the_tombstone_flag(tmp_path: Path):
    """The negative half: same board, pour switched to thermal relief."""
    solid = _tombstone_board(tmp_path, thermal=False, name="solid.kicad_pcb")
    relief = _tombstone_board(tmp_path, thermal=True, name="relief.kicad_pcb")
    assert _of_kind(stencil.review_stencil_paste(solid),
                    "tombstone_thermal_imbalance")
    after = stencil.review_stencil_paste(relief)
    assert _of_kind(after, "tombstone_thermal_imbalance") == []
    # ...and the pad is still seen as pour-tied, just no longer a heatsink.
    board = stencil._parse_board(relief)
    pad1 = board.footprints[0].pads[0]
    assert stencil._pad_thermal(pad1, board).tie == "plane_thermal"


def test_pad_zone_connect_override_also_clears_it(tmp_path: Path):
    """``(zone_connect 1)`` on the heavy pad is the other documented fix."""
    half = _P0402_PITCH / 2.0
    pcb = _pcb(
        tmp_path,
        _chip_0402("R1", 20.0, 15.0, net1="GND", net2="SIG",
                   extra1=" (zone_connect 1)"),
        _zone("GND", "F.Cu", (0.0, 0.0, 40.0, 30.0), thermal=False),
        _segment((20.0 + half, 15.0), (30.0, 15.0), 0.2, "SIG"),
    )
    assert _of_kind(stencil.review_stencil_paste(pcb),
                    "tombstone_thermal_imbalance") == []


def _pad_joined(kind: str, layers: str, extra: str = "") -> str:
    drill = " (drill 1)" if "thru_hole" in kind else ""
    return (f'\t\t(pad "1" {kind} rect (at 0 0) (size 2 2){drill} '
            f'(layers {layers}) (net 1 "GND"){extra})')


# (kind, layers, how KiCad 10 joins it under ``thru_hole_only``) (#1139)
_THRU_HOLE_ONLY = {
    "SMD": ("smd", '"F.Cu" "F.Paste" "F.Mask"', "solid"),
    "SMD_ALL": ("smd", '"*.Cu" "F.Mask"', "solid"),
    "CONN": ("connect", '"F.Cu" "F.Mask"', "solid"),
    "NPTH": ("np_thru_hole", '"*.Cu" "*.Mask"', "solid"),
    "PTH": ("thru_hole", '"*.Cu" "*.Mask"', "thermal"),
    "PTH_F_B": ("thru_hole", '"F.Cu" "B.Cu" "*.Mask"', "thermal"),
}


@pytest.fixture(params=["zone", "pad_in_solid_zone", "pad_in_thermal_zone"])
def thru_hole_only_board(request, tmp_path: Path) -> Path:
    """Six kinds of 2 mm pad in one GND pour. The parameter says who asks for
    ``thru_hole_only``: the zone, or each pad in a solid or a relieved zone."""
    by_zone = request.param == "zone"
    zone = _zone("GND", "F.Cu", (0.0, 0.0, 70.0, 30.0),
                 thermal=request.param == "pad_in_thermal_zone")
    if by_zone:
        zone = zone.replace("connect_pads yes", "connect_pads thru_hole_only")
    extra = "" if by_zone else " (zone_connect 3)"
    return _pcb(tmp_path, *(
        _footprint(ref, 10.0 * i, 15.0, _pad_joined(kind, layers, extra))
        for i, (ref, (kind, layers, _)) in enumerate(_THRU_HOLE_ONLY.items(), start=1)), zone)


def test_thru_hole_only_is_solid_on_all_but_plated_pads(thru_hole_only_board: Path):
    assert _ties_read(thru_hole_only_board) == {
        ref: how for ref, (_, _, how) in _THRU_HOLE_ONLY.items()}


_needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                                  reason="kicad-cli not on PATH")


def _ties_read(pcb: Path) -> dict[str, str]:
    """How the review reads the tie of each footprint's (2 mm) pad."""
    board = stencil._parse_board(pcb)
    return {fp.ref: stencil._pad_thermal(fp.pads[0], board).tie.removeprefix("plane_")
            for fp in board.footprints}


def _ties_drawn(pcb: Path) -> dict[str, str | float]:
    """The same from KiCad's own fill of the board's one pour: how much of a
    ring in the middle of the 0.5 mm relief gap is copper. KiCad saves the file
    in its own words, so :func:`_ties_read` has to come first."""
    pcb.with_suffix(".kicad_pro").write_text("{}")
    KiCadCli().refill_zones(pcb)
    polygons = [
        [(float(xy[1]), float(xy[2])) for xy in sexpr.find_all(sexpr.first(fill, "pts"), "xy")]
        for zone in sexpr.find_all(sexpr.load(pcb), "zone")
        for fill in sexpr.find_all(zone, "filled_polygon")]
    assert polygons, "KiCad drew no fill"
    side = [-1.25 + 2.5 * k / 100 for k in range(100)]
    ring = [xy for s in side for xy in ((s, -1.25), (1.25, s), (-s, 1.25), (-1.25, -s))]
    drawn = {}
    for fp in stencil._parse_board(pcb).footprints:
        cx, cy = fp.pads[0].world_at
        copper = sum(any(stencil._point_in_polygon(poly, cx + x, cy + y) for poly in polygons)
                     for x, y in ring) / len(ring)
        # with no tie the corners of the ring lie outside the 0.3 mm clearance: 7 %
        drawn[fp.ref] = ("solid" if copper > 0.95 else "thermal" if 0.1 < copper < 0.5
                         else "isolated" if copper < 0.1 else copper)
    return drawn


@_needs_kicad
def test_kicad_fills_thru_hole_only_the_same_way(thru_hole_only_board: Path):
    """The table above against KiCad's own fill."""
    assert _ties_drawn(thru_hole_only_board) == {
        ref: how for ref, (_, _, how) in _THRU_HOLE_ONLY.items()}


@pytest.mark.parametrize("own", [False, True], ids=["zone_mode", "pad_mode"])
def test_tombstone_flagged_in_a_thru_hole_only_pour(tmp_path: Path, own: bool):
    """#1139: the SMD end of a 0402 is a solid tie there, so it is a heatsink."""
    half = _P0402_PITCH / 2.0
    zone = _zone("GND", "F.Cu", (0.0, 0.0, 40.0, 30.0), thermal=own)
    if not own:
        zone = zone.replace("connect_pads yes", "connect_pads thru_hole_only")
    pcb = _pcb(
        tmp_path,
        _chip_0402("R1", 20.0, 15.0, net1="GND", net2="SIG",
                   extra1=" (zone_connect 3)" if own else ""),
        zone,
        _segment((20.0 + half, 15.0), (30.0, 15.0), 0.2, "SIG"),
    )
    found = _of_kind(stencil.review_stencil_paste(pcb), "tombstone_thermal_imbalance")
    assert len(found) == 1
    assert found[0]["detail"]["heavy_tie"] == "plane_solid"


# --- #1141: the tie of a pad, read as KiCad 10 fills it ---------------------

_SMD, _PTH = ("smd", '"F.Cu" "F.Paste" "F.Mask"'), ("thru_hole", '"*.Cu" "*.Mask"')


def _no_connect_pads(zone: str) -> str:
    return "\n".join(ln for ln in zone.splitlines() if "(connect_pads" not in ln)


def _tie_board(tmp_path: Path, zone: str, pads: dict[str, tuple]) -> Path:
    """One 2 mm pad per footprint in one pour, on four copper layers. ``pads``:
    ref -> ((kind, layers), the footprint's zone_connect, the pad's own)."""
    def said(n: int | None) -> str:
        return "" if n is None else f" (zone_connect {n})"
    pcb = _pcb(tmp_path, *(
        _footprint(ref, 10.0 * i, 15.0, _pad_joined(*pad, said(own)), extra=said(of_fp))
        for i, (ref, (pad, of_fp, own)) in enumerate(pads.items(), start=1)), zone)
    pcb.write_text(pcb.read_text().replace(
        '\t\t(31 "B.Cu" signal)', '\t\t(1 "In1.Cu" signal)\n\t\t(2 "In2.Cu" signal)\n'
        '\t\t(31 "B.Cu" signal)'))
    return pcb


def _f_and_b(kind: str) -> tuple:
    return ((kind, '"F&B.Cu" "*.Mask"'), None, None)


_POUR = (0.0, 0.0, 100.0, 30.0)
_FP_CONNECT = {
    "NONE": (_SMD, 0, None), "RELIEF": (_SMD, 1, None), "SOLID": (_SMD, 2, None),
    "THO_SMD": (_SMD, 3, None), "THO_PTH": (_PTH, 3, None),
    "PAD_SOLID": (_SMD, 1, 2), "PAD_RELIEF": (_SMD, 2, 1), "PAD_NONE": (_SMD, 2, 0),
}
_FP_TIES = {
    "NONE": "isolated", "RELIEF": "thermal", "SOLID": "solid",
    "THO_SMD": "solid", "THO_PTH": "thermal",
    "PAD_SOLID": "solid", "PAD_RELIEF": "thermal", "PAD_NONE": "isolated",
}
_OUTER = {"SMD": _f_and_b("smd"), "CONN": _f_and_b("connect"),
          "PTH": _f_and_b("thru_hole"), "NPTH": _f_and_b("np_thru_hole")}
_INNER = {ref: _OUTER[ref] for ref in ("PTH", "NPTH")}

# name -> (the pour, the pads, how KiCad 10 joins each)
_TIE_CASES = {
    "zone_without_connect_pads": (
        _no_connect_pads(_zone("GND", "F.Cu", _POUR, thermal=True)),
        {"SMD": (_SMD, None, None), "PTH": (_PTH, None, None), "PAD_SOLID": (_SMD, None, 2)},
        {"SMD": "thermal", "PTH": "thermal", "PAD_SOLID": "solid"}),
    "footprint_in_thermal_zone": (
        _zone("GND", "F.Cu", _POUR, thermal=True), _FP_CONNECT, _FP_TIES),
    "footprint_in_solid_zone": (
        _zone("GND", "F.Cu", _POUR, thermal=False), _FP_CONNECT, _FP_TIES),
    **{f"f_and_b_pads_{layer}": (
        _zone("GND", layer, _POUR, thermal=True), pads, dict.fromkeys(pads, "thermal"))
       for layer, pads in (("F.Cu", _OUTER), ("B.Cu", _OUTER), ("In1.Cu", _INNER))},
}


@pytest.mark.parametrize("case", _TIE_CASES)
def test_pad_ties_are_read_as_kicad_fills_them(tmp_path: Path, case: str):
    zone, pads, ties = _TIE_CASES[case]
    assert _ties_read(_tie_board(tmp_path, zone, pads)) == ties


@_needs_kicad
@pytest.mark.parametrize("case", _TIE_CASES)
def test_kicad_fills_the_pad_ties_the_same_way(tmp_path: Path, case: str):
    """The expected ties above are KiCad's own."""
    zone, pads, ties = _TIE_CASES[case]
    assert _ties_drawn(_tie_board(tmp_path, zone, pads)) == ties


@pytest.mark.parametrize(("said", "thermal", "of_fp", "flagged"), [
    (False, True, "", False),
    (True, True, " (zone_connect 2)", True),
    (True, False, " (zone_connect 1)", False),
], ids=["no_connect_pads", "solid_footprint", "relieved_footprint"])
def test_tombstone_follows_the_tie_kicad_draws(
        tmp_path: Path, said: bool, thermal: bool, of_fp: str, flagged: bool):
    """A 0402 with one end in the pour and the other on a 0.2 mm trace."""
    zone = _zone("GND", "F.Cu", (0.0, 0.0, 40.0, 30.0), thermal=thermal)
    pcb = _pcb(
        tmp_path,
        _chip_0402("R1", 20.0, 15.0, net1="GND", net2="SIG", extra=of_fp),
        zone if said else _no_connect_pads(zone),
        _segment((20.0 + _P0402_PITCH / 2.0, 15.0), (30.0, 15.0), 0.2, "SIG"),
    )
    found = _of_kind(stencil.review_stencil_paste(pcb), "tombstone_thermal_imbalance")
    assert len(found) == flagged


@pytest.mark.parametrize(("kind", "layer", "width"), [
    ("smd", "F.Cu", 0.4), ("smd", "B.Cu", 0.4), ("smd", "In1.Cu", 0.0),
    ("thru_hole", "In1.Cu", 0.4),
])
def test_a_track_lands_on_an_f_and_b_pad(tmp_path: Path, kind: str, layer: str, width: float):
    track = _segment((10.0, 15.0), (30.0, 15.0), 0.4, "GND", layer)
    board = stencil._parse_board(_tie_board(tmp_path, track, {"J1": _f_and_b(kind)}))
    assert stencil._max_track_width(board.footprints[0].pads[0], board) == width


def test_wide_trace_on_the_light_end_clears_it(tmp_path: Path):
    """0.4 mm is over the 0.3 mm ``tombstone_thin_copper_mm`` default."""
    pcb = _tombstone_board(tmp_path, thermal=False, light_track_mm=0.4)
    assert _of_kind(stencil.review_stencil_paste(pcb),
                    "tombstone_thermal_imbalance") == []


def test_tombstone_check_skips_packages_above_the_cutoff(tmp_path: Path):
    """A 0805 has the termination mass to survive the same imbalance."""
    pw, ph, pitch = 1.20, 1.40, 1.90
    half = pitch / 2.0
    fp = _footprint(
        "R9", 20.0, 15.0,
        _pad("1", -half, 0.0, pw, ph, "GND"),
        _pad("2", half, 0.0, pw, ph, "SIG"),
        lib="kicad_mcp:R_0805",
    )
    pcb = _pcb(
        tmp_path, fp,
        _zone("GND", "F.Cu", (0.0, 0.0, 40.0, 30.0), thermal=False),
        _segment((20.0 + half, 15.0), (30.0, 15.0), 0.2, "SIG"),
    )
    review = stencil.review_stencil_paste(pcb)
    assert _of_kind(review, "tombstone_thermal_imbalance") == []
    assert stencil.classify_chip_package(
        stencil._parse_board(pcb).footprints[0].pads)[0] == "0805"


def test_tombstone_paste_asymmetry(tmp_path: Path):
    """Unequal apertures across the two lands wet one end first."""
    half = _P0402_PITCH / 2.0
    pcb = _pcb(tmp_path, _footprint(
        "R2", 20.0, 15.0,
        _pad("1", -half, 0.0, _P0402_W, _P0402_H, "GND"),
        _pad("2", half, 0.0, _P0402_W, _P0402_H, "SIG",
             extra=" (solder_paste_margin_ratio -0.30)"),
    ))
    found = _of_kind(stencil.review_stencil_paste(pcb),
                     "tombstone_paste_asymmetry")
    assert len(found) == 1
    # (1 - 0.30)^2 = 0.49 of the area ⇒ 51 % skew.
    assert found[0]["detail"]["skew"] == pytest.approx(0.51, abs=0.01)


def test_emitter_zone_modes_round_trip():
    """Bind the fixtures to reality: the detector reads ``_emit_zone`` output.

    ``pour_thermal=True`` (the ``build_pcb`` default) must parse as thermal
    relief and ``pour_thermal=False`` as a solid tie — otherwise the whole
    tombstone check is graded against a zone shape nothing emits.
    """
    pts = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    for thermal, expected in ((True, "thermal"), (False, "solid")):
        text = _emit_zone(1, "GND", "F.Cu", pts, thermal=thermal)
        node = sexpr.loads(text)
        assert sexpr.tag_of(node) == "zone"
        assert stencil._connect_mode(node) == expected


# --- (b) an SMD pad with no F.Paste is an ERROR in validate_against_fab -----


def _board_spec():
    return parse_board_spec({"layers": 2, "size_mm": [40.0, 30.0]})


def _no_paste_board(tmp_path: Path) -> Path:
    return _pcb(tmp_path, _chip_0402(
        "R3", 20.0, 15.0, net1="GND", net2="SIG", paste2=False))


def test_missing_paste_is_an_error_in_validate_against_fab(tmp_path: Path):
    pcb = _no_paste_board(tmp_path)
    res = validate_against_fab(_board_spec(), routed_pcb=pcb,
                               stencil_review=True)
    assert res["ok"] is False
    errs = [v for v in res["violations"] if v["rule"] == "paste_layer_missing"]
    assert len(errs) == 1, res["violations"]
    assert errs[0]["severity"] == "error"
    assert errs[0]["ref"] == "R3"
    assert errs[0]["pads"] == ["2"]
    assert "*.Paste" in errs[0]["message"]
    # The full review rides along, counts AND lists.
    assert res["stencil"]["counts"]["paste_layer_missing"] == 1
    assert res["stencil"]["footprints"] == 1
    assert res["stencil"]["smd_pads"] == 2


def test_all_pads_pasted_is_clean(tmp_path: Path):
    pcb = _pcb(tmp_path, _chip_0402("R4", 20.0, 15.0, net1="GND", net2="SIG"))
    res = validate_against_fab(_board_spec(), routed_pcb=pcb,
                               stencil_review=True)
    assert res["ok"] is True
    assert res["stencil"]["counts"]["errors"] == 0
    assert res["stencil"]["findings"] == []


def test_unplaced_footprints_are_skipped(tmp_path: Path):
    """Test points / fiducials are deliberately paste-free — not an error.

    Without this, solar_charger reports 8 phantom errors (TP1-TP8).
    """
    pcb = _pcb(tmp_path, _footprint(
        "TP1", 20.0, 15.0,
        _pad("1", 0.0, 0.0, 1.0, 1.0, "SIG", layers='"F.Cu" "F.Mask"'),
        attr="exclude_from_pos_files", lib="TestPoint:TestPoint_Pad_D1.0mm"))
    review = stencil.review_stencil_paste(pcb)
    assert review["findings"] == []
    assert review["skipped_unplaced"] == ["TP1"]


def test_blank_numbered_pads_are_not_paste_errors(tmp_path: Path):
    """Same guard ``footprints.validate.find_mask_paste_issues`` uses."""
    pcb = _pcb(tmp_path, _footprint(
        "J1", 20.0, 15.0,
        _pad("", 0.0, 0.0, 1.0, 1.0, "", layers='"F.Cu" "F.Mask"')))
    assert _of_kind(stencil.review_stencil_paste(pcb),
                    "paste_layer_missing") == []


_TH_PAD = ('\t\t(pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.8) '
           '(layers "*.Cu" "*.Mask") (net 1 "GND"))')


def test_through_hole_pads_need_no_paste(tmp_path: Path):
    pcb = _pcb(tmp_path, "\n".join([
        '\t(footprint "Connector:PinHeader"',
        '\t\t(layer "F.Cu")',
        "\t\t(at 20 15)",
        "\t\t(attr through_hole)",
        '\t\t(property "Reference" "J2" (at 0 -1 0) (layer "F.SilkS"))',
        _TH_PAD,
        "\t)",
    ]))
    assert _of_kind(stencil.review_stencil_paste(pcb),
                    "paste_layer_missing") == []


# --- (c) window-pane suggestion WITH segment geometry ----------------------


def _exposed_pad_board(tmp_path: Path, side_mm: float = 3.0,
                       rot: float = 0.0) -> Path:
    return _pcb(tmp_path, _footprint(
        "U1", 20.0, 15.0,
        _pad("9", 0.0, 0.0, side_mm, side_mm, "GND"),
        rot=rot, lib="Package_DFN_QFN:QFN-16"))


def test_window_pane_suggested_with_segment_geometry(tmp_path: Path):
    pcb = _exposed_pad_board(tmp_path, side_mm=3.0)
    found = _of_kind(stencil.review_stencil_paste(pcb), "window_pane_suggested")
    assert len(found) == 1
    d = found[0]["detail"]
    assert d["aperture_area_mm2"] == pytest.approx(9.0)
    assert d["grid"] == [2, 2]
    segments = d["segments"]
    assert len(segments) == 4
    # Geometry, not advice: real board-frame centres, sizes, area ratios.
    assert {(s["x"], s["y"]) for s in segments} == {
        (19.25, 14.25), (20.75, 14.25), (19.25, 15.75), (20.75, 15.75)}
    for s in segments:
        assert s["w"] == pytest.approx(1.5 * math.sqrt(0.65), abs=1e-3)
        assert s["h"] == pytest.approx(1.5 * math.sqrt(0.65), abs=1e-3)
        assert s["area_ratio"] > 0.66      # each window still releases paste
    printed = sum(s["w"] * s["h"] for s in segments)
    assert printed / 9.0 == pytest.approx(0.65, abs=1e-3)
    assert d["achieved_coverage"] == pytest.approx(0.65, abs=1e-3)


def test_window_pane_segments_follow_pad_rotation(tmp_path: Path):
    """Board frame is y-DOWN, so a 90° footprint rotates its pads CLOCKWISE."""
    pcb = _pcb(tmp_path, _footprint(
        "U2", 20.0, 15.0,
        _pad("9", 0.0, 0.0, 4.0, 2.0, "GND", extra=""),
        lib="Package_DFN_QFN:QFN-16"))
    flat = _of_kind(stencil.review_stencil_paste(pcb),
                    "window_pane_suggested")[0]["detail"]
    assert flat["grid"] == [3, 2]
    # Every segment centre must sit inside the pad it subdivides.
    for s in flat["segments"]:
        assert 18.0 <= s["x"] <= 22.0
        assert 14.0 <= s["y"] <= 16.0
    # Direct check of the rotation helper the suggestion uses.
    rotated = stencil.window_pane_segments(
        4.0, 2.0, max_aperture_mm=1.5, coverage=0.65,
        centre=(20.0, 15.0), rot_deg=90.0, thickness_mm=0.12)
    first = rotated[0]
    assert (first["dx"], first["dy"]) == (pytest.approx(-4.0 / 3.0, abs=1e-3),
                                          pytest.approx(-0.5))
    # R(-90) on (dx, dy) ⇒ (dy, -dx) — the y-DOWN clockwise convention.
    assert (first["x"], first["y"]) == (pytest.approx(19.5),
                                        pytest.approx(16.3333, abs=1e-3))


def test_small_pads_get_no_window_pane(tmp_path: Path):
    pcb = _exposed_pad_board(tmp_path, side_mm=1.5)   # 2.25 mm2 < 4.0 threshold
    assert _of_kind(stencil.review_stencil_paste(pcb),
                    "window_pane_suggested") == []


def test_window_pane_threshold_is_a_fab_profile_knob(tmp_path: Path):
    from dataclasses import replace
    pcb = _exposed_pad_board(tmp_path, side_mm=1.8)   # 3.24 mm2
    assert _of_kind(stencil.review_stencil_paste(pcb),
                    "window_pane_suggested") == []    # under the 4.0 default
    tight = replace(get_fab_profile(None), window_pane_min_area_mm2=2.0)
    found = _of_kind(stencil.review_stencil_paste(pcb, profile=tight),
                     "window_pane_suggested")
    assert len(found) == 1
    assert found[0]["detail"]["threshold_mm2"] == 2.0
    assert found[0]["detail"]["grid"] == [2, 2]


# --- IPC-7525B aperture arithmetic + the paste-expansion band ---------------


def test_area_and_aspect_ratio_formulas():
    # A 0.5 x 0.5 mm aperture on a 0.12 mm foil: 0.25 / (2*1.0*0.12) = 1.0417
    assert stencil.aperture_area_ratio(0.5, 0.5, 0.12) == pytest.approx(1.04167,
                                                                       abs=1e-4)
    assert stencil.aperture_aspect_ratio(0.5, 0.25, 0.12) == pytest.approx(
        0.25 / 0.12)
    assert stencil.aperture_area_ratio(0.0, 0.5, 0.12) == 0.0
    assert stencil.aperture_aspect_ratio(0.5, 0.5, 0.0) == 0.0


def test_area_ratio_low_is_flagged(tmp_path: Path):
    """0.30 mm square lands (0.5 mm-pitch CSP) on a stock 0.12 mm foil.

    A square aperture's area ratio is ``s / 4t`` — 0.30 / 0.48 = 0.625, under
    the 0.66 IPC-7525B floor. (The emitter's own 01005 land, 0.40 x 0.30,
    clears it at 0.71: the small-package problem starts below that.)
    """
    pcb = _pcb(tmp_path, _footprint(
        "U3", 20.0, 15.0,
        _pad("1", -0.25, 0.0, 0.30, 0.30, "GND"),
        _pad("2", 0.25, 0.0, 0.30, 0.30, "SIG"),
        lib="Package_CSP:WLCSP"))
    review = stencil.review_stencil_paste(pcb)
    low = _of_kind(review, "stencil_area_ratio_low")
    assert len(low) == 2
    assert low[0]["detail"]["area_ratio"] == pytest.approx(0.625, abs=1e-3)
    assert stencil.aperture_area_ratio(0.40, 0.30, 0.12) > 0.66
    # The fix is actionable: it names the foil that WOULD clear the floor.
    max_foil = low[0]["detail"]["max_foil_mm"]
    assert stencil.aperture_area_ratio(0.30, 0.30, max_foil) == pytest.approx(
        0.66, abs=1e-3)
    assert max_foil < 0.12


def test_positive_paste_expansion_is_flagged(tmp_path: Path):
    pcb = _pcb(tmp_path, _chip_0402(
        "R5", 20.0, 15.0, net1="GND", net2="SIG",
        extra1=" (solder_paste_margin 0.05)"))
    found = _of_kind(stencil.review_stencil_paste(pcb),
                     "paste_expansion_positive")
    assert len(found) == 1
    assert found[0]["detail"]["margin_mm"] == pytest.approx(0.05)


def test_starved_aperture_is_flagged(tmp_path: Path):
    pcb = _pcb(tmp_path, _chip_0402(
        "R6", 20.0, 15.0, net1="GND", net2="SIG",
        extra1=" (solder_paste_margin_ratio -0.25)"))
    found = _of_kind(stencil.review_stencil_paste(pcb),
                     "paste_aperture_starved")
    assert len(found) == 1
    assert found[0]["detail"]["ratio"] == pytest.approx(-0.25)


def test_closed_aperture_is_an_error(tmp_path: Path):
    pcb = _pcb(tmp_path, _chip_0402(
        "R7", 20.0, 15.0, net1="GND", net2="SIG",
        extra1=" (solder_paste_margin -0.4)"))
    found = _of_kind(stencil.review_stencil_paste(pcb),
                     "paste_aperture_closed")
    assert len(found) == 1
    assert found[0]["severity"] == "error"
    assert stencil.review_stencil_paste(pcb)["ok"] is False


# --- opt-in contract -------------------------------------------------------


def test_stencil_review_is_off_by_default(tmp_path: Path):
    """No flag ⇒ the fab gate is byte-for-byte the pre-SR-763 result.

    Rule: a new check that today's boards do not satisfy must be opt-in.
    """
    pcb = _no_paste_board(tmp_path)
    default = validate_against_fab(_board_spec(), routed_pcb=pcb)
    explicit_off = validate_against_fab(_board_spec(), routed_pcb=pcb,
                                        stencil_review=False)
    assert default == explicit_off
    assert "stencil" not in default
    assert default["ok"] is True
    assert not [v for v in default["violations"]
                if v["rule"].startswith(("paste", "stencil", "tombstone",
                                         "window"))]


def test_stencil_review_without_a_board_says_so():
    res = validate_against_fab(_board_spec(), stencil_review=True)
    notes = [w for w in res["warnings"] if w["rule"] == "stencil review"]
    assert len(notes) == 1
    assert "no routed_pcb" in notes[0]["message"]
    assert "stencil" not in res


def test_emitter_output_unchanged_by_this_issue(tmp_path: Path):
    """Default-off canary: SR-763 adds no emission, so a build is unaffected.

    (The flag only reads a written board; nothing in ``pcb_writer`` changed.
    This is the cheap tripwire that keeps it that way.)
    """
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0402"},
                  {"ref": "C1", "value": "100nF", "footprint": "0402"}],
        "nets": [{"name": "GND", "nodes": [["R1", "2"], ["C1", "2"]]},
                 {"name": "SIG", "nodes": [["R1", "1"], ["C1", "1"]]}],
        "board": {"layers": 2, "size_mm": [40.0, 30.0]},
    }
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(spec), a, generate_pours=True)
    build_pcb(parse_spec(spec), b, generate_pours=True)
    assert a.read_bytes() == b.read_bytes()
    assert "(connect_pads\n" in a.read_text()      # thermal relief by default


# --- the flagship board ----------------------------------------------------


_SOLAR = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pcb"


@pytest.mark.skipif(not _SOLAR.exists(), reason="solar_charger not checked out")
def test_solar_charger_test_points_are_not_paste_errors():
    """The real 115-part board: every TP is skipped, none is an error.

    Measured 2026-08-01: 115 footprints / 377 placed SMD pads / 8 skipped
    test points / 37 warnings. U2 and U5 were 2 errors until #859: their thermal
    lands' paste is drawn as ``fp_poly`` on F.Paste, which the check did not read.
    """
    review = stencil.review_stencil_paste(_SOLAR)
    assert review["skipped_unplaced"], "no unplaced footprints detected"
    assert all(ref.startswith("TP") for ref in review["skipped_unplaced"])
    assert not [f for f in review["findings"] if f["ref"].startswith("TP")]
    assert review["counts"]["errors"] < review["footprints"] / 10
    assert set(_kinds(review)) <= {
        "paste_layer_missing", "paste_expansion_positive",
        "paste_aperture_starved", "paste_aperture_closed",
        "stencil_area_ratio_low", "stencil_aspect_ratio_low",
        "window_pane_suggested", "tombstone_thermal_imbalance",
        "tombstone_paste_asymmetry",
    }
