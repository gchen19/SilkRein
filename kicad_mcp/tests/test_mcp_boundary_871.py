"""#871 — what a client gets for a call that did no work, and what it is told beforehand.

The calls here go through an MCP client session, so ``isError`` is the one on the wire."""
from __future__ import annotations

import asyncio
import json
import re

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from silkrein.server import (
    mcp_app,
    release_manifest,
    server,
    tool_effects,
    tool_profiles,
    tool_titles,
    undeclared_args,
    wire_boundary,
)

TOOLS = {t.name: t for t in server.mcp._tool_manager.list_tools()}
SETS = {"READS": tool_effects.READS, "WRITES": tool_effects.WRITES,
        "DESIGN": tool_effects.DESIGN, "LIVE": tool_effects.LIVE}


def _over(app, *calls):
    """``(initialize result, tool list, call results)`` of one client session."""
    async def go():
        async with create_connected_server_and_client_session(app._mcp_server) as s:
            return ((await s.initialize()), (await s.list_tools()).tools,
                    [await s.call_tool(name, args) for name, args in calls])
    return asyncio.run(go())


def _call(app, name, args):
    (got,) = _over(app, (name, args))[2]
    return got, json.loads(got.content[0].text)


# --- refusals -------------------------------------------------------------------------

@pytest.mark.parametrize(("tool", "args", "error", "said"), [
    ("verify", {"project_path": "/nope.kicad_pro"}, None, "path does not exist"),
    ("verify", {"projct_path": "x"}, "undeclared_argument",
     "verify has no argument 'projct_path'; did you mean 'project_path'? Nothing was run."),
    ("verify", {}, "invalid_argument", "verify needs 'project_path'. Nothing was run."),
    ("verfy", {}, "unknown_tool",
     "There is no tool 'verfy'; did you mean 'verify'? Nothing was run."),
    ("check_ampacity_tool", {"pcb_path": "/nope.kicad_pcb"}, "FileNotFoundError", "/nope"),
])
def test_a_refusal_is_an_error_in_silkreins_own_shape(tool, args, error, said):
    got, body = _call(server.mcp, tool, args)
    assert got.isError is True
    assert body["ok"] is False and said in body["reason"]
    assert body.get("error") == error
    assert "pydantic" not in got.content[0].text


def test_a_file_of_the_wrong_kind_is_an_error(tmp_path):
    board = tmp_path / "garb.kicad_pcb"
    board.write_text("garbage\n")
    got, body = _call(server.mcp, "validate_against_fab",
                      {"routed_pcb": str(board), "fab_profile": "jlcpcb_2layer"})
    assert got.isError is True and body["error"] == "not_a_kicad_file"


def test_findings_are_an_answer_not_an_error():
    """``ok: false`` is this check's verdict: the call did its work."""
    got, body = _call(server.mcp, "check_spec", {"spec": {}})
    assert body["ok"] is False and body["findings"]
    assert got.isError is False


@pytest.mark.parametrize(("result", "refused"), [
    ({"ok": False, "error_type": "internal", "error": "KeyError", "reason": "x"}, True),
    ({"ok": False, "reason": "no such board"}, True),
    ({"ok": False, "error": "bad_fab_profile", "count": 0, "results": []}, True),
    ({"ok": True, "reason": "fine"}, False),
    ({"ok": False, "violations": [{"rule": "layers"}]}, False),
    # it ran, and there was nothing to judge
    ({"ok": False, "error": "nothing_checked", "reason": "a bare board"}, False),
    # half done: a client that drops an error's body must not lose what was done
    ({"ok": False, "reason": "2 not placed", "after": {"U1": [1, 2]}}, False),
    ({"ok": False, "reason": "2 left", "rows": [{"net": "A"}]}, False),
    (["ok"], False), ("text", False),
])
def test_what_counts_as_a_refusal(result, refused):
    assert wire_boundary.is_refusal("some_tool", result) is refused


@pytest.fixture(scope="module")
def app():
    m = FastMCP("boundary-871")
    mcp_app._install_structured_errors(m)

    @m.tool()
    def route(pcb_path: str, widths: list[float] | None = None, passes: int = 1,
              classes: dict[str, float] | None = None) -> dict:
        return {"ok": True}

    @m.tool()
    def names() -> list[str]:
        msg = "table unreadable"
        raise RuntimeError(msg)

    wire_boundary.install(m)
    return m


@pytest.mark.parametrize(("args", "missing", "invalid"), [
    ({}, ["pcb_path"], {}),
    ({"pcb_path": "a", "passes": "s3cret"}, None, {"passes": "valid integer"}),
    ({"pcb_path": "a", "widths": [0.2, 0.3, "s3cret"]}, None, {"widths": "item 2: "}),
    ({"passes": "s3cret"}, ["pcb_path"], {"passes": "valid integer"}),
])
def test_missing_and_mistyped_arguments_are_named_without_their_values(
        app, args, missing, invalid):
    got, body = _call(app, "route", args)
    assert got.isError is True
    assert (body["error_type"], body["error"]) == ("input", "invalid_argument")
    assert body.get("missing") == missing
    assert set(body.get("invalid", {})) == set(invalid)
    assert all(text in body["invalid"][name] for name, text in invalid.items())
    assert body["reason"].endswith("Nothing was run.")
    assert body["declared"] == ["pcb_path", "widths", "passes", "classes"]
    assert "s3cret" not in got.content[0].text and "pydantic" not in got.content[0].text


