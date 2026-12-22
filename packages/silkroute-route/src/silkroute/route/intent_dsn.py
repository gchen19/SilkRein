"""Routing intent → Freerouting's Specctra DSN (#142).

:func:`compile_intent_dsn` rewrites a KiCad-exported DSN so Freerouting routes
under the intent, with the mechanisms the tree already round-trip-verified
against the Freerouting jar (:mod:`.autorouter.dsn_si`,
:mod:`.autorouter.plane_layers`):

* **net class** → one Specctra ``(class intent_<name> nets…)`` carrying its own
  ``(rule (width …) (clearance …))`` (the SR-544 single-class discipline: each
  net is stripped from every other class first, or Freerouting keeps the
  default). A class via becomes a through ``(padstack "Via[0-N]_<d>:<h>_um" …)``
  in the library, joins the structure's ``(via …)`` menu, and is the class's
  ``(circuit (use_via …))``; the KiCad-style name is what the SES importer reads
  the drill from. ``restrict_layers`` becomes ``(circuit (use_layer …))``.
  A value the class leaves unset keeps the widest the nets had before.
* **diff pair** with ``width_mm`` → a class of its two nets at that width.
* **hard keep-out for every net** → ``(keepout "intent_<name>" (polygon …))`` on
  its layer (or every copper layer).
* **protected net** → its exported wiring re-typed ``(type fix)``, so
  Freerouting routes around it and never rips it.

What the DSN cannot say goes in ``intent_ignored`` (see :data:`IGNORED_REASONS`).

The tool applies the compiled intent at Freerouting's DSN export
(:func:`apply_active_intent_dsn`, called by the orchestrator right after the
export) while :func:`intent_dsn_active` is in force, so every Freerouting arm
of an ``engine`` sees it — ``best``'s, a hybrid's finish, ``krt_then_fr``'s.
"""
from __future__ import annotations

import contextlib
import contextvars
import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path

from .autorouter.dsn_si import (
    _UNIT_TO_UM,
    _detect_unit,
    _find_scope_close,
    _fmt,
    _inject_into_scope,
    _keepout_blocks,
    _layer_token,
    _mm_to_unit,
    _quote_if_needed,
    _strip_nets_from_classes,
    _trace_defaults,
)
from .autorouter.plane_layers import _DSN_NAME, _blocks, _dsn_layers
from .intent import RoutingIntent, ignored

TARGET = "freerouting_dsn"
CLASS_PREFIX = "intent_"

IGNORED_REASONS = {
    "priority": ("Freerouting orders connections itself; a DSN class has no "
                 "routing priority"),
    "preferred_layers": ("Freerouting has only a hard per-class layer restriction "
                         "(use_layer); set restrict_layers=true to apply it"),
    "gap_mm": ("Freerouting has no coupled diff-pair routing, so a pair gap "
               "cannot be held; use route_diff_pairs"),
    "length_match": ("Freerouting does not route to a length target; use "
                     "route_length_matched"),
    "corridor": ("a Specctra DSN has no attraction or per-net region; corridors "
                 "need a soft-cost router (KRT)"),
    "keepout_soft": "Freerouting has no soft (cost) region; only hard keep-outs",
    "keepout_nets": ("a DSN keep-out is net-blind (Freerouting inserts it with no "
                     "net, SR-547), so a keep-out for some nets only cannot be "
                     "expressed"),
    "net_order": "Freerouting chooses its own connection order",
    "objective": ("not emitted: Freerouting merges a DSN (autoroute_settings …) "
                  "into the job through RouterSettings.applyNewValuesFrom, which "
                  "may reset the load-bearing CLI settings (max_threads, neckdown); "
                  "unverified without a live route"),
}


def _unit_to_mm(v: float, unit: str) -> float:
    return v * _UNIT_TO_UM[unit] / 1000.0


def _unquote(tok: str) -> str:
    return tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] == '"' else tok


