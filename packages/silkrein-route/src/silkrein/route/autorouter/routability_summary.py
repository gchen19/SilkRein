"""Parsing KRT's route.py output: the JSON summary, per-net blocks, failure classification,
reconciliation. Plus the bytes-or-str decoder every subprocess reader shares.

Split out of :mod:`routability` (SR-1686); re-exported there.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

from .routability_locate import (
    _BLOCKER_TOKEN_RE,  # noqa: F401 — re-exported through :mod:`routability`
    BoardGeometry,
    locate_failure,
    parse_blocker_tokens,
)
from .routability_regrade import (
    CLOSING_PREFIXES,
    PUT_BACK_PREFIX,
    apply_closing_records,
    closing_record,
    mark_put_back,
)

# --- output parsing ---------------------------------------------------------


def _prune_int(blob: str, pattern: str) -> int | None:
    """First integer captured by ``pattern`` in ``blob``, else None.

    None (not 0) when the line is absent: ``prune_orphan_stubs.py`` prints no
    JSON summary, and a missing count must not read as a measured zero.
    """
    m = re.search(pattern, blob)
    return int(m.group(1)) if m else None

# "[4/11 (1 failed)] Routing BAT (id=7)" — one per attempted net. KRT 0.25 also
# counts the nets waiting to be routed again: "[4/11 (1 failed) (2 ripped)] …"
# (#908). A header this misses puts its net's text in the block before it.
_NET_HEADER_RE = re.compile(
    r"^\[\d+/\d+(?:\s*\(\d+\s*failed\))?(?:\s*\(\d+\s*ripped\))?\]"
    r"\s*Routing\s+(\S+)", re.MULTILINE)
# "Blocking obstacles: SYS(1), VBUS(1)" — net tokens with a (count) suffix. KRT
# >= 0.22 says which KIND of copper instead: "XIN(1 pad), GPIO17(2 track)". The
# tokens are parsed by :func:`.routability_locate.parse_blocker_tokens`; the
# digits-only pattern this module used to carry matched none of the new form,
# which is half of how every failure came back ``blockers: []`` (SR-2041).
_BLOCKING_RE = re.compile(r"Blocking obstacles:\s*(.+)")
_HINT_RE = re.compile(r"^\s*Hint:\s*(.+)", re.M)
# Where a pass's per-net blocks stop and run-level sections begin.
_SECTION_END_RE = re.compile(
    r"^(?:Sync pcb_data|={20,}|Terminal geometry escalation|Final reconciliation:"
    r"|Per-net fine-parameter rescue|JSON_SUMMARY)", re.MULTILINE)


#: #980: a net KRT 0.25.1's plan of the nets together had no way for, joined before the
#: main pass on the rungs of the per-net rescue. Its ``rescue`` block does not name it.
#: KRT asks such a net at the run's own grid and sizes first: a line at the run's grid
#: (off the ``CMD:`` line) is a route like any other.
_PLAN_FIRST_RE = re.compile(r"^  Routed first at grid ([\d.]+): (.+) \(\d+ segs, \d+ vias, track",
                            re.MULTILINE)
_RUN_GRID_RE = re.compile(r"^CMD: .* --grid-step[ =]([\d.]+)", re.MULTILINE)


def _plan_routed_first(stdout: str) -> list[str]:
    """The nets the plan joined first at a finer grid than the run's."""
    m = _RUN_GRID_RE.search(stdout)
    grid = float(m.group(1)) if m else float("inf")
    return sorted({n for g, n in _PLAN_FIRST_RE.findall(stdout) if float(g) < grid - 1e-9})


def _parse_json_summary(stdout: str,
                        prefix: str = "JSON_SUMMARY:") -> Optional[dict]:
    """Extract the single ``<prefix> {...}`` line KRT emits at the end.

    Most KRT entry points print ``JSON_SUMMARY:``; ``stitch_planes.py`` prints
    ``STITCH_SUMMARY:`` — same shape, different prefix."""
    for line in reversed(stdout.splitlines()):
        if line.startswith(prefix):
            try:
                return json.loads(line[len(prefix):].strip())
            except json.JSONDecodeError:
                return None
    return None


# KRT's own anchors around the end-of-run reconciliation pass (route.py SR-348):
# the line it prints BEFORE re-invoking itself on the still-incomplete nets,
# and the note it prints AFTER that sub-run's ``JSON_SUMMARY``. Either one
# marks the summary between them as a SUBSET of the run, not the run.
_RECONCILE_MARKER_RE = re.compile(r"^\s*Final reconciliation:")
_RECONCILE_NOTE_RE = re.compile(
    r"JSON_SUMMARY above covers only the\s+reconciliation subset")
