"""#100 — a footprint's own copper against its own peg holes, as ``.kicad_dru`` rules.

The stock ``Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal``
puts its GND pads (A1/B12, A12/B1) 0.1944 mm from its own two NPTH locating pegs.
kicad-cli 10.0.0 does not report it; 10.0.9 does, against the board's 0.25 mm
``min_hole_clearance`` (the footprint file is byte-identical in both releases, so
the change is KiCad's NPTH hole-clearance check). Every board that places the
connector became DRC-red on hosted CI.

That spacing is the vendor's land pattern: the peg and the pads are one moulded
part, placed together, and nothing the board does can move them apart. So each
footprint that carries NPTH holes and copper pads gets a rule that relaxes
``hole_clearance`` between ITS OWN items and ITS OWN NPTH holes:

    (rule "own_npth_hole_clearance_J1"
        (constraint hole_clearance (min 0.15mm))
        (condition "A.memberOfFootprint('J1') && B.memberOfFootprint('J1')
                    && B.Pad_Type == 'NPTH, mechanical'"))

One rule per reference, because a KiCad rule cannot compare two items' parents:
measured on kicad-cli 10.0.9, ``A.Parent.Reference == B.Parent.Reference`` and
``A.memberOfFootprint(B.Parent.Reference)`` both parse and match nothing (the 4
violations stand); the literal-reference form above clears all 4. Another
footprint's pad, a track or a via next to J1's peg is still held to the board
rule. The 0.15 mm floor sits below the stock 0.1944 so the vendor pattern
passes, and above zero so a pad edited onto its own peg still fails.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..npth_layers import _block_end
from .dru_owned_rule import _read, _write, rule_spans, without

#: Rule-name prefix; the reference follows, sanitised.
RULE_PREFIX = "own_npth_hole_clearance_"
#: The relaxed hole clearance between a footprint's items and its own NPTH holes.
OWN_NPTH_MIN_MM = 0.15

_FP_HEAD = re.compile(r"\(footprint\s")
_REF = re.compile(r'\(property\s+"Reference"\s+"((?:[^"\\]|\\.)*)"')
_NPTH = re.compile(r"\(pad\s+(?:\"(?:[^\"\\]|\\.)*\"|\S+)\s+np_thru_hole\b")
_COPPER = re.compile(r"\(pad\s+(?:\"(?:[^\"\\]|\\.)*\"|\S+)\s+(?:smd|thru_hole)\b")


def own_npth_refs(pcb_text: str) -> list[str]:
    """References of the footprints in ``pcb_text`` that carry at least one NPTH
    hole AND at least one copper pad, in board order, without duplicates."""
    refs: list[str] = []
    for m in _FP_HEAD.finditer(pcb_text):
        blk = pcb_text[m.start():_block_end(pcb_text, m.start())]
        ref = _REF.search(blk)
        if ref and _NPTH.search(blk) and _COPPER.search(blk):
            name = ref.group(1)
            if name and name not in refs:
                refs.append(name)
    return refs


def rule_name(ref: str) -> str:
    return RULE_PREFIX + re.sub(r"[^A-Za-z0-9]+", "_", ref)


def _literal(ref: str) -> str:
    """``ref`` as it stands between the quotes of a rule's condition."""
    return ref.replace("\\", "\\\\").replace("'", "\\'")


def _rule(ref: str, lit: str) -> str:
    cond = (f"A.memberOfFootprint('{lit}') && B.memberOfFootprint('{lit}')"
            f" && B.Pad_Type == 'NPTH, mechanical'")
    return (f'(rule "{rule_name(ref)}"\n'
            f'\t(constraint hole_clearance (min {OWN_NPTH_MIN_MM:g}mm))\n'
            f'\t(condition "{cond}"))')


def own_npth_dru_rules(refs) -> list[str]:
    """One ``(rule …)`` block per reference."""
    return [_rule(ref, _literal(ref)) for ref in refs]


_IN_FILE = re.compile(
    r"(?m)^\(rule \"" + RULE_PREFIX + r"\w+\"\s+\(constraint [^\n]*\n"
    r"\t\(condition \"A\.memberOfFootprint\('((?:[^'\\]|\\.)*)'\) [^\r\n]*")


def own_npth_blocks(text: str, *, but: tuple[str, ...] | list[str] = ()) -> list[str]:
    """The rules in a ``.kicad_dru`` text that are word for word what
    :func:`own_npth_dru_rules` writes, those of the references ``but`` left out."""
    here = {_literal(ref) for ref in but}
    # the name of a reference is that of its literal: both drop what an escape adds
    found = [(m.group(0).replace("\r\n", "\n"), m.group(1)) for m in _IN_FILE.finditer(text)]
    return [rule for rule, lit in found if lit not in here and rule == _rule(lit, lit)]


def _drop_stale(dru: Path, refs: list[str]) -> None:
    """Take out the build's rules for footprints that have no pegs here any more."""
    text = _read(dru) or ""
    new = without(text, rule_spans(text, own_npth_blocks(text, but=refs)))
    if new != text:
        _write(dru, new)


def merge_own_npth_rules(pcb: Path) -> dict | None:
    """Make the ``.kicad_dru`` beside ``pcb`` hold the rules for its footprints,
    keeping everything else there byte for byte. A rule of ours for a footprint that
    has no pegs on this board is taken out. A reference that already has
    a rule of its name is left as it stands. ``None`` when no footprint qualifies;
    else ``{dru, refs, added, action}`` with ``action`` one of ``"created"``,
    ``"appended"`` or ``"kept_existing"`` (nothing to add)."""
    pcb = Path(pcb)
    try:
        refs = own_npth_refs(pcb.read_text(errors="replace"))
    except OSError:
        return None
    dru = pcb.with_suffix(".kicad_dru")
    _drop_stale(dru, refs)
    if not refs:
        return None
    text = _read(dru) or ""
    have = set(re.findall(r'\(rule\s+"?(' + RULE_PREFIX + r'[A-Za-z0-9_]+)"?[\s)]', text))
    todo = [r for r in refs if rule_name(r) not in have]
    out = {"dru": str(dru), "refs": refs, "added": todo}
    if not todo:
        return {**out, "action": "kept_existing"}
    blocks = "\n".join(own_npth_dru_rules(todo)) + "\n"
    if not dru.exists():
        _write(dru, "(version 1)\n" + blocks)
        return {**out, "action": "created"}
    head = "" if text.strip() else "(version 1)\n"
    sep = "" if not text or text.endswith("\n") else "\n"
    _write(dru, text + sep + head + blocks)
    return {**out, "action": "appended"}
