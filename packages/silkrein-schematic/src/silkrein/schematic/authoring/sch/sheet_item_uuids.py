"""Give a sub-sheet's drawn items UUIDs no other sheet of the project uses (#547).

Every sub-sheet is its own sch_gd run, and the serializer seeds an item's UUID from
its index on the sheet (``wire/3``, ``nc/0``, ``pwr/2/GND``). Within one sheet that is
unique, and the passes that run before the sheet ships find items by those seeds. Two
sheets of one project repeat them, though, and KiCad's ERC resolves a finding's items
by UUID over the whole hierarchy: a finding was reported on another sheet, at the item
that happened to share the UUID.

So this is the last step of a sub-sheet's emission: each drawn item's UUID is derived
again from the sheet file's own UUID and the one it had. The result is as stable as
the seeds were — same project name, same sheet name, same item, same UUID.

Two kinds are left alone. The file's own header UUID already names project and sheet.
A placed part (its symbol and its pins) is seeded from its reference, which is unique
in the project, and KiCad links a board's footprint to its symbol by that UUID, so
changing it would break the link for nothing.
"""
from __future__ import annotations

import re
import uuid as _uuid
from pathlib import Path

from silkrein.core import sexpr

__all__ = ["scope_item_uuids", "scoped_text"]

_UUID_NODE = re.compile(r'\(uuid\s+"?([0-9a-fA-F-]{36})"?\)')
_UUID_TOKEN = re.compile(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b")


def _is_part(node: list) -> bool:
    return (sexpr.tag_of(node) == "symbol"
            and not str(sexpr.value_of(node, "lib_id", "")).startswith("power:"))


def _uuids_in(node: list) -> set[str]:
    found = {str(sexpr.value_of(node, "uuid", ""))}
    for child in node[1:]:
        if isinstance(child, list):
            found |= _uuids_in(child)
    return found


def scoped_text(text: str, sheet_uuid: str) -> str:
    """``text`` (one ``.kicad_sch``) with every drawn item's UUID scoped to
    ``sheet_uuid``. A reference to a renamed item (a group's members) follows it."""
    tree = sexpr.loads(text)
    keep = {str(sexpr.value_of(tree, "uuid", "")), sheet_uuid}
    for node in tree[1:]:
        if isinstance(node, list) and _is_part(node):
            keep |= _uuids_in(node)
    scope = _uuid.UUID(sheet_uuid)
    new = {u: str(_uuid.uuid5(scope, u)) for u in set(_UUID_NODE.findall(text)) - keep}
    return _UUID_TOKEN.sub(lambda m: new.get(m.group(0), m.group(0)), text)


def scope_item_uuids(sch_path: Path | str, sheet_uuid: str) -> None:
    """Rewrite the sub-sheet at ``sch_path`` in place (module docstring)."""
    path = Path(sch_path)
    path.write_text(scoped_text(path.read_text(), sheet_uuid))
