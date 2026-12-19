"""#110 part C, step 2 — the positive control: the same circuit drawn as "label soup".

usage (repo root): kicad_mcp/.venv/bin/python experiments/reader_task_110/label_soup.py SHIPPED.kicad_sch OUT.kicad_sch

Every part of the shipped sheet, unrotated and unmirrored, on a grid in reference order (natural sort); every
connected pin gets a 2.54 mm stub ending in a net label, and nothing else joins two pins: no wire between
parts, no junction, no power glyph, no frame or title. A net is drawn as:

  * a GLOBAL label with the net's name, for a global (rail) net — ``GND``, ``+3V3``: KiCad names a global
    label's net exactly as a power symbol's, so the netlist keeps the name;
  * a local label with the net's name, for a net the shipped sheet names with a local label (``/VIN``);
  * a local label ``N<k>`` (numbered in first-pin order), for a net KiCad auto-names on the shipped sheet
    (``Net-(U1-Pin_5)``): an auto-name comes from whichever pin a wire reaches, it is never drawn, and no
    question or key names one (reader_questions.py describes such a net by a pin or a part).

A no-connect pin keeps its no-connect flag, on the pin end. A PWR_FLAG on a stub + global/local label is
added for every net with a power-input pin and no power-output pin, so ERC sees a driver as it does on the
shipped sheet. The symbol instances (uuid, lib_id, every property, pin uuids, instances path) are copied, so
the netlist's components are the shipped sheet's; `reader_questions.same_netlist(shipped, soup, b_may_name_auto=True)`
must be {} (tests/test_reader_task_110.py asserts it on the pilot circuits with kicad-cli).
"""
from __future__ import annotations

import argparse
import math
import re
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from reader_questions import (
    Netlist,
    _natkey,
    display,
    is_auto,
    is_local,
    is_nc,
    load_netlist,
    loads,
    tag_of,
)

STUB = 2.54
GRID = 2.54
FONT_W = 1.27 * 0.9            # rough advance of one label character, mm
NS = uuid.UUID("6f3c1d2e-0110-4c0a-9b1e-5ea7c0de0110")


def _uid(*parts) -> str:
    return str(uuid.uuid5(NS, "/".join(map(str, parts))))


def _f(x: float) -> str:
    return f"{x:.4f}"


def _snap(x: float, g: float = GRID) -> float:
    return round(x / g) * g


# ---------------------------------------------------------------------------------------- lib geometry
def lib_geometry(sheet_text: str) -> dict:
    """{lib_id: {"pins": {num: (x, y, angle, length)}, "box": (xmin, ymin, xmax, ymax)}} in LIBRARY
    coordinates (y up). The box covers the body graphics and every pin from its tip to its base."""
    tree = loads(sheet_text)
    out = {}
    for node in tree[1:]:
        if tag_of(node) != "lib_symbols":
            continue
        for sym in node[1:]:
            if tag_of(sym) != "symbol":
                continue
            pins, xs, ys = {}, [], []
            stack = [x for x in sym[1:] if tag_of(x) == "symbol"]
            while stack:
                sub = stack.pop()
                for x in sub[1:]:
                    t = tag_of(x)
                    if t == "symbol":
                        stack.append(x)
                    elif t == "pin":
                        at = next(y for y in x if tag_of(y) == "at")
                        ln = next((float(y[1]) for y in x if tag_of(y) == "length"), 0.0)
                        num = str(next(y[1] for y in x if tag_of(y) == "number"))
                        px, py, a = float(at[1]), float(at[2]), float(at[3]) if len(at) > 3 else 0.0
                        pins[num] = (px, py, a, ln)
                        bx, by = px + ln * math.cos(math.radians(a)), py + ln * math.sin(math.radians(a))
                        xs += [px, bx]
                        ys += [py, by]
                    elif t in ("rectangle", "polyline", "circle", "arc", "bezier", "text"):
                        for y in _walk(x):
                            if tag_of(y) in ("xy", "start", "end", "mid", "center", "at"):
                                xs.append(float(y[1]))
                                ys.append(float(y[2]))
                            if tag_of(y) == "radius" and tag_of(x) == "circle":
                                c = next(z for z in x if tag_of(z) == "center")
                                r = float(y[1])
                                xs += [float(c[1]) - r, float(c[1]) + r]
                                ys += [float(c[2]) - r, float(c[2]) + r]
            if not xs:
                xs, ys = [0.0], [0.0]
            out[str(sym[1])] = {"pins": pins, "box": (min(xs), min(ys), max(xs), max(ys))}
    return out


