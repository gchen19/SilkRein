"""#548 — the holes inside a footprint's own pads against the fab's drill minimum.

The stock ``RF_Module:ESP32-S3-WROOM-1`` puts 12 plated 0.2 mm holes (0.6 mm
lands) in its ground pad. Every standard profile emits KiCad's one
``min_through_hole_diameter`` as 0.30, so the board had 12 ``drill_out_of_range``
errors before it was routed, on a hole JLCPCB does drill:
https://jlcpcb.com/capabilities/pcb-capabilities (read 2026-12-24) gives "Drill
Diameter 2-layer: 0.15 - 6.3 mm", the same for multilayer, and "0.2mm or 0.25mm
hole size with via diameter less than 0.45mm, will cost more".

The board-wide 0.30 stays: it is also what sizes every via the router lays. A
profile that records a smaller ``min_pad_hole_mm`` gets a custom rule for plated
pad holes only, written when the board has a hole that needs it:

    (rule "pad_hole_size"
        (constraint hole_size (min 0.2mm))
        (condition "A.Type == 'Pad' && A.Pad_Type == 'Through-hole'"))

Measured on kicad-cli 10.0.9: the 12 pad holes pass, a 0.2 mm via on the same
board still fails at 0.30, and with the rule at 0.25 the pads fail again.

A hole the profile really cannot drill is reported instead, naming the part and
the profiles that can: by a build in ``warnings``, by ``validate_against_fab``
before one. A spec that sets ``board.design_rules.min_hole_mm`` has given its own
number for every hole, and gets no rule.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..npth_layers import _block_end
from .board_spec_fabs import FAB_PROFILES, get_fab_profile

RULE_NAME = "pad_hole_size"
RULE_CONDITION = "A.Type == 'Pad' && A.Pad_Type == 'Through-hole'"

_EPS = 1e-9
_FP_HEAD = re.compile(r'\((?:footprint|module)\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))')
_REF = re.compile(r'\(property\s+"Reference"\s+"((?:[^"\\]|\\.)*)"')
_HOLE_PAD = re.compile(r'\(pad\s+(?:"(?:[^"\\]|\\.)*"|[^\s()"]+)\s+(thru_hole|np_thru_hole)\b')
_DRILL = re.compile(r"\(drill\s+(?:oval\s+)?([\d.]+)(?:\s+([\d.]+))?")
_NAMED = re.compile(r'\(rule\s+"?' + RULE_NAME + r'"?[\s)]')
#: The whole rule as this module writes it, at any minimum.
_OURS = re.compile(r'\(rule "' + RULE_NAME + r'"\s+\(constraint hole_size \(min [\d.]+mm\)\)\s+'
                   r'\(condition "' + re.escape(RULE_CONDITION) + r'"\)\)\n?')
_VIA_VARIANT = "_ThermalVias"


@dataclass(frozen=True)
class PadHoles:
    """``count`` equal holes in one footprint's pads (a slot: its width)."""
    ref: str
    footprint: str
    plated: bool
    hole_mm: float
    count: int


def pad_hole_floor(profile) -> float:
    """The smallest plated hole in a footprint's pad ``profile``'s fab drills."""
    floor = profile.min_pad_hole_mm
    return profile.min_hole_mm if floor is None else min(floor, profile.min_hole_mm)


def read_pad_holes(text: str, *, below_mm: float) -> list[PadHoles]:
    """Pad holes under ``below_mm`` in a ``.kicad_pcb`` or ``.kicad_mod`` text,
    one entry per footprint, plating and size, in file order."""
    out: list[PadHoles] = []
    for m in _FP_HEAD.finditer(text):
        blk = text[m.start():_block_end(text, m.start())]
        seen: dict[tuple[bool, float], int] = {}
        for pad in _HOLE_PAD.finditer(blk):
            drill = _DRILL.search(blk, pad.start(), _block_end(blk, pad.start()))
            if drill is None:
                continue
            size = min(float(g) for g in drill.groups() if g)
            if size < below_mm - _EPS:
                key = (pad.group(1) == "thru_hole", size)
                seen[key] = seen.get(key, 0) + 1
        ref = _REF.search(blk)
        out += [PadHoles(ref.group(1) if ref else "", m.group(1) or m.group(2),
                         plated, size, n) for (plated, size), n in seen.items()]
    return out


def board_floors(board) -> tuple[object, float, float, bool]:
    """``(profile, minimum of every hole, minimum of a plated pad hole, whether
    the spec set the minimum itself)``."""
    profile = get_fab_profile(getattr(board, "fab_profile", None))
    own = getattr(getattr(board, "design_rules", None), "min_hole_mm", None)
    if own is not None:
        return profile, own, own, True
    return profile, profile.min_hole_mm, pad_hole_floor(profile), False


def _drills_it(profile, h: PadHoles) -> bool:
    floor = pad_hole_floor(profile) if h.plated else profile.min_hole_mm
    return h.hole_mm >= floor - _EPS


def profiles_that_drill(h: PadHoles, layers: int | None) -> tuple[list[str], bool]:
    """``(profile keys that drill h, whether they take this layer count)``. With
    none at ``layers``, the ones that do at another count."""
    able = [p for p in FAB_PROFILES.values() if _drills_it(p, h)]
    same = [p.key for p in able if layers in p.supported_layers]
    return (same, True) if same else ([p.key for p in able], False)


