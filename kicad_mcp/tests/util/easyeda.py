"""``LCSCBackend`` without a second process: the EasyEDA program, called directly."""
from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

from silkroute.parts.footprints import easyeda_process


def in_process(api: Any):
    """An ``LCSCBackend._ask`` that answers from ``api``, through JSON as the process does.
    ``ask.api`` is ``api``; ``easyeda2kicad``'s own classes can be patched around it."""
    def ask(**request: Any) -> dict:
        with patch("easyeda2kicad.EasyedaApi", return_value=api):
            return json.loads(json.dumps(
                easyeda_process.answer({**request, "use_cache": False})))
    ask.api = api
    return ask
