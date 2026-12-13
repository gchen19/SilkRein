"""SR-760 (epic SR-758): assembly fiducials — placement + the validate_against_fab gate.

Covers the three things the issue asks for:
  * ``build_project(fiducials=True)`` emits three asymmetric globals on a toy
    board and the result is DRC-clean;
  * the check flags a board with zero fiducials AND one whose three form a
    symmetric (rotation-ambiguous) pattern;
  * a fine-pitch part with no local fiducial nearby is reported at warning tier.

Plus the traps: a declared fiducial has to ride the page-centring translation
like a mounting hole, and a local fiducial must not count toward the global
presence floor.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb, build_project
from kicad_mcp.authoring.board_spec import (
    get_fab_profile,
    parse_board_spec,
    scan_fiducials,
    validate_against_fab,
)
from kicad_mcp.authoring.pcb.fiducials import (
    is_fine_pitch,
    min_pad_pitch,
    pattern_report,
)
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


DIVIDER = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [10, 10]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [30, 20]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "OUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"]]},
    ],
}


def _with_board(board: dict) -> dict:
    return {**DIVIDER, "board": board}


def _profile():
    return get_fab_profile(None)


def _kinds(report: dict) -> list[str]:
    return sorted(v.get("type", "?") for v in report.get("violations", []))


# --- default-off canary ----------------------------------------------------

def test_no_fiducials_by_default(tmp_path: Path):
    """Every pre-SR-760 board keeps emitting exactly what it did."""
    out = tmp_path / "plain.kicad_pcb"
    r = build_pcb(_with_board({"layers": 2, "size_mm": [40, 30]}), out)
    assert "Fiducial" not in out.read_text()
    assert "fiducials" not in r


# --- placement -------------------------------------------------------------

def test_three_globals_placed_and_asymmetric(tmp_path: Path):
    out = tmp_path / "fid.kicad_pcb"
    r = build_pcb(_with_board({"layers": 2, "size_mm": [40, 30]}), out,
                  fiducials=True)
    assert out.read_text().count('"kicad_mcp:Fiducial"') == 3
    fid = r["fiducials"]
    assert fid["auto_global"] == 3
    assert fid["pattern"]["shape"] == "scalene"
    assert fid["pattern"]["ambiguous"] is False
    assert fid["pattern"]["mirror_ambiguous"] is False


def test_fiducial_pad_is_copper_and_mask_only(tmp_path: Path):
    """No paste: a stencil aperture would put solder on the target."""
    out = tmp_path / "fid.kicad_pcb"
    build_pcb(_with_board({"layers": 2, "size_mm": [40, 30]}), out,
              fiducials=True)
    txt = out.read_text()
    block = txt.split('(footprint "kicad_mcp:Fiducial"')[1].split("\n\t)")[0]
    assert '(layers "F.Cu" "F.Mask")' in block
    assert "Paste" not in block
    # 1 mm dot in a 2 mm opening ⇒ 0.5 mm per-side expansion.
    assert "(solder_mask_margin 0.5)" in block
    assert '(pad "" smd circle' in block


@pytest.mark.parametrize("size", [[40, 40], [80, 30], [30, 80], [100, 100],
                                  [20, 15]])
def test_auto_pattern_never_symmetric(tmp_path: Path, size):
    """The placer's own output must never trip its own ambiguity check.

    A square board is the trap: three of four corners is an isosceles right
    triangle, so the placer slides the third dot along its edge.
    """
    r = build_pcb(_with_board({"layers": 2, "size_mm": size}),
                  tmp_path / f"{size[0]}x{size[1]}.kicad_pcb", fiducials=True)
    p = r["fiducials"]["pattern"]
    assert p["shape"] == "scalene", (size, p)
    assert not p["ambiguous"] and not p["mirror_ambiguous"]


def test_board_too_small_warns_rather_than_placing(tmp_path: Path):
    r = build_pcb(_with_board({"layers": 2, "size_mm": [4, 4]}),
                  tmp_path / "tiny.kicad_pcb", fiducials=True)
    assert r["fiducials"]["auto_global"] == 0
    assert any("too small" in w for w in r.get("warnings", []))


# --- the acceptance case: emitted board is DRC-clean -----------------------

def test_fiducials_add_no_drc_violations(cli: KiCadCli, tmp_path: Path):
    """Issue acceptance 1: three fiducials on a toy board, DRC-clean."""
    plain = tmp_path / "plain"
    withf = tmp_path / "withf"
    plain.mkdir()
    withf.mkdir()
    build_project(_with_board({"layers": 2, "size_mm": [40, 30]}), plain,
                  project_name="b")
    r = build_project(_with_board({"layers": 2, "size_mm": [40, 30]}), withf,
                      project_name="b", fiducials=True)
    assert r["fiducials"]["auto_global"] == 3

    before = cli.drc(plain / "b.kicad_pcb")
    after = cli.drc(withf / "b.kicad_pcb")
    assert before.ok and after.ok, (before.stderr, after.stderr)
    # No NEW kind of violation, and none at all on this board.
    assert _kinds(after.report) == _kinds(before.report)
    assert _kinds(after.report) == []


# --- pattern grading (unit) ------------------------------------------------

def test_pattern_equilateral_is_rotation_ambiguous():
    pts = [(20 + 10 * math.cos(math.radians(a)),
            15 + 10 * math.sin(math.radians(a))) for a in (90, 210, 330)]
    p = pattern_report(pts)
    assert p["shape"] == "equilateral"
    assert p["ambiguous"] is True


def test_pattern_collinear_is_degenerate():
    p = pattern_report([(5, 15), (20, 15), (35, 15)])
    assert p["shape"] == "collinear"
    assert p["degenerate"] and p["ambiguous"]


def test_pattern_fewer_than_three_is_insufficient():
    assert pattern_report([(0, 0), (10, 0)])["shape"] == "insufficient"
    assert pattern_report([])["ambiguous"] is True


def test_right_triangle_on_a_plain_board_is_not_isosceles():
    """Regression: the check's tolerance must be tight.

    On an 80x30 board the 3-of-4-corner pattern has a 74 mm leg and a 77.8 mm
    hypotenuse — within 5% of each other. A loose tolerance reported every
    ordinary wide board as mirror-ambiguous.
    """
    p = pattern_report([(3, 3), (77, 3), (77, 27)])
    assert p["shape"] == "scalene", p


def test_pattern_grades_the_widest_triple():
    """A fourth dot must not launder an ambiguous outer triangle."""
    pts = [(20 + 10 * math.cos(math.radians(a)),
            15 + 10 * math.sin(math.radians(a))) for a in (90, 210, 330)]
    assert pattern_report([*pts, (20.0, 15.0)])["ambiguous"] is True


# --- the check -------------------------------------------------------------

def test_scan_flags_board_with_no_fiducials(tmp_path: Path):
    """Issue acceptance 2a."""
    out = tmp_path / "none.kicad_pcb"
    build_pcb(_with_board({"layers": 2, "size_mm": [40, 30]}), out)
    found = scan_fiducials(out, _profile())
    presence = [f for f in found if f["rule"] == "fiducials"]
    assert len(presence) == 1
    assert presence[0]["severity"] == "error"
    assert presence[0]["requested"] == 0


def test_scan_flags_symmetric_pattern(tmp_path: Path):
    """Issue acceptance 2b."""
    pts = [(20 + 10 * math.cos(math.radians(a)),
            15 + 10 * math.sin(math.radians(a))) for a in (90, 210, 330)]
    out = tmp_path / "sym.kicad_pcb"
    build_pcb(_with_board({
        "layers": 2, "size_mm": [40, 30],
        "fiducials": [{"at_mm": [round(x, 3), round(y, 3)]} for x, y in pts],
    }), out)
    pat = [f for f in scan_fiducials(out, _profile())
           if f["rule"] == "fiducial pattern"]
    assert pat and pat[0]["severity"] == "error"
    assert "equilateral" in pat[0]["message"]


def test_scan_flags_collinear_pattern(tmp_path: Path):
    out = tmp_path / "col.kicad_pcb"
    build_pcb(_with_board({
        "layers": 2, "size_mm": [40, 30],
        "fiducials": [{"at_mm": [5, 15]}, {"at_mm": [20, 15]},
                      {"at_mm": [35, 15]}],
    }), out)
    pat = [f for f in scan_fiducials(out, _profile())
           if f["rule"] == "fiducial pattern"]
    assert pat and pat[0]["severity"] == "error"
    assert "collinear" in pat[0]["message"]


def test_scan_flags_copper_in_the_contrast_annulus(tmp_path: Path):
    """A dot dropped onto a pad loses the contrast the feature exists for."""
    out = tmp_path / "clash.kicad_pcb"
    build_pcb(_with_board({
        "layers": 2, "size_mm": [40, 30],
        # R1 sits at (10, 10) — put a fiducial right on it.
        "fiducials": [{"at_mm": [10, 10]}, {"at_mm": [37, 3]},
                      {"at_mm": [37, 27]}],
    }), out)
    clr = [f for f in scan_fiducials(out, _profile())
           if f["rule"] == "fiducial copper clearance"]
    assert clr and clr[0]["severity"] == "error"


def test_scan_clean_board_reports_nothing(tmp_path: Path):
    """Boards that did it right produce an empty report, not noise."""
    out = tmp_path / "ok.kicad_pcb"
    build_pcb(_with_board({"layers": 2, "size_mm": [40, 30]}), out,
              fiducials=True)
    assert scan_fiducials(out, _profile()) == []


# --- fine-pitch / local fiducials ------------------------------------------

def test_min_pad_pitch_and_fine_pitch_gate():
    from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
    qfn = [(x, y) for (_n, (x, y), _s) in FOOTPRINT_CATALOG["QFN-32"]["pads"]]
    assert min_pad_pitch(qfn) == pytest.approx(0.5, abs=1e-6)
    assert is_fine_pitch(qfn, 0.5)
    # A chip passive has close pads but is not a fine-pitch part.
    r0603 = [(x, y) for (_n, (x, y), _s) in FOOTPRINT_CATALOG["0603"]["pads"]]
    assert not is_fine_pitch(r0603, 0.5)


_QFN_SPEC = {
    "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "QFN-32", "at_mm": [30, 30]},
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [10, 10]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "1"], ["R1", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["R1", "2"]]},
    ],
}


def test_local_fiducial_auto_placed_for_fine_pitch_part(tmp_path: Path):
    r = build_pcb({**_QFN_SPEC, "board": {"layers": 2, "size_mm": [60, 60]}},
                  tmp_path / "qfn.kicad_pcb", fiducials=True)
    fid = r["fiducials"]
    assert fid["fine_pitch_parts"] == ["U1"]
    assert fid["auto_local"] == 1
    local = [s for s in fid["sites"] if s["kind"] == "local"]
    assert len(local) == 1 and local[0]["owner"] == "U1"


def test_fine_pitch_part_without_local_fiducial_warns(tmp_path: Path):
    """Issue acceptance 3 — warning tier, not an error."""
    out = tmp_path / "nolocal.kicad_pcb"
    build_pcb({**_QFN_SPEC, "board": {
        "layers": 2, "size_mm": [60, 60],
        "fiducials": [{"at_mm": [3, 3]}, {"at_mm": [57, 3]},
                      {"at_mm": [38.1, 57]}],
    }}, out)
    loc = [f for f in scan_fiducials(out, _profile())
           if f["rule"] == "local fiducial"]
    assert len(loc) == 1
    assert loc[0]["severity"] == "warning"
    assert "U1" in loc[0]["message"]


def test_local_fiducial_does_not_count_toward_the_global_floor(tmp_path: Path):
    out = tmp_path / "mixed.kicad_pcb"
    build_pcb({**_QFN_SPEC, "board": {
        "layers": 2, "size_mm": [60, 60],
        "fiducials": [{"at_mm": [3, 3]}, {"at_mm": [57, 3]},
                      {"at_mm": [25.5, 25.5], "kind": "local", "owner": "U1"}],
    }}, out)
    presence = [f for f in scan_fiducials(out, _profile())
                if f["rule"] == "fiducials"]
    assert presence and presence[0]["requested"] == 2


# --- the centring trap -----------------------------------------------------

def test_declared_fiducial_rides_the_page_centring_shift(tmp_path: Path):
    """A pinned fiducial must translate with the board, like a mounting hole.

    Differential test: a mounting hole and a fiducial declared at the SAME
    coordinate must still coincide in the emitted file. If the fiducial misses
    the ``_center_on_page`` rigid translation, they diverge by the offset.
    """
    out = tmp_path / "centred.kicad_pcb"
    build_pcb({**_QFN_SPEC, "board": {
        "layers": 2,
        "mounting_holes": [{"at_mm": [20, 20], "diameter_mm": 3.2}],
        "fiducials": [{"at_mm": [20, 20]}],
    }}, out, place_board=True, center_on_page=True)
    txt = out.read_text()
    mh_at = txt.split('"kicad_mcp:MountingHole"')[1].split("(at ")[1].split(")")[0]
    fid_at = txt.split('"kicad_mcp:Fiducial"')[1].split("(at ")[1].split(")")[0]
    assert mh_at == fid_at, (mh_at, fid_at)


# --- spec parsing ----------------------------------------------------------

def test_parse_rejects_mask_not_clearing_the_dot():
    with pytest.raises(ValueError, match="must exceed"):
        parse_board_spec({"layers": 2, "size_mm": [40, 30],
                          "fiducials": [{"at_mm": [3, 3], "copper_dia_mm": 1.0,
                                         "mask_dia_mm": 1.0}]})


def test_parse_rejects_unknown_kind():
    with pytest.raises(ValueError, match="must be 'global' or 'local'"):
        parse_board_spec({"layers": 2, "size_mm": [40, 30],
                          "fiducials": [{"at_mm": [3, 3], "kind": "panel"}]})


def test_parse_roundtrips_defaults():
    board = parse_board_spec({"layers": 2, "size_mm": [40, 30],
                              "fiducials": [{"at_mm": [3, 3]}]})
    assert len(board.fiducials) == 1
    f = board.fiducials[0]
    assert (f.copper_dia_mm, f.mask_dia_mm, f.kind) == (1.0, 2.0, "global")


# --- validate_against_fab wiring -------------------------------------------

def test_fiducial_check_is_opt_in(tmp_path: Path):
    """Default off — otherwise every pre-SR-760 board fails the presence rule."""
    out = tmp_path / "none.kicad_pcb"
    build_pcb(_with_board({"layers": 2, "size_mm": [40, 30]}), out)
    board = parse_board_spec({"layers": 2, "size_mm": [40, 30]})

    off = validate_against_fab(board, routed_pcb=out)
    assert off["ok"] is True
    assert not [v for v in off["violations"] if "fiducial" in v["rule"]]

    on = validate_against_fab(board, routed_pcb=out, check_fiducials=True)
    assert on["ok"] is False
    assert [v for v in on["violations"] if v["rule"] == "fiducials"]


def test_validate_passes_a_properly_fiducialled_board(tmp_path: Path):
    out = tmp_path / "good.kicad_pcb"
    build_pcb(_with_board({"layers": 2, "size_mm": [40, 30]}), out,
              fiducials=True)
    board = parse_board_spec({"layers": 2, "size_mm": [40, 30]})
    res = validate_against_fab(board, routed_pcb=out, check_fiducials=True)
    assert res["ok"] is True, res["violations"]
    assert not [w for w in res["warnings"] if "fiducial" in w["rule"]]


def test_scan_never_raises_on_a_bad_file(tmp_path: Path):
    bad = tmp_path / "bad.kicad_pcb"
    bad.write_text("(kicad_pcb (this is not")
    found = scan_fiducials(bad, _profile())
    assert all(f["severity"] in ("error", "warning") for f in found)
