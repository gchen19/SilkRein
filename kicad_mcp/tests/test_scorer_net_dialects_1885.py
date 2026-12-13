"""SR-1885 — the route-free placement scorers must read BOTH net dialects.

Our emitter writes a top-level ``(net N "name")`` table and refers to it by id.
KiCad 10's own save writes **no table**: pads carry ``(net "name")`` only. The
scorers resolved pad nets through the table alone, so on a KiCad-saved board
every pad was netless, the scorers saw zero nets, and — every one of them being
lower-is-better — returned ``score 0, ok: true``: the unreadable board was the
best-scoring board in any comparison.

Three things are pinned here:

* **the same placement scores the same in either dialect** — on a committed
  pair (``tests/datasets/net_dialects_1885``: the ``boxed_pad`` toy as our
  emitter wrote it, and that same file after ``kicad-cli pcb upgrade --force``,
  which is the kicad-cli operation that re-saves a board in KiCad's own
  dialect), and on a live round trip so a future KiCad dialect change is seen;
* **nothing read ⇒ ``ok: False``**, never a score;
* the shared net-table reader itself (``pdn_parse._net_tables``).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis import pdn_parse
from kicad_mcp.analysis.pdn_parse import _parse_pcb
from kicad_mcp.authoring.pcb import routability_oracle as ro
from kicad_mcp.authoring.pcb import toys

DATA = Path(__file__).parent / "datasets" / "net_dialects_1885"
EMITTED = DATA / "boxed_pad.emitted.kicad_pcb"
KICAD10 = DATA / "boxed_pad.kicad10.kicad_pcb"

SCORERS = (
    ro.score_placement_crossings,
    ro.score_placement_rudy,
    ro.score_placement_escape_deficit,
    ro.score_placement_escape_occupancy,
)
_scorer_ids = lambda f: f.__name__  # noqa: E731
_VOLATILE = ("pcb", "secs", "elapsed_s")
_TABLE_RE = re.compile(r'^\s*\(net \d+ "', re.MULTILINE)


def _stable(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in _VOLATILE}


# --- the fixture is what it claims to be -------------------------------------

def test_fixture_pair_is_one_board_in_two_dialects():
    """Guards the guard: if both files carried a table this module would pass
    against the bug."""
    assert _TABLE_RE.search(EMITTED.read_text())
    k10 = KICAD10.read_text()
    assert not _TABLE_RE.search(k10)
    assert '(net "BOXED")' in k10


# --- 1. identical scores in either dialect -----------------------------------

@pytest.mark.parametrize("route_nets", [None, ["*", "!GND"]], ids=["all", "noGND"])
@pytest.mark.parametrize("fn", SCORERS, ids=_scorer_ids)
def test_same_placement_scores_identically_in_either_dialect(fn, route_nets):
    a = fn(EMITTED, route_nets=route_nets)
    b = fn(KICAD10, route_nets=route_nets)
    assert a["ok"] is True and b["ok"] is True, (a, b)
    assert _stable(a) == _stable(b)


def test_the_kicad_saved_board_is_actually_scored():
    """Identity alone would hold for two zeros. ``boxed_pad`` moves all four
    scorers off zero; these are the emitter-form numbers, which the fix must
    not change."""
    got = [fn(KICAD10)["score"] for fn in SCORERS]
    assert got == [1, 1.189033, 1.3, 0.47]
    assert [fn(EMITTED)["score"] for fn in SCORERS] == got


@pytest.mark.parametrize("toy", ["boxed_pad", "crossing_2l", "adjacent_pin_companions"])
def test_live_kicad_resave_scores_identically(toy, tmp_path):
    """Build with our emitter, let KiCad re-save it, score both.

    The committed pair cannot notice KiCad changing its dialect again; this can.
    """
    cli = shutil.which("kicad-cli")
    if cli is None:
        pytest.skip("kicad-cli not on PATH — the committed pair above still "
                    "guards the parse; only the live re-save is unchecked")
    built = Path(toys.build_toy(toy, tmp_path / toy).pcb)
    saved = built.with_name(built.stem + "_resaved.kicad_pcb")
    shutil.copy(built, saved)
    subprocess.run([cli, "pcb", "upgrade", "--force", str(saved)],
                   check=True, capture_output=True, timeout=120)
    assert _TABLE_RE.search(built.read_text())
    assert not _TABLE_RE.search(saved.read_text()), (
        "kicad-cli no longer writes the table-less dialect — re-derive the fixture")
    for fn in SCORERS:
        a, b = fn(built), fn(saved)
        assert a["ok"] and b["ok"], (fn.__name__, a, b)
        assert _stable(a) == _stable(b), fn.__name__


# --- 2. nothing read ⇒ not ok ------------------------------------------------

def _board(pads: str, table: str = "") -> str:
    return f"""(kicad_pcb (version 20241229) (generator test)
  {table}
  (footprint "test:SOIC6" (at 100 100)
    (property "Reference" "U1" (at 0 0))
    {pads})
  (footprint "test:R" (at 110 100)
    (property "Reference" "R1" (at 0 0))
    {pads}))
