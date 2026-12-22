"""Keep a test of ``generate_part`` off the network (#576).

LCSC is asked before a paid extraction, and its backend goes to easyeda.com and
jlcpcb.com. A test about another source then passed only because the search failed,
slowly, or because the number it made up is on no shelf.
"""
from __future__ import annotations

import contextlib
import urllib.request
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

from silkroute.parts.footprints import FootprintArtifact


@contextlib.contextmanager
def lcsc_has_no_match() -> Iterator[MagicMock]:
    """LCSC answers that it does not carry the part. A URL opened inside the block
    fails, and fails the test as well: the sources report an error and go on."""
    lcsc = MagicMock()
    lcsc.available.return_value = (True, "ok")
    lcsc.fetch.return_value = FootprintArtifact(ok=False, source="lcsc", reason="no LCSC match")
    opened: list[str] = []

    def refuse(_self, url, *_args, **_kw):
        opened.append(getattr(url, "full_url", url))
        msg = f"a test opened {opened[-1]}"
        raise OSError(msg)
    with (patch("silkroute.parts.footprints.LCSCBackend", return_value=lcsc),
          patch.object(urllib.request.OpenerDirector, "open", refuse)):
        yield lcsc
    assert not opened, f"a test went to the network: {opened}"
