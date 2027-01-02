"""SR-751 (Layer 4 of the SR-747 safety epic) — isolation spacing feeds the ROUTER.

SR-750 derives a required creepage + clearance per isolation domain pair and
writes them into the project ``.kicad_dru``, where stock ``kicad-cli pcb drc``
enforces them **after** the router has already committed copper. Freerouting
never reads a ``.kicad_dru``. Left there, a safety distance is a complaint, not
a constraint — the exact shape of SR-544 (impedance intent back-solved a stackup
then silently dropped before routing) and SR-547 (a keep-out's per-net exception
dropped at DSN export).

This module closes it in three steps, each of which must consume-or-refuse:

1. :func:`isolation_class_rules` / :func:`isolation_rules_from_project` turn a
   SR-750 ``IsolationRuleSet`` — or a board on disk — into
   :class:`..dsn_si.IsolationClassRule`. ``dsn_si`` renders them as Specctra
   domain classes + per-pair ``class_class`` clearances.
2. :func:`verify_isolation_dsn` reads the **written DSN back** and proves the
   per-pair rule is in it. Trusting the code path is what SR-544 did.
3. :func:`check_routed_isolation` runs the ``.kicad_dru`` gate on the ROUTED
   board and refuses — the check SR-544 never got. A route that reports success
   while sitting on a creepage violation is worse than a failed route, because
   somebody ships it.

The SR-702 trap has its own assertion. A class-to-class rule that collapses into
one global widest clearance routes legally and looks like success: every pair
is spaced to the worst pair's distance, so the board passes, and nothing has
been demonstrated about per-pair enforcement at all. :func:`verify_isolation_dsn`
fails that outcome explicitly rather than reporting it as a pass.

Provenance, carried forward from SR-750: the 60601-1 distances behind these
numbers are **vendor-application-note sourced, not hand-read from the paywalled
IEC document**. Every rule ships its ``row_source``; anything that surfaces a
distance to a user must surface that with it.
"""
from __future__ import annotations

import re
from pathlib import Path

from silkrein.core.netclass_patterns import named_net

from .dsn_si import IsolationClassRule

# Rule-name prefixes SR-750 writes into the ``.kicad_dru``. Parsing them back is
# how a tool handed a bare ``.kicad_pcb`` (the ``autoroute`` MCP tool is) can
# still find out what the board is held to — the same trick
# ``impedance_rules_from_dru`` plays for SR-544.
_DRU_ISO_CLEARANCE_RE = re.compile(
    r'\(rule\s+"iso_clearance_(?P<slug>[^"]+)"\s*'
    r'\(condition\s+"(?P<cond>[^"]*)"\s*\)\s*'
    r"\(constraint\s+clearance\s*\(min\s+(?P<mm>[\d.]+)mm\)\s*\)\s*\)",
    re.DOTALL)
_DRU_ISO_CREEPAGE_RE = re.compile(
    r'\(rule\s+"iso_creepage_(?P<slug>[^"]+)"\s*'
    r'\(condition\s+"(?P<cond>[^"]*)"\s*\)\s*'
    r"\(constraint\s+creepage\s*\(min\s+(?P<mm>[\d.]+)mm\)\s*\)\s*\)",
    re.DOTALL)
_DRU_NETCLASS_RE = re.compile(r"NetClass\s*==\s*'([^']+)'")

# One ``(class_class (classes A B) … (rule (clearance N)))`` in the DSN.
_DSN_CLASS_CLASS_RE = re.compile(
    r"\(class_class\s*\(classes\s+(?P<a>\"[^\"]+\"|[^\s()]+)\s+"
    r"(?P<b>\"[^\"]+\"|[^\s()]+)\s*\)\s*"
    r"\(rule\s*\(clearance\s+(?P<clr>[\d.]+)\s*\)\s*\)",
    re.DOTALL)

_UNIT_TO_UM = {"um": 1.0, "mm": 1000.0, "inch": 25400.0, "mil": 25.4}


class IsolationDsnError(ValueError):
    """A derived isolation spacing did not reach the DSN the router will read.

    Raised — never downgraded to a warning — because the alternative is a
    Freerouting run that lays copper across an isolation barrier and a result
    dict that says ``ok: True``.
    """