# "  VBUS: Already fully connected" — a net KRT skipped instead of routing.
_ALREADY_CONNECTED_RE = re.compile(r"^\s+(\S+): Already fully connected\s*$")
# route.py's banner as it enters its in-run plane finalize (#562). Every route
# summary printed between it and the reconciliation marker comes from a
# batch_route call NESTED inside the finalize (repair_planes.py reconnecting the
# nets it ripped), never from a fresh run — the anchor that tells the two apart
# (SR-2572). "Plane finalize (#562): all zone nets complete" opens no repair.
_FINALIZE_BANNER_RE = re.compile(r"^\s*Plane finalize \(#562\): repairing")
# The routing net lists. A summary carrying none of them is not a route.py
# summary at all (route_planes.py / route_disconnected_planes.py print their
# own, differently shaped, summary) and can never be a reconciliation subset.
_ROUTE_NET_KEYS = ("routed_single", "failed_single", "failed_multipoint")


def _summary_net_names(summary: dict, *, failed_only: bool = False) -> set:
    """Net names a route summary mentions (optionally only the open ones)."""
    names = set() if failed_only else {
        n for n in (summary.get("routed_single") or []) if isinstance(n, str)}
    names |= {n for n in (summary.get("failed_single") or []) if isinstance(n, str)}
    names |= {n for n in (summary.get("open_single") or []) if isinstance(n, str)}
    names |= {m.get("net_name") for m in (summary.get("failed_multipoint") or [])
              if isinstance(m, dict) and isinstance(m.get("net_name"), str)}
    return names


def _is_reconcile_subset(base: dict, sub: dict) -> bool:
    """Does ``sub`` read as a reconciliation retry of ``base``'s open nets?

    KRT reconciles exactly the nets ``base`` left incomplete, so an overlap
    with those is the signature. The guard matters because the plane scripts
    invoke ``batch_route`` in-process and then print their OWN summary last —
    that one must replace the nested route tally, not merge into it.
    """
    if not any(k in sub for k in _ROUTE_NET_KEYS):
        return False
    open_nets = _summary_net_names(base, failed_only=True)
    return bool(open_nets and (_summary_net_names(sub) & open_nets))


def _merge_rescue(base, sub):
    """Union two KRT ``rescue`` blocks (SR-331/SR-371) instead of replacing.

    A reconciliation sub-run can run its own rescue; taking only the later
    block drops the main pass's rescued nets, and :func:`_sub_rule_rescued`
    then reports a sub-rule rescue as an honest route (SR-1109 nit 1).
    """
    if not isinstance(base, dict):
        return sub
    if not isinstance(sub, dict):
        return base
    out = dict(base)
    for key, val in sub.items():
        cur = out.get(key)
        if isinstance(cur, list) and isinstance(val, list):
            seen = {json.dumps(x, sort_keys=True, default=str) for x in cur}
            out[key] = cur + [x for x in val
                              if json.dumps(x, sort_keys=True, default=str) not in seen]
        elif (isinstance(cur, (int, float)) and isinstance(val, (int, float))
              and not isinstance(cur, bool) and not isinstance(val, bool)):
            total = cur + val
            out[key] = round(total, 6) if isinstance(total, float) else total
        else:
            out[key] = val
    return out


