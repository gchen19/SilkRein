"""Every module moved into a ``silkrein-*`` package keeps its old name (SR-3087).

A move leaves an alias at the legacy ``kicad_mcp`` path whose first line names
the new home (``# silkrein: alias of silkrein.core.erc_severity``). Until
#638 removes the aliases, both names must be one module object, so a monkeypatch through either
reaches the code, and the alias must not carry code of its own. These checks
read the tree, so each later move is covered without touching this file.
"""
from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest

from tests.util.product_tree import REPO, _load

pt = _load()

LEGACY = REPO / pt.LEGACY_REL


def _aliases() -> list[tuple[str, str, Path]]:
    out = []
    for root, p in pt.iter_py(REPO):
        if root.package is not None:
            continue
        target = pt.alias_target(p)
        if target is not None:
            rel = p.relative_to(LEGACY).with_suffix("")
            parts = list(rel.parts[:-1] if rel.name == "__init__" else rel.parts)
            out.append((".".join(["kicad_mcp", *parts]), target, p))
    return out


ALIASES = _aliases()


def test_the_pilot_moves_are_aliased():
    names = {legacy for legacy, _, _ in ALIASES}
    assert {"kicad_mcp.erc_severity", "kicad_mcp.authoring.ratings"} <= names


@pytest.mark.parametrize(("legacy", "target", "path"), ALIASES,
                         ids=[a[0] for a in ALIASES])
def test_the_old_name_is_the_moved_module(legacy, target, path):
    old = importlib.import_module(legacy)
    new = importlib.import_module(target)
    assert old is new
    # the code is read from the package, not from the alias
    assert Path(new.__file__).resolve().is_relative_to((REPO / pt.PACKAGES_REL).resolve())
    # it kept its path below the root, so the marker and the path agree
    root, rel = pt.root_of_name(pt.repo_rel(Path(new.__file__), REPO))
    assert rel == path.relative_to(LEGACY).as_posix()
    assert target == ".".join([root, *Path(rel).with_suffix("").parts])
    # ``from kicad_mcp.x import y`` lands on the parent package attribute too,
    # unless the package re-exports a same-named name from the module
    # (``from .annotate import annotate``), which binds over the submodule
    # exactly as it did before the move (SR-3141)
    parent, _, child = legacy.rpartition(".")
    attr = getattr(importlib.import_module(parent), child)
    assert attr is new or (hasattr(new, child) and attr is getattr(new, child)), (legacy, attr)


@pytest.mark.parametrize(("legacy", "target", "path"), ALIASES,
                         ids=[a[0] for a in ALIASES])
def test_an_alias_carries_no_code(legacy, target, path):
    body = [ln for ln in path.read_text().splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]
    allowed = ('"""', "import sys", "from silkrein", "sys.modules[__name__] = _impl",
               # when the package re-exports a same-named function over the
               # submodule, the alias reads the module back from sys.modules (SR-3092)
               'sys.modules[__name__] = sys.modules["silkrein.')
    code = [ln for ln in body if not ln.startswith(allowed)]
    # a docstring's inner lines are prose; anything that defines or assigns is code
    assert not [ln for ln in code if ln.startswith(("def ", "class ", "@"))
                or (" = " in ln and not ln.startswith(" "))], path


def test_moved_code_imports_without_the_packages_installed(tmp_path):
    """The ``pip install -e kicad_mcp`` recipe CI uses does not install the
    ``silkrein-*`` packages: importing ``kicad_mcp`` must put the ones beside
    it on ``sys.path`` — and this checkout's, not another one's."""
    code = (
        "import sys\n"
        "sys.path = [p for p in sys.path if 'packages' not in p]\n"
        f"sys.path.insert(0, {str(REPO / 'kicad_mcp')!r})\n"
        "import importlib.util\n"
        "assert importlib.util.find_spec('silkrein') is None, 'silkrein already on the path'\n"
        "import kicad_mcp.erc_severity as m\n"
        "print(m.__name__, m.__file__)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], cwd=tmp_path,
                       capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL, check=False)
    assert r.returncode == 0, r.stderr
    name, file = r.stdout.split()
    assert name == "silkrein.core.erc_severity"
    assert Path(file).resolve().is_relative_to(REPO.resolve())
