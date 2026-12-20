"""#367 — plan a circuit spec: write the build's own sheets, clusters, net styles (and,
with ``--seed-poses``, seed poses) into the fields the author left empty.

    python kicad_mcp/scripts/plan_spec.py SPEC.json -o OUT.json [--seed-poses] [--infer-clusters]

Writes the planned spec to OUT.json and prints
``silkroute.authoring.authoring.spec_plan.plan_spec`` 's report as JSON; exits 1 when
the spec does not parse. Run ``check_spec.py OUT.json`` on the result.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Run from anywhere: put this checkout's kicad_mcp first, whose import puts the
# packages/*/src trees on the path (SR-3087).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import kicad_mcp  # noqa: E402, F401
from silkroute.authoring.authoring.spec_plan import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
