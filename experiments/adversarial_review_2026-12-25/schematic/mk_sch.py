"""Write a flat .kicad_sch (one global label per pin, no layout search) from a small spec, in ms.

usage: mk_sch.py SPEC.json OUT_DIR NAME [SYMBOL_DIR]
SPEC = {"parts":[{"ref","symbol","value","footprint?","props?"}], "nets":{"NET":["U1.3",...]}}
"""
import json, re, sys, uuid
from pathlib import Path

NS = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")


def block(text, start):
    d, i, q = 0, start, False
    while True:
        c = text[i]
        if q:
            if c == "\\":
                i += 1
            elif c == '"':
                q = False
        elif c == '"':
            q = True
        elif c == "(":
            d += 1
        elif c == ")":
            d -= 1
            if d == 0:
                return text[start:i + 1]
        i += 1


def lib_symbol(symdir, lib_id):
    lib, name = lib_id.split(":")
    text = (Path(symdir) / f"{lib}.kicad_sym").read_text()

    def get(n):
        m = re.search(r'\n\s*\(symbol "%s"' % re.escape(n), text)
        return block(text, text.index("(", m.start()))
    b, want = get(name), name
    m = re.search(r'\(extends "([^"]+)"\)', b)
    if m:
        want, b = m.group(1), get(m.group(1))
    pins = []
    for um in re.finditer(r'\(symbol "%s_(\d+)_(\d+)"' % re.escape(want), b):
        ub = block(b, um.start())
        for pm in re.finditer(r"\(pin \w+ \w+", ub):
            pb = block(ub, pm.start())
            x, y = map(float, re.search(r"\(at ([-\d.]+) ([-\d.]+)", pb).groups())
            pins.append((int(um.group(1)), re.search(r'\(number "([^"]*)"', pb).group(1), x, y))
    b = b.replace(f'(symbol "{want}"', f'(symbol "{lib_id}"', 1).replace(f'(symbol "{want}_', f'(symbol "{name}_')
    return b, pins


def make(spec, out_dir, name, symdir="/usr/share/kicad/symbols"):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    root = str(uuid.uuid5(NS, name))
    net_of = {n: net for net, nodes in spec["nets"].items() for n in nodes}
    libs, body, k = {}, [], 0
    for p in spec["parts"]:
        if p["symbol"] not in libs:
            libs[p["symbol"]] = lib_symbol(symdir, p["symbol"])
        pins = libs[p["symbol"]][1]
        units = sorted({u for u, *_ in pins if u}) or [1]
        for u in units:
            X, Y = 50.8 + 101.6 * (k % 6), 50.8 + 101.6 * (k // 6)
            k += 1
            props = {"Reference": p["ref"], "Value": p.get("value", ""), "Footprint": p.get("footprint", ""),
                     "Datasheet": "~", **p.get("props", {})}
            ps = "".join(f'(property "{a}" "{v}" (at {X} {Y} 0) (effects (font (size 1.27 1.27))))' for a, v in props.items())
            mine = [q for q in pins if q[0] in (0, u)]
            pn = "".join(f'(pin "{n}" (uuid "{uuid.uuid5(NS, p["ref"] + str(u) + n)}"))' for _, n, _, _ in mine)
            body.append(f'(symbol (lib_id "{p["symbol"]}") (at {X} {Y} 0) (unit {u}) (exclude_from_sim no) (in_bom yes) '
                        f'(on_board yes) (dnp {"yes" if p.get("dnp") else "no"}) (uuid "{uuid.uuid5(NS, p["ref"] + str(u))}") {ps} {pn} '
                        f'(instances (project "{name}" (path "/{root}" (reference "{p["ref"]}") (unit {u})))))')
            for _, n, x, y in mine:
                at, net = (round(X + x, 4), round(Y - y, 4)), net_of.get(f'{p["ref"]}.{n}')
                uid = uuid.uuid5(NS, f'L{p["ref"]}{u}.{n}')
                if net:
                    body.append(f'(global_label "{net}" (shape input) (at {at[0]} {at[1]} 0) '
                                f'(effects (font (size 1.27 1.27)) (justify left)) (uuid "{uid}"))')
                else:
                    body.append(f'(no_connect (at {at[0]} {at[1]}) (uuid "{uid}"))')
    sch = (f'(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0") (uuid "{root}") (paper "A0") '
           f'(lib_symbols {" ".join(b for b, _ in libs.values())}) {" ".join(body)} '
           f'(sheet_instances (path "/" (page "1"))) (embedded_fonts no))')
    (out / f"{name}.kicad_sch").write_text(sch)
    pro = out / f"{name}.kicad_pro"
    pro.write_text(json.dumps({"meta": {"filename": pro.name, "version": 3}, "sheets": [[root, "Root"]]}))
    return out / f"{name}.kicad_sch"


if __name__ == "__main__":
    print(make(json.load(open(sys.argv[1])), *sys.argv[2:]))
