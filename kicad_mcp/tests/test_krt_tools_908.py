"""#908 — SilkRein's own KRT tools live in SilkRein (``autorouter/krt_tools/``).

They were part of the KiCadRoutingTools (KRT) fork. These checks need no KRT: which
copy runs, that the environment names the tree, that one file alone imports KRT, and
that a tree which does not fit is refused with a reason. The tools' own behaviour on
real boards is in ``test_krt_tools_boards_908.py``.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.route.autorouter import krt_tools
from silkrein.route.autorouter import routability_krt_install as install

from kicad_mcp.autorouter import fanout_prepass, krt_deps
from kicad_mcp.autorouter import routability as r
from tests.util.product_tree import product_files

pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")

FOLDER = Path(krt_tools.__file__).resolve().parent
SCRIPTS = sorted(p for p in product_files("autorouter/krt_tools").values()
                 if p.name != "__init__.py")


def _tree(tmp_path: Path, *, own_copies: str | None = None) -> Path:
    """A stub KRT checkout; ``own_copies`` says where it carries the tools itself."""
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "rust_router/grid_router.so").write_text("")
    (d / "route.py").write_text("# stub\n")
    if own_copies is not None:
        (d / own_copies).mkdir(exist_ok=True)
        for name in krt_tools.TOOLS:
            (d / own_copies / name).write_text("raise SystemExit('the tree won')\n")
    return d


def _board(tmp_path: Path) -> Path:
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    return src


# --- which copy runs ---------------------------------------------------------

@pytest.mark.parametrize("own_copies", [None, ".", "py_tools"])
@pytest.mark.parametrize("name", krt_tools.TOOLS)
def test_silkreins_copy_runs_whatever_the_tree_carries(tmp_path, own_copies, name):
    tree = _tree(tmp_path, own_copies=own_copies)
    ours = FOLDER / name
    assert ours.is_file()
    assert install._resolve_script(tree, name) == ours
    assert fanout_prepass._resolve_script(tree, name) == ours
    assert r.KiCadRoutingToolsBackend(krt_dir=tree, python=sys.executable
                                      ).script(name) == ours


def test_a_tool_that_is_not_ours_still_comes_from_the_tree(tmp_path):
    tree = _tree(tmp_path)
    assert install._resolve_script(tree, "route.py") == tree / "route.py"
    assert install._resolve_script(tree, "no_such_tool.py") is None
    # The helpers are not tools: nobody may start them by name.
    assert krt_tools.tool_path("orphan_model.py") is None


def test_no_checkout_means_no_tool():
    """Ours need KRT's engine, so without a checkout there is nothing to run."""
    assert install._resolve_script(None, "stitch_planes.py") is None


# --- the tree is named to the tool -------------------------------------------

def _record(monkeypatch, stdout: str = "") -> list:
    seen: list = []

    def fake_run(cmd, **kw):
        seen.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")
    monkeypatch.setattr(r.subprocess, "run", fake_run)
    return seen


@pytest.mark.parametrize("call", ["stitch_planes", "prune_orphan_stubs"])
def test_the_backend_names_its_own_tree(tmp_path, monkeypatch, call):
    """The backend's tree, not the one the server's environment happens to name."""
    monkeypatch.setenv(krt_tools.TREE_ENV, "/somewhere/else")
    tree = _tree(tmp_path)
    backend = r.KiCadRoutingToolsBackend(krt_dir=tree, python=sys.executable)
    seen = _record(monkeypatch)
    getattr(backend, call)(_board(tmp_path), tmp_path / "out.kicad_pcb")
    (cmd, kw), = seen
    assert Path(cmd[1]).parent == FOLDER
    assert kw["env"][krt_tools.TREE_ENV] == str(tree.resolve())


def test_the_fanout_pre_pass_names_its_tree(tmp_path, monkeypatch):
    monkeypatch.delenv(krt_tools.TREE_ENV, raising=False)
    tree = _tree(tmp_path)
    seen = _record(monkeypatch)
    fanout_prepass.generate_fanout(_board(tmp_path), krt_dir=tree,
                                   krt_python=sys.executable)
    (cmd, kw), = seen
    assert Path(cmd[1]) == FOLDER / "qfp_dogbone_fanout.py"
    assert kw["env"][krt_tools.TREE_ENV] == str(tree.resolve())


# --- one file imports KRT ----------------------------------------------------

