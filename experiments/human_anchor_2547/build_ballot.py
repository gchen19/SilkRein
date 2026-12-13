"""SR-2547 — build the second engineer ballot: sealed key, panel images, one local HTML page.

usage (repo root, kicad_mcp/.venv/bin/python):
  build_ballot.py key                      pairs.json + seed -> sealed/key.json (no KiCad, no images)
  build_ballot.py kit [--kit DIR] [--work DIR]
                                           render every side with harness/pcb_stimulus.py and write
                                           DIR/ballot/{index.html,img/}, DIR/sealed/key.json, DIR/README.md
  build_ballot.py docs [--kit DIR]         rewrite DIR/README.md and DIR/score.sh only

The page shows what the judge is sent — pcb_stimulus.py's FRONT VIEW and one panel per copper layer,
with the same labels — as separate views at the 400 dpi the stack is composed from, instead of one
stack reduced to the vision limit. Nothing in the page, the image names or the image metadata says
which board is which: pairs are p01..pNN in a seeded order, sides are A / B by a seeded coin, and
`leaks()` refuses a page that names a model, an arm, a round, a variant or a path. The key is written
to a directory the page never references.

Boards: an arm side is the committed board, copied; a planted side is rebuilt from the manifest by
`planted.py build` (both sides through the same `kicad-cli pcb drc --refill-zones`). No router, no API.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import anchor_lib as L  # noqa: E402

PAIRS = HERE / "pairs.json"
KEY = HERE / "sealed/key.json"
DEFAULT_KIT = Path.home() / "silkroute-eval-data/pcb_anchor2_2547"
ANSWERS_NAME = "pcb_anchor2_answers.json"
# Identity that must not reach the page or a file name. Checked on the page with the embedded
# render data removed from nothing: the whole text, lower-cased.
FORBIDDEN = re.compile(
    r"fable|opus|sonnet|haiku|claude|anthropic|runs_r|authoring_ab|experiments/|/home/|\bE[567]\b|E[567]_|"
    r"\barm\b|round[ -]?\d|planted|defect|clean|control|identical|decap|open_net|gnd_|signal_on|extra_vias|"
    r"xtal_|ortho_|narrowed|inboard|rp2040|daq_node|afe4ch|2542|2541|2559", re.I)


def make_key(pairs: dict) -> dict:
    """Seeded presentation: the order of the pairs and which side is A (left). Deterministic in
    pairs.json alone, so the committed key is the one any rebuild shows."""
    rng = random.Random(pairs["seed"])
    order = [p["id"] for p in pairs["pairs"]]
    rng.shuffle(order)
    by_id = {p["id"]: p for p in pairs["pairs"]}
    # Planted pairs are balanced, not tossed: the unchanged board is A on exactly half of them, so a
    # habit of answering A (or B) cannot pass for detection. Which half is seeded.
    planted = [pid for pid in order if by_id[pid]["class"].startswith("planted")]
    swapped = set(rng.sample(planted, len(planted) // 2))
    key = {}
    for i, pid in enumerate(order, 1):
        names = sorted(by_id[pid]["sides"])
        if len(names) == 1:
            names = names * 2
        elif pid in swapped if pid in planted else rng.random() < 0.5:
            names.reverse()
        key[f"p{i:02d}"] = {"pair": pid, "A": names[0], "B": names[1]}
    return key


def leaks(text: str) -> list:
    return sorted({m.group(0) for m in FORBIDDEN.finditer(text)})


def page(data: dict, criteria: str) -> str:
    html = (HERE / "ballot_template.html").read_text()
    html = html.replace("/*CRITERIA*/", criteria.replace("&", "&amp;").replace("<", "&lt;"))
    html = html.replace("/*ANSWERS_NAME*/", ANSWERS_NAME)
    return html.replace("/*DATA*/", json.dumps(data, separators=(",", ":")).replace("</", "<\\/"))


def criteria() -> str:
    """The three priorities and the TIE rule of prompts/judge_pcb.md, verbatim; the stimulus
    paragraph and the output-format line are the page's own instructions."""
    text = (L.AB / "prompts/judge_pcb.md").read_text()
    body = text[text.index("Priorities, in order:"):text.index("Write your answer")].strip()
    return body.replace("answer TIE", "answer Tie")


