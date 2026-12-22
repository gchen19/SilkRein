"""#437 proof of concept, end to end, for LMR33630 and LT8640.

    PYTHONPATH=<repo>/kicad_mcp <repo>/kicad_mcp/.venv/bin/python run_poc.py \
        <datasheet dir> <build dir> [part ...]

1. extraction (``figure_trace.py`` and ``pin_table.py`` in a ``python -I``
   subprocess; this process never opens a PDF) → ``data/<part>_trace.json``,
   ``data/<part>_pins.json``;
2. the datasheet-shaped symbol → ``data/<PART>_DS.kicad_sym``;
3. the placement template and its mapping onto the fixture's parts →
   ``data/<part>_template.json``;
4. four drawings per part, each a real ``build_project`` (sch_gd) with every
   part pinned by ``sch_at_mm`` / ``sch_rotation_deg``: the SHIPPED sheet is
   built separately by ``build_shipped.py``; here the DATASHEET-symbol drawing
   and the VENDOR-symbol + template drawing;
5. ERC, the netlist against the spec, the eyeball score, a render, and a crop
   of the datasheet figure beside it → ``data/results.json``.

The datasheet directory holds the vendor PDFs (untrusted input, kept out of
the repo). The build directory is scratch.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

from common import (
    FIXTURES,
    HERE,
    REPO,
    assert_tree,
    build,
    eyeball_score,
    ink_counts,
    load_fixture_spec,
    multi,
    netlist_partition,
    render,
    run_erc,
    spec_partition,
)
from template import (
    build_ds_symbol,
    figure_template,
    fixture_view,
    map_parts,
    norm,
    realise,
    render_ds_library,
    render_ds_symbol,
    rule_place,
)

DATA = HERE / "data"
LABEL = "437-datasheet-motifs"
IC_AT = (127.0, 101.6)

PARTS = {
    "lmr33630": {
        "pdf": "lmr33630.pdf",          # TI SNVSAN3F, fetched by fetch_datasheet
        "figure": {"page": 20, "region": (40, 70, 570, 278),
                   "caption": "Figure 9-1. Example Application Circuit (400 kHz)"},
        "pins": {"style": "ti", "pages": (5, 5)},
        "ep_number": {"EP": "9"},       # the fixture's SOIC-8-EP numbers the PowerPAD 9
        "vendor_symbol": "Regulator_Switching:LMR33630ADDA",   # stock KiCad 10 library
        "vendor_source": "stock KiCad 10.0.9 library (Regulator_Switching)",
        "ds_name": "LMR33630_DS",
    },
    "lt8640": {
        "pdf": "lt8640_revE_localcopy.pdf",   # ADI LT8640/LT8640-1 data sheet (Rev G text)
        "figure": {"page": 1, "region": (40, 585, 330, 735),
                   "caption": "Typical Application: 5V 5A Step-Down Converter"},
        "pins": {"style": "adi", "pages": (11, 12)},
        "ep_number": {},
        "vendor_symbol": "Connector_Generic:Conn_01x22",  # what the fixture ships
        "vendor_source": "the fixture's own symbol (no stock KiCad LT8640 symbol exists)",
        "ds_name": "LT8640_DS",
    },
}


def _stdlib_python() -> str:
    """A plain interpreter for the ``-I`` extraction subprocesses (they import
    nothing outside the standard library and this directory)."""
    return "/usr/bin/python3"


def extract(part: str, cfg: dict, ds_dir: Path) -> tuple[dict, list[dict]]:
    pdf = str(ds_dir / cfg["pdf"])
    pins = json.loads(subprocess.run(
        [_stdlib_python(), "-I", str(HERE / "pin_table.py"), pdf, cfg["pins"]["style"],
         str(cfg["pins"]["pages"][0]), str(cfg["pins"]["pages"][1])],
        check=True, capture_output=True, text=True, cwd=str(HERE)).stdout)
    names = [r["name"] for r in pins]
    fig = cfg["figure"]
    trace = json.loads(subprocess.run(
        [_stdlib_python(), "-I", str(HERE / "figure_trace.py"), pdf, str(fig["page"]),
         *(str(v) for v in fig["region"]), *names],
        check=True, capture_output=True, text=True, cwd=str(HERE)).stdout)
    trace["caption"] = fig["caption"]
    DATA.mkdir(exist_ok=True)
    (DATA / f"{part}_pins.json").write_text(json.dumps(pins, indent=1) + "\n")
    (DATA / f"{part}_trace.json").write_text(json.dumps(trace, indent=1) + "\n")
    return trace, pins


def crop_figure(cfg: dict, ds_dir: Path, png: Path) -> None:
    """The datasheet figure region as a PNG (poppler, 200 dpi)."""
    x0, y0, x1, y1 = cfg["figure"]["region"]
    k = 200 / 72
    subprocess.run(["pdftocairo", "-png", "-r", "200", "-f", str(cfg["figure"]["page"]),
                    "-l", str(cfg["figure"]["page"]), "-x", str(int(x0 * k)),
                    "-y", str(int(y0 * k)), "-W", str(int((x1 - x0) * k)),
                    "-H", str(int((y1 - y0) * k)), "-singlefile",
                    str(ds_dir / cfg["pdf"]), str(png.with_suffix(""))], check=True)


def ds_tips(sym, at) -> tuple[dict, tuple]:
    """Sheet tips of the datasheet symbol's visible pins, by figure name, + bbox."""
    tips = {}
    for p in sym.pins:
        if not p.hidden:
            tips[norm(p.name)] = (at[0] + p.x, at[1] - p.y)
    xs = [v[0] for v in tips.values()] + [at[0] - sym.half_w, at[0] + sym.half_w]
    ys = [v[1] for v in tips.values()] + [at[1] - sym.half_h, at[1] + sym.half_h]
    return tips, (min(xs), min(ys), max(xs), max(ys))


