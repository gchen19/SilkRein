"""Read KiCad gerbers with gerbonara despite its strict attribute deletion (SR-3403).

KiCad 10 plots a footprint's ``fp_poly`` copper (every ``openems_synthesize_ifa``
board: the radiator is footprint ``AE1``) as::

    %TA.AperFunction,EtchedComponent*%
    %TD*%
    %TO.C,AE1*%
    G36* ... G37*
    %TD.AperFunction*%

The bare ``%TD*%`` has already deleted every attribute, so the trailing
``%TD.AperFunction*%`` deletes one that no longer exists. The Gerber spec makes that
a no-op; gerbonara 1.6 raises ``SyntaxError: Attempt to TD delete previously
undefined attribute``, and every reader that opens such a file failed — the
plot-time refill comparison of ``export_fab_package`` never ran on an antenna board.

:func:`drop_undefined_attribute_deletes` replays the attribute dictionary the way
gerbonara's parser keeps it (``TA`` → aperture attributes, ``TO`` → object
attributes, bare ``TD`` clears both, ``TD.<name>`` removes the object one first) and
removes exactly the ``TD.<name>`` commands that would delete a name not defined at
that point. Nothing else is touched, so every other parse error — including a
``TD`` of a FILE attribute, which gerbonara rejects for a different reason — still
reaches the caller. On a file gerbonara already accepts the result is byte-identical.
"""
from __future__ import annotations

import re
from pathlib import Path

#: One attribute command, in its standard ``%T?...*%`` form or the X1-compat
#: ``G04 #@! T?...*`` comment form (gerbonara parses both). Group names follow
#: gerbonara's own ``attribute`` regex.
_ATTR_RE = re.compile(
    r"(?:%|G04 #@! )T(?P<type>[FAOD])(?P<name>[._$a-zA-Z][._$a-zA-Z0-9]*)?"
    r"(?:,[^*%]*)?\*%?(?:\r?\n)?")


def drop_undefined_attribute_deletes(text: str) -> tuple[str, list[str]]:
    """``(text, dropped)``: ``text`` without the ``TD.<name>`` commands that delete an
    attribute not defined at that point, and the names of those dropped in order."""
    file_attrs: set[str] = set()
    aperture_attrs: set[str] = set()
    object_attrs: set[str] = set()
    dropped: list[str] = []

    def replay(m: re.Match) -> str:
        kind, name = m["type"], m["name"]
        if kind != "D":
            if name:
                {"F": file_attrs, "A": aperture_attrs, "O": object_attrs}[kind].add(name)
            return m[0]
        if not name:
            aperture_attrs.clear()
            object_attrs.clear()
        elif name in object_attrs:
            object_attrs.remove(name)
        elif name in aperture_attrs:
            aperture_attrs.remove(name)
        elif name not in file_attrs:
            dropped.append(name)
            return ""
        return m[0]

    out = _ATTR_RE.sub(replay, text)
    return (out if dropped else text), dropped


def open_gerber(path: Path | str):
    """``gerbonara.rs274x.GerberFile`` for ``path``, read through
    :func:`drop_undefined_attribute_deletes`. ``original_path`` is ``path``."""
    import gerbonara

    path = Path(path)
    text, _ = drop_undefined_attribute_deletes(path.read_text())
    return gerbonara.rs274x.GerberFile.from_string(text, filename=path)
