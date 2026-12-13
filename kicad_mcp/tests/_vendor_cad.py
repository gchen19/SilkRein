"""Vendor CAD downloads (Ultra Librarian, TE, Amphenol) are not redistributed
in the public repository, so a test that reads one skips there instead of
failing. In a checkout that has them, the tests run as before."""
from __future__ import annotations

from pathlib import Path

import pytest

REASON = "vendor CAD download not in this checkout (not redistributed publicly)"


def require(*paths: Path) -> None:
    """Skip the calling test unless every path exists."""
    missing = [p.name for p in paths if not p.exists()]
    if missing:
        pytest.skip(f"{REASON}: {', '.join(missing)}")
