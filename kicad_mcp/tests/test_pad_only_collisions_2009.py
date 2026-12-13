"""SR-2009 — two LOCKED parts on the same lands are not ``legal`` just because
neither footprint draws a courtyard. SR-2022 — a note says which box it measured.

The verdict called a pair a collision on a cross-net pad short or a DRAWN
courtyard overlap. A pad-only catalog footprint (shorthand ``"0603"``) draws no
courtyard, so two of them locked onto one point came back ``legal: true``,
labelled ``spacing_only`` — "only the 0.25 mm margins touch" — for 4.6 mm² of
shared copper; with an unconnected pad of one on a pad of the other KiCad DRC
itself reports ``clearance`` + ``solder_mask_bridge`` on that board.

Measured with ``kicad-cli pcb drc`` on the emitted boards (the two DRC tests
below pin it): no-net pad on copper ⇒ ``clearance`` error; pads of two parts
coincident on ONE net ⇒ nothing at all. So the first is labelled as a KiCad
finding (``pads_clearance``) and the second as a collision KiCad does not
report (``pads_overlap``).

SR-2022: every overlap / off-board note said "courtyard" for the placer's SPACING
ENVELOPE — pads + drawn courtyard, + silkscreen and Reference text for a
through-hole part, + 0.25 mm a side — which for a pin header is 0.55 mm wider
and 2.1 mm longer than its ``F.CrtYd``.

SR-2085: a CATALOG footprint (``"0603"``) is no longer pad-only — the emitter
writes the placer's envelope as its ``*.CrtYd`` — so the SR-2009 verdicts are
held here on the one kind of footprint that still draws none: a library
pass-through with pads and nothing else (``tests._pads_only_footprint``).
The catalog family gets its own tests at the end: the same poses are a
``courtyards_overlap``, and KiCad DRC reports each of them.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

import kicad_mcp.tools.authoring as tools_authoring
import kicad_mcp.tools.placement as tools_placement
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import pad_clash
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests._pads_only_footprint import PADS_ONLY_0603_KEY, pads_only_library_0603

# A library pass-through with the 0603 lands — pads (±0.825, 0) 0.9 x 1.0 mm —
# and no courtyard: KiCad has nothing to compare on it.
_PAD_ONLY = PADS_ONLY_0603_KEY
_CATALOG = "0603"             # the same lands; the emitter writes its courtyard (SR-2085)
_LIB = "Capacitor_SMD:C_0603_1608Metric"
_HDR = "Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical"

_BOTH = [{"name": "A", "nodes": [["C1", "1"], ["C2", "1"]]},
         {"name": "B", "nodes": [["C1", "2"], ["C2", "2"]]}]
# C2 pad 2 is in no net; at x = 8.4 it lands on C1 pad 1.
_C2_PAD2_NC = [{"name": "A", "nodes": [["C1", "1"], ["C2", "1"]]},
               {"name": "B", "nodes": [["C1", "2"]]}]
# Four nets, none shared: every pad of C1 is foreign to every pad of C2.
_APART_NETS = [{"name": n, "nodes": [[r, p]]}
               for n, r, p in (("A", "C1", "1"), ("B", "C1", "2"), ("C", "C2", "1"),
                               ("D", "C2", "2"))]
_STACKED = {"C1": (10.0, 10.0), "C2": (10.0, 10.0)}
_ABUT = {"C1": (10.0, 10.0), "C2": (10.0, 11.0)}       # 1.0 mm pads at 1.0 mm pitch
_SHIFTED = {"C1": (10.0, 10.0), "C2": (8.4, 10.0)}


@pytest.fixture(scope="module", autouse=True)
def _pads_only_footprint(tmp_path_factory):
    with pads_only_library_0603(tmp_path_factory.mktemp("pads_only_2009")):
        yield


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


def _spec(poses, nets, footprint=_PAD_ONLY, size=(20, 30)) -> dict:
    fp = footprint if isinstance(footprint, dict) else dict.fromkeys(poses, footprint)
    spec = {"board": {"layers": 2, "size_mm": list(size)},
            "parts": [{"ref": r, "value": "100n", "footprint": fp[r]} for r in poses],
            "nets": nets}
    try:
        parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")
    return spec


def _sidecar(pcb, poses) -> None:
    pcb.with_suffix(".constraints.json").write_text(json.dumps({"version": 1, "fixed": [
        {"ref": r, "x_mm": x, "y_mm": y, "lock": True} for r, (x, y) in poses.items()]}))


def _placed(tmp_path, poses, nets, **kw) -> dict:
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb, poses)
    return build_pcb(_spec(poses, nets, **kw), pcb, place_board=True)


def _notes(board_score, key="constraint_violations") -> dict:
    return {"/".join(v["refs"]): v.get("kicad")
            for v in board_score["violations"][key] if "overlap" in v["kind"]}


def _drc_errors(pcb, tmp_path) -> set:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], capture_output=True, check=False)
    return {v["type"] for v in json.loads(out.read_text()).get("violations", [])
            if v["severity"] == "error"}


# ── SR-2009 ────────────────────────────────────────────────────────────────────

def test_two_locked_pad_only_parts_on_one_point_are_not_legal(tmp_path):
    res = _placed(tmp_path, _STACKED, _BOTH)
    p = res["placement"]
    assert p["legal"] is False and p["courtyard_overlaps"] == 1
    assert p["locked_collisions"] == [
        {"refs": ["C1", "C2"], "kind": "pads_overlap", "pads": [["1", "1"], ["2", "2"]]}]
    assert p["locked_overlaps"] == {"total": 1, "collisions": 1, "spacing_only": 0,
                                    "unjudged": 0}
    assert _notes(p["board_score"]) == {"C1/C2": "pads_overlap"}


def test_the_warning_says_kicad_will_not_report_it(tmp_path):
    res = _placed(tmp_path, _STACKED, _BOTH)
    warn, = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert "C1/C2" in warn and "LOCKED" in warn
    assert "KiCad DRC does NOT report 1" in warn and "clean DRC does not clear" in warn


def test_an_unconnected_pad_on_another_parts_copper_is_not_legal(tmp_path):
    res = _placed(tmp_path, _SHIFTED, _C2_PAD2_NC)
    p = res["placement"]
    assert p["legal"] is False
    assert p["locked_collisions"] == [
        {"refs": ["C1", "C2"], "kind": "pads_clearance", "pads": [["1", "2"]]}]
    assert _notes(p["board_score"]) == {"C1/C2": "pads_clearance"}
    warn, = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert "unconnected pad" in warn and "KiCad DRC reports 1 of them" in warn


def test_two_unconnected_pads_on_each_other_are_not_legal(tmp_path):
    nets = [{"name": "A", "nodes": [["C1", "2"], ["C2", "1"]]}]     # C1.1, C2.2: no net
    p = _placed(tmp_path, _SHIFTED, nets)["placement"]
    assert p["legal"] is False
    assert [h["kind"] for h in p["locked_collisions"]] == ["pads_clearance"]


def test_pads_of_two_nets_sharing_an_edge_are_not_legal(tmp_path):
    """Pad-only 0603s on a 1 mm grid, one row apart: C1's pads end at y = 10.5
    where C2's begin. KiCad: ``shorting_items`` x 2."""
    res = _placed(tmp_path, _ABUT, _APART_NETS)
    p = res["placement"]
    assert p["legal"] is False
    assert p["locked_collisions"] == [
        {"refs": ["C1", "C2"], "kind": "pads_short", "pads": [["1", "1"], ["2", "2"]]}]
    warn, = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert "shorted pads: C1/C2" in warn and "KiCad DRC reports 1 of them" in warn