def vendor_tips(lib_id: str, table: list[dict], at, ep_number: dict) -> tuple[dict, tuple]:
    """Sheet tips of a stock / vendor symbol's pins, named by the PIN TABLE (by
    number: the vendor's own names may differ, e.g. GND for PGND), + bbox."""
    from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

    cat = SymbolCatalog()
    cat.ensure(lib_id)
    num2name = {}
    for r in table:
        for n in r["numbers"]:
            num2name[ep_number.get(n, n)] = norm(r["name"])
    tips = {}
    for num in cat.pin_numbers(lib_id):
        x, y = cat.pin_local(lib_id, num)
        name = num2name.get(num)
        if name and name not in tips:
            tips[name] = (at[0] + x, at[1] - y)
    bx0, by0, bx1, by1 = cat.body_bbox(lib_id) if hasattr(cat, "body_bbox") else (0, 0, 0, 0)
    xs = [v[0] for v in tips.values()] + [at[0] + bx0, at[0] + bx1]
    ys = [v[1] for v in tips.values()] + [at[1] - by0, at[1] - by1]
    return tips, (min(xs), min(ys), max(xs), max(ys))


def _rel(path: Path) -> str:
    """A path as the repo sees it: results.json is committed, and machine
    paths never are."""
    return str(Path(path).resolve().relative_to(REPO))


def posed_spec(spec: dict, poses: dict, ic_ref: str, ic_symbol: str | None) -> dict:
    s = copy.deepcopy(spec)
    for p in s["parts"]:
        if p["ref"] == ic_ref:
            if ic_symbol:
                p["symbol"] = ic_symbol
            p["sch_at_mm"] = list(IC_AT)
            p["sch_rotation_deg"] = 0
        elif p["ref"] in poses:
            p.update(poses[p["ref"]])
    return s


def evaluate(sch: Path, spec: dict, png_name: str, label: str = LABEL) -> dict:
    got, want = multi(netlist_partition(sch)), spec_partition(spec)
    return {"erc": run_erc(sch), "netlist_identical": got == want,
            "netlist_extra": sorted(sorted(n) for n in got - want),
            "netlist_missing": sorted(sorted(n) for n in want - got),
            "score": eyeball_score(sch, spec), "ink": ink_counts(sch),
            "render": _rel(render(sch, label, png_name))}


def rail_nets(spec: dict) -> list[str]:
    """#442: the nets a ``rail`` entry is written for -- every signal net with two
    or more pins, the largest first (rails resolve in list order, so the big rails
    get the straight runs and the two-pin nets route round them). A two-pin net
    the router would wire anyway still gets one: a rail leaves each pin outward,
    where the router may enter a pin along its own line."""
    from silkroute.schematic.authoring.sch.power_symbols import power_symbol_for
    nets = [n for n in spec["nets"]
            if len(n["nodes"]) >= 2 and not power_symbol_for(n["name"])]
    return [n["name"] for n in sorted(nets, key=lambda n: -len(n["nodes"]))]


