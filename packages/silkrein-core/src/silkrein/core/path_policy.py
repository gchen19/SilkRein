"""Which MCP tool arguments carry filesystem paths, and how each is confined.

Issue SR-240 added an opt-in workspace root (``KICAD_MCP_WORKSPACE_ROOT``,
:mod:`kicad_mcp.workspace`). It was enforced by argument NAME against a
hand-kept set, and the set drifted: by SR-2605, ``pcb`` (15 tools), ``pcb_in`` /
``pcb_out``, ``pcb_a`` / ``pcb_b``, ``directory``, ``gerber_dir``, ``pdf_path``,
``sim_dir`` and a dozen more reached their tools unconfined, and paths nested
in dict / list arguments (a SPICE model's ``lib_path``, an IBIS ``path``) were
never looked at.

This module is the one table. Every argument that can name a file is listed
in :data:`RULES` with *how* it is confined; every argument whose NAME looks
like a path (:data:`PATH_SHAPED`) but is not one is listed in :data:`EXEMPT`
(or :data:`TOOL_EXEMPT`, for a name that is a path on one tool and an enum on
another) with the reason. ``tests/test_path_policy_2605.py`` walks every
registered tool's signature and fails on a path-shaped parameter that is in
neither — so a new tool cannot ship an unconfined path by spelling it
differently.

Rule kinds (all are no-ops when no workspace root is configured):

``path``          resolved against the root, escapes refused, value replaced by
                  the confined absolute path (the SR-240 behaviour).
``name_or_path``  a bundled-library NAME or a file path (``recipe``). A value
                  that looks like a path, or that names a file under the root,
                  is confined as ``path``; a bare name is left for the library
                  lookup — unless it names an existing file OUTSIDE the root
                  (the tool's ``Path(s).exists()`` check is cwd-relative), which
                  is refused.
``fragment``      a name joined to a confined base inside the tool
                  (``project_name``); refused when absolute or carrying ``..``.
``url``           fetched with ``urllib`` — which also opens ``file://``; only
                  ``http`` / ``https`` are accepted under a root.
``binary``        an executable the tool RUNS (``appimage_path``). Confining it
                  would still let an agent run a file it wrote into the
                  workspace, so an explicit value is refused under a root; the
                  tool's auto-discovery still works.

``at`` selects where in the value the rule applies: ``()`` the argument itself,
``("*",)`` each list element / dict value, ``("*", "lib_path")`` that key of
each element, ``("path",)`` that key of a dict argument. Only ``str`` leaves are
touched; anything else (a dict where a path may also be a dict, ``None``) is
passed through.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .workspace import ENV_VAR, confine, workspace_root

__all__ = [
    "BINARY", "ENV_VAR", "FRAGMENT", "NAME_ARG_NAMES", "NAME_OR_PATH", "PATH",
    "PATH_ARG_NAMES", "URL", "Rule", "classify", "confine", "each_text", "guard_kwargs",
    "rules_for", "workspace_root",
]

PATH = "path"
NAME_OR_PATH = "name_or_path"
FRAGMENT = "fragment"
URL = "url"
BINARY = "binary"
KINDS = frozenset({PATH, NAME_OR_PATH, FRAGMENT, URL, BINARY})


@dataclass(frozen=True)
class Rule:
    kind: str
    at: tuple = ()
    # ``None`` = this rule applies on every tool taking the argument; a set =
    # only on those tools (the name means something else elsewhere).
    tools: frozenset | None = None


def _r(kind: str, *at: str, tools: set | None = None) -> tuple:
    return (Rule(kind, tuple(at), frozenset(tools) if tools else None),)


_SPICE_TOOLS = {"spice_simulate", "spice_sweep_parameter",
                "spice_monte_carlo", "spice_worst_case"}
_COMPARE = frozenset({"spice_compare_candidates"})
_SWEEP_TOOLS = frozenset({"tune_antenna_match", "compare_antenna_match",
                          "antenna_to_touchstone"})

# --- the confined arguments ------------------------------------------------
RULES: dict[str, tuple[Rule, ...]] = {
    # board / schematic / project inputs
    **{n: _r(PATH) for n in (
        "project_path", "pcb_path", "sch_path", "project", "routed_pcb",
        "baseline_routed_pcb", "baseline_pcb_path", "constraints_path",
        "kicad_mod_path", "step_path",
        "before_pcb",                 # explain_route: the board before the route (#143)
        "pcb", "pcb_in", "pcb_a", "pcb_b",                       # SR-2605
        "sch_a", "sch_b",                                        # SR-2581
        "spec_or_project",            # str = a project path; a dict passes through
        "rules_from",                 # board / .kicad_pro / dir to copy rules from
        "trace_path",                                             # SR-2591
        "reqif_path",                 # trace_requirements: ReqIF read (SR-2644)
        "comparison_path",            # record_part_selection: a saved comparison read (#597)
        "dxf_path",                   # import_board_outline: a DXF drawing read (#705)
        "plan_path", "placement_plan",   # a .placement.json plan read back (#370)
        "spec_path",                  # check_sheets / compose_sheets: a spec read (#719)
    )},
    # outputs — every one is a write surface
    **{n: _r(PATH) for n in (
        "out_dir", "out_path", "out_pcb", "out_png", "out_file",
        "pcb_out",                                                # SR-2605
        "constraints_out",            # plan_isolation_layout's sidecar
        "out_s1p",                    # antenna match: Touchstone written (#612)
        "out_csv",                    # compare_routes: optional semicolon CSV (#1147)
        "dest",                       # download_jlc_parts_snapshot's SQLite DB
        "sim_dir",                    # openEMS scratch — written AND read back
    )},
    # directories read (or, for schematic_dir, rewritten in place by KRT)
    **{n: _r(PATH) for n in (
        "library_dir", "pretty_dir", "ul_dir", "review_dir", "cache_dir",
        "schematic_dir", "directory", "gerber_dir", "zephyr_base",
        "project_dir",                # attach_3d_model: what ${KIPRJMOD} stands for (#711)
        "doorstop_dir",               # trace_requirements: Doorstop tree read (SR-2674)
        "pin_limits_dir",             # pin-voltage check: per-MPN limit JSON read (SR-3177)
        "electrical_characteristics_dir",  # per-MPN datasheet tables (#462, #592)
        "curves_dir",  # per-MPN characteristic curves and check images (#593)
        "records_dir",  # check_part_selections: selection records read (#597)
        "fab_dir",  # design_review: an exported fab package read (#468)
    )},
    # other files read
    **{n: _r(PATH) for n in (
        "pdf_path", "ibs_path", "manifest", "figure", "ul_bundle",
        "nport_npz",                  # frame_antenna_states: a saved solve (#612)
    )},
    # SPICE: ``source`` is the .kicad_sch / .kicad_pro / .cir to simulate on the
    # spice tools only (triage_parts: a backend enum; synthesize_power_tree: a dict).
    "source": _r(PATH, tools=_SPICE_TOOLS),
    # nested paths
    "search_roots": _r(PATH, "*"),          # find_3d_model: list of dirs scanned
    "artifacts": _r(PATH, "*"),             # record_trace_check: files hashed
    "design_files": _r(PATH, "*"),          # record_trace_check: design hashed (SR-2644)
    "record_files": _r(PATH, "*"),          # record_design_change: {record: file} hashed (#471)
    "pin_data": _r(PATH, "*"),              # {ref: vendor pin file}
    "datasheets": _r(PATH, "*"),            # {ref: datasheet pdf}
    "part_thermal": (Rule(PATH, ("*", "footprint")),         # triage_parts (#594):
                     Rule(PATH, ("*", "datasheet_pdf"))),    # {mpn: {files read}}
    "dissipation": _r(PATH, "*", "datasheet_pdf"),  # {ref: {theta_jc read from a pdf}}
    "application_circuits": _r(PATH, "*"),  # compare_solutions: {name: saved circuit} (#595)
    "driver_ibis": _r(PATH, "path"),        # {"path": <.ibs>, "pin": …}
    "receiver_ibis": _r(PATH, "path"),
    # a compared part's own library (#596)
    "candidates": (Rule(PATH, ("*", "model", "lib_path"), _COMPARE),
                   Rule(URL, ("*", "model", "url"), _COMPARE)),
    # a sweep: "<file>.s1p" / a board, or {"path": <file>, "port": n} (#612)
    "antenna": (Rule(PATH, (), _SWEEP_TOOLS), Rule(PATH, ("path",), _SWEEP_TOOLS)),
    "own_parts": _r(PATH, "*", "s2p"),      # compare_antenna_match: a maker's part file (#990)
    # construct_antenna: a drawing as a JSON file; a dict passes through (#1085)
    "drawing": _r(PATH),
    "models": (Rule(PATH, ("*", "lib_path")),       # vendor .lib read
               Rule(URL, ("*", "url"))),            # fetched with urllib
    # library name OR a JSON path
    "recipe": _r(NAME_OR_PATH),
    "layout_recipes": _r(NAME_OR_PATH, "*"),
    # fragments joined to a base inside the tool
    **{n: _r(FRAGMENT) for n in (
        "project_name", "library_subdir",
        "name",                # fab zip / footprint / recipe file stem
        "label",               # render_gerbers: renders/gerber/<day>/<label>/
        "part_number",         # cache / library entry dir names
        "slug_or_part_number", "footprint_stem",
    )},
    "url": _r(URL),
    "datasheet_url": _r(URL),
    "appimage_path": _r(BINARY),
}

# --- path-shaped names that are NOT paths ---------------------------------
EXEMPT: dict[str, str] = {
    "allow_datasheet_extraction": "bool: False turns off check_pinmux's LLM datasheet pass",
    "allow_kicad_lib": "bool: may generate_part fall back to the stock KiCad library",
    "directives": ("SPICE directive lines (text, not a path); the paths they name "
                   "are confined in the finished deck by spice_deck_guard"),
    "ecosystem": "wireless-module ecosystem filter (enum)",
    "extra_lib_symbols": "inline lib_symbols S-expressions keyed by lib id (text)",
    "fab_profile": "fab profile NAME from list_fab_profiles",
    "grid_step": "routing grid pitch (float)",
    "ibis_corner": "IBIS corner enum (typ/min/max)",
    "ibis_edge_source": "IBIS edge-source enum",
    "keep_sim_dirs": "enum best/all/none — which openEMS dirs to keep",
    "layout_recipes_hard": "bool",
    "lib_id": "symbol lib id 'Lib:Name', resolved through the library table",
    "model": "a VLM model id (extract_*) or an IBIS model name (describe_ibis_model)",
    "outer_cu_um": "copper thickness (number)",
    "outer_mm": "coil outline [width, height] (numbers)",
    "path_exponent": "propagation path-loss exponent (number)",
    "path_loss_db": "propagation path loss (number)",
    "path_model": "propagation model enum (free space, indoor, …)",
    "path_style": "enum for how the 3D model path is written",
    "profile": "derating profile name",
    "sch_gd_levers": "dict of layout-solver knobs",
    "schematic": "bool: emit the schematic",
    "use_library_recipes": "bool",
    "with_pdf_only": "bool filter",
    "step_at_s": "the time of a step in a transient run (number)",
    "zip_bundle": "bool: also zip the fab package",
}

# a name that is a path on some tools (see ``RULES[name].tools``) and not on these
TOOL_EXEMPT: dict[tuple[str, str], str] = {
    ("triage_parts", "source"): "supply backend enum ('digikey', …)",
    ("synthesize_power_tree", "source"): "dict describing the external input rail",
    # #596: ``candidates`` holds a library's path on spice_compare_candidates only
    **{(tool, "candidates"): "part listings or names, as dicts or text; no path among them"
       for tool in ("compare_parts", "find_alternates", "select_isolation_barrier",
                    "triage_parts")},
    ("compare_solutions", "candidates"): (
        "regulators with the parts around them, as dicts; a circuit in one is its data, and "
        "the files are named in application_circuits"),
    # #381
    ("plan_placement", "build_project_options"): (
        "dict of build_project keywords; the tool confines the paths among them "
        "with guard_kwargs(…, 'build_project')"),
}

# What "looks like a path" for the enumeration gate. Broad on purpose: a false
# hit costs one EXEMPT line with a reason; a miss is an unconfined path.
PATH_SHAPED = re.compile(
    r"path|file|dir|folder|root|dest|bundle|manifest|pdf|figure|png|svg"
    r"|^step|_step$|^pcb|^sch|^out|_out$|_in$|project|recipe|datasheet|artifact"
    r"|ibs|ibis|^source$|rules_from|zephyr|appimage|^lib|_lib|^models?$|url"
    r"|^name$|^label$|part_number|slug|stem|^pin_data$|npz|s\dp|^antenna$")


def rules_for(tool: str | None, name: str) -> tuple[Rule, ...]:
    """The rules that apply to argument ``name`` of ``tool`` (``None`` = rules
    that hold on every tool)."""
    return tuple(r for r in RULES.get(name, ())
                 if r.tools is None or (tool is not None and tool in r.tools))


def classify(tool: str, name: str) -> str | None:
    """``"confined"``, ``"exempt"`` or ``None`` (an unclassified argument)."""
    if rules_for(tool, name):
        return "confined"
    if name in EXEMPT or (tool, name) in TOOL_EXEMPT:
        return "exempt"
    return None


# --- enforcement -----------------------------------------------------------

def _looks_like_path(val: str) -> bool:
    return ("/" in val or "\\" in val or val.startswith(("~", "."))
            or Path(val).is_absolute() or bool(Path(val).suffix))


def _check_path(name: str, val: str, root: Path) -> str:
    return str(confine(val))


def _check_name_or_path(name: str, val: str, root: Path) -> str:
    if _looks_like_path(val) or (root / val).exists():
        return str(confine(val))
    if Path(val).exists():              # bare name of a file outside the root
        confine(Path(val).resolve())    # raises: escapes
    return val


def _check_fragment(name: str, val: str, root: Path) -> str:
    if Path(val).is_absolute() or ".." in Path(val).parts:
        msg = (f"{name} {val!r} must be a workspace-relative name without "
               f"'..' when {ENV_VAR} is set")
        raise ValueError(msg)
    return val


def _check_url(name: str, val: str, root: Path) -> str:
    scheme = urlsplit(val).scheme.lower()
    if scheme not in ("http", "https"):
        msg = (f"{name} {val!r}: only http(s) URLs are fetched when {ENV_VAR} "
               f"is set (a {scheme or 'scheme-less'} URL can read local files)")
        raise ValueError(msg)
    return val


def _check_binary(name: str, val: str, root: Path) -> str:
    msg = (f"{name} names an executable the tool would run; an explicit value "
           f"is refused when {ENV_VAR} is set — omit it to use auto-discovery")
    raise ValueError(msg)


_CHECKS: dict[str, Callable[[str, str, Path], str]] = {
    PATH: _check_path, NAME_OR_PATH: _check_name_or_path,
    FRAGMENT: _check_fragment, URL: _check_url, BINARY: _check_binary,
}


def _walk(val: Any, at: tuple, fn: Callable[[str], str]) -> Any:
    """Apply ``fn`` to the ``str`` leaves ``at`` selects; return the new value
    (containers are copied, never mutated — they may be the caller's)."""
    if not at:
        return fn(val) if isinstance(val, str) and val else val
    head, rest = at[0], at[1:]
    if head == "*":
        return _walk_each(val, rest, fn)
    if isinstance(val, dict) and head in val:
        return {**val, head: _walk(val[head], rest, fn)}
    return val


def _walk_each(val: Any, rest: tuple, fn: Callable[[str], str]) -> Any:
    if isinstance(val, (list, tuple)):
        return type(val)(_walk(v, rest, fn) for v in val)
    if isinstance(val, dict):
        return {k: _walk(v, rest, fn) for k, v in val.items()}
    return val


def each_text(val: Any, at: tuple, fn: Callable[[str], str]) -> Any:
    """``val`` with ``fn`` applied to every non-empty string a rule's ``at`` selects."""
    return _walk(val, at, fn)


def guard_kwargs(kwargs: dict, tool: str | None = None) -> None:
    """Confine every path-bearing argument of ``tool`` in place, if a workspace
    root is configured. No-op (no resolution, no I/O) when it is not."""
    root = workspace_root()
    if root is None:
        return
    for name in list(kwargs):
        for rule in rules_for(tool, name):
            kwargs[name] = _walk(
                kwargs[name], rule.at,
                lambda v, k=rule.kind, n=name: _CHECKS[k](n, v, root))


def _top_level(kind: str) -> frozenset:
    return frozenset(n for n, rs in RULES.items()
                     for r in rs if r.kind == kind and not r.at and r.tools is None)


# Back-compat views of the table (tests and server.py import these names).
PATH_ARG_NAMES = _top_level(PATH)
NAME_ARG_NAMES = _top_level(FRAGMENT)


def _self_check() -> None:
    for name, rs in RULES.items():
        for r in rs:
            assert r.kind in KINDS and r.kind in _CHECKS, (name, r)
    overlap = set(RULES) & set(EXEMPT)
    assert not overlap, f"both confined and exempt: {sorted(overlap)}"


_self_check()
