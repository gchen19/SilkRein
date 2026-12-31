"""Measure one KiCad project the same way for every arm: kicad-cli and pcbnew only, plus one column
(`silkrein_score`) that is SilkRein's own legibility score and is labelled as such.
usage: measure.py PROJECT_DIR [OUT_DIR]     KICAD_PY or KICAD_BUNDLED_PYTHON: the Python that
has pcbnew, needed off macOS; writes OUT_DIR/measure.json + PNGs"""
import collections
import functools
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
KPY = os.environ.get("KICAD_PY") or os.environ.get("KICAD_BUNDLED_PYTHON") or ("/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3")

# macOS keeps kicad-cli inside the application bundle
os.environ["PATH"] += os.pathsep + "/Applications/KiCad/KiCad.app/Contents/MacOS"

def run(cmd, t=240):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=t, check=False, cwd=HERE)
    return r.returncode, r.stdout, r.stderr

class NoPcbnew(RuntimeError):
    """There is no Python with KiCad's pcbnew here, so what needs one was not judged."""

@functools.cache
def _pcbnew_missing():
    try:
        rc, _o, e = run([KPY, "-c", "import pcbnew"])
    except OSError as x:
        rc, e = 1, str(x)
    return "" if rc == 0 else (e.strip().splitlines() or [f"exit {rc}"])[-1]

def kpy():
    """The Python that has pcbnew. Raises NoPcbnew, in one line, when KPY is none."""
    if why := _pcbnew_missing():
        raise NoPcbnew(f"needs KiCad's pcbnew: set KICAD_PY to a Python that has it, on Linux usually /usr/bin/python3 ({why})")
    return KPY

def make(target, cmd):
    """Run cmd, which must write target (a file, or a pattern for several). What an earlier run left is removed first."""
    for old in target.parent.glob(target.name):
        old.unlink()
    rc, _o, e = run(cmd); made = sorted(target.parent.glob(target.name))
    if rc or not made:
        raise RuntimeError(f"{target.name} was not written, exit {rc}: {e[-200:]}")
    return made

def tally(rows):
    return dict(collections.Counter(f"{v['severity']}:{v['type']}" for v in rows))

