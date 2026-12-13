"""Read an ``F&B.Cu`` NPTH pad the way KiCad 10 saves it: ``*.Cu`` (SR-2727).

A non-plated hole goes through every layer of the stack, so the inner pours must
keep their hole clearance from it. kicad-cli 10.0.0 does not, for a pad written in
the legacy form ``(pad "" np_thru_hole … (layers "F&B.Cu" "*.Mask"))``: loaded from a
format-20241229 file, the pad's hole is invisible on In1/In2 to both the zone filler
and DRC. Its own save then rewrites the token as ``*.Cu``, and from there on both
see the hole. Measured on solar_charger (J1 and J2, two 0.65 mm USB-C peg holes
each), on copies, one kicad-cli 10.0.0 build:

* the committed fill runs GND (In1), +VDC and VBUS (In2) straight across all four
  holes -- 0.000 mm from the hole centre -- and DRC reports nothing;
* rewrite ONLY those four tokens to ``*.Cu`` and DRC the unchanged fill: 10
  ``hole_clearance`` errors, ``actual 0.0000 mm`` against the board's 0.19 mm;
* refill that copy: the pours stand 0.515 mm off every hole centre (0.325 mm hole
  radius + 0.19 mm), the 0.24-3.38 mm² the issue measured, and DRC is clean again.
  The plated J7 pads (``F&B.Cu`` + ``remove_unused_layers no``) change nothing.

So the legacy read is the wrong one, and it is build-dependent besides (the macOS
CI runner's kicad-cli already carves on the first refill). The fix is to hand
kicad-cli the form its own save writes:

* :func:`normalize` rewrites the token in place -- for a refill-and-save, which
  makes exactly this rewrite itself, so the refill lands on the right fill the
  first time instead of the second;
* :func:`normalized_copy` writes a rewritten copy (with the board's rule sidecars)
  for a DRC or a plot that must not touch the caller's board;
* :func:`hidden_violations` picks out what DRC reports on the copy and not on the
  board as read, restricted to those pads.

The plated case is :mod:`kicad_mcp.autorouter.krt_pth_layers` (SR-1756), a KRT parser
gap rather than a KiCad one.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

#: The head of a NON-plated hole pad block: ``(pad "" np_thru_hole circle``.
_NPTH_HEAD = re.compile(r'\(pad\s+(?:"(?:[^"\\]|\\.)*"|\S+)\s+np_thru_hole\b')
#: The front+back token as the pad's first layer, quoted or bare.
_FB = re.compile(r'\(layers\s+("F&B\.Cu"|F&B\.Cu)')
_UUID = re.compile(r'\((?:uuid|tstamp)\s+"?([^"\s)]+)"?\)')
_ALL = '(layers "*.Cu"'
_SIDECARS = (".kicad_pro", ".kicad_dru")


def _block_end(text: str, start: int) -> int:
    """Index one past the ``)`` closing the s-expression that opens at ``start``."""
    depth, i, in_str = 0, start, False
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def normalize_text(text: str) -> tuple[str, list[str]]:
    """``text`` with every ``F&B.Cu`` NPTH pad rewritten as ``*.Cu``, and the uuids
    of the pads rewritten (``#<ordinal>`` for a pad without one)."""
    parts, last, uuids = [], 0, []
    for k, m in enumerate(_NPTH_HEAD.finditer(text)):
        s = m.start()
        e = _block_end(text, s)
        blk = text[s:e]
        fb = _FB.search(blk)
        if fb is None:
            continue
        parts += [text[last:s], blk[:fb.start()], _ALL, blk[fb.end():]]
        last = e
        u = _UUID.search(blk)
        uuids.append(u.group(1) if u else f"#{k}")
    if not uuids:
        return text, []
    parts.append(text[last:])
    return "".join(parts), uuids


def legacy_npth_pads(pcb: Path | str) -> list[str]:
    """The uuids of ``pcb``'s ``F&B.Cu`` NPTH pads; ``[]`` for none or an unreadable file."""
    try:
        text = Path(pcb).read_text(errors="replace")
    except OSError:
        return []
    if "np_thru_hole" not in text or "F&B.Cu" not in text:
        return []
    return normalize_text(text)[1]


def normalize(pcb: Path | str) -> list[str]:
    """Rewrite ``pcb``'s ``F&B.Cu`` NPTH pads as ``*.Cu`` in place; returns their uuids.
    The file is not written when there are none."""
    pcb = Path(pcb)
    if not legacy_npth_pads(pcb):
        return []
    new, uuids = normalize_text(pcb.read_text())
    pcb.write_text(new)
    return uuids


def normalized_copy(pcb: Path | str, dest_dir: Path | str) -> Path:
    """Write ``pcb`` with its NPTH pads normalised to ``dest_dir`` under the same
    name, with whichever same-stem ``.kicad_pro`` / ``.kicad_dru`` sit beside
    ``pcb`` (the rules the fill and the clearances come from). Returns the copy."""
    pcb, dest_dir = Path(pcb), Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / pcb.name
    out.write_text(normalize_text(pcb.read_text())[0])
    for ext in _SIDECARS:
        if pcb.with_suffix(ext).is_file():
            shutil.copyfile(pcb.with_suffix(ext), out.with_suffix(ext))
    return out


def _key(v: dict) -> tuple:
    return (v.get("type"), tuple(sorted(str(i.get("uuid")) for i in v.get("items", []))))


def hidden_violations(as_read: dict | None, normalized: dict | None,
                      uuids: list[str]) -> list[dict]:
    """Violations in the ``normalized`` DRC report that the ``as_read`` one lacks and
    that name one of the legacy NPTH pads ``uuids``."""
    if not normalized:
        return []
    seen = {_key(v) for v in (as_read or {}).get("violations", [])}
    want = set(uuids)
    return [v for v in normalized.get("violations", [])
            if _key(v) not in seen
            and any(i.get("uuid") in want for i in v.get("items", []))]


__all__ = ["hidden_violations", "legacy_npth_pads", "normalize", "normalize_text",
           "normalized_copy"]
