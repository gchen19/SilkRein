"""SR-2608 — a catalog-emitted footprint draws its body, pin-1 mark and
``${REFERENCE}`` on its side's Fab layer, the way KiCad's library footprints do.

Before: the emitter wrote pads, a courtyard, Reference on silk and Value on
Fab, so the assembly drawing (SR-2589) had to add every reference on a scratch
copy (``refs_added``) and could draw no body. Library pass-throughs were
already verbatim; ingested ``.kicad_mod`` footprints (the 11d adapter) kept
only the bbox of their Fab art and dropped the art itself.

What must NOT move: copper, courtyard, silkscreen — the board with its Fab
children removed is exactly the board the emitter writes without them.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp import fab_drawings as fd
from kicad_mcp import sexpr
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.library_footprint import _dump_node
from kicad_mcp.authoring.pcb import fab_layer, sexpr_emit
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.footprint_catalog import STATIC_FOOTPRINT_FAMILIES
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_RWL_MOD = (Path(__file__).parent / "datasets" / "phase17_tps61235" / "footprints.pretty"
            / "RWL0009A.kicad_mod")
_RWL = "t2608:rwl"
# SR-2715: SOT-223 was the "unknown body" this file checked the dashed estimate
# on; it now has its real land and body. A pads-only entry with no body and no
# drawn courtyard keeps that branch covered.
_PADS_ONLY = "t2608:pads_only"
_PADS_ONLY_ENTRY = {
    "pads": [("1", (-1.2, 0.0), (0.8, 1.6)), ("2", (0.0, 0.0), (0.8, 1.6)),
             ("3", (1.2, 0.0), (0.8, 1.6))],
    "attr": "smd",
    "namespace": "kicad_mcp:T2608_PADS_ONLY",
}
def _dump(node) -> str:
    return _dump_node(node, 0)


_GFX = ("fp_line", "fp_rect", "fp_poly", "fp_arc", "fp_circle")


@pytest.fixture(scope="module", autouse=True)
def _ingested():
    with seeded_footprints(_RWL, _PADS_ONLY):
        pcb_writer.FOOTPRINT_CATALOG[_RWL] = footprint_to_catalog_entry(
            parse_kicad_mod(_RWL_MOD))[0]
        pcb_writer.FOOTPRINT_CATALOG[_PADS_ONLY] = dict(_PADS_ONLY_ENTRY)
        yield


_PARTS = [  # (ref, footprint, x, y, rot, layer)
    ("R1", "0603", 10, 10, 0, "F.Cu"),
    ("D1", "0603", 16, 10, 0, "F.Cu"),
    ("U1", "SOIC-8", 10, 20, 0, "F.Cu"),
    ("U2", "QFN-16", 22, 20, 90, "F.Cu"),
    ("Q1", "SOT-223", 32, 20, 0, "F.Cu"),
    ("C1", "0805", 22, 10, 90, "B.Cu"),
    ("U3", _RWL, 32, 10, 0, "F.Cu"),
    ("Q2", _PADS_ONLY, 40, 27, 0, "F.Cu"),
]


def _spec() -> dict:
    rows = [{"ref": r, "value": "x", "footprint": fp, "pcb_at_mm": [x, y],
             "rotation_deg": rot, "layer": lay} for r, fp, x, y, rot, lay in _PARTS]
    nets = []
    for r, fp, *_ in _PARTS:
        pads = sorted({p[0] for p in pcb_writer.FOOTPRINT_CATALOG[fp]["pads"]})
        nets += [{"name": f"{r}_{p}", "nodes": [[r, p]]} for p in pads]
    # the references keep the library's place: where a build puts them depends on the Fab outlines
    board = {"layers": 2, "size_mm": [45, 32], "silk_references": "library"}
    return {"board": board, "parts": rows, "nets": nets}


def _build(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    build_pcb(_spec(), path, place_board=False)
    return path


def _footprints(pcb: Path) -> dict[str, list]:
    root = sexpr.loads(pcb.read_text())
    out = {}
    for fp in root:
        if isinstance(fp, list) and sexpr.tag_of(fp) == "footprint":
            ref = next(c[2] for c in fp if isinstance(c, list)
                       and sexpr.tag_of(c) == "property" and c[1] == "Reference")
            out[str(ref)] = fp
    return out


def _fab_children(fp: list) -> list:
    return [c for c in fp if isinstance(c, list)
            and sexpr.tag_of(c) in (*_GFX, "fp_text")
            and str(sexpr.value_of(c, "layer") or "").endswith(".Fab")]


@pytest.fixture(scope="module")
def board(tmp_path_factory) -> Path:
    return _build(tmp_path_factory.mktemp("b2608") / "fab.kicad_pcb")


def test_every_static_family_has_decided_its_body():
    """A family added to the catalog must say what body it draws."""
    undecided = (STATIC_FOOTPRINT_FAMILIES - set(fab_layer.STATIC_BODY_MM)
                 - set(fab_layer.STATIC_BODY_BBOX_MM)
                 - fab_layer.ESTIMATED_STATIC_FAMILIES)
    assert undecided == set()


def test_every_footprint_shows_a_body_and_its_reference_on_its_own_fab(board):
    for ref, fp in _footprints(board).items():
        side = str(sexpr.value_of(fp, "layer"))[0]
        kids = _fab_children(fp)
        assert {str(sexpr.value_of(c, "layer")) for c in kids} == {f"{side}.Fab"}, ref
        assert [c for c in kids if sexpr.tag_of(c) in _GFX], ref
        refs = [c for c in kids if sexpr.tag_of(c) == "fp_text" and c[2] == "${REFERENCE}"]
        assert len(refs) == 1, ref
        if side == "B":
            assert "mirror" in _dump(sexpr.first(refs[0], "effects")), ref
    infos = fd.read_footprints(board.read_text())
    assert all(f["ref_on_fab"] and f["fab_art"] for f in infos)


def test_the_package_body_not_the_pads(board):
    fps = _footprints(board)
    (rect,) = [c for c in _fab_children(fps["R1"]) if sexpr.tag_of(c) == "fp_rect"]
    assert [float(v) for v in sexpr.first(rect, "start")[1:]] == [-0.8, -0.4]
    assert [float(v) for v in sexpr.first(rect, "end")[1:]] == [0.8, 0.4]
    # SOIC-8: 3.9 x 4.9 body, pin-1 corner (upper left) chamfered by 0.975 mm
    (poly,) = [c for c in _fab_children(fps["U1"]) if sexpr.tag_of(c) == "fp_poly"]
    pts = [(float(p[1]), float(p[2])) for p in sexpr.first(poly, "pts")[1:]]
    assert (-1.95, -2.45) not in pts
    assert pts[0] == pytest.approx((-1.95 + 0.975, -2.45))
    assert pts[-1] == pytest.approx((-1.95, -2.45 + 0.975))
    assert {(1.95, -2.45), (1.95, 2.45), (-1.95, 2.45)} <= set(pts)


def test_a_diode_draws_its_cathode_bar_on_pad_1(board):
    lines = [c for c in _fab_children(_footprints(board)["D1"]) if sexpr.tag_of(c) == "fp_line"]
    (bar,) = lines
    x = float(sexpr.first(bar, "start")[1])
    assert x == pytest.approx(-0.4) and float(sexpr.first(bar, "end")[1]) == x
    assert not [c for c in _fab_children(_footprints(board)["R1"])
                if sexpr.tag_of(c) == "fp_line"]


def test_an_unknown_body_is_drawn_dashed(board):
    (shape,) = [c for c in _fab_children(_footprints(board)["Q2"]) if sexpr.tag_of(c) in _GFX]
    assert "dash" in _dump(sexpr.first(shape, "stroke"))
    # Q1 (SOT-223) draws its real package body since SR-2715.
    for ref in ("R1", "U1", "U2", "C1", "Q1"):
        for c in _fab_children(_footprints(board)[ref]):
            if sexpr.tag_of(c) in _GFX:
                assert "solid" in _dump(sexpr.first(c, "stroke")), ref


def test_an_ingested_footprint_keeps_its_own_fab_art(board):
    src = [c for c in parse_kicad_mod(_RWL_MOD).raw_body
           if isinstance(c, list) and sexpr.tag_of(c) in _GFX
           and str(sexpr.value_of(c, "layer")).endswith(".Fab")]
    got = [c for c in _fab_children(_footprints(board)["U3"]) if sexpr.tag_of(c) in _GFX]
    assert src and len(got) == len(src)
    strip = lambda n: [c for c in n if not (isinstance(c, list) and sexpr.tag_of(c) == "uuid")]  # noqa: E731
    assert _dump(strip(got[0])) == _dump(strip(src[0]))


def test_text_follows_the_rotation_and_stays_upright(board):
    fps = _footprints(board)
    def angle(ref):
        t = next(c for c in _fab_children(fps[ref]) if sexpr.tag_of(c) == "fp_text")
        at = sexpr.first(t, "at")
        return float(at[3]) if len(at) > 3 else 0.0
    assert angle("R1") == 0           # long side along x
    assert angle("U1") == 90          # SOIC body is taller than wide
    assert angle("U2") == 90          # square QFN at 90 deg
    assert angle("C1") == 90          # 0805 turned 90 deg


def _strip_fab(text: str) -> str:
    root = sexpr.loads(text)
    for fp in root:
        if isinstance(fp, list) and sexpr.tag_of(fp) == "footprint":
            for c in _fab_children(fp):
                fp.remove(c)
    return _dump(root)


def test_nothing_but_the_fab_layer_moves(board, tmp_path, monkeypatch):
    monkeypatch.setattr(sexpr_emit, "_fab_block", lambda part, brot: "")
    bare = _build(tmp_path / "bare" / "fab.kicad_pcb")
    assert "${REFERENCE}" not in bare.read_text()
    assert _strip_fab(board.read_text()) == _strip_fab(bare.read_text())
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")

    def drc(pcb):
        out = pcb.with_suffix(".drc.json")
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                        "-o", str(out), str(pcb)], capture_output=True, check=False)
        rep = json.loads(out.read_text())
        return (Counter((v["type"], v["severity"]) for v in rep.get("violations", [])),
                len(rep.get("unconnected_items", [])))
    with_fab = tmp_path / "with" / "fab.kicad_pcb"
    shutil.copytree(board.parent, with_fab.parent)       # board + its project rules
    assert sorted(p.name for p in with_fab.parent.iterdir()) == sorted(
        p.name for p in bare.parent.iterdir())
    assert drc(with_fab) == drc(bare)


def test_the_assembly_drawing_adds_no_reference(board):
    """SR-2608's acceptance: ``refs_added == []`` on a freshly built board."""
    text = board.read_text()
    for side in ("F", "B"):
        _annotated, info = fd.annotate_for_assembly(text, side, "fab", ())
        assert info["refs_added"] == [], side
