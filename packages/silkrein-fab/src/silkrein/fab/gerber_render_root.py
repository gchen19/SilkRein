"""Where the pictures of a fab package's gerbers are written (#844)."""
from __future__ import annotations

from pathlib import Path


def _render_root(d: Path) -> Path:
    """The folder whose ``renders/`` takes the pictures of the gerbers in ``d``: the one
    the fab package lies in, so that nothing is added to the package itself, nor to the
    installed tool (#844). Under a workspace root, the nearest one that is inside it."""
    from silkrein.core.workspace import workspace_root

    d = d.resolve()
    in_package = d.name == "gerbers" and ((d.parent / "drill").is_dir()
                                          or (d.parent / "manifest.json").is_file())
    limit = workspace_root()
    return next((root for root in ((d.parent.parent, d.parent) if in_package else (d.parent,))
                 if limit is None or root.is_relative_to(limit)), d)
