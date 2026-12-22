"""Optional filesystem confinement for the MCP tool surface (issue SR-240).

Every path-bearing tool argument (``project_path``, ``out_dir``, ``pcb_path``,
…) is agent-supplied and, by default, used verbatim — so an agent (or a
prompt-injected datasheet/board file steering one) can read or overwrite any
file the server process can touch. That is acceptable for the intended
local, single-user stdio deployment, but is a hard blocker for any shared or
hosted deployment.

This module implements an **opt-in** workspace root. When the environment
variable ``KICAD_MCP_WORKSPACE_ROOT`` is set, every guarded path argument is
resolved against that root and any escape (``..`` traversal, an absolute path
outside the root, or a symlink pointing out) is rejected. When it is unset
(the default), :func:`confine` is a pure no-op passthrough, so local behavior
is byte-for-byte unchanged.

Enforcement is wired centrally at the MCP boundary in ``server.py`` (all tool
arguments arrive as keyword arguments there), so coverage is uniform across
every current and future tool without per-tool edits.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

ENV_VAR = "KICAD_MCP_WORKSPACE_ROOT"


def workspace_root() -> Optional[Path]:
    """The configured workspace root, or ``None`` when confinement is off.

    Read from the environment on every call so a test (or a long-lived server
    reconfigured out of band) sees the current value rather than an
    import-time snapshot.
    """
    raw = os.environ.get(ENV_VAR)
    if not raw or not raw.strip():
        return None
    return Path(raw).expanduser().resolve()


def _is_within(child: Path, root: Path) -> bool:
    return child == root or root in child.parents


def confine(path: "str | os.PathLike[str]") -> Path:
    """Resolve ``path`` and, when a workspace root is configured, reject escapes.

    Semantics when a root is set:

    * an **absolute** path is resolved and must lie inside the root;
    * a **relative** path is resolved *against the root* (not the process cwd),
      so ordinary relative paths land inside the workspace and traversal
      fragments (``../..``) are caught;
    * symlinks are followed (``Path.resolve``) before the containment check, so
      a symlink inside the root pointing out is rejected.

    Raises ``ValueError`` on an escape — the MCP boundary wrapper turns that
    into a structured ``{"ok": false, "error_type": "input", …}`` result.

    When no root is configured, returns ``Path(path)`` unchanged (no
    resolution, no I/O) so unrestricted local behavior is preserved exactly.
    """
    root = workspace_root()
    p = Path(path).expanduser()
    if root is None:
        return p
    resolved = p.resolve() if p.is_absolute() else (root / p).resolve()
    if not _is_within(resolved, root):
        raise ValueError(
            f"path {os.fspath(path)!r} escapes the configured workspace root "
            f"({ENV_VAR}={root}) — resolved to {resolved}"
        )
    return resolved