def measure(d, out=None, net_from=None):
    """``net_from``: a netlist with the pin types, for a board built without a schematic."""
    d = Path(d).resolve(); out = Path(out or d / "_m").resolve(); out.mkdir(parents=True, exist_ok=True)
    pro = sorted(d.glob("*.kicad_pro")); res = {"project": pro[0].stem if pro else None}
    if not pro:
        return {**res, "error": "no .kicad_pro"}
    sch, pcb, net = pro[0].with_suffix(".kicad_sch"), pro[0].with_suffix(".kicad_pcb"), out / "net.xml"
    def erc():
        make(out / "erc.json", ["kicad-cli", "sch", "erc", "--format", "json", "--severity-all", "-o", out / "erc.json", sch])
        e = json.loads((out / "erc.json").read_text()); v = [x for s in e["sheets"] for x in s["violations"]]
        return {"erc": tally(v), "erc_errors": sum(x["severity"] == "error" for x in v), "sheets": len(e["sheets"])}
    def drc():
        make(out / "drc.json", ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity", "-o", out / "drc.json", pcb])
        e = json.loads((out / "drc.json").read_text())
        return {"drc": tally(e["violations"]), "drc_errors": sum(x["severity"] == "error" for x in e["violations"]),
                "drc_error_items": [[x["type"], [i["description"][:90] for i in x["items"]]] for x in e["violations"] if x["severity"] == "error"][:25],
                "unconnected": len(e.get("unconnected_items", [])), "parity": tally(e.get("schematic_parity", [])) if sch.exists() else None}  # None: no schematic to compare with
    def silk():
        """KiCad's silkscreen checks, all switched on: SilkRein's projects switch one off, so a project's own settings are no common scale."""
        t = out / "silk"; t.mkdir(exist_ok=True); b = t / pcb.name; shutil.copy(pcb, b)
        p = json.loads(pro[0].read_text())
        p.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rule_severities", {}).update(dict.fromkeys(("silk_over_copper", "silk_overlap", "silk_edge_clearance"), "warning"))
        b.with_suffix(".kicad_pro").write_text(json.dumps(p))
        make(t / "drc.json", ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "-o", t / "drc.json", b])
        return {"silk": dict(collections.Counter(v["type"] for v in json.loads((t / "drc.json").read_text())["violations"] if v["type"].startswith("silk")))}
    def geo():
        if sch.exists():
            make(net, ["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml", "-o", net, sch])
        elif net_from:
            net.write_bytes(Path(net_from).read_bytes())
        rc, o, e = run([KPY, HERE / "geom.py", pcb, net])
        return {"geom": json.loads(o[o.index("{"):]) if rc == 0 else {"error": e[-400:]}}
    def text():
        t = "".join(p.read_text() for p in d.glob("*.kicad_sch"))
        return {"sch": {k: len(re.findall(rf"\({k}[\s)]", t)) for k in ("wire", "label", "global_label", "hierarchical_label", "junction", "text")}
                | {"power_symbols": t.count('(lib_id "power:')}}
    def sch_png():
        make(out / "sch.pdf", ["kicad-cli", "sch", "export", "pdf", "-o", out / "sch.pdf", sch])
        return {"sch_png": [p.name for p in make(out / "sch*.png", ["pdftoppm", "-r", "130", "-png", out / "sch.pdf", out / "sch"])]}
    def judge_png():  # the drawing alone, for a blind reader: no frame, no title block
        make(out / "draw.pdf", ["kicad-cli", "sch", "export", "pdf", "--exclude-drawing-sheet", "-o", out / "draw.pdf", sch])
        make(out / "draw*.png", ["pdftoppm", "-r", "170", "-png", out / "draw.pdf", out / "draw"]); return {}
    def pcb_png():
        make(out / "pcb.pdf", ["kicad-cli", "pcb", "export", "pdf", "--mode-single", "-l", "F.Cu,F.Mask,F.Silkscreen,F.Courtyard,Edge.Cuts", "-o", out / "pcb.pdf", pcb])
        make(out / "pcb.png", ["pdftoppm", "-r", "400", "-png", "-singlefile", out / "pcb.pdf", out / "pcb"]); return {"pcb_png": (out / "pcb.png").exists()}
    def score():
        code = ("import json,sys\nfrom pathlib import Path\nfrom kicad_mcp import schematic_inspect as S\nr={}\n"
                "for f in sorted(Path(sys.argv[1]).glob('*.kicad_sch')):\n  x=S.score_schematic_report(str(f),lens='eyeball')\n"
                "  r[f.name]={'lex':x.get('lex'),'kinds':[v['kind'] for t in ('lethal','hard') for v in x.get('violations',{}).get(t,[])]}\nprint('@@'+json.dumps(r))")
        _rc, o, e = run([sys.executable, "-c", code, d])
        return {"silkrein_score": json.loads(o.split("@@")[1]) if "@@" in o else {"error": e[-300:]}}
    with ThreadPoolExecutor(4) as ex:
        for f in [ex.submit(g) for g in ((erc, drc, silk, geo, text, sch_png, judge_png, pcb_png, score) if sch.exists() else (drc, silk, geo, pcb_png))]:
            try:
                res |= f.result()
            except Exception as x:  # noqa: BLE001  # a column that failed is named, never dropped
                res.setdefault("failed", []).append(repr(x)[:300])
    try:
        picture(out, res["geom"])
    except Exception as x:  # noqa: BLE001
        res.setdefault("failed", []).append("picture " + repr(x)[:300])
    (out / "measure.json").write_text(json.dumps(res, indent=1)); return res

def picture(out, g):
    """Crop to the board; second panel adds the ratsnest without ground (blue signal, orange rail)."""
    from PIL import Image, ImageDraw
    k, (l, t, r, b), m = 400 / 25.4, g["edge_abs"], 4
    page = Image.open(out / "pcb.png").convert("RGB")
    im = Image.new("RGB", (int((r - l + 2 * m) * k), int((b - t + 2 * m) * k)), "white")
    im.paste(page, (-int((l - m) * k), -int((t - m) * k)))
    rat = im.copy(); dr = ImageDraw.Draw(rat)
    for x1, y1, x2, y2, rail in g["rats"]:
        dr.line([(x1 - l + m) * k, (y1 - t + m) * k, (x2 - l + m) * k, (y2 - t + m) * k], fill="#e08000" if rail else "#1040d0", width=3)
    im.save(out / "pcb.png"); rat.save(out / "pcb_rats.png")

if __name__ == "__main__":
    r = measure(*sys.argv[1:3]); g = r.get("geom", {})
    print(json.dumps({k: r.get(k) for k in ("erc_errors", "erc", "drc_errors", "drc", "parity", "sheets", "sch", "silkrein_score", "failed", "error")} |
                     {k: g.get(k) for k in ("error", "board_mm", "parts", "hpwl_mm", "decap_median_mm", "decap_max_mm", "satellite_median_mm", "pads_off_board", "crystal", "connectors")}, indent=1))
