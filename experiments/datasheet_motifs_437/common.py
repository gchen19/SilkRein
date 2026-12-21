"""Shared plumbing for the #437 proof of concept (datasheet-shaped symbols and
reference-design templates for LMR33630 and LT8640).

Nothing here is imported by product code. The build helpers drive the real
``build_project`` (sch_gd engine) with ``sch_at_mm`` / ``sch_rotation_deg``
pins (#404/#405) and ``_lib_symbols`` for the datasheet-shaped symbol, then
read back ERC, the netlist and the eyeball-lens legibility score.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

import kicad_mcp

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
KICAD_MCP = REPO / "kicad_mcp"
CORPUS = KICAD_MCP / "tests" / "datasets" / "hand_authored_references"
FIXTURES = ("lmr33630", "lt8640")

# pytest-style guard: never reach a live KiCad editor from an experiment.
os.environ.setdefault("KICAD_API_SOCKET", "ipc:///nonexistent/kicad-api.sock")


def load_fixture_spec(fx: str) -> dict:
    """The corpus fixture spec, unmodified."""
    return json.loads((CORPUS / fx / "spec.json").read_text())


def assert_tree() -> str:
    """Fail unless ``kicad_mcp`` and ``silkroute`` import from THIS checkout (a
    worktree's venv is a symlink to the main checkout's)."""
    import silkroute.schematic

    here = str(REPO)
    for mod in (kicad_mcp, silkroute.schematic):
        path = str(next(iter(mod.__path__)))
        if not path.startswith(here):
            msg = f"{mod.__name__} imports from {path}, not {here}"
            raise RuntimeError(msg)
    return str(next(iter(kicad_mcp.__path__)))


def build(spec: dict, out_dir: Path, name: str, extra_lib_symbols: dict | None = None) -> dict:
    """``build_project`` on ``spec``; return the result dict.

    ``strict_footprints=False``: the LT8640 fixture's ``LT8640_UDCF`` land
    pattern is withheld from the public tree (vendor data), and this study is
    about the schematic only, so an unresolved footprint must not stop it."""
    from kicad_mcp.authoring.project_builder import build_project

    out_dir.mkdir(parents=True, exist_ok=True)
    res = build_project(spec, out_dir, project_name=name,
                        extra_lib_symbols=extra_lib_symbols, preserve_edits=False,
                        strict_footprints=False)
    return res if isinstance(res, dict) else getattr(res, "__dict__", {"result": str(res)})


def run_erc(sch: Path) -> dict:
    """``kicad-cli sch erc`` → ``{errors, warnings, by_type}``."""
    with tempfile.TemporaryDirectory() as td:
        rep = Path(td) / "erc.json"
        subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all",
                        "-o", str(rep), str(sch)], check=False, capture_output=True, text=True)
        data = json.loads(rep.read_text())
    errors = warnings = 0
    by_type: dict[str, int] = {}
    for sheet in data.get("sheets", []):
        for v in sheet.get("violations", []):
            sev = v.get("severity")
            if sev == "error":
                errors += 1
            elif sev == "warning":
                warnings += 1
            key = f"{sev}:{v.get('type')}"
            by_type[key] = by_type.get(key, 0) + 1
    return {"errors": errors, "warnings": warnings, "by_type": by_type}


def netlist_partition(sch: Path) -> set[frozenset[tuple[str, str]]]:
    """kicad-cli's netlist of ``sch`` as a set of node sets (net names dropped:
    the partition is what must be identical). Single-node nets are kept, so an
    unconnected pin shows up as its own singleton."""
    from kicad_mcp import sexpr

    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "net.net"
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr",
                        "-o", str(out), str(sch)], check=True, capture_output=True, text=True)
        tree = sexpr.loads(out.read_text())
    nets = set()

    def walk(node):
        if isinstance(node, list) and node:
            if str(node[0]) == "net":
                nodes = []
                for child in node[1:]:
                    if isinstance(child, list) and child and str(child[0]) == "node":
                        ref = pin = None
                        for kv in child[1:]:
                            if isinstance(kv, list) and kv and str(kv[0]) == "ref":
                                ref = str(kv[1])
                            if isinstance(kv, list) and kv and str(kv[0]) == "pin":
                                pin = str(kv[1])
                        nodes.append((ref, pin))
                if nodes:
                    nets.add(frozenset(nodes))
                return
            for child in node[1:]:
                walk(child)
    walk(tree)
    return nets


def spec_partition(spec: dict) -> set[frozenset[tuple[str, str]]]:
    """The spec's nets as node sets (multi-node nets only)."""
    return {frozenset((str(r), str(p)) for r, p in n["nodes"]) for n in spec["nets"]}


def multi(part: set[frozenset]) -> set[frozenset]:
    """Drop singleton nets (an unconnected pin), keep every connected net."""
    return {n for n in part if len(n) > 1}


def eyeball_score(sch: Path, spec: dict | None = None) -> dict:
    """The eyeball-lens legibility report (``score_schematic`` lens="eyeball")."""
    from silkroute.schematic.schematic_inspect import score_schematic_report

    rep = score_schematic_report(str(sch), spec=spec, lens="eyeball")
    summ = rep.get("summary") or {}
    kinds: dict[str, dict[str, int]] = {}
    for tier in ("lethal", "hard", "soft"):
        for v in (rep.get("violations") or {}).get(tier, []) or []:
            kinds.setdefault(tier, {})
            kinds[tier][v.get("kind")] = kinds[tier].get(v.get("kind"), 0) + 1
    return {"ok": rep.get("ok", True), "summary": summ, "lex": rep.get("lex"), "kinds": kinds}


def render(sch: Path, label: str, png_name: str) -> Path:
    """Render ``sch`` to PNG under ``kicad_mcp/renders/schematic/<date>/<label>/``."""
    from silkroute.core.render_dir import category_render_dir
    from silkroute.core.rendering import render_schematic

    out_dir = Path(category_render_dir("schematic", label))
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / png_name
    render_schematic(str(sch), str(out), dpi=150, crop=True)
    return out


def ink_counts(sch: Path) -> dict:
    """What the sheet draws connections WITH: wire segments, net labels (local +
    global), power glyphs (GND, PWR_FLAG, rails) and junctions. A label is the
    emitter's fallback when it does not draw a wire, so labels / (labels +
    wires) is a rough "label soup" index."""
    import re

    text = sch.read_text()
    wires = len(re.findall(r"^\t\(wire\b", text, re.MULTILINE))
    labels = len(re.findall(r"^\t\((?:label|global_label|hierarchical_label)\b", text, re.MULTILINE))
    power = len(re.findall(r'^\t\(symbol\s*\n\s*\(lib_id "power:', text, re.MULTILINE))
    junctions = len(re.findall(r"^\t\(junction\b", text, re.MULTILINE))
    return {"wires": wires, "labels": labels, "power_glyphs": power, "junctions": junctions}