def test_an_unconnected_pad_sharing_an_edge_is_not_legal(tmp_path):
    p = _placed(tmp_path, _ABUT, _APART_NETS[:2])["placement"]        # C2: no nets
    assert p["legal"] is False
    assert [h["kind"] for h in p["locked_collisions"]] == ["pads_clearance"]


def test_pads_of_one_net_sharing_an_edge_stay_legal(tmp_path):
    """Two parts in parallel, butted: one copper island, KiCad clean."""
    p = _placed(tmp_path, _ABUT, _BOTH)["placement"]
    assert p["legal"] is True
    assert _notes(p["board_score"]) == {"C1/C2": "spacing_only"}


def test_pads_meeting_only_at_a_corner_are_not_judged(tmp_path):
    """C2 pad 1's corner on C1 pad 2's corner. The pads are roundrects: there
    is board between the two rounded corners, and KiCad DRC passes it."""
    poses = {"C1": (10.0, 10.0), "C2": (12.55, 11.0)}
    p = _placed(tmp_path, poses, _APART_NETS)["placement"]
    assert _notes(p["board_score"]) == {"C1/C2": "spacing_only"} and p["legal"] is True
    assert _drc_errors(tmp_path / "b.kicad_pcb", tmp_path) == set()


def test_a_cross_net_short_is_still_a_short(tmp_path):
    p = _placed(tmp_path, _SHIFTED, _BOTH)["placement"]       # C2.2 (B) on C1.1 (A)
    assert [h["kind"] for h in p["locked_collisions"]] == ["pads_short"]