def _apply_reconcile_subset(base: dict, sub: dict) -> dict:
    """Fold a reconciliation subset's recoveries into the full-run tally."""
    out = dict(base)
    recovered = {n for n in (sub.get("routed_single") or []) if isinstance(n, str)}
    # SR-2869: a net the subset holds open is open, whatever the tally said
    # before — the lap ran later. The tally can carry it routed only from a
    # nested finalize sub-run (:func:`_apply_nested_run`), which KRT's own
    # merge (``_fold_nested``'s ``later`` set) also lets a later pass outrank.
    reopened = _summary_net_names(sub, failed_only=True) - recovered
    routed = [n for n in (out.get("routed_single") or []) if n not in reopened]
    seen = set(routed)
    out["routed_single"] = routed + [n for n in (sub.get("routed_single") or [])
                                     if n not in seen]
    failed = [n for n in (out.get("failed_single") or []) if n not in recovered]
    seen = set(failed)
    out["failed_single"] = failed + [n for n in (sub.get("failed_single") or [])
                                     if n not in seen]
    mp = [m for m in (out.get("failed_multipoint") or [])
          if m.get("net_name") not in recovered]
    seen = {m.get("net_name") for m in mp}
    out["failed_multipoint"] = mp + [m for m in (sub.get("failed_multipoint") or [])
                                     if m.get("net_name") not in seen]
    if "open_single" in out or "open_single" in sub:
        kept = [n for n in (out.get("open_single") or []) if n not in recovered]
        out["open_single"] = kept + [n for n in (sub.get("open_single") or [])
                                     if n not in set(kept)]
    # The multipoint pad counters stay the full-run tally: a subset's totals
    # cover only the retried nets, so adding them double-counts.
    if sub.get("rescue"):
        out["rescue"] = _merge_rescue(out.get("rescue"), sub["rescue"])
    # SR-2041: the per-net ``blockers`` / ``boxed_in`` records. The subset's are
    # the later word on every net it retried (KRT's own last-wins convention),
    # and they are the only place the reconciliation pass names the copper a
    # still-open net ran into — dropping them is the other half of how a
    # failure came back with no blocker at all.
    for key in ("blockers", "boxed_in"):
        later = [e for e in (sub.get(key) or []) if isinstance(e, dict)]
        named = {e.get("net") for e in later}
        kept = [e for e in (out.get(key) or [])
                if isinstance(e, dict) and e.get("net") not in named
                and e.get("net") not in recovered]
        if kept or later:
            out[key] = kept + later
    # SR-1109 nit 2: the integer counters have to move with the lists. This is
    # route.py's own post-reconciliation arithmetic (``successful += _rok;
    # failed = max(0, failed - _rok)``) — the numbers it returns but never
    # reprints, so nothing else can carry them.
    gained = sub.get("successful")
    if not isinstance(gained, int) or isinstance(gained, bool):
        gained = len(recovered)
    if isinstance(out.get("successful"), int) and not isinstance(out["successful"], bool):
        out["successful"] += gained
    if isinstance(out.get("failed"), int) and not isinstance(out["failed"], bool):
        out["failed"] = max(0, out["failed"] - gained)
    return out


# The scope KRT stamps on a batch_route sub-run inside its plane finalize
# (route.py, with SilkRein's KRT patch 02, SR-2805).
_NESTED_SCOPE = "nested"
# The scope of every later summary of a run: a reconciliation lap's and, on an
# upstream 0.25 without that fix, the plane finalize's sub-run's too.
_SUBSET_SCOPE = "reconciliation-subset"


def _is_nested_run(base: dict, sub: dict, in_finalize: bool) -> bool:
    """Is ``sub`` a route sub-run nested INSIDE ``base``'s run (SR-2572)?

    route.py's in-run plane finalize rips signal nets out of a plane's way and
    reconnects them with an in-process ``batch_route`` call, which prints a
    whole ``JSON_SUMMARY`` of its own — stamped ``scope: "run"``, because the
    nested call starts the summary sink afresh — for the one or two nets it
    re-routed. Read as a replacement, that line erased the main pass: a 32-net
    UFBGA-81 board came back as a census of 13 nets and 3 pads. The signature
    is a route-shaped summary, not a reconciliation subset, every net of which
    the running tally already covers, printed inside the finalize (the
    ``in_finalize`` anchor of :func:`_summary_entries`). Without that anchor an
    overlapping later summary is a fresh run's tally and still replaces, as
    does a plane script's closing summary (no routing net lists) — see
    :func:`_reconciled_summary`.

    With SilkRein's fix for SR-2805 (KRT patch 02) KRT stamps such a sub-run ``scope: "nested"``
    itself, and that stamp is enough. The banner path stays for older KRTs,
    which stamp it ``run``.

    #908: upstream 0.25 stamps it ``reconciliation-subset``. By KRT's own word
    such a summary covers a part of the run, so it never replaces the tally:
    when it is no retry of an open net (:func:`_is_reconcile_subset`) it is a
    net the run ripped and routed again, folded per net like a nested one."""
    if not any(k in sub for k in _ROUTE_NET_KEYS):
        return False
    if sub.get("scope") in (_NESTED_SCOPE, _SUBSET_SCOPE):
        return True
    if not in_finalize:
        return False
    theirs, ours = _summary_net_names(sub), _summary_net_names(base)
    return bool(theirs) and theirs < ours