def _class_token(name: str) -> str:
    return _quote_if_needed(CLASS_PREFIX + re.sub(r"[^A-Za-z0-9_.+\-]+", "_", name))


def _scope(text: str, keyword: str) -> tuple[int, int] | None:
    m = re.search(r"\(" + re.escape(keyword) + r"\b", text)
    if not m:
        return None
    return m.start(), _find_scope_close(text, m.start())


def dsn_net_names(text: str) -> list[str]:
    """Net names of the DSN's ``(network …)`` scope, in file order."""
    span = _scope(text, "network")
    if span is None:
        return []
    body = text[span[0]:span[1]]
    return [_unquote(t) for t in re.findall(r"\(net\s+" + _DSN_NAME, body)]


def _class_rules(text: str, unit: str) -> dict[str, dict]:
    """``{net: {width_mm, clearance_mm, use_via}}`` off the DSN's classes."""
    out: dict[str, dict] = {}
    for block in _blocks(text, "class"):
        head = re.match(r"\(class\s+" + _DSN_NAME + r"((?:\s+" + _DSN_NAME + r")*)", block)
        if head is None:
            continue
        w = re.search(r"\(width\s+([\d.]+)\)", block)
        c = re.search(r"\(clearance\s+([\d.]+)\)", block)
        v = re.search(r"\(use_via\s+" + _DSN_NAME, block)
        rule = {"width_mm": _unit_to_mm(float(w.group(1)), unit) if w else None,
                "clearance_mm": _unit_to_mm(float(c.group(1)), unit) if c else None,
                "use_via": _unquote(v.group(1)) if v else None}
        for net in re.findall(_DSN_NAME, head.group(2)):
            out[_unquote(net)] = rule
    return out


def _match(names: list[str], nets: tuple[str, ...], patterns: tuple[str, ...]) -> list[str]:
    want = set(nets)
    return [n for n in names
            if n in want or any(fnmatch.fnmatchcase(n, p) for p in patterns)]


def _via_name(dia_mm: float, drill_mm: float, n_layers: int) -> str:
    return f"Via[0-{n_layers - 1}]_{round(dia_mm * 1000)}:{round(drill_mm * 1000)}_um"


def _add_via_padstack(text: str, name: str, dia_mm: float, unit: str,
                      layers: list[str]) -> str:
    """Declare a through-via padstack ``name`` in the library and put it on the
    structure's via menu (no-op when the library already has it). ``layers``
    are DSN tokens."""
    q = _quote_if_needed(name)
    if re.search(r"\(padstack\s+" + re.escape(q) + r"[\s)]", text):
        return text
    shapes = "\n".join(f"  (shape (circle {lay} {_fmt(_mm_to_unit(dia_mm, unit))}))"
                       for lay in layers)
    text = _inject_into_scope(text, "library", [f"(padstack {q}\n{shapes}\n  (attach off)\n)"])
    span = _scope(text, "structure")
    if span is None:
        return text
    body = text[span[0]:span[1]]
    m = re.search(r"\(via((?:\s+" + _DSN_NAME + r")+)\s*\)", body)
    if m is None:
        return _inject_into_scope(text, "structure", [f"(via {q})"])
    at = span[0] + m.end(1)
    return text[:at] + " " + q + text[at:]


def _fix_wiring(text: str, nets: set[str]) -> tuple[str, list[str]]:
    """Re-type every exported wire / via of ``nets`` ``(type fix)``; returns the
    nets that had copper."""
    span = _scope(text, "wiring")
    if span is None or not nets:
        return text, []
    head, body, tail = text[:span[0]], text[span[0]:span[1] + 1], text[span[1] + 1:]
    seen: set[str] = set()

    def fix(block: str) -> str:
        m = re.search(r"\(net\s+" + _DSN_NAME + r"\s*\)", block)
        if m is None or _unquote(m.group(1)) not in nets:
            return block
        seen.add(_unquote(m.group(1)))
        if re.search(r"\(type\s+\w+\s*\)", block):
            return re.sub(r"\(type\s+\w+\s*\)", "(type fix)", block)
        return block[:-1].rstrip() + " (type fix))"

    for kind in ("wire", "via"):
        for block in _blocks(body, kind):
            body = body.replace(block, fix(block), 1)
    return head + body + tail, sorted(seen)


