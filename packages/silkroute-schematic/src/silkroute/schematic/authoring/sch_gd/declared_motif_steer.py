"""#406 (Stage 2 of #365) — a declared cluster motif is an instruction, not a hope.

A spec's ``clusters`` block may say ``"motif": "<name>"`` (``"anchor"`` optional) on a
cluster. Stage 1 (:mod:`.declared_motif_check`) only reported, after the build, whether
the recognizers agreed. This module makes the declaration bind, in three places:

1. **Before the build** — :func:`declared_preconditions` (a pure function: no placement,
   no file) runs the declared motif's OWN recognizer (its ``detect``) on the parsed
   circuit and asks whether it finds an instance on the cluster's parts.
   :func:`refuse_inapplicable` raises the first failure as
   :class:`~silkroute.core.sch_build_error.SchematicBuildError` with code
   ``motif_not_applicable``. ``check_spec`` (#366) can call the same function to report
   the finding without a build.
2. **Inside the Layer-2 pass** — ``layer2_templates/declared.py``: another recognizer may
   not place a declared cluster's parts.
3. **After lever selection** — :func:`honour_declared`: when the shipped build still
   leaves a steerable declaration ``not_engaged`` or ``foreign`` (a lever such as the
   comb planner, the coupled mirror or the connector-IC compaction took the parts — the
   path a netlist forecast cannot see), the build is redone without the levers that
   held them. If no such build applies the motif, the build is refused.

Only the motifs in :data:`~.layer2_templates.declared.STEERABLE` are steered. Declaring
any other registered motif is refused up front with ``precondition:
"declaration_supported"`` — a clear "not yet", never a silent no-op.

``detail["precondition"]`` names what failed, machine-readably:

``declaration_supported``
    the motif is registered but a declaration cannot steer it yet;
``part_kinds``
    the cluster lacks the part kinds the motif is built from (``need`` / ``have``);
``instance_on_parts``
    the part kinds are there, but the recognizer finds no instance on these parts — the
    nets do not connect them the way the motif needs (``instances_elsewhere`` lists
    where the recognizer does find one);
``anchor``
    the recognizer finds the motif on these parts, but not on the declared anchor
    (``anchors_found``);
``survives_levers``
    the motif applies before placement, but no lever combo the build tried leaves it
    owning its parts (``tried`` / ``holders``).

A spec with no declared motif never reaches any of this (every entry point returns
before parsing anything), so its emit is byte-identical.
"""
from __future__ import annotations

import contextlib
import dataclasses

from silkroute.core.sch_build_error import SchematicBuildError

from .layer2_templates.declared import STEERABLE, real_ref

#: Levers that take parts away from the Layer-2 recognizers, by the template name the
#: engagement report gives the parts they hold (``comb`` …). Dropped first when one of
#: them is named as a holder of a declared cluster's part.
HOLDER_LEVER = {
    "comb": "comb_planner",
    "coupled_mirror": "coupled_mirror",
    "lane_arbiter": "lane_arbiter",
    "multi_channel_repeat": "multi_channel_repeat",
    "quad_ic_carrier": "quad_ic_carrier",
    "stat_fanout": "stat_fanout",
}
#: Every lever that places parts outside the recognizers — including the ones that do
#: not report what they hold (``connector_ic_compact`` puts the caps it compacts on the
#: decoupler's exclusion list and records no engagement). Dropped second.
OWNING_LEVERS = frozenset(HOLDER_LEVER.values()) | {"connector_ic_compact", "current_mirror"}

#: The part kinds each steerable motif is built from — a NECESSARY condition only. The
#: recognizer decides applicability; this table only explains a refusal (``part_kinds``)
#: and can never make a declaration pass that the recognizer rejects.
KIND_NEEDS: dict[str, dict[str, int]] = {
    "decoupler": {"C": 1},
    "ferrite_bead_pi": {"L": 1, "C": 2},
    "lc_output_filter": {"L": 1, "C": 1},
    "opamp_integrator": {"opamp": 1, "R": 1, "C": 1},
    "opamp_inverting": {"opamp": 1, "R": 2},
    "opamp_mfb": {"opamp": 1, "R": 2, "C": 2},
    "opamp_noninverting": {"opamp": 1, "R": 2},
    "por_rc": {"R": 1, "C": 1},
    "rc_highpass": {"R": 1, "C": 1},
    "rc_lowpass": {"R": 1, "C": 1},
}