def _choice(h: PadHoles, layers: int | None, minimum: float, profile, own: bool) -> str:
    """The sentence that says what to do about ``h``."""
    ways = []
    if own and _drills_it(profile, h):
        ways.append(f"drop board.design_rules.min_hole_mm ({profile.key} drills this hole)")
    else:
        keys, same = profiles_that_drill(h, layers)
        if keys:
            where = ("(check its layer count)" if layers is None else
                     f"at {layers} layers" if same else "but only at another layer count")
            ways.append(f"set board.fab_profile to one that drills it {where}: "
                        + ", ".join(keys))
    ways.append(f"use the footprint without {_VIA_VARIANT} in its name"
                if _VIA_VARIANT in h.footprint else
                f"use a footprint whose pad holes are absent or at least {minimum:g} mm")
    return "; or ".join(ways)


def pad_hole_conflicts(holes: list[PadHoles], board, *, severity: str = "warning") -> list[dict]:
    """The ``validate_against_fab`` items for the holes ``board`` cannot have:
    one per footprint, plating and size, with ``refs`` and ``profiles``."""
    profile, all_min, pad_min, own = board_floors(board)
    layers = getattr(board, "layers", None)
    groups: dict[tuple, list[PadHoles]] = {}
    for h in holes:
        if h.hole_mm < (pad_min if h.plated else all_min) - _EPS:
            groups.setdefault((h.footprint, h.plated, h.hole_mm, h.count), []).append(h)
    out = []
    for (name, plated, size, count), hs in groups.items():
        minimum = pad_min if plated else all_min
        refs = [h.ref for h in hs if h.ref]
        source = "board.design_rules.min_hole_mm" if own else profile.key
        out.append({
            "rule": "pad hole", "requested": size, "minimum": minimum,
            "severity": severity, "refs": refs, "footprint": name, "count": count,
            "profiles": profiles_that_drill(hs[0], layers)[0],
            "message": (
                f"{', '.join(refs) or 'a part'} ({name}): {count} "
                f"{'plated' if plated else 'non-plated'} pad hole(s) of {size:g} mm are "
                f"under the {minimum:g} mm minimum of {source}, and KiCad's DRC reports "
                f"each one as drill_out_of_range. To fix it, "
                f"{_choice(hs[0], layers, minimum, profile, own)}"),
        })
    return out


def scan_board_pad_holes(pcb_text: str, profile, layers: int | None) -> list[dict]:
    """The holes in a written board that ``profile``'s fab does not drill, as
    ``error`` items: what the board file states, whatever its project says."""
    from .board_spec_model import BoardSpec
    board = BoardSpec(layers=layers, fab_profile=profile.key)
    holes = read_pad_holes(pcb_text, below_mm=profile.min_hole_mm)
    return pad_hole_conflicts(holes, board, severity="error")


def pad_hole_dru_rule(min_mm: float) -> str:
    return (f'(rule "{RULE_NAME}"\n'
            f'\t(constraint hole_size (min {min_mm:g}mm))\n'
            f'\t(condition "{RULE_CONDITION}"))')


def _strip(text: str) -> str:
    """``text`` without the rule this module writes. A rule of the same name with
    another condition is the user's and stays."""
    return _OURS.sub("", text)


def _merge(dru: Path, min_mm: float | None) -> str | None:
    """Make ``dru`` hold the rule at ``min_mm``, or not at all for ``None`` (a
    rebuild on another fab must not keep the last one's). Everything else in the
    file is untouched. Returns what was done, ``None`` for nothing."""
    text = dru.read_text(errors="replace") if dru.exists() else None
    if min_mm is None:
        if text is None or _strip(text) == text:
            return None
        dru.write_text(_strip(text))
        return "removed"
    block = pad_hole_dru_rule(min_mm) + "\n"
    if text is None:
        dru.write_text("(version 1)\n" + block)
        return "created"
    kept = _strip(text)
    if _NAMED.search(kept) or [m.group(0).strip() for m in _OURS.finditer(text)] == [
            block.strip()]:
        return "kept_existing"
    head = "" if kept.strip() else "(version 1)\n"
    sep = "" if not kept or kept.endswith("\n") else "\n"
    dru.write_text(kept + sep + head + block)
    return "appended" if kept == text else "rewritten"


def apply_pad_hole_rule(pcb: Path | str, board) -> tuple[dict | None, list[str]]:
    """Grade the pad holes of the written ``pcb`` against ``board``'s fab.

    Returns ``(rule, warnings)``. ``rule`` is ``None``, or ``{min_mm, refs, dru,
    action}`` when the board has holes the fab drills and the board-wide minimum
    refuses: the rule is then in the ``.kicad_dru`` beside the board (``action``
    is ``"created"``, ``"appended"``, ``"rewritten"`` or ``"kept_existing"``). With
    ``None``, a rule left there by an earlier build is taken out. ``warnings`` has
    one message per footprint whose holes the fab does not drill."""
    pcb = Path(pcb)
    _profile, all_min, pad_min, _own = board_floors(board)
    try:
        holes = read_pad_holes(pcb.read_text(errors="replace"), below_mm=all_min)
    except OSError:
        return None, []
    warnings = [c["message"] for c in pad_hole_conflicts(holes, board)]
    refs = list(dict.fromkeys(h.ref for h in holes
                              if h.plated and h.hole_mm >= pad_min - _EPS))
    dru = pcb.with_suffix(".kicad_dru")
    if not refs:
        _merge(dru, None)
        return None, warnings
    return {"min_mm": pad_min, "refs": refs, "dru": str(dru),
            "action": _merge(dru, pad_min)}, warnings


def note_pad_holes(pcb: Path | str, board, result: dict) -> Path | None:
    """:func:`apply_pad_hole_rule` onto a build result, in place: ``pad_hole_rule``
    and the messages in ``warnings``. Returns the ``.kicad_dru`` with the rule."""
    rule, warnings = apply_pad_hole_rule(pcb, board)
    if warnings:
        result["warnings"] = [*(result.get("warnings") or []), *warnings]
    if rule is None:
        return None
    result["pad_hole_rule"] = rule
    return Path(rule["dru"])
