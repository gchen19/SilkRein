"""SR-2605 — workspace confinement covers every path argument by construction.

SR-240 confined arguments by NAME against a hand-kept set; ``pcb``, ``pcb_in`` /
``pcb_out``, ``pcb_a`` / ``pcb_b``, ``directory``, ``gerber_dir``, ``pdf_path``,
``sim_dir`` (and more) were not in it and reached their tools unconfined. The
table now lives in :mod:`kicad_mcp.path_policy`, and the first test here walks
EVERY registered tool's signature: a parameter whose name looks like a path
and that the table neither confines nor exempts (with a reason) fails it.
"""
from __future__ import annotations

import asyncio
import inspect
import shutil
from pathlib import Path

import pytest

import kicad_mcp.server as server
from kicad_mcp import path_policy as pp
from kicad_mcp import workspace

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"


def _tools():
    return server.mcp._tool_manager.list_tools()


def _params(tool):
    return list(inspect.signature(tool.fn).parameters)


def _unclassified(tools) -> list[str]:
    """``tool.param`` for every path-shaped parameter the policy does not cover."""
    return [f"{t.name}.{p}" for t in tools for p in _params(t)
            if pp.PATH_SHAPED.search(p) and pp.classify(t.name, p) is None]


# --- the enumeration gate ----------------------------------------------------

def test_every_path_shaped_parameter_is_confined_or_exempt():
    missing = _unclassified(_tools())
    assert not missing, (
        "path-shaped tool parameters with no confinement rule — add each to "
        "kicad_mcp/path_policy.py RULES (it is a path) or EXEMPT / TOOL_EXEMPT "
        f"with the reason it is not: {missing}")


def test_a_tool_restricted_rule_is_exempt_everywhere_else():
    """``source`` is a path on the spice tools only — every other tool taking
    it must carry an explicit TOOL_EXEMPT entry, whether or not the name
    matches the pattern."""
    bad = [f"{t.name}.{p}" for t in _tools() for p in _params(t)
           if p in pp.RULES and pp.classify(t.name, p) is None]
    assert not bad, bad


def test_policy_table_has_no_stale_entries():
    params = {p for t in _tools() for p in _params(t)}
    names = {t.name for t in _tools()}
    assert set(pp.RULES) - params == set(), "RULES names no tool takes"
    assert set(pp.EXEMPT) - params == set(), "EXEMPT names no tool takes"
    for (tool, p) in pp.TOOL_EXEMPT:
        assert tool in names and p in _params(
            next(t for t in _tools() if t.name == tool)), (tool, p)
    for name, rules in pp.RULES.items():
        for r in rules:
            assert r.tools is None or r.tools <= names, (name, r.tools - names)
    assert all(pp.EXEMPT.values()) and all(pp.TOOL_EXEMPT.values()), \
        "every exemption carries its reason"


def test_enumeration_catches_a_new_unlisted_path_parameter():
    """Mutation check, kept as a test: a tool that adds a path argument under a
    spelling nobody listed is reported."""
    from mcp.server.fastmcp import FastMCP

    probe = FastMCP("probe-2605")

    @probe.tool()
    def new_tool(board_file: str, gerber_folder: str, verbose: bool = False) -> dict:
        return {}

    @probe.tool()
    def old_tool(pcb_path: str, fab_profile: str = "") -> dict:
        return {}

    assert sorted(_unclassified(probe._tool_manager.list_tools())) == [
        "new_tool.board_file", "new_tool.gerber_folder"]


def test_every_issue_named_argument_is_confined():
    for p in ("pcb", "pcb_in", "pcb_out", "pcb_a", "pcb_b", "directory",
              "gerber_dir", "pdf_path", "sim_dir", "spec_or_project"):
        assert any(r.kind == pp.PATH for r in pp.RULES[p]), p
    # back-compat views the older tests import
    from kicad_mcp.mcp_app import _NAME_ARG_NAMES, _PATH_ARG_NAMES
    assert {"pcb", "pcb_out", "sim_dir", "trace_path", "schematic_dir"} <= _PATH_ARG_NAMES
    assert {"project_name", "library_subdir"} <= _NAME_ARG_NAMES


