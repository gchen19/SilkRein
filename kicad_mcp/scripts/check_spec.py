"""#366 — check circuit spec JSON files without building them.

    python kicad_mcp/scripts/check_spec.py SPEC.json [MORE.json ...]

Prints ``silkroute.authoring.authoring.spec_check.check_spec`` 's result as JSON (a
list for several files) and exits 1 when any spec has an ``error`` finding. Read-only:
no KiCad process, no file written.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Run from anywhere: put this checkout's kicad_mcp first, whose import puts the
# packages/*/src trees on the path (SR-3087).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import kicad_mcp  # noqa: E402, F401
from silkroute.authoring.authoring.spec_check import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