"""


def _pads(net) -> str:
    cells = [(-2, -1.5), (-2, 0), (-2, 1.5), (2, -1.5), (2, 0), (2, 1.5)]
    return "\n".join(
        f'(pad "{i + 1}" smd rect (at {x} {y}) (size 1 0.6) (layers "F.Cu"){net(i)})'
        for i, (x, y) in enumerate(cells))


UNREADABLE = {
    # ids that point at a table the board does not have
    "dangling_ids": _board(_pads(lambda i: f" (net {i + 1})")),
    # pads with no net child at all
    "netless_pads": _board(_pads(lambda i: "")),
    # a table, but every pad on the no-net sentinel
    "all_net_zero": _board(_pads(lambda i: ' (net 0 "")'), table='(net 0 "")'),
}


@pytest.mark.parametrize("fn", SCORERS, ids=_scorer_ids)
@pytest.mark.parametrize("case", sorted(UNREADABLE))
def test_pads_but_no_readable_net_is_not_ok(fn, case, tmp_path):
    """Lower is better for all four, so 0 here would be a perfect score."""
    p = tmp_path / f"{case}.kicad_pcb"
    p.write_text(UNREADABLE[case])
    d = fn(p)
    assert d["ok"] is False, d
    assert "score" not in d
    assert "12 pads" in d["reason"] and "named net" in d["reason"], d


@pytest.mark.parametrize("fn", SCORERS, ids=_scorer_ids)
def test_a_board_with_no_pads_is_not_ok(fn, tmp_path):
    p = tmp_path / "empty.kicad_pcb"
    p.write_text('(kicad_pcb (version 20241229) (generator test) (net 0 "") (net 1 "A"))')
    d = fn(p)
    assert d["ok"] is False and "score" not in d
    assert "no pads" in d["reason"]


@pytest.mark.parametrize("fn", SCORERS, ids=_scorer_ids)
def test_readable_board_with_every_net_excluded_stays_ok(fn, tmp_path):
    """The guard is about *reading*, not about demand: a board whose nets were
    read and then all excluded by the caller genuinely has nothing to route."""
    p = tmp_path / "one_net.kicad_pcb"
    p.write_text(_board(_pads(lambda i: ' (net "GND")')))
    d = fn(p, route_nets=["*", "!GND"])
    assert d["ok"] is True and d["score"] == 0, d


# --- 3. the shared net-table reader ------------------------------------------

def test_net_tables_keeps_a_written_table_exactly():
    doc = sexpr.loads('(kicad_pcb (net 0 "") (net 7 "GND") (net 3 "VIN")'
                      ' (footprint "x" (pad "1" smd rect (net 7 "GND")))'
                      ' (segment (net 3)))')
    names, ids = pdn_parse._net_tables(doc)
    assert names == {0: "", 7: "GND", 3: "VIN"}
    assert ids == {"": 0, "GND": 7, "VIN": 3}


def test_net_tables_interns_names_when_there_is_no_table():
    doc = sexpr.loads('(kicad_pcb'
                      ' (footprint "x" (pad "1" smd rect (net "GND"))'
                      '                (pad "2" smd rect (net "VIN"))'
                      '                (pad "3" smd rect (net "")))'
                      ' (segment (net "VIN")) (via (net "SW"))'
                      ' (zone (net "PLANE_ONLY")))')
    names, ids = pdn_parse._net_tables(doc)
    assert set(ids) == {"GND", "VIN", "SW", "PLANE_ONLY"}      # "" is no net
    assert sorted(names) == [1, 2, 3, 4]
    assert all(names[i] == n for n, i in ids.items())


def test_net_tables_interns_a_name_a_partial_table_lacks():
    doc = sexpr.loads('(kicad_pcb (net 0 "") (net 5 "GND")'
                      ' (segment (net 5)) (via (net "STAMPED")))')
    names, ids = pdn_parse._net_tables(doc)
    assert ids["GND"] == 5 and ids["STAMPED"] == 6
    assert names[6] == "STAMPED"


def test_parse_pcb_resolves_the_same_named_pads_in_either_dialect():
    def named(pcb):
        d = _parse_pcb(pcb)
        return {k: d["net_names"][p.net_id] for k, p in d["pads"].items()
                if p.net_id is not None and d["net_names"].get(p.net_id)}
    a, b = named(EMITTED), named(KICAD10)
    assert a and a == b


def test_parse_pcb_keeps_a_name_only_pour_no_pad_names(tmp_path):
    """The pre-SR-1885 pre-scan interned names from tracks, vias and pads only,
    so a table-less board's pour on a net nothing else used was dropped."""
    p = tmp_path / "pour.kicad_pcb"
    p.write_text('(kicad_pcb (version 20260206) (generator "pcbnew")'
                 ' (layers (0 "F.Cu" signal) (2 "B.Cu" signal))'
                 ' (zone (net "SHIELD") (layer "B.Cu")'
                 '  (polygon (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10)))))')
    d = _parse_pcb(p)
    assert [d["net_names"][z.net_id] for z in d["zones"]] == ["SHIELD"]