_HINT = {
    "declaration_supported": "drop 'motif' from the cluster (it stays a page group), or "
                             "declare one of the supported motifs",
    "part_kinds": "list the parts the motif is made of in the cluster, or drop 'motif'",
    "instance_on_parts": "check the nets between the cluster's parts, or declare the motif "
                         "the parts actually form",
    "anchor": "set 'anchor' to one of anchors_found, or drop it",
    "survives_levers": "drop 'motif', or give the cluster's parts their own sheet",
}


def declares_motif(spec) -> bool:
    """Cheap test on the raw spec dict: does any cluster declare a motif?"""
    raw = spec.get("clusters") if isinstance(spec, dict) else None
    return isinstance(raw, list) and any(isinstance(c, dict) and c.get("motif") for c in raw)


# --- the pure precondition test -------------------------------------------------------

def _prepare(spec: dict):
    """``(circuit, catalog, parts)`` as the pipeline's prepare stage makes them, without
    counting a pipeline run."""
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec

    from ..sch.multi_unit_instances import _expand_multi_unit_instances
    from . import pin_pose
    from ._util import _assign_extra_units, _catalog_for
    from .diagnostics import Diagnostics
    from .glue_options import _RunOptions
    from .glue_stages_frame import _maybe_synth_ic_symbols
    from .spec_canon import canonicalize_spec_order

    opts = _RunOptions()
    spec = canonicalize_spec_order(spec)
    spec = pin_pose.inject(spec, opts.pin_pose)
    spec = _maybe_synth_ic_symbols(spec, opts.synth_ic_symbols, Diagnostics())
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    circuit, _alias = _expand_multi_unit_instances(circuit, catalog)
    parts = {p.ref: p for p in circuit.parts}
    _assign_extra_units(parts, circuit, catalog)
    return circuit, catalog, parts


def _context(circuit, catalog, parts):
    from ..sch.geometry import pin_world_position
    from .layer2_templates import TemplateContext

    def pin_world(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, catalog)
        except Exception:
            return None

    return TemplateContext(circuit=circuit, catalog=catalog, part_at=dict(parts),
                           pin_world=pin_world,
                           symbol_of=lambda r: parts[r].symbol if r in parts else None)


def part_kind(part, catalog) -> str:
    """``R`` / ``C`` / ``L`` (inductor or bead) / ``opamp`` / ``other``."""
    from ._util import _lib_id
    from .layer2_templates.opamp_buffer import _gate_roles
    lib = _lib_id(part) or ""
    name = lib.split(":", 1)[-1]
    if lib.startswith("Device:R") and not lib.startswith("Device:Resonator"):
        return "R"
    if lib.startswith("Device:C") and not lib.startswith("Device:Crystal"):
        return "C"
    if (lib.startswith("Device:L") and not lib.startswith("Device:LED")) or "Ferrite" in name:
        return "L"
    if len(_gate_roles(catalog, lib, 1)) == 3:     # it catches a catalog miss itself
        return "opamp"
    return "other"


def _kinds(cluster, parts: dict, catalog) -> dict[str, int]:
    have: dict[str, int] = {}
    for ref in cluster.parts:
        part = parts.get(ref) or next((p for r, p in parts.items() if real_ref(r) == ref), None)
        if part is None:
            continue
        k = part_kind(part, catalog)
        have[k] = have.get(k, 0) + 1
    return dict(sorted(have.items()))


def _touches(m) -> set[str]:
    return {real_ref(r) for r in m.member_refs} | {real_ref(m.anchor.ref)}


