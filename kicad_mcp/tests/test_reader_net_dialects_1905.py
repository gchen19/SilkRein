"""SR-1905 — seven more board readers must read BOTH net dialects.

Residual of SR-1885. Our emitter writes a top-level ``(net N "name")`` table and
refers to it by id; KiCad 10's own save (and so every board after an SES
import, a refill, or the user pressing save) writes **no table** — pads, tracks,
vias and zones carry ``(net "name")`` only. Each reader below resolved nets
through the table alone and returned an empty-but-successful answer:

* ``stencil._parse_board`` — no pad, track or pour had a net;
* ``layout_rules_keepout._board_pad_centres_by_net`` — ``{}``;
* ``dft.read_probe_geometry`` — zero probe points;
* ``layout_rules_impedance.check_impedance_widths`` — zero segments, reported
  as "unrouted" (and it wanted one-line ``(segment …)`` too, so it was blind on
  every KiCad-saved board in either dialect);
* ``return_path.add_return_path_vias`` — "reference net not present", no vias;
* ``waypoint_steer.add_waypoint_testpads`` — every waypoint skipped;
* ``fixed_wiring.stamp_*`` — the one that already coped (its 2026-06-10 fix);
  pinned here so the shared reader it now uses cannot regress it.

The last three (and ``dft.insert_test_points``) also WRITE copper, so the write
side is pinned too: new copper goes out in the dialect the board already uses.
A bare ``(net 57)`` on a table-less board is not an error KiCad reports — it
loads on *no net* (or, for a small id, on whichever net KiCad itself numbered
that way).

Fixture pair ``tests/datasets/net_dialects_1905``: SR-1885's ``boxed_pad`` toy
with two tracks and a via on ``Y``, a via on ``Z`` and a ``W`` pour stamped on,
as our emitter dialect wrote it and as ``kicad-cli pcb upgrade --force``
(KiCad 10.0.0) re-saved it.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis import layout_rules_impedance as imp
from kicad_mcp.analysis import layout_rules_keepout as keepout
from kicad_mcp.analysis import pdn_parse, stencil
from kicad_mcp.authoring import return_path
from kicad_mcp.authoring.pcb import dft
from kicad_mcp.autorouter import fixed_wiring, waypoint_steer

DATA = Path(__file__).parent / "datasets" / "net_dialects_1905"
EMITTED = DATA / "boxed_pad_routed.emitted.kicad_pcb"
KICAD10 = DATA / "boxed_pad_routed.kicad10.kicad_pcb"
PAIR = pytest.mark.parametrize("pcb", [EMITTED, KICAD10], ids=["emitted", "kicad10"])
_TABLE_RE = re.compile(r'^\s*\(net \d+ "', re.MULTILINE)


def test_fixture_pair_is_one_board_in_two_dialects():
    """Guards the guard: two tabled files would pass this module on the bug."""
    assert _TABLE_RE.search(EMITTED.read_text())
    k10 = KICAD10.read_text()
    assert not _TABLE_RE.search(k10)
    assert not re.search(r"\(net \d+\)", k10)
    for name in ("BOXED", "Y", "Z", "W"):
        assert f'(net "{name}")' in k10


# --- 1. stencil ---------------------------------------------------------------

def _stencil_view(pcb: Path) -> dict:
    b = stencil._parse_board(pcb)
    name = lambda nid: b.net_names.get(nid) if nid is not None else None  # noqa: E731
    return {
        "pads": sorted((fp.ref, p.number, name(p.net_id) or "")
                       for fp in b.footprints for p in fp.pads),
        "tracks": sorted((t.start, t.end, t.width_mm, name(t.net_id))
                         for t in b.tracks),
        "zones": sorted((name(z.net_id), z.layers) for z in b.zones),
        "unreadable": b.nets_unreadable,
    }


def test_stencil_reads_the_same_board_in_either_dialect():
    a, b = _stencil_view(EMITTED), _stencil_view(KICAD10)
    assert a == b
    assert sum(1 for *_, net in b["pads"] if net) == 8
    assert [t[-1] for t in b["tracks"]] == ["Y", "Y"]
    assert b["zones"] == [("W", ("B.Cu",))]
    assert b["unreadable"] is None


def test_stencil_review_is_identical_in_either_dialect():
    a = stencil.review_stencil_paste(EMITTED)
    b = stencil.review_stencil_paste(KICAD10)
    a.pop("pcb"), b.pop("pcb")
    assert a == b
    assert "board_nets_unreadable" not in a["counts"]


# --- 2. keep-out pad centres --------------------------------------------------

def test_keepout_pad_centres_are_identical_in_either_dialect():
    a = keepout._board_pad_centres_by_net(sexpr.load(EMITTED))
    b = keepout._board_pad_centres_by_net(sexpr.load(KICAD10))
    assert a == b
    assert sorted(b) == ["BOXED", "W", "Y", "Z"]
    assert sum(len(v) for v in b.values()) == 8


# --- 3. DFT probe geometry ----------------------------------------------------

def _probe_view(pcb: Path):
    g = dft.read_probe_geometry(pcb)
    return sorted((p.kind, p.pad, p.net, p.at_mm, tuple(sorted(p.sides)))
                  for p in g.points)


def test_probe_geometry_is_identical_in_either_dialect():
    a, b = _probe_view(EMITTED), _probe_view(KICAD10)
    assert a == b
    assert len(b) == 10                                  # 8 pads + 2 vias
    assert sorted(p[2] for p in b if p[0] == "via") == ["Y", "Z"]


def test_dft_coverage_is_identical_in_either_dialect():
    a, b = dft.dft_coverage(EMITTED), dft.dft_coverage(KICAD10)
    for d in (a, b):
        d.pop("pcb", None)
    assert a["counts"] == b["counts"]
    assert a["covered"] == b["covered"] and a["uncovered"] == b["uncovered"]
    assert len(b["nets"]) == 4


# --- 4. impedance width audit -------------------------------------------------

@PAIR
def test_impedance_audit_sees_the_routed_widths(pcb):
    """Two ``Y`` tracks, 0.25 and 0.4 mm. Before SR-1905 both files read
    ``segments: 0`` (multi-line segments), i.e. "unrouted, ok"."""
    rule = imp.ImpedanceWidthRule(net="Y", z0_ohm=50.0, width_mm=0.25)
    res = imp.check_impedance_widths(pcb, [rule])
    (net,) = res["nets"]
    assert net["segments"] == 2
    assert net["widths_mm"] == [0.25, 0.4]
    assert net["off_target_widths_mm"] == [0.4]
    assert res["ok"] is False and res["mismatched_nets"] == ["Y"]


# --- 5. return-path stitch vias (reader + writer) ------------------------------

def _with_z_pours(pcb: Path, tmp_path: Path) -> Path:
    """``pcb`` plus a small ``Z`` pour on both outer layers round the ``Y`` via
    at (4, 3), stamped in the board's own dialect. #243: a companion via is only
    placed where it lands on reference pour on two layers of its span; the
    fixture carries no ``Z`` pour of its own."""
    out = tmp_path / f"{pcb.stem}.zpour.kicad_pcb"
    box = [(2, 1), (8, 1), (8, 5), (2, 5)]
    out.write_text(fixed_wiring.stamp_zone_pours(pcb.read_text(), [
        {"net": "Z", "layer": ly, "outline": box} for ly in ("F.Cu", "B.Cu")]))
    return out


@PAIR
def test_return_path_via_is_added_in_the_boards_own_dialect(pcb, tmp_path):
    pcb = _with_z_pours(pcb, tmp_path)
    out = tmp_path / "out.kicad_pcb"
    res = return_path.add_return_path_vias(
        pcb, out, ["Y"], reference_net="Z", radius_mm=1.5)
    assert res["ok"] is True and res["warnings"] == []
    assert (res["signal_vias"], res["added"]) == (1, 1)
    assert res["added_vias"][0]["at"] == [5.5, 3.0]
    new = out.read_text()[len(pcb.read_text()) - 4:]
    if "emitted" in pcb.name:
        assert res["reference_net_id"] == 3 and "(net 3)" in new
    else:
        assert res["reference_net_id"] is None and '(net "Z")' in new
        assert not re.search(r"\(net \d+\)", new)


# --- 6. fixed wiring / post-route pours (writer) -------------------------------

@PAIR
def test_fixed_wiring_is_stamped_in_the_boards_own_dialect(pcb):
    text = pcb.read_text()
    out = fixed_wiring.stamp_fixed_wiring(
        text,
        [{"net": "BOXED", "layer": "F.Cu", "width_mm": 0.25,
          "points": [(1, 14), (3, 14)]},
         {"net": "NOT_ON_BOARD", "layer": "F.Cu", "points": [(1, 15), (3, 15)]}],
        [{"net": "Z", "at_mm": (20, 14)}])
    out = fixed_wiring.stamp_zone_pours(out, [
        {"net": "Y", "layer": "F.Cu",
         "outline": [(12, 12), (15, 12), (15, 15), (12, 15)]}])
    assert out.count("(segment") - text.count("(segment") == 1   # unknown net skipped
    assert out.count("(via") - text.count("(via") == 1
    assert out.count("(zone") - text.count("(zone") == 1
    refs = re.findall(r"\(net [^\n]*\)", out[len(text) - 4:])
    if pcb is EMITTED:
        assert refs == ["(net 1)", "(net 3)", "(net 2)"]
    else:
        assert refs == ['(net "BOXED")', '(net "Z")', '(net "Y")']


# --- 7. waypoint test pads (reader + writer) -----------------------------------

@PAIR
def test_waypoint_testpad_lands_on_the_net_in_either_dialect(pcb):
    text = pcb.read_text()
    new, added, skipped = waypoint_steer.add_waypoint_testpads(text, [
        waypoint_steer.Waypoint("BOXED", 2.0, 14.0),
        waypoint_steer.Waypoint("NOT_ON_BOARD", 3.0, 14.0)])
    assert added == ["TP_WP_0"]
    assert skipped == [("NOT_ON_BOARD", "net not in board net table")]
    (ref,) = re.findall(r"\(net [^\n]*\)", new[len(text) - 4:])
    assert ref == ('(net 1 "BOXED")' if pcb is EMITTED else '(net "BOXED")')
    assert waypoint_steer.remove_waypoint_testpads(new) == text


# --- 8. DFT test-point insertion (writer) --------------------------------------

@PAIR
def test_inserted_test_point_is_written_in_the_boards_own_dialect(pcb, tmp_path):
    out = tmp_path / "tp.kicad_pcb"
    res = dft.insert_test_points(pcb, out, nets=["BOXED"])
    assert res["inserted"] == 1, res
    (ref,) = re.findall(r"\(net [^\n]*\)", out.read_text()[len(pcb.read_text()) - 4:])
    assert ref == ('(net 1 "BOXED")' if pcb is EMITTED else '(net "BOXED")')
    assert len(dft.read_probe_geometry(out).points) == 11


# --- 8b. RF via fence (writer; found by the SR-1905 package audit) ---------------

@PAIR
def test_rf_fence_vias_are_written_in_the_boards_own_dialect(pcb, tmp_path):
    """The reader went through ``_parse_pcb`` and was never blind, but the
    writer stamped the SYNTHETIC id — and our own re-read resolved it, so the
    fence check passed on copper KiCad put on another net."""
    from kicad_mcp.authoring.rf_fence import generate_rf_fence
    out = generate_rf_fence(pcb, f_max_hz=2.4e9, region=(13.0, 12.5, 15.0, 14.0),
                            reference_net="Z", dielectric_eps_r=4.4,
                            out_pcb=tmp_path / "f.kicad_pcb", verify=False)
    assert out["ok"] and out["vias_added"], out
    new = (tmp_path / "f.kicad_pcb").read_text()[len(pcb.read_text()) - 4:]
    refs = set(re.findall(r"\(net [^\n]*\)", new))
    assert refs == ({"(net 3)"} if pcb is EMITTED else {'(net "Z")'})


# --- 9. pads present, zero nets resolved ⇒ an error, never an empty success ----

def _board(pad_net: str, table: str = "") -> str:
    cells = [(-2, -1.5), (-2, 0), (-2, 1.5), (2, -1.5), (2, 0), (2, 1.5)]
    pads = "\n".join(
        f'(pad "{i + 1}" smd rect (at {x} {y}) (size 1 0.6)'
        f' (layers "F.Cu" "F.Paste" "F.Mask"){pad_net.format(i=i + 1)})'
        for i, (x, y) in enumerate(cells))
    return f"""(kicad_pcb (version 20241229) (generator test)
  {table}
  (gr_rect (start 80 80) (end 130 120) (layer "Edge.Cuts"))
  (footprint "test:SOIC6" (layer "F.Cu") (at 100 100)
    (property "Reference" "U1" (at 0 0))
    {pads})
  (via (at 90 90) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 9))
)
"""


UNREADABLE = {
    "dangling_ids": _board(" (net {i})"),            # ids into a table that is not there
    "netless_pads": _board(""),
    "all_net_zero": _board(' (net 0 "")', table='(net 0 "")'),
}
CASES = pytest.mark.parametrize("case", sorted(UNREADABLE))


@pytest.fixture
def unreadable(case, tmp_path) -> Path:
    p = tmp_path / f"{case}.kicad_pcb"
    p.write_text(UNREADABLE[case])
    return p


@CASES
def test_stencil_review_reports_unreadable_nets(unreadable):
    res = stencil.review_stencil_paste(unreadable)
    assert res["ok"] is False
    assert res["counts"]["board_nets_unreadable"] == 1
    assert "6 pads" in res["nets_unreadable"]
    assert res["smd_pads"] == 6               # net-independent checks still ran


@CASES
def test_keepout_pad_centres_raise_on_unreadable_nets(unreadable):
    with pytest.raises(pdn_parse.NetsNotReadable, match="6 pads"):
        keepout._board_pad_centres_by_net(sexpr.load(unreadable))


@CASES
def test_probe_geometry_raises_on_unreadable_nets(unreadable):
    with pytest.raises(pdn_parse.NetsNotReadable, match="6 pads"):
        dft.read_probe_geometry(unreadable)
    with pytest.raises(ValueError, match="named net"):   # what callers catch
        dft.dft_coverage(unreadable)


@CASES
def test_impedance_audit_is_not_ok_on_unreadable_nets(unreadable):
    rule = imp.ImpedanceWidthRule(net="Y", z0_ohm=50.0, width_mm=0.25)
    res = imp.check_impedance_widths(unreadable, [rule])
    assert res["ok"] is False and "6 pads" in res["error"]
    assert res["checked"] == 1 and res["nets"] == []


@CASES
def test_return_path_is_not_ok_on_unreadable_nets(unreadable, tmp_path):
    out = tmp_path / "o.kicad_pcb"
    res = return_path.add_return_path_vias(unreadable, out, ["Y"])
    assert res["ok"] is False and "6 pads" in res["error"]
    assert res["added"] == 0 and out.read_text() == unreadable.read_text()


def test_a_readable_board_without_the_reference_net_is_still_a_warned_no_op(tmp_path):
    """The guard is about READING. A board whose nets were read and that simply
    has no GND keeps the documented graceful no-op."""
    out = tmp_path / "o.kicad_pcb"
    res = return_path.add_return_path_vias(KICAD10, out, ["Y"], reference_net="GND")
    assert res["ok"] is True and res["added"] == 0
    assert "GND" in res["warnings"][0]
    assert out.read_text() == KICAD10.read_text()


def test_a_board_with_no_pads_is_not_an_error(tmp_path):
    """No pads ⇒ nothing was mis-read; these readers answer "empty" as before."""
    p = tmp_path / "empty.kicad_pcb"
    p.write_text('(kicad_pcb (version 20241229) (generator test) (net 0 "")'
                 ' (net 1 "A") (gr_rect (start 0 0) (end 9 9) (layer "Edge.Cuts")))')
    assert stencil.review_stencil_paste(p)["ok"] is True
    assert keepout._board_pad_centres_by_net(sexpr.load(p)) == {}
    assert dft.read_probe_geometry(p).points == []


# --- 10. the shared helpers ----------------------------------------------------

def test_net_ref_tokens_follow_the_boards_dialect():
    tabled = sexpr.loads('(kicad_pcb (net 0 "") (net 7 "GND") (net 3 "VIN")'
                         ' (segment (net 3)) (via (net "STAMPED")))')
    assert pdn_parse._net_ref_tokens(tabled) == {
        "GND": "7", "VIN": "3", "STAMPED": '"STAMPED"'}
    bare = sexpr.loads('(kicad_pcb (footprint "x" (pad "1" smd rect (net "GND"))'
                       ' (pad "2" smd rect (net ""))) (zone (net "A\\"B")))')
    assert pdn_parse._net_ref_tokens(bare) == {"GND": '"GND"', 'A"B': '"A\\"B"'}


def test_net_name_of_reads_all_three_forms():
    names = {4: "SW"}
    node = lambda s: sexpr.loads(f"(pad {s})")  # noqa: E731
    assert pdn_parse._net_name_of(node("(net 4)"), names) == "SW"
    assert pdn_parse._net_name_of(node('(net 4 "SW")'), {}) == "SW"
    assert pdn_parse._net_name_of(node('(net "SW")'), {}) == "SW"
    assert pdn_parse._net_name_of(node("(net 5)"), names) == ""
    assert pdn_parse._net_name_of(node("(size 1 1)"), names) == ""


# --- 11. what KiCad itself makes of the written copper --------------------------

def _kicad_roundtrip(board: Path) -> dict:
    """DRC the board (it must LOAD), re-save it with KiCad, and read back what
    net KiCad put each piece of copper on."""
    cli = shutil.which("kicad-cli")
    rep = board.with_suffix(".drc.json")
    run = subprocess.run([cli, "pcb", "drc", "--format", "json", "--severity-all",
                          "-o", str(rep), str(board)],
                         capture_output=True, text=True, timeout=180, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
    report = json.loads(rep.read_text())
    assert "violations" in report
    saved = board.with_name(board.stem + ".resaved.kicad_pcb")
    shutil.copy(board, saved)
    subprocess.run([cli, "pcb", "upgrade", "--force", str(saved)],
                   check=True, capture_output=True, timeout=180)
    parsed = pdn_parse._parse_pcb(saved)
    names = parsed["net_names"]
    at = lambda xy: (round(xy[0], 3), round(xy[1], 3))  # noqa: E731
    return {
        "vias": {at(v.at): names.get(v.net_id) for v in parsed["vias"]},
        "tracks": {(at(t.start), at(t.end)): names.get(t.net_id)
                   for t in parsed["tracks"]},
        "pads": {k: names.get(p.net_id) for k, p in parsed["pads"].items()},
        "zones": sorted(n for n in (
            pdn_parse._net_name_of(z, names)
            for z in sexpr.find_all(sexpr.load(saved), "zone")) if n),
    }


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
@PAIR
def test_kicad_loads_the_written_copper_on_the_intended_nets(pcb, tmp_path):
    """Every writer, each dialect: KiCad's DRC loads the result, and KiCad's own
    re-save names the net we meant. All new copper sits in free board area —
    KiCad re-nets a track that touches another net's pad, which would hide a
    wrong ``(net …)`` behind a coincidence."""
    text = pcb.read_text()

    # fixed wiring + post-route pour
    fw = tmp_path / "fw.kicad_pcb"
    out = fixed_wiring.stamp_fixed_wiring(
        text, [{"net": "BOXED", "layer": "F.Cu", "width_mm": 0.25,
                "points": [(1, 14.5), (3, 14.5)]}],
        [{"net": "Z", "at_mm": (20, 14.5)}])
    fw.write_text(fixed_wiring.stamp_zone_pours(out, [
        {"net": "Y", "layer": "F.Cu",
         "outline": [(12, 13), (15, 13), (15, 15.5), (12, 15.5)]}]))
    got = _kicad_roundtrip(fw)
    assert got["tracks"][((1.0, 14.5), (3.0, 14.5))] == "BOXED"
    assert got["vias"][(20.0, 14.5)] == "Z"
    assert got["zones"] == ["W", "Y"]

    # return-path stitch via
    rp = tmp_path / "rp.kicad_pcb"
    res = return_path.add_return_path_vias(_with_z_pours(pcb, tmp_path), rp, ["Y"],
                                           reference_net="Z", radius_mm=1.5)
    assert res["added"] == 1
    got = _kicad_roundtrip(rp)
    assert got["vias"][(5.5, 3.0)] == "Z"
    assert got["vias"][(4.0, 3.0)] == "Y"            # the signal via, untouched

    # RF via fence
    from kicad_mcp.authoring.rf_fence import generate_rf_fence
    fence = generate_rf_fence(pcb, f_max_hz=2.4e9, region=(13.0, 12.5, 15.0, 14.0),
                              reference_net="Z", dielectric_eps_r=4.4,
                              out_pcb=tmp_path / "fence.kicad_pcb", verify=False)
    got = _kicad_roundtrip(tmp_path / "fence.kicad_pcb")
    for v in fence["vias_added"]:
        assert got["vias"][(round(v["at"][0], 3), round(v["at"][1], 3))] == "Z"

    # waypoint test pad
    wp = tmp_path / "wp.kicad_pcb"
    new, added, _ = waypoint_steer.add_waypoint_testpads(
        text, [waypoint_steer.Waypoint("BOXED", 2.0, 14.5)])
    wp.write_text(new)
    assert _kicad_roundtrip(wp)["pads"][(added[0], "1")] == "BOXED"

    # DFT test point
    tp = tmp_path / "tp.kicad_pcb"
    ins = dft.insert_test_points(pcb, tp, nets=["BOXED"])
    ref = ins["proposals"][0]["ref"]
    assert _kicad_roundtrip(tp)["pads"][(ref, "1")] == "BOXED"


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_an_id_written_onto_a_table_less_board_does_not_mean_our_net(tmp_path):
    """Why the writers must follow the dialect. With no table, KiCad 10 reads a
    bare id against its OWN internal numbering: an id past the end loads on no
    net, and an in-range one lands on whatever net KiCad numbered that way
    (measured: ``(net 3)`` came back as ``Z`` here). Neither is reported. A
    tripwire too — if a future KiCad rejects this, re-derive the write side."""
    text = KICAD10.read_text()
    cut = text.rstrip().rfind(")")
    bad = tmp_path / "bad.kicad_pcb"
    bad.write_text(text[:cut] + fixed_wiring._via(
        20, 14.5, 0.6, 0.3, ("F.Cu", "B.Cu"), "57") + "\n" + text[cut:])
    assert _kicad_roundtrip(bad)["vias"].get((20.0, 14.5)) in (None, "")
