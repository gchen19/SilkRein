"""Phase 0a — emit one corpus fixture via the sch_gd path to a file.

Companion to ``test_sch_gd_determinism.py``'s cross-process smoke. Run with a
pinned/random ``PYTHONHASHSEED`` (the seed only takes effect at interpreter
start). Leading underscore keeps pytest from collecting it.

Usage: python tests/_emit_sch_gd_subprocess.py <fixture> <out.kicad_sch>
"""
import json
import sys
from pathlib import Path

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.serialize import serialize

_FIXTURES = Path(__file__).parent / "datasets" / "hand_authored_references"


def main() -> None:
    fixture, out = sys.argv[1], Path(sys.argv[2])
    spec = json.loads((_FIXTURES / fixture / "spec.json").read_text())
    r = _run_once(spec)   # fixed-combo {} default path (exercises wire_hygiene)
    out.write_text(serialize(r.geometry, r.parts, r.catalog,
                             center_on_page=True, relocate_crossing_stubs=True))


if __name__ == "__main__":
    main()
