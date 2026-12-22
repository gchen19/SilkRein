"""``.kicad_dru`` text helpers shared by every rule family: quoting, unique rule names, rendering.

Split out of :mod:`layout_rules` (SR-1682); re-exported there.
"""
from __future__ import annotations


def _dru_quote(s: str) -> str:
    """Escape a net name for a KiCad rule condition string literal."""
    return s.replace("\\", "\\\\").replace("'", "\\'")


def _uniq_rule_name(base: str, seen: set[str]) -> str:
    name, i = base, 1
    while name in seen:
        i += 1
        name = f"{base}_{i}"
    seen.add(name)
    return name


def render_kicad_dru(rule_blocks: list[str]) -> str:
    """Assemble ``(rule …)`` blocks into a ``.kicad_dru`` file (the ``(version 1)``
    header + the blocks). Empty blocks ⇒ the header alone (a valid, inert file).
    Lets the crosstalk (Thread C slice 1) and switcher-keepout rules share one
    project ``.kicad_dru``."""
    body = "\n".join(rule_blocks)
    return "(version 1)\n" + (body + "\n" if body else "")
