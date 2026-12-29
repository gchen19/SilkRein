"""Run with KiCad's own python: ``{ref: value}`` of BOARD, as JSON."""

import json
import sys

import pcbnew

print(
    json.dumps(
        {f.GetReference(): f.GetValue() for f in pcbnew.LoadBoard(sys.argv[1]).GetFootprints()}
    )
)
