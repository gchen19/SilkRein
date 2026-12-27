"""#850 — the opt-in reviews of ``validate_against_fab`` run on a board file with no spec.

They read only the board file. Before, a call without a spec, or with one that has no
``board`` block, dropped ``stencil_review``, ``check_fiducials`` and
``check_test_coverage`` and answered ``ok: true``; an unknown ``test_method`` passed too.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from silkrein.server.command.verdict import judge

BOARD = (Path(__file__).resolve().parents[2]
         / "evals/fixtures/planted_defects/mcu_blink_swd/project/mcu_blink.kicad_pcb")
FLAGS = {"stencil_review": True, "check_fiducials": True, "check_test_coverage": True}
#: how the same board file can be handed over
PATHS = {
    "no_spec": {},
    "no_board_block": {"spec": {"parts": [], "nets": []}},
    "with_board": {"spec": {"parts": [], "nets": [],
                            "board": {"layers": 2, "size_mm": [40, 30]}}},
}


def _call(**args) -> dict:
    from kicad_mcp import server
    out = asyncio.run(server.mcp._tool_manager.call_tool("validate_against_fab", args))
    return out if isinstance(out, dict) else json.loads(out)


def _graded(path: str, **args) -> dict:
    return _call(routed_pcb=str(BOARD), fab_profile="jlcpcb_2layer", **PATHS[path], **args)


def test_every_path_gives_the_same_findings():
    got = {path: _graded(path, **FLAGS) for path in PATHS}
    want = got["with_board"]
    assert want["ok"] is False
    assert "fiducials" in [v["rule"] for v in want["violations"]]
    for path in ("no_spec", "no_board_block"):
        res = got[path]
        assert res["ok"] is False, path
        for key in ("violations", "stencil", "test_coverage"):
            assert res[key] == want[key], (path, key)


def test_a_board_file_with_no_review_asked_for_still_passes():
    res = _graded("no_spec")
    assert res["ok"] is True
    assert not {"stencil", "test_coverage"} & set(res)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("flags", [{}, FLAGS], ids=["no_flags", "flags"])
def test_an_unknown_test_method_is_refused(path, flags):
    res = _graded(path, test_method="nonsense", **flags)
    assert (res["ok"], res["error"]) == (False, "bad_test_method")
    assert "nonsense" in res["reason"] and "flying_probe" in res["reason"]


@pytest.mark.parametrize("flag", FLAGS)
def test_a_review_with_no_board_to_read_is_not_a_pass(flag):
    clean = _call(spec=PATHS["with_board"]["spec"])
    assert clean["ok"] is True and "not_checked" not in clean
    res = _call(spec=PATHS["with_board"]["spec"], **{flag: True})
    assert res["ok"] is False
    assert [n["rule"] for n in res["not_checked"]] == [flag]
    assert "asked for but not run" in res["not_checked"][0]["why"]
    assert judge("validate_against_fab", res)[0] == "INCOMPLETE"