@dataclass
class DsnIntent:
    """The compiled DSN: ``text`` and what landed (``applied``)."""

    text: str
    applied: dict = field(default_factory=dict)


def _ignore_class_fields(intent: RoutingIntent, out: list[dict]) -> None:
    for i, c in enumerate(intent.net_classes):
        if c.priority:
            out.append(ignored(f"net_classes[{i}].priority", TARGET, IGNORED_REASONS["priority"]))
        if c.preferred_layers and not c.restrict_layers:
            out.append(ignored(f"net_classes[{i}].preferred_layers", TARGET,
                               IGNORED_REASONS["preferred_layers"]))
    for i, dp in enumerate(intent.diff_pairs):
        if dp.gap_mm is not None:
            out.append(ignored(f"diff_pairs[{i}].gap_mm", TARGET, IGNORED_REASONS["gap_mm"]))
        if dp.width_mm is None:
            out.append(ignored(f"diff_pairs[{i}]", TARGET,
                               "no width_mm, and the pairing itself cannot be expressed "
                               "in a DSN (no coupled routing)"))
    for i, _ in enumerate(intent.length_match):
        out.append(ignored(f"length_match[{i}]", TARGET, IGNORED_REASONS["length_match"]))
    for i, _ in enumerate(intent.corridors):
        out.append(ignored(f"corridors[{i}]", TARGET, IGNORED_REASONS["corridor"]))
    if intent.net_order:
        out.append(ignored("net_order", TARGET, IGNORED_REASONS["net_order"]))
    if intent.objective is not None:
        out.append(ignored("objective", TARGET, IGNORED_REASONS["objective"]))


def dsn_ignored_static(intent: RoutingIntent) -> list[dict]:
    """What the DSN cannot express whatever the board: the board-free part of
    :func:`compile_intent_dsn`'s ``intent_ignored``."""
    out: list[dict] = []
    _ignore_class_fields(intent, out)
    for i, k in enumerate(intent.keepouts):
        if not k.hard:
            out.append(ignored(f"keepouts[{i}]", TARGET, IGNORED_REASONS["keepout_soft"]))
        elif k.nets:
            out.append(ignored(f"keepouts[{i}]", TARGET, IGNORED_REASONS["keepout_nets"]))
    return out


def _claim(members: dict[str, list[str]], tok: str, nets: list[str]) -> None:
    """Give ``nets`` to class ``tok``: a Specctra net is in exactly one class."""
    for other in members.values():
        other[:] = [n for n in other if n not in nets]
    members[tok] = nets


def _render_class(tok: str, nets: list[str], spec: dict, unit: str,
                  layer_names: dict[str, str] | None = None) -> str:
    circuit = []
    if spec["use_via"]:
        circuit.append(f"(use_via {_quote_if_needed(spec['use_via'])})")
    if spec["use_layer"]:
        circuit.append("(use_layer " + " ".join(
            _layer_token(lay, layer_names) for lay in spec["use_layer"]) + ")")
    circ = ("\n  (circuit " + " ".join(circuit) + ")") if circuit else ""
    return (f"(class {tok} " + " ".join(_quote_if_needed(n) for n in nets) + circ
            + f"\n  (rule (width {_fmt(_mm_to_unit(spec['width_mm'], unit))})"
            f" (clearance {_fmt(_mm_to_unit(spec['clearance_mm'], unit))}))\n)")


