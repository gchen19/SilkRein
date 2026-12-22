"""Deterministic UUIDv5 helpers for schematic emission.

Every UUID emitted into a ``.kicad_sch`` is seeded from a stable
string namespace — same spec → same UUID, so re-emits diff cleanly.
"""
from __future__ import annotations

import uuid as _uuid

from .constants import SHEET_UUID_NAMESPACE_TAG

SHEET_INSTANCE_UUID_TAG = "sch:sheet-instance"
SHEET_FILE_UUID_TAG = "sch:sheet-file"


def deterministic_uuid(seed: str) -> str:
    return str(_uuid.uuid5(_uuid.NAMESPACE_URL, f"kicad_mcp://{seed}"))


def sheet_uuid_for(project_name: str) -> str:
    return deterministic_uuid(f"{SHEET_UUID_NAMESPACE_TAG}/{project_name}")


def sheet_instance_uuid(project_name: str, sheet_name: str) -> str:
    """Stable UUID for the root's ``(sheet …)`` block referencing a sub-sheet."""
    return deterministic_uuid(f"{SHEET_INSTANCE_UUID_TAG}/{project_name}/{sheet_name}")


def sheet_file_uuid(project_name: str, sheet_name: str) -> str:
    """Stable UUID for the sub-sheet ``.kicad_sch`` file's own top-level uuid.

    Distinct from the sheet-instance UUID — the file UUID appears only in the
    sub-sheet file's header; the instance UUID appears in the root's
    ``(sheet …)`` block and in every symbol instance path on the sub-sheet.
    KiCad keys sheet-to-file binding off the ``Sheetfile`` property, so the
    two UUIDs are independent.
    """
    return deterministic_uuid(f"{SHEET_FILE_UUID_TAG}/{project_name}/{sheet_name}")