def _apply_nested_run(base: dict, sub: dict) -> dict:
    """Fold a nested sub-run's per-net verdicts into the running tally.

    Each net it re-routed takes the sub-run's word (it ran later, on the board
    the main pass left); every other net, and every counter, stays the main
    pass's — the sub-run's totals cover only its own one or two nets."""
    out = dict(base)
    routed = {n for n in (sub.get("routed_single") or []) if isinstance(n, str)}
    opened = _summary_net_names(sub, failed_only=True)
    touched = routed | opened
    out["routed_single"] = [n for n in (base.get("routed_single") or [])
                            if n not in opened] + sorted(
        routed - set(base.get("routed_single") or []))
    for key in ("failed_single", "open_single"):
        if key in base or key in sub:
            out[key] = ([n for n in (base.get(key) or []) if n not in touched]
                        + list(sub.get(key) or []))
    out["failed_multipoint"] = (
        [m for m in (base.get("failed_multipoint") or [])
         if m.get("net_name") not in touched]
        + list(sub.get("failed_multipoint") or []))
    if sub.get("rescue"):        # a net it connected only below the rules (#908)
        out["rescue"] = _merge_rescue(base.get("rescue"), sub["rescue"])
    return out


def _with_section_recoveries(base: dict, sub: dict, skipped: list) -> dict:
    """``sub`` plus the nets its section skipped as connected (SR-2572).

    A net KRT retries but then skips as "Already fully connected" (the plane
    finalize, or a rip victim's reconnect, closed it in between) appears in
    none of the subset summary's lists, so it stayed a failure forever. KRT's
    word for it is explicit, so it is a recovery.

    Not credited HERE: a net the main pass left open that the marker's retry
    list omits (KRT drops zone nets whose pour the finalize completed). The
    reader stays KRT's literal tally; ``diagnose_routability`` credits those
    nets afterwards, on the finalize's and the oracle's own lines (SR-2723,
    :mod:`.routability_finalize`).
    """
    open_in_base = _summary_net_names(base, failed_only=True)
    extra = set(skipped)
    # Only a net the tally holds open is a recovery; one it already counts
    # routed (a later lap re-skipping it) must not be counted twice.
    extra = (extra & open_in_base) - _summary_net_names(sub)
    if not extra:
        return sub
    gained = sub.get("successful")
    out = dict(sub)
    out["routed_single"] = list(sub.get("routed_single") or []) + sorted(extra)
    if isinstance(gained, int) and not isinstance(gained, bool):
        out["successful"] = gained + len(extra)
    return out


def _summary_entries(stdout: str, prefix: str
                     ) -> tuple[list[dict], list[str], dict[str, dict]]:
    """Every summary line of ``stdout`` with the context its fold needs.

    Per entry: ``summary``; ``bracketed`` (a reconciliation marker preceded
    it, KRT's note followed it, or it says ``scope: reconciliation-subset``);
    ``skipped`` (nets reported "Already fully connected" in its section); and
    ``in_finalize`` (printed after route.py's plane-finalize banner and before
    the reconciliation marker — a nested sub-run's anchor). A summary KRT says
    it undid (``JSON_LAPS_PUT_BACK``) is left out. The second value
    is the nets skipped that way BEFORE the first summary — the
    main pass's already-connected nets. The third is the closing records that
    follow the LAST summary, by prefix (:mod:`.routability_regrade`); one that
    a summary follows belongs to an earlier run in the same log."""
    entries: list[dict] = []
    printed: list[dict | None] = []        # every summary line, cut ones as None
    closing: dict[str, dict] = {}
    krt_run = prefix == "JSON_SUMMARY:"    # stitch_planes.py prints no records
    marker_seen, skipped, in_finalize = False, [], False
    for line in stdout.splitlines():
        if krt_run and (undone := closing_record(line, PUT_BACK_PREFIX)):
            mark_put_back(printed, undone)
            continue
        if krt_run:
            closing.update({p: rec for p in CLOSING_PREFIXES
                            if (rec := closing_record(line, p)) is not None})
        if _FINALIZE_BANNER_RE.match(line):
            in_finalize = True
            continue
        if _RECONCILE_MARKER_RE.match(line):
            marker_seen, in_finalize = True, False
            continue
        if _RECONCILE_NOTE_RE.search(line):
            if entries:                # the note trails the subset it describes
                entries[-1]["bracketed"] = True
            continue
        m = _ALREADY_CONNECTED_RE.match(line)
        if m:
            skipped.append(m.group(1))
            continue
        if line.startswith(prefix):
            summary = _parse_json_summary(line, prefix=prefix)
            closing = {}
            printed.append(None)
            if summary is not None:      # a torn line is skipped, not fatal
                entries.append({
                    "summary": summary, "skipped": skipped,
                    "in_finalize": in_finalize,
                    "bracketed": (marker_seen or summary.get("scope")
                                  == _SUBSET_SCOPE)})
                printed[-1] = entries[-1]
                marker_seen, skipped = False, []
    pre = entries[0]["skipped"] if entries else []
    return [e for e in entries if not e.get("put_back")], pre, closing


