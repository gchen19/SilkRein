"""SR-3598 — build the defect-kind salience ballot (SR-3584 part B): sealed key, one local HTML page.

usage (repo root, kicad_mcp/.venv/bin/python):
  build_ballot.py key                pairs.json + seed -> sealed/key.json (no images)
  build_ballot.py kit [--kit DIR]    DIR/ballot/{index.html,img/}, DIR/sealed/{key,build}.json, DIR/README.md

The page is ballot 2's (SR-3432) with one change of wording: the voter is told to judge at the fitted
whole-sheet view and not to hunt at full zoom (PREREGISTRATION.md says why). One view per side, the
rendered PNG itself (re-encoded from pixels, so no metadata chunk survives). Pairs are p01..pNN in a seeded order and
sides are A / B by a seeded coin; `leaks()` refuses a page or an image name that says which side is
which. The criteria shown are prompts/judge_schematic.md's priorities and TIE rule, verbatim.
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
REPO = HERE.parents[1]
from select_pairs import KINDS

PAIRS = HERE / "pairs.json"
KEY = HERE / "sealed/key.json"
STORE = Path.home() / "silkroute-eval-data/sch_ballot3_3598"
DEFAULT_KIT = STORE / "kit"
ANSWERS_NAME = "sch_ballot3_answers.json"
PROMPT = REPO / "experiments/authoring_ab_1792/prompts/judge_schematic.md"
FORBIDDEN = re.compile(
    r"fable|opus|sonnet|haiku|claude|anthropic|authoring_ab|experiments/|/home/|\bbase\b|(?<![</])\bhead\b|"
    r"\bmain\b|control|identical|ctl_|\bclean\b|defect|inject|salience|scorer|lethal|cosmetic|\bd\d\d_|"
    r"3598|3584|3597|wire_|label_|annotation_|power_glyph|_body|pin_stub|unconnected|"
    + "|".join(sorted({*KINDS, *(v[0] for v in KINDS.values())})), re.IGNORECASE)


def make_key(doc: dict) -> dict:
    """Seeded order and side assignment, deterministic in pairs.json alone."""
    rng = random.Random(doc["seed"] + ":key")
    order = [p["id"] for p in doc["pairs"]]
    rng.shuffle(order)
    by_id = {p["id"]: p for p in doc["pairs"]}
    key = {}
    for i, pid in enumerate(order, 1):
        names = sorted(by_id[pid]["sides"])
        names = names * 2 if len(names) == 1 else (names[::-1] if rng.random() < 0.5 else names)
        key[f"p{i:02d}"] = {"pair": pid, "A": names[0], "B": names[1]}
    return key


def leaks(text: str) -> list:
    return sorted({m.group(0) for m in FORBIDDEN.finditer(text)})


def criteria() -> str:
    text = PROMPT.read_text()
    body = text[text.index("Priorities, in order:"):text.index("Write your answer")].strip()
    return body.replace("answer TIE", "answer Tie")


def page(data: dict) -> str:
    html = (HERE / "ballot_template.html").read_text()
    html = html.replace("/*CRITERIA*/", criteria().replace("&", "&amp;").replace("<", "&lt;"))
    html = html.replace("/*ANSWERS_NAME*/", ANSWERS_NAME)
    return html.replace("/*DATA*/", json.dumps(data, separators=(",", ":")).replace("</", "<\\/"))


def cmd_key(a):
    KEY.parent.mkdir(exist_ok=True)
    key = make_key(json.loads(PAIRS.read_text()))
    KEY.write_text(json.dumps(key, indent=1) + "\n")
    print(f"{len(key)} pairs -> {KEY}")


def cmd_kit(a):
    from PIL import Image
    doc = json.loads(PAIRS.read_text())
    key = make_key(doc)
    if not KEY.exists() or json.loads(KEY.read_text()) != key:
        raise SystemExit(f"{KEY} is not what pairs.json + seed give; run `build_ballot.py key` first")
    by_id = {p["id"]: p for p in doc["pairs"]}
    kit = Path(a.kit)
    ballot = kit / "ballot"
    shutil.rmtree(ballot, ignore_errors=True)
    (ballot / "img").mkdir(parents=True)
    data = {"ballot_id": doc["ballot_id"], "build": "", "answers_name": ANSWERS_NAME, "pairs": []}
    digest, n_bytes = hashlib.sha256(), 0
    for pid, k in key.items():
        entry = {"id": pid}
        for letter in "AB":
            side = by_id[k["pair"]]["sides"][k[letter]]
            src = STORE / side["png"]
            if hashlib.sha256(src.read_bytes()).hexdigest() != side["sha256"]:
                raise SystemExit(f"{src} changed since pairs.json was written")
            dst = ballot / "img" / f"{pid}_{letter.lower()}.png"
            with Image.open(src) as im:
                rgb = im.convert("RGB")
                Image.frombytes("RGB", rgb.size, rgb.tobytes()).save(dst, "PNG", optimize=True)
                digest.update(rgb.tobytes())
            n_bytes += dst.stat().st_size
            entry[letter.lower()] = {"panels": [{"name": "Sheet", "label": "whole sheet",
                                                 "src": f"img/{dst.name}", "w": rgb.width, "h": rgb.height}]}
        data["pairs"].append(entry)
    data["build"] = digest.hexdigest()[:12]
    html = page(data)
    bad = leaks(html) + leaks(" ".join(p.name for p in (ballot / "img").iterdir()))
    if bad:
        raise SystemExit(f"REFUSED: the page would name {bad}")
    (ballot / "index.html").write_text(html)
    (kit / "sealed").mkdir(exist_ok=True)
    shutil.copy(KEY, kit / "sealed/key.json")
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
    info = {"ballot_id": doc["ballot_id"], "build": data["build"], "git_head": head, "pairs": len(key),
            "image_bytes": n_bytes, "page_bytes": len(html.encode())}
    (kit / "sealed/build.json").write_text(json.dumps(info, indent=1) + "\n")
    (kit / "answers").mkdir(exist_ok=True)
    (kit / "README.md").write_text(f"""# Schematic pair ballot 3

Open `ballot/index.html` in a browser (double-click it, or `xdg-open {ballot / 'index.html'}`).
{len(key)} pairs. Answers are kept in the browser as you go, so you can stop and come back.
When done, click **Download answers JSON** and move `{ANSWERS_NAME}` into `{kit / 'answers'}/`.

Do not open `sealed/` before the answers are in: it says which drawing is which.

Scoring (after): `kicad_mcp/.venv/bin/python experiments/human_anchor_sch3_3598/score_ballot.py`
""")
    print(f"kit -> {kit}  ({len(key)} pairs, {n_bytes / 1e6:.1f} MB images, build {data['build']})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["key", "kit"])
    ap.add_argument("--kit", default=str(DEFAULT_KIT))
    a = ap.parse_args()
    {"key": cmd_key, "kit": cmd_kit}[a.cmd](a)
