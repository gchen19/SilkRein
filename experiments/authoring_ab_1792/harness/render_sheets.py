"""SR-2108 — render schematics for JUDGING: one PNG per sheet, large enough to read.

usage: render_sheets.py <out_dir> [--min-px 1400] [--max-dpi 600] FILE_OR_DIR [...]
       render_sheets.py <out_dir> --project [--root] [--stack] [--group-splits] PROJECT_DIR_OR_ROOT_SCH_OR_GOLDEN_DIR [...]
Takes .kicad_sch files (a .canon.sch golden is accepted and renamed for KiCad) or directories of them,
and writes <out>/<stem>.png with crop=True. Round 4 judged a 108 x 90 px drawing (b1_pair_19) and the
judges confabulated a wire on it; here the dpi is raised until the longer edge is at least --min-px
(a first pass at 150 dpi measures the sheet). Multi-page designs are stacked top to bottom, as
compose.sch_panel does. Stem of a golden "x.canon.sch" is "x".

--project (SR-2389): a HIERARCHICAL project. The input is a project directory (one .kicad_pro) or its
root .kicad_sch; the root's ``(sheet …)`` blocks name the sub-sheets. Every sub-sheet is rendered on
its own as ``<project>__<sheetname>.png`` — so two arms that partition the same way pair sheet by sheet
in compose_pairs.py — each at --min-px, which is what the stacked panel of rounds 1-6 could not give
(every page of a 4-sheet design shared one vision-limit frame). ``--root`` also writes the root sheet
(sheet boxes + hierarchical pins, ``<project>__root.png``); ``--stack`` also writes the old whole-project
stack as ``<project>.png`` so the two stimuli can be judged against each other. A flat project (no
``(sheet`` blocks) writes ``<project>__root.png`` = the one sheet.

Hierarchical GOLDENS (SR-2436): ``tests/goldens/sch_gd_emit/hier/`` commits a hierarchical build as
``<fixture>__<sheet>.canon.sch`` per sub-sheet plus ``<fixture>__root.canon.sch``. With --project a
directory that holds no .kicad_pro is read as a set of goldens: the ``<fixture>__<sheet>`` files are
the sub-sheets of ``<fixture>`` and render under that same stem, so a changed golden pairs per sub-sheet
against its base; plain ``<fixture>.canon.sch`` files in the same directory render as single sheets as
before — and a directory of ONLY plain ``.canon.sch`` files (a PR that moved no hierarchical golden,
SR-2799) is a golden dir too; a line naming the flat / hierarchical counts is printed first. The root is NEVER rendered unless --root (sheet boxes, no circuit — the SR-1422 vacuous-gate
shape; SR-2389 protocol step 1); for --root / --stack the project is rebuilt in a scratch dir from the
goldens (root -> <fixture>.kicad_sch, each sub-sheet -> <sheet>.kicad_sch, the names the root's
Sheetfile properties carry). Without --project a ``*__root`` file is skipped with a note, for the same
reason.
"""
import argparse
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "kicad_mcp"))

ROOT_SHEET = "root"       # the root's slot in a golden set: <fixture>__root.canon.sch
_SHEET_SUFFIXES = (".canon.sch", ".kicad_sch", ".sch")


def stem_of(path):
    name = Path(path).name
    for suffix in _SHEET_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return Path(path).stem


def golden_parts(path):
    """``(fixture, sheet)`` of a hierarchical golden ``<fixture>__<sheet>.canon.sch``, else ``None``."""
    stem = stem_of(path)
    if "__" not in stem:
        return None
    fixture, sheet = stem.split("__", 1)
    return (fixture, sheet) if fixture and sheet else None


def is_root_golden(path):
    parts = golden_parts(path)
    return parts is not None and parts[1] == ROOT_SHEET


