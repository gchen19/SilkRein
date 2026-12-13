"""SR-3087: the test bootstrap makes the moved ``silkroute.*`` modules importable.

The xdist controller never runs a test, so nothing imports ``kicad_mcp`` there
unless ``conftest.py`` does. It still rebuilds every warning a worker sends by
importing the warning class's module; once ``BuiltinDesignRulesWarning`` moved
to ``silkroute.core.drc`` that import failed under CI's ``pip install -e
kicad_mcp`` venv (no ``silkroute-*`` installed) and the whole run died with
INTERNALERROR. This loads ``conftest.py`` in a fresh interpreter with the
packages taken off ``sys.path``, the way that venv has it, and imports the
warning's module.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_TESTS = Path(__file__).resolve().parent
_PACKAGES = _TESTS.parents[1] / "packages"

_PROBE = r"""
import importlib.util, sys
sys.path[:] = [p for p in sys.path if "/packages/" not in p.replace("\\", "/")]
assert importlib.util.find_spec("silkroute") is None, "packages still on the path"
spec = importlib.util.spec_from_file_location("_conftest_probe", sys.argv[1])
spec.loader.exec_module(importlib.util.module_from_spec(spec))
import silkroute.core.drc as drc
print(drc.BuiltinDesignRulesWarning.__module__)
print(drc.__file__)
"""


def test_conftest_makes_moved_warning_module_importable():
    # Drop installed copies of the workspace packages so the probe sees CI's
    # venv; the probe also strips any ``packages/`` entry still on the path.
    out = subprocess.run(
        [sys.executable, "-c", _PROBE, str(_TESTS / "conftest.py")],
        capture_output=True, text=True, cwd=_TESTS.parent, timeout=120,
        check=False,
    )
    assert out.returncode == 0, out.stderr[-3000:]
    module, path = out.stdout.split()[-2:]
    assert module == "silkroute.core.drc"
    assert Path(path).resolve().is_relative_to(_PACKAGES.resolve())
