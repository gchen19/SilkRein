"""Allegro-style Pin Delay staged onto KiCad pads for time matching.

KiCad 10 and KiCadRoutingTools already carry pad-to-die delay as ``(die_delay ps)``
on each ``(pad …)`` (used by KRT's time matching, #1248/SR-1248). This module
stages a caller's per-net ``pin_delay_ps`` (driver and receiver summed, in ps)
onto the pads of those nets in a *copy* of the board, so a time-matching router
and KiCad's own DRC see the same package delay without editing the input board.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

_NET_DECL = re.compile(r'\(net\s+(\d+)\s+"([^"]*)"\)')
# KiCad 10 writes name-only ``(net "VCC")`` on pads; older boards use an id,
# with or without the name (``(net 2)`` / ``(net 2 "VCC")``).
_PAD_NET = re.compile(r'\(net\s+(?:(\d+)\s+)?"([^"]+)"\)|\(net\s+(\d+)\s*\)')
_DIE_DELAY = re.compile(r'\(die_delay\s+[-\d.eE+]+\)')


def _blocks(text: str, tag: str) -> list[tuple[int, int]]:
    """Byte spans of each top-level ``(tag …)`` block in ``text``."""
    out: list[tuple[int, int]] = []
    for m in re.finditer(r"\(" + tag + r"(?=\s|\))", text):
        i, depth, in_str, esc = m.start(), 0, False, False
        for k in range(i, len(text)):
            ch = text[k]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    out.append((i, k + 1))
                    break
    return out


def validate_pin_delay(pin_delay_ps) -> tuple[dict[str, float], list[str]]:
    """``(clean dict, warnings)``: reject non-finite, negative and non-numeric values."""
    if not pin_delay_ps:
        return {}, []
    if not isinstance(pin_delay_ps, dict):
        return {}, ["pin_delay_ps must be a net -> ps mapping"]
    clean: dict[str, float] = {}
    warnings: list[str] = []
    for name, value in pin_delay_ps.items():
        if not isinstance(name, str) or not name:
            warnings.append(f"pin_delay_ps key {name!r} is not a net name")
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            warnings.append(f"pin_delay_ps of {name!r} must be a non-negative finite number")
            continue
        v = float(value)
        if not math.isfinite(v) or v < 0:
            warnings.append(f"pin_delay_ps of {name!r} must be a non-negative finite number")
            continue
        clean[name] = v
    return clean, warnings


def stage_pin_delay(pcb_path: Path | str, pin_delay_ps: dict[str, float],
                    out_path: Path | str) -> tuple[bool, list[str]]:
    """Write ``out_path`` with ``(die_delay ps)`` staged on the named nets' pads.

    KRT's time matching and KiCad's delay DRC **sum** ``die_delay`` over every
    pad of a net (KRT #1248), whereas a caller's ``pin_delay_ps`` is the net's
    total driver + receiver package delay. The total is therefore split evenly
    across that net's pads, replacing any ``(die_delay …)`` already on them, so
    the pad-to-die sum equals ``pin_delay_ps`` — never ``pad_count × pin_delay_ps``.
    Unknown nets are warned about, never guessed; ``out_path`` should be a staged
    copy, not the input board.
    """
    from collections import Counter

    from silkrein.core.analysis.net_lookup import resolve_net

    clean, warnings = validate_pin_delay(pin_delay_ps)
    if not clean:
        return False, warnings
    text = Path(pcb_path).read_text(encoding="utf-8", errors="replace")
    id_to_name = {int(n): name for n, name in _NET_DECL.findall(text)}
    names = set(id_to_name.values())
    wanted = {resolve_net(name, names) or name: ps for name, ps in clean.items()}
    pads: list[tuple[int, int, str, re.Match | None]] = []
    for fp_s, fp_e in _blocks(text, "footprint"):
        for pad_s, pad_e in _blocks(text[fp_s:fp_e], "pad"):
            s, e = fp_s + pad_s, fp_s + pad_e
            m = _PAD_NET.search(text[s:e])
            if m is None:
                continue
            net_id = int(m.group(1) or m.group(3) or -1)
            name = m.group(2) or id_to_name.get(net_id)
            if name in wanted:
                pads.append((s, e, name, _DIE_DELAY.search(text[s:e])))
    counts: Counter = Counter(name for _s, _e, name, _die in pads)
    for name in clean:
        resolved = resolve_net(name, names) or name
        if resolved not in counts:
            warnings.append(f"pin_delay_ps names {name!r}, no pad of that net on the board")
    edits: list[tuple[int, int, str]] = []
    for s, e, name, die in pads:
        tag = f"(die_delay {wanted[name] / counts[name]:g})"
        if die is not None:
            edits.append((s + die.start(), s + die.end(), tag))
        else:
            edits.append((e - 1, e - 1, " " + tag))
    for s, e, tag in reversed(edits):
        text = text[:s] + tag + text[e:]
    Path(out_path).write_text(text, encoding="utf-8")
    return bool(edits), warnings