def _reconciled_summary(stdout: str,
                        prefix: str = "JSON_SUMMARY:") -> dict | None:
    """The run's FULL tally when KRT printed more than one summary line.

    Two different KRT shapes put several ``JSON_SUMMARY`` lines in one stdout,
    and they need OPPOSITE readings:

    * ``route.py`` (KRT >= 0.17) ends a run that still has incomplete nets with
      a "Final reconciliation: retrying N incomplete net(s) against the
      finished board" pass, and that pass prints its own ``JSON_SUMMARY`` —
      scoped to the retried subset. KRT says so on the next line ("the run's
      full tally is the earlier JSON_SUMMARY plus these recoveries"), but
      :func:`_parse_json_summary` reads the *last* line, so a naive read
      reports the subset as the run (SR-1074: 3 routed nets read as 0).
    * ``route_planes.py`` / ``route_disconnected_planes.py`` call
      ``batch_route`` in-process **first** (its summary, reconciliation and
      all, lands in the same stdout) and print their own summary **last**.
      There the last line IS the authoritative one.

    So fold forward: a summary is merged into the running tally only when it
    reads as a reconciliation subset of it (KRT's marker or note bracketed it,
    it carries the routing net lists, and it names nets the tally left open),
    or folded per net when it is a sub-run nested inside the main pass (the
    plane finalize's reconnect of a ripped net, SR-2572 — :func:`_is_nested_run`).
    Anything else *replaces* the tally — which is the plain last-line reading.
    Single-summary runs — every board that routes clean — are unchanged.

    #908: KRT 0.25 then grades the board it ships and prints the result as
    ``JSON_REGRADE``. That record is the run's tally when it follows the last
    summary; the fold is what is left when there is none.

    ``prefix`` mirrors :func:`_parse_json_summary` for ``stitch_planes.py``'s
    ``STITCH_SUMMARY:``.
    """
    entries, pre_skipped, closing = _summary_entries(stdout, prefix)
    if not entries:
        return None
    out: dict | None = None
    for e in entries:
        summary = e["summary"]
        if out is not None and e["bracketed"] and _is_reconcile_subset(out, summary):
            out = _apply_reconcile_subset(out, _with_section_recoveries(
                out, summary, e["skipped"]))
        elif out is not None and _is_nested_run(out, summary, e["in_finalize"]):
            out = _apply_nested_run(out, summary)
        else:
            out = dict(summary)
    # SR-2572: the main pass's "Already fully connected" nets are in none of its
    # lists; the census in diagnose_routability counts them as covered.
    if pre_skipped and any(k in out for k in _ROUTE_NET_KEYS):
        out["already_connected"] = sorted(set(pre_skipped))
    if first := _plan_routed_first(stdout):
        out["plan_routed_first"] = first
    return apply_closing_records(out, closing, [e["summary"] for e in entries])


def _split_net_blocks(stdout: str) -> dict[str, str]:
    """Split verbose stdout into per-net text blocks keyed by net name.

    A net may be attempted more than once (e.g. an MST edge then a re-route);
    we concatenate every block for the same net so the classification sees all
    of its diagnostics.
    """
    blocks: dict[str, list[str]] = {}
    matches = list(_NET_HEADER_RE.finditer(stdout))
    for i, m in enumerate(matches):
        net = m.group(1)
        end = matches[i + 1].start() if i + 1 < len(matches) else len(stdout)
        # SR-2041: the LAST net of a pass used to swallow everything KRT printed
        # after it — the multipoint Phase 3, the terminal-escalation rungs of
        # every other net, the reconciliation banner — so its block carried
        # other nets' stuck cells and verdict phrases.
        cut = _SECTION_END_RE.search(stdout, m.end(), end)
        blocks.setdefault(net, []).append(stdout[m.start():cut.start() if cut else end])
    return {net: "\n".join(parts) for net, parts in blocks.items()}