def _class_blocks(intent: RoutingIntent, text: str, unit: str, names: list[str],
                  layers: list[str], out: list[dict],
                  layer_names: dict[str, str] | None = None) -> tuple[str, dict, dict]:
    """The class + diff-pair class scopes; returns (text with via padstacks,
    {class token: block}, applied)."""
    before = _class_rules(text, unit)
    def_w, def_c = (_unit_to_mm(v, unit) for v in _trace_defaults(text))
    members: dict[str, list[str]] = {}
    specs: dict[str, dict] = {}
    applied: dict = {"classes": {}}

    def widest(nets: list[str], key: str, fallback: float) -> float:
        vals = [before[n][key] for n in nets if before.get(n, {}).get(key)]
        return max(vals) if vals else fallback

    for i, c in enumerate(intent.net_classes):
        for j, net in enumerate(c.nets):
            if net not in names:
                out.append(ignored(f"net_classes[{i}].nets[{j}]", TARGET,
                                   f"no net {net!r} in the exported DSN"))
        nets = _match(names, c.nets, c.patterns)
        if not nets:
            out.append(ignored(f"net_classes[{i}]", TARGET, "matches no net on the board"))
            continue
        use_layer = [lay for lay in c.preferred_layers if lay in layers] \
            if c.restrict_layers else []
        if c.restrict_layers and "*" in c.preferred_layers:
            use_layer = []
        via = None
        if c.via_diameter_mm and c.via_drill_mm:
            via = _via_name(c.via_diameter_mm, c.via_drill_mm, len(layers))
            text = _add_via_padstack(text, via, c.via_diameter_mm, unit,
                                     [_layer_token(lay, layer_names) for lay in layers])
        tok = _class_token(c.name)
        specs[tok] = {
            "width_mm": c.track_width_mm or widest(nets, "width_mm", def_w),
            "clearance_mm": c.clearance_mm or widest(nets, "clearance_mm", def_c),
            "use_via": via or next((before[n]["use_via"] for n in nets
                                    if before.get(n, {}).get("use_via")), None),
            "use_layer": use_layer}
        _claim(members, tok, nets)
    for i, dp in enumerate(intent.diff_pairs):
        if dp.width_mm is None:
            continue
        nets = [n for n in (dp.p, dp.n) if n in names]
        if len(nets) < 2:
            out.append(ignored(f"diff_pairs[{i}]", TARGET,
                               f"net(s) {sorted({dp.p, dp.n} - set(nets))} not in the DSN"))
            continue
        tok = _class_token("dp_" + (dp.name or f"{dp.p}_{dp.n}"))
        home = next((t for t, m in members.items() if dp.p in m), None)
        base = specs.get(home, {}) if home else {}
        specs[tok] = {"width_mm": dp.width_mm,
                      "clearance_mm": base.get("clearance_mm")
                      or widest(nets, "clearance_mm", def_c),
                      "use_via": base.get("use_via") or before.get(dp.p, {}).get("use_via"),
                      "use_layer": base.get("use_layer") or []}
        _claim(members, tok, nets)
    blocks: dict[str, str] = {}
    for tok, nets in members.items():
        if not nets:
            continue
        blocks[tok] = _render_class(tok, nets, specs[tok], unit, layer_names)
        applied["classes"][_unquote(tok)] = {"nets": list(nets), **specs[tok]}
    return text, blocks, applied


def _canonical_layers(dsn_text: str, layer_names: dict[str, str] | None) -> list[str]:
    """The DSN's copper layers in stack order, under KiCad's canonical names."""
    canonical = {user: name for name, user in (layer_names or {}).items()}
    return [canonical.get(n, n) for n in map(_unquote, _dsn_layers(dsn_text))]


