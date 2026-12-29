"""#910 — a sheet's embedded symbols are parsed once per distinct text, and every pool read
that way is the pool a whole parse gives."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.core.kicad_files import KiCadFileError
from silkrein.schematic.authoring.sch import sheet_head
from silkrein.schematic.authoring.sch.obstacle_pool_parser_build import build_pool_from_sch

from kicad_mcp.authoring.sch_gd.verification import golden

SHEETS = sorted(golden.GOLDEN_DIR.glob("*.canon.sch"))


@pytest.fixture(autouse=True)
def _no_heads():
    sheet_head._HEADS.clear()
    yield
    sheet_head._HEADS.clear()


def _pool(pool):
    return list(pool.iter_obstacles()), pool.junctions


def test_a_cold_and_a_warm_read_are_the_whole_parse_on_every_golden():
    assert len(SHEETS) > 50
    heads = 0
    for sch in SHEETS:
        tree = sexpr.load(sch)
        lib = sheet_head.lib_tables(sexpr.first(tree, "lib_symbols"))
        want = _pool(build_pool_from_sch(tree=copy.deepcopy(tree)))
        for _ in range(2):
            assert sheet_head.read(sch) == (tree, lib), sch.name
            assert _pool(build_pool_from_sch(sch)) == want, sch.name
        heads += any(sch.read_text().startswith(h) for h in sheet_head._HEADS)
    assert heads == len(SHEETS), "a sheet took the slow path"


def test_scoring_leaves_the_shared_nodes_and_tables_as_they_were():
    from silkrein.schematic.authoring.sch.boundary_score import score_schematic
    from silkrein.schematic.schematic_inspect import EYEBALL_SCORE_KWARGS
    sch = golden.GOLDEN_DIR / "bq25622_charger.canon.sch"
    sheet_head.read(sch)
    ((_, held),) = sheet_head._HEADS.items()
    before = copy.deepcopy(held)
    score_schematic(sch)
    score_schematic(sch, **EYEBALL_SCORE_KWARGS)
    assert held == before


def test_a_moved_label_reuses_the_head_and_another_symbol_does_not(tmp_path, monkeypatch):
    text = SHEETS[0].read_text()
    end = sheet_head._head_end(text)
    seen, real = [], sheet_head.lib_tables
    monkeypatch.setattr(sheet_head, "lib_tables", lambda b: seen.append(1) or real(b))
    label = '\n\t(label "X" (at 1 2 0) (effects (font (size 1.27 1.27))) (uuid "u"))'
    changed = text[:end].replace("(lib_symbols", '(lib_symbols (symbol "Q:Q")', 1) + text[end:]
    for n, (body, parses) in enumerate(((text, 1), (text[:end] + label + text[end:], 1),
                                        (changed, 2))):
        p = tmp_path / f"{n}.kicad_sch"
        p.write_text(body)
        assert sheet_head.read(p)[0] == sexpr.load(p)
        assert len(seen) == parses


@pytest.mark.parametrize("text", [
    '(kicad_sch (version 1) (wire (pts (xy 0 0) (xy 1 1))))',                 # no symbols
    '(kicad_sch (title "(lib_symbols") (lib_symbols) (label "A" (at 1 1 0)))',  # in a string
    '(kicad_sch (lib_symbols_x (a)) (lib_symbols (symbol "R")) (text "t"))',   # a longer tag
    '(kicad_sch (sheet (lib_symbols (symbol "in"))) (lib_symbols (symbol "R")))',  # nested
    '(kicad_sch (lib_symbols (symbol "A")) (lib_symbols (symbol "B")))',       # twice
    '(kicad_sch(lib_symbols(symbol "A"))(text "t"))',                          # no blanks
])
def test_an_unusual_sheet_reads_as_the_whole_parse(tmp_path, text):
    p = tmp_path / "s.kicad_sch"
    p.write_text(text)
    tree = sexpr.load(p)
    want = (tree, sheet_head.lib_tables(sexpr.first(tree, "lib_symbols")))
    assert sheet_head.read(p) == want
    assert sheet_head.read(p) == want


@pytest.mark.parametrize("cut", [0.3, 0.9])
def test_a_truncated_sheet_fails_as_it_did(tmp_path, cut):
    text = SHEETS[0].read_text()
    good, bad = tmp_path / "good.kicad_sch", tmp_path / "bad.kicad_sch"
    good.write_text(text)
    bad.write_text(text[:int(len(text) * cut)])
    sheet_head.read(good)
    with pytest.raises(KiCadFileError, match=r"bad\.kicad_sch"):
        sheet_head.read(bad)


def test_the_heads_are_bounded(tmp_path):
    p = Path(tmp_path / "s.kicad_sch")
    for i in range(3 * sheet_head.MAX_HEADS):
        p.write_text(f'(kicad_sch (uuid "{i}") (lib_symbols (symbol "R{i}")))')
        sheet_head.read(p)
    assert len(sheet_head._HEADS) == sheet_head.MAX_HEADS
