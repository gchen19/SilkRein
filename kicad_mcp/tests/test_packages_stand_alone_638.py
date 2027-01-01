"""The ``silkrein-*`` packages install and run without ``kicad_mcp`` (#638).

Every test venv has ``kicad_mcp`` installed, and its dependency list covers for a
package that forgot to declare something. These checks read the source and the
``pyproject.toml`` files instead. ``.github/check_standalone_install.py`` is the
end-to-end half: it starts the server from the built wheels alone.
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys

import pytest
import tomllib

from tests.util.product_tree import REPO, _load

PACKAGES = sorted(p.parent for p in REPO.glob("packages/*/pyproject.toml"))
IDS = [p.name for p in PACKAGES]


def _sources() -> dict[str, list]:
    """``{package directory name: its .py files}``, from the gates' own tree walk."""
    out: dict[str, list] = {name: [] for name in IDS}
    for _root, path in _load().iter_py(REPO):
        parts = path.relative_to(REPO).parts
        if parts[0] == "packages":
            out[parts[1]].append(path)
    return out


SOURCES = _sources()

#: import name -> distribution, where they differ
DIST = {"yaml": "pyyaml", "PIL": "pillow", "kipy": "kicad-python"}

#: Imported only where a fallback exists, and not installable as a plain
#: dependency: KiCad's own Python, solver bindings built from source, a private parser.
#: ``trouting`` is imported by ``trouting_launch.py`` alone, a script that Trouting's
#: own Python runs (#143).
EXTERNAL = {"pcbnew", "CSXCAD", "openEMS", "emerge", "kicad_parser", "trouting"}

#: Module-level imports of an extra: debug overlays that nothing else imports.
DEBUG_ONLY = {"silkrein-schematic": {"pillow"}}

#: What the bundle brings for a package below it, where it is an extra: a plain install of
#: ``silkrein`` crops its renders (#1295, the owner's decision on #1004).
BROUGHT = {"silkrein": {"pillow"}}


def _project(path) -> dict:
    return tomllib.loads((path / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def _name(req: str) -> str:
    return re.match(r"[A-Za-z0-9_.-]+", req)[0].lower()


def _third_party(package) -> tuple[set[str], set[str]]:
    """``(module level, anywhere)`` distributions the package's source imports."""
    top, anywhere = set(), set()
    local: set[str] = set()

    def walk(node, deferred):
        for child in ast.iter_child_nodes(node):
            names = []
            if isinstance(child, ast.Import):
                names = [a.name for a in child.names]
            elif isinstance(child, ast.ImportFrom) and not child.level:
                names = [child.module]
            for name in {n.split(".")[0] for n in names}:
                if name in sys.stdlib_module_names or name in {"silkrein", *EXTERNAL, *local}:
                    continue
                dist = DIST.get(name, name).lower()
                anywhere.add(dist)
                if not deferred:
                    top.add(dist)
            typing_only = (isinstance(child, ast.If)
                           and ast.unparse(child.test).endswith("TYPE_CHECKING"))
            walk(child, deferred or typing_only or isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Try)))

    assert SOURCES[package.name], package
    for path in SOURCES[package.name]:
        # Scripts run by KRT's Python: they import the files beside them by name (#908).
        local = ({p.stem for p in SOURCES[package.name] if p.parent == path.parent}
                 if path.parent.name == "krt_tools" else set())
        walk(ast.parse(path.read_text(encoding="utf-8")), False)
    return top, anywhere


@pytest.mark.parametrize("package", PACKAGES, ids=IDS)
def test_a_package_declares_what_it_imports(package):
    project = _project(package)
    required = {_name(r) for r in project["dependencies"]}
    optional = {_name(r) for reqs in project.get("optional-dependencies", {}).values()
                for r in reqs}
    top, anywhere = _third_party(package)
    assert top - required - DEBUG_ONLY.get(package.name, set()) == set()
    assert anywhere - required - optional == set()
    # and nothing it does not import
    declared = {r for r in required | optional if not r.startswith("silkrein")}
    assert declared - anywhere == BROUGHT.get(package.name, set())