def _classify_block(block: str) -> dict:
    """From one net's verbose block, derive blockers + failure kind.

    ``kind`` is the actionable axis:
      * ``"placement"`` — KRT reports "no rippable blockers found" / "boxed in
        by static obstacles": the pad's grid neighbours are all walled by
        adjacent pads/keepouts. The router cannot help; the *placer* must.
      * ``"congestion"`` — previously-routed nets are in the way; a different
        net order or rip-up could close it. A router-side signal.
      * ``"unknown"`` — failed but KRT gave no classifiable reason.
    """
    blockers: dict[str, int] = {}
    for m in _BLOCKING_RE.finditer(block):
        for tok, counts in parse_blocker_tokens(m.group(1)).items():
            blockers[tok] = blockers.get(tok, 0) + sum(counts.values())

    static = ("no rippable blockers found" in block
              or "boxed in by static obstacles" in block
              or "Static blockers: pads" in block)
    # "No previously-routed nets blocking" is the *negation* — strip it before
    # testing for the congestion phrase.
    congestion = "previously-routed nets blocking" in block.replace(
        "No previously-routed nets blocking", "")

    if static and not congestion:
        kind = "placement"
    elif congestion:
        kind = "congestion"
    else:
        kind = "unknown"
    hint_m = _HINT_RE.search(block)
    return {
        "blockers": sorted(blockers),
        "blocker_counts": blockers,
        "kind": kind,
        "hint": hint_m.group(1).strip() if hint_m else None,
    }


@dataclass
class FailedNet:
    net: str
    multipoint: bool
    failed_pads: list[dict] = field(default_factory=list)  # {component,pad,pos_mm}
    blockers: list[str] = field(default_factory=list)       # net names
    blocker_kind: str = "unknown"        # placement | congestion | unknown
    # True / False / None. None = the probe cannot say (see the reason). Never
    # True without a named blocker (SR-2041).
    placement_bound: bool | None = None
    placement_bound_reason: str | None = None
    # Whose copper boxes the pad: other_parts | own_footprint_pins |
    # pre_existing_copper | probe_tracks (see _static_verdict)
    boxed_by: str | None = None
    hint: Optional[str] = None
    krt_verdict: str | None = None    # KRT's own word: boxed_in_static | congestion
    stuck_at: list[dict] = field(default_factory=list)
    blocking_objects: list[dict] = field(default_factory=list)
    # None until a stability probe has run (diagnose_routability
    # ``check_stability``); then whether the net failed under BOTH net orders.
    stable: bool | None = None

    def to_dict(self) -> dict:
        return {
            "net": self.net,
            "multipoint": self.multipoint,
            "failed_pads": self.failed_pads,
            "stuck_at": self.stuck_at,
            "blockers": self.blockers,
            "blocking_objects": self.blocking_objects,
            "blocker_kind": self.blocker_kind,
            "krt_verdict": self.krt_verdict,
            "placement_bound": self.placement_bound,
            "placement_bound_reason": self.placement_bound_reason,
            "boxed_by": self.boxed_by,
            "stable": self.stable,
            "hint": self.hint,
        }


def _names(objs: list[dict], cap: int = 6) -> str:
    nets = sorted({o["net"] for o in objs if o.get("net")})
    return ", ".join(nets[:cap]) + (", ..." if len(nets) > cap else "")


