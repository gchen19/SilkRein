"""#844 — a wrong, empty or cut-off KiCad file is refused by name, by every tool.

The review's fuzz table as a test: every registered tool with an argument that names a
KiCad file is called with each kind of bad file, through the MCP boundary. The tools and
their arguments are read from the server, so a new one is covered without an edit here;
a new *argument name* has to be put in ``kicad_inputs.KINDS`` or in :data:`NO_KICAD_FILE`.
Before the change 8 tools read the wrong kind as a clean result, 49 of 107 answered a
damaged file with an internal error, and 8 more did not refuse it.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from silkrein.core import kicad_files as kf
from silkrein.core import path_policy, sexpr
from silkrein.server import kicad_inputs, mcp_app, path_names, server

FIXTURES = Path(__file__).resolve().parents[2] / "evals/fixtures/planted_defects"
TOOLS = {t.name: t for t in server.mcp._tool_manager.list_tools()}
CODES = {"wrong": "wrong_file_kind", "empty": "empty_file", "garbage": "not_a_kicad_file",
         "truncated": "truncated_file"}

#: path arguments that name no KiCad board, schematic, project or footprint, and why
NO_KICAD_FILE = {
    **dict.fromkeys(("out_dir", "out_path", "out_pcb", "out_png", "out_file", "pcb_out",
                     "constraints_out", "out_s1p", "out_csv", "dest"),
                    "written: what is there now is replaced, or refused by the tool"),
    **dict.fromkeys(("library_dir", "pretty_dir", "ul_dir", "review_dir", "cache_dir",
                     "schematic_dir", "directory", "gerber_dir", "zephyr_base", "project_dir",
                     "doorstop_dir", "pin_limits_dir", "electrical_characteristics_dir",
                     "curves_dir", "records_dir", "fab_dir", "sim_dir", "search_roots"),
                    "a folder"),
    **dict.fromkeys(("artifacts", "design_files", "record_files"),
                    "hashed as evidence, whatever it holds; never parsed"),
    **dict.fromkeys(("constraints_path", "comparison_path", "plan_path", "placement_plan",
                     "trace_path", "manifest", "recipe", "layout_recipes",
                     "application_circuits", "spec_path", "drawing"), "a JSON file of ours"),
    **dict.fromkeys(("reqif_path", "step_path", "dxf_path", "pdf_path", "ibs_path", "figure",
                     "ul_bundle", "nport_npz", "pin_data", "datasheets", "driver_ibis",
                     "receiver_ibis", "candidates", "models", "part_thermal", "dissipation",
                     "own_parts"),
                    "another program's format (ReqIF, STEP, DXF, PDF, IBIS, SPICE, "
                    "Touchstone, ...)"),
}


def _file_args(tool) -> list[str]:
    return [a for a in tool.parameters.get("properties") or {}
            if a in kicad_inputs.KINDS and path_policy.rules_for(tool.name, a)]


CASES = [(name, arg) for name, tool in sorted(TOOLS.items()) for arg in _file_args(tool)]


def call(name: str, **args) -> dict:
    try:
        got = asyncio.run(server.mcp.call_tool(name, args))
    except ToolError as exc:                  # a tool whose output is not a dict
        return json.loads(str(exc).split(": ", 1)[1])
    return json.loads((got[0] if isinstance(got, tuple) else got)[0].text)


def project(tmp_path: Path, which: str = "ne555_pwm_tht") -> tuple[Path, Path, Path]:
    """``(folder, board, schematic)`` of a copy of a good project."""
    home = tmp_path / which
    shutil.copytree(FIXTURES / which / "project", home)
    return home, next(home.glob("*.kicad_pcb")), next(home.glob("*.kicad_sch"))


@pytest.fixture(scope="module")
def files(tmp_path_factory) -> Path:
    """``<case>.<suffix>`` for every bad case, and ``good.<suffix>``."""
    home = tmp_path_factory.mktemp("bad_files")
    src = FIXTURES / "ne555_pwm_tht/project/ne555_pwm"
    good = {s: src.with_suffix(s).read_text() for s in (".kicad_pcb", ".kicad_sch", ".kicad_pro")}
    good[".kicad_mod"] = '(footprint "R" (layer "F.Cu")\n  (pad "1" smd rect (at 0 0) (size 1 1)))'
    for suffix, text in good.items():
        other = good[".kicad_sch" if suffix == ".kicad_pcb" else ".kicad_pcb"]
        for case, content in (("good", text), ("empty", ""), ("garbage", "not a kicad file\n"),
                              ("truncated", text[:len(text) // 2]), ("wrong", other)):
            (home / f"{case}{suffix}").write_text(content)
    return home


def _suffix(tool: str, arg: str) -> str:
    kind = kicad_inputs.KINDS[arg]
    if kind == kicad_inputs.BY_SUFFIX:
        return ".kicad_pcb" if arg == "antenna" else ".kicad_pro"
    return kf._KINDS[kind][1]


def _arguments(tool: str, arg: str, bad: Path, files: Path) -> dict:
    """The required arguments, with ``bad`` in ``arg`` and a good file in the others."""
    schema = TOOLS[tool].parameters
    filler = {"string": "X", "number": 1.0, "integer": 1, "array": [], "boolean": False}
    out = {}
    for name in schema.get("required") or []:
        if name in kicad_inputs.KINDS:
            out[name] = str(files / f"good{_suffix(tool, name)}")
        elif schema["properties"][name].get("type") == "string" and path_policy.rules_for(
                tool, name):
            out[name] = str(files / "out" / name)
        else:
            out[name] = filler.get(schema["properties"][name].get("type"), {})
    return {**out, arg: str(bad)}


def test_the_table_covers_the_server():
    """The figures the issue gives; and no path argument is in neither table."""
    assert len({tool for tool, _arg in CASES}) > 100
    # an argument is known by its published name and, since #874, by its function's own
    seen = {a for t in TOOLS.values()
            for a in (*(t.parameters.get("properties") or {}), *path_names.of(t.name))
            if any(r.kind in (path_policy.PATH, path_policy.NAME_OR_PATH)
                   for r in path_policy.rules_for(t.name, a))}
    assert not seen - set(NO_KICAD_FILE) - set(kicad_inputs.KINDS)
    assert not set(NO_KICAD_FILE) - seen, "stale ledger entries"
    assert not set(NO_KICAD_FILE) & set(kicad_inputs.KINDS)


@pytest.mark.parametrize("case", CODES)
@pytest.mark.parametrize(("tool", "arg"), CASES)
def test_a_bad_file_is_refused_by_name(tool, arg, case, files):
    before = sorted(p.name for p in files.iterdir())
    bad = files / f"{case}{_suffix(tool, arg)}"
    got = call(tool, **_arguments(tool, arg, bad, files))
    assert (got["ok"], got["error_type"], got["argument"]) == (False, "input", arg), got
    # half a .kicad_pro is broken JSON, which has no brackets to count
    assert got["error"] == CODES[case]
    assert got["reason"].startswith(bad.name)
    assert Path(got["path"]).name == bad.name
    assert sorted(p.name for p in files.iterdir()) == before, "nothing was written"


def test_the_words_of_a_refusal(tmp_path):
    _home, pcb, sch = project(tmp_path)
    assert call("component_heights", pcb=str(sch))["reason"] == (
        "ne555_pwm.kicad_sch is a KiCad schematic, not a board. "
        "Pass the .kicad_pcb: ne555_pwm.kicad_pcb is beside it.")
    pro = call("component_heights", pcb=str(pcb.with_suffix(".kicad_pro")))["reason"]
    assert pro.startswith("ne555_pwm.kicad_pro is a KiCad project file, not a board.")
    size = pcb.stat().st_size // 2
    pcb.write_bytes(pcb.read_bytes()[:size])
    cut = call("diff_boards", pcb_a=str(pcb), pcb_b=str(pcb))
    assert f"is cut off after {size:,} bytes" in cut["reason"]
    assert "brackets are still open" in cut["reason"]


def test_which_of_two_files_is_bad(files):
    good, zero = files / "good.kicad_pcb", files / "empty.kicad_pcb"
    got = call("diff_boards", pcb_a=str(good), pcb_b=str(zero))
    assert (got["argument"], got["error"]) == ("pcb_b", "empty_file")
    assert "(0 bytes)" in got["reason"]


def test_a_folder_for_a_board_says_what_is_in_it(tmp_path):
    home, pcb, _sch = project(tmp_path)
    got = call("component_heights", pcb=str(home))
    assert got["error_type"] == "input"
    assert pcb.name in got["reason"]


# --- what is not refused -----------------------------------------------------------

@pytest.mark.parametrize(("name", "kind", "text"), [
    ("k5.kicad_pcb", kf.BOARD, "(kicad_pcb (version 20171130) (host pcbnew 5.1.9)\n)\n"),
    ("new.kicad_pcb", kf.BOARD, "(kicad_pcb\n\t(version 20991231)\n)\n"),
    ("bare.kicad_pcb", kf.BOARD, "\n  ( kicad_pcb)"),
    ("bom.kicad_pcb", kf.BOARD, "\ufeff(kicad_pcb (version 20241229))"),
    ("text.kicad_pcb", kf.BOARD, r'(kicad_pcb (gr_text ":-) \" ((" (at 0 0)))'),
    ("k6.kicad_sch", kf.SCHEMATIC, "(kicad_sch (version 20211123) (generator eeschema))"),
    ("k5.sch", kf.SCHEMATIC, "EESchema Schematic File Version 4\nEELAYER 30 0\n"),
    ("k5.kicad_mod", kf.FOOTPRINT, "(module R_0402 (layer F.Cu))"),
    ("min.kicad_pro", kf.PROJECT, "{}"),
])
def test_old_new_and_minimal_files_are_read(tmp_path, name, kind, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    kf.check_file(path, kind)


def test_the_loaders(tmp_path):
    _home, pcb, sch = project(tmp_path)
    assert kf.load_board(pcb) == sexpr.load(pcb)
    assert sexpr.tag_of(kf.load_schematic(sch)) == "kicad_sch"
    with pytest.raises(kf.KiCadFileError, match="is a KiCad schematic, not a board"):
        kf.load_board(sch)
    with pytest.raises(FileNotFoundError):
        kf.load_board(tmp_path / "none.kicad_pcb")
    pcb.write_text("")
    with pytest.raises(kf.KiCadFileError, match=r"ne555_pwm\.kicad_pcb is empty"):
        sexpr.load(pcb)         # the plain reader names the file as well


def test_a_missing_file_stays_the_tools_own_answer(tmp_path):
    got = call("component_heights", pcb=str(tmp_path / "none.kicad_pcb"))
    assert got["ok"] is False
    assert "argument" not in got
    assert call("export", project_path=str(tmp_path / "none.kicad_pro"),
                out_dir=str(tmp_path / "out"))["ok"] is False


def test_without_the_offload_the_look_is_the_same(monkeypatch, files):
    from mcp.server.fastmcp import FastMCP
    monkeypatch.setattr(mcp_app, "_OFFLOAD_ENABLED", False)
    app, ran = FastMCP("inline-844"), []
    mcp_app._install_structured_errors(app)

    @app.tool()
    def look(pcb: str) -> dict:
        ran.append(pcb)
        return {"ok": True}

    def answer(name):
        got = asyncio.run(app.call_tool("look", {"pcb": str(files / name)}))
        return json.loads((got[0] if isinstance(got, tuple) else got)[0].text)

    assert answer("good.kicad_pcb")["ok"] is True
    assert answer("wrong.kicad_pcb")["error"] == "wrong_file_kind"
    assert len(ran) == 1


# --- a good project file with damaged files beside it ---------------------------------

def test_one_damaged_file_of_a_project(tmp_path):
    """The sheet is damaged: a schematic tool names it. The board is: it still runs."""
    home, pcb, sch = project(tmp_path)
    board, sheet = pcb.read_text(), sch.read_text()
    pro = str(pcb.with_suffix(".kicad_pro"))
    sch.write_text(sheet[:len(sheet) // 2])
    got = call("describe_schematic", project_path=pro)
    assert (got["error_type"], got["error"]) == ("input", "truncated_file")
    assert got["reason"].startswith(sch.name)
    sch.write_text(sheet)
    pcb.write_text(board[:len(board) // 2])
    assert call("describe_schematic", project_path=pro)["components"]
    assert call("design_review", project_path=str(home))["checks"]["drc"]["status"] == "failed"


def test_a_project_with_no_readable_file_is_not_reviewed(tmp_path):
    home, pcb, sch = project(tmp_path)
    pcb.write_text("")
    sch.write_text("")
    for tool in ("design_review", "verify", "describe_schematic", "check_design_records"):
        got = call(tool, project_path=str(home))
        assert (got["ok"], got["error"]) == (False, "empty_file"), tool


# --- a project folder (B-12) ------------------------------------------------------------

def test_every_project_path_takes_the_folder(tmp_path, monkeypatch):
    """Asked at the boundary: what reaches the tool is the project file."""
    home, pcb, _sch = project(tmp_path)
    tools = [n for n, a in CASES if a == "project_path"]
    assert len(tools) > 20
    for tool in set(tools) - kicad_inputs.KEEPS_FOLDER:
        args = {"project_path": str(home)}
        kicad_inputs.check(args, tool)
        assert args["project_path"] == str(pcb.with_suffix(".kicad_pro")), tool
    whole = call("describe_schematic", project_path=str(home))
    assert whole == call("describe_schematic", project_path=str(pcb.with_suffix(".kicad_pro")))
    assert call("verify", project_path=str(home))["drc"]["report"]


def test_a_folder_with_no_one_project_is_refused(tmp_path):
    for name in ("a.kicad_sch", "b.kicad_sch"):
        (tmp_path / name).write_text("(kicad_sch (version 20250114))")
    got = call("describe_schematic", project_path=str(tmp_path))
    assert got["error_type"] == "input"
    assert "a.kicad_sch, b.kicad_sch" in got["reason"]
    assert "project_path is empty" in call("verify", project_path="")["reason"]


@pytest.mark.parametrize("split", [True, False])
def test_the_gerber_pictures_lie_beside_the_package(tmp_path, monkeypatch, split):
    from silkrein.fab.gerber_inspect import _render_root
    fab = tmp_path / "job" / "fab"
    gerbers = fab / "gerbers" if split else fab
    gerbers.mkdir(parents=True)
    if split:
        (fab / "drill").mkdir()
    assert _render_root(gerbers) == tmp_path / "job"
    monkeypatch.setenv(path_policy.ENV_VAR, str(fab))      # beside it is outside the root
    assert _render_root(gerbers) == fab


# --- a board with nothing on it (BF-13) -----------------------------------------------------

@pytest.fixture
def bare(tmp_path) -> tuple[Path, Path]:
    """``(folder, board)``: a good project whose board lost everything but its outline."""
    home, pcb, _sch = project(tmp_path, "mcu_blink_swd")
    tree = pcb.read_text()
    spans, depth, start = [], 0, 0
    for i, ch in enumerate(tree):       # top-level items; no text on this board has brackets
        if ch == "(":
            depth += 1
            start = i if depth == 2 else start
        elif ch == ")":
            depth -= 1
            if depth == 1 and tree[start + 1:start + 11].split()[0] in (
                    "footprint", "segment", "via", "zone", "arc"):
                spans.append((start, i + 1))
    for a, b in reversed(spans):
        tree = tree[:a] + tree[b:]
    pcb.write_text(tree)
    assert spans
    assert kf.nothing_placed(pcb)
    assert "Edge.Cuts" in tree
    return home, pcb


def test_a_bare_board_passes_nothing(bare):
    home, pcb = bare
    for got in (call("dft_coverage", pcb=str(pcb)),
                call("dft_coverage", pcb=str(pcb), must_cover_nets=["VOUT"]),
                call("validate_against_fab", routed_pcb=str(pcb), fab_profile="jlcpcb_2layer")):
        assert (got["ok"], got["error"]) == (False, "nothing_checked")
        assert got["reason"].startswith(pcb.name)
    spec = call("validate_against_fab", routed_pcb=str(pcb),
                spec={"board": {"fab_profile": "jlcpcb_2layer"}})
    assert "board_file_bare" in {w["rule"] for w in spec["warnings"]}
    review = call("design_review", project_path=str(home), fab_profile="jlcpcb_2layer")
    rows = {n: review["checks"][n]["status"] for n in ("drc", "fab_profile", "test_access")}
    assert set(rows.values()) == {"not_assessed"}, rows
    assert not {"placement", "orientation_marks", "reference_plane_crossings"} & set(
        review["passed"])


def test_a_bare_board_is_packed_with_a_warning(bare, tmp_path):
    home, pcb = bare
    got = call("export_fab_package", project=str(home), out_dir=str(tmp_path / "fab"),
               strict_drc=True, include_3d=False)
    assert [w for w in got["warnings"] if w.startswith(f"{pcb.name} has no footprint")]


def test_a_real_board_is_still_judged(tmp_path):
    home, pcb, _sch = project(tmp_path, "mcu_blink_swd")
    assert not kf.nothing_placed(pcb)
    for got in (call("dft_coverage", pcb=str(pcb)),
                call("validate_against_fab", routed_pcb=str(pcb), fab_profile="jlcpcb_2layer")):
        assert got.get("error") != "nothing_checked"
    review = call("design_review", project_path=str(home), fab_profile="jlcpcb_2layer")
    assert {review["checks"][n]["status"] for n in ("drc", "fab_profile", "test_access")} <= {
        "pass", "findings", "partly_assessed"}
