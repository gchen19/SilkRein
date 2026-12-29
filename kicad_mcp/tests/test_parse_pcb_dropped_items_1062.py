"""#1062 — a footprint keeps its pads whichever way its reference is written, and a net
number the board declares nowhere is never one of the ids the parser makes up.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from silkrein.analysis.analysis.pdn import detect_stale_fills
from silkrein.core import file_queries, net_copper, sexpr
from silkrein.core.analysis.net_route_path import net_route_path
from silkrein.core.analysis.pdn_parse import _net_tables, _parse_pcb
from silkrein.core.cli import KiCadCli
from silkrein.layout.authoring.pcb.quench_board import footprint_blocks, write_poses

REPO = Path(__file__).resolve().parents[2]
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

HEAD = ('(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) '
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (35 "F.Fab" user))\n')
#: How a footprint says its reference: since KiCad 8, before, and before with no quotes.
REFERENCE = {
    "property": '(property "Reference" "{}" (at 0 0) (layer "F.Fab"))',
    "fp_text": '(fp_text reference "{}" (at 0 0) (layer "F.Fab"))',
    "bare fp_text": "(fp_text reference {} (at 0 0) (layer F.Fab))",
}


def _part(ref: str, x: float, *nets: str, how: str = "property", y: float = 10) -> str:
    pads = " ".join(f'(pad "{i}" smd rect (at {3 * i} 0) (size 1 1) (layers "F.Cu") {net})'
                    for i, net in enumerate(nets, 1))
    said = REFERENCE[how].format(ref)
    return f'(footprint "t:P" (layer "F.Cu") (at {x} {y}) {said} {pads})\n'


def _via(x: float, y: float, net: str) -> str:
    return f'(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") {net})\n'


def _track(x0: float, x1: float, net: str, y: float = 10) -> str:
    return (f'(segment (start {x0} {y}) (end {x1} {y}) (width 0.2) (layer "F.Cu") {net})\n')


def _write(path: Path, *items: str) -> Path:
    path.write_text(HEAD + "".join(items) + ")\n")
    return path


# --- a reference in an fp_text ------------------------------------------------------------

TABLE = '(net 0 "") (net 1 "SIG") (net 2 "GND")\n'


def _legacy(tmp_path: Path, how: str) -> Path:
    """SIG from R1.1 to R2.1 with its track 4 mm short of R2."""
    return _write(tmp_path / "b.kicad_pcb", TABLE,
                  _part("R1", 0, '(net 1 "SIG")', '(net 2 "GND")', how=how),
                  _part("R2", 20, '(net 1 "SIG")', '(net 2 "GND")', how=how),
                  _track(3, 19, "(net 1)"))


@pytest.mark.parametrize("how", REFERENCE)
def test_a_footprint_keeps_its_pads(tmp_path, how):
    pcb = _parse_pcb(_legacy(tmp_path, how))
    assert {k: (p.net_id, p.world_at) for k, p in pcb["pads"].items()} == {
        ("R1", "1"): (1, (3, 10)), ("R1", "2"): (2, (6, 10)),
        ("R2", "1"): (1, (23, 10)), ("R2", "2"): (2, (26, 10))}


@pytest.mark.parametrize("how", REFERENCE)
def test_an_open_net_has_no_length(tmp_path, how):
    """With no pads the net read as a coupon, 16 mm from track end to track end."""
    assert isinstance(net_route_path(_parse_pcb(_legacy(tmp_path, how)), 1), str)


@needs_kicad
@pytest.mark.parametrize("how", REFERENCE)
def test_kicad_reads_the_same_pads(tmp_path, how):
    pcb = _legacy(tmp_path, how)
    ours = {k: p.world_at for k, p in _parse_pcb(pcb)["pads"].items()}
    assert KiCadCli().resave_board(pcb).ok
    assert '(property "Reference"' in pcb.read_text()
    assert ours == {k: p.world_at for k, p in _parse_pcb(pcb)["pads"].items()} != {}


def test_the_logo_board_has_its_pads():
    pcb = _parse_pcb(REPO / "logo/v6/silkrein-v6.kicad_pcb")
    on = [ref for (ref, _n), p in pcb["pads"].items() if pcb["net_names"][p.net_id] == "SASH1"]
    assert sorted(on) == ["U1", "U2"]


@pytest.mark.parametrize("how", REFERENCE)
def test_a_part_that_can_be_read_can_be_moved(tmp_path, how):
    """The placement repair takes its parts from the parser, and writes them back by text."""
    text = _legacy(tmp_path, how).read_text()
    assert [ref for ref, *_ in footprint_blocks(text)] == ["R1", "R2"]
    out = write_poses(text, {"R2": (30.0, 12.0, 0.0)})
    assert _parse_pcb(_write_text(tmp_path, out))["pads"]["R2", "1"].world_at == (33, 12)


def _write_text(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "moved.kicad_pcb"
    path.write_text(text)
    return path


# --- a net number the board declares nowhere ----------------------------------------------

A, B, GND = '(net "A")', '(net "B")', '(net "GND")'
#: Three nets by name only, so the parser makes up an id for each.
NAMED = _part("R1", 0, A, B) + _part("R2", 20, GND, B)


def _names(pcb: dict, items: str) -> list[str | None]:
    return [pcb["net_names"].get(i.net_id) for i in pcb[items]]


@pytest.mark.parametrize("table", ["", '(net 0 "") (net 5 "A")\n'], ids=["no table", "part"])
@pytest.mark.parametrize("number", [1, 2, 3, 6, 7, 17])
def test_a_bare_number_is_not_a_name(tmp_path, table, number):
    bare = f"(net {number})"
    pcb = _parse_pcb(_write(tmp_path / "b.kicad_pcb", table, NAMED,
                            _via(40, 40, bare), _track(40, 45, bare, y=50)))
    assert _names(pcb, "vias") == _names(pcb, "tracks") == [None]
    assert pcb["vias"][0].net_id == pcb["tracks"][0].net_id == number
    assert sorted(n for n in pcb["net_names"].values() if n) == ["A", "B", "GND"]


def test_the_ids_of_a_board_with_no_bare_number_stay():
    doc = sexpr.loads(HEAD + NAMED + _via(40, 40, GND) + ")")
    assert _net_tables(doc) == ({1: "GND", 2: "A", 3: "B"}, {"GND": 1, "A": 2, "B": 3})


def test_a_number_of_the_table_is_still_its_name(tmp_path):
    pcb = _parse_pcb(_write(tmp_path / "b.kicad_pcb", TABLE, _via(40, 40, "(net 2)"),
                            _via(50, 40, '(net "NEW")')))
    assert _names(pcb, "vias") == ["GND", "NEW"]


@needs_kicad
def test_what_kicad_makes_of_a_bare_number(tmp_path):
    """The so-many-eth name met so far, and no net beyond them. The ids made up here go by
    the kind of item first, so they are not that count."""
    pcb = _write(tmp_path / "b.kicad_pcb", _part("R1", 0, A, B),
                 _via(40, 40, "(net 1)"), _via(50, 40, "(net 3)"), _via(60, 40, GND))
    assert [n for n in _names(_parse_pcb(pcb), "vias") if n] == ["GND"]
    assert KiCadCli().resave_board(pcb).ok
    after = _parse_pcb(pcb)
    names = {v.at[0]: after["net_names"].get(v.net_id) for v in after["vias"]}
    assert names == {40: "A", 60: "GND"}                # 50 is on no net, and not listed


def test_a_via_of_no_known_net_in_a_fill_is_a_sign_to_both_readers():
    """The committed board an old fence tool wrote: five vias in a made-up id of its own."""
    (pcb,) = (REPO / "evals/examples/rf_layout_rules").glob("*/workdir/*.fenced.kicad_pcb")
    assert len(re.findall(r"\(net 17\)", pcb.read_text())) == 5
    said = net_copper.copper_pieces(file_queries._BoardFile(pcb), "GND")["not_decided"]
    assert "a via on net <id 17> lies in it" in said
    rows = detect_stale_fills(_parse_pcb(pcb), max_report=100)
    assert {(r["kind"], r["net_id"]) for r in rows} == {("via", 17)}
    assert len({tuple(r["at"]) for r in rows}) == 5