def test_a_list_tools_failure_is_the_bare_refusal(app):
    got, body = _call(app, "names", {})
    assert got.isError is True and body["reason"] == "table unreadable"


def test_a_good_call_is_untouched(app):
    got, body = _call(app, "route", {"pcb_path": "a", "widths": "[0.2, 0.3]"})
    assert got.isError is False and body == {"ok": True}


def test_two_wrong_names_each_get_their_own_near_match():
    said = undeclared_args.refusal("t", ["pcb_pth", "timeout_sec"], ["pcb_path", "timeout_s"])
    assert said["reason"] == (
        "t has no argument 'pcb_pth', 'timeout_sec'; did you mean 'pcb_path' for 'pcb_pth', "
        "'timeout_s' for 'timeout_sec'? Nothing was run.")


def test_a_tool_the_profile_withholds_is_not_called_unknown(monkeypatch):
    monkeypatch.setattr(tool_profiles, "ACTIVE", tool_profiles.Selection(profiles=("fab",)))
    said = wire_boundary.unknown_tool("verify", ["export"], withheld=["verify"])
    assert "tool profile (fab)" in said["reason"] and "did_you_mean" not in said


# --- what a client is told beforehand -------------------------------------------------

def test_the_version_and_the_hints_reach_the_client():
    init, listed, _ = _over(server.mcp)
    assert init.serverInfo.version == release_manifest.manifest()["release"]
    hints = {t.name: t.annotations for t in listed}
    assert len(hints) == len(TOOLS) > 200
    assert all(h and h.readOnlyHint is not None and h.destructiveHint is not None
               for h in hints.values())
    assert hints["check_placement"].readOnlyHint is True
    assert hints["strip_tracks_and_vias"].destructiveHint is True
    # it writes its entry in the project's design record
    assert (hints["verify"].readOnlyHint, hints["verify"].destructiveHint) == (False, False)


def test_every_tool_has_a_title_of_its_own():
    """Both places a client may read it from (#1076)."""
    listed = _over(server.mcp)[1]
    titles = {t.name: t.title for t in listed}
    assert {t.name for t in listed if not t.title or t.annotations.title != t.title} == set()
    assert len(set(titles.values())) == len(titles) > 200
    assert {n for n, t in titles.items() if "_" in t or len(t) > 50} == set()
    assert titles["analyze_ac_pdn_tool"] == "Analyze AC PDN"
    assert titles["openems_simulate_net"] == "openEMS: simulate net"


#: Abbreviations a new tool may bring: written in capitals or not at all.
_CAPITALS = {
    "ac", "adc", "bga", "bom", "can", "cpl", "dc", "dfm", "dft", "dip", "drc", "emc", "emi",
    "erc", "esd", "fmea", "fpc", "gnd", "gpio", "i2c", "ibis", "ibom", "ic", "ifa", "ipc",
    "jtag", "lcsc", "ldo", "led", "mcu", "nfc", "pcb", "pcba", "pdf", "pdn", "pwm", "qfn",
    "qfp", "rf", "rtl", "soic", "spi", "spice", "swd", "uart", "usb",
}


def test_an_abbreviation_in_a_title_is_in_capitals():
    """A new abbreviation needs a line in ``tool_titles.SPELLING``."""
    wrong = {n: w for n in TOOLS for w in re.findall(r"\w+", tool_titles.title(n))
             if w.lower() in _CAPITALS and w != w.upper()}
    assert wrong == {}


def test_a_title_left_for_a_tool_that_is_gone_is_found():
    assert set(tool_titles.TITLES) <= set(TOOLS)


def test_every_tool_is_in_exactly_one_set():
    where = {name: [s for s, names in SETS.items() if name in names] for name in TOOLS}
    assert {n: s for n, s in where.items() if len(s) != 1} == {}
    assert set().union(*SETS.values()) == set(TOOLS)


#: A parameter that says where to write, or that something is to be written.
_WRITES = re.compile(r"^(out|write|save|overwrite|apply|dry_run|in_place)(_|$)|_out(_|$)|sim_dir")
#: Here it says where to look.
_READ_FROM = {("build_status", "out_dir"), ("describe_part", "out_dir")}


def test_no_reader_takes_a_place_to_write_to():
    """The replay in ``test_tool_replay_903`` holds that readers change no file."""
    found = {(name, p) for name in tool_effects.READS
             for p in TOOLS[name].parameters.get("properties", {}) if _WRITES.search(p)}
    assert found == _READ_FROM
