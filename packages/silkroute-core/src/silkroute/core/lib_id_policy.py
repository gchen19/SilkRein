"""Library ids may not walk out of their library under a workspace root (SR-2655).

A KiCad library id is ``Lib:Name``, and every resolver here turns it into a
path by string-joining: ``<root>/<Lib>.pretty/<Name>.kicad_mod``,
``<root>/<Lib>.kicad_sym``, ``<root>/<Lib>.kicad_symdir/<Name>.kicad_sym``. A
spec part is a dict, and SR-2605's argument table (:mod:`kicad_mcp.path_policy`)
does not walk spec dicts — so ``footprint: "X:/tmp/evil"`` (``Path`` drops
everything before an absolute component) or ``"Resistor_SMD:../../../x"``
resolved to any ``*.kicad_mod`` on disk, and its text was emitted verbatim
into the board.

Under ``KICAD_MCP_WORKSPACE_ROOT`` (and only then; unset is unchanged):

* :func:`check_lib_id` refuses a library or item name that is absolute,
  carries a path separator, is ``.`` / ``..``, or holds a NUL. A KiCad library
  nickname or item name is a file stem; none of those can be one.
* :func:`within_library` refuses a resolved file that is not inside its own
  library directory once symlinks are followed (an item symlinked out of its
  ``.pretty``).
* :func:`model_path_refusal` says why a resolved 3D model path may not be
  read: it must lie in the workspace, or in KiCad's 3D model directory (the
  detected one, or a ``KICAD*3DMODEL_DIR`` / ``KISYS3DMOD`` the operator set).

Refusals raise :class:`LibIdRefused`, a ``ValueError`` (so the MCP boundary
reports ``error_type: "input"``) that is deliberately NOT a
``FootprintResolutionError``: a non-strict parse tolerates an unresolved
footprint, and a refused one must not be tolerated as merely missing.
"""
from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath

from .workspace import ENV_VAR, workspace_root

__all__ = ["LibIdRefused", "check_lib_id", "model_path_refusal",
           "within_library"]


class LibIdRefused(ValueError):
    """A library id (or a path derived from one) leaves its library."""


def _bad_name(part: str) -> str | None:
    if "\x00" in part:
        return "holds a NUL byte"
    if Path(part).is_absolute() or PureWindowsPath(part).is_absolute() \
            or PureWindowsPath(part).drive:
        return "is an absolute path"
    if "/" in part or "\\" in part:
        return "carries a path separator"
    if part in (".", ".."):
        return f"is {part!r}"
    return None


def check_lib_id(lib_id: str, *, what: str = "library id",
                 lib: str | None = None, name: str | None = None) -> None:
    """Refuse ``lib_id`` when its library or item part could leave the
    library (see the module docstring). ``lib`` / ``name`` default to the
    two halves of ``lib_id`` split at the first ``:``. No-op without a root."""
    root = workspace_root()
    if root is None:
        return
    if lib is None and name is None:
        lib, _, name = str(lib_id).partition(":")
    for label, part in (("library name", lib), ("item name", name)):
        if part is None:
            continue
        why = _bad_name(str(part))
        if why:
            msg = (f"{what} {lib_id!r}: the {label} {part!r} {why} — a library "
                   f"id names a file stem, never a path; refused because "
                   f"{ENV_VAR}={root} is set")
            raise LibIdRefused(msg)


def within_library(path: Path, library_dir: Path, *, lib_id: str,
                   what: str = "library id") -> Path:
    """``path`` when, symlinks followed, it lies inside ``library_dir`` (also
    followed); else :class:`LibIdRefused`. No-op without a root."""
    root = workspace_root()
    if root is None:
        return path
    real, lib_real = path.resolve(), library_dir.resolve()
    if real != lib_real and lib_real not in real.parents:
        msg = (f"{what} {lib_id!r} resolves to {str(real)!r}, outside its "
               f"library {str(lib_real)!r} — refused because {ENV_VAR}={root} "
               f"is set")
        raise LibIdRefused(msg)
    return path


def _model_roots(root: Path) -> list[Path]:
    roots = [root]
    for var, val in os.environ.items():
        if val and (var == "KISYS3DMOD"
                    or (var.startswith("KICAD") and "3DMODEL" in var)):
            roots.append(Path(val).expanduser())
    try:
        from .kicad_install import detect_kicad_3dmodel_dir
        d = detect_kicad_3dmodel_dir()
        if d is not None:
            roots.append(Path(d))
    except Exception:  # the detector is optional; the root still applies
        pass
    return [r.resolve() for r in roots]


def model_path_refusal(path_raw: str, resolved: Path) -> str | None:
    """Why the 3D model file ``resolved`` (expanded from ``path_raw``) may not
    be read under the workspace root, or ``None`` when it may (always
    ``None`` without a root)."""
    root = workspace_root()
    if root is None:
        return None
    real = resolved.resolve()
    if any(real == r or r in real.parents for r in _model_roots(root)):
        return None
    return (f"model path {path_raw!r} resolves to {str(real)!r}, outside the "
            f"workspace and KiCad's 3D model directory — not read because "
            f"{ENV_VAR} is set")