def router_clearance_mm(clearance_mm: float, creepage_mm: float, *,
                        slot_credit_mm: float = 0.0) -> float:
    """The distance the ROUTER must keep between two isolation domains.

    Not ``clearance_mm``. On a bare board the surface path between two
    same-layer tracks *is* their air path, so a router held only to the
    (smaller) clearance produces a board that fails the creepage rule the
    moment ``creepage > clearance`` — which is every row the shipped 60601-1
    table has (2.5/2.0, 5.0/4.0, 4.0/2.5, 8.0/5.0). Routing to the larger of
    the two is what makes "routed" imply "passes its own DRC gate".

    ``slot_credit_mm`` is the creepage a planned slot buys back (SR-750 measured
    a 0.4 mm slot taking a 2 mm gap from 1.5 mm to 6.11 mm of creepage). It
    relaxes the *creepage* term only — a slot does nothing for the through-air
    clearance — so the result never drops below ``clearance_mm``. Supplying a
    credit for a slot that is not on the board would under-space the route;
    :func:`check_routed_isolation` is the backstop that catches it, because
    KiCad measures the real geometry.
    """
    return max(float(clearance_mm), float(creepage_mm) - float(slot_credit_mm))


def isolation_class_rules(ruleset, *, slot_credit_mm: float = 0.0,
                          ) -> list[IsolationClassRule]:
    """SR-750 ``IsolationRuleSet`` → router-facing class-to-class rules.

    Net membership comes from the rule set's ``net_netclass`` map, which is the
    Layer-2 checker's own net→domain assignment. Reusing it is deliberate: the
    ``.kicad_dru`` gate, the ``.kicad_pro`` net classes and the DSN the router
    reads must all be talking about the same nets, or one of them is enforcing
    something the others never saw.

    A pair whose domains own no nets yields no rule (there is nothing to space)
    and is reported by the rule set's own ``skipped`` list, not silently here.
    """
    by_class: dict[str, list[str]] = {}
    for net, cname in sorted(getattr(ruleset, "net_netclass", {}).items()):
        by_class.setdefault(cname, []).append(net)

    out: list[IsolationClassRule] = []
    for rule in getattr(ruleset, "rules", []):
        nets_a = tuple(by_class.get(rule.netclass_a, ()))
        nets_b = tuple(by_class.get(rule.netclass_b, ()))
        if not nets_a or not nets_b:
            continue
        clr = router_clearance_mm(rule.clearance_mm, rule.creepage_mm,
                                  slot_credit_mm=slot_credit_mm)
        credit = (f", less {slot_credit_mm:g} mm of planned slot credit"
                  if slot_credit_mm else "")
        out.append(IsolationClassRule(
            class_a=rule.netclass_a, class_b=rule.netclass_b,
            nets_a=nets_a, nets_b=nets_b,
            router_clearance_mm=clr,
            domains=(rule.domain_a, rule.domain_b),
            creepage_mm=rule.creepage_mm, clearance_mm=rule.clearance_mm,
            rationale=(
                f"{rule.domain_a}<->{rule.domain_b} {rule.insulation} @ "
                f"{rule.working_voltage_v:g} V per {rule.standard}: router "
                f"held to max(clearance {rule.clearance_mm:g} mm, creepage "
                f"{rule.creepage_mm:g} mm{credit}) = {clr:g} mm. "
                f"{rule.row_source}"),
        ))
    return out


