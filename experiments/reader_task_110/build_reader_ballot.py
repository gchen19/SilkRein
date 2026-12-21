"""#110 part C, step 2 — build the reader-task sheets and the ballot kit.

usage (repo root, kicad_mcp/.venv/bin/python):
  build.py sheets [CIRCUIT ...]       shipped sheet (the committed golden, re-emitted) + its label soup, per
                                      circuit: netlist check, ERC, renders at one dpi, questions
                                      -> STORE/work/<circuit>/, STORE/work/sheets.json,
                                         kicad_mcp/renders/schematic/<date>/reader_task_110_<circuit>/
  build.py kit [--session 1|2] [--both] [--kit DIR]
                                      one local HTML page, one sheet at a time, one question at a time;
                                      each circuit in ONE condition per session (AB/BA crossover, seeded)
                                      -> DIR/ballot/{index.html,img/}, DIR/sealed/key.json, DIR/README.md

Session 2 relabels every sheet (reader_questions.relabel_*: refs and local net names permuted, the drawing
otherwise identical) and re-renders it, so answers cannot be recalled verbatim (plan: the memory problem).
The page shows no condition, circuit or key; `leaks()` refuses a page that names one. The answer key, the
condition of each page sheet and the relabel maps go to DIR/sealed/, outside the repo, as in #118.

Only coded results are committed. Nothing here runs a human session.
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
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import label_soup
import reader_questions as Q

REPO = HERE.parents[1]
G = REPO / "kicad_mcp/tests/goldens/sch_gd_emit"
STORE = Path.home() / "silkroute-eval-data/reader_task_110"
WORK = STORE / "work"
SHEETS = WORK / "sheets.json"
SEED = "110:reader-task"
PILOT_CIRCUITS = ("crystal_load_caps", "ldo_3v3_board")
CONDITIONS = ("shipped", "soup")
MIN_PX = 1400          # the judge harness's floor (render_sheets.py): the shipped side's longer edge
BALLOT_ID = "sch_reading"
FORBIDDEN = re.compile(
    r"fable|opus|sonnet|haiku|claude|anthropic|experiments/|/home/|shipped|soup|\bbase\b|(?<![</])\bhead\b|golden|"
    r"control|condition|sealed_key|\"key\"|relabel|reader_task|\b110\b|"
    + "|".join(PILOT_CIRCUITS), re.IGNORECASE)


def emit_shipped(fx: str) -> str:
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    combo = json.loads((G / f"{fx}.combo.json").read_text())["combo"]
    txt = gh.emit_fixed(fx, combo)
    if gh.canonicalize(txt) != (G / f"{fx}.canon.sch").read_text():
        raise SystemExit(f"{fx}: emit is not the committed golden")
    return txt


def erc(sch: Path) -> dict:
    with tempfile.TemporaryDirectory() as td:
        out = Path(td, "erc.json")
        subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "-o", str(out), str(sch)],
                       capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
        d = json.loads(out.read_text())
    vs = [v for sh in d.get("sheets", []) for v in sh.get("violations", [])]
    types = {}
    for v in vs:
        types[f"{v['severity']}:{v['type']}"] = types.get(f"{v['severity']}:{v['type']}", 0) + 1
    return {"errors": sum(v["severity"] == "error" for v in vs),
            "warnings": sum(v["severity"] == "warning" for v in vs), "by_type": types}


def render(sch: Path, png: Path, dpi: int | None = None) -> tuple:
    """(dpi, (w, h)): crop=True as the judge harness; dpi None = the harness rule (longer edge >= MIN_PX)."""
    from kicad_mcp.rendering import render_schematic
    from PIL import Image
    with tempfile.TemporaryDirectory() as td:
        s = Path(td, "sheet.kicad_sch")
        shutil.copy(sch, s)
        if dpi is None:
            probe = render_schematic(s, Path(td, "probe.png"), dpi=150, crop=True)
            longest = max(Image.open(probe["pages"][0]).size)
            dpi = max(150, int(150 * MIN_PX / max(1, longest)) + 1)
        r = render_schematic(s, Path(td, "final.png"), dpi=dpi, crop=True)
        if not r.get("ok"):
            raise RuntimeError(f"{sch}: {r}")
        with Image.open(r["pages"][0]) as im:
            rgb = im.convert("RGB")
            Image.frombytes("RGB", rgb.size, rgb.tobytes()).save(png, "PNG", optimize=True)
            return dpi, rgb.size


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def cmd_sheets(a):
    from kicad_mcp.render_dir import category_render_dir
    doc = json.loads(SHEETS.read_text()) if SHEETS.exists() else {"seed": SEED, "circuits": {}}
    for fx in a.circuits or PILOT_CIRCUITS:
        d = WORK / fx
        d.mkdir(parents=True, exist_ok=True)
        shipped, soup = d / "shipped.kicad_sch", d / "soup.kicad_sch"
        shipped.write_text(emit_shipped(fx))
        soup.write_text(label_soup.soup(shipped))
        na, nb = Q.load_netlist(shipped), Q.load_netlist(soup)
        diff = Q.same_netlist(na, nb, b_may_name_auto=True)
        if diff:
            raise SystemExit(f"{fx}: label soup changed the netlist: {diff}")
        e_ship, e_soup = erc(shipped), erc(soup)
        if e_soup["errors"]:
            raise SystemExit(f"{fx}: label soup has ERC errors: {e_soup}")
        old = doc["circuits"].get(fx, {}).get("questions")
        if old and not a.new_questions:     # a session already asked these: a crossover needs them kept
            qs = old
            print(f"{fx}: keeping its {len(qs)} recorded questions (--new-questions regenerates them)")
        else:
            qs = Q.generate_pair(shipped, soup, SEED, b_may_name_auto=True)
        rdir = category_render_dir("schematic", f"reader_task_110_{fx}")
        dpi, size_a = render(shipped, rdir / "shipped.png")
        _, size_b = render(soup, rdir / "soup.png", dpi=dpi)
        for c in CONDITIONS:
            shutil.copy(rdir / f"{c}.png", d / f"{c}.png")
        doc["circuits"][fx] = {
            "netlist_digest": Q.netlist_digest(na), "netlist_same": True, "dpi": dpi,
            "render_dir": str(rdir.relative_to(REPO)),
            "conditions": {
                "shipped": {"sch": f"{fx}/shipped.kicad_sch", "png": f"{fx}/shipped.png", "size": size_a,
                            "sha256": sha(d / "shipped.png"), "erc": e_ship},
                "soup": {"sch": f"{fx}/soup.kicad_sch", "png": f"{fx}/soup.png", "size": size_b,
                         "sha256": sha(d / "soup.png"), "erc": e_soup}},
            "questions": qs}
        print(f"{fx}: netlist same, ERC shipped {e_ship['errors']}e/{e_ship['warnings']}w soup "
              f"{e_soup['errors']}e/{e_soup['warnings']}w, {len(qs)} questions "
              f"({', '.join(q['family'] for q in qs)}), {dpi} dpi: shipped {size_a[0]}x{size_a[1]}, "
              f"soup {size_b[0]}x{size_b[1]} -> {rdir.relative_to(REPO)}")
    SHEETS.write_text(json.dumps(doc, indent=1) + "\n")


def leaks(text: str) -> list:
    return sorted({m.group(0) for m in FORBIDDEN.finditer(text)})


def page(data: dict) -> str:
    html = (HERE / "ballot_template.html").read_text()
    return html.replace("/*DATA*/", json.dumps(data, separators=(",", ":")).replace("</", "<\\/"))


def crossover(doc: dict, session: int) -> list:
    """AB/BA: per circuit a seeded coin puts one condition in session 1 and the other in session 2."""
    out = []
    for fx in sorted(doc["circuits"]):
        conds = sorted(doc["circuits"][fx]["conditions"])
        if random.Random(f"{doc['seed']}:crossover:{fx}").random() < 0.5:
            conds.reverse()
        out.append((fx, conds[session - 1]))
    return out


def cmd_kit(a):
    doc = json.loads(SHEETS.read_text())
    kit = Path(a.kit) if a.kit else STORE / f"kit_s{a.session}"
    if any((kit / "answers").glob("*.json")):
        raise SystemExit(f"REFUSED: {kit} already holds answers; a rebuilt kit would no longer match them")
    ballot = kit / "ballot"
    shutil.rmtree(ballot, ignore_errors=True)
    (ballot / "img").mkdir(parents=True)
    (kit / "sealed").mkdir(parents=True, exist_ok=True)
    entries = crossover(doc, a.session) if not a.both else [
        (fx, c) for fx in sorted(doc["circuits"]) for c in sorted(doc["circuits"][fx]["conditions"])]
    rng = random.Random(f"{doc['seed']}:kit:{a.session}")
    rng.shuffle(entries)
    data = {"ballot_id": f"{BALLOT_ID}_s{a.session}", "build": "", "answers_name": f"reader_answers_s{a.session}.json",
            "sheets": []}
    key, dropped, digest = {}, {}, hashlib.sha256()
    for i, (fx, c) in enumerate(entries, 1):
        sid = f"s{i:02d}"
        cond = doc["circuits"][fx]["conditions"][c]
        png, sch = WORK / cond["png"], WORK / cond["sch"]
        nl, ids = Q.load_netlist(sch), Q.sheet_pin_ids(sch.read_text())
        # the recorded questions under the current rules: the same specs, minus the ones they now drop
        qs, dropped[fx] = Q.session_questions(doc["circuits"][fx]["questions"], nl, ids)
        names = Q.sheet_names(nl)
        refs = nets = {}
        if a.session == 2:
            refs, nets = Q.relabel_maps(nl, f"{doc['seed']}:{fx}")
            with tempfile.TemporaryDirectory() as td:
                rs = Path(td, "sheet.kicad_sch")
                rs.write_text(Q.relabel_sheet(sch.read_text(), refs, nets))
                qs = Q.relabel_questions(qs, ids, refs, nets)
                nl2 = Q.load_netlist(rs)
                bad = [q["id"] for q in qs if Q.solve(q["spec"], nl2) != q["key"]]
                if bad:
                    raise SystemExit(f"{fx}/{c}: relabelled sheet does not re-derive keys {bad}")
                names = Q.sheet_names(nl2)
                png = Path(td, "r.png")
                render(rs, png, dpi=doc["circuits"][fx]["dpi"])
                shutil.copy(png, ballot / "img" / f"{sid}.png")
        else:
            if sha(png) != cond["sha256"]:
                raise SystemExit(f"{png} changed since sheets.json was written")
            shutil.copy(png, ballot / "img" / f"{sid}.png")
        from PIL import Image
        with Image.open(ballot / "img" / f"{sid}.png") as im:
            w, h = im.size
            digest.update(im.convert("RGB").tobytes())
        data["sheets"].append({"id": sid, "src": f"img/{sid}.png", "w": w, "h": h,
                               "questions": [{"id": q["id"], "text": q["text"]} for q in qs]})
        key[sid] = {"circuit": fx, "condition": c, "relabel": {"refs": refs, "nets": nets}, "names": names,
                    "dropped": dropped[fx],
                    "questions": [{k: q[k] for k in ("id", "family", "answer_kind", "spec", "key", "text")}
                                  for q in qs]}
    data["build"] = digest.hexdigest()[:12]
    html = page(data)
    bad = leaks(html) + leaks(" ".join(p.name for p in (ballot / "img").iterdir()))
    if bad:
        raise SystemExit(f"REFUSED: the page would name {bad}")
    (ballot / "index.html").write_text(html)
    (kit / "sealed/key.json").write_text(json.dumps({"ballot_id": data["ballot_id"], "build": data["build"],
                                                     "sheets": key}, indent=1) + "\n")
    (kit / "answers").mkdir(exist_ok=True)
    n_q = sum(len(s["questions"]) for s in data["sheets"])
    (kit / "README.md").write_text(f"""# Schematic reading test, session {a.session}

Open `ballot/index.html` in a browser. {len(entries)} drawings, {n_q} questions, one at a time.
Each question is timed from when it appears until you submit. "Can't tell" is a valid answer.
Answers are kept in the browser as you go. When done, click **Download answers JSON** and move
`{data['answers_name']}` into `answers/` beside this file.

Do not open `sealed/` before the answers are in.
""")
    for fx, ds in sorted(dropped.items()):
        for d in ds:
            print(f"  dropped {fx} {d['id']} ({d['family']}): {d['reason']}")
    print(f"kit -> {kit} ({len(entries)} sheets, {n_q} questions, build {data['build']})")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheets")
    s.add_argument("circuits", nargs="*")
    s.add_argument("--new-questions", action="store_true",
                   help="regenerate a circuit's questions even when sheets.json already records them")
    k = sub.add_parser("kit")
    k.add_argument("--session", type=int, choices=(1, 2), default=1)
    k.add_argument("--both", action="store_true", help="every circuit in every condition (a dry run, not the design)")
    k.add_argument("--kit", default=None, help="default STORE/kit_s<session>")
    a = ap.parse_args()
    {"sheets": cmd_sheets, "kit": cmd_kit}[a.cmd](a)


if __name__ == "__main__":
    main()