def test_a_plain_install_can_crop_a_render():
    """``silkrein`` alone brings Pillow, with the bound of the package that imports it."""
    core = _project(REPO / "packages/silkrein-core")["optional-dependencies"]["plot"]
    assert set(core) <= set(_project(REPO / "packages/silkrein")["dependencies"])
    lock = tomllib.loads((REPO / "uv.lock").read_text(encoding="utf-8"))
    [bundle] = [p for p in lock["package"] if p["name"] == "silkrein"]
    assert "pillow" in {d["name"] for d in bundle["dependencies"]}


def test_the_bundle_offers_every_package_extra():
    offered = {(m[1], m[2]) for reqs in
               _project(REPO / "packages/silkrein")["optional-dependencies"].values()
               for r in reqs if (m := re.fullmatch(r"(silkrein-\w+)\[(\w+)\]", r))}
    theirs = {(p.name, extra) for p in PACKAGES if p.name != "silkrein"
              for extra in _project(p).get("optional-dependencies", {})}
    assert offered == theirs


def test_one_bound_per_dependency():
    """``kicad_mcp`` repeats the list while its install route exists; a bound
    changed in one place only would resolve differently in the two installs."""
    bounds: dict[str, dict[str, set[str]]] = {}
    for path in [*PACKAGES, REPO / "kicad_mcp"]:
        project = _project(path)
        extras = project.get("optional-dependencies", {})
        for req in [*project["dependencies"], *(r for reqs in extras.values() for r in reqs)]:
            if not req.startswith("silkrein"):
                bounds.setdefault(_name(req), {}).setdefault(
                    req[len(_name(req)):], set()).add(path.name)
    assert {n: b for n, b in bounds.items() if len(b) > 1} == {}
    legacy = {_name(r) for r in _project(REPO / "kicad_mcp")["dependencies"]}
    needed = {_name(r) for p in PACKAGES for r in _project(p)["dependencies"]
              if not r.startswith("silkrein")}
    # pydantic arrives with mcp, which requires it
    assert needed - legacy == {"pydantic"}


def test_the_bundle_defines_the_command():
    assert _project(REPO / "packages/silkrein")["scripts"] == {
        "silkrein": "silkrein.server.command:main"}


def test_the_pip_list_names_every_package():
    lines = (REPO / "packages/editable.txt").read_text(encoding="utf-8").splitlines()
    assert [ln for ln in lines if ln and not ln.startswith("#")] == [
        f"-e ./packages/{name}" for name in IDS]


SRC = [str(p / "src") for p in PACKAGES]


@pytest.mark.parametrize(("setup", "expected"), [
    ("", "python -m silkrein.parts.threed"),
    ("import kicad_mcp;", "python -m kicad_mcp.threed"),
], ids=["packages", "legacy install"])
def test_a_printed_command_runs_in_this_install(setup, expected):
    """A ``pip install -e kicad_mcp`` venv cannot run ``python -m silkrein.…``."""
    code = (f"import sys; sys.path[:0] = {[*SRC, str(REPO / 'kicad_mcp')]!r}; {setup}"
            "from silkrein.core.module_command import python_m;"
            "print(python_m('silkrein.parts.threed'))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True, timeout=120).stdout
    assert out.strip() == expected


def test_every_printed_module_exists_under_both_names():
    """``python_m`` derives the old name from the new one, so both must be there."""
    calls = set()
    for path in (p for paths in SOURCES.values() for p in paths):
        calls |= set(re.findall(r"""python_m\(["']([\w.]+)["']\)""",
                                path.read_text(encoding="utf-8")))
    assert len(calls) >= 8
    for module in calls:
        _, package, rest = module.split(".", 2)
        rel = rest.replace(".", "/")
        new = REPO / f"packages/silkrein-{package}/src/silkrein/{package}/{rel}"
        old = REPO / f"kicad_mcp/kicad_mcp/{rel}"
        for base in (new, old):
            assert base.with_suffix(".py").is_file() or (base / "__main__.py").is_file(), base