def isolation_rules_from_project(pcb_path, *, slot_credit_mm: float = 0.0,
                                 ) -> list[IsolationClassRule]:
    """Recover the router-facing rules from a board on disk.

    ``autoroute`` is handed a bare ``.kicad_pcb``, not a spec, so the isolation
    intent has to be rebuilt from what the project persisted: the
    ``iso_clearance_*`` / ``iso_creepage_*`` rules in the sibling
    ``.kicad_dru`` (the distances and which two net classes they bind) and the
    ``net_settings.netclass_patterns`` in the ``.kicad_pro`` (which nets are in
    those classes). Both halves are SR-750 output; neither is invented here.

    Returns ``[]`` for a board with no isolation intent, an unreadable/absent
    sidecar, or an ``iso_*`` rule whose net classes own no nets — a routing
    constraint over an empty net set constrains nothing. Never raises: a board
    that simply has no domains must route exactly as it does today.
    """
    pcb = Path(pcb_path)
    try:
        dru_text = pcb.with_suffix(".kicad_dru").read_text()
    except OSError:
        return []

    # slug -> {"clearance": mm, "creepage": mm, "classes": (a, b)}
    found: dict[str, dict] = {}
    for kind, rx in (("clearance", _DRU_ISO_CLEARANCE_RE),
                     ("creepage", _DRU_ISO_CREEPAGE_RE)):
        for m in rx.finditer(dru_text):
            slug = m.group("slug")
            classes = tuple(dict.fromkeys(
                _DRU_NETCLASS_RE.findall(m.group("cond"))))
            entry = found.setdefault(slug, {"classes": classes})
            entry[kind] = float(m.group("mm"))
            if not entry.get("classes"):
                entry["classes"] = classes
    if not found:
        return []

    try:
        import json
        doc = json.loads(pcb.with_suffix(".kicad_pro").read_text(encoding="utf-8-sig"))
        patterns = (doc.get("net_settings") or {}).get("netclass_patterns") or []
    except (OSError, ValueError):
        return []
    by_class: dict[str, list[str]] = {}
    for p in patterns:
        cname, pat = p.get("netclass"), p.get("pattern")
        if cname and pat:
            by_class.setdefault(cname, []).append(named_net(pat))

    out: list[IsolationClassRule] = []
    for slug, entry in sorted(found.items()):
        classes = entry.get("classes") or ()
        if len(classes) != 2:
            continue
        ca, cb = classes
        nets_a = tuple(sorted(by_class.get(ca, ())))
        nets_b = tuple(sorted(by_class.get(cb, ())))
        if not nets_a or not nets_b:
            continue
        # A DRU that carries only one of the two constraints still tells us
        # something enforceable; fall back to the one present rather than
        # dropping the pair.
        clearance = entry.get("clearance")
        creepage = entry.get("creepage")
        clr = router_clearance_mm(
            clearance if clearance is not None else (creepage or 0.0),
            creepage if creepage is not None else (clearance or 0.0),
            slot_credit_mm=slot_credit_mm)
        if clr <= 0:
            continue
        out.append(IsolationClassRule(
            class_a=ca, class_b=cb, nets_a=nets_a, nets_b=nets_b,
            router_clearance_mm=clr, domains=tuple(slug.split("_", 1)),
            creepage_mm=creepage, clearance_mm=clearance,
            rationale=f"recovered from {pcb.with_suffix('.kicad_dru').name} "
                      f"rule iso_*_{slug}",
        ))
    return out


def _detect_unit(dsn_text: str) -> str:
    m = re.search(r"\(resolution\s+(\w+)", dsn_text)
    if m and m.group(1).lower() in _UNIT_TO_UM:
        return m.group(1).lower()
    m = re.search(r"\(unit\s+(\w+)", dsn_text)
    if m and m.group(1).lower() in _UNIT_TO_UM:
        return m.group(1).lower()
    return "um"


def _unquote(tok: str) -> str:
    return tok[1:-1] if tok.startswith('"') and tok.endswith('"') else tok


def parse_dsn_class_clearances(dsn_text: str) -> dict[tuple[str, str], float]:
    """Every ``class_class`` clearance in a DSN, keyed by sorted class pair (mm).

    The read-back half of the SR-544 guard: what the router will actually be told,
    parsed out of the file, with no reference to the objects that produced it.
    """
    unit = _detect_unit(dsn_text)
    scale = _UNIT_TO_UM[unit] / 1000.0        # DSN units → mm
    out: dict[tuple[str, str], float] = {}
    for m in _DSN_CLASS_CLASS_RE.finditer(dsn_text):
        a, b = _unquote(m.group("a")), _unquote(m.group("b"))
        out[tuple(sorted((a, b)))] = float(m.group("clr")) * scale  # type: ignore[index]
    return out