def test_pads_of_one_net_partly_overlapping_are_a_collision(tmp_path):
    poses = {"C1": (10.0, 10.0), "C2": (10.0, 10.9)}      # pads overlap 0.1 mm in y
    p = _placed(tmp_path, poses, _BOTH)["placement"]
    assert p["legal"] is False
    assert _notes(p["board_score"]) == {"C1/C2": "pads_overlap"}


@pytest.mark.parametrize("pitch", [1.1, 1.4])
def test_pad_only_parts_that_do_not_touch_stay_legal(tmp_path, pitch):
    """0.1 mm and 0.4 mm of board between the pads: only the 0.25 mm margins
    overlap. Nothing is on anything — ``spacing_only`` is the true label."""
    poses = {"C1": (10.0, 10.0), "C2": (10.0, 10.0 + pitch)}
    res = _placed(tmp_path, poses, _BOTH)
    p = res["placement"]
    assert p["legal"] is True and p["locked_collisions"] == []
    assert _notes(p["board_score"]) == {"C1/C2": "spacing_only"}
    assert not any("LEGAL" in w for w in res["warnings"])


def test_a_pad_only_part_stacked_on_a_library_part_is_a_collision(tmp_path):
    """One drawn courtyard is still nothing for KiCad to compare."""
    assert not geom.emits_courtyard(parse_spec(_spec(_STACKED, _BOTH)).parts[0])
    p = _placed(tmp_path, _STACKED, _BOTH,
                footprint={"C1": _PAD_ONLY, "C2": _LIB})["placement"]
    assert p["legal"] is False
    assert _notes(p["board_score"]) == {"C1/C2": "pads_overlap"}


def test_two_library_parts_stacked_are_still_a_courtyard_overlap(tmp_path):
    p = _placed(tmp_path, _STACKED, _BOTH, footprint=_LIB)["placement"]
    assert p["locked_collisions"] == [{"refs": ["C1", "C2"], "kind": "courtyards_overlap"}]


def test_no_pad_only_pair_with_shared_copper_is_called_spacing_only(tmp_path):
    for i, (poses, nets) in enumerate(((_STACKED, _BOTH), (_SHIFTED, _C2_PAD2_NC),
                                       (_SHIFTED, _BOTH))):
        d = tmp_path / str(i)
        d.mkdir()
        p = _placed(d, poses, nets)["placement"]
        assert "spacing_only" not in _notes(p["board_score"]).values()
        assert p["locked_overlaps"]["spacing_only"] == 0


