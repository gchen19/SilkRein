"""Read settings still named for SilkRoute, the project's name before SilkRein.

``SILKROUTE_ROUTERS=...`` in a shell profile or an MCP client's config would
otherwise be ignored without a word. Each old name is copied to its new one
when the new one is unset, once, when ``silkrein.core`` is first imported.

The claim protocol's variables are left out: ``.github/claim.py`` still reads
them under the old name.
"""
import os
from collections.abc import MutableMapping

OLD_PREFIX = "SILKROUTE_"  # legacy-name
NEW_PREFIX = "SILKREIN_"
_CLAIM_NAMES = ("AGENT", "SESSION_ID", "CLAIM_")


def adopt_legacy_env(env: MutableMapping[str, str] | None = None) -> list[str]:
    """Copy each old-named variable to its new name; returns the old names used."""
    env = os.environ if env is None else env
    used = []
    for old in sorted(k for k in env if k.startswith(OLD_PREFIX)):
        rest = old[len(OLD_PREFIX):]
        if rest.startswith(_CLAIM_NAMES) or NEW_PREFIX + rest in env:
            continue
        env[NEW_PREFIX + rest] = env[old]
        used.append(old)
    return used
