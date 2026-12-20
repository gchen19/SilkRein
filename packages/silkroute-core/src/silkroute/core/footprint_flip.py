"""Can this KiCad flip a footprint over IPC, and what to say when it did not (#424).

Setting a footprint's ``layer`` field and pushing it with ``update_items`` moves
nothing but that field: KiCad 10.0.0 stores a part that says ``B.Cu`` with its
pads on F.Cu/F.Mask/F.Paste and its art on F.SilkS/F.CrtYd/F.Fab. The real flip
is the ``FlipItems`` call (kicad-python 0.8.0's ``Board.flip_items``), which
KiCad answers from 10.0.6 on. ``ipc.flip_footprint`` refuses where it is
missing instead of falling back to the field.
"""
from __future__ import annotations

from typing import Any

#: The first KiCad that answers ``FlipItems``.
FLIP_MIN_KICAD = (10, 0, 6)
NEEDS = ".".join(map(str, FLIP_MIN_KICAD))


class NotFlippedError(RuntimeError):
    """KiCad answered ``FlipItems`` without flipping the part."""

    def __init__(self, reference: str):
        super().__init__(f"KiCad did not flip {reference}")


def kicad_version(board: Any) -> tuple[tuple[int, int, int] | None, str]:
    """``((major, minor, patch), full version)`` of the KiCad holding ``board``,
    or ``(None, why it could not be read)``."""
    try:
        from kipy.proto.common import commands
        v = board.client.send(commands.GetVersion(),
                              commands.GetVersionResponse).version
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"
    return (v.major, v.minor, v.patch), v.full_version or f"{v.major}.{v.minor}.{v.patch}"


def _refusal(reference: str, reason: str, **extra: Any) -> dict:
    return {"ok": False, "refused": "flip_unsupported", "reference": reference,
            "needs_kicad": NEEDS, "committed": False, **extra, "reason": reason}


def refusal(board: Any, reference: str, version=None) -> dict | None:
    """``None`` when ``board``'s KiCad can flip a part, else the refusal: run it
    before any commit. ``version`` is :func:`kicad_version`'s answer (read
    here when omitted)."""
    if not hasattr(board, "flip_items"):
        return _refusal(reference, (
            "the installed kicad-python has no Board.flip_items (it needs 0.8.0 or "
            f"newer, and KiCad {NEEDS} or newer); nothing was changed"))
    found, full = version if version is not None else kicad_version(board)
    if found is not None and found >= FLIP_MIN_KICAD:
        return None
    got = full if found is not None else f"unknown ({full})"
    return _refusal(reference, (
        f"flipping a footprint over IPC needs KiCad {NEEDS} or newer (its "
        f"FlipItems call); this KiCad is {got}. Setting the layer field alone "
        "would leave the pads and graphics on the old side, so nothing was "
        "changed. Flip the part in the PCB Editor (F key) instead"),
        kicad_version=got)


def unhandled_refusal(reference: str, error: str) -> dict:
    """KiCad said it has no ``FlipItems`` handler, whatever its version said;
    the open commit was dropped, so nothing changed."""
    return _refusal(reference, f"KiCad has no handler for FlipItems ({error}); "
                               "nothing was changed")


def side_failure(sides: dict, reference: str) -> str | None:
    """The reason for a :func:`footprint_items.side_check` that is not ok."""
    if sides["ok"]:
        return None
    side = sides["side"]
    what = ([f"footprint layer {sides['footprint_layer']}"]
            if sides["footprint_layer"] != f"BL_{side}_Cu" else [])
    what += [f"{s['item']} on {s['stranded']}" for s in sides["stranded"][:8]]
    what += [f"SMD pad {p} off {side}.Cu" for p in sides["smd_pads_off_copper"][:8]]
    what += [f"pad {p['pad']} not mirrored" for p in sides["pads_not_mirrored"][:8]]
    if sides.get("reason"):
        what.append(sides["reason"])
    return (f"the flip was committed but {reference} did not reach the {side} "
            f"side: {', '.join(what)}. Undo it in KiCad (Ctrl+Z, or "
            "rollback_batch for a batch)")