def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out.add((node.module or "").split(".")[0])
    return out


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_the_scripts_import_only_python_and_each_other(path):
    """KRT comes in through ``krt_adapter`` by name, so no KRT module may appear in an
    import. ``silkrein`` may not either: KRT's Python does not have it."""
    siblings = {p.stem for p in SCRIPTS}
    assert _imports(path) <= set(sys.stdlib_module_names) | siblings


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_every_name_taken_from_krt_is_in_the_list(path):
    """``krt.<name>`` in a tool is either the adapter's own or in ``NEEDS``."""
    adapter = ast.parse((FOLDER / "krt_adapter.py").read_text())
    own = {n.name for n in adapter.body if isinstance(n, ast.FunctionDef | ast.ClassDef)}
    needs = next(n.value for n in adapter.body if isinstance(n, ast.AnnAssign)
                 and n.target.id == "NEEDS")
    listed = {ast.literal_eval(k) for k in needs.keys}
    used = {n.attr for n in ast.walk(ast.parse(path.read_text()))
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id == "krt"}
    assert used <= own | listed


# --- a tree that does not fit ------------------------------------------------

def _run(tool: str, *args, tree: Path | str | None):
    env = {} if tree is None else {krt_tools.TREE_ENV: str(tree)}
    return subprocess.run([sys.executable, str(FOLDER / tool), *map(str, args)],
                          capture_output=True, text=True, env=env, timeout=60,
                          check=False)


@pytest.mark.parametrize("tool", krt_tools.TOOLS)
def test_a_tool_without_a_tree_says_so_in_one_line(tmp_path, tool):
    proc = _run(tool, _board(tmp_path), tmp_path / "out.kicad_pcb", tree=None)
    assert proc.returncode == 3
    assert proc.stderr.splitlines() == [
        f"{tool}: set {krt_tools.TREE_ENV} to a KiCadRoutingTools checkout"]
    assert not (tmp_path / "out.kicad_pcb").exists()


@pytest.mark.parametrize("tool", krt_tools.TOOLS)
def test_a_folder_that_is_not_krt_is_named(tmp_path, tool):
    proc = _run(tool, _board(tmp_path), tmp_path / "out.kicad_pcb", tree=tmp_path)
    assert proc.returncode == 3
    assert "not a KiCadRoutingTools checkout" in proc.stderr
    assert len(proc.stderr.splitlines()) == 1


_PARSER = ("def parse_kicad_pcb(path):\n"
           "    raise SystemExit('the tool went on')\n"
           "class Via:\n    pass\nclass Segment:\n    pass\n")


def _engine(tmp_path: Path, check_connected: str) -> Path:
    """A stub engine whose ``check_connected`` is the given text."""
    tree = _tree(tmp_path)
    (tree / "VERSION").write_text("9.9.9\n")
    (tree / "py_router").mkdir()
    (tree / "py_router/kicad_parser.py").write_text(_PARSER)
    (tree / "py_router/check_connected.py").write_text(check_connected)
    return tree


@pytest.mark.parametrize(("text", "why"), [
    ("", "check_connected.check_net_connectivity is missing"),
    ("def check_net_connectivity(pcb):\n    pass\n",
     "check_connected.check_net_connectivity takes other arguments now"),
    ("import a_module_that_is_not_there\n",
     "check_connected.check_net_connectivity cannot be imported"),
])
def test_a_krt_that_changed_is_refused_by_name(tmp_path, monkeypatch, text, why):
    """The reason reaches the caller of the backend, and no board is written."""
    tree = _engine(tmp_path, text)
    backend = r.KiCadRoutingToolsBackend(krt_dir=tree, python=sys.executable)
    monkeypatch.setattr(krt_deps, "_krt_deps_problem", lambda *a, **k: "")
    out = tmp_path / "out.kicad_pcb"
    res = backend.prune_orphan_stubs(_board(tmp_path), out)
    assert not res.ok
    assert "KiCadRoutingTools 9.9.9 does not fit this tool" in res.reason
    assert why in res.reason
    assert not out.exists()


def test_the_fanout_reports_why_the_tree_was_refused(tmp_path):
    tree = _engine(tmp_path, "")
    (tree / "py_router/kicad_parser.py").write_text("")
    res = fanout_prepass.generate_fanout(_board(tmp_path), krt_dir=tree,
                                         krt_python=sys.executable)
    assert not res.ok
    assert "kicad_parser.parse_kicad_pcb is missing" in res.reason


# --- geometry ----------------------------------------------------------------

