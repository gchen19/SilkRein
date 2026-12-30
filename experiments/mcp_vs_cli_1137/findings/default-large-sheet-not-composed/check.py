"""Over the part limit of the drafting rules (18, `rule_layout.MAX_PARTS`; #1123 proposes 25) the default `build_project`
gives a flat design to the search engine. Over 30 parts that makes one pass and selects nothing. Counted here: the parts that
no wire joins to another part, so that a reader must find their net by its name. Two builds, side by side: specs/b5_can.json
(32 parts) and specs/b6_motor.json (31 parts).

Parts without a wire, 2026-12-29, same circuit in each row:
             default   compose_sheets   sheet_layout="rule"   drawn by an agent without SilkRein
    b5_can   12 of 32        2                  1                     1
    b6_motor 17 of 31        3                  3                     7
    b7_esp32 23 of 40        4                  0                     6
    b8_relay 19 of 44        1                  0                     3
MOST is 7: the worst drawing of the three other columns (7 of 31). Time is not judged: a busy machine would decide it.
"""
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor

TITLE = "build_project: a flat design of more than 30 parts is drawn by the search engine, with many parts that no wire joins"
MOST, BRIEFS = 7, ("b5_can", "b6_motor")


def tree(text):
    stack = [[]]
    for m in re.finditer(r'"((?:\\.|[^"\\])*)"|([()])|([^\s()"]+)', text):
        if m[2] == "(":
            stack.append([])
        elif m[2]:
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(m[1] if m[1] is not None else m[3])
    return stack[0][0]


def kids(node, key):
    return [c for c in node if isinstance(c, list) and c and c[0] == key]


def val(node, key, default=None):
    found = kids(node, key)
    return found[0][1] if found else default


def pins_of(page):
    """{part: [(x, y) of its pins on the page]}"""
    lib, at = {}, {}
    for sym in kids(kids(page, "lib_symbols")[0], "symbol"):
        for unit in kids(sym, "symbol"):
            for pin in kids(unit, "pin"):
                x, y = map(float, kids(pin, "at")[0][1:3])
                lib.setdefault(sym[1], []).append((int(unit[1].split("_")[-2]), x, y))
    for s in kids(page, "symbol"):
        ref = next(p[2] for p in kids(s, "property") if p[1] == "Reference")
        if ref.startswith("#"):
            continue
        x0, y0, turn = map(float, kids(s, "at")[0][1:4])
        c, d, mirror = math.cos(math.radians(turn)), math.sin(math.radians(turn)), val(s, "mirror")
        for unit, x, y in lib.get(val(s, "lib_name", val(s, "lib_id")), []):
            if unit in (0, int(val(s, "unit", 1))):
                px, py = x * c - y * d, x * d + y * c
                px, py = (-px if mirror == "y" else px), (-py if mirror == "x" else py)
                at.setdefault(ref, []).append((round(x0 + px, 2), round(y0 - py, 2)))
    return at


def unwired(page):
    """(parts of the page, those that neither a wire nor a touching pin joins to another part)"""
    parts, up = pins_of(page), {}
    wires = [[tuple(map(float, p[1:3])) for p in kids(kids(w, "pts")[0], "xy")] for w in kids(page, "wire")]

    def root(p):
        while up.setdefault(p, p) != p:
            p = up[p]
        return p

    points = {p for w in wires for p in w} | {p for at in parts.values() for p in at}
    for (ax, ay), (bx, by) in wires:
        for p in points:
            x, y = p
            if (min(ax, bx) - .02 <= x <= max(ax, bx) + .02 and min(ay, by) - .02 <= y <= max(ay, by) + .02
                    and abs((bx - ax) * (y - ay) - (by - ay) * (x - ax)) < .05):
                up[root(p)] = root((ax, ay))
    on = {}
    for ref, at in parts.items():
        for p in at:
            on.setdefault(root(p), set()).add(ref)
    return set(parts), {r for r in parts if not any(r in refs and len(refs) > 1 for refs in on.values())}


def drawing(folder, want):
    seen, alone = set(), set()
    for f in sorted(folder.glob("*.kicad_sch")):
        here, lone = unwired(tree(f.read_text()))
        seen, alone = seen | here, alone | lone
    if seen != want:
        raise RuntimeError(f"not the parts of the spec on the sheets: {sorted(seen ^ want)}")
    return sorted(alone)


def judge(run, draw):
    """`draw` makes the drawing of one spec: draw(run, spec, path of the spec, folder)"""
    def one(brief):
        (run.tmp / brief).mkdir()
        own = type(run)(run.tmp / brief)  # its own numbered files: the two run side by side
        spec, path = run.spec(brief), own.tmp / "spec.json"
        path.write_text(json.dumps(spec))
        r = draw(own, spec, path, own.tmp / "p")
        if not r.get("ok"):
            raise RuntimeError(f"{brief} was not drawn: {str(r)[:800]}")
        refs = {p["ref"] for p in spec["parts"]}
        return drawing(own.tmp / "p", refs), len(refs)

    with ThreadPoolExecutor(2) as ex:
        rows = dict(zip(BRIEFS, ex.map(one, BRIEFS)))
    return {"fixed": all(len(alone) <= MOST for alone, _ in rows.values()),
            "measured": {b: f"{len(alone)} of {n} parts have no wire to another part" for b, (alone, n) in rows.items()}
            | {"which": {b: alone for b, (alone, _) in rows.items()}},
            "want": f"at most {MOST} parts of each design without a wire to another part"}


def check(run):
    return judge(run, lambda r, spec, path, out: r.tool(
        "build_project", {"spec": spec, "out_dir": str(out), "project_name": "p", "place_board": True}))


def control(run):
    """The same two by compose_sheets, which finds the blocks itself."""
    return judge(run, lambda r, spec, path, out: r.tool(
        "compose_sheets", {"spec_path": str(path), "out_dir": str(out), "project_name": "p"}))