def _walk(node):
    yield node
    for x in node[1:]:
        if isinstance(x, list):
            yield from _walk(x)


# ------------------------------------------------------------------------------------- sheet surgery
def top_blocks(text: str) -> list:
    """[(tag, block text incl. its leading tab and trailing newline)] for every depth-1 node, by paren
    depth (strings skipped): the emitter indents lib_symbols' children at depth 1 too."""
    out, depth, i, start, in_str = [], 0, 0, None, False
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
            if depth == 2:
                start = text.rfind("\n", 0, i) + 1
        elif c == ")":
            if depth == 2:
                end = i + 1
                if end < len(text) and text[end] == "\n":
                    end += 1
                blk = text[start:end]
                out.append((re.match(r"\s*\((\w+)", blk).group(1), blk))
            depth -= 1
        i += 1
    return out


def _prop(block: str, name: str) -> str | None:
    m = re.search(r'\(property "' + re.escape(name) + r'" "((?:[^"\\]|\\.)*)"', block)
    return m.group(1) if m else None


def _lib_id(block: str) -> str:
    return re.search(r'\(lib_id "([^"]*)"\)', block).group(1)


def place_symbol(block: str, x: float, y: float, fields: dict) -> str:
    """The instance moved to (x, y) at rotation 0 without mirror; Reference / Value placed per `fields`
    ({name: (x, y, justify)}), every other property moved to the origin (they are hidden)."""
    block = re.sub(r"^\t\t\(at [^)]*\)", f"\t\t(at {_f(x)} {_f(y)} 0)", block, count=1, flags=re.MULTILINE)
    block = re.sub(r"^\t\t\(mirror [^)]*\)\n", "", block, flags=re.MULTILINE)

    def prop(m):
        name = m.group(2)
        body = m.group(3)
        if name in fields:
            fx, fy, just = fields[name]
            body = re.sub(r"\(at [^)]*\)", f"(at {_f(fx)} {_f(fy)} 0)", body, count=1)
            body = re.sub(r"\(justify [^)]*\)", f"(justify {just})", body) if "(justify" in body else \
                body.replace("(effects (font (size 1.27 1.27))", f"(effects (font (size 1.27 1.27)) (justify {just})")
        else:
            body = re.sub(r"\(at [^)]*\)", f"(at {_f(x)} {_f(y)} 0)", body, count=1)
        return m.group(1) + body
    return re.sub(r'(\t\t\(property "((?:[^"\\]|\\.)*)" "(?:[^"\\]|\\.)*"\n)(.*?\n\t\t\)\n)', prop, block, flags=re.DOTALL)


def _label(kind: str, text: str, x: float, y: float, out_dir: tuple, uid: str) -> str:
    """A label at a stub end, its text running away from the part."""
    dx, dy = out_dir
    angle, just = ((0, "left") if dx > 0.5 else (180, "right") if dx < -0.5 else
                   (90, "left") if dy < -0.5 else (270, "right"))
    if kind == "global_label":
        return (f'\t(global_label "{text}"\n\t\t(shape passive)\n\t\t(at {_f(x)} {_f(y)} {angle})\n'
                f"\t\t(fields_autoplaced yes)\n\t\t(effects (font (size 1.27 1.27)) (justify {just}))\n"
                f'\t\t(uuid "{uid}")\n\t\t(property "Intersheetrefs" "${{INTERSHEET_REFS}}"\n'
                f"\t\t\t(at {_f(x)} {_f(y)} 0)\n\t\t\t(effects (font (size 1.27 1.27)) (justify {just}) (hide yes))\n"
                f"\t\t)\n\t)\n")
    return (f'\t(label "{text}"\n\t\t(at {_f(x)} {_f(y)} {angle})\n'
            f"\t\t(effects (font (size 1.27 1.27)) (justify {just} bottom))\n\t\t(uuid \"{uid}\")\n\t)\n")


def _wire(a, b, uid) -> str:
    return (f"\t(wire\n\t\t(pts (xy {_f(a[0])} {_f(a[1])}) (xy {_f(b[0])} {_f(b[1])}))\n"
            f'\t\t(stroke (width 0) (type default))\n\t\t(uuid "{uid}")\n\t)\n')


def _nc(p, uid) -> str:
    return f'\t(no_connect\n\t\t(at {_f(p[0])} {_f(p[1])})\n\t\t(uuid "{uid}")\n\t)\n'


