"""#365 Stage 1 — did the motif a spec's ``clusters`` block DECLARES draw its parts?

Report-only, a sibling of :mod:`.motif_audit`: it reads the Layer-2 engagement report
(``layer2["engaged"]``) the same way — an engagement holds the refs in ``owns_refs`` —
and changes nothing that is placed, wired or emitted. Stage 2 (#406, the declaration
steering the build) is :mod:`.declared_motif_steer`.

One entry per cluster that declares a ``motif``, with ``status``:

``matched``
    an engagement of the declared motif (on the declared ``anchor``, when one is given)
    owns every listed part but the supporting ones (below), and no other motif holds
    any of them;
``partial``
    it engaged and owns only some of the listed parts (``missing`` names the rest);
``foreign``
    another motif — or another engagement of the same motif, on a different anchor —
    holds a listed part (``foreign`` maps each such ref to its holders, written
    ``template:anchor``). Reported even when the declared motif also engaged;
``not_engaged``
    the declared motif engaged on none of the listed parts, and nothing else holds them;
``applied``
    #406: ``matched``, for a motif the declaration steers
    (``layer2_templates/declared.py``'s ``STEERABLE``; ``steered: true`` on the row).
    A steerable declaration that would end ``not_engaged`` or ``foreign`` refuses the
    build instead (``declared_motif_steer``), so on a successful build only ``applied``
    or ``partial`` occur for one;
``unknown_motif``
    the name is not a registered motif (``build_project`` refuses that before it draws;
    this is the backstop for a direct ``run_on_spec`` call).

The listed parts are the cluster's ``parts``. A listed part held by one of
:mod:`.motif_audit`'s neutral motifs (``decoupler``, ``bypass_rail``, ``user_pose`` —
the ones that may own a part of a stage without it being a mis-claim) is a supporting
part: it is reported under ``support`` and counts neither as ``missing`` nor as
``foreign``, so a cluster that lists an op-amp stage AND its bypass caps can be
``matched``. Whether a neutral motif took a part it should not have (the MFB node cap
snapped as a decoupler) is the audit's ``decoupler_on_signal_cap``, not this check's.
"""
from __future__ import annotations

from collections.abc import Iterable

from .layer2_templates.declared import STEERABLE
from .motif_audit import _NEUTRAL_MOTIFS

#: Motifs the glue stages report in ``layer2["engaged"]`` that are not Layer-2
#: ``Primitive``s (``glue_stages_place``).
GLUE_MOTIFS = frozenset({"stat_fanout", "lane_arbiter", "comb", "coupled_mirror",
                         "multi_channel_repeat"})
#: Registered, but not a recognizer a spec can expect: the author's own ``draw`` poses.
NOT_DECLARABLE = frozenset({"user_pose"})


def registered_motif_names() -> tuple[str, ...]:
    """Every motif name a cluster may declare, sorted: the registered Layer-2 primitives
    plus the glue-stage motifs, less :data:`NOT_DECLARABLE`."""
    from .layer2_templates import iter_primitives
    names = {p.name for p in iter_primitives()} | GLUE_MOTIFS
    return tuple(sorted(names - NOT_DECLARABLE))


def _holder(e: dict) -> str:
    return f"{e['template']}:{e.get('anchor_ref')}"


def _covers(e: dict) -> set[str]:
    return set(e.get("owns_refs") or ()) | ({e["anchor_ref"]} if e.get("anchor_ref") else set())


def _check_one(cluster, engaged: list[dict], registered: frozenset) -> dict:
    listed = list(cluster.parts)
    want = set(listed)
    motif, anchor = cluster.motif, cluster.anchor
    row = {"cluster": cluster.name, "motif": motif, "anchor": anchor, "parts": listed}
    if motif not in registered:
        return {**row, "status": "unknown_motif", "owned": [], "missing": sorted(want),
                "foreign": {}, "support": {}, "engagements": [],
                "detail": f"{motif!r} is not a registered motif"}
    mine = [e for e in engaged if e.get("template") == motif
            and (anchor is None or e.get("anchor_ref") == anchor) and _covers(e) & want]
    owned = set().union(*(_covers(e) & want for e in mine)) if mine else set()
    foreign: dict[str, list[str]] = {}
    support: dict[str, list[str]] = {}
    for e in engaged:
        if any(e is m for m in mine):
            continue
        into = support if e.get("template") in _NEUTRAL_MOTIFS else foreign
        for ref in sorted(set(e.get("owns_refs") or ()) & want):
            into.setdefault(ref, []).append(_holder(e))
    foreign = {r: sorted(set(h)) for r, h in sorted(foreign.items())}
    support = {r: sorted(set(h)) for r, h in sorted(support.items()) if r not in owned}
    missing = sorted(want - owned - set(support))
    if foreign:
        status = "foreign"
    elif not mine:
        status = "not_engaged"
    elif missing:
        status = "partial"
    else:
        status = "matched"
    where = f" on {anchor}" if anchor else ""
    steered = motif in STEERABLE
    detail = {
        "matched": f"{motif}{where} owns {sorted(owned)}" + (
            "; supporting: " + "; ".join(f"{r} held by {', '.join(h)}"
                                         for r, h in support.items()) if support else ""),
        "partial": f"{motif}{where} owns {sorted(owned)} but not {missing}",
        "not_engaged": f"{motif}{where} did not engage on any of {listed}",
        "foreign": (f"{motif}{where} " + (f"owns {sorted(owned)}; " if owned
                                            else "did not engage; ")
                    + "; ".join(f"{r} is held by {', '.join(h)}"
                                for r, h in foreign.items())),
    }[status]
    if steered and status == "matched":
        status = "applied"            # #406: the declaration steered Layer-2 to this
    return {**row, "status": status, "steered": steered, "owned": sorted(owned), "missing": missing,
            "foreign": foreign, "support": support,
            "engagements": [_holder(e) for e in mine],
            "detail": f"cluster {cluster.name!r}: {detail}"}


def check_declared_motifs(clusters: Iterable, engaged: Iterable[dict]) -> list[dict]:
    """One report row per declared motif (module docstring), in cluster order; ``[]``
    when no cluster declares one."""
    declaring = [c for c in clusters or () if getattr(c, "motif", None)]
    if not declaring:
        return []
    engaged = list(engaged or ())
    registered = frozenset(registered_motif_names())
    return [_check_one(c, engaged, registered) for c in declaring]


def declared_motif_warnings(rows: Iterable[dict]) -> list[str]:
    """One warning line per declaration that did not come out ``matched``."""
    return [f"declared motif {r['status']}: {r['detail']}"
            for r in rows or () if r.get("status") not in ("matched", "applied")]


def note_declared_motifs(layer2: dict, circuit, engaged) -> None:
    """Put the check on the Layer-2 report as ``layer2["declared_motifs"]`` — only when
    the spec declares a motif, so every other report keeps its shape. A failure is
    recorded, never raised: this is a diagnostic."""
    if not any(getattr(c, "motif", None) for c in getattr(circuit, "clusters", ()) or ()):
        return
    try:
        layer2["declared_motifs"] = check_declared_motifs(circuit.clusters, engaged)
    except Exception as exc:   # never crash the run on a diagnostic
        layer2["declared_motifs"] = [{"status": "error",
                                      "detail": f"{type(exc).__name__}: {exc}"}]