def run_part(part: str, ds_dir: Path, build_dir: Path, *, rails: bool = False,
             tag: str = "", label: str = LABEL) -> dict:
    """``rails`` (#442): realise with the rail-row rule and add one ``draw``
    ``rail`` entry per :func:`rail_nets` net; ``tag`` suffixes every drawing name."""
    cfg = PARTS[part]
    spec = load_fixture_spec(part)
    trace, table = extract(part, cfg, ds_dir)
    res: dict = {"part": part, "figure": cfg["figure"]["caption"],
                 "vendor_symbol": cfg["vendor_symbol"], "vendor_source": cfg["vendor_source"]}

    # (1) the datasheet-shaped symbol, written through the repo's symbol writer
    sym = build_ds_symbol(trace, table, cfg["ds_name"], cfg["ep_number"])
    (DATA / f"{cfg['ds_name']}.kicad_sym").write_text(render_ds_library(sym))
    fixture_pins = {str(pin) for n in spec["nets"] for r, pin in n["nodes"] if r == "U1"}
    sym_numbers = {p.number for p in sym.pins}
    res["symbol"] = dict(sym.report)
    res["symbol"]["pins"] = [{"number": p.number, "name": p.name, "side": p.side,
                              "hidden": p.hidden, "type": p.etype} for p in sym.pins]
    res["symbol"]["fixture_pins_missing_from_symbol"] = sorted(fixture_pins - sym_numbers,
                                                                key=int)
    table_numbers = {cfg["ep_number"].get(n, n) for r in table for n in r["numbers"]}
    res["symbol"]["table_numbers_missing_from_symbol"] = sorted(table_numbers - sym_numbers)
    res["symbol"]["symbol_numbers_not_in_table"] = sorted(sym_numbers - table_numbers)

    # (2)+(3) the template and its mapping onto the fixture, by connectivity
    tmpl = figure_template(trace)
    fx_parts, fx_nets = fixture_view(spec, table, "U1", cfg["ep_number"])
    mapping = map_parts(tmpl, trace, fx_parts, fx_nets)
    (DATA / f"{part}_template.json").write_text(json.dumps(
        {"template": tmpl, "mapping": mapping}, indent=1, default=list) + "\n")
    res["mapping"] = mapping

    from silkroute.core.render_dir import category_render_dir
    out_dir = Path(category_render_dir("schematic", LABEL))
    out_dir.mkdir(parents=True, exist_ok=True)
    crop = out_dir / f"{part}_datasheet_figure.png"
    crop_figure(cfg, ds_dir, crop)
    res["figure_crop"] = _rel(crop)

    drawings = {}
    for variant in ("datasheet", "vendor"):
        if variant == "datasheet":
            lib_id = f"DS437:{cfg['ds_name']}"
            tips, bbox = ds_tips(sym, IC_AT)
            extra = {lib_id: render_ds_symbol(sym, lib_id)}
        else:
            lib_id = cfg["vendor_symbol"]
            tips, bbox = vendor_tips(lib_id, table, IC_AT, cfg["ep_number"])
            extra = None
        tip_nets = {name: fxn for fxn, names in fx_nets.items() for name in names}
        poses, notes = realise(tmpl, mapping, trace, fx_parts, tips, bbox, sym.scale_mm_per_pt,
                               tip_nets, rail_rows=rails)
        taken = [(p["sch_at_mm"][0] - 4.5, p["sch_at_mm"][1] - 4.5, p["sch_at_mm"][0] + 4.5,
                  p["sch_at_mm"][1] + 4.5) for p in poses.values()] + [bbox]
        for ref in mapping["unmatched_fixture"]:
            poses[ref] = rule_place(ref, fx_parts[ref], fx_nets, tips, bbox, taken)
            notes.append(f"{ref}: not in the figure; placed by rule beside its pin")
        vspec = posed_spec(spec, poses, "U1", lib_id)
        if rails:
            vspec["draw"] = [{"rail": n} for n in rail_nets(spec)]
        name = f"{part}_{variant}{tag}"
        bdir = build_dir / name
        try:
            br = build(vspec, bdir, part, extra_lib_symbols=extra)
            built = True
            err = None
        except Exception as exc:  # noqa: BLE001 — a refusal is a finding, reported
            built, err, br = False, f"{type(exc).__name__}: {exc}", {}
        d = {"lib_id": lib_id, "poses": poses, "notes": notes, "built": built, "error": err}
        if built:
            sch = bdir / f"{part}.kicad_sch"
            d["netlist_partition"] = br.get("netlist_partition")
            d.update(evaluate(sch, spec, f"{name}.png", label))
            d["draw"] = br.get("draw")
        drawings[variant] = d
        (DATA / f"{name}.spec.json").write_text(json.dumps(vspec, indent=1) + "\n")
    shipped = build_dir / f"{part}_shipped" / f"{part}.kicad_sch"
    if shipped.is_file():
        drawings["shipped"] = evaluate(shipped, spec, f"{part}_shipped.png")
    res["drawings"] = drawings
    return res


if __name__ == "__main__":
    print("kicad_mcp from", assert_tree())
    ds_dir, build_dir = Path(sys.argv[1]), Path(sys.argv[2])
    results = {}
    prev = DATA / "results.json"
    if prev.is_file():
        results = json.loads(prev.read_text())
    for part in sys.argv[3:] or FIXTURES:
        results[part] = run_part(part, ds_dir, build_dir)
        prev.write_text(json.dumps(results, indent=1, default=str) + "\n")
        for v, d in results[part]["drawings"].items():
            if d.get("built", True):
                print(part, v, "ERC", d["erc"]["errors"], "/", d["erc"]["warnings"],
                      "netlist", d["netlist_identical"], "score", d["score"]["lex"])
            else:
                print(part, v, "REFUSED", d["error"][:300])