def label_names(nl: Netlist) -> dict:
    """net name -> (label kind, drawn text)."""
    out, k = {}, 0
    for name in sorted(nl.nets, key=lambda n: min((_natkey(r), _natkey(p)) for r, p in nl.nets[n])):
        if name.startswith("unconnected-("):
            continue
        if is_auto(name):
            k += 1
            out[name] = ("label", f"N{k}")
        elif is_local(name):
            out[name] = ("label", display(name))
        else:
            out[name] = ("global_label", name)
    return out


def _flag_block(lib_flag: str, ref: str, x: float, y: float, root_uuid: str) -> str:
    uid = _uid("flag", ref)
    return (f'\t(symbol\n\t\t(lib_id "{lib_flag}")\n\t\t(at {_f(x)} {_f(y)} 0)\n\t\t(unit 1)\n'
            "\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)\n\t\t(dnp no)\n"
            f'\t\t(uuid "{uid}")\n'
            f'\t\t(property "Reference" "{ref}"\n\t\t\t(at {_f(x)} {_f(y - 1.905)} 0)\n'
            "\t\t\t(effects (font (size 1.27 1.27)) (hide yes))\n\t\t)\n"
            f'\t\t(property "Value" "PWR_FLAG"\n\t\t\t(at {_f(x + 1.27)} {_f(y - 3.81)} 0)\n'
            "\t\t\t(effects (font (size 1.27 1.27)) (justify left))\n\t\t)\n"
            f'\t\t(pin "1" (uuid "{_uid("flagpin", ref)}"))\n'
            f'\t\t(instances\n\t\t\t(project ""\n\t\t\t\t(path "/{root_uuid}"\n\t\t\t\t\t(reference "{ref}")\n'
            "\t\t\t\t\t(unit 1)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)\n")


def _out_dir(angle: float) -> tuple:
    """Sheet-space unit vector pointing AWAY from the body for a lib pin of this angle (lib y is up)."""
    a = math.radians(angle)
    return (round(-math.cos(a)), round(math.sin(a)))


def _field_spots(box: tuple, x: float, y: float, sides: set, nlines: int = 2) -> dict:
    """Reference / Value beside the body on a side no pin leaves from (sheet coords)."""
    xmin, ymin, xmax, ymax = box                       # library coords
    top, bot = y - ymax, y - ymin                      # sheet y of the box's top / bottom edge
    cy = (top + bot) / 2
    if "right" not in sides:
        return {"Reference": (x + xmax + 1.27, cy - 1.27, "left"), "Value": (x + xmax + 1.27, cy + 1.27, "left")}
    if "left" not in sides:
        return {"Reference": (x + xmin - 1.27, cy - 1.27, "right"), "Value": (x + xmin - 1.27, cy + 1.27, "right")}
    if "up" not in sides:
        return {"Reference": (x + xmin, top - 3.81, "left"), "Value": (x + xmin, top - 1.27, "left")}
    return {"Reference": (x + xmin, bot + 1.27 + STUB, "left"), "Value": (x + xmin, bot + 3.81 + STUB, "left")}


