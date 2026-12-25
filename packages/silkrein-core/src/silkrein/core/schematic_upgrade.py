"""The text of a schematic in the format KiCad 8 and later write, whatever KiCad saved it.

The readers that lift the embedded ``(lib_symbols …)`` blocks out of a sheet scan its text and
rely on the tab-indented layout KiCad has written since version 8. A KiCad 6 or 7 file is laid
out with spaces and also spells some fields differently, so ``kicad-cli sch upgrade`` rewrites
a COPY of it (about 0.3 s); the file itself is never touched.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

#: How a sheet of KiCad 8 or later starts its embedded library.
_CURRENT = "\n\t(lib_symbols"


def current_format_text(sch_path: Path | str) -> str:
    """``sch_path``'s text, upgraded when an older KiCad wrote it. The text comes back as it is
    when it embeds no library, when kicad-cli is not there, or when KiCad cannot read it."""
    path = Path(sch_path)
    text = path.read_text(encoding="utf-8")
    if "(lib_symbols" not in text or _CURRENT in text:
        return text
    from silkrein.core.cli import find_kicad_cli
    with tempfile.TemporaryDirectory(prefix="silkrein_sch_upgrade_") as td:
        copy = Path(td, "sheet.kicad_sch")
        copy.write_text(text, encoding="utf-8")
        try:
            done = subprocess.run(
                [find_kicad_cli(), "sch", "upgrade", "--force", str(copy)],
                capture_output=True, text=True, timeout=120, check=False,
                stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):       # FileNotFoundError: no kicad-cli
            return text
        return copy.read_text(encoding="utf-8") if done.returncode == 0 else text