def test_kicad_drc_reports_the_unconnected_pad_as_a_clearance_error(tmp_path):
    _placed(tmp_path, _SHIFTED, _C2_PAD2_NC)
    errors = _drc_errors(tmp_path / "b.kicad_pcb", tmp_path)
    assert "clearance" in errors and "shorting_items" not in errors


def test_kicad_drc_reports_pads_of_two_nets_sharing_an_edge_as_a_short(tmp_path):
    _placed(tmp_path, _ABUT, _APART_NETS)
    assert "shorting_items" in _drc_errors(tmp_path / "b.kicad_pcb", tmp_path)


def test_kicad_drc_reports_an_unconnected_pad_sharing_an_edge_as_clearance(tmp_path):
    _placed(tmp_path, _ABUT, _APART_NETS[:2])
    errors = _drc_errors(tmp_path / "b.kicad_pcb", tmp_path)
    assert "clearance" in errors and "shorting_items" not in errors


def test_kicad_drc_is_silent_on_same_net_pads_sharing_lands(tmp_path):
    """Why ``pads_overlap`` is its own label and not ``unjudged``: "run DRC for
    KiCad's verdict" would come back clean. If KiCad ever starts reporting
    this, the label's wording is what has to change."""
    _placed(tmp_path, _STACKED, _BOTH)
    assert _drc_errors(tmp_path / "b.kicad_pcb", tmp_path) == set()


def test_movable_pad_only_parts_stacked_by_the_legalizer_are_labelled(tmp_path):
    refs = [f"C{i}" for i in range(1, 7)]
    spec = {"board": {"layers": 2, "size_mm": [5, 3]},
            "parts": [{"ref": r, "value": "100n", "footprint": _PAD_ONLY} for r in refs],
            "nets": [{"name": "A", "nodes": [[r, "1"] for r in refs]},
                     {"name": "B", "nodes": [[r, "2"] for r in refs]}]}
    res = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=True)
    p = res["placement"]
    notes = _notes(p["board_score"], "courtyard_overlaps")
    stacked = sorted(k for k, v in notes.items() if v == "pads_overlap")
    assert stacked and p["legal"] is False
    assert p["movable_overlaps"]["collisions"] == len(stacked)
    warn, = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert "KiCad DRC would report 0 " in warn
    assert f"{len(stacked)} put pads of two parts on the same lands" in warn
    # ``ok`` is not what SR-2009 changes: the build-failing kinds stay SR-1914's two.
    assert res["outline_fit"]["placement_collisions"] == []
    assert res["outline_fit"]["severity"] == "warning"


def test_mcp_place_board_seam(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb, _STACKED)
    res = _fn(tools_placement.place_board)(_spec(_STACKED, _BOTH), str(pcb))
    assert res["legality"]["legal"] is False
    assert _notes(res["board_score"]) == {"C1/C2": "pads_overlap"}
    assert any("PLACEMENT IS NOT LEGAL" in w and "C1/C2" in w for w in res["warnings"])


def test_mcp_build_project_seam(tmp_path):
    _sidecar(tmp_path / "p.kicad_pcb", _SHIFTED)
    res = _fn(tools_authoring.build_project)(
        _spec(_SHIFTED, _C2_PAD2_NC), str(tmp_path), "p", schematic=False, place_board=True)
    assert res["placement"]["legal"] is False
    # SR-2448: the parity sync names C2 pad 2 ``unconnected-(C2-Pad2)``, so on a
    # build_project board the touch is KiCad's ``shorting_items``.
    assert _notes(res["placement"]["board_score"]) == {"C1/C2": "pads_short"}


def test_the_docstring_names_the_new_labels():
    doc = " ".join((_fn(tools_placement.place_board).__doc__ or "").split())
    assert "pads_clearance" in doc and "pads_overlap" in doc
    assert "does NOT report" in doc


# ── the pad shapes ───────────────────────────────────────────────────────────

def _smd(x0, y0, x1, y1):
    """A roundrect SMD pad by its bounding rectangle, as ``(core, radius)``."""
    r = 0.25 * min(x1 - x0, y1 - y0)
    return ((x0 + r, y0 + r, x1 - r, y1 - r), r)