def compile_intent_dsn(intent: RoutingIntent, dsn_text: str,
                       layer_names: dict[str, str] | None = None,
                       ) -> tuple[DsnIntent, list[dict]]:
    """Compile ``intent`` into ``dsn_text`` (a KiCad DSN export).

    An intent names layers canonically (``In1.Cu``) and so does ``applied``; the
    DSN has the user name of a renamed one, which ``layer_names`` gives
    (:func:`.autorouter.plane_layers.board_layer_names`, #616).

    Returns ``(DsnIntent(text, applied), intent_ignored)``. An empty intent
    returns the text unchanged."""
    out: list[dict] = []
    if intent.is_empty():
        return DsnIntent(dsn_text, {}), out
    unit = _detect_unit(dsn_text)
    layers = _canonical_layers(dsn_text, layer_names)
    names = dsn_net_names(dsn_text)
    out += dsn_ignored_static(intent)
    for i, c in enumerate(intent.net_classes):
        for lay in c.preferred_layers:
            if c.restrict_layers and lay != "*" and lay not in layers:
                out.append(ignored(f"net_classes[{i}].preferred_layers", TARGET,
                                   f"layer {lay} is not a copper layer of this board"))
    text, blocks, applied = _class_blocks(intent, dsn_text, unit, names, layers, out,
                                          layer_names)
    if blocks:
        nets = {n for c in applied["classes"].values() for n in c["nets"]}
        text = _strip_nets_from_classes(text, {_quote_if_needed(n) for n in nets} | nets)
        text = _inject_into_scope(text, "network", list(blocks.values()))
    areas: list[tuple[list[str], dict]] = []
    for i, k in enumerate(intent.keepouts):
        if not k.hard or k.nets:
            continue                       # dsn_ignored_static named it
        if k.layer != "*" and k.layer not in layers:
            out.append(ignored(f"keepouts[{i}]", TARGET,
                               f"layer {k.layer} is not a copper layer of this board"))
        else:
            areas.append(([_layer_token(lay, layer_names) for lay in
                           (layers if k.layer == "*" else [k.layer])],
                          {"name": CLASS_PREFIX + k.name, "polygon": list(k.polygon_mm)}))
    for lays, area in areas:
        text = _inject_into_scope(text, "structure", _keepout_blocks([area], unit, lays))
    applied["keepouts"] = [a["name"] for _, a in areas]
    if intent.protected_nets:
        text, fixed = _fix_wiring(text, set(intent.protected_nets))
        applied["protected_fixed"] = fixed
        applied["protected_unrouted"] = sorted(set(intent.protected_nets) - set(fixed))
    return DsnIntent(text, applied), out