def _verdict(krt_kind: str, objects: list[dict],
             ) -> tuple[str, bool | None, str | None, str | None]:
    """``(blocker_kind, placement_bound, boxed_by, reason)`` from KRT's verdict
    AND what it actually named.

    KRT's "no rippable blockers found / boxed in by static obstacles" means
    *this invocation* found nothing it may rip. That is a placement fact only
    when the thing in the way is static on the BOARD: a footprint pad, copper
    the board already carried, a keep-out. It is not one when the thing in the
    way is a track the probe itself laid a moment earlier — which KRT also
    reports under that phrase (its end-of-run reconciliation is a fresh
    invocation to which the main pass's copper is "pre-existing"). Reading the
    phrase alone — with the blocker tokens unparsed and the summary's
    ``blockers`` key dropped — is how a failure came back ``placement_bound:
    true`` with nothing named (SR-2041, from SR-1883).

    The evidence is not all the same strength:

    * a pad, or a track with NO pad of its net beside it, found in the stuck
      cell's neighbourhood or by KRT's static sweep, is a named object;
    * a track whose net also has a pad at that cell is the neighbouring pin's
      own escape — the pad blocks with or without it, so it proves nothing
      about order (bq25622 U1.18: boxed by pins 1 and 17 under every order,
      each with its escape stub on it);
    * KRT's ``blockers`` summary ("committed copper") is a candidate list —
      "the decisive blocker may be any of them" — and on the T8 toy, a pad
      boxed by pads under every net order, it still lists two probe tracks.

    So only the first kind of probe track makes a failure ``congestion``; the
    other two are reported and flagged in the reason. ``boxed_by`` says whose
    copper the static blockers are: ``other_parts`` is the placer's to fix,
    ``own_footprint_pins`` is a pin-pitch / design-rule limit that moving
    parts does not change, ``probe_tracks`` is the router's.
    """
    if krt_kind == "congestion":
        return "congestion", False, "probe_tracks", None
    laid = [o for o in objects if o.get("origin") == "probe_laid"]
    named_laid = [o for o in laid if o.get("evidence") != "committed_copper"
                  and not o.get("beside_its_own_pad")]
    static = [o for o in objects
              if o.get("kind") in ("pad", "keepout_zone")
              or o.get("origin") == "pre_existing"]
    boxed = krt_kind == "placement"
    if named_laid or (boxed and laid and not static):
        return "congestion", False, "probe_tracks", (
            (f"blocked by copper this probe laid itself ({_names(named_laid)})"
             if named_laid else
             f"the only copper KRT named in the way is the probe's own ({_names(laid)})")
            + " - a routing-order effect, not a placement fact")
    if boxed and static:
        return _static_verdict(static, laid)
    return "unknown", None, None, (
        "KRT gave no classifiable reason for this failure" if not boxed
        else "KRT reported no rippable blockers but named no blocking object - "
             "it cannot be said that this is a placement fact" if not objects
        else f"KRT reported no rippable blockers and named copper of {_names(objects)}, "
             "but whether that copper is static on the board or was laid by the "
             "probe could not be determined")


def _static_verdict(static: list[dict], laid: list[dict],
                    ) -> tuple[str, bool | None, str | None, str | None]:
    """A named static blocker: ``placement_bound`` — and whose copper it is.

    ``placement_bound`` is ``True`` for all three: the copper is static to
    the probe, and to the cooperative finish, which routes with the board's
    copper locked (:func:`..cooperative._partition_residual`). ``boxed_by``
    says who CAN change it (SR-2094):

    * ``other_parts`` — another part's pad (or a keep-out) is named: the placer;
    * ``own_footprint_pins`` — every static blocker is a neighbouring pin of
      the stuck pad's own part, or copper that board already carried that
      reaches one of those pins (its escape): pin pitch and design rules, plus
      the order those escapes were routed in — not the placer;
    * ``pre_existing_copper`` — no other part's pad, but copper the board
      already carried that is not traced to the stuck part's pins: a re-route
      of that copper, not a part move.

    Before SR-2094 a pre-existing track was never ``same_footprint``, so on any
    partly routed board a fine-pitch pin hemmed by its siblings' escapes read
    ``other_parts`` — "move a part" with no part involved.
    """
    caveat = (f"KRT also lists the probe's own tracks ({_names(laid)}) as possibly "
              "in the way - check_stability=True re-probes under another net order"
              if laid else None)
    # KRT's committed-copper list is candidates ("any one may be decisive"),
    # the same weighting _verdict gives probe tracks: when KRT NAMED static
    # blockers, they say whose copper it is, and a candidate several mm off
    # (a dangling stub of another failed net, a rail trunk) does not.
    named = [o for o in static if o.get("evidence") != "committed_copper"]
    static = named or static
    tail = f"; {caveat}" if caveat else ""
    if all(o.get("same_footprint") for o in static):
        escapes = [o for o in static if o.get("kind") != "pad"]
        return "placement", True, "own_footprint_pins", (
            "every static blocker KRT named is a neighbouring pin of the "
            "stuck pad's OWN footprint"
            + (f" or that pin's pre-existing escape copper ({_names(escapes)})"
               if escapes else "")
            + " - a pin-pitch / design-rule limit that moving parts does not "
            "change" + (" (re-routing those escapes may)" if escapes else "")
            + " (KRT inspects only the stuck cell's 8 neighbours and does not "
            "name what closes the escape corridor beyond them)" + tail)
    foreign_parts = [o for o in static
                     if o.get("kind") in ("pad", "keepout_zone") and not o.get("same_footprint")]
    if not foreign_parts:
        loose = [o for o in static if o.get("kind") != "pad" and not o.get("same_footprint")]
        return "placement", True, "pre_existing_copper", (
            f"no other part's pad is named: besides any pins of the stuck pad's "
            f"own footprint, the static blockers are copper the board already "
            f"carried ({_names(loose)}) that is not traced to those pins - "
            f"re-routing that copper, not moving a part, would change it" + tail)
    return "placement", True, "other_parts", caveat


