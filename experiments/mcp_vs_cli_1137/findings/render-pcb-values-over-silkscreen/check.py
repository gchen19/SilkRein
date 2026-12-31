"""The F.Fab value of one part lies on the silkscreen reference of the next, as it does all over a dense board. How
much of that reference is left in the picture of `render_pcb`? Visible pixels = those that change when the reference is
hidden; compared with the same count on a board whose values are hidden too."""
import measure as M

TITLE = "render_pcb draws the F.Fab values over the silkscreen, with no way to leave them out"
F = "Resistor_SMD:R_0603_1608Metric"
SPEC = {"parts": [{"ref": "R1", "value": "10k", "footprint": F, "symbol": "Device:R", "pcb_at_mm": [10, 7]},
                  {"ref": "R2", "value": "10k", "footprint": F, "symbol": "Device:R", "pcb_at_mm": [10, 13]}],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]}, {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}],
        "board": {"size_mm": [20, 20]}}
SHAPE = """import sys,pcbnew
src,out,y=sys.argv[1],sys.argv[2],float(sys.argv[3])
for tag,ref,val in (("full",1,1),("noref",0,1),("noval",1,0),("nothing",0,0)):
    b=pcbnew.LoadBoard(src); at=lambda v: pcbnew.VECTOR2I(10000000,int(v*1e6))
    r=b.FindFootprintByReference("R2").Reference(); v=b.FindFootprintByReference("R1").Value()
    r.SetTextPos(at(10)); v.SetTextPos(at(y)); r.SetVisible(bool(ref)); v.SetVisible(bool(val)); b.Save(f"{out}/{tag}.kicad_pcb")"""
# the plain call first; the others count only if the tool takes them
CALLS = {"plain": {}, "layers": {"layers": "F.SilkS,F.Mask,Edge.Cuts"}, "layers_list": {"layers": ["F.SilkS", "F.Mask", "Edge.Cuts"]}}

def pictures(o):
    if isinstance(o, str) and o.endswith(".png"):
        yield o
    for v in o.values() if isinstance(o, dict) else o if isinstance(o, list) else ():
        yield from pictures(v)

def changed(a, b):
    from PIL import Image, ImageChops
    d = ImageChops.difference(Image.open(a).convert("RGB"), Image.open(b).convert("RGB")).convert("L")
    return sum(d.histogram()[9:])

def judge(run, y):
    run.tool("build_project", {"spec": SPEC, "out_dir": str(run.tmp / "p"), "project_name": "x", "schematic": False})
    M.run([M.kpy(), "-c", SHAPE, run.tmp / "p" / "x.kicad_pcb", run.tmp, y])
    share, full = {}, 0
    for name, extra in CALLS.items():
        got = {}
        for t in ("full", "noref", "noval", "nothing"):
            r = run.tool("render_pcb", {"pcb_path": str(run.tmp / f"{t}.kicad_pcb"), "out_png": str(run.tmp / f"{name}_{t}.png"), "dpi": 400, "crop": True, **extra})
            if "_error" in r or not r.get("ok"):
                break
            got[t] = list(pictures(r))
        if len(got) < 4:
            continue
        for i, (a, b, c, d) in enumerate(zip(*got.values(), strict=True)):
            whole = changed(c, d); full = full or whole
            if whole > full / 2:  # a picture that shows the silkscreen at all
                share[f"{name}{i or ''}"] = round(changed(a, b) / whole, 2)
    if not share:
        raise RuntimeError("no picture shows the reference")
    return {"fixed": max(share.values()) >= 0.98, "measured": {"share_of_the_reference_visible": share},
            "want": "at least 0.98 of the silkscreen text visible, in the plain picture or in one the tool offers. 2026-12-29: 0.72, and no argument for layers"}

def check(run):
    return judge(run, 10)

def control(run):
    """The value 7 mm away from the reference."""
    return judge(run, 17)