@pytest.fixture(scope="module")
def geo():
    """``copper_geometry`` the way the tools see it, as a module with no package."""
    spec = importlib.util.spec_from_file_location("copper_geometry_908",
                                                  FOLDER / "copper_geometry.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_distance_to_a_rounded_pad(geo):
    d = geo.point_to_rect_distance
    assert d(0.9, 0.4, 0, 0, 1, 0.5) == 0                       # inside
    assert d(3, 0, 0, 0, 1, 0.5) == pytest.approx(2)            # beside
    assert d(4, 4.5, 0, 0, 1, 0.5) == pytest.approx(5)          # past a square corner
    # the same corner rounded by 0.5: its circle is around (0.5, 0)
    assert d(3.5, 4, 0, 0, 1, 0.5, 0.5) == pytest.approx(5 - 0.5)


def test_points_on_shapes(geo):
    square = [(0, 0), (2, 0), (2, 2), (0, 2)]
    assert geo.point_in_polygon(1, 1, square)
    assert not geo.point_in_polygon(3, 1, square)
    assert not geo.point_in_polygon(0, 0, square[:2])
    on = geo.point_on_segment
    assert on(1, 0.01, 0, 0, 2, 0, 0.02)
    assert not on(1, 0.03, 0, 0, 2, 0, 0.02)
    assert not on(2.03, 0, 0, 0, 2, 0, 0.02)
    assert on(0.01, 0, 0, 0, 0, 0, 0.02)                        # a point


def test_pad_layers_are_written_out(geo):
    copper = ["F.Cu", "In1.Cu", "B.Cu"]
    assert geo.expand_pad_layers(["*.Cu", "*.Mask"], copper) == set(copper)
    assert geo.expand_pad_layers(["F&B.Cu"], copper) == {"F.Cu", "B.Cu"}
    assert geo.expand_pad_layers(["F.Cu", "F.Paste"], copper) == {"F.Cu"}


def _pad(x, number, side=0.5):
    return SimpleNamespace(size_x=1.5, size_y=side, component_ref="U1",
                           pad_number=number, global_x=x, global_y=0.0)


def test_fine_pitch(geo):
    def fine(pitch, side=0.5):
        a, b = _pad(0, "1", side), _pad(pitch, "2")
        return geo.pad_is_fine_pitch(
            a, SimpleNamespace(footprints={"U1": SimpleNamespace(pads=[a, b])}))
    assert fine(0.65)
    assert not fine(0.8)
    assert fine(0.8, side=0.3)


def test_the_name_of_a_joined_group_is_the_larger_ones(geo):
    """The prune tool looks at the member :meth:`find` returns, so it may not depend
    on anything but the order of the joins."""
    sets = geo.DisjointSets()
    sets.union("a", "b")
    assert sets.find("b") == "a"
    sets.union("c", "a")                                        # c alone joins a's
    assert sets.find("c") == "a"
    sets.union("d", "e")
    sets.union("d", "a")                                        # equal: the first wins
    assert {sets.find(x) for x in "abcde"} == {"d"}


@pytest.mark.parametrize(("text", "rules"), [
    (json.dumps({"board": {"design_settings": {"rules": {
        "min_via_diameter": 0.6, "note": "x"}}}}), {"min_via_diameter": 0.6}),
    ('{"board": null}', {}), ("not json", {}), (None, {})])
def test_board_rules(geo, tmp_path, text, rules):
    pcb = _board(tmp_path)
    if text is not None:
        pcb.with_suffix(".kicad_pro").write_text(text)
    got = geo.board_rules(str(pcb))
    assert got == rules
    assert all(math.isfinite(v) for v in got.values())


# --- removing tracks from the file ---------------------------------------------

def test_a_bracket_in_a_net_name_ends_no_block(monkeypatch):
    """A net named ``SENSE(`` took the rest of the board with its stub."""
    monkeypatch.syspath_prepend(str(FOLDER))
    spec = importlib.util.spec_from_file_location("prune_908", FOLDER / "prune_orphan_stubs.py")
    prune = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prune)

    def seg(net, uid):
        return f'\t(segment (width 0.2) (net "{net}")\n\t\t(uuid "{uid}"))\n'
    note = '\t(gr_text "a (segment \\" of (text" (uuid "t"))\n'
    head, tail = '(kicad_pcb\n' + note, '\t(via (uuid "v"))\n)\n'
    a, b, c = seg("SENSE(", "a"), seg("B)", "b"), seg("C", "c")
    for gone, kept in (({"a"}, b + c), ({"b"}, a + c), ({"a", "c"}, b)):
        assert prune.remove_segments_by_uuid(head + a + b + c + tail, gone) == (
            head + kept + tail, len(gone))
    with pytest.raises(ValueError, match="never closed"):
        prune.remove_segments_by_uuid(head + '(segment (net "X") (uuid "a")', {"a"})


# --- packaging ---------------------------------------------------------------

#: Written out in full: a change to one of these files picks its tests by this name
#: (``.github/ci_affected.py``), since nothing imports them as modules.
MODULES = ("silkrein.route.autorouter.krt_tools.stitch_planes",
           "silkrein.route.autorouter.krt_tools.plane_escape",
           "silkrein.route.autorouter.krt_tools.prune_orphan_stubs",
           "silkrein.route.autorouter.krt_tools.qfp_dogbone_fanout",
           "silkrein.route.autorouter.krt_tools.orphan_model",
           "silkrein.route.autorouter.krt_tools.krt_adapter",
           "silkrein.route.autorouter.krt_tools.copper_geometry")


def test_every_script_is_a_module_of_the_package():
    """The wheel takes the modules of the package, so a script found as one is in it."""
    assert {importlib.util.find_spec(name).origin for name in MODULES} == {
        str(p) for p in SCRIPTS}
