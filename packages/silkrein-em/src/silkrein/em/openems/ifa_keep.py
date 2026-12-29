"""#514 — the board a second synthesis would overwrite is kept.

Round 10 B (#426): one ``openems_synthesize_ifa`` call predicted 88.8 % of the
band, the next two predicted less and wrote over it at the same path, and the
agent spent about 18 minutes of solver time to get the first board back.

:func:`keep_replaced_board` runs just before the new board is written. It
copies the board already at ``out_pcb``, its project files and its result
sidecars to ``<stem>.replaced-<n>.*`` beside it. The copies are byte-identical,
so the sidecars' SHA-256 keys still match the kept board and copying the set
back restores it without a solve. The dotted name is the one every tool uses
for a file derived from ``<stem>`` (the eval grader drops those).
"""
from __future__ import annotations

import shutil
from pathlib import Path

from .antenna_gate import VERDICT_SUFFIX, ZIN_SUFFIX
from .ifa_geometry import IFA_RESULT_SUFFIX

__all__ = ["KEPT_SUFFIXES", "keep_replaced_board"]

_PCB = ".kicad_pcb"
#: What travels with the board: KiCad's own same-stem files (without its
#: ``.kicad_pro`` a board is refused by every DRC surface, SR-2410), then the
#: synthesizer's record, the gate's verdict and its swept impedance.
KEPT_SUFFIXES = (".kicad_pro", ".kicad_prl", ".kicad_dru", ".kicad_sch",
                 IFA_RESULT_SUFFIX, VERDICT_SUFFIX, ZIN_SUFFIX)


def _claim_number(pcb: Path, also: tuple[str, ...] = ()) -> tuple[int, Path]:
    """The first ``n`` no file of this set uses, and its board copy. The board
    is created exclusively, so two calls at once cannot take one number."""
    n = 0
    while True:
        n += 1
        stem = f"{pcb.stem}.replaced-{n}"
        if any(pcb.with_name(stem + s).exists() for s in (_PCB, *KEPT_SUFFIXES, *also)):
            continue
        dst = pcb.with_name(stem + _PCB)
        try:
            with dst.open("xb") as fh:
                fh.write(pcb.read_bytes())
        except FileExistsError:
            continue
        return n, dst


def keep_replaced_board(out_pcb: Path | str, also: tuple[str, ...] = ()) -> dict | None:
    """Copy the board at ``out_pcb`` and its sidecars to the next free
    ``<stem>.replaced-<n>`` name, or ``None`` when there is no board there. ``also``: the
    suffixes of a tool's own records.

    Returns ``{path, files, restore}``: the kept board, every kept file, and
    how to put it back. Raises ``OSError`` when a copy fails; the caller must
    then leave the board alone."""
    pcb = Path(out_pcb)
    if not pcb.is_file():
        return None
    n, kept = _claim_number(pcb, also)
    files = [kept]
    try:
        for suffix in (*KEPT_SUFFIXES, *also):
            src = pcb.with_name(pcb.stem + suffix)
            if src.is_file():
                files.append(kept.with_name(kept.stem + suffix))
                shutil.copy2(src, files[-1])
    except OSError:
        for f in files:                 # a half-kept set is not a kept board
            f.unlink(missing_ok=True)
        raise
    return {
        "path": str(kept),
        "files": [str(f) for f in files],
        "restore": (f"this call replaced the board at out_pcb; to take the earlier "
                    f"one back, copy {pcb.stem}.replaced-{n}.* over {pcb.stem}.* "
                    f"(no solve needed)"),
    }