def parse_dsn_class_nets(dsn_text: str) -> dict[str, list[str]]:
    """``class name -> [net, …]`` from the DSN's ``(class NAME net net …)`` lines.

    Only the net-list head of each class is read (the tokens on the ``(class``
    line itself); the nested ``(rule …)`` / ``(circuit …)`` children start on
    later lines, which is exactly the form ``dsn_si`` emits and KiCad exports.
    """
    out: dict[str, list[str]] = {}
    for m in re.finditer(r"\(class\s+(\S+)([^\n(]*)", dsn_text):
        name = _unquote(m.group(1))
        if name == "class":            # defensive: never match (class_class …)
            continue
        toks = re.findall(r'"[^"]*"|[^\s()]+', m.group(2))
        out[name] = [_unquote(t) for t in toks]
    return out


def verify_isolation_dsn(dsn_text: str, rules, *,
                         tolerance_mm: float = 1e-6) -> dict:
    """Prove the derived isolation spacing is IN the DSN the router will read.

    Four failures, all raised rather than reported:

    * a domain class is missing, or does not carry exactly its declared nets —
      Freerouting resolves a ``class_class`` through class membership, so a net
      that did not land in its class is simply not covered;
    * a net is in more than one class — Specctra gives a net exactly one class,
      so the injected rule is inserted and never consulted (the measured
      failure behind the ``_strip_nets_from_classes`` step);
    * a declared PAIR has no ``class_class`` entry, or has one at the wrong
      distance;
    * **SR-702 — the collapse.** When the derived rules carry two or more
      distinct distances, the DSN must too. One global widest clearance routes
      legally and passes every board-level check while demonstrating nothing
      about per-pair enforcement; it is the failure that looks most like
      success, so it gets its own named refusal.

    Returns the evidence on success — the parsed per-pair distances, so a
    caller can paste what is actually in the file rather than what it meant to
    put there.
    """
    rules = list(rules)
    if not rules:
        return {"verified": False, "reason": "no isolation rules requested"}

    problems: list[str] = []
    class_nets = parse_dsn_class_nets(dsn_text)
    cc = parse_dsn_class_clearances(dsn_text)

    # 1 + 2: classes carry their nets, and carry them exclusively.
    want_class_nets: dict[str, set[str]] = {}
    for r in rules:
        want_class_nets.setdefault(r.class_a, set()).update(r.nets_a)
        want_class_nets.setdefault(r.class_b, set()).update(r.nets_b)
    for cname, want in sorted(want_class_nets.items()):
        got = set(class_nets.get(cname, ()))
        if cname not in class_nets:
            problems.append(
                f"isolation class {cname!r} is absent from the DSN — the "
                f"class_class rule that references it can never bind")
            continue
        missing = sorted(want - got)
        if missing:
            problems.append(
                f"isolation class {cname!r} is missing net(s) {missing} in the "
                f"DSN — those nets keep the board-default clearance across the "
                f"isolation barrier")
    for cname, nets in sorted(class_nets.items()):
        if cname in want_class_nets:
            continue
        stolen = sorted(set(nets) & {n for w in want_class_nets.values()
                                     for n in w})
        if stolen:
            problems.append(
                f"net(s) {stolen} appear in class {cname!r} AS WELL AS their "
                f"isolation class — a Specctra net belongs to exactly one "
                f"class, so Freerouting keeps the default clearance and the "
                f"injected class_class is never consulted")

    # 3: one class_class per declared pair, at that pair's distance.
    for r in rules:
        key = tuple(sorted((r.class_a, r.class_b)))
        got = cc.get(key)  # type: ignore[arg-type]
        if got is None:
            problems.append(
                f"no class_class rule for the {r.class_a}/{r.class_b} pair in "
                f"the DSN — the router is free to lay copper across the "
                f"{'/'.join(r.domains) or 'isolation'} barrier at the board "
                f"default clearance")
        elif abs(got - r.router_clearance_mm) > tolerance_mm:
            problems.append(
                f"class_class {r.class_a}/{r.class_b} carries "
                f"{got:g} mm but the derived requirement is "
                f"{r.router_clearance_mm:g} mm")

    # 4: SR-702 — the per-pair structure must survive.
    want_distinct = {round(r.router_clearance_mm, 6) for r in rules}
    injected = {round(cc[tuple(sorted((r.class_a, r.class_b)))], 6)  # type: ignore[index]
                for r in rules
                if tuple(sorted((r.class_a, r.class_b))) in cc}
    if len(want_distinct) > 1 and len(injected) < 2:
        problems.append(
            f"the {len(rules)} derived pairs require {len(want_distinct)} "
            f"distinct clearances {sorted(want_distinct)} but the DSN carries "
            f"only {sorted(injected)} — the per-pair rules collapsed into a "
            f"single global clearance. That routes legally and proves "
            f"nothing: every pair is spaced to the worst pair's distance and "
            f"no per-pair enforcement has been demonstrated")

    if problems:
        msg = ("isolation spacing did not reach the DSN the router reads "
               "(a dropped-clearance failure):\n  " + "\n  ".join(problems))
        raise IsolationDsnError(msg)
    return {
        "verified": True,
        "pairs": [
            {"classes": sorted((r.class_a, r.class_b)),
             "domains": list(r.domains),
             "required_mm": r.router_clearance_mm,
             "in_dsn_mm": cc[tuple(sorted((r.class_a, r.class_b)))],  # type: ignore[index]
             "rationale": r.rationale}
            for r in rules],
        "distinct_clearances_mm": sorted(injected),
        "class_nets": {c: sorted(class_nets.get(c, ()))
                       for c in sorted(want_class_nets)},
    }


