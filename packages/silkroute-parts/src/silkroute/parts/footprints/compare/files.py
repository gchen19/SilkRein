"""#597 — writing a file whole or not at all."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def write_text(path: Path, text: str) -> Path:
    """Write ``text`` as UTF-8 beside ``path`` and move it there: a reader never sees half a
    file, and a crash leaves the old one."""
    fd, held = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(held, 0o644)
        os.replace(held, path)
    except BaseException:
        Path(held).unlink(missing_ok=True)
        raise
    return path


__all__ = ["write_text"]
