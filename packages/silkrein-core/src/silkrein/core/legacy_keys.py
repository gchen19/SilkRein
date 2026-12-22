"""Write our DRC report keys under the project's old name too, until v1.0.

A client that looks up the old name of ``silkrein_short`` to learn which nets are
shorted would otherwise find nothing, and no error. This module is the only
writer of the old keys; read the ``silkrein_*`` ones.
"""
from typing import Any

NEW_PREFIX = "silkrein_"
OLD_PREFIX = "silkroute_"  # legacy-name


def with_old_keys(entry: dict[str, Any]) -> dict[str, Any]:
    """Add the old name of each of our keys to ``entry``, in place, and return it.

    Both names hold the same object, so a later change inside one (the ``chain``
    of a short) is in the other."""
    entry.update({OLD_PREFIX + k.removeprefix(NEW_PREFIX): v
                  for k, v in entry.items() if k.startswith(NEW_PREFIX)})
    return entry


def is_ours(entry: dict[str, Any]) -> bool:
    """Did one of our checks add this violation, under either name? KiCad writes no note."""
    return bool(entry.get(f"{NEW_PREFIX}note") or entry.get(f"{OLD_PREFIX}note"))