def _sub_rule_rescued(summary: dict) -> list[str]:
    """Nets KRT connected only by dropping BELOW the board's design rules.

    KRT >= 0.16 runs a per-net "fine-parameter rescue" (its issues SR-331/SR-371)
    after the main loop: each still-failed net gets a scoped retry on a finer
    grid with the track narrowed and the clearance stepped down toward the
    *fab* floor — and the run then rewrites the sibling ``.kicad_pro`` down to
    those floors so the result grades clean. That is a routing feature; it is
    poison for a *diagnostic*, which must answer "does this net route under
    THIS board's rules". :func:`diagnose_routability` therefore runs KRT with
    ``KICAD_NET_RESCUE=0``; this reads the rescue block anyway so a KRT that
    ignores the switch cannot silently launder a failure into a pass.

    KRT >= 0.25.1 asks the same rungs for a boxed net before the main pass, from its
    plan of the nets together (``plan_routed_first``, #980): those count as well.
    """
    r = summary.get("rescue") or {}
    nets = [*(r.get("recovered") or []), *(summary.get("plan_routed_first") or [])]
    return list(dict.fromkeys(n for n in nets if isinstance(n, str)))


def _merge_failures(summary: dict, blocks: dict[str, str], *,
                    geom: BoardGeometry | None = None,
                    grid_step: float | None = None,
                    layers: list[str] | None = None) -> list[FailedNet]:
    """Combine the robust JSON failure set with the text diagnostics, and
    locate each failure on the board (``geom``; without it the blockers are
    named but carry no coordinates)."""
    multipoint_pads: dict[str, list[dict]] = {}
    for mp in summary.get("failed_multipoint", []) or []:
        net = mp.get("net_name", "")
        pads = [{
            "component": p.get("component_ref"),
            "pad": p.get("pad_number"),
            "pos_mm": [p.get("x"), p.get("y")],
        } for p in mp.get("failed_pads", []) or []]
        multipoint_pads.setdefault(net, []).extend(pads)

    committed: dict[str, list[dict]] = {}
    for entry in summary.get("blockers", []) or []:
        if isinstance(entry, dict) and isinstance(entry.get("net"), str):
            committed.setdefault(entry["net"], []).append(entry)

    # A sub-rule rescue is NOT a route (see _sub_rule_rescued): fold those nets
    # back into the failure set so the placement/congestion classification —
    # which the main pass already printed into the net's text block — survives.
    failed_names = list(dict.fromkeys(
        list(summary.get("failed_single", []) or [])
        + list(multipoint_pads.keys())
        + _sub_rule_rescued(summary)))

    out: list[FailedNet] = []
    for net in failed_names:
        block = blocks.get(net, "")
        cls = _classify_block(block)
        loc = locate_failure(net, block, committed.get(net, []), geom,
                             grid_step=grid_step, layers=layers or [])
        kind, bound, boxed_by, reason = _verdict(cls["kind"], loc["blocking_objects"])
        named = {o["net"] for o in loc["blocking_objects"] if o["net"]}
        out.append(FailedNet(
            net=net,
            multipoint=net in multipoint_pads,
            # KRT lists the unreached pads of a multipoint net itself; a
            # single-ended failure leaves every pad of the net unconnected.
            failed_pads=multipoint_pads.get(net) or loc["net_pads"],
            blockers=sorted(named | set(cls["blockers"])),
            blocker_kind=kind,
            placement_bound=bound,
            placement_bound_reason=reason,
            boxed_by=boxed_by,
            hint=cls["hint"],
            krt_verdict={"placement": "boxed_in_static",
                         "congestion": "congestion"}.get(cls["kind"]),
            stuck_at=loc["stuck_at"],
            blocking_objects=loc["blocking_objects"],
        ))
    return out


def _decode(blob) -> str:
    """subprocess timeout fields can come back as bytes even with text=True."""
    if blob is None:
        return ""
    return blob.decode("utf-8", "replace") if isinstance(blob, bytes) else blob
