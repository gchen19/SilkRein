"""The characters XML 1.0 cannot hold, shared by the trace exports (#744).

Outside its ``Char`` production are the C0 controls other than tab, line feed
and carriage return, the surrogates U+D800-U+DFFF, and U+FFFE / U+FFFF. A lone
surrogate gets into a trace through JSON (``"\\ud800"``) and cannot be written
as UTF-8 either.
"""
from __future__ import annotations

import re

__all__ = ["XML_ILLEGAL"]

#: One character outside XML 1.0's ``Char`` production.
XML_ILLEGAL = re.compile(
    r"[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