def _round(cx, cy, r=0.85):
    return ((cx, cy, cx, cy), r)


def test_smd_pads_butted_along_an_edge_touch_and_do_not_interpenetrate():
    a = _smd(0.0, 0.0, 0.9, 1.0)
    assert pad_clash.pad_contact(a, _smd(0.0, 1.0, 0.9, 2.0)) == pad_clash.TOUCHING
    assert pad_clash.pad_contact(a, _smd(0.9, 0.0, 1.8, 1.0)) == pad_clash.TOUCHING
    assert pad_clash.pad_contact(a, _smd(0.0, 0.9, 0.9, 1.9)) == pad_clash.INTERPENETRATING
    assert pad_clash.pad_contact(a, _smd(0.0, 1.002, 0.9, 2.002)) == pad_clash.APART


def test_rounded_corners_leave_board_between_pads_whose_rectangles_meet():
    a = _smd(0.0, 0.0, 0.9, 1.0)                       # corner radius 0.225
    assert pad_clash.pad_contact(a, _smd(0.9, 1.0, 1.8, 2.0)) == pad_clash.APART   # corner
    assert pad_clash.pad_gap(a, _smd(0.9, 1.0, 1.8, 2.0)) == pytest.approx(0.1864, abs=1e-4)
    # 0.4 mm of shared edge is less than the two corner radii: the flats do not meet
    assert pad_clash.pad_contact(a, _smd(0.5, 1.0, 1.4, 2.0)) == pad_clash.APART
    # the bounding rectangles overlap 0.05 x 0.05 mm at the corner; the copper does not
    assert pad_clash.pad_contact(a, _smd(0.85, 0.95, 1.75, 1.95)) == pad_clash.APART


def test_round_pads_whose_bounding_squares_overlap_at_a_corner_do_not_touch():
    a = _round(0.0, 0.0)
    assert pad_clash.pad_contact(a, _round(1.5, 1.5)) == pad_clash.APART    # 2.12 > 1.7
    assert pad_clash.pad_contact(a, _round(1.1, 1.1)) == pad_clash.INTERPENETRATING
    assert pad_clash.pad_contact(a, _round(1.7, 0.0)) == pad_clash.TOUCHING


def test_a_round_pad_against_a_square_cornered_one():
    square = ((0.65, 0.65, 2.35, 2.35), 0.0)           # a pin-1 land: radius 0
    assert pad_clash.pad_contact(_round(0.0, 0.0), square) == pad_clash.APART   # 0.92 away
    assert pad_clash.pad_contact(_round(0.2, 0.2), square) == pad_clash.INTERPENETRATING


def test_an_oval_pad_is_a_stadium_not_a_box():
    oval = ((-1.0, 0.0, 1.0, 0.0), 0.5)                # 3.0 x 1.0 mm
    assert pad_clash.pad_contact(oval, ((1.4, 0.4, 2.0, 1.0), 0.0)) == pad_clash.APART
    assert pad_clash.pad_contact(oval, ((1.4, -0.1, 2.0, 0.1), 0.0)) == pad_clash.INTERPENETRATING
    assert pad_clash.pad_contact(oval, ((1.5, -0.5, 2.5, 0.5), 0.0)) == pad_clash.TOUCHING


def test_the_shapes_are_the_ones_the_emitter_writes():
    spec = _spec({"J1": (10.0, 10.0), "C1": (20.0, 10.0)}, [],
                 footprint={"J1": _HDR, "C1": _CATALOG})
    for part in spec["parts"]:
        part["pcb_at_mm"] = [20.0 if part["ref"] == "C1" else 10.0, 10.0]
    parts = {p.ref: p for p in parse_spec(spec).parts}
    hdr = {n: (core, r) for n, core, r in pad_clash.pad_shapes_world(parts["J1"])}
    # SR-2032: a core is an oriented box (cx, cy, hw, hh, theta); axis-aligned here
    assert hdr["1"] == (pytest.approx((10.0, 10.0, 0.85, 0.85, 0.0)), 0.0)      # rect land
    assert hdr["2"] == (pytest.approx((10.0, 12.54, 0.0, 0.0, 0.0)), 0.85)      # round land
    cap = {n: (core, r) for n, core, r in pad_clash.pad_shapes_world(parts["C1"])}
    # 0.9 x 1.0 roundrect at x = 20 - 0.825, rratio 0.25
    assert cap["1"] == (pytest.approx((19.175, 10.0, 0.225, 0.275, 0.0)), pytest.approx(0.225))