def render_one(src, out_png, min_px, max_dpi):
    from PIL import Image
    from kicad_mcp.rendering import render_schematic
    with tempfile.TemporaryDirectory() as td:
        sch = Path(td, stem_of(src) + ".kicad_sch")
        shutil.copy(src, sch)
        probe = render_schematic(sch, Path(td, "probe.png"), dpi=150, crop=True)
        if not probe.get("ok"):
            raise RuntimeError(f"{src}: {probe}")
        pages = [Image.open(p) for p in probe["pages"]]
        longest = max(max(p.size) for p in pages)
        dpi = min(max_dpi, max(150, int(150 * min_px / max(1, longest)) + 1))
        if dpi > 150:
            final = render_schematic(sch, Path(td, "final.png"), dpi=dpi, crop=True)
            pages = [Image.open(p).convert("RGB") for p in final["pages"]]
        else:
            pages = [p.convert("RGB") for p in pages]
        if len(pages) == 1:
            pages[0].save(out_png)
        else:
            w = max(p.width for p in pages)
            im = Image.new("RGB", (w, sum(p.height for p in pages) + 20 * (len(pages) - 1)), "white")
            y = 0
            for p in pages:
                im.paste(p, (0, y))
                y += p.height + 20
            im.save(out_png)
        return dpi, Image.open(out_png).size


_SHEET_RE = re.compile(r'\(sheet\s(?:(?!\(sheet\s).)*?\(property\s+"Sheetname"\s+"([^"]*)"(?:(?!\(sheet\s).)*?'
                       r'\(property\s+"Sheetfile"\s+"([^"]*)"', re.S)


def project_sheets(path):
    """``(project_name, root_sch, [(sheetname, sub_sch_path), …])`` for a project dir or root .kicad_sch.

    The root is the ``.kicad_pro`` stem's ``.kicad_sch``; the sub-sheets are read off the root's
    ``(sheet …)`` blocks in file order (KiCad's page order), never off the directory listing — a
    stale ``*_p3.kicad_sch`` left by an earlier build is not part of this project."""
    p = Path(path)
    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        if len(pros) != 1:
            raise SystemExit(f"{p}: expected one .kicad_pro, found {len(pros)}"
                             + ("" if pros else " (and no .canon.sch golden to read it as a golden dir)"))
        root = pros[0].with_suffix(".kicad_sch")
    else:
        root = p
    if not root.exists():
        raise SystemExit(f"{root}: no root schematic")
    text = root.read_text(errors="replace")
    subs = [(name, root.parent / fname) for name, fname in _SHEET_RE.findall(text)]
    missing = [str(f) for _, f in subs if not f.exists()]
    if missing:
        raise SystemExit(f"{root}: sub-sheet file(s) missing: {missing}")
    return root.stem, root, subs


def golden_projects(dir_path):
    """``[(fixture, root_golden_or_None, [(sheet, path), …])]`` for a directory of hierarchical goldens
    (SR-2436): every ``<fixture>__<sheet>.canon.sch`` / ``.kicad_sch`` grouped by fixture, sub-sheets in
    name order (``X_p1, X_p2 …`` sort as pages). Files without ``__`` are not part of any group."""
    groups = {}
    for f in sorted(Path(dir_path).iterdir()):
        if not f.name.endswith(_SHEET_SUFFIXES):
            continue
        parts = golden_parts(f)
        if parts is None:
            continue
        fixture, sheet = parts
        g = groups.setdefault(fixture, {"root": None, "subs": []})
        if sheet == ROOT_SHEET:
            g["root"] = f
        else:
            g["subs"].append((sheet, f))
    return [(fx, g["root"], g["subs"]) for fx, g in groups.items()]


def flat_goldens(dir_path):
    """The single-sheet files of a golden directory: every sheet file that is not a
    ``<fixture>__<sheet>`` member of a hierarchical set, in name order."""
    return [f for f in sorted(Path(dir_path).iterdir())
            if f.name.endswith(_SHEET_SUFFIXES) and golden_parts(f) is None]


