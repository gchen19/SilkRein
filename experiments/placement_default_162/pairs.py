"""Blind pairs of the two placements of each board, drawn alike and without silkscreen.

    PYTHONPATH=<checkout>/kicad_mcp python pairs.py OUT TO [fresh|tuned|new]

TO/{p,q}/batch*/pair*/ holds A.png, B.png and CIRCUIT.md; judge q gets the sides of judge p swapped. TO.key.json
says which is which and must not be shown to a judge. Every batch has a control: one board on both sides."""

import json
import math
import random
import sys
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts the checkout's packages on the path)
from compare import ARMS, rulers, spec_of
from PIL import Image, ImageDraw, ImageFont
from silkrein.layout.authoring.pcb.floorplan.from_circuit import problem_from_circuit
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

BATCHES = 4
SCALE = 1800  # pixels along the longer side


def draw(pcb, problem):
    board = read_placed_board(pcb)
    x0, y0, x1, y1 = problem.rect
    dx, dy = x0 - board.outline[0], y0 - board.outline[1]
    poses = {r: (p.at[0] + dx, p.at[1] + dy, p.rot) for r, p in board.parts.items()}
    seen = rulers.Board(problem, poses, {r: p.courtyard_local for r, p in board.parts.items()})
    k, m = (SCALE - 60) / max(x1 - x0, y1 - y0), 30
    at = lambda x, y: (m + (x - x0) * k, m + (y - y0) * k)
    im = Image.new("RGB", (int((x1 - x0) * k) + 2 * m, int((y1 - y0) * k) + 2 * m), "white")
    d = ImageDraw.Draw(im)
    for area in problem.keepouts:
        d.polygon([at(*p) for p in area], fill="#dddddd", outline="#999999")
    d.polygon([at(*p) for p in problem.outline], outline="black", width=4)
    many = {n for n, nodes in problem.nets().items() if len({r for r, _ in nodes}) >= 5}
    for p in problem.parts:
        a = seen.box(p.ref)
        d.rectangle([*at(a[0], a[1]), *at(a[2], a[3])], fill="#eef1fa", outline="#7080a0", width=2)
        turn = poses[p.ref][2]
        for q in p.pads:
            u, v = seen.pad_at(p.ref, q)
            corners = [(sx * q.w / 2, sy * q.h / 2) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            shape = [(u + rulers.turned(*c, turn)[0], v + rulers.turned(*c, turn)[1]) for c in corners]
            fill = "#999999" if "GND" in q.net.upper() else "#e08a3c" if q.net in many else "#3f9f4f"
            d.polygon([at(*c) for c in shape], fill=fill if q.net else "#cccccc")
    for net, a, b in rulers.ratsnest(seen):
        d.line([*at(*a), *at(*b)], fill="#e08000" if net in many else "#1040d0", width=3)
    for p in problem.parts:
        a = seen.box(p.ref)
        w, h = (a[2] - a[0]) * k, (a[3] - a[1]) * k
        size = max(16, min(36, int(min(max(w, h) / (0.62 * len(p.ref)), min(w, h) * 0.8))))
        d.text(at((a[0] + a[2]) / 2, (a[1] + a[3]) / 2), p.ref, fill="black", anchor="mm",
               font=ImageFont.load_default(size), stroke_width=3, stroke_fill="white")
    return im


def circuit(spec):
    size = spec["board"].get("size_mm")
    out = [f"Board {size[0]:g} x {size[1]:g} mm, {spec['board'].get('layers', 2)} copper layers." if size else ""]
    out += ["", "Parts:", ""]
    out += [f"- {p['ref']}: {p.get('value', '')} ({p.get('footprint', '')})"
            + (f" - {p['purpose']}" if p.get("purpose") else "") for p in spec["parts"]]
    out += ["", "Nets:", ""]
    for n in spec["nets"]:
        nodes = [f"{x[0]}.{x[1]}" if isinstance(x, list) else f"{x['ref']}.{x['pin']}" for x in n["nodes"]]
        out.append(f"- {n['name']}: {' '.join(nodes)}")
    return "\n".join(out) + "\n"


def main():
    out, to, which = Path(sys.argv[1]), Path(sys.argv[2]), (sys.argv[3:] or ["fresh"])[0]
    placed = json.loads((out / "placed.json").read_text())
    names = [n for n, r in placed.items() if r["set"] == which and all(r[a].get("legal") for a in ARMS)]
    rng, key = random.Random(162), {}
    rng.shuffle(names)
    batches = [[(n, False) for n in names[i::BATCHES]] for i in range(BATCHES)]
    for i, batch in enumerate(batches):  # its control is a board another batch judges
        batch.append((batches[(i + 1) % BATCHES][0][0], True))
        rng.shuffle(batch)
    for i, batch in enumerate(batches):
        for n, (name, control) in enumerate(batch):
            spec = spec_of(name)
            problem = problem_from_circuit(parse_spec(spec))
            pics = {a: draw(out / a / name / f"{name}.kicad_pcb", problem) for a in ARMS}
            sides = [ARMS[1], ARMS[1]] if control else list(ARMS)
            if rng.random() < 0.5:
                sides.reverse()
            for judge in "pq":
                folder = to / judge / f"batch{i}" / f"pair{n}"
                folder.mkdir(parents=True, exist_ok=True)
                for side, arm in zip("AB", sides if judge == "p" else sides[::-1], strict=True):
                    pics[arm].save(folder / f"{side}.png")
                (folder / "CIRCUIT.md").write_text(circuit(spec))
                a, b = sides if judge == "p" else sides[::-1]
                key[f"{judge}/batch{i}/pair{n}"] = {"board": name, "control": control, "A": a, "B": b}
    Path(f"{to}.key.json").write_text(json.dumps(key, indent=1))
    print(len(names), "boards;", [len(b) for b in batches], "pairs a batch;", math.ceil(len(key)), "views")


if __name__ == "__main__":
    main()
