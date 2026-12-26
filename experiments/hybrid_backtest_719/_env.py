"""Shared set-up for the #719 backtest scripts.

The rule layout lives only on the unmerged #366 branch, so every script runs against a checkout of
that branch, named by ``$RULE_TREE`` (the repository root of the checkout). ``$EXTRA_SITE`` may name
a directory of packages that the shared environment lacks (pyarrow, fsspec, aiohttp for the
corpus scan and fetch); it is appended to ``sys.path``, so it never shadows the environment.
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def rule_tree() -> Path:
    tree = Path(os.environ["RULE_TREE"]).resolve()
    if not (tree / "experiments" / "open_schematics_366" / "corpus.py").is_file():
        sys.exit(f"RULE_TREE is not a checkout of the #366 branch: {tree}")
    return tree


def setup() -> Path:
    """Put the #366 checkout's package and experiment folders on the path; return its root."""
    tree = rule_tree()
    sys.path.insert(0, str(tree / "kicad_mcp"))
    for sub in ("experiments/open_schematics_366", "experiments/rule_layout"):
        sys.path.insert(0, str(tree / sub))
    if extra := os.environ.get("EXTRA_SITE"):
        sys.path.append(extra)
    # kicad_mcp first, so silkrein.* resolves inside the checkout (an import sorter must not swap
    # these two, hence import_module)
    importlib.import_module("kicad_mcp")
    rl = importlib.import_module("silkrein.schematic.authoring.rule_layout")
    if not Path(rl.__file__).resolve().is_relative_to(tree):
        sys.exit(f"silkrein resolved outside RULE_TREE: {rl.__file__}")
    return tree
