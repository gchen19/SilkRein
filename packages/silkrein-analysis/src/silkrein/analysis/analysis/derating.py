"""Component derating / worst-case margin pass (SR-764).

``check_pin_voltage_tolerance`` (Phase 13b) checks *interconnect* levels — is
this net's driver legal for that pin. Nothing checked whether each **component**
is operated inside its own ratings with margin. That is the classic
silently-wrong-until-temperature failure class, and the artifact a design review
(or an IEC 60601 single-fault analysis, which starts from component ratings)
actually reads.

Four checks, over the parsed :class:`~kicad_mcp.authoring.pcb_writer.CircuitSpec`
plus each part's declared :class:`~kicad_mcp.authoring.ratings.PartRatings`:

``voltage``
    the rail a part sits on vs its rated working voltage, at the profile's
    derating factor. 5 V on a 6.3 V part passes plain (79 %) and fails an 80 %
    profile (limit 5.04 V) only just — which is the point: the margin is the
    finding, not the pass/fail bit alone.

``cap_dc_bias``
    a class-II ceramic (X5R/X7R/…) loses capacitance under DC bias, and a 10 µF
    0603 X5R at 80 % of rated voltage can measure ~3 µF. Decoupling and filter
    math that ignores this is silently wrong. Class-I (C0G/NP0) is stable and is
    reported as such, never flagged.

``resistor_power``
    V²/R across the resistor vs its rated power at the profile's factor. Needs
    the resistor's two nets to sit at known potentials; a divider tap is derived
    from the divider itself.

``divider_tolerance``
    worst-case output error of a feedback/reference divider from the two
    resistors' tolerances, so a rail whose worst case leaves the load's window is
    visible before it is built.

**Undeclared is never a pass.** A part the profile cannot assess — no ratings
block, or no rating for the check in question — lands in ``unassessed`` with the
reason. A clean report that got clean by having no data is the failure mode this
check exists to prevent, so the summary carries ``assessed`` and ``unassessed``
counts side by side and callers should read both.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from silkrein.analysis.analysis.annotate import infer_rail_voltage
from silkrein.core.authoring.ratings import CLASS_II_DIELECTRICS, PartRatings

# --- derating profiles ------------------------------------------------------


@dataclass(frozen=True)
class DeratingProfile:
    """How much of a rating a design is allowed to use.

    ``voltage_factor`` 0.8 means "never operate a part above 80 % of its rated
    voltage" — the common commercial-electronics number and the one MIL-HDBK-338
    style guidance lands near for ceramics. ``power_factor`` 0.5 is the usual
    resistor rule: a 1/16 W part is treated as 1/32 W, because the datasheet
    rating is at a reference temperature the board will not hold.

    ``cap_bias_warn_fraction`` is the DC-bias *working point* above which a
    class-II ceramic is flagged: at 0.5 (half rated volts) an X5R has typically
    already lost a large fraction of its nominal capacitance.
    """
    name: str = "commercial-80"
    voltage_factor: float = 0.8
    power_factor: float = 0.5
    current_factor: float = 0.8
    cap_bias_warn_fraction: float = 0.5


PROFILES: dict[str, DeratingProfile] = {
    "none": DeratingProfile(name="none", voltage_factor=1.0, power_factor=1.0,
                            current_factor=1.0, cap_bias_warn_fraction=1.0),
    "commercial-80": DeratingProfile(),
    "automotive-60": DeratingProfile(name="automotive-60", voltage_factor=0.6,
                                     power_factor=0.4, current_factor=0.6,
                                     cap_bias_warn_fraction=0.3),
}


# --- findings ---------------------------------------------------------------


@dataclass
class DeratingFinding:
    """One part × one check. ``margin`` is the headline number: the fraction of
    the derated limit still unused, so it sorts worst-first and stays comparable
    across checks with different units. Negative ⇒ over the limit."""
    ref: str
    check: str
    stress: float | None
    stress_unit: str
    rating: float | None
    derated_limit: float | None
    margin: float | None
    severity: str               # error | warning | ok | unassessed
    detail: str
    net: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DeratingReport:
    profile: str
    findings: list[DeratingFinding] = field(default_factory=list)
    unassessed: list[DeratingFinding] = field(default_factory=list)

    def to_dict(self) -> dict:
        errs = [f for f in self.findings if f.severity == "error"]
        warns = [f for f in self.findings if f.severity == "warning"]
        return {
            "profile": self.profile,
            "error_count": len(errs),
            "warning_count": len(warns),
            "assessed": len(self.findings),
            "unassessed_count": len(self.unassessed),
            # worst margin first; the un-scored (None) findings sort last.
            "findings": [f.to_dict() for f in sorted(
                self.findings,
                key=lambda f: (f.margin is None,
                               f.margin if f.margin is not None else 0.0))],
            "unassessed": [f.to_dict() for f in self.unassessed],
        }


# --- value parsing ----------------------------------------------------------

def parse_component_value(value: str) -> float | None:
    """``"10uF"`` → 1e-5, ``"4k7"`` → 4700.0, ``"1M"`` → 1e6, ``"1m"`` → 1e-3.

    The repo's one value reading (``component_values.parse``, SR-2615): the
    schematic convention, ``M`` mega and ``m`` milli. Returns ``None`` when
    the string is not a magnitude (a part number, ``"DNP"``, an IC value like
    ``"LMR33630"``) — the caller reports that as unassessed rather than
    guessing."""
    from silkrein.core.component_values import parse_value
    return parse_value(value) if isinstance(value, str) else None


_GROUND_NAMES = frozenset({"GND", "PGND", "AGND", "DGND", "SGND", "VSS",
                           "GNDA", "GNDD"})


def _net_voltage(net, extra: dict | None = None) -> float | None:
    """Nominal potential of a net, from its name (``+3V3`` → 3.3). Ground is 0.
    ``extra`` supplies potentials solved elsewhere (divider taps)."""
    name = getattr(net, "name", str(net))
    if getattr(net, "voltage_v", None) is not None:      # #702: declared beats named
        return net.voltage_v
    if extra and name in extra:
        return extra[name]
    if (name or "").upper().lstrip("+-") in _GROUND_NAMES:
        return 0.0
    return infer_rail_voltage(name)


def _resolve_divider_taps(circuit, nets_of) -> dict[str, float]:
    """``{tap_net_name: volts}`` for two-resistor dividers between two known
    rails. ``V_tap = V_lo + (V_hi - V_lo)·R_bot/(R_top + R_bot)``.

    Only unloaded two-resistor taps are solved. A tap with a third resistor, or
    with any other part on it, is left unknown: the divider equation no longer
    describes it and guessing would put a fabricated number into a margin
    report."""
    out: dict[str, float] = {}
    res = [p for p in circuit.parts if _is_resistor(p)]
    tap_users: dict[str, list] = {}
    for part in circuit.parts:
        for net in nets_of.get(part.ref, []):
            tap_users.setdefault(net.name, []).append(part.ref)

    for i, a in enumerate(res):
        for b in res[i + 1:]:
            a_nets = {n.name: n for n in nets_of.get(a.ref, [])}
            b_nets = {n.name: n for n in nets_of.get(b.ref, [])}
            shared = set(a_nets) & set(b_nets)
            if len(shared) != 1 or len(a_nets) != 2 or len(b_nets) != 2:
                continue
            tap = next(iter(shared))
            if _net_voltage(a_nets[tap]) is not None:
                continue                       # a named rail, not a tap
            if sorted(tap_users.get(tap, [])) != sorted([a.ref, b.ref]):
                continue                       # loaded tap — equation invalid
            far_a = next(n for k, n in a_nets.items() if k != tap)
            far_b = next(n for k, n in b_nets.items() if k != tap)
            va, vb = _net_voltage(far_a), _net_voltage(far_b)
            ra, rb = parse_component_value(a.value), parse_component_value(b.value)
            if None in (va, vb, ra, rb) or not ra or not rb:
                continue
            # a's far end is one rail, b's the other; the tap sits between them
            # in proportion to the resistance BELOW it (b's leg, toward vb).
            out[tap] = vb + (va - vb) * rb / (ra + rb)
    return out


def _is_capacitor(part) -> bool:
    return part.ref.upper().startswith("C")


def _is_resistor(part) -> bool:
    return part.ref.upper().startswith("R")


# --- the pass ---------------------------------------------------------------


def check_derating(circuit, *, profile: str | DeratingProfile = "commercial-80"
                   ) -> DeratingReport:
    """Run the derating / worst-case margin pass over ``circuit``.

    Returns a :class:`DeratingReport`; call ``.to_dict()`` for the MCP shape.
    Never raises on missing data — a part it cannot assess is reported, and the
    caller can tell an assessed pass from an unknown by the two counts."""
    prof = profile if isinstance(profile, DeratingProfile) else PROFILES[profile]
    rep = DeratingReport(profile=prof.name)

    nets_of: dict[str, list] = {}
    for net in circuit.nets:
        for node in net.nodes:
            ref = node[0] if isinstance(node, (list, tuple)) else None
            if ref:
                nets_of.setdefault(ref, []).append(net)

    # A divider TAP carries no rail name, so nothing infers its potential — and
    # without it each divider resistor touches one known net and one unknown,
    # which is an unknown stress, not zero. Solve the taps first so the divider
    # (the single most common derating failure: a 1/16 W part across 12 V) is
    # actually assessed instead of reported unassessed.
    extra_v = _resolve_divider_taps(circuit, nets_of)

    for part in circuit.parts:
        r: PartRatings | None = getattr(part, "ratings", None)
        pins = nets_of.get(part.ref, [])
        volts = [(_net_voltage(n, extra_v), n) for n in pins]
        known = [(v, n) for v, n in volts if v is not None]

        if r is None or r.is_empty():
            rep.unassessed.append(DeratingFinding(
                ref=part.ref, check="ratings", stress=None, stress_unit="",
                rating=None, derated_limit=None, margin=None,
                severity="unassessed",
                detail="no ratings block declared — add "
                       "parts[].ratings {voltage_v, power_w, tolerance_pct, "
                       "dielectric} to assess this part"))
            continue

        n_nets = len(pins)
        _check_voltage(rep, part, r, prof, known, n_nets)
        if _is_capacitor(part):
            _check_cap_dc_bias(rep, part, r, prof, known, n_nets)
        if _is_resistor(part):
            _check_resistor_power(rep, part, r, prof, known, n_nets)

    _check_divider_tolerance(rep, circuit, nets_of)
    return rep


def _applied_voltage(known, n_nets: int) -> tuple[float | None, str | None]:
    """The potential DIFFERENCE across a part: the span between the highest and
    lowest known net potential it touches. A cap from +12 V to GND sees 12 V;
    one from +12 V to +5 V sees 7 V, and calling that 12 V would report margin
    the part does not need.

    Returns ``None`` unless EVERY net the part touches has a known potential.
    One known net and one unknown is not a 0 V span — it is an unknown span, and
    reporting 0 would silently clear the exact case this pass exists to catch (a
    divider resistor between a rail and an unresolved tap read 0 mW)."""
    if len(known) < 2 or len(known) != n_nets:
        return None, None
    hi = max(known, key=lambda kv: kv[0])
    lo = min(known, key=lambda kv: kv[0])
    return hi[0] - lo[0], getattr(hi[1], "name", None)


def _check_voltage(rep, part, r, prof, known, n_nets) -> None:
    if r.voltage_v is None:
        rep.unassessed.append(DeratingFinding(
            ref=part.ref, check="voltage", stress=None, stress_unit="V",
            rating=None, derated_limit=None, margin=None, severity="unassessed",
            detail="no ratings.voltage_v declared"))
        return
    applied, net_name = _applied_voltage(known, n_nets)
    if applied is None:
        rep.unassessed.append(DeratingFinding(
            ref=part.ref, check="voltage", stress=None, stress_unit="V",
            rating=r.voltage_v, derated_limit=None, margin=None,
            severity="unassessed",
            detail="no net this part touches has an inferable potential "
                   "(name the rail +3V3 / +5V, or the part is signal-only)"))
        return
    limit = r.voltage_v * prof.voltage_factor
    margin = None if limit <= 0 else (limit - applied) / limit
    sev = "ok" if applied <= limit else (
        "error" if applied > r.voltage_v else "warning")
    rep.findings.append(DeratingFinding(
        ref=part.ref, check="voltage", stress=round(applied, 4),
        stress_unit="V", rating=r.voltage_v, derated_limit=round(limit, 4),
        margin=None if margin is None else round(margin, 4), severity=sev,
        net=net_name,
        detail=(f"{applied:g} V applied vs {r.voltage_v:g} V rated "
                f"(x {prof.voltage_factor:g} => {limit:g} V limit)"
                + ("" if sev == "ok" else
                   "; over RATED voltage" if sev == "error" else
                   "; inside the rating but over the derated limit"))))


def _check_cap_dc_bias(rep, part, r, prof, known, n_nets) -> None:
    if not r.dielectric:
        rep.unassessed.append(DeratingFinding(
            ref=part.ref, check="cap_dc_bias", stress=None, stress_unit="",
            rating=None, derated_limit=None, margin=None, severity="unassessed",
            detail="no ratings.dielectric declared — DC-bias loss cannot be "
                   "judged (a class-II X5R/X7R can lose most of its value; "
                   "a class-I C0G does not)"))
        return
    if r.dielectric not in CLASS_II_DIELECTRICS:
        rep.findings.append(DeratingFinding(
            ref=part.ref, check="cap_dc_bias", stress=None, stress_unit="",
            rating=None, derated_limit=None, margin=1.0, severity="ok",
            detail=f"class-I dielectric {r.dielectric} — stable under DC bias"))
        return
    if r.voltage_v is None:
        rep.unassessed.append(DeratingFinding(
            ref=part.ref, check="cap_dc_bias", stress=None, stress_unit="",
            rating=None, derated_limit=None, margin=None, severity="unassessed",
            detail=f"class-II {r.dielectric} but no ratings.voltage_v — "
                   f"the bias FRACTION is what drives the loss"))
        return
    applied, net_name = _applied_voltage(known, n_nets)
    if applied is None:
        rep.unassessed.append(DeratingFinding(
            ref=part.ref, check="cap_dc_bias", stress=None, stress_unit="",
            rating=r.voltage_v, derated_limit=None, margin=None,
            severity="unassessed",
            detail="no inferable potential across the cap"))
        return
    frac = applied / r.voltage_v
    warn_at = prof.cap_bias_warn_fraction
    margin = (warn_at - frac) / warn_at if warn_at > 0 else None
    sev = "ok" if frac <= warn_at else "warning"
    rep.findings.append(DeratingFinding(
        ref=part.ref, check="cap_dc_bias", stress=round(frac, 4),
        stress_unit="fraction of rated V", rating=1.0,
        derated_limit=warn_at, margin=None if margin is None else round(margin, 4),
        severity=sev, net=net_name,
        detail=(f"class-II {r.dielectric} biased to {frac:.0%} of its "
                f"{r.voltage_v:g} V rating"
                + ("" if sev == "ok" else
                   f" (> {warn_at:.0%}) — expect substantial capacitance loss; "
                   f"raise the voltage rating or the case size, or size the "
                   f"value for the BIASED capacitance"))))


def _check_resistor_power(rep, part, r, prof, known, n_nets) -> None:
    if r.power_w is None:
        rep.unassessed.append(DeratingFinding(
            ref=part.ref, check="resistor_power", stress=None, stress_unit="W",
            rating=None, derated_limit=None, margin=None, severity="unassessed",
            detail="no ratings.power_w declared"))
        return
    ohms = parse_component_value(part.value)
    applied, net_name = _applied_voltage(known, n_nets)
    if ohms is None or ohms <= 0 or applied is None:
        rep.unassessed.append(DeratingFinding(
            ref=part.ref, check="resistor_power", stress=None, stress_unit="W",
            rating=r.power_w, derated_limit=None, margin=None,
            severity="unassessed",
            detail=(f"value {part.value!r} is not a resistance"
                    if ohms is None or ohms <= 0 else
                    "no inferable potential across the resistor")))
        return
    watts = applied * applied / ohms
    limit = r.power_w * prof.power_factor
    margin = None if limit <= 0 else (limit - watts) / limit
    sev = "ok" if watts <= limit else ("error" if watts > r.power_w else "warning")
    rep.findings.append(DeratingFinding(
        ref=part.ref, check="resistor_power", stress=round(watts, 6),
        stress_unit="W", rating=r.power_w, derated_limit=round(limit, 6),
        margin=None if margin is None else round(margin, 4), severity=sev,
        net=net_name,
        detail=(f"{applied:g} V across {ohms:g} Ω ⇒ {watts * 1e3:.1f} mW vs "
                f"{r.power_w * 1e3:.1f} mW rated "
                f"(x {prof.power_factor:g} => {limit * 1e3:.1f} mW limit)"
                + ("" if sev == "ok" else
                   "; over the RATED power" if sev == "error" else
                   "; inside the rating but over the derated limit"))))


def _check_divider_tolerance(rep, circuit, nets_of) -> None:
    """Worst-case divider ratio error from the two resistors' tolerances.

    A divider is two resistors sharing exactly one net (the tap) where that tap
    is not a supply rail, and whose other ends sit at two different known
    potentials. The worst case is R_top at +tol with R_bot at -tol (and the
    mirror): the ratio error those two give is the rail error the load sees."""
    res = [p for p in circuit.parts if _is_resistor(p)]
    by_ref_nets = {p.ref: nets_of.get(p.ref, []) for p in res}
    seen: set[tuple[str, str]] = set()
    for i, top in enumerate(res):
        for bot in res[i + 1:]:
            shared = {n.name for n in by_ref_nets[top.ref]} & \
                     {n.name for n in by_ref_nets[bot.ref]}
            if len(shared) != 1:
                continue
            tap = next(iter(shared))
            stated = any(n.name == tap and getattr(n, "voltage_v", None) is not None
                         for n in by_ref_nets[top.ref])
            if stated or _net_voltage_by_name(tap) is not None:
                continue        # a named or declared rail, not a divider tap
            key = tuple(sorted((top.ref, bot.ref)))
            if key in seen:
                continue
            seen.add(key)
            rt = getattr(top, "ratings", None)
            rb = getattr(bot, "ratings", None)
            tol_t = rt.tolerance_pct if rt else None
            tol_b = rb.tolerance_pct if rb else None
            ot, ob = (parse_component_value(top.value),
                      parse_component_value(bot.value))
            if None in (tol_t, tol_b, ot, ob) or not ot or not ob:
                rep.unassessed.append(DeratingFinding(
                    ref=f"{top.ref}/{bot.ref}", check="divider_tolerance",
                    stress=None, stress_unit="%", rating=None,
                    derated_limit=None, margin=None, severity="unassessed",
                    net=tap,
                    detail=f"divider on tap {tap!r} needs ratings.tolerance_pct and "
                           "a numeric resistance on BOTH resistors"))
                continue
            nominal = ob / (ot + ob)
            # worst case: the ratio is monotone in R_bot/R_top, so the extremes
            # are (bot high, top low) and (bot low, top high).
            hi = (ob * (1 + tol_b / 100)) / (ob * (1 + tol_b / 100)
                                             + ot * (1 - tol_t / 100))
            lo = (ob * (1 - tol_b / 100)) / (ob * (1 - tol_b / 100)
                                             + ot * (1 + tol_t / 100))
            err = max(abs(hi - nominal), abs(nominal - lo)) / nominal
            rep.findings.append(DeratingFinding(
                ref=f"{top.ref}/{bot.ref}", check="divider_tolerance",
                stress=round(err * 100, 4), stress_unit="%",
                rating=None, derated_limit=None, margin=None, severity="ok",
                net=tap,
                detail=(f"tap {tap}: nominal ratio {nominal:.4f}, worst case "
                        f"{lo:.4f}..{hi:.4f} ⇒ ±{err * 100:.2f}% output error "
                        f"from ±{tol_t:g}%/±{tol_b:g}% resistors (add the "
                        f"reference tolerance for the full rail budget)")))


def _net_voltage_by_name(name: str) -> float | None:
    if (name or "").upper().lstrip("+-") in {
            "GND", "PGND", "AGND", "DGND", "SGND", "VSS"}:
        return 0.0
    return infer_rail_voltage(name)


__all__ = [
    "PROFILES",
    "DeratingFinding",
    "DeratingProfile",
    "DeratingReport",
    "check_derating",
    "parse_component_value",
]