def is_golden_dir(path):
    """A directory with no .kicad_pro that holds a golden: a ``<fixture>__<sheet>`` set member, or
    (SR-2799) any ``.canon.sch`` — a PR that moved only flat goldens leaves a flat-only directory, and
    the judge recipe's ``--project`` one-liner must render that too."""
    p = Path(path)
    if not p.is_dir() or any(p.glob("*.kicad_pro")):
        return False
    return bool(golden_projects(p)) or any(f.name.endswith(".canon.sch") for f in p.iterdir())


def describe_golden_dir(path):
    """One line naming what a golden directory holds, so the operator sees which reading was taken."""
    sets = golden_projects(path)
    flat = flat_goldens(path)
    subs = sum(len(s) for _, _, s in sets)
    return (f"{path}: golden dir (no .kicad_pro) - {len(flat)} flat sheet(s), "
            f"{len(sets)} hierarchical set(s) with {subs} sub-sheet(s)")


_SPLIT_PAGE_RE = re.compile(r"^(.*)_p(\d+)$")


def _stack(pages, gap=20):
    from PIL import Image
    w = max(q.width for q in pages)
    im = Image.new("RGB", (w, sum(q.height for q in pages) + gap * (len(pages) - 1)), "white")
    y = 0
    for q in pages:
        im.paste(q, (0, y))
        y += q.height + gap
    return im


def _render_sheet_set(name, root_sch, subs, out_dir, min_px, max_dpi, root=False, stack=False,
                      group_splits=False):
    """The shared body of :func:`render_project` and :func:`render_golden_dir`: one PNG per sub-sheet
    (``<name>__<sheet>.png``), the root and the stack on request. ``root_sch`` may be ``None`` (a golden
    set without its root) — then --root / --stack are skipped with a note."""
    from PIL import Image
    from kicad_mcp.rendering import render_schematic
    out = []
    groups = {}
    for sheet, f in subs:
        m = _SPLIT_PAGE_RE.match(sheet) if group_splits else None
        key = m.group(1) if m else sheet
        groups.setdefault(key, []).append((sheet, f))
    for key, members in groups.items():
        if len(members) == 1:
            sheet, f = members[0]
            png = Path(out_dir, f"{name}__{key}.png")
            dpi, size = render_one(f, png, min_px, max_dpi)   # standalone: a sub-sheet needs no siblings
            out.append((f"{name}__{key}", dpi, size))
            continue
        with tempfile.TemporaryDirectory() as td:
            pages = []
            for sheet, f in sorted(members, key=lambda t: int(_SPLIT_PAGE_RE.match(t[0]).group(2))):
                dpi, _ = render_one(f, Path(td, sheet + ".png"), min_px, max_dpi)
                pages.append(Image.open(Path(td, sheet + ".png")).convert("RGB"))
            im = _stack(pages)
            im.save(Path(out_dir, f"{name}__{key}.png"))
            out.append((f"{name}__{key} ({len(members)} pages)", dpi, im.size))
    if root or stack or not subs:
        if root_sch is None:
            print(f"{name}: no root sheet in the set; --root / --stack skipped", file=sys.stderr)
            return out
        with tempfile.TemporaryDirectory() as td:
            # The root resolves its sub-sheets by the file names its Sheetfile properties carry:
            # <sheet>.kicad_sch — which is what a project dir holds and what a golden set is renamed to.
            shutil.copy(root_sch, Path(td, name + ".kicad_sch"))
            for sheet, f in subs:
                shutil.copy(f, Path(td, sheet + ".kicad_sch"))
            res = render_schematic(Path(td, name + ".kicad_sch"), Path(td, "r.png"), dpi=150, crop=True)
            if not res.get("ok"):
                raise RuntimeError(f"{root_sch}: {res}")
            pages = [Image.open(q).convert("RGB") for q in res["pages"]]
            if root or not subs:
                p0 = pages[0]
                k = max(1.0, min_px / max(p0.size))
                p0 = p0.resize((int(p0.width * k), int(p0.height * k)), Image.LANCZOS) if k > 1 else p0
                p0.save(Path(out_dir, f"{name}__{ROOT_SHEET}.png"))
                out.append((f"{name}__{ROOT_SHEET}", 150, p0.size))
            if stack:
                im = _stack(pages)
                im.save(Path(out_dir, f"{name}.png"))
                out.append((name, 150, im.size))
    return out