# ── SR-2022 ────────────────────────────────────────────────────────────────────

def _headers(tmp_path, pitch, size=(30, 30)) -> dict:
    poses = {"J1": (10.0, 8.0), "J2": (10.0 + pitch, 8.0)}
    nets = [{"name": f"N{i}", "nodes": [["J1", str(i)], ["J2", str(i)]]} for i in range(1, 7)]
    return _placed(tmp_path, poses, nets, footprint=_HDR, size=size)


def test_the_envelope_is_larger_than_the_drawn_courtyard():
    """What the notes measure. 1x06 header, footprint-local: F.CrtYd
    (-1.77, -1.77)-(1.77, 14.47); the envelope adds the silk line (to ±1.795),
    the Reference text above pin 1 (to y = -3.33), then 0.25 mm a side."""
    part = parse_spec(_spec({"J1": (0.0, 0.0)}, [], footprint=_HDR)).parts[0]
    assert geom.library_courtyard_rects(part, 0.0) == [
        pytest.approx((-1.77, -1.77, 1.77, 14.47))]
    assert geom.courtyard_offset_rect(part, rot_deg=0.0) == pytest.approx(
        (-2.045, -3.58, 2.045, 14.745))


def test_a_note_names_the_spacing_envelope_not_the_courtyard(tmp_path):
    """Headers at 3.8 mm pitch: the two F.CrtYd outlines are 0.26 mm APART and
    the envelopes overlap 0.29 mm. The note said "courtyards overlap"."""
    res = _headers(tmp_path, 3.8)
    p = res["placement"]
    note, = [v for v in p["board_score"]["violations"]["constraint_violations"]
             if v["kind"] == "locked_overlap"]
    assert note["kicad"] == "spacing_only" and p["legal"] is True
    assert "spacing envelopes overlap" in note["detail"]
    assert "courtyard" not in note["detail"]


def test_an_off_board_note_names_the_spacing_envelope_too(tmp_path):
    res = _headers(tmp_path, 3.8, size=(15.5, 30))        # J2's envelope crosses x = 15.5
    notes = [v for v in res["placement"]["board_score"]["violations"]["constraint_violations"]
             if v["kind"] == "locked_off_board"]
    assert [v["refs"] for v in notes] == [["J2"]]
    assert "spacing envelope (" in notes[0]["detail"]
    assert "courtyard" not in notes[0]["detail"]


def test_the_envelope_did_not_change(tmp_path):
    """SR-2022 is wording: the score, and so ``legal``, are what they were."""
    res = _headers(tmp_path, 3.8)
    note, = res["placement"]["board_score"]["violations"]["constraint_violations"]
    assert note["value"] == pytest.approx(0.29 * (14.745 + 3.58), abs=1e-3)


# ── SR-2085: the catalog family draws its courtyard ────────────────────────────

def _drc_types(pcb, tmp_path) -> list:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    out = tmp_path / "drc_all.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], capture_output=True, check=False)
    return sorted(v["type"] for v in json.loads(out.read_text()).get("violations", [])
                  if v["severity"] == "error")


