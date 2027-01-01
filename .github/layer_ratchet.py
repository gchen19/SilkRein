#!/usr/bin/env python3
"""Layer ratchet (SR-3085, step 1 of SR-3084): no new import across the package table.

SR-3084 splits ``kicad_mcp`` into eleven ``silkrein-*`` packages in five layers.
Before any file moves, this script writes the split down as two tables and
checks the code against them:

  * ``PACKAGE_RULES`` — which package every product module will live in. Rules
    are dotted names under ``kicad_mcp`` with an optional ``*`` glob; the most
    specific matching rule wins (``authoring.pcb.spec_model`` -> core beats
    ``authoring.pcb`` -> layout beats ``authoring`` -> authoring), so a new file
    inherits its directory's package. A product module that no rule matches
    fails the check: every new top-level file needs a home.
  * ``ALLOWED`` — which packages each package may import. An import of a module
    in a package not listed (and not itself) is a **crossing**.

Every import counts, including imports inside function bodies. The tree breaks
its cycles with those, and once the packages install separately such an import
fails at call time instead of at install time. Edges are found by
``ImportGraph.boundary_imports`` (``ast`` only; nothing is imported).

Today's crossings are the ceiling, and the ceiling only comes down. The check is
measured against the MERGE BASE, like ``size_ratchet.py`` and for the same
reason: a committed exceptions list goes stale within hours on this repo and
then fails PRs for crossings that are not theirs. Crossings are counted per
``(from-package, to-package)`` pair, and a PR fails when any pair's count rises.
Counting per pair, not per edge, is what lets a module move: when step 3 moves
``authoring/pcb_writer.py`` into core, the edges into it change names, and its
own crossings move with it, but no pair's count rises. A crossing may also
move DOWN the stack (SR-3087): when a module stops importing a higher-layer
module and imports a lower one instead (a facade replaced by the module behind
it), the new edge is excused by the one that went. It never moves up. Both sides are judged by
the HEAD tree's tables, so a PR that changes a table is judged by the rules it
proposes, and the table change itself is in its diff.

``--report`` prints the crossing matrix and every crossing edge: that is the
known-exceptions list the later steps of SR-3084 shrink to zero.

    python .github/layer_ratchet.py                       # what CI runs (vs origin/main)
    python .github/layer_ratchet.py --vs-base <ref>
    python .github/layer_ratchet.py --report              # today's crossings
    python .github/layer_ratchet.py --report --json out.json
    python .github/layer_ratchet.py --which kicad_mcp.authoring.pcb_writer

Exit status: 0 clean, 1 a crossing count rose or a module has no package,
2 the base could not be measured (a gate that cannot measure does not pass).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tarfile
import tempfile
from collections import defaultdict
from fnmatch import fnmatchcase
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import product_tree
from ci_import_graph import ImportGraph

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_REL = "kicad_mcp/kicad_mcp"               # the product package, repo-relative
ROOT = "kicad_mcp"                            # its import name

# --------------------------------------------------------------------------
# The split (SR-3084). Layer numbers are documentation; ALLOWED is the rule.
# --------------------------------------------------------------------------
LAYERS: dict[str, int] = {
    "core": 0,
    "parts": 1, "analysis": 1, "route": 1,
    "schematic": 2, "layout": 2, "em": 2, "firmware": 2, "fab": 2,
    "authoring": 3,
    "server": 4,
}

ALLOWED: dict[str, frozenset[str]] = {
    "core": frozenset(),
    "parts": frozenset({"core"}),
    "analysis": frozenset({"core"}),
    "route": frozenset({"core"}),
    "schematic": frozenset({"core", "parts"}),
    "layout": frozenset({"core", "parts", "analysis", "route"}),
    # em -> parts since SR-3088: openems reads the chip-antenna catalogue.
    "em": frozenset({"core", "parts", "analysis"}),
    "firmware": frozenset({"core", "parts", "schematic"}),
    # fab -> parts, layout since SR-3092: the order is built from the parts
    # catalogue (JLC columns, sourcing, part heights) and from the board itself
    # (footprint attributes, panels, isolation rules). Neither imports fab, so
    # fab sits on layout the way firmware sits on schematic.
    "fab": frozenset({"core", "parts", "analysis", "layout"}),
    "authoring": frozenset({"core", "parts", "analysis", "route", "schematic",
                            "layout", "em", "firmware", "fab"}),
    "server": frozenset(LAYERS) - {"server"},
}

# Dotted names below ``kicad_mcp``; ``""`` is the root package itself. A rule
# matches the module it names and everything under it; ``*`` globs within the
# name (``fab_*``). Most specific wins: more dotted parts, then longer text.
PACKAGE_RULES: dict[str, str] = {
    "": "core",
    # -- L0 core: KiCad I/O, the spec model, board parsing ------------------
    "sexpr": "core", "cli": "core", "drc*": "core",
    "rendering": "core", "workspace": "core", "path_policy": "core", "credentials": "core",
    "zone_*": "core", "copper_geometry": "core", "copper_raster": "core",
    "queries": "core", "ipc": "core", "component_values": "core",
    "schematic": "core", "legacy_schematic": "core", "npth_layers": "core",
    "render_dir": "core", "scratch_dir": "core", "lib_id_policy": "core",
    "erc_severity": "core", "ci_solver_job": "core", "kicad_install": "core",
    "module_command": "core",
    # the BGA escape-plan interface and the net-class floor rule: the router reads
    # both, layout implements / analysis re-exports them (SR-3089)
    "escape_plan": "core", "netclass_floors": "core",
    "authoring.pcb.spec_model": "core",
    "authoring.board_spec*": "core",
    "analysis.pdn_parse": "core",
    "analysis.board_stackup": "core",
    "analysis.pdn_constants": "core",
    # spec-model data and the .kicad_pro writer the spec model and project_file use
    "authoring.ratings": "core", "authoring.isolation": "core",
    "authoring.project_writer": "core",
    "authoring.via_hole_rule": "core",
    # fab stackup catalogs are spec data: they import only the spec model (SR-3087)
    "authoring.fab_stackup_catalog": "core",
    "authoring.fab_stackup_select": "core",
    # the closed-form line math a controlled-impedance spec resolves its stackup
    # with: the board spec back-solves heights and widths from it (SR-3087)
    "analysis.tline": "core", "analysis.single_ended_line": "core",
    "analysis.line_models": "core",
    "authoring.impedance_width": "core", "authoring.diff_pair_impedance": "core",
    # the emitter's two-pad land table, as data: the spec's size check reads
    # each package's pad gap from it (SR-3087)
    "authoring.passive_lands": "core",
    # stdlib-only fiducial geometry the core validator grades with (SR-3087)
    "authoring.pcb.fiducials": "core",
    # the 3D-model escape check every kicad-cli 3D export runs (SR-2699/SR-2740):
    # it reads model paths and nothing else of a footprint (SR-3087)
    "threed.model_scan": "core", "threed.model_strip": "core",
    "constraints": "core", "inflight": "core",
    # the Edge.Cuts outline box, which the openEMS exporter sizes its box from
    # without importing fab (SR-3088)
    "board_outline": "core",
    # the datasheet pin-limit file format: the extractor (parts) writes it and
    # the pin-voltage overlay (analysis) reads it (SR-3177)
    "pin_limits": "core",
    # KiCad's own netlist of a schematic, and the control-net names rule: the
    # schematic engine and the board placer both read them (SR-3090)
    "authoring.netlist_partition": "core", "control_nets": "core",
    # the supply pin a ``decouples`` means: the placer and the sheet's units (#1255)
    "supply_pins": "core",
    # the keep-out corridor rule (layout emits it, analysis grades it), the
    # enclosure spec model (fab checks fit, the placer reads keep-outs) and the
    # net-name role vocabulary (schematic and the board's test points) (SR-3091)
    "keepout_corridor": "core", "enclosure_spec": "core",
    # the thermal-metric kinds the datasheet parser writes and the JEDEC
    # cross-check reads (SR-3092)
    "thermal_kinds": "core",
    # the ``truncated`` marker of a capped tool result: the server writes it,
    # the requirements trace reads counts through it (#208)
    "result_marker": "core",
    "authoring.sch.net_roles": "core",
    # -- L1 parts: footprints, symbols, part data ---------------------------
    "footprints": "parts", "symbols": "parts", "connectors": "parts",
    "corpus": "parts", "datasheets": "parts", "extraction": "parts",
    "threed": "parts", "library_server": "parts",
    "authoring.sch.pin_roles": "core",
    # symbol pin geometry by lib id: the schematic and the decap inference read it (SR-3091)
    "authoring.sch.symbol_catalog": "parts",
    "authoring.footprint_resolver": "parts",
    "authoring.symbol_resolver": "parts",
    "authoring.symbol_lib": "parts", "authoring.symbol_text": "parts",
    "authoring.library_footprint": "parts",
    "authoring.mpn_resolver": "parts",
    "authoring.mouser_sourcing": "parts",
    # the footprint catalog and registry, and the spec parser that checks parts
    # against them (SR-3087)
    "authoring.pcb.footprint_catalog": "parts",
    "authoring.pcb.footprint_registry": "parts",
    "authoring.pcb.static_bodies": "parts",
    "authoring.pcb.spec_parse": "parts",
    # a footprint's pin -> pad numbers, which the schematic's package pins read (SR-3090)
    "authoring.pcb.pin_pad_map": "parts",
    # footprint-local graphics geometry, which the footprint resolver and the
    # layout's courtyard checks read (SR-3092)
    "authoring.pcb.footprint_graphics": "parts",
    # the pin-function table model (kicad_mcp.pin_functions/1): what datasheet
    # extraction writes and check_pinmux reads, so firmware depends on
    # extraction's output and not the reverse (SR-3092)
    "firmware.pin_functions": "parts",
    # -- L1 analysis ---------------------------------------------------------
    "analysis": "analysis", "simulation": "analysis", "spice_*": "analysis",
    "traceability": "analysis",
    "authoring.matching_network": "analysis",
    # the E-series value helpers the matching network snaps to (SR-3088)
    "authoring.filter_synth_values": "analysis",
    # the spec's nets as a graph: zones, stitching and the recipe binder read it (SR-3091)
    "authoring.circuit_to_netgraph": "analysis",
    # -- L1 route ------------------------------------------------------------
    "autorouter": "route",
    # -- L2 ------------------------------------------------------------------
    "authoring.sch": "schematic", "authoring.sch_gd": "schematic",
    "authoring.trace_solver": "schematic", "schematic_*": "schematic",
    "authoring.sch_writer": "schematic", "authoring.sch_extractor": "schematic",
    # the part-position lock and the subsystem / role inference the sheet
    # partitioner runs: only the schematic engine and authoring use them (SR-3090)
    "authoring.lockfile": "schematic",
    "authoring.subsystem_inference": "schematic", "authoring.role_inference": "schematic",
    # reads a routed board (through KRT's parser) back into a spec: no schematic
    # module imports it, and it needs the router's KRT locator (SR-3090)
    "authoring.sch_gd.pcb_to_spec": "authoring",
    "authoring.pcb": "layout", "authoring.recipes": "layout",
    # the legacy writer facade re-exports the layout emitters (SR-3087)
    "authoring.pcb_writer": "layout",
    # the net classes and clearances the board emitter writes: only layout,
    # authoring and the server import them (SR-3091)
    "authoring.net_settings": "layout", "authoring.netclass_fit": "layout",
    "authoring._net_taxonomy": "layout", "authoring.isolation_rules": "layout",
    # best-of-N sweeps and the recipe extractor drive the whole build_project,
    # and the toy boards are built through it: they are authoring (SR-3091)
    "authoring.recipes.place_best": "authoring",
    "authoring.recipes.place_nuisance": "authoring",
    "authoring.recipes.recipe_extractor": "authoring",
    "authoring.pcb.toys": "authoring",
    "openems": "em",
    "firmware": "firmware",
    # scores an extraction with check_pinmux's own function reader: a firmware
    # bench, imported only by tests and scripts (SR-3092)
    "extraction.pin_function_bench": "firmware",
    "manufacturing": "fab", "gerber_inspect": "fab", "fab_*": "fab",
    "copper_thieving*": "fab", "copper_balance": "fab", "enclosure*": "fab",
    "quoting": "fab",
    # panels, their coupons and project files, impedance coupons and the
    # isolation-spacing evidence: the fab bundle ships them, and they import
    # only core, analysis and layout (SR-3092)
    "authoring.panelize": "fab", "authoring.panel_coupons": "fab",
    "authoring.panel_project": "fab", "authoring.impedance_coupon": "fab",
    "authoring.spacing_evidence": "fab",
    # -- L3 authoring ----------------------------------------------------------
    "authoring": "authoring", "review": "authoring",
    # makes a detached board's .kicad_pro from a fab profile: it builds the
    # spec's net classes, so it sits with the emitters, not in core (SR-3087)
    "project_file": "authoring",
    # -- L4 the MCP server (the bundle) ----------------------------------------
    "command": "server", "mcp_app": "server", "server": "server", "tools": "server",
    "tool_profiles": "server", "server_provenance": "server",
    "call_log": "server", "stdio_guard": "server", "release_manifest": "server",
}

# Code that has moved lives in ``packages/silkrein-<name>/src/silkrein/<name>``
# and is imported as ``silkrein.<name>`` (``product_tree.py``). Such a module's
# package is its directory's, whatever PACKAGE_RULES says; the rules map only
# what is still in the legacy package.
NAMESPACE = product_tree.NAMESPACE
NAMESPACES = product_tree.NAMESPACES           # + the name the merge base may use

Edge = tuple[str, str]                        # (from module, to module)


def _rel(mod: str) -> str:
    """``mod`` below ``kicad_mcp``; a moved (``silkrein.…``) module is whole."""
    if mod == ROOT:
        return ""
    if mod.startswith(ROOT + "."):
        return mod[len(ROOT) + 1:]
    return mod


def is_moved(mod: str) -> bool:
    """True for a module that lives in a ``packages/`` root (``silkrein.…``)."""
    return mod.startswith(tuple(ns + "." for ns in NAMESPACES))


def _rule_matches(rule: str, rel: str) -> bool:
    if rule == "":
        return rel == ""
    return fnmatchcase(rel, rule) or fnmatchcase(rel, rule + ".*")


def package_of(mod: str, rules: dict[str, str] | None = None) -> str | None:
    """The package ``mod`` belongs to, or None.

    ``silkrein.<name>.…`` belongs to ``<name>`` (its directory decides); a
    ``kicad_mcp.…`` module is looked up in the rules.
    """
    if is_moved(mod):
        name = mod.split(".")[1]
        return name if name in LAYERS else None
    if mod != ROOT and not mod.startswith(ROOT + "."):
        return None
    rules = PACKAGE_RULES if rules is None else rules
    rel = _rel(mod)
    best: tuple[int, int] | None = None
    pkg = None
    for rule, target in rules.items():
        if _rule_matches(rule, rel):
            key = (rule.count(".") + (1 if rule else 0), len(rule))
            if best is None or key > best:
                best, pkg = key, target
    return pkg


def is_crossing(src_pkg: str, dst_pkg: str,
                allowed: dict[str, frozenset[str]] | None = None) -> bool:
    allowed = ALLOWED if allowed is None else allowed
    return src_pkg != dst_pkg and dst_pkg not in allowed[src_pkg]


class Measurement:
    """Every crossing edge of one tree, under the tables in this file.

    ``pkg_dir`` is the tree's legacy package (``<repo>/kicad_mcp/kicad_mcp``).
    The tree's ``packages/*/src/silkrein/*`` roots are measured with it, found
    by ``product_tree``, so a module that moves out of the legacy package stays
    in the measurement (SR-3087): a gate that read only the legacy dir would stop
    seeing moved code and still pass.
    """

    def __init__(self, pkg_dir: Path):
        self.pkg_dir = Path(pkg_dir)
        self.repo = self.pkg_dir.parent.parent
        self.graph = ImportGraph.for_tree(self.repo)
        if self.graph.pkg_dir.resolve() != self.pkg_dir.resolve():
            self.graph = ImportGraph(self.pkg_dir)   # not laid out as a repo
        self.unmapped: list[str] = []
        # (src_pkg, dst_pkg) -> {edge: (lineno, lazy)}
        self.crossings: dict[tuple[str, str], dict[Edge, tuple[int, bool]]] = defaultdict(dict)
        # Moved code importing the legacy package: {edge: (lineno, lazy)}. Not
        # a crossing, a dead end: ``kicad_mcp`` is not a dependency any
        # ``silkrein-*`` package may declare, so these are refused outright.
        self.legacy_imports: dict[Edge, tuple[int, bool]] = {}
        self.edges_total = 0
        mods = self.graph.modules()
        owner = {}
        for m in mods:
            p = package_of(m)
            if p is None:
                self.unmapped.append(m)
            owner[m] = p
        for m in sorted(mods):
            sp = owner[m]
            if sp is None:
                continue
            seen: set[str] = set()
            for target, lineno, lazy in self.graph.boundary_imports(m):
                if target in seen:
                    continue
                seen.add(target)
                self.edges_total += 1
                if is_moved(m) and not is_moved(target):
                    self.legacy_imports[(m, target)] = (lineno, lazy)
                dp = owner.get(target)
                if dp is None or not is_crossing(sp, dp):
                    continue
                self.crossings[(sp, dp)][(m, target)] = (lineno, lazy)

    def counts(self) -> dict[tuple[str, str], int]:
        return {k: len(v) for k, v in self.crossings.items() if v}

    def path_of(self, mod: str) -> str:
        p = self.graph.modules()[mod]
        return str(p.resolve().relative_to(self.repo.resolve()))


# -- git ---------------------------------------------------------------------
def _git(*args: str, binary: bool = False):
    proc = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True,
                          text=not binary, check=False)
    if proc.returncode != 0:
        err = proc.stderr if isinstance(proc.stderr, str) else proc.stderr.decode(
            "utf-8", "replace")
        print(f"layer_ratchet: `git {' '.join(args)}` failed: {err.strip()[:400]}",
              file=sys.stderr)
        raise SystemExit(2)
    return proc.stdout


def measure_ref(ref: str) -> Measurement:
    """Measure the product package as it is at ``ref`` (extracted to a temp dir)."""
    base = _git("merge-base", "HEAD", ref).strip()
    # The packages/ roots too, where the base has them: moved code is measured.
    paths = [PKG_REL, *(["packages"] if _git("ls-tree", "--name-only", base,
                                             "packages").strip() else [])]
    with tempfile.TemporaryDirectory(prefix="layer_ratchet_") as tmp:
        tar_path = Path(tmp) / "base.tar"
        tar_path.write_bytes(_git("archive", "--format=tar", base, "--", *paths,
                                  binary=True))
        with tarfile.open(tar_path) as tf:
            try:
                tf.extractall(tmp, filter="data")
            except TypeError:                # Python without PEP 706 (< 3.10.12)
                tf.extractall(tmp)             # our own `git archive` output
        return Measurement(Path(tmp) / PKG_REL)


# -- output --------------------------------------------------------------------
def print_matrix(meas: Measurement) -> None:
    counts = meas.counts()
    pkgs = sorted(LAYERS, key=lambda p: (LAYERS[p], p))
    width = max(len(p) for p in pkgs)
    corner = "from \\ to"
    print(f"{corner:>{width}}  " + " ".join(f"{p[:6]:>6}" for p in pkgs))
    for s in pkgs:
        cells = []
        for d in pkgs:
            n = counts.get((s, d), 0)
            cells.append(f"{(n or '.'):>6}" if s != d else f"{'-':>6}")
        print(f"{s:>{width}}  " + " ".join(cells))
    lazy = sum(1 for v in meas.crossings.values() for _ln, lz in v.values() if lz)
    print(f"\n{sum(counts.values())} crossing edges ({lazy} inside functions) "
          f"of {meas.edges_total} package-internal import edges; "
          f"{len(meas.graph.modules())} modules.")


def print_edges(meas: Measurement) -> None:
    for (s, d), edges in sorted(meas.crossings.items(),
                                key=lambda kv: (LAYERS[kv[0][0]], kv[0])):
        if not edges:
            continue
        print(f"\n## {s} -> {d}  ({len(edges)})")
        for (m, t), (ln, lazy) in sorted(edges.items()):
            mark = "  [in function]" if lazy else ""
            print(f"  {meas.path_of(m)}:{ln}  {_rel(m)} -> {_rel(t)}{mark}")


def as_json(meas: Measurement) -> dict:
    return {
        "counts": {f"{s}->{d}": n for (s, d), n in sorted(meas.counts().items())},
        "edges": [
            {"from": _rel(m), "to": _rel(t), "from_package": s, "to_package": d,
             "file": meas.path_of(m), "line": ln, "in_function": lazy}
            for (s, d), edges in sorted(meas.crossings.items())
            for (m, t), (ln, lazy) in sorted(edges.items())
        ],
        "unmapped": sorted(meas.unmapped),
    }


def _vanished_by_module(base: Measurement, head: Measurement) -> dict[str, list[int]]:
    """Per importing module, the layers of its base crossings that are gone in head."""
    gone: dict[str, list[int]] = defaultdict(list)
    for (_s, d), edges in base.crossings.items():
        for (m, t) in edges:
            if (m, t) not in head.crossings.get((_s, d), {}):
                gone[m].append(LAYERS[d])
    for layers in gone.values():
        layers.sort(reverse=True)
    return gone


def compare(base: Measurement, head: Measurement) -> list[str]:
    """Failure lines: a pair whose crossing count rose, and unmapped modules.

    A crossing may move DOWN the stack: a new edge from module ``m`` is excused
    when one of ``m``'s base crossings into a strictly higher layer is gone, so
    re-pointing ``m`` from a layout facade at the parts module behind it passes
    (SR-3087). Each vanished edge excuses one new edge; a crossing never moves up.
    """
    out = [f"{head.path_of(m)}: `{m}` is in no package of the layer table — "
           f"code under packages/ goes in a `{NAMESPACE}.<package>` the table names"
           if is_moved(m) else
           f"{head.path_of(m)}: no package rule matches `{_rel(m)}` — add it "
           "to PACKAGE_RULES in .github/layer_ratchet.py" for m in sorted(head.unmapped)]
    for (m, t), (ln, lazy) in sorted(head.legacy_imports.items()):
        if (m, t) not in base.legacy_imports:
            mark = " [in function]" if lazy else ""
            out.append(f"{head.path_of(m)}:{ln}: moved module `{m}` imports the "
                       f"legacy package (`{t}`){mark} — import it from its "
                       f"`{NAMESPACE}.*` home, or move it first")
    bc, hc = base.counts(), head.counts()
    gone = _vanished_by_module(base, head)
    for pair in sorted(hc, key=lambda p: (LAYERS[p[0]], p)):
        if hc[pair] <= bc.get(pair, 0):
            continue
        s, d = pair
        old = set(base.crossings.get(pair, {}))
        unexcused = []
        for (m, t), (ln, lazy) in sorted(head.crossings[pair].items()):
            if (m, t) in old:
                continue
            pool = gone.get(m, [])
            if pool and pool[0] > LAYERS[d]:
                pool.pop(0)                           # moved down: excused
                continue
            unexcused.append((m, t, ln, lazy))
        if hc[pair] - (len(head.crossings[pair]) - len(old & set(head.crossings[pair]))
                       - len(unexcused)) <= bc.get(pair, 0):
            continue
        out.append(f"{s} -> {d}: {bc.get(pair, 0)} -> {hc[pair]} crossing imports "
                   f"({s} may import only: {', '.join(sorted(ALLOWED[s])) or 'nothing'})")
        for m, t, ln, lazy in unexcused:
            mark = " [in function]" if lazy else ""
            out.append(f"  + {head.path_of(m)}:{ln}  {_rel(m)} -> {_rel(t)}{mark}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vs-base", default="origin/main",
                    help="ref whose merge base with HEAD is the ceiling (default origin/main)")
    ap.add_argument("--report", action="store_true",
                    help="print today's crossings for the working tree and exit 0")
    ap.add_argument("--json", metavar="PATH", help="with --report: also write JSON here")
    ap.add_argument("--which", metavar="MODULE", nargs="+",
                    help="print the package each dotted module belongs to")
    ap.add_argument("--pkg-dir", type=Path, default=REPO_ROOT / PKG_REL,
                    help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.which:
        for m in args.which:
            full = (m if m == ROOT or m.startswith((ROOT + ".", NAMESPACE + "."))
                    else f"{ROOT}.{m}")
            print(f"{full}: {package_of(full)}")
        return 0

    head = Measurement(args.pkg_dir)
    if args.report:
        print_matrix(head)
        print_edges(head)
        if head.unmapped:
            print("\nunmapped modules:", *sorted(head.unmapped), sep="\n  ")
        if args.json:
            Path(args.json).write_text(json.dumps(as_json(head), indent=1) + "\n")
        return 0

    base = measure_ref(args.vs_base)
    failures = compare(base, head)
    total_b, total_h = sum(base.counts().values()), sum(head.counts().values())
    if failures:
        print("layer_ratchet: this branch adds imports that cross the package "
              "table (SR-3084):\n", file=sys.stderr)
        print("\n".join(failures), file=sys.stderr)
        print("\nMove the code to a package the importer may use, invert the "
              "dependency (pass it in, or put an interface in the lower package), "
              "or — if the table itself is wrong — change PACKAGE_RULES / ALLOWED "
              "in the same PR and say why.", file=sys.stderr)
        return 1
    print(f"layer_ratchet: ok — {total_h} crossing imports (merge base {total_b}); "
          "no package pair grew.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