# --- every confined top-level argument of every tool, at the guard ----------

def _confined_pairs():
    return [(t.name, p) for t in _tools() for p in _params(t)
            if any(r.kind == pp.PATH and not r.at for r in pp.rules_for(t.name, p))]


def _leaks(tool, p, outside) -> bool:
    try:
        server._guard_path_kwargs({p: outside}, tool)
    except ValueError as e:
        assert "escapes" in str(e)
        return False
    return True


def test_guard_refuses_outside_value_for_every_confined_argument(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    pairs = _confined_pairs()
    assert len(pairs) > 150  # the whole surface, not a sample
    outside = str(tmp_path / "outside" / "x")
    leaked = [f"{tool}.{p}" for tool, p in pairs if _leaks(tool, p, outside)]
    assert not leaked, leaked


# --- through the MCP seam: the issue's acceptance list ----------------------

def _call(name, args):
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


@pytest.fixture
def ws(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    pcb = outside / "board.kicad_pcb"
    shutil.copy(SOLAR_PCB, pcb)
    inside = root / "board.kicad_pcb"
    shutil.copy(SOLAR_PCB, inside)
    (outside / "gerbers").mkdir()
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    return root, outside, pcb, inside


def _seam_cases(outside, pcb, inside):
    o = str(outside)
    return [
        ("delete_tracks", {"pcb_in": str(pcb), "pcb_out": str(inside), "layers": ["F.Cu"]}),
        ("delete_tracks", {"pcb_in": str(inside), "pcb_out": o + "/w.kicad_pcb",
                           "layers": ["F.Cu"]}),
        ("strip_tracks_and_vias", {"pcb_in": str(pcb), "pcb_out": str(inside)}),
        ("strip_tracks_and_vias", {"pcb_in": str(inside), "pcb_out": o + "/w.kicad_pcb"}),
        ("diff_boards", {"pcb_a": str(pcb), "pcb_b": str(inside)}),
        ("diff_boards", {"pcb_a": str(inside), "pcb_b": str(pcb)}),
        ("dft_coverage", {"pcb": str(pcb)}),
        ("plan_test_points", {"pcb": str(pcb)}),
        ("panelize_board", {"pcb": str(pcb), "out_pcb": str(inside.parent / "p.kicad_pcb"),
                            "panel": {}}),
        ("inspect_gerbers", {"directory": o + "/gerbers"}),
        ("render_gerbers", {"directory": o + "/gerbers"}),
        ("quote_board", {"gerber_dir": o + "/gerbers", "quantity": 5, "pcb": str(inside)}),
        ("extract_isolation_ratings", {"pdf_path": o + "/x.pdf"}),
        ("openems_check_connectivity", {"pcb_path": str(inside), "signal_net": "X",
                                        "f_max_hz": 3e9, "sim_dir": o + "/sim"}),
        ("check_mount_agreement", {"spec_or_project": o + "/board.kicad_pro"}),
        ("describe_ibis_model", {"ibs_path": o + "/m.ibs"}),
    ]


def test_issue_named_arguments_refused_through_the_seam(ws):
    _root, outside, pcb, inside = ws
    before = sorted(p.name for p in outside.iterdir())
    for name, args in _seam_cases(outside, pcb, inside):
        res = _call(name, args)
        assert res.get("ok") is False, (name, args, res)
        assert res.get("error_type") == "input", (name, res)
        assert "escapes" in res["reason"], (name, res)
    # nothing was written outside the workspace
    assert sorted(p.name for p in outside.iterdir()) == before


def test_antenna_sweep_files_are_confined_however_they_are_given(ws):
    """#612: a sweep is a file name or ``{"path": …}``, neither spelled like a path."""
    root, outside, _pcb, _inside = ws
    s1p = outside / "ant.s1p"
    s1p.write_text("# HZ S RI R 50\n2.4e9 0.5 0.1\n2.45e9 0.4 0.1\n2.5e9 0.3 0.1\n")
    mine = root / "ant.s1p"
    mine.write_text(s1p.read_text())
    bands = [[2.4e9, 2.5e9]]
    for name, args in [
        ("tune_antenna_match", {"antenna": str(s1p), "bands_hz": bands}),
        ("tune_antenna_match", {"antenna": {"path": str(s1p)}, "bands_hz": bands}),
        ("tune_antenna_match", {"antenna": str(mine), "bands_hz": bands,
                                "out_s1p": str(outside / "w.s1p")}),
        ("compare_antenna_match", {"antenna": str(s1p), "bands_hz": bands, "suppliers": []}),
        ("compare_antenna_match", {"antenna": str(mine), "bands_hz": bands, "suppliers": [],
                                   "own_parts": [{"s2p": str(s1p)}]}),
        ("antenna_to_touchstone", {"antenna": {"path": str(s1p)},
                                   "out_s1p": str(root / "w.s1p")}),
        ("frame_antenna_states", {"nport_npz": str(outside / "n.npz")}),
    ]:
        res = _call(name, args)
        assert res.get("ok") is False and "escapes" in res.get("reason", ""), (name, args, res)
    assert not (outside / "w.s1p").exists() and not (root / "w.s1p").exists()
    res = _call("antenna_to_touchstone", {"antenna": {"path": str(mine)},
                                          "out_s1p": str(root / "w.s1p")})
    assert res["ok"] and (root / "w.s1p").exists(), res


def test_file_url_and_executable_refused_through_the_seam(ws):
    root, _outside, pcb, _inside = ws
    res = _call("fetch_datasheet", {"part_number": "X", "manufacturer": "Y",
                                    "url": pcb.as_uri(),
                                    "out_path": str(root / "leak.pdf")})
    assert res["ok"] is False and res["error_type"] == "input", res
    assert "http(s)" in res["reason"]
    assert not (root / "leak.pdf").exists()
    res = _call("install_3d_library", {"appimage_path": str(pcb),
                                       "cache_dir": str(root / "c")})
    assert res["ok"] is False and res["error_type"] == "input", res
    assert "appimage_path" in res["reason"]


def test_unset_root_is_unchanged_through_the_seam(monkeypatch, tmp_path):
    """No root: an outside board is read as before (SR-240's default contract)."""
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    pcb = tmp_path / "board.kicad_pcb"
    shutil.copy(SOLAR_PCB, pcb)
    res = _call("diff_boards", {"pcb_a": str(pcb), "pcb_b": str(pcb)})
    assert res.get("ok") is True, res


# --- nested paths and the non-path kinds, at the guard ----------------------

def _guard(tool, **kw):
    server._guard_path_kwargs(kw, tool)
    return kw


@pytest.fixture
def root(monkeypatch, tmp_path):
    r = tmp_path / "ws"
    r.mkdir()
    monkeypatch.setenv(workspace.ENV_VAR, str(r))
    return r


@pytest.mark.parametrize("tool,kw", [
    ("spice_simulate", {"models": [{"mpn": "X", "lib_path": "/etc/x.lib"}]}),
    ("spice_simulate", {"models": [{"mpn": "X", "url": "file:///etc/x.lib"}]}),
    ("spice_compare_candidates", {"candidates": [{"model": {"lib_path": "/etc/x.lib"}}]}),
    ("spice_compare_candidates", {"candidates": [{"model": {"url": "file:///etc/x.lib"}}]}),
    ("spice_compare_candidates", {"out_dir": "/etc/runs"}),
    ("analyze_reflection_tool", {"driver_ibis": {"path": "/etc/x.ibs", "pin": "1"}}),
    ("analyze_reflection_tool", {"receiver_ibis": {"path": "../../x.ibs", "pin": "1"}}),
    ("check_pinmux", {"pin_data": {"U1": "/etc/x.xml"}}),
    ("check_pinmux", {"datasheets": {"U1": "/etc/x.pdf"}}),
    ("find_3d_model", {"search_roots": ["/etc"]}),
    ("record_trace_check", {"artifacts": ["ok.json", "/etc/passwd"]}),
    ("build_project", {"layout_recipes": ["bq25622", "/etc/r.json"]}),
    ("grade_layout_recipe", {"recipe": "/etc/r.json"}),
    ("grade_layout_recipe", {"recipe": "../r.json"}),
    ("spice_simulate", {"source": "/etc/x.cir"}),
    ("export_pin_map", {"zephyr_base": "/opt/zephyr"}),
    ("generate_part", {"ul_bundle": "/etc/ul.zip"}),
    ("autoroute", {"rules_from": "/etc/p.kicad_pro"}),
    ("plan_isolation_layout", {"constraints_out": "/etc/x.constraints.json"}),
    ("download_jlc_parts_snapshot", {"dest": "/etc/jlc.sqlite"}),
    ("diff_gerbers_vs_pcb", {"manifest": "/etc/manifest.json"}),
    ("extract_datasheet_layout", {"figure": "/etc/fig.png"}),
])
def test_guard_refuses_nested_and_secondary_paths(root, tool, kw):
    with pytest.raises(ValueError, match=r"escapes|http"):
        _guard(tool, **kw)


def test_guard_confines_nested_values_in_place_and_keeps_the_rest(root):
    kw = _guard("spice_simulate",
                models=["opamp", {"mpn": "X", "lib_path": "m.lib", "subckt": "S"}],
                source="c.cir")
    assert kw["models"][0] == "opamp"
    assert kw["models"][1] == {"mpn": "X", "lib_path": str((root / "m.lib").resolve()),
                               "subckt": "S"}
    assert kw["source"] == str((root / "c.cir").resolve())
    kw = _guard("analyze_reflection_tool", driver_ibis={"path": "d.ibs", "pin": "1"})
    assert kw["driver_ibis"] == {"path": str((root / "d.ibs").resolve()), "pin": "1"}
    # https is fetched as before
    assert _guard("fetch_datasheet", url="https://x/y.pdf")["url"] == "https://x/y.pdf"


def test_name_or_path_keeps_library_names(root):
    kw = _guard("grade_layout_recipe", recipe="bq25622")
    assert kw["recipe"] == "bq25622"           # bundled-library lookup untouched
    kw = _guard("grade_layout_recipe", recipe={"name": "inline"})
    assert kw["recipe"] == {"name": "inline"}  # inline dict untouched
    kw = _guard("grade_layout_recipe", recipe="mine.json")
    assert kw["recipe"] == str((root / "mine.json").resolve())


def test_name_or_path_refuses_a_bare_name_of_an_outside_file(root, tmp_path, monkeypatch):
    """The recipe resolver's ``Path(s).exists()`` is cwd-relative: a bare name
    of a file in an outside cwd would be loaded as a file."""
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    (cwd / "secret").write_text("{}")
    monkeypatch.chdir(cwd)
    with pytest.raises(ValueError, match="escapes"):
        _guard("grade_layout_recipe", recipe="secret")


def test_source_is_a_path_only_on_the_spice_tools(root):
    assert _guard("triage_parts", source="digikey")["source"] == "digikey"
    assert _guard("synthesize_power_tree", source={"v": 12})["source"] == {"v": 12}


@pytest.mark.parametrize("tool,kw", [
    ("render_gerbers", {"label": "../../x"}),
    ("generate_footprint_soic", {"name": "/etc/x"}),
    ("inspect_checkpoint", {"slug_or_part_number": "../../x"}),
    ("fetch_footprint", {"part_number": "../x"}),
])
def test_fragments_refuse_traversal(root, tool, kw):
    with pytest.raises(ValueError, match=r"without '\.\.'"):
        _guard(tool, **kw)


def test_fragments_allow_ordinary_names(root):
    assert _guard("fetch_footprint", part_number="LM317T/NOPB")["part_number"] == "LM317T/NOPB"
    assert _guard("generate_antenna_keepout", name="ANTENNA_KEEPOUT")["name"] == "ANTENNA_KEEPOUT"


def test_guard_is_a_noop_without_a_root(monkeypatch):
    """Every rule, every kind: unset root ⇒ the kwargs are returned untouched."""
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    models = [{"lib_path": "/etc/x.lib", "url": "file:///etc/x"}]
    kw = {"pcb": "/etc/x", "models": models, "url": "file:///etc/x",
          "appimage_path": "/opt/k.AppImage", "name": "../x", "recipe": "/etc/r.json"}
    snap = dict(kw)
    server._guard_path_kwargs(kw, "spice_simulate")
    assert kw == snap and kw["models"] is models
