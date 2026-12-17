"""#254 — ``validate_against_fab`` grades the fab the caller named, and a call
that checks nothing does not pass.

Before: a spec with no ``board`` block returned ``ok: true`` with nothing
checked (the ``routed_pcb`` was never opened), and on the spec path the
``fab_profile`` argument was dropped, so the verdict was against the spec's own
``board.fab_profile``. Each negative control below passed on ``main``.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.pcb_writer import parse_spec


def _call(args: dict) -> dict:
    from kicad_mcp import server

    out = asyncio.run(server.mcp._tool_manager.call_tool("validate_against_fab", args))
    return out if isinstance(out, dict) else json.loads(out)


def _spec(**board) -> dict:
    spec = {
        "parts": [{"ref": "R1", "value": "1k", "footprint": "0603"},
                  {"ref": "R2", "value": "1k", "footprint": "0603"}],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}],
    }
    spec["board"] = {"layers": 2, "size_mm": [30.0, 20.0], **board}
    return spec


@pytest.fixture()
def board_with_track(tmp_path):
    """A built 2-layer board plus one routed track of the width asked for."""
    def make(width_mm: float) -> Path:
        pcb = tmp_path / f"track_{width_mm}.kicad_pcb"
        build_pcb(parse_spec(_spec(fab_profile="jlcpcb_2layer")), pcb)
        txt = pcb.read_text().rstrip()
        assert txt.endswith(")")
        seg = (f'  (segment (start 5 5) (end 15 5) (width {width_mm}) '
               f'(layer "F.Cu") (net 0) '
               f'(uuid "00000000-0000-0000-0000-0000000002{54:02d}"))\n')
        pcb.write_text(txt[:-1] + seg + ")\n")
        return pcb
    return make


def _track_violations(res: dict) -> list[dict]:
    return [v for v in res["violations"]
            if v.get("rule") == "routed trace"]


# --- no board block ------------------------------------------------------- #


def test_no_board_block_grades_the_routed_board(board_with_track):
    pcb = board_with_track(0.08)
    res = _call({"spec": {"parts": [], "nets": []}, "routed_pcb": str(pcb),
                 "fab_profile": "jlcpcb_2layer"})
    assert res["ok"] is False, res
    assert _track_violations(res), res["violations"]
    assert res["profile"] == "jlcpcb_2layer"
    assert res["profile_source"] == "argument"


def test_no_board_block_and_no_board_file_is_not_ok():
    res = _call({"spec": {"parts": [], "nets": []}})
    assert res["ok"] is False
    assert res["checked"] is False
    assert res["error"] == "nothing_checked"


def test_no_board_block_without_profile_names_the_missing_argument(board_with_track):
    res = _call({"spec": {"parts": [], "nets": []},
                 "routed_pcb": str(board_with_track(0.2))})
    assert res["ok"] is False
    assert res["error"] == "missing_argument"


# --- spec path honours the fab_profile argument --------------------------- #


def test_argument_profile_overrides_the_spec_profile(board_with_track):
    # 0.14 mm clears JLC's 0.127 mm floor and not OSH Park's 0.1524 mm one:
    # graded against the spec's JLC profile (the old behaviour) it passes.
    pcb = board_with_track(0.14)
    spec = _spec(fab_profile="jlcpcb_2layer")
    jlc = _call({"spec": spec, "routed_pcb": str(pcb)})
    assert not _track_violations(jlc), jlc["violations"]
    assert jlc["profile"] == "jlcpcb_2layer"
    assert jlc["profile_source"] == "spec"

    osh = _call({"spec": spec, "routed_pcb": str(pcb), "fab_profile": "oshpark_2layer"})
    assert osh["profile"] == "oshpark_2layer"
    assert osh["profile_source"] == "argument"
    assert osh["ok"] is False
    assert _track_violations(osh), osh["violations"]
    [conflict] = [w for w in osh["warnings"] if w.get("rule") == "fab_profile_conflict"]
    assert (conflict["spec"], conflict["argument"]) == ("jlcpcb_2layer", "oshpark_2layer")


def test_matching_argument_raises_no_conflict():
    res = _call({"spec": _spec(fab_profile="jlcpcb_2layer"),
                 "fab_profile": "jlcpcb_2layer"})
    assert res["profile_source"] == "argument"
    assert not [w for w in res["warnings"] if w.get("rule") == "fab_profile_conflict"]


def test_spec_without_profile_reports_the_default():
    res = _call({"spec": _spec()})
    assert res["profile_source"] == "default"
    assert res["profile"]


def test_unknown_argument_profile_is_refused():
    res = _call({"spec": _spec(), "fab_profile": "nope"})
    assert res["ok"] is False
    assert res["error"] == "bad_fab_profile"


def test_board_file_path_echoes_its_profile_source(board_with_track):
    res = _call({"routed_pcb": str(board_with_track(0.2)),
                 "fab_profile": "jlcpcb_2layer"})
    assert res["profile_source"] == "argument"
