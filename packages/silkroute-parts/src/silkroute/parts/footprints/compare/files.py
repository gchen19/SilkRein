"""#597 — writing a file whole or not at all."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def write_texts(texts: dict[Path, str]) -> None:
    """Write each text as UTF-8 beside its path, and move them there when all are written: a
    reader never sees half a file, and a crash or a full disk leaves the old ones."""
    held: dict[str, Path] = {}
    try:
        for path, text in texts.items():
            if path.is_dir():
                raise IsADirectoryError(path)
            fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
            held[name] = path
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            os.chmod(name, 0o644)
        for name, path in held.items():
            os.replace(name, path)
    finally:
        for name in held:
            Path(name).unlink(missing_ok=True)


def write_text(path: Path, text: str) -> Path:
    """:func:`write_texts` for one file."""
    write_texts({path: text})
    return path


__all__ = ["write_text", "write_texts"]
