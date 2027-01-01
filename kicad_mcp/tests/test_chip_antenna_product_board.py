"""A catalog chip antenna on a real board: its keep-out, its rules, its build.

The keep-out tool replaced a correct ceramic clearance with the bare pad box and
said ``ok``; the rules crashed on four catalog parts and never accepted the
mounting token ``end``; the emitter drew one part's pads for all of them; and a
spec could not say its antenna was a chip. The expected rectangles here are
worked by hand from the catalog's millimetres, not read back from the code.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
from silkrein.authoring.authoring.antenna_keepout import generate_antenna_keepout
from silkrein.authoring.authoring.project_builder_stages import _grade_antennas
from silkrein.authoring.authoring.rf_antennas_block import rf_spec_problems
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.em.openems.chip_antenna_static import (
    chip_antenna_keepout_rect,
    emit_chip_antenna_board,
    evaluate_chip_antenna,
)
from silkrein.parts.footprints.antenna_catalog import load_catalog

AT18 = "2450AT18A0100001E"          # 3.2 x 1.6 mm body, 6.5 x 4 mm clearance, corner
LONG_PART = "2450AT43B100E-AEC"     # 7 x 2 mm body, 10 x 4.87 mm clearance
END_ONLY = "ANT3216LL00R2400A"      # its board has it in the middle of the short end
CHIPS = [e["mpn"] for e in load_catalog()["entries"]
         if e["antenna_type"] == "chip" and e.get("ground_clearance_mm")]
BOARD = (0.0, 0.0, 46.0, 20.0)


def _keepout(pcb, **kw):
    return generate_antenna_keepout(pcb, antenna_ref="AE1", drc=False, refill=False, **kw)


def _no_keepout(path):
    """The emitted board without its ANT_CLEARANCE rule area."""
    text = path.read_text()
    a = text.index('\t(zone (net 0)')
    path.write_text(text[:a] + text[text.index("\t(gr_line", a):])
    return path


# --- the rectangle ----------------------------------------------------------

@pytest.mark.parametrize(("at", "rot", "want"), [
    # In the corner, body along y: slid in from y 13.9..20.4 to end at the outline.
    ((44.0, 17.15), 90, [42.0, 13.5, 46.0, 20.0]),
    # Mid-board: centred, nothing to slide against.
    ((23.0, 10.0), 90, [21.0, 6.75, 25.0, 13.25]),
    ((23.0, 10.0), 0, [19.75, 8.0, 26.25, 12.0]),
    # 0.6 mm further from the right side: a 0.6 mm sliver of pour would be left
    # outboard of the chip, so the area runs on to the edge.
    ((43.4, 17.15), 270, [41.4, 13.5, 46.0, 20.0]),
])
def test_the_vendor_rectangle_is_placed_on_the_board(at, rot, want):
    assert chip_antenna_keepout_rect(AT18, at, rot, BOARD) == pytest.approx(want)


@pytest.mark.parametrize(("mpn", "at", "rot", "board", "word"), [
    (AT18, (44, 17), 45, BOARD, "multiple of 90"),
    (AT18, (60, 17), 90, BOARD, "outside the board"),
    ("0900AT43A0070", (10, 5), 0, (0, 0, 20, 45), "does not fit"),   # needs 30 mm of edge
    ("ACAG0301-2450-T", (44, 17), 90, BOARD, "no clearance rectangle"),
    ("NOPE", (44, 17), 90, BOARD, "find_antennas"),
])
def test_a_rectangle_that_cannot_be_right_is_refused(mpn, at, rot, board, word):
    with pytest.raises(ValueError, match=word):
        chip_antenna_keepout_rect(mpn, at, rot, board)


# --- the keep-out tool --------------------------------------------------------

@pytest.mark.parametrize("mpn", [None, AT18])
def test_a_correct_ceramic_keepout_is_not_shrunk(tmp_path, mpn):
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    out = _keepout(pcb, mpn=mpn)
    assert out["ok"] and out["rect_mm"] == [42.0, 13.5, 46.0, 20.0]
    assert out["rect_source"] == "existing_area_meets_catalog"
    assert out["chip_clearance_after"]["status"] == "pass"
    assert evaluate_chip_antenna(out["pcb_out"], AT18, "AE1")["passed"] is True


def test_a_larger_area_stays_larger_and_a_short_one_grows_to_the_catalog(tmp_path):
    big, small = tmp_path / "big.kicad_pcb", tmp_path / "small.kicad_pcb"
    emit_chip_antenna_board(AT18, big, board_mm=(46, 20), clearance_mm=(8, 6))
    emit_chip_antenna_board(AT18, small, board_mm=(46, 20), clearance_mm=(5, 2))
    out = _keepout(big, mpn=AT18)
    assert out["rect_mm"] == [40.0, 12.0, 46.0, 20.0]
    # 2 mm wide puts the chip at x 45, 1 mm off the side: 4 mm wide is x 42..46.
    out = _keepout(small, mpn=AT18)
    assert out["chip_clearance_before"]["status"] == "fail"
    assert out["rect_mm"] == [42.0, 13.5, 46.0, 20.0]
    assert out["chip_clearance_after"]["status"] == "pass"


def test_a_board_with_no_keepout_gets_the_catalogs(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    out = _keepout(_no_keepout(pcb), mpn=AT18)
    assert out["rect_source"] == "catalog_clearance"
    assert out["rect_mm"] == [42.0, 13.5, 46.0, 20.0]
    assert (out["chip_clearance_before"]["status"],
            out["chip_clearance_after"]["status"]) == ("fail", "pass")


def test_a_neighbouring_area_is_left_alone(tmp_path):
    """It overlaps the new one and reaches past it: removing it would un-clear
    ground that belongs to something else."""
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    other = ('\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (name "SENSOR") (uuid "s1")\n'
             "\t\t(hatch edge 0.5)\n\t\t(keepout (tracks allowed) (vias allowed) (pads allowed) "
             "(copperpour not_allowed) (footprints allowed))\n"
             "\t\t(polygon (pts (xy 36 10) (xy 42.5 10) (xy 42.5 15) (xy 36 15))))\n")
    text = pcb.read_text()
    pcb.write_text(text.rstrip()[:-1] + other + ")\n")
    out = _keepout(pcb, mpn=AT18)
    assert [a["name"] for a in out["removed_areas"]] == ["ANT_CLEARANCE"]
    assert '(name "SENSOR")' in Path(out["pcb_out"]).read_text()


def test_a_pads_only_antenna_nobody_knows_is_refused(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    pcb.write_text(pcb.read_text().replace(AT18, "ANT-X"))
    kept = _keepout(pcb)                       # its area stands: nothing says it is wrong
    assert kept["rect_source"] == "existing_area"
    assert kept["rect_mm"] == [42.0, 13.5, 46.0, 20.0]
    out = _keepout(_no_keepout(pcb))
    assert out["ok"] is False and "mpn" in out["error"]
    out = _keepout(pcb, mpn="NOPE")
    assert out["ok"] is False and "find_antennas" in out["error"]


# --- the rules, across the catalog --------------------------------------------

@pytest.mark.parametrize("mpn", CHIPS)
def test_every_catalog_chip_can_pass_somewhere(tmp_path, mpn):
    """Clearance, mounting and keep-out all pass at one of the emitter's
    positions. Four parts crashed the rules here (a list-valued EVB size) and
    every end-only part failed at every position."""
    seen = {}
    for position in ("corner", "end"):
        b = emit_chip_antenna_board(mpn, tmp_path / f"{position}.kicad_pcb",
                                    board_mm=(150, 70), matching=False, position=position)
        rules = evaluate_chip_antenna(b["path"], mpn, "AE1")["rules"]
        assert rules["chip_clearance_vs_catalog"]["status"] == "pass"
        assert rules["antenna_keepout_declared"]["status"] == "pass"
        seen[position] = rules["chip_mounting_location"]["status"]
    assert "pass" in seen.values() or set(seen.values()) == {"skipped"}, seen


@pytest.mark.parametrize(("mpn", "position", "status"), [
    (END_ONLY, "end", "pass"), (END_ONLY, "edge", "fail"), (END_ONLY, "corner", "warn"),
    (AT18, "corner", "pass"), (AT18, "end", "fail"),
    ("PA.710.A", "edge", "pass"), ("PA.710.A", "centre", "fail"),
])
def test_mounting_tokens(tmp_path, mpn, position, status):
    """``edge`` is the middle of the 150 mm side, ``end`` of the 70 mm one."""
    b = emit_chip_antenna_board(mpn, tmp_path / "b.kicad_pcb", board_mm=(150, 70),
                                matching=False, position=position)
    r = evaluate_chip_antenna(b["path"], mpn, "AE1")["rules"]["chip_mounting_location"]
    assert r["status"] == status, r["note"]


def test_the_evb_size_is_read_from_a_list(tmp_path):
    b = emit_chip_antenna_board("2000AT18A0075001E", tmp_path / "b.kicad_pcb",
                                board_mm=(40, 20))
    r = evaluate_chip_antenna(b["path"], "2000AT18A0075001E", "AE1")["rules"]
    assert r["chip_ground_plane_vs_evb"]["evb_mm"] == [46.0, 20.0]
    assert r["chip_ground_plane_vs_evb"]["ratio"] == [0.87, 1.0]
    assert r["chip_ground_plane_vs_evb"]["status"] == "warn"


def test_a_matching_network_far_from_the_chip_is_a_warning(tmp_path):
    """A tenth of a guided wavelength at 2.45 GHz is 122.4 / sqrt(3.3) / 10 = 6.7 mm."""
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    near = evaluate_chip_antenna(pcb, AT18, "AE1")["rules"]["chip_matching_slots"]
    assert near["status"] == "pass" and near["reach_limit_mm"] == 6.7
    text = pcb.read_text()
    at = text.index("(at 41.0 12.0 0)")                     # C1, the source side
    pcb.write_text(text[:at] + "(at 10.0 12.0 0)" + text[at + len("(at 41.0 12.0 0)"):])
    far = evaluate_chip_antenna(pcb, AT18, "AE1")["rules"]["chip_matching_slots"]
    # FEED pad centre (44, 15.7); C1 now at (10, 12): hypot(34, 3.7) = 34.2
    assert far["status"] == "warn" and far["farthest_ref"] == "C1"
    assert far["farthest_mm"] == pytest.approx(34.2, abs=0.01)


def test_the_radios_own_network_belongs_at_the_radio(tmp_path):
    """A fourth part on the chain, 34 mm off, is not the antenna's tee."""
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    rf = next(i for i, n in _parse_pcb(pcb)["net_names"].items() if n == "RF")

    def pad(num, x, i, net):
        return (f'\t\t(pad "{num}" smd rect (at {x} 0) (size 0.5 0.5) (layers "F.Cu") '
                f'(net {i} "{net}"))\n')
    pcb.write_text(pcb.read_text().rstrip()[:-1] + (
        '\t(net 30 "SOC")\n\t(footprint "Inductor_SMD:L_0402" (layer "F.Cu") (uuid "l9") '
        '(at 10 12)\n\t\t(property "Reference" "L9" (at 0 0 0) (layer "F.SilkS"))\n'
        + pad(1, -0.5, 30, "SOC") + pad(2, 0.5, rf, "RF") + "\t)\n)\n"))
    m = evaluate_chip_antenna(pcb, AT18, "AE1")["rules"]["chip_matching_slots"]
    assert m["slots_found"] == 4 and m["status"] == "pass"


