"""#93 — the open-lanes skip of an earlier search's first-round refusals is ON by
default, and ``SILKROUTE_93_SKIP_PRIOR=0`` restores the old search."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

_PROBE = ("import kicad_mcp\n"
          "from silkroute.schematic.authoring.sch_gd import open_lanes\n"
          "print(open_lanes.SKIP_PRIOR_REFUSED)\n")


@pytest.mark.parametrize(("value", "expected"),
                         [(None, "True"), ("1", "True"), ("0", "False")])
def test_skip_prior_default_and_opt_out(value, expected):
    env = {k: v for k, v in os.environ.items() if k != "SILKROUTE_93_SKIP_PRIOR"}
    if value is not None:
        env["SILKROUTE_93_SKIP_PRIOR"] = value
    out = subprocess.run([sys.executable, "-c", _PROBE], env=env, capture_output=True,
                         text=True, check=True, timeout=300)
    assert out.stdout.strip().splitlines()[-1] == expected

