"""kicad_mcp — the legacy package of SilkRoute, shrinking into ``silkroute.*`` (SR-3084)."""


def _put_packages_on_path() -> None:
    """Make the ``silkroute-*`` packages beside this checkout importable (SR-3087).

    A module moved into ``packages/silkroute-<name>/src/silkroute/<name>/``
    leaves an alias at its old ``kicad_mcp`` path that imports it from there.
    ``uv sync --all-packages`` installs those packages; the
    ``pip install -e kicad_mcp`` recipe (CI's) does not, and an editable
    install from another checkout would hand back *that* checkout's code. So
    in a source tree the ``packages/*/src`` next to this ``kicad_mcp`` go first
    on ``sys.path``. Each holds only ``silkroute/``, so nothing else is
    shadowed. An installed wheel has no ``packages/`` and is left alone.
    """
    import sys
    from pathlib import Path

    pkgs = Path(__file__).resolve().parents[2] / "packages"
    if not pkgs.is_dir():
        return
    srcs = [str(p) for p in sorted(pkgs.glob("*/src")) if (p / "silkroute").is_dir()]
    sys.path[:0] = [s for s in srcs if s not in sys.path]


def _mirror_package(name: str, impl: str) -> None:
    """Make the legacy package ``name`` forward its writes to ``impl`` (SR-3092).

    A legacy package left behind by a move re-exports the moved package's
    names. Moved code reads those names from the moved package, so a
    monkeypatch of the legacy name would reach nothing. After this call,
    setting or deleting a name on the legacy package does the same on the
    moved one. A module value is not copied: importing a legacy submodule
    binds it here, and that must not replace a name of the moved package.
    """
    import importlib
    import sys
    import types

    target = importlib.import_module(impl)

    class _Mirror(types.ModuleType):
        def __setattr__(self, key, value):
            super().__setattr__(key, value)
            if not key.startswith("__") and not isinstance(value, types.ModuleType):
                setattr(target, key, value)

        def __delattr__(self, key):
            super().__delattr__(key)
            if not key.startswith("__") and hasattr(target, key):
                delattr(target, key)

    sys.modules[name].__class__ = _Mirror


_put_packages_on_path()

from .cli import CliResult, KiCadCli  # noqa: E402 — after the path setup above
from .drc import DetachedBoardError, run_drc  # noqa: E402
from .schematic import describe_project  # noqa: E402

__all__ = ["CliResult", "DetachedBoardError", "KiCadCli", "describe_project",
           "run_drc"]