def isolation_rule_names(pcb_path) -> list[str]:
    """The ``iso_*`` rule names in a board's sibling ``.kicad_dru``."""
    try:
        text = Path(pcb_path).with_suffix(".kicad_dru").read_text()
    except OSError:
        return []
    return sorted(set(re.findall(r'\(rule\s+"(iso_(?:clearance|creepage)_[^"]+)"',
                                 text)))


_ITEM_REF_RE = re.compile(r"\bof ([^\s]+) on\b")
_RULE_MIN_RE = re.compile(r"(?:creepage|clearance)\s+([\d.]+)\s*mm;")


def _violation_refs(v: dict) -> set[str]:
    """The footprint references named by a DRC violation's items.

    ``kicad-cli`` writes items as ``"Pad 3 [SELV_OUT] of U1 on F.Cu"``; the
    reference is the join we need to tell "two domains got too close on the
    board" from "a certified barrier component's own two terminals are as far
    apart as its package puts them".
    """
    out: set[str] = set()
    for item in v.get("items", []) or []:
        m = _ITEM_REF_RE.search(str(item.get("description", "")))
        if m:
            out.add(m.group(1))
    return out


def check_routed_isolation(pcb_path, *, cli=None, report_path=None,
                           rule_names: list[str] | None = None,
                           certified_barriers: dict | None = None) -> dict:
    """Gate a ROUTED board against its own isolation ``.kicad_dru`` rules.

    The check SR-544 never got. Freerouting reports success by its own metric —
    nets connected — and knows nothing about the ``.kicad_dru``; a route that
    puts a mains track 1.2 mm from a SELV track is, to it, a finished board.
    This runs stock ``kicad-cli pcb drc`` and picks out the violations that
    name an ``iso_*`` rule, so the caller can **refuse** rather than hand back
    ``ok: True`` on a board that is not compliant.

    ``kicad-cli`` reports a custom-rule breach as a ``clearance``/``creepage``
    violation whose ``description`` names the rule; that is the join, and it is
    the same one SR-750's oracle test asserts against real 10.0.0 output.

    ⚠ **The oracle can be blind.** SR-769 measured a ``kicad-cli`` that silently
    did not enforce a constraint we were writing rules for, which turned a
    whole test file green while proving nothing. Probe the CLI with
    :func:`probe_creepage_enforced` before reading ``ok: True`` as compliance.

    ``certified_barriers`` — ``{ref: certified_creepage_mm}`` — is the ONE
    exemption, and it is opt-in, narrow, and evidence-bearing. A domain-pair
    rule conditioned on net classes necessarily also fires between a barrier
    component's OWN two terminals: an SOIC-8 optocoupler puts its pad rows
    1.94 mm apart, so a 2.5 mm rule flags the package itself. That distance is
    governed by the *component's* certification, not by board copper — which is
    why SR-748 put ``isolation_rating.creepage_mm`` on the part. A violation
    whose items name only a listed ref, whose certified figure covers the
    rule's required distance, is moved to ``barrier_internal`` instead of
    failing the gate.

    Three guards keep that from becoming a loophole: the exemption applies only
    to refs the caller passed (never inferred from the board), only when the
    certified figure actually covers the rule's stated minimum, and only when
    **every** item in the violation belongs to that one part — a barrier pad
    too close to somebody else's track is still a failure. Exempted violations
    are reported in full, not dropped.

    Returns ``{ok, checked, violations, barrier_internal, rule_names, counts}``.
    ``ok`` is False when any non-exempt violation names an isolation rule, and
    with ``checked: False`` + ``reason`` when kicad-cli gave no report. A
    board with no ``iso_*`` rules returns ``checked: False, ok: True`` —
    nothing was asserted.
    """
    from silkrein.core.cli import KiCadCli
    from silkrein.core.run_report import no_report_reason, read_report

    pcb = Path(pcb_path)
    names = rule_names if rule_names is not None else isolation_rule_names(pcb)
    if not names:
        return {"ok": True, "checked": False, "violations": [],
                "rule_names": [], "counts": {"violations": 0},
                "reason": "board has no iso_* rules in its .kicad_dru"}
    certified = {str(k): float(v) for k, v in (certified_barriers or {}).items()}
    cli = cli or KiCadCli()
    # rules_from=pcb (SR-1202): this gate reads the board's OWN .kicad_dru
    # where it lives — the declaration that nothing was staged away.
    res = cli.drc(pcb, report_path=report_path, schematic_parity=False,
                  rules_from=pcb)
    report = read_report(res)
    if report is None:
        return {"ok": False, "checked": False, "violations": [], "barrier_internal": [],
                "rule_names": names, "counts": {"violations": 0},
                "reason": "the isolation rules were not checked: " + no_report_reason(res)}
    hits: list[dict] = []
    exempt: list[dict] = []
    for v in report.get("violations", []) or []:
        desc = str(v.get("description", ""))
        matched = [n for n in names if n in desc]
        if not matched:
            continue
        hit = {
            "rule": matched[0], "type": v.get("type"),
            "severity": v.get("severity"),
            "description": desc,
            "items": v.get("items", []),
        }
        refs = _violation_refs(v)
        req = _RULE_MIN_RE.search(desc)
        required = float(req.group(1)) if req else None
        if (len(refs) == 1 and refs <= set(certified) and required is not None
                and certified[next(iter(refs))] >= required):
            ref = next(iter(refs))
            hit["exempt_ref"] = ref
            hit["certified_creepage_mm"] = certified[ref]
            hit["exempt_reason"] = (
                f"both items are terminals of {ref}, whose isolation_rating "
                f"declares a certified {certified[ref]:g} mm creepage covering "
                f"this rule's {required:g} mm. The distance between a certified "
                f"barrier's own terminals is a component-certification matter, "
                f"not board copper — but the SPACING RULE cannot see that, so "
                f"the exemption is recorded here rather than weakened there.")
            exempt.append(hit)
        else:
            hits.append(hit)
    return {
        "ok": not hits,
        "checked": True,
        "rule_names": names,
        "violations": hits,
        "barrier_internal": exempt,
        "counts": {"violations": len(hits),
                   "barrier_internal": len(exempt),
                   "by_rule": {n: sum(1 for h in hits if h["rule"] == n)
                               for n in names}},
    }