def _run(cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if r.returncode:
        raise SystemExit(f"FAILED {' '.join(map(str, cmd))}\n{r.stdout[-800:]}\n{r.stderr[-800:]}")
    return r.stdout


def render_sides(pairs: dict, work: Path, reuse: bool = False) -> dict:
    """{side spec as JSON: dir holding pcb.png, pcb_<layer>.png and pcb_stimulus.json}."""
    import os
    env = {**os.environ, "PYTHONPATH": str(L.REPO / "kicad_mcp")}
    out, subset = {}, {}
    for p in pairs["pairs"]:
        for s in p["sides"].values():
            spec = json.dumps({k: s[k] for k in ("arm", "planted") if k in s}, sort_keys=True)
            if "planted" in s:
                board, vid = s["planted"]
                subset.setdefault(board, set())
                if vid != "clean":
                    subset[board].add(vid)
                out[spec] = work / "planted/boards" / board / vid / "_eval"
            else:
                out[spec] = work / "arms" / Path(s["arm"]).relative_to("experiments/authoring_ab_1792")
    if reuse and all((d / "pcb_stimulus.json").exists() for d in out.values()):
        print("reusing every render under", work)
        return out
    sub = work / "planted_subset.json"
    work.mkdir(parents=True, exist_ok=True)
    sub.write_text(json.dumps({b: sorted(v) for b, v in sorted(subset.items())}, indent=1))
    planted = L.PLANTED / "planted.py"
    args = ["--out", work / "planted", "--subset", sub, "--boards", *sorted(subset)]
    r = subprocess.run([sys.executable, str(planted), "build", *map(str, args)], capture_output=True, text=True, env=env)
    print(r.stdout.strip()[-600:])
    if r.returncode:      # planted.py exits 1 when a rebuilt board's DRC is not the manifest's
        raise SystemExit(f"planted.py build: a variant's DRC drifted from the manifest\n{r.stderr[-600:]}")
    print(_run([sys.executable, planted, "render", *args], env=env).strip()[-300:])
    for spec, d in sorted(out.items()):
        s = json.loads(spec)
        if "arm" in s and not (d / "pcb_stimulus.json").exists():
            src = L.REPO / s["arm"]
            circuit = src.parent.name
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy(src / f"{circuit}.kicad_pcb", d)          # a copy: nothing is written beside a committed arm
            if (src / f"{circuit}.kicad_pro").exists():
                shutil.copy(src / f"{circuit}.kicad_pro", d)
            _run([sys.executable, L.AB / "harness/pcb_stimulus.py", d / f"{circuit}.kicad_pcb", d], env=env)
            print("rendered", s["arm"], flush=True)
    return out


def side_panels(d: Path) -> list:
    """[(panel name, label, PNG path)] of one rendered side, as pcb_stimulus.stack_image stacks them."""
    sys.path.insert(0, str(L.AB / "harness"))
    import pcb_stimulus
    meta = json.loads((d / "pcb_stimulus.json").read_text())
    if meta.get("refuse"):
        raise SystemExit(f"{d}: {meta['refuse']}")
    st = meta["pcb_stimulus"]
    return [(n, pcb_stimulus.panel_label(n, st["back_footprints"]),
             d / ("pcb.png" if n == pcb_stimulus.FRONT else f"pcb_{n.replace('.', '_')}.png")) for n in st["panels"]]


def cmd_key(a):
    key = make_key(json.loads(PAIRS.read_text()))
    KEY.parent.mkdir(exist_ok=True)
    KEY.write_text(json.dumps(key, indent=1) + "\n")
    print(f"{len(key)} pairs -> {KEY}")


def cmd_kit(a):
    from PIL import Image
    pairs = json.loads(PAIRS.read_text())
    key = make_key(pairs)
    if not KEY.exists() or json.loads(KEY.read_text()) != key:
        raise SystemExit(f"{KEY} is not what pairs.json + seed give; run `build_ballot.py key` and commit it first")
    kit, work = Path(a.kit), Path(a.work)
    by_id = {p["id"]: p for p in pairs["pairs"]}
    dirs = render_sides(pairs, work, a.reuse_renders)
    ballot = kit / "ballot"
    shutil.rmtree(ballot, ignore_errors=True)
    (ballot / "img").mkdir(parents=True)
    data = {"ballot_id": pairs["ballot_id"], "build": "", "answers_name": ANSWERS_NAME, "pairs": []}
    digest, n_img, n_bytes = hashlib.sha256(), 0, 0
    for pid, k in key.items():
        entry = {"id": pid}
        for letter in "AB":
            s = by_id[k["pair"]]["sides"][k[letter]]
            spec = json.dumps({x: s[x] for x in ("arm", "planted") if x in s}, sort_keys=True)
            panels = []
            for i, (name, label, src) in enumerate(side_panels(dirs[spec]), 1):
                dst = ballot / "img" / f"{pid}_{letter.lower()}_{i}.png"
                with Image.open(src) as im:        # re-encoded from pixels: no metadata chunk survives
                    rgb = im.convert("RGB")
                    Image.frombytes("RGB", rgb.size, rgb.tobytes()).save(dst, "PNG", optimize=True)
                    digest.update(rgb.tobytes())
                    panels.append({"name": name, "label": label, "src": f"img/{dst.name}", "w": rgb.width, "h": rgb.height})
                n_img += 1
                n_bytes += dst.stat().st_size
            entry[letter.lower()] = {"panels": panels}
        data["pairs"].append(entry)
    data["build"] = digest.hexdigest()[:12]
    html = page(data, criteria())
    bad = leaks(html) + leaks(" ".join(p.name for p in (ballot / "img").iterdir()))
    if bad:
        raise SystemExit(f"REFUSED: the page would name {bad}")
    (ballot / "index.html").write_text(html)
    (kit / "sealed").mkdir(exist_ok=True)
    shutil.copy(KEY, kit / "sealed/key.json")
    head = _run(["git", "-C", L.REPO, "rev-parse", "HEAD"]).strip()
    info = {"ballot_id": pairs["ballot_id"], "build": data["build"], "git_head": head, "pairs": len(key),
            "images": n_img, "image_bytes": n_bytes, "page_bytes": len(html.encode())}
    (kit / "sealed/build.json").write_text(json.dumps(info, indent=1) + "\n")
    write_docs(kit, len(key))
    print(json.dumps(info))
    print("open:", ballot / "index.html")


README = """# Second engineer ballot (SR-2547)

1. Open `{kit}/ballot/index.html` in a browser (a local file; nothing is uploaded, nothing is fetched).
   {n} pairs, 30-40 minutes, one sitting. Answers autosave in that browser.
2. Click **Download answers JSON** and move the file to `{kit}/answers/{name}`.
3. Score it:

       bash {kit}/score.sh

Do not open `sealed/` or the repo's `experiments/human_anchor_2547/` before step 2: they say which
board is which.
"""
# The scorer lives in the repo; the worktree that built this kit is removed when its PR merges, so
# look in the checkouts that will have it afterwards as well.
SCORE_SH = """#!/bin/bash
for r in "{repo}" "$HOME/SilkRoute-mcp" "$HOME/SilkRoute"; do
  if [ -f "$r/experiments/human_anchor_2547/score_ballot.py" ]; then
    PY="$HOME/SilkRoute/kicad_mcp/.venv/bin/python"; [ -x "$PY" ] || PY=python3
    exec "$PY" "$r/experiments/human_anchor_2547/score_ballot.py" "$@"
  fi
done
echo "score_ballot.py not found in any checkout (is the SR-2547 PR merged?)" >&2; exit 2
"""


def write_docs(kit: Path, n: int):
    (kit / "answers").mkdir(parents=True, exist_ok=True)
    (kit / "README.md").write_text(README.format(kit=kit, n=n, name=ANSWERS_NAME))
    (kit / "score.sh").write_text(SCORE_SH.format(repo=L.REPO))


def cmd_docs(a):
    write_docs(Path(a.kit), len(json.loads(KEY.read_text())))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("key", "kit", "docs"))
    ap.add_argument("--kit", default=str(DEFAULT_KIT), help="durable, uncommitted home of the ballot")
    ap.add_argument("--work", help="scratch for boards and renders (default: kicad_mcp/renders/pcb/<today>/human-anchor-2547)")
    ap.add_argument("--reuse-renders", action="store_true", help="kit: skip rebuilding and re-rendering when --work already holds every side (a page-only change)")
    a = ap.parse_args(argv)
    if a.cmd == "kit" and not a.work:
        sys.path.insert(0, str(L.REPO / "kicad_mcp"))
        from kicad_mcp.render_dir import category_render_dir
        a.work = str(category_render_dir("pcb", "human-anchor-2547"))
    return {"key": cmd_key, "kit": cmd_kit, "docs": cmd_docs}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main() or 0)
