"""Fetch the DEV half of the #366 corpus (never the test half): ``python fetch_dev.py DIR``."""
from __future__ import annotations

import sys
from pathlib import Path

import _env

_env.setup()
import corpus

if __name__ == "__main__":
    corpus.fetch(Path(sys.argv[1]), "dev")