def soup(shipped: Path) -> str:
    """The label-soup sheet text for a shipped sheet."""
    text = Path(shipped).read_text()
    nl = load_netlist(shipped)
    geo = lib_geometry(text)
    names = label_names(nl)
    blocks = top_blocks(text)
    header_end = text.index("\t(lib_symbols")
    header = text[:header_end]
    root_uuid = re.search(r'^\t\(uuid "([^"]*)"\)', text, re.MULTILINE).group(1)
    lib = next(b for t, b in blocks if t == "lib_symbols")
    tail = "".join(b for t, b in blocks if t == "sheet_instances")
    parts = {}
    for t, b in blocks:
        if t != "symbol":
            continue
        ref = _prop(b, "Reference")
        if ref and not ref.startswith("#"):
            parts[ref] = b
    if set(parts) != set(nl.comps):
        raise SystemExit(f"sheet parts {sorted(parts)} != netlist parts {sorted(nl.comps)}")
    if any(re.search(r"\(unit [2-9]\)", b) for b in parts.values()):
        raise SystemExit("multi-unit parts are not supported by the label-soup renderer")
    flag_lib = next((m for m in re.findall(r'^\t\(symbol "([^"]*PWR_FLAG)"', lib, re.MULTILINE)), None)
    need_flag = []
    for n, nodes in sorted(nl.nets.items()):
        types = [nl.pintype.get(x, "") for x in nodes]
        if any(t.startswith("power_in") for t in types) and not any(t.startswith("power_out") for t in types):
            need_flag.append(n)
    if need_flag and not flag_lib:
        raise SystemExit("a PWR_FLAG is needed but the sheet carries no PWR_FLAG lib symbol")

    refs = sorted(parts, key=_natkey)
    longest = max([len(v[1]) for v in names.values()] + [4])
    margin = STUB + longest * FONT_W + 4.0
    boxes = {r: geo[_lib_id(parts[r])]["box"] for r in refs}
    cell_w = _snap(max(b[2] - b[0] for b in boxes.values()) + 2 * margin + 10)
    cols = max(1, math.ceil(math.sqrt(len(refs) + (1 if need_flag else 0))))
    x0, y0 = 25.4, 25.4
    n_rows = math.ceil((len(refs) + (1 if need_flag else 0)) / cols)
    row_h = [_snap(max([boxes[r][3] - boxes[r][1] for r in refs[k * cols:(k + 1) * cols]] + [8.0]) + 2 * margin + 6)
             for k in range(n_rows)]                     # each row as tall as its tallest part
    row_y = [y0 + sum(row_h[:k]) for k in range(n_rows)]
    out_sym, out_draw = [], []
    for i, ref in enumerate(refs):
        lib_id = _lib_id(parts[ref])
        g = geo[lib_id]
        xmin, ymin, xmax, ymax = g["box"]
        cx = x0 + (i % cols + 0.5) * cell_w
        cy = row_y[i // cols] + row_h[i // cols] / 2
        sx = _snap(cx - (xmin + xmax) / 2)
        sy = _snap(cy + (ymin + ymax) / 2)
        sides = set()
        for num, (px, py, a, _) in g["pins"].items():
            d = _out_dir(a)
            sides.add({(1, 0): "right", (-1, 0): "left", (0, -1): "up", (0, 1): "down"}[d])
        out_sym.append(place_symbol(parts[ref], sx, sy, _field_spots(g["box"], sx, sy, sides)))
        for num, (px, py, a, _) in sorted(g["pins"].items(), key=lambda kv: _natkey(kv[0])):
            end = (sx + px, sy - py)
            try:
                net = nl.net_of(ref, num)
            except KeyError:
                continue
            if is_nc(nl, ref, num, net):
                out_draw.append(_nc(end, _uid("nc", ref, num)))
                continue
            d = _out_dir(a)
            stub = (end[0] + STUB * d[0], end[1] + STUB * d[1])
            kind, txt = names[net]
            out_draw.append(_wire(end, stub, _uid("stub", ref, num)))
            out_draw.append(_label(kind, txt, stub[0], stub[1], d, _uid("label", ref, num)))
    if need_flag:
        i = len(refs)
        cx = x0 + (i % cols + 0.5) * cell_w
        cy = row_y[i // cols] + row_h[i // cols] / 2
        fpx, fpy, fa, _ = geo[flag_lib]["pins"]["1"]
        for k, net in enumerate(need_flag):
            fx = _snap(cx - (len(need_flag) - 1) * 7.62 + k * 15.24)
            fy = _snap(cy)
            ref = f"#FLG{k + 1:02d}"
            out_sym.append(_flag_block(flag_lib, ref, fx, fy, root_uuid))
            end = (fx + fpx, fy - fpy)
            d = _out_dir(fa)
            stub = (end[0] + STUB * d[0], end[1] + STUB * d[1])
            kind, txt = names[net]
            out_draw.append(_wire(end, stub, _uid("stub", ref)))
            out_draw.append(_label(kind, txt, stub[0], stub[1], d, _uid("label", ref)))
    w, h = x0 * 2 + cols * cell_w, y0 * 2 + sum(row_h)
    paper = "A4" if (w <= 297 and h <= 210) else "A3" if (w <= 420 and h <= 297) else f"User {w:.0f} {h:.0f}"
    header = re.sub(r'\(paper "[^"]*"\)', f'(paper "{paper}")' if " " not in paper else
                    f"(paper {paper})", header)
    header = header.replace('(generator "kicad_mcp_sch_gd")', '(generator "reader_task_110_label_soup")')
    return header + lib + "".join(out_sym) + "".join(out_draw) + tail + ")\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("shipped")
    ap.add_argument("out")
    a = ap.parse_args()
    Path(a.out).write_text(soup(Path(a.shipped)))
    print(a.out)


if __name__ == "__main__":
    main()