def test_a_catalog_footprint_is_not_pad_only():
    """The premise SR-2009 was written on, and what replaced it."""
    cat, lib = (parse_spec(_spec({"C1": (0.0, 0.0)}, [], footprint=fp)).parts[0]
                for fp in (_CATALOG, _PAD_ONLY))
    assert geom.emits_courtyard(cat) and not geom.emits_courtyard(lib)
    # same lands, same spacing envelope — only one of them is on the board
    assert geom.courtyard_offset_rect(cat, rot_deg=0.0) == pytest.approx(
        geom.courtyard_offset_rect(lib, rot_deg=0.0))
    assert geom.library_courtyard_rects(cat, 0.0) == [
        pytest.approx(geom.courtyard_offset_rect(cat, rot_deg=0.0))]
    assert geom.library_courtyard_rects(lib, 0.0) is None


def test_two_locked_catalog_parts_on_one_point_are_a_courtyard_overlap(tmp_path):
    """The SR-2009 board with the catalog family: same-net pads on the same
    lands. KiCad was silent on it; it now reports the pair."""
    res = _placed(tmp_path, _STACKED, _BOTH, footprint=_CATALOG)
    p = res["placement"]
    assert p["legal"] is False and p["courtyard_overlaps"] == 1
    assert p["locked_collisions"] == [{"refs": ["C1", "C2"], "kind": "courtyards_overlap"}]
    assert _notes(p["board_score"]) == {"C1/C2": "courtyards_overlap"}
    warn, = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert "courtyards overlapping: C1/C2" in warn and "does NOT report" not in warn
    assert _drc_types(tmp_path / "b.kicad_pcb", tmp_path) == ["courtyards_overlap"]


@pytest.mark.parametrize("pitch", [1.1, 1.4])
def test_catalog_parts_closer_than_their_margins_are_a_kicad_error(tmp_path, pitch):
    """0.1 mm and 0.4 mm of board between the pads. On a courtyard-less
    footprint that is ``spacing_only`` and legal; the catalog family's
    courtyards (1.5 mm tall) overlap by 0.4 / 0.1 mm and KiCad says so."""
    poses = {"C1": (10.0, 10.0), "C2": (10.0, 10.0 + pitch)}
    res = _placed(tmp_path, poses, _BOTH, footprint=_CATALOG)
    p = res["placement"]
    assert p["legal"] is False
    assert p["locked_collisions"] == [{"refs": ["C1", "C2"], "kind": "courtyards_overlap"}]
    assert _drc_types(tmp_path / "b.kicad_pcb", tmp_path) == ["courtyards_overlap"]


def test_catalog_parts_whose_courtyards_share_an_edge_are_legal(tmp_path):
    """1.5 mm pitch: the two 1.5 mm courtyards touch and do not overlap.
    Boxes that touch are legal to the placer and clean to KiCad."""
    poses = {"C1": (10.0, 10.0), "C2": (10.0, 11.5)}
    res = _placed(tmp_path, poses, _BOTH, footprint=_CATALOG)
    p = res["placement"]
    assert p["legal"] is True and p["locked_collisions"] == []
    assert _drc_types(tmp_path / "b.kicad_pcb", tmp_path) == []


def test_a_catalog_part_stacked_on_a_library_part_is_a_courtyard_overlap(tmp_path):
    """Both footprints carry a courtyard now, so KiCad compares the pair."""
    res = _placed(tmp_path, _STACKED, _BOTH, footprint={"C1": _CATALOG, "C2": _LIB})
    p = res["placement"]
    assert p["legal"] is False
    assert _notes(p["board_score"]) == {"C1/C2": "courtyards_overlap"}
    assert "courtyards_overlap" in _drc_types(tmp_path / "b.kicad_pcb", tmp_path)


def test_a_catalog_part_stacked_on_a_courtyard_less_part_is_still_pads_overlap(tmp_path):
    """One courtyard is nothing for KiCad to compare: SR-2009's label stands."""
    res = _placed(tmp_path, _STACKED, _BOTH, footprint={"C1": _CATALOG, "C2": _PAD_ONLY})
    assert _notes(res["placement"]["board_score"]) == {"C1/C2": "pads_overlap"}
    assert _drc_types(tmp_path / "b.kicad_pcb", tmp_path) == []
