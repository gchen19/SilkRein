"""The caption pass on one sheet (``sch/caption_place``): it moves the visible Reference and
Value texts of parts to a free place, and nothing else.

* on real sheets only caption places change, fewer (here: no) captions touch anything, and
  KiCad's netlist and ERC say the same as before;
* the same bytes come out of every run, under any string-hash seed, from the sheet the pass
  itself wrote, and from a sheet whose captions stood elsewhere;
* every pose of a symbol, hidden fields, rail glyphs, units, DNP parts, markup in the text,
  CRLF files and sheets with nothing to do are handled;
* whatever goes wrong, the file keeps its bytes and the report says why.
"""
from __future__ import annotations

import itertools
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.schematic.authoring.sch import caption_ink as ink
from silkrein.schematic.authoring.sch import caption_place as cp
from silkrein.schematic.authoring.sch import caption_sheet as cs
from silkrein.schematic.authoring.sch.caption_candidates import body_dist

_GOLDENS = Path(__file__).parent / "goldens" / "sch_gd_emit"
_KICAD = shutil.which("kicad-cli")
needs_kicad = pytest.mark.skipif(_KICAD is None, reason="kicad-cli not on PATH")

SHEETS = ["opamp_difference", "mosfet_gate_drive", "crystal_damping_r", "led_bank4", "lt8640s"]


def _copy(name: str, out: Path) -> Path:
    path = out / f"{name}.kicad_sch"
    shutil.copy(_GOLDENS / f"{name}.canon.sch", path)
    return path


def _changes(before: bytes, after: bytes) -> tuple[int, list[str]]:
    return cs.caption_changes(cs.parse(before.decode()), cs.parse(after.decode()))