def render_project(path, out_dir, min_px, max_dpi, root=False, stack=False, group_splits=False):
    """One PNG per sub-sheet (``<project>__<sheet>.png``), optional root and stack renders.

    ``group_splits``: the real-estate planner splits an authored sheet ``X`` into pages ``X_p1``,
    ``X_p2``, …; with this flag those pages are stacked into ONE ``<project>__X.png`` so an arm that
    split pairs against an arm that did not (auto_split on/off, or two mains that split differently)
    at the authored-sheet grain. Each page is still rendered at --min-px before stacking."""
    name, root_sch, subs = project_sheets(path)
    return _render_sheet_set(name, root_sch, subs, out_dir, min_px, max_dpi, root=root, stack=stack,
                             group_splits=group_splits)


def render_golden_dir(path, out_dir, min_px, max_dpi, root=False, stack=False, group_splits=False):
    """A directory of goldens (SR-2436): each ``<fixture>__<sheet>`` set as a project (root never rendered
    unless --root), every other sheet file as a single sheet under its own stem."""
    out = []
    for fixture, root_sch, subs in golden_projects(path):
        out += _render_sheet_set(fixture, root_sch, subs, out_dir, min_px, max_dpi, root=root,
                                 stack=stack, group_splits=group_splits)
    for f in flat_goldens(path):
        dpi, size = render_one(f, Path(out_dir, stem_of(f) + ".png"), min_px, max_dpi)
        out.append((stem_of(f), dpi, size))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--min-px", type=int, default=1400)
    ap.add_argument("--max-dpi", type=int, default=600)
    ap.add_argument("--project", action="store_true",
                    help="inputs are hierarchical project dirs / root sheets (SR-2389) or golden dirs (SR-2436)")
    ap.add_argument("--root", action="store_true", help="with --project: also render the root sheet")
    ap.add_argument("--stack", action="store_true", help="with --project: also render the whole-project stack")
    ap.add_argument("--group-splits", action="store_true",
                    help="with --project: stack an authored sheet's auto-split pages X_p1, X_p2… into one X.png")
    ap.add_argument("inputs", nargs="+")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    if a.project:
        n = 0
        for x in a.inputs:
            fn = render_project
            if is_golden_dir(x):
                fn = render_golden_dir
                print(describe_golden_dir(x))
            for stem, dpi, size in fn(x, a.out, a.min_px, a.max_dpi, root=a.root, stack=a.stack,
                                      group_splits=a.group_splits):
                print(f"{stem}: {size[0]}x{size[1]} px at {dpi} dpi")
                n += 1
        print(f"{n} renders from {len(a.inputs)} input(s) -> {a.out}")
        return
    files = []
    for x in a.inputs:
        p = Path(x)
        files += sorted(q for q in p.iterdir() if q.name.endswith((".kicad_sch", ".canon.sch"))) if p.is_dir() else [p]
    skipped = [f for f in files if is_root_golden(f)]
    for f in skipped:
        # a hierarchical root alone: sheet boxes with no circuit, and its sub-sheets are not beside it.
        print(f"{stem_of(f)}: root sheet of a hierarchical golden, skipped (render the set with --project)")
    files = [f for f in files if not is_root_golden(f)]
    for f in files:
        out = Path(a.out, stem_of(f) + ".png")
        dpi, size = render_one(f, out, a.min_px, a.max_dpi)
        print(f"{stem_of(f)}: {size[0]}x{size[1]} px at {dpi} dpi")
    print(f"{len(files)} sheets -> {a.out}" + (f" ({len(skipped)} root sheet(s) skipped)" if skipped else ""))


if __name__ == "__main__":
    main()