def certified_barriers_from_spec(circuit) -> dict[str, float]:
    """``{ref: certified_creepage_mm}`` for every barrier part that declares one.

    The input :func:`check_routed_isolation` needs, taken straight off SR-748's
    ``isolation_rating.creepage_mm``. A barrier with no declared figure is
    absent — the gate then holds it to the board rule, which is the right
    default: an undeclared certification is not a certification.
    """
    out: dict[str, float] = {}
    for p in getattr(circuit, "parts", []):
        rating = getattr(p, "isolation_rating", None)
        creepage = getattr(rating, "creepage_mm", None) if rating else None
        if creepage:
            out[p.ref] = float(creepage)
    return out


def probe_creepage_enforced(cli=None, workdir=None) -> bool:
    """Does THIS ``kicad-cli`` actually enforce a ``creepage`` constraint?

    SR-769's lesson, reused rather than re-learned: a generator that trusts an
    unenforcing oracle writes rules into a void and every check passes. Builds
    the same two-track toy SR-750's oracle uses — two 30 mm tracks 2 mm apart
    with an 8 mm creepage rule between their net classes — and reports whether
    a ``creepage`` violation comes back. Cheap; call it before treating a clean
    :func:`check_routed_isolation` as evidence.
    """
    import shutil
    import tempfile

    from silkrein.core.cli import KiCadCli
    from silkrein.core.run_report import read_report
    cli = cli or KiCadCli()
    # SR-867: a caller-supplied ``workdir`` is theirs (pass one to keep the probe
    # board + DRC report for inspection); the fallback is ours and goes away
    # with the verdict, which is the only thing this returns.
    own_tmp = workdir is None
    d = Path(workdir) if workdir else Path(tempfile.mkdtemp(
        prefix="kicad_mcp_creepage_probe_"))
    d.mkdir(parents=True, exist_ok=True)
    pcb = d / "creepage_probe.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb\n\t(version 20241229)\n\t(generator "kicad_mcp")\n'
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
        '\t(net 0 "")\n\t(net 1 "PROBE_A")\n\t(net 2 "PROBE_B")\n'
        '\t(gr_rect (start 88 38) (end 132 72) (stroke (width 0.1) '
        '(type solid)) (layer "Edge.Cuts"))\n'
        '\t(segment (start 95 50) (end 125 50) (width 0.5) (layer "F.Cu") (net 1))\n'
        '\t(segment (start 95 52) (end 125 52) (width 0.5) (layer "F.Cu") (net 2))\n)\n')
    pcb.with_suffix(".kicad_dru").write_text(
        "(version 1)\n"
        '(rule "iso_creepage_PROBE"\n'
        "\t(condition \"(A.NetClass == 'ISO_A' && B.NetClass == 'ISO_B') || "
        "(A.NetClass == 'ISO_B' && B.NetClass == 'ISO_A')\")\n"
        "\t(constraint creepage (min 8mm)))\n")
    import json
    default = {"name": "Default", "clearance": 0.2, "track_width": 0.25,
               "via_diameter": 0.6, "via_drill": 0.3}
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "meta": {"filename": "creepage_probe.kicad_pro", "version": 3},
        "board": {"design_settings": {}}, "boards": [],
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "net_settings": {
            "meta": {"version": 4},
            "classes": [default,
                        {**default, "name": "ISO_A", "priority": 1},
                        {**default, "name": "ISO_B", "priority": 1}],
            "netclass_patterns": [{"pattern": "PROBE_A", "netclass": "ISO_A"},
                                  {"pattern": "PROBE_B", "netclass": "ISO_B"}],
            "netclass_assignments": None, "net_colors": None},
        "sheets": [["00000000-0000-0000-0000-000000000001", "Root"]],
        "schematic": {"legacy_lib_dir": "", "legacy_lib_list": []},
        "text_variables": {}}, indent=2) + "\n")
    try:
        res = cli.drc(pcb, report_path=d / "probe.drc.json",
                      schematic_parity=False, rules_from=pcb)
        report = read_report(res)
        return report is not None and any(v.get("type") == "creepage"
                                          for v in report.get("violations") or [])
    finally:
        if own_tmp:
            shutil.rmtree(d, ignore_errors=True)


__all__ = [
    "IsolationClassRule",
    "IsolationDsnError",
    "check_routed_isolation",
    "isolation_class_rules",
    "isolation_rule_names",
    "isolation_rules_from_project",
    "parse_dsn_class_clearances",
    "parse_dsn_class_nets",
    "probe_creepage_enforced",
    "router_clearance_mm",
    "verify_isolation_dsn",
]