def _export(kind: list[str], sch: Path, out: Path) -> Path:
    subprocess.run([_KICAD, "sch", *kind, "-o", str(out), str(sch)], check=False,
                   capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
    return out


def _netlist(sch: Path) -> list:
    """Every net of KiCad's own netlist, with its pins."""
    tree = _export(["export", "netlist"], sch, sch.with_suffix(".net")).read_text()
    node = _any_tree(tree)
    return sorted((cs.unquote(n.one("name")[1]),
                   sorted((cs.unquote(p.one("ref")[1]), cs.unquote(p.one("pin")[1]))
                          for p in n.all("node"))) for n in node.one("nets").all("net"))


def _any_tree(text: str) -> cs.Node:
    """:func:`caption_sheet.parse` takes sheets only; give it a netlist in one."""
    return cs.parse(f"(kicad_sch {text})").one("export")


def _erc(sch: Path) -> list:
    rep = json.loads(_export(["erc", "--format", "json", "--severity-all"], sch,
                             sch.with_suffix(".erc.json")).read_text())
    return sorted((v["type"], v["severity"], sorted(i["description"] for i in v["items"]))
                  for s in rep["sheets"] for v in s["violations"])


# -- on real sheets ----------------------------------------------------------------

@needs_kicad
@pytest.mark.parametrize("name", SHEETS)
def test_only_captions_move_and_none_touches_anything(tmp_path, name):
    sch = _copy(name, tmp_path)
    before, nets, erc = sch.read_bytes(), _netlist(sch), _erc(sch)
    rep = cp.place_captions([sch])
    assert rep["applied"] is True, rep
    after = sch.read_bytes()
    moved, other = _changes(before, after)
    assert other == []
    assert moved == rep["moved"] > 0
    assert rep["overlaps_before"] > 0 == rep["overlaps_after"]
    assert rep["unplaced"] == []
    assert _netlist(sch) == nets and nets
    assert _erc(sch) == erc
    # a second pass finds the sheet as it would draw it
    again = cp.place_captions([sch])
    assert again["applied"] is True and again["moved"] == 0
    assert sch.read_bytes() == after


_CHILD = """
import sys
import kicad_mcp
from silkrein.schematic.authoring.sch.caption_place import place_captions
rep = place_captions(sys.argv[1:])
assert rep["applied"], rep
"""


@needs_kicad
def test_the_bytes_do_not_depend_on_the_hash_seed(tmp_path):
    got = []
    for seed in ("0", "4242"):
        out = tmp_path / seed
        out.mkdir()
        sheets = [_copy(n, out) for n in ("mosfet_gate_drive", "led_bank4")]
        subprocess.run([sys.executable, "-c", _CHILD, *map(str, sheets)], check=True, timeout=300,
                       env={**os.environ, "PYTHONHASHSEED": seed}, stdin=subprocess.DEVNULL)
        got.append([s.read_bytes() for s in sheets])
    assert got[0] == got[1]


# -- a sheet made for the purpose ---------------------------------------------------

_LIB = """
  (symbol "Device:R" (pin_numbers (hide yes)) (pin_names (offset 0))
    (exclude_from_sim no) (in_bom yes) (on_board yes)
    (property "Reference" "R" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
    (property "Value" "R" (at 0 0 90) (effects (font (size 1.27 1.27))))
    (symbol "R_0_1" (rectangle (start -1.016 -2.54) (end 1.016 2.54)
      (stroke (width 0.254) (type default)) (fill (type none))))
    (symbol "R_1_1"
      (pin passive line (at 0 3.81 270) (length 1.27)
        (name "~" (effects (font (size 1.27 1.27))))
        (number "1" (effects (font (size 1.27 1.27)))))
      (pin passive line (at 0 -3.81 90) (length 1.27)
        (name "~" (effects (font (size 1.27 1.27))))
        (number "2" (effects (font (size 1.27 1.27)))))))
  (symbol "power:GND" (power) (pin_numbers (hide yes)) (pin_names (offset 0) (hide yes))
    (exclude_from_sim no) (in_bom yes) (on_board yes)
    (property "Reference" "#PWR" (at 0 -6.35 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Value" "GND" (at 0 -3.81 0) (effects (font (size 1.27 1.27))))
    (symbol "GND_0_1" (polyline
      (pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54) (xy -1.27 -1.27) (xy 0 -1.27))
      (stroke (width 0) (type default)) (fill (type none))))
    (symbol "GND_1_1" (pin power_in line (at 0 0 270) (length 0)
      (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))))
"""


def _uuid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def _symbol(n: int, ref: str, value: str, x: float, y: float, *, rot: int = 0, mirror: str = "",
            lib: str = "Device:R", extra: str = "(dnp no)", hide_value: bool = False) -> str:
    mir = f"(mirror {mirror})" if mirror else ""
    hide = " (hide yes)" if hide_value else ""
    pins = f'(pin "1" (uuid "{_uuid(5000 + n)}"))'
    return f"""
  (symbol (lib_id "{lib}") (at {x} {y} {rot}) {mir} (unit 1)
    (exclude_from_sim no) (in_bom yes) (on_board yes) {extra}
    (uuid "{_uuid(n)}")
    (property "Reference" "{ref}" (at {x} {y} 0)
      (effects (font (size 1.27 1.27)) (justify right bottom)))
    (property "Value" "{value}" (at {x} {y} 0) (effects (font (size 1.27 1.27)){hide}))
    (property "Footprint" "" (at {x} {y} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    {pins}
    (instances (project "" (path "/{_uuid(1)}" (reference "{ref}") (unit 1)))))"""


def _sheet(body: str, lib: str = _LIB) -> str:
    return (f'(kicad_sch (version 20250114) (generator "test") (uuid "{_uuid(1)}") (paper "A4")\n'
            f" (lib_symbols {lib})\n{body}\n (sheet_instances (path \"/\" (page \"1\"))))\n")


_POSES = list(itertools.product((0, 90, 180, 270), ("", "x", "y")))


@needs_kicad
@pytest.mark.parametrize("just", ["left", "right", "center", "upright"])
def test_a_caption_is_drawn_where_it_is_put_in_every_pose(just):
    """What ``rewrite`` stores depends on the symbol's turn and mirror. Hold the drawn ink
    against the predicted box for all twelve poses."""
    text = _sheet("".join(
        _symbol(10 + i, f"R{i + 1}", f"4k{i}", 40 + 40 * (i % 4), 40 + 40 * (i // 4),
                rot=rot, mirror=mirror) for i, (rot, mirror) in enumerate(_POSES)))
    parts, left = cs.read_parts(cs.parse(text))
    assert len(parts) == 12 and left == []
    assert {p.kind for p in parts} == {"standing", "lying"}
    _before, bare, parts = cp._measure(_KICAD, text, parts, [], cp._Clock(60))
    puts = [[(p.at[0] + 8, p.at[1] - 3, just), (p.at[0] + 14, p.at[1] + 3, just)] for p in parts]
    got = ink.landed(ink.plot(_KICAD, cs.rewrite(text, parts, puts)), bare)
    want = [(x + c.ink[just][0], y + c.ink[just][1], x + c.ink[just][2], y + c.ink[just][3])
            for p, row in zip(parts, puts, strict=True)
            for c, (x, y, _j) in zip(p.caps, row, strict=True)]
    assert len(got) == len(want) == 24
    for w in want:
        assert any(max(abs(a - b) for a, b in zip(w, g, strict=True)) < 0.03 for _t, g in got), w


@needs_kicad
def test_odd_parts_and_texts(tmp_path):
    """Hidden value, DNP cross, markup, non-ASCII, a rail glyph, a pose nobody can turn."""
    body = "".join([
        _symbol(10, "R1", "~{RESET}", 40, 40),
        _symbol(11, "R2", "V_{CC}^{2}", 60, 40, extra="(dnp yes)"),
        _symbol(12, "R3", "secret", 80, 40, hide_value=True),
        _symbol(13, "R4", "10kΩ ±1%", 100, 40, rot=90),
        _symbol(14, "#PWR01", "GND", 40, 60, lib="power:GND"),
        _symbol(15, "R5", 'quote \\" and (paren)', 130, 40, mirror="y"),
        _symbol(16, "R6", "nolib", 150, 40, lib="Other:Gone"),
    ])
    sch = tmp_path / "odd.kicad_sch"
    raw = _sheet(body).replace("\n", "\r\n").encode("utf-8")
    sch.write_bytes(raw)
    rep = cp.place_captions([sch])
    assert rep["applied"], rep
    assert rep["left_alone"] == ["R6"] and rep["overlaps_after"] <= rep["overlaps_before"]
    after = sch.read_bytes()
    moved, other = _changes(raw, after)
    assert other == [] and moved == rep["moved"] == rep["captions"] == 9
    assert after.count(b"\r\n") == raw.count(b"\r\n") and after.count(b"\n") == raw.count(b"\n")
    assert "10kΩ ±1%".encode() in after
    glyph = _symbol(14, "#PWR01", "GND", 40, 60, lib="power:GND")
    hidden = '"Value" "secret" (at 80 40 0)'
    assert glyph.replace("\n", "\r\n").encode() in after and hidden.encode() in after


_DUAL = """
  (symbol "Test:DUAL" (exclude_from_sim no) (in_bom yes) (on_board yes)
    (property "Reference" "U" (at 0 0 0) (effects (font (size 1.27 1.27))))
    (property "Value" "DUAL" (at 0 0 0) (effects (font (size 1.27 1.27))))
""" + "".join(f"""    (symbol "DUAL_{unit}_1" (rectangle (start -5.08 {h}) (end 5.08 -{h})
      (stroke (width 0.254) (type default)) (fill (type none)))
      (pin passive line (at -7.62 0 0) (length 2.54)
        (name "A" (effects (font (size 1.27 1.27))))
        (number "{unit}" (effects (font (size 1.27 1.27))))))
""" for unit, h in ((1, 2.54), (2, 7.62))) + "  )"


@needs_kicad
def test_each_unit_of_a_part_is_placed_by_its_own_body(tmp_path):
    units = [_symbol(10 + u, "U1", "DUAL", 40 + 40 * u, 60, lib="Test:DUAL")
             .replace("(unit 1)", f"(unit {u})") for u in (1, 2)]
    sch = tmp_path / "units.kicad_sch"
    sch.write_text(_sheet("".join(units), _LIB + _DUAL))
    parts, _left = cs.read_parts(cs.parse(sch.read_text()))
    assert [p.box[3] - p.box[1] for p in parts] == [pytest.approx(5.08), pytest.approx(15.24)]
    rep = cp.place_captions([sch])
    assert rep["applied"] and rep["captions"] == 4 and rep["overlaps_after"] == 0, rep
    parts, _left = cs.read_parts(cs.parse(sch.read_text()))
    tops = [p.box[1] - float(p.caps[1].prop.one("at")[2]) for p in parts]
    assert tops[0] == pytest.approx(tops[1]) and 0 < tops[0] < 3   # just above their own box


# -- whose caption is it, and where the paper ends --------------------------------------

def _drawn(sch: Path) -> list[tuple[cs.Part, list[tuple]]]:
    """Every part with the ink boxes of its captions as KiCad draws them, reference first."""
    text = sch.read_text()
    parts, _left = cs.read_parts(cs.parse(text))
    before, bare, parts = cp._measure(_KICAD, text, parts, [], cp._Clock(60))
    got = ink.landed(before, bare)
    out = []
    for p in parts:
        ats = [tuple(map(float, c.prop.one("at")[1:3])) for c in p.caps]
        out.append((p, [min((b for t, b in got if t == c.text),
                            key=lambda b, q=at: ink.box_dist(b, (*q, *q)))
                        for c, at in zip(p.caps, ats, strict=True)]))
    return out


@needs_kicad
@pytest.mark.parametrize("name, refs, value", [
    ("lt8640", ("C1", "C4", "C7"), "GRM188R61E106KA73D 10uF 25V X5R 0603"),
    ("tps65263", ("C1", "C4", "C7", "C10", "C13", "C16"), "GRM188R61E106KA73D 10uF 25V"),
])
def test_a_long_value_does_not_carry_the_reference_to_another_part(tmp_path, name, refs, value):
    """A long value finds no room beside its part. The two captions then part company; the
    reference never ends up beside another part's body."""
    sch = _copy(name, tmp_path)
    text = sch.read_text()
    edits = [(*c.prop.span, c.prop[2]) for p in cs.read_parts(cs.parse(text))[0]
             if p.ref in refs for c in p.caps[1:]]
    assert len(edits) == len(refs)
    for a, b, old in sorted(edits, reverse=True):
        text = text[:a] + text[a:b].replace(old, f'"{value}"', 1) + text[b:]
    sch.write_text(text)
    rep = cp.place_captions([sch])
    assert rep["applied"] and rep["overlaps_after"] < rep["overlaps_before"], rep
    drawn = _drawn(sch)
    for p, boxes in drawn:
        own = body_dist(p, boxes[0])
        other = min(body_dist(q, boxes[0]) for q, _b in drawn if q.ref != p.ref)
        assert own <= 3.5 or own <= min(other, 8.0), (p.ref, own, other)
    if rep["overlaps_after"]:
        assert rep["unplaced"]                                    # and never silently


@needs_kicad
def test_captions_nearer_to_another_part_are_reported(tmp_path):
    """R2 lies between two neighbours whose long values leave its own no room beside it."""
    sch = tmp_path / "s.kicad_sch"
    sch.write_text(_sheet(_symbol(10, "R1", "4k7 1% 0402", 106.35, 100)
                          + _symbol(11, "R2", "4k7 1% 0402", 112.7, 100, rot=90)
                          + _symbol(12, "R3", "10k", 119.05, 100)
                          + _symbol(13, "R4", "10k", 119.05, 108.89, rot=90)))
    rep = cp.place_captions([sch])
    assert rep["overlaps_after"] == 0
    assert rep["unplaced"] == [{"ref": "R2", "touches": 0, "nearer_to": "R1"}]


@needs_kicad
def test_captions_stay_off_the_border_and_the_title_block(tmp_path):
    """Lying parts want the reference above and the value below; here the border and the
    title block are in the way."""
    sch = tmp_path / "s.kicad_sch"
    sch.write_text(_sheet(_symbol(10, "R1", "10k", 60, 14, rot=90)
                          + _symbol(11, "R2", "10k", 230, 163.5, rot=90)
                          + _symbol(12, "R3", "a value of some length", 283, 100)
                          + _symbol(13, "R4", "10k", 120, 11.5, rot=90)))
    rep = cp.place_captions([sch])                          # R4 lies across the border itself
    assert rep["applied"] and rep["unplaced"] == [] and rep["overlaps_after"] == 0, rep
    for p, boxes in _drawn(sch):
        for x0, y0, x1, y1 in boxes:
            assert x0 > 12 and y0 > 12 and x1 < 285 and y1 < 198, p.ref
            assert not (x1 > 177 and y1 > 166), p.ref


@needs_kicad
def test_the_border_and_title_block_are_where_kicad_draws_them(tmp_path):
    for paper in ('"A4"', '"A3" portrait', '"User" 150 100'):
        sch = tmp_path / "s.kicad_sch"
        sch.write_text(_sheet("").replace('"A4"', paper))
        _export(["export", "svg"], sch, tmp_path)
        real = ink.read_svg(sch.with_suffix(".svg").read_text())
        ours = ink.plot(_KICAD, sch.read_text())
        want = [ours.page, dict(ours.texts)["title block"]]
        drawn = [box for box, _line in real.rings]
        for box in want:
            assert any(max(abs(a - b) for a, b in zip(box, d, strict=True)) < 0.02
                       for d in drawn), (paper, box, drawn)


# -- nothing to do, and everything that can go wrong ----------------------------------

def _assert_kept(sch: Path, raw: bytes, rep: dict, why: str) -> None:
    assert rep["applied"] is False and rep["moved"] == 0
    assert why in rep["reason"], rep
    assert sch.read_bytes() == raw
    assert [p.name for p in sch.parent.iterdir()] == [sch.name]        # no temporary file left


@pytest.fixture
def sheet(tmp_path):
    sch = tmp_path / "s.kicad_sch"
    sch.write_text(_sheet(_symbol(10, "R1", "10k", 40, 40)))
    return sch, sch.read_bytes()


@pytest.mark.parametrize("text, why", [
    (_sheet(""), "no part captions"),
    (_sheet(_symbol(9, "#PWR01", "GND", 40, 40, lib="power:GND")), "no part captions"),
    ("(kicad_sch (version 20250114)", "not a complete schematic sheet"),
    ("(kicad_pcb)", "not a complete schematic sheet"),
    ("", "not a complete schematic sheet"),
])
def test_a_sheet_with_nothing_to_place(tmp_path, monkeypatch, text, why):
    monkeypatch.setattr("silkrein.core.cli.find_kicad_cli", lambda: "/nonexistent/kicad-cli")
    sch = tmp_path / "s.kicad_sch"
    sch.write_text(text)
    _assert_kept(sch, text.encode(), cp.place_captions([sch]), why)


def test_no_kicad_cli(sheet, monkeypatch):
    def missing():
        raise FileNotFoundError
    monkeypatch.setattr("silkrein.core.cli.find_kicad_cli", missing)
    _assert_kept(*sheet, cp.place_captions([sheet[0]]), "kicad-cli was not found")


@pytest.mark.parametrize("script", ["exit 3", "exit 0"])
def test_a_plot_that_fails(sheet, tmp_path_factory, monkeypatch, script):
    cli = tmp_path_factory.mktemp("bin") / "kicad-cli"
    cli.write_text(f"#!/bin/sh\n{script}\n")
    cli.chmod(0o755)
    monkeypatch.setattr("silkrein.core.cli.find_kicad_cli", lambda: str(cli))
    _assert_kept(*sheet, cp.place_captions([sheet[0]]), "could not plot")


def test_a_plot_that_hangs(sheet, tmp_path_factory, monkeypatch):
    cli = tmp_path_factory.mktemp("bin") / "kicad-cli"
    cli.write_text("#!/bin/sh\nexec sleep 30\n")
    cli.chmod(0o755)
    monkeypatch.setattr("silkrein.core.cli.find_kicad_cli", lambda: str(cli))
    _assert_kept(*sheet, cp.place_captions([sheet[0]], time_left=lambda: 2.5), "TimeoutExpired")


def test_no_time_left(sheet):
    rep = cp.place_captions([sheet[0]], time_left=lambda: 0.5)
    if _KICAD:
        _assert_kept(*sheet, rep, "no time left")


def _raise(*_a, **_k):
    raise RuntimeError("boom")


@needs_kicad
def test_any_exception_or_unproven_result_keeps_the_sheet(sheet, monkeypatch):
    sch, raw = sheet
    with monkeypatch.context() as m:
        m.setattr(cp, "choose", _raise)
        _assert_kept(sch, raw, cp.place_captions([sch]), "RuntimeError: boom")
    with monkeypatch.context() as m:                      # another byte changed than a caption's
        m.setattr(cp, "rewrite", lambda *a: cs.rewrite(*a).replace('"A4"', '"A3"'))
        _assert_kept(sch, raw, cp.place_captions([sch]), "something else would change")
    with monkeypatch.context() as m:                      # a caption that lands elsewhere
        m.setattr(cp, "landed", lambda *_a: [("R1", (0.0, 0.0, 1.0, 1.0))])
        _assert_kept(sch, raw, cp.place_captions([sch]), "somewhere else")
    with monkeypatch.context() as m:                      # worse than before
        found = iter([[], [("R1", "line")]])
        m.setattr(cp, "overlaps", lambda *_a: next(found))
        _assert_kept(sch, raw, cp.place_captions([sch]), "would touch 1 things instead of 0")
    with monkeypatch.context() as m:                      # the write itself fails
        m.setattr(cp.os, "replace", _raise)
        _assert_kept(sch, raw, cp.place_captions([sch]), "RuntimeError: boom")


def test_a_missing_file_is_reported(tmp_path):
    rep = cp.place_captions([tmp_path / "gone.kicad_sch"])
    assert rep["applied"] is False and rep["reason"]


@needs_kicad
def test_the_write_keeps_the_mode_and_several_sheets_are_summed(tmp_path):
    a, b, root = (tmp_path / f"{n}.kicad_sch" for n in ("a", "b", "root"))
    for sch, ref in ((a, "R1"), (b, "R2")):
        sch.write_text(_sheet(_symbol(10, ref, "10k", 40, 40)))
    root.write_text(_sheet(""))
    a.chmod(0o640)
    rep = cp.place_captions([root, a, b])
    assert stat.S_IMODE(a.stat().st_mode) == 0o640
    assert rep["applied"] and rep["moved"] == rep["captions"] == 4
    assert rep["overlaps_before"] > 0 == rep["overlaps_after"]
    assert [r["applied"] for r in rep["sheets"].values()] == [False, True, True]
    assert list(rep["sheets"]) == ["root.kicad_sch", "a.kicad_sch", "b.kicad_sch"]


# -- the tree comparison is the gate --------------------------------------------------

@pytest.mark.parametrize("old, new, moved, other", [
    ('"R1" (at 40 40 0)', '"R1" (at 41 40 90)', 1, 0),
    ("(justify right bottom)", "(justify left)", 1, 0),
    (" (justify right bottom)", "", 1, 0),
    ('"10k" (at 40 40 0)', '"10k" (at 40 41 0)', 1, 0),
    ('"" (at 40 40 0)', '"" (at 41 40 0)', 0, 1),                     # the Footprint field
    ('"10k" (at', '"11k" (at', 0, 1),
    ("(at 40 40 0) ", "(at 41 40 0) ", 0, 1),                         # the symbol itself
    ("(size 1.27 1.27)) (justify", "(size 1.5 1.27)) (justify", 0, 1),
])
def test_what_counts_as_moving_a_caption(old, new, moved, other):
    text = _sheet(_symbol(10, "R1", "10k", 40, 40))
    assert old in text
    got = cs.caption_changes(cs.parse(text), cs.parse(text.replace(old, new, 1)))
    assert (got[0], len(got[1])) == (moved, other)


def test_a_glyph_or_hidden_field_that_moved_is_not_a_caption():
    for sym in (_symbol(9, "#PWR01", "GND", 40, 40, lib="power:GND"),
                _symbol(9, "R1", "GND", 40, 40, hide_value=True)):
        text = _sheet(sym)
        moved, other = cs.caption_changes(
            cs.parse(text), cs.parse(text.replace('"GND" (at 40 40 0)', '"GND" (at 40 45 0)')))
        assert moved == 0 and len(other) == 1


# -- geometry ------------------------------------------------------------------------

def test_stroke_to_box_distance():
    box = (0.0, 0.0, 2.0, 1.0)
    assert ink.seg_dist(box, (3, -5, 3, 5)) == pytest.approx(1.0)
    assert ink.seg_dist(box, (-1, 0.5, 3, 0.5)) == 0
    assert ink.seg_dist(box, (-1, -1, 3, 2)) == 0                      # slanted, through the box
    assert ink.seg_dist(box, (2, 3, 4, 1)) == pytest.approx(2 ** 0.5)  # past a corner
    segs = [(*c[:2], *c[2:], 0.1) for c in ((3, -5, 3, 5), (40, 0, 41, 1), (2, 3, 4, 1))]
    index = ink.SegIndex(segs)
    assert index.distance(box, 5.0) == pytest.approx(0.9)
    assert index.distance(box, 5.0, {0}) == pytest.approx(2 ** 0.5 - 0.1)
    assert index.distance(box, 0.5) == 0.5
    assert (index.count(box, 1.0), index.count(box, 1.5)) == (1, 2)
    assert ink.nearest(box, [s[:4] for s in segs]) == pytest.approx(1.0)
    assert ink.in_ring((1, 0.5), [(0, 0), (2, 0), (2, 1), (0, 1), (0, 0)])
    assert not ink.in_ring((3, 0.5), [(0, 0), (2, 0), (2, 1), (0, 1), (0, 0)])
