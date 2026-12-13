"""Work around an emitter defect: a part with ``layer: "B.Cu"`` is emitted with
``(footprint … (layer "B.Cu"))`` but its PADS and graphics keep their F.* layers,
so KiCad/DRC sees a back-side part's copper on the FRONT. On this design that
made the coin-cell holder's two 5.1 mm spring pads short every top-side net.

A correct KiCad back-side footprint is the front one mirrored about its local X
axis: every F.<x> layer token becomes B.<x> (and vice versa), and every local y
offset is negated. That is exactly what this does, per footprint block whose
declared layer is B.Cu.

Reported upstream as a kicad_mcp bug (see the notes file); this is a local fix so
the two boards are electrically valid now.
"""
from __future__ import annotations

import re
from pathlib import Path

_PAIRS = [("F.Cu", "B.Cu"), ("F.Mask", "B.Mask"), ("F.Paste", "B.Paste"),
          ("F.SilkS", "B.SilkS"), ("F.CrtYd", "B.CrtYd"), ("F.Fab", "B.Fab"),
          ("F.Adhes", "B.Adhes")]


def _swap_layers(text: str) -> str:
    """Swap every F.<x> <-> B.<x> token (placeholder pass avoids double-swaps)."""
    for i, (f, b) in enumerate(_PAIRS):
        text = text.replace(f'"{f}"', f'"\0{i}F"').replace(f'"{b}"', f'"\0{i}B"')
    for i, (f, b) in enumerate(_PAIRS):
        text = text.replace(f'"\0{i}F"', f'"{b}"').replace(f'"\0{i}B"', f'"{f}"')
    return text


def _negate_local_y(text: str) -> str:
    """Negate the y of local coordinates. Skips the footprint's own placement
    ``(at x y rot)``, which is a BOARD coordinate, not a local offset."""
    def repl(m: re.Match) -> str:
        kw, x, y, rest = m.group(1), m.group(2), m.group(3), m.group(4) or ""
        ny = float(y)
        ny = 0.0 if ny == 0 else -ny
        return f"({kw} {x} {ny:g}{rest})"

    return re.sub(r'\((at|start|end|center|xy|mid)\s+(-?[\d.]+)\s+(-?[\d.]+)((?:\s+-?[\d.]+)*)\)',
                  repl, text)


def flip_back_side_footprints(pcb_path: Path | str) -> dict:
    """Rewrite the board in place. Returns {'flipped': [refs...]}"""
    p = Path(pcb_path)
    text = p.read_text()

    # Split into footprint blocks by tracking parens from each "\n\t(footprint ".
    out = []
    flipped = []
    idx = 0
    token = "\n\t(footprint "
    while True:
        start = text.find(token, idx)
        if start == -1:
            out.append(text[idx:])
            break
        out.append(text[idx:start + 1])          # keep the newline
        # find the matching close paren for this footprint
        i = start + 2                            # at the '(' of (footprint
        depth = 0
        in_str = False
        while i < len(text):
            c = text[i]
            if c == '"' and text[i - 1] != "\\":
                in_str = not in_str
            elif not in_str:
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
            i += 1
        block = text[start + 1:i]
        ref_m = re.search(r'\(property "Reference" "([^"]+)"', block)
        ref = ref_m.group(1) if ref_m else "?"
        decl = re.match(r'\t\(footprint "[^"]*"\s*(?:\([^)]*\)\s*)*?\(layer "([^"]+)"\)', block)
        layer_m = re.search(r'\(layer "([^"]+)"\)', block)
        is_back = bool(layer_m and layer_m.group(1) == "B.Cu")
        if is_back:
            # protect the footprint's own board placement from the y-negation
            place = re.search(r'(\(at\s+-?[\d.]+\s+-?[\d.]+(?:\s+-?[\d.]+)?\))', block)
            guard = None
            if place:
                guard = place.group(1)
                block = block.replace(guard, "\0PLACE\0", 1)
            block = _negate_local_y(block)
            block = _swap_layers(block)
            # the footprint's declared layer must stay B.Cu (the swap flipped it)
            block = re.sub(r'(\t\(footprint "[^"]*"[\s\S]{0,400}?\(layer ")F\.Cu(")',
                           r"\1B.Cu\2", block, count=1)
            if guard:
                block = block.replace("\0PLACE\0", guard, 1)
            flipped.append(ref)
        out.append(block)
        idx = i

    p.write_text("".join(out))
    return {"flipped": sorted(flipped)}


if __name__ == "__main__":
    import sys
    print(flip_back_side_footprints(sys.argv[1]))