def read_intent_dsn(dsn_text: str, layer_names: dict[str, str] | None = None) -> dict:
    """Read back what :func:`compile_intent_dsn` wrote (in mm): ``classes``
    ``{name: {nets, width_mm, clearance_mm, use_via, use_layer}}``, ``vias``
    (the structure's via menu), ``padstacks`` ``{name: diameter_mm}``,
    ``keepouts`` ``{name: {layer: polygon_mm}}``, ``fixed_nets``. Layers are
    canonical, given the board's ``layer_names``."""
    unit = _detect_unit(dsn_text)
    canonical = {user: name for name, user in (layer_names or {}).items()}

    def _layer(token: str) -> str:
        return canonical.get(_unquote(token), _unquote(token))

    classes: dict[str, dict] = {}
    for block in _blocks(dsn_text, "class"):
        head = re.match(r"\(class\s+" + _DSN_NAME + r"((?:\s+" + _DSN_NAME + r")*)", block)
        if head is None or not _unquote(head.group(1)).startswith(CLASS_PREFIX):
            continue
        w = re.search(r"\(width\s+([\d.]+)\)", block)
        c = re.search(r"\(clearance\s+([\d.]+)\)", block)
        v = re.search(r"\(use_via\s+" + _DSN_NAME, block)
        lay = re.search(r"\(use_layer((?:\s+" + _DSN_NAME + r")*)\)", block)
        classes[_unquote(head.group(1))] = {
            "nets": [_unquote(n) for n in re.findall(_DSN_NAME, head.group(2))],
            "width_mm": _unit_to_mm(float(w.group(1)), unit) if w else None,
            "clearance_mm": _unit_to_mm(float(c.group(1)), unit) if c else None,
            "use_via": _unquote(v.group(1)) if v else None,
            "use_layer": [_layer(t) for t in re.findall(_DSN_NAME, lay.group(1))]
            if lay else []}
    span = _scope(dsn_text, "structure")
    vias: list[str] = []
    if span:
        m = re.search(r"\(via((?:\s+" + _DSN_NAME + r")+)\s*\)", dsn_text[span[0]:span[1]])
        vias = [_unquote(t) for t in re.findall(_DSN_NAME, m.group(1))] if m else []
    padstacks: dict[str, float] = {}
    for block in _blocks(dsn_text, "padstack"):
        nm = re.match(r"\(padstack\s+" + _DSN_NAME, block)
        d = re.search(r"\(circle\s+" + _DSN_NAME + r"\s+([\d.]+)", block)
        if nm and d:
            padstacks[_unquote(nm.group(1))] = _unit_to_mm(float(d.group(2)), unit)
    keepouts: dict[str, dict] = {}
    for m in re.finditer(r'\(keepout\s+"(' + CLASS_PREFIX + r'[^"]*)"\s*\(polygon\s+'
                         + _DSN_NAME + r"\s+"
                         r"[-\d.]+\s+([-\d.\s]+?)\)\s*\)", dsn_text):
        nums = [float(t) for t in m.group(3).split()]
        pts = [(round(_unit_to_mm(x, unit), 6), round(-_unit_to_mm(y, unit), 6))
               for x, y in zip(nums[::2], nums[1::2], strict=False)]
        keepouts.setdefault(m.group(1)[len(CLASS_PREFIX):], {})[_layer(m.group(2))] = pts
    fixed: set[str] = set()
    wspan = _scope(dsn_text, "wiring")
    if wspan:
        body = dsn_text[wspan[0]:wspan[1] + 1]
        for kind in ("wire", "via"):
            for block in _blocks(body, kind):
                n = re.search(r"\(net\s+" + _DSN_NAME + r"\s*\)", block)
                if n and "(type fix)" in block:
                    fixed.add(_unquote(n.group(1)))
    return {"classes": classes, "vias": vias, "padstacks": padstacks,
            "keepouts": keepouts, "fixed_nets": sorted(fixed)}


# --- the export-time hook ------------------------------------------------------

_ACTIVE: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "silkroute_route_intent_dsn", default=None)


@contextlib.contextmanager
def intent_dsn_active(intent: RoutingIntent):
    """While in force, every Freerouting DSN export in this context is compiled
    under ``intent`` (:func:`apply_active_intent_dsn`). Yields the log: one
    ``{dsn, applied, ignored}`` per export."""
    log: list[dict] = []
    token = _ACTIVE.set({"intent": intent, "log": log})
    try:
        yield log
    finally:
        _ACTIVE.reset(token)


def apply_active_intent_dsn(dsn_path: Path | str,
                            layer_names: dict[str, str] | None = None) -> dict | None:
    """Compile the active intent into the exported DSN at ``dsn_path`` in place;
    ``layer_names`` as for :func:`compile_intent_dsn`.
    ``None`` (and the file untouched) when no intent is active."""
    state = _ACTIVE.get()
    if state is None:
        return None
    p = Path(dsn_path)
    try:
        compiled, ign = compile_intent_dsn(state["intent"], p.read_text(), layer_names)
    except (OSError, ValueError) as exc:
        # The file is left as exported; the miss is on the result, not a crash.
        entry = {"dsn": str(p), "applied": {}, "read_back": {},
                 "ignored": [ignored("*", TARGET, f"DSN compile failed: {exc}")]}
        state["log"].append(entry)
        return entry
    p.write_text(compiled.text)
    entry = {"dsn": str(p), "applied": compiled.applied, "ignored": ign,
             "read_back": read_intent_dsn(p.read_text(), layer_names)["classes"]}
    state["log"].append(entry)
    return entry
