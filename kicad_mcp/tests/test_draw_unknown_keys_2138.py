"""SR-2138 — a ``draw`` entry (or chain step) carrying a key outside the grammar
declines LOUDLY, naming the unknown key(s) and the accepted set.

Before: every reader looked keys up with ``.get``, so ``{"place": "J1", ...,
"offset_mm": [0, 25.4]}`` POSED J1 without the offset and the draw report was
clean, and ``{"place": "U1", "at_mm": [...]}`` declined with a reason about
``relative_to`` — a key the author never wrote. Measured on the issue's 3-part
spec at 7286c4d0: draw[0] declined "'relative_to' None must be another part
...", draw[1] posed "place J1 left of U1 at (119.38, 104.14) rot 0".
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.draw_keys import (
    CHAIN_ENTRY_KEYS,
    PLACE_KEYS,
    chain_entry_keys_error,
    place_keys_error,
)

_CORPUS = Path(__file__).parent / "datasets" / "draw_corpus"


def _spec(name):
    return json.loads((_CORPUS / name / "spec.json").read_text())


def _emit(spec, **levers):
    import tempfile

    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    diag = Diagnostics()
    res = _run_once(spec, diag=diag, **levers)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "t.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="auto",
                          horizontal_fields=True, hide_placeholder_pin_numbers=True,
                          pierce_clear=True)
        return out.read_text(), diag


def _pose(diag, i=0):
    """The LAST ``user_pose`` record for ``draw[i]`` (a gate decline supersedes
    an emit's ``posed``)."""
    recs = [r for r in diag.records
            if r.component == "user_pose" and r.subject == f"draw[{i}]"]
    assert recs, [(r.component, r.subject, r.decision) for r in diag.records][-20:]
    return recs[-1]


# -- the key tables -------------------------------------------------------

def test_place_unknown_key_names_it_and_the_accepted_set():
    err = place_keys_error({"place": "J1", "relative_to": "U1", "side": "left",
                            "offset_mm": [0, 25.4], "at_mm": [1, 2]})
    assert "['at_mm', 'offset_mm']" in err and "'place' entry" in err
    assert str(sorted(PLACE_KEYS)) in err


def test_every_grammar_key_and_the_internal_stub_pass():
    assert place_keys_error(dict.fromkeys(PLACE_KEYS)) is None
    assert place_keys_error({"place": "U1", "_declined": "why"}) is None
    assert chain_entry_keys_error(dict.fromkeys(CHAIN_ENTRY_KEYS)) is None
    assert chain_entry_keys_error({"anchor": "U1.3", "chain": [
        {"gap_mm": 2.54}, {"series": "R1", "gap_mm": 5.08, "mirror": "y"},
        {"shunt_down": "C1", "drop_mm": 2.54}, {"shunt_up": "C2", "mirror": "x"},
        {"branch": [[{"series": "R2"}, {"label": True}],
                    [{"to": "U2.1", "corner": "hv", "jog_mm": 2.54, "mirror": "x"}]]},
    ]}) is None


def test_chain_entry_unknown_key():
    err = chain_entry_keys_error({"anchor": "U1.3", "chain": [{"series": "R1"}],
                                  "offset_mm": 5})
    assert "['offset_mm']" in err and "'anchor'/'chain' entry" in err
    assert str(sorted(CHAIN_ENTRY_KEYS)) in err


@pytest.mark.parametrize("chain,named,where", [
    ([{"series": "R1", "gap": 5.08}], "['gap']", "chain[0]"),
    ([{"gap_mm": 2.54, "mirror": "x"}], "['mirror']", "chain[0]"),
    ([{"series": "R1"}, {"label": True, "series": "R2"}], "['series']", "chain[1]"),
    ([{"teleport": "R1"}], "['teleport']", "chain[0]"),
    ([{"branch": [[{"series": "R1"}], [{"shunt_down": "C1", "gap_mm": 1}]]}],
     "['gap_mm']", "chain[0].branch[1][0]"),
])
def test_chain_step_unknown_key(chain, named, where):
    err = chain_entry_keys_error({"anchor": "U1.3", "chain": chain})
    assert err and named in err and err.startswith(where), err


# -- end to end: the decline is real, and emits nothing -------------------

def test_place_with_unknown_key_declines_and_ships_the_no_draw_sheet():
    spec = _spec("place_rotated")
    base = copy.deepcopy(spec)
    base.pop("draw")
    # SR-1866: a spec carrying ``draw`` resolves label_outward_justify ON — a
    # sheet-wide choice, not residue of a pose (as test_draw_corpus compares).
    base_text, _ = _emit(base, label_outward_justify=True)

    _, ok_diag = _emit(copy.deepcopy(spec))
    assert _pose(ok_diag).decision == "posed"          # the valid entry still poses

    bad = copy.deepcopy(spec)
    bad["draw"][0]["offset_mm"] = [0, 25.4]
    text, diag = _emit(bad)
    rec = _pose(diag)
    assert rec.decision == "declined" and "['offset_mm']" in rec.rationale, rec.rationale
    assert str(sorted(PLACE_KEYS)) in rec.rationale
    assert text == base_text                           # declines are never partial


@pytest.mark.parametrize("mutate,named", [
    (lambda e: e.update(offset_mm=5), "['offset_mm']"),
    (lambda e: e["chain"][0].update(gap=5.08), "['gap']"),
])
def test_chain_with_unknown_key_declines_and_ships_the_no_draw_sheet(mutate, named):
    spec = _spec("series_only")
    base = copy.deepcopy(spec)
    base.pop("draw")
    # SR-1866: a spec carrying ``draw`` resolves label_outward_justify ON — a
    # sheet-wide choice, not residue of a pose (as test_draw_corpus compares).
    base_text, _ = _emit(base, label_outward_justify=True)

    _ok_text, ok_diag = _emit(copy.deepcopy(spec))
    assert _pose(ok_diag).decision == "posed"

    bad = copy.deepcopy(spec)
    mutate(bad["draw"][0])
    text, diag = _emit(bad)
    rec = _pose(diag)
    assert rec.decision == "declined" and named in rec.rationale, rec.rationale
    assert text == base_text


def test_build_project_surfaces_the_decline_in_draw_and_warnings(tmp_path):
    """The MCP caller's view: ``result["draw"]`` and ``warnings``."""
    from kicad_mcp.tools import authoring

    spec = _spec("place_rotated")
    spec["draw"][0]["at_mm"] = [120.0, 80.0]
    r = authoring.build_project(spec, str(tmp_path), project_name="p",
                                preserve_edits=False, auto_split=False)
    assert r["ok"], r.get("reason")
    (row,) = r["draw"]["entries"]
    assert row["decision"] == "declined" and "['at_mm']" in row["rationale"], row
    assert "relative_to' None" not in row["rationale"]
    assert any(w.startswith("draw:") and "at_mm" in w for w in r["warnings"]), r["warnings"]