def assess(cluster, matches, kinds: dict[str, int]) -> dict | None:
    """The first failed precondition of ``cluster``'s declared motif given its
    recognizer's ``matches`` on the sheet, as ``detail`` (module docstring), or ``None``
    when it holds."""
    motif = cluster.motif
    if motif not in STEERABLE:
        return {"precondition": "declaration_supported", "supported": sorted(STEERABLE)}
    want = set(cluster.parts)
    touching = [m for m in matches if _touches(m) & want]
    if not touching:
        need = KIND_NEEDS.get(motif, {})
        short = {k: n for k, n in need.items() if kinds.get(k, 0) < n}
        if short:
            return {"precondition": "part_kinds", "need": dict(need), "have": kinds,
                    "short": short}
        return {"precondition": "instance_on_parts", "have": kinds,
                "instances_elsewhere": sorted(
                    {f"{motif}:{real_ref(m.anchor.ref)}" for m in matches})}
    if cluster.anchor is not None and not any(
            real_ref(m.anchor.ref) == cluster.anchor for m in touching):
        return {"precondition": "anchor", "anchor": cluster.anchor,
                "anchors_found": sorted({real_ref(m.anchor.ref) for m in touching})}
    return None


def finding(cluster, failed: dict, *, sheet=None) -> dict:
    """One ``motif_not_applicable`` finding: the error's ``as_dict()`` shape."""
    return _error(cluster, failed, sheet=sheet).as_dict()


def _error(cluster, failed: dict, *, sheet=None) -> SchematicBuildError:
    pre = failed["precondition"]
    why = {
        "declaration_supported": f"a declaration cannot steer {cluster.motif!r} yet",
        "part_kinds": f"the parts lack {failed.get('short')} (have {failed.get('have')})",
        "instance_on_parts": "its recognizer finds no instance on these parts",
        "anchor": (f"its recognizer finds it anchored on {failed.get('anchors_found')}, "
                   f"not on {cluster.anchor!r}"),
        "survives_levers": "no lever combo leaves it owning its parts",
    }[pre]
    msg = (f"cluster {cluster.name!r} declares motif {cluster.motif!r} on "
           f"{list(cluster.parts)}, but {why} (precondition {pre!r})")
    return SchematicBuildError(
        "motif_not_applicable", msg, sheet=sheet, parts=cluster.parts,
        detail={"cluster": cluster.name, "motif": cluster.motif, "anchor": cluster.anchor,
                **failed},
        hint=_HINT[pre])


def declared_preconditions(spec: dict) -> list[dict]:
    """Every declared motif of ``spec`` whose precondition fails, as findings (the
    ``SchematicBuildError.as_dict()`` shape); ``[]`` when all hold. Pure: parses the
    spec and runs each declared motif's own recognizer on it, at the spec's positions —
    no placement, no build, no file. Each sheet of a multi-sheet spec should be passed
    on its own slice, as the build runs Layer-2 per sheet."""
    if not declares_motif(spec):
        return []
    circuit, catalog, parts = _prepare(spec)
    declared = [c for c in circuit.clusters if c.motif]
    if not declared:
        return []
    from .layer2_templates import iter_primitives
    prims = {p.name: p for p in iter_primitives()}
    ctx = _context(circuit, catalog, parts)
    out: list[dict] = []
    cache: dict[str, list] = {}
    for c in declared:
        matches: list = []
        if c.motif in STEERABLE and c.motif in prims:
            if c.motif not in cache:
                cache[c.motif] = list(prims[c.motif].detect(ctx) or ())
            matches = cache[c.motif]
        failed = assess(c, matches, _kinds(c, parts, catalog))
        if failed is not None:
            out.append(finding(c, failed))
    return out


def refuse_inapplicable(spec: dict) -> None:
    """Raise the first :func:`declared_preconditions` finding."""
    for f in declared_preconditions(spec):
        raise SchematicBuildError(
            f["code"], f["message"], sheet=f["sheet"], parts=f["parts"], nets=f["nets"],
            detail=f["detail"], hint=f["hint"])


