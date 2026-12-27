#!/usr/bin/env python3
"""Say whether a pull request must run the live routing tests (#1008).

    ci_routing_pr.py BASE HEAD      # prints ``true`` or ``false``

Only the ``routing-pr`` job of ci.yml has KiCadRoutingTools (KRT), so the other pull request
jobs skip each test that routes with it. The job holds one of 20 shared runners (#306), so it
starts only for a diff that can change what a router does or what a tool says about it:

* ``silkrein-route``, the KRT pin and its patches included, but not its documents;
* a server module with a routing tool in it: one under ``@records.routes``, read from the
  source, so a new module counts without an entry here;
* what sets the job up, and the tests the job runs (``ROUTING_PR`` in ``ci_shards.py``).

Everything else that a router depends on (the board parser, the DRC wrapper) waits for the
nightly ``routing`` lane. Stdlib only: ci.yml's plan job installs nothing.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ci_affected  # noqa: E402
import ci_shards  # noqa: E402

ROOT = HERE.parent
ROUTER = re.compile(
    r"packages/silkrein-route/(?!.*\.md$)|references/KiCadRoutingTools$|\.gitmodules$")
SERVER = "packages/silkrein/src/silkrein/server/"
SETUP = frozenset({
    ".github/workflows/ci.yml", ".github/ci_routing_pr.py", ".github/ci_shards.py",
    ".github/assert_krt_version.py", ".github/provision_freerouting.py",
    ".github/actions/setup-krt/action.yml", ".github/actions/hosted-env/action.yml",
    ".github/actions/run-shard/action.yml", "kicad_mcp/tests/conftest.py",
})


def has_routing_tool(path: str) -> bool:
    """Is ``path`` a server module with a tool under ``@records.routes``? A module the pull
    request deletes is not there to read, and counts."""
    if not (path.startswith(SERVER) and path.endswith(".py")):
        return False
    source = ROOT / path
    return not source.is_file() or "@records.routes" in source.read_text(encoding="utf-8")


def why(files: list[str]) -> str | None:
    """The first changed file that calls for the live routing tests, or None."""
    tests = {f"kicad_mcp/{n.split('::', 1)[0]}" for n in ci_shards.ROUTING_PR}
    return next((f for f in files if ROUTER.match(f) or f in SETUP or f in tests
                 or has_routing_tool(f)), None)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    reason = why(ci_affected.changed_files(*sys.argv[1:]))
    print(f"live routing tests: {reason or 'no file in this diff needs them'}", file=sys.stderr)
    print("true" if reason else "false")
