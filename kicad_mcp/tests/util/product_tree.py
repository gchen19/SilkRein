"""Where product source lives, for tests that scan it (SR-3087, epic SR-3084).

A test that sweeps the product package as TEXT (``rglob("*.py")`` for a call
shape, a ledger of who may name a symbol) used to walk ``kicad_mcp/kicad_mcp``.
SR-3084 moves code into ``packages/silkroute-*/src/silkroute/*`` and leaves an
alias at the old path, so a sweep of the old directory would read the alias,
find nothing, and pass. These helpers ask ``.github/product_tree.py``, the one
answer every gate uses; ``tests/test_product_tree_3087.py`` fails a new sweep that
walks the old directory by hand.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
_SCRIPT = REPO / ".github" / "product_tree.py"


def _load():
    mod = sys.modules.get("_product_tree_script")
    if mod is None:
        spec = importlib.util.spec_from_file_location("_product_tree_script", _SCRIPT)
        assert spec and spec.loader, _SCRIPT
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    return mod


def product_files(sub: str = "", *, pattern: str = "*.py",
                  recursive: bool = True) -> dict[str, Path]:
    """``{path below sub: file}`` for the product tree in every root.

    Keys are the paths the legacy package used (a moved file keeps its path
    below its root), so a ledger keyed ``"authoring/x.py"`` keeps its keys.
    """
    return _load().merged(REPO, sub, pattern=pattern, recursive=recursive)