_L_SHAPE = ("(xy 42 19) (xy 43 19) (xy 43 15) (xy 45 15) (xy 45 13.5) (xy 46 13.5) "
            "(xy 46 20) (xy 42 20)")


def test_an_area_is_judged_by_its_shape_and_not_its_box(tmp_path):
    """The L covers 26 - 1 * 5.5 - 2 * 1.5 = 17.5 of the 26 mm2 inside its box."""
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    text = pcb.read_text()
    box = "(xy 42.0 13.5) (xy 46.0 13.5) (xy 46.0 20.0) (xy 42.0 20.0)"
    assert box in text
    pcb.write_text(text.replace(box, _L_SHAPE))
    r = evaluate_chip_antenna(pcb, AT18, "AE1")["rules"]["chip_clearance_vs_catalog"]
    # 17.5 / 26 = 67.3 %, read on a 40 x 40 grid
    assert r["status"] == "fail" and any(f"{n} %" in r["note"] for n in (67, 68))
    out = _keepout(pcb, mpn=AT18)
    assert out["rect_mm"] == [42.0, 13.5, 46.0, 20.0]
    assert out["chip_clearance_after"]["status"] == "pass"


def test_a_small_area_on_one_layer_is_not_hidden_by_the_other(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    text = pcb.read_text()
    a, b = text.index("\t(zone (net 0)"), text.index("\t(gr_line")
    area = text[a:b]
    small = area.replace('"F.Cu" "B.Cu"', '"B.Cu"').replace("42.0", "43.0")
    pcb.write_text(text[:a] + area.replace('"F.Cu" "B.Cu"', '"F.Cu"') + small + text[b:])
    r = evaluate_chip_antenna(pcb, AT18, "AE1")["rules"]["chip_clearance_vs_catalog"]
    assert r["status"] == "fail" and "{'B.Cu': '75 %'}" in r["note"]     # 3 of 4 mm


@pytest.mark.parametrize(("kw", "word"), [
    ({"rect_mm": (float("nan"), 1, 2, 3)}, "rect_mm"), ({"rect_mm": (1, 2, 3)}, "rect_mm"),
    ({"margin_mm": float("nan")}, "margin_mm"), ({"mpn": "146153-0050"}, "cabled"),
])
def test_the_keepout_tool_refuses_what_it_cannot_draw(tmp_path, kw, word):
    """NaN used to be written into the board with ``ok: True``."""
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    out = _keepout(pcb, **kw)
    assert out["ok"] is False and word in out["error"]


def test_the_wrong_mpn_is_noticed_by_the_land(tmp_path):
    """A 7 mm body on a 4.2 mm land."""
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    assert any("land mismatch" in w for w in _keepout(pcb, mpn=LONG_PART)["warnings"])
    g = _grade_antennas({"parts": [{"ref": "AE1", "value": AT18}],
                         "rf": {"antennas": [{"ref": "AE1", "mpn": LONG_PART}]}}, pcb)
    assert any("land mismatch" in w for w in g.warnings)
    assert any("one of the two is wrong" in w for w in g.warnings)


# --- the emitter --------------------------------------------------------------

def test_the_land_is_the_parts_own_or_says_it_is_not(tmp_path):
    def land(mpn):
        b = emit_chip_antenna_board(mpn, tmp_path / "b.kicad_pcb", board_mm=(60, 40),
                                    matching=False, position="end")
        return b["land"], [w for w in b.get("warnings", []) if "land pattern" in w]

    own, w = land(AT18)
    assert (own["length_mm"], own["basis"], w) == (4.2, "vendor_drawing", [])
    body, w = land(LONG_PART)            # 7 mm body: the 4.2 mm land ended inside it
    assert body["length_mm"] == 8.0 and body["basis"] == "stand_in_from_body"
    assert "Do not fab" in w[0]
    same, w = land("ANT3216LL00R2400A")
    assert same["basis"] == "same_body_as_2450AT18" and same["feed_pad"] == "S1" and w


@pytest.mark.parametrize(("mpn", "kw", "word"), [
    ("ACAG0301-2450-T", {}, "no clearance rectangle"),
    ("146153-0050", {}, "not mounted on the board"),
    (AT18, {"position": "left"}, "position must be"),
    (AT18, {"clearance_mm": (0, 4)}, "positive"),
])
def test_the_emitter_refuses_by_name(tmp_path, mpn, kw, word):
    with pytest.raises(ValueError, match=word):
        emit_chip_antenna_board(mpn, tmp_path / "b.kicad_pcb", matching=False, **kw)


def test_a_part_with_no_catalog_clearance_takes_the_callers(tmp_path):
    b = emit_chip_antenna_board("ACAG0301-2450-T", tmp_path / "b.kicad_pcb",
                                matching=False, clearance_mm=(8, 6))
    r = evaluate_chip_antenna(b["path"], "ACAG0301-2450-T", "AE1")
    assert r["rules"]["chip_clearance_vs_catalog"]["status"] == "unverified"


# --- the build's antenna block ------------------------------------------------

def _unrouted(path):
    path.write_text("".join(ln for ln in path.read_text().splitlines(keepends=True)
                            if not ln.startswith("\t(segment")))
    return path


def test_a_chip_entry_gets_the_chip_rules(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    g = _grade_antennas({"rf": {"antennas": [{"ref": "AE1", "mpn": AT18}]}}, _unrouted(pcb))
    row = g.block["antennas"]["AE1"]
    assert g.block["rules_ok"] is True and row["passed"] is True
    assert row["rules"]["chip_clearance_vs_catalog"]["status"] == "pass"
    # A build emits an unrouted board: no feed to grade yet, not a failure.
    assert row["rules"]["chip_feed_impedance"]["status"] == "unverified"


def test_a_chip_with_no_clearance_fails_the_build_block(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    spec = {"rf": {"antennas": [{"ref": "AE1", "mpn": AT18, "f0_hz": 868e6}]}}
    g = _grade_antennas(spec, _no_keepout(pcb))
    assert g.block["rules_ok"] is False
    assert any("chip_clearance_vs_catalog FAILED" in w for w in g.warnings)
    assert any("not f0_hz 868 MHz" in w for w in g.warnings)


@pytest.mark.parametrize(("rf", "word"), [
    ({"antenas": []}, "antenas"),
    ({"antennas": {"ref": "AE1"}}, "must be a list"),
    ({"antennas": [{"ref": "AE1", "mpn": AT18, "freq_hz": 1}]}, "freq_hz"),
    ({"antennas": [{"mpn": AT18}]}, "'ref'"),
    ({"antennas": [{"ref": "AE1"}]}, "f0_hz"),
    ({"antennas": [{"ref": "AE1", "mpn": ""}]}, "part number"),
    ({"antennas": [{"ref": "AE1", "f0_hz": 2.45}]}, "in Hz"),
    ({"antennas": [{"ref": "AE1", "f0_hz": float("nan")}]}, "in Hz"),
    ({"antennas": [{"ref": "AE1", "mpn": AT18, "band_hz": [2.5e9, 2.4e9]}]}, "low first"),
    ({"antennas": [{"ref": "AE1", "f0_hz": 2.45e9, "band_hz": [863e6, 870e6]}]}, "outside"),
    ({"antennas": [{"ref": "A", "f0_hz": 1e9}] * 2}, "more than once"),
])
def test_a_bad_rf_block_is_refused_by_name(tmp_path, rf, word):
    assert any(word in p for p in rf_spec_problems({"rf": rf}))
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    g = _grade_antennas({"rf": copy.deepcopy(rf)}, pcb)
    assert g.block["rules_ok"] is False and word in g.block["error"]
    assert any(w.startswith("rf spec refused") for w in g.warnings)


@pytest.mark.parametrize(("entry", "word"), [
    ({"ref": "AE9", "mpn": AT18}, "no footprint 'AE9'"),
    ({"ref": "AE1", "mpn": "NOPE"}, "find_antennas"),
    ({"ref": "AE1", "mpn": "146153-0050"}, "cabled"),
    ({"ref": "AE1", "mpn": AT18, "band_hz": [863e6, 870e6]}, "not band_hz 863 to 870 MHz"),
])
def test_an_entry_that_cannot_be_graded_warns(tmp_path, entry, word):
    """An error used to sit in the block with nothing in ``warnings``."""
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    g = _grade_antennas({"rf": {"antennas": [entry]}}, pcb)
    assert g.block["rules_ok"] is False and any(word in w for w in g.warnings)


def test_a_chip_declared_as_a_printed_antenna_is_pointed_out(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    emit_chip_antenna_board(AT18, pcb, board_mm=(46, 20))
    spec = {"parts": [{"ref": "AE1", "value": AT18}],
            "rf": {"antennas": [{"ref": "AE1", "f0_hz": 2.45e9}]}}
    assert any("add mpn" in w for w in _grade_antennas(spec, pcb).warnings)
