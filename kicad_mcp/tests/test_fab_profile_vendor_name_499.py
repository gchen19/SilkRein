"""#499 — a fab's own name (``"jlcpcb"``) as a ``fab_profile``.

``board: {layers: 2, fab_profile: "jlcpcb"}`` was refused although the layer
count sits in the same block. A vendor name now resolves to the vendor's
profile for the board's layer count when exactly one profile serves it, the
result says which, and none / several / no layer count is refused with the
candidates listed. Every surface resolves through one function
(:mod:`silkroute.core.authoring.fab_profile_name`), so the tools cannot
disagree about what ``"jlcpcb"`` names.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from silkroute.core.authoring.fab_profile_name import (
    board_copper_layers,
    resolve_fab_profile_name,
    vendor_names,
)

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.board_spec import FAB_PROFILES, get_fab_profile, parse_board_spec
from kicad_mcp.authoring.pcb_writer import parse_spec


def _spec(layers: int, **board) -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
            {"ref": "C1", "value": "100nF", "footprint": "0402"},
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["C1", "2"]]},
        ],
        "board": {"layers": layers, "size_mm": [40.0, 30.0], **board},
    }


def _call(name: str, args: dict) -> dict:
    from kicad_mcp import server

    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else json.loads(out)


# --- the resolver ------------------------------------------------------------


def test_jlcpcb_on_two_layers_resolves_to_jlcpcb_2layer_and_says_so():
    board = parse_board_spec({"layers": 2, "size_mm": [40, 30], "fab_profile": "jlcpcb"})
    assert board.fab_profile == "jlcpcb_2layer"
    assert board.fab_profile_requested == "jlcpcb"
    note = resolve_fab_profile_name("jlcpcb", 2).note()
    assert note["requested"] == "jlcpcb" and note["resolved"] == "jlcpcb_2layer"
    assert note["layers"] == 2 and "jlcpcb_2layer" in note["message"]


@pytest.mark.parametrize(("name", "layers", "key"), [
    ("jlcpcb", 4, "jlcpcb_4layer"),      # the HDI profile also serves 4: standard wins
    ("jlcpcb", 6, "jlcpcb_6layer"),
    ("jlcpcb", 12, "jlcpcb_multilayer"),
    ("oshpark", 4, "oshpark_4layer"),
    ("pcbway", 8, "pcbway_hdi_multilayer"),   # the only PCBWay profile
    ("JLCPCB", 2, "jlcpcb_2layer"),
])
def test_a_vendor_name_resolves_per_layer_count(name, layers, key):
    assert resolve_fab_profile_name(name, layers).key == key
    assert parse_board_spec({"layers": layers, "size_mm": [40, 30],
                             "fab_profile": name}).fab_profile == key


@pytest.mark.parametrize(("name", "layers"), [("jlcpcb", 22), ("oshpark", 8)])
def test_a_layer_count_with_no_profile_is_refused_with_the_list(name, layers):
    with pytest.raises(ValueError, match=r"no .* profile supports") as exc:
        parse_board_spec({"layers": layers, "size_mm": [40, 30], "fab_profile": name})
    for key, prof in FAB_PROFILES.items():
        if key.startswith(name + "_"):
            assert key in str(exc.value)
            assert str(list(prof.supported_layers)) in str(exc.value)


def test_a_vendor_name_without_a_layer_count_is_refused_when_ambiguous():
    with pytest.raises(ValueError, match="no layer count") as exc:
        get_fab_profile("jlcpcb")
    assert "jlcpcb_2layer" in str(exc.value) and "jlcpcb_hdi_6layer" in str(exc.value)
    assert get_fab_profile("pcbway").key == "pcbway_hdi_multilayer"


def test_a_profile_key_is_unchanged_and_an_unknown_name_lists_both_forms():
    for key in FAB_PROFILES:
        got = resolve_fab_profile_name(key, 2)
        assert got.key == key and not got.by_vendor and got.note() is None
    assert resolve_fab_profile_name(None).key == "generic_2layer"
    with pytest.raises(ValueError, match="not known") as exc:
        get_fab_profile("nope")
    assert "jlcpcb_2layer" in str(exc.value)
    assert vendor_names() == ["jlcpcb", "oshpark", "pcbway"]
    assert all(v in str(exc.value) for v in vendor_names())


# --- the surfaces ------------------------------------------------------------


def test_build_project_reports_the_resolved_key(tmp_path: Path):
    from kicad_mcp.authoring import build_project

    r = build_project(_spec(2, fab_profile="jlcpcb"), tmp_path, project_name="jlc",
                      schematic=False)
    assert r["fab_profile_resolved"]["resolved"] == "jlcpcb_2layer"
    assert r["fab_profile_resolved"]["requested"] == "jlcpcb"
    assert any("'jlcpcb' resolved to 'jlcpcb_2layer'" in w for w in r["warnings"])


def test_validate_against_fab_spec_and_board_file_agree(tmp_path: Path):
    spec = _spec(2, fab_profile="jlcpcb")
    by_spec = _call("validate_against_fab", {"spec": spec})
    assert by_spec["profile"] == "jlcpcb_2layer"
    # the argument spelled as the key is the same profile: no conflict warning
    both = _call("validate_against_fab", {"spec": spec, "fab_profile": "jlcpcb_2layer"})
    assert not [w for w in both["warnings"]
                if isinstance(w, dict) and w.get("rule") == "fab_profile_conflict"]
    pcb = tmp_path / "jlc4.kicad_pcb"
    build_pcb(parse_spec(_spec(4, fab_profile="jlcpcb_4layer")), pcb)
    assert board_copper_layers(pcb) == 4
    by_file = _call("validate_against_fab", {"routed_pcb": str(pcb), "fab_profile": "jlcpcb"})
    assert by_file["profile"] == "jlcpcb_4layer"
    assert by_file["fab_profile_resolved"]["resolved"] == "jlcpcb_4layer"
    bad = _call("validate_against_fab", {"routed_pcb": str(pcb), "fab_profile": "oshpark_9"})
    assert bad["error"] == "bad_fab_profile"


def test_ensure_project_file_and_dft_resolve_for_the_board(tmp_path: Path):
    from silkroute.authoring.project_file import ensure_project_file
    from silkroute.layout.authoring.pcb.dft import dft_coverage

    pcb = tmp_path / "b4.kicad_pcb"
    build_pcb(parse_spec(_spec(4, fab_profile="jlcpcb_4layer")), pcb)
    for side in pcb.parent.glob("b4.kicad_pro"):
        side.unlink()
    r = ensure_project_file(pcb, fab_profile="jlcpcb")
    assert r["ok"] is True and r["fab_profile"] == "jlcpcb_4layer" and r["layers"] == 4
    # the same name on a 2-layer board file is JLC's 2-layer profile
    pcb2 = tmp_path / "b2.kicad_pcb"
    build_pcb(parse_spec(_spec(2)), pcb2)
    for side in pcb2.parent.glob("b2.kicad_pro"):
        side.unlink()
    assert ensure_project_file(pcb2, fab_profile="jlcpcb")["fab_profile"] == "jlcpcb_2layer"
    cov = dft_coverage(pcb, fab_profile="jlcpcb")     # was: "not known"
    assert "test_method" in cov


def test_quote_feasibility_reads_the_quoted_layer_count():
    from silkroute.fab.quoting import QuoteSpec
    from silkroute.fab.quoting.delta import _check_feasibility

    two = QuoteSpec(quantity=5, board_width_mm=40, board_height_mm=30, area_mm2=1200)
    four = QuoteSpec(quantity=5, board_width_mm=40, board_height_mm=30, area_mm2=1200,
                     layers=4, inner_copper_oz=0.5)
    assert not [v for v in _check_feasibility(two, "jlcpcb") if v.get("rule") == "layers"]
    assert not [v for v in _check_feasibility(four, "jlcpcb") if v.get("rule") == "layers"]
    # an explicit key keeps its own layer floor
    assert [v for v in _check_feasibility(four, "jlcpcb_2layer") if v.get("rule") == "layers"]


def test_bga_escape_table_and_recommend_stackup_take_the_name():
    from silkroute.layout.authoring.pcb.bga_escape import escape_table

    assert escape_table([(0.8, 0.4)], ["pcbway"])["ok"] is not False
    refused = escape_table([(0.8, 0.4)], ["jlcpcb"])
    assert refused["ok"] is False and "jlcpcb_2layer" in refused["reason"]
    rec = _call("recommend_stackup", {"spec": _spec(4, fab_profile="jlcpcb")})
    assert rec.get("fab_profile", "jlcpcb_4layer") == "jlcpcb_4layer"
    assert "not known" not in str(rec.get("reason", ""))