# --- after lever selection ------------------------------------------------------------

def _unmet(res) -> list[dict]:
    rows = (getattr(res, "layer2", None) or {}).get("declared_motifs") or ()
    return [r for r in rows
            if r.get("motif") in STEERABLE and r.get("status") in ("not_engaged", "foreign")]


def _fallbacks(combo: dict, unmet: list[dict]) -> list[dict]:
    """Combos to try, in order: ``combo`` without the levers named as holders, then
    without every part-owning lever, then the default build."""
    named = {HOLDER_LEVER[h.split(":", 1)[0]]
             for r in unmet for hs in (r.get("foreign") or {}).values() for h in hs
             if h.split(":", 1)[0] in HOLDER_LEVER}
    out: list[dict] = []
    for drop in (named, OWNING_LEVERS):
        cand = {k: v for k, v in combo.items() if k not in drop}
        if cand != combo and cand not in out:
            out.append(cand)
    if {} not in out and combo:
        out.append({})
    return out


def honour_declared(spec: dict, res, rebuild, *, combo: dict | None, explicit: bool):
    """``res`` when every steerable declaration owns its parts; else the first rebuild
    (``rebuild(combo) -> RunResult``) over :func:`_fallbacks` that does, with
    ``lever_selection["declared_motif_override"]`` saying what was dropped. An
    ``explicit`` lever combo (the caller passed levers) is not second-guessed. Raises
    ``motif_not_applicable`` / ``survives_levers`` when nothing works."""
    unmet = _unmet(res)
    if not unmet:
        return res
    base = dict(combo or {})
    tried = [base]
    for cand in ([] if explicit else _fallbacks(base, unmet)):
        tried.append(cand)
        again = rebuild(cand)
        if not _unmet(again):
            sel = dict(getattr(res, "lever_selection", None) or {})
            again.lever_selection = {**sel, "combo": dict(cand), "declared_motif_override": {
                "from": base, "to": dict(cand),
                "dropped": sorted(set(base) - set(cand)),
                "clusters": [r["cluster"] for r in unmet]}}
            return again
        unmet = _unmet(again) or unmet
    r = unmet[0]
    cluster = _RowCluster(r["cluster"], tuple(r.get("parts") or ()), r.get("motif"),
                          r.get("anchor"))
    raise _error(cluster, {"precondition": "survives_levers", "status": r.get("status"),
                           "holders": r.get("foreign") or {},
                           "tried": tried, "explicit_levers": explicit})


def steer_result(spec: dict, res, kwargs: dict, *, combo: dict | None, explicit: bool):
    """:func:`honour_declared` for ``run_on_spec``: a rebuild is the build
    ``_auto_select_levers`` ships for a combo — one pass, then ``ship_build`` — with the
    caller's context kwargs. ``res`` itself when the spec declares no motif."""
    if not declares_motif(spec):
        return res
    from .glue import CONTEXT_KWARGS, _run_once
    from .selection import ship_build
    ctx = {k: v for k, v in kwargs.items()
           if k in CONTEXT_KWARGS and k != "lever_budget_seconds" and v}
    if "hex_label_nets" in ctx:
        ctx["hex_label_nets"] = frozenset(ctx["hex_label_nets"])

    def rebuild(cand: dict):
        return ship_build(spec, _run_once(spec, **cand, **ctx), **cand, **ctx)

    return honour_declared(spec, res, rebuild, combo=combo, explicit=explicit)


@dataclasses.dataclass(frozen=True)
class _RowCluster:
    name: str
    parts: tuple
    motif: str | None
    anchor: str | None


@contextlib.contextmanager
def on_sheet(sheet: str | None):
    """Name ``sheet`` on a :class:`SchematicBuildError` raised inside, when it names none
    (the engine runs one sheet at a time and does not know which one it is)."""
    try:
        yield
    except SchematicBuildError as exc:
        if exc.sheet is None:
            exc.sheet = sheet
        raise
