"""Parts-count reliability estimate (SR-2592) — OPTIONAL, never a gate.

``estimate_reliability`` sums ``N * lambda_g * pi_Q`` over the bill of
materials per MIL-HDBK-217F Notice 2 Appendix A (the tables and their
provenance live in :mod:`.reliability_tables`). It is a bid-stage ballpark:
the handbook says so on page A-1, and the result repeats it in
``not_modelled``.

Three rules shape the output:

**No invented failure rate.** A part gets a handbook number only when its
generic row can be read off the netlist (a chip resistor, an SMD ceramic, an
LED, a push-button). An IC's row is chosen by gate / transistor count, which
no netlist carries — so every IC is ``unrated`` until the caller declares its
row (``part_categories`` or a ``Reliability_Category`` property) or supplies a
manufacturer FIT rate. A made-up lambda is worse than none.

**Unrated is never silent.** Each unrated part is named with the reason, the
verdict becomes ``incomplete``, and the totals are labelled for what they then
are: a LOWER bound on lambda, an UPPER bound on MTBF.

**A manufacturer number beats a handbook number.** ``lambda_overrides`` takes
a per-part FIT (or FPMH) with a mandatory ``source``; the part's row says
``source_kind: "override"`` and quotes it. No quality factor is applied to an
override — a FIT rate from a manufacturer's reliability report already is the
part as built.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path

from silkroute.analysis.analysis.connector_protection import (
    _is_dnp,
    _library,
    _passive_kind,
    _prefix,
    _prop,
    _protection,
    _symbol,
    _text,
)
from silkroute.analysis.analysis.reliability_tables import (
    ENVIRONMENTS,
    ENVIRONMENTS_NOT_VENDORED,
    GENERIC,
    QUALITY,
    QUALITY_PRESETS,
    QUALITY_SOURCE,
    STANDARD,
)

NOT_MODELLED: tuple[str, ...] = (
    ("Electrical and thermal stress. Parts count uses the handbook's default "
     "stresses and temperatures for the environment; it does not read this "
     "design's voltages, powers or junction temperatures. The stress ratios "
     "check_derating_tool computes are NOT applied: scaling a generic rate by "
     "them would be an invention — the handbook's part-stress method "
     "(sections 5-23) is a different model per part type and is not "
     "implemented here."),
    ("The circuit board and its solder joints (Appendix A sections 16 and 17 "
     "are not vendored): the total is the components, not the assembly."),
    ("Redundancy and architecture. The sum is a series model: every part "
     "failure is counted as a board failure."),
    ("Wear-out, infant mortality, software, ESD/overstress events, handling, "
     "and anything that is not a constant random failure rate."),
    ("Modern parts. The handbook dates from 1995 and is known to be "
     "pessimistic for current commercial ICs and passives; use the result to "
     "compare designs and rank contributors, not as a field-return forecast."),
)

# refdes prefixes that are drawn on the schematic but are not components.
_NOT_A_PART = {"TP": "test point", "H": "mounting hole", "MH": "mounting hole",
               "FID": "fiducial", "NT": "net tie", "LOGO": "graphic",
               "G": "graphic", "JP": "solder jumper", "SJ": "solder jumper"}

_SMD_RE = re.compile(r"_SMD\b|_SMD:|\b[RCL]_?(01005|0201|0402|0603|0805|1206|"
                     r"1210|1812|2010|2512)\b|_\d{4}_\d{4}Metric", re.IGNORECASE)
_SCHOTTKY_RE = re.compile(r"schottky|\bMBR[A-Z]?\d|\bBAT\d\d|\bSS[1-5]\d\b|"
                          r"\bB[1-5]\d0\b|\bPMEG", re.IGNORECASE)
_SWITCHING_RE = re.compile(r"\b1N4148|\b1N914|\bBAS(16|21|316)\b|\bBAV\d\d|"
                           r"switching diode|small.signal", re.IGNORECASE)
_RECTIFIER_RE = re.compile(r"\b1N400\d|\b1N540\d|\bS[1-3][A-M]\b|rectifier",
                           re.IGNORECASE)
_ZENER_RE = re.compile(r"zener|\bBZ[XTV]\d|\bMMSZ|\b1N47\d\d|\b1N52\d\d",
                       re.IGNORECASE)
_FET_RE = re.compile(r"Transistor_FET|MOSFET|\bJFET\b|[NP]MOS|\bQ_[NP]MOS|"
                     r"\bQ_[NP]JFET", re.IGNORECASE)
_BJT_RE = re.compile(r"Transistor_BJT|\bNPN\b|\bPNP\b|\bQ_NPN|\bQ_PNP|\bBJT\b",
                     re.IGNORECASE)
_TANTALUM_RE = re.compile(r"tantal|\bCP_Tantalum|_Tantalum", re.IGNORECASE)
_ALUMINUM_RE = re.compile(r"alumin|electrolytic|\bCP_Elec|\bCP_Radial|"
                          r"\bC_Polarized.*Elec", re.IGNORECASE)
_POLARIZED_RE = re.compile(r"\bCP\b|C_Polarized|\bCP_", re.IGNORECASE)
_COAX_RE = re.compile(r"Connector_Coaxial|\bSMA\b|\bU\.?FL\b|\bMMCX\b|\bBNC\b|"
                      r"\bTNC\b|coax", re.IGNORECASE)
_TELEPHONE_RE = re.compile(r"\bRJ\d\d|8P8C|6P[46]C|modular jack", re.IGNORECASE)


def _unrated(part_class: str, reason: str) -> dict:
    return {"category": None, "part_class": part_class, "basis": None,
            "assumed": False, "reason": reason}


def _rated(category: str, part_class: str, basis: str,
           assumed: bool = False) -> dict:
    return {"category": category, "part_class": part_class, "basis": basis,
            "assumed": assumed, "reason": None}


def _classify_capacitor(comp: dict, text: str) -> dict:
    smd = bool(_SMD_RE.search(str(comp.get("footprint") or "")))
    if _TANTALUM_RE.search(text):
        return _rated("capacitor_tantalum_chip" if smd
                      else "capacitor_tantalum_solid", "capacitor",
                      "tantalum named in symbol / footprint / description")
    if _ALUMINUM_RE.search(text):
        return _rated("capacitor_aluminum_electrolytic", "capacitor",
                      "aluminum electrolytic named in symbol / footprint")
    if _POLARIZED_RE.search(_symbol(comp)):
        return _unrated("capacitor", "polarized capacitor whose technology "
                        "(tantalum / aluminum) is not named — declare "
                        "part_categories")
    if smd:
        return _rated("capacitor_ceramic_chip", "capacitor",
                      "unpolarized SMD chip capacitor: taken as ceramic chip",
                      assumed=True)
    return _unrated("capacitor", "dielectric cannot be read from the netlist "
                    "(not an SMD chip, no technology named) — declare "
                    "part_categories")


def _classify_resistor(comp: dict, text: str) -> dict:
    sym = _symbol(comp)
    if re.search(r"thermistor|\bNTC\b|\bPTC\b", text, re.IGNORECASE):
        return _rated("thermistor", "resistor", "thermistor named in symbol")
    if re.search(r"potentiometer|R_Pot|trimmer|variable", sym, re.IGNORECASE):
        return _unrated("resistor", "variable resistor: construction "
                        "(wirewound / cermet) not in the netlist — declare "
                        "part_categories")
    if re.search(r"R_Pack|R_Network|resistor (array|network)", text,
                 re.IGNORECASE):
        return _rated("resistor_network", "resistor",
                      "resistor array named in symbol")
    if _SMD_RE.search(str(comp.get("footprint") or "")):
        return _rated("resistor_film_chip", "resistor",
                      "SMD chip resistor: taken as film chip", assumed=True)
    return _rated("resistor_film", "resistor",
                  "fixed resistor, construction not named: taken as film "
                  "(composition and wirewound have their own rows)",
                  assumed=True)


_DIODE_ROWS: tuple[tuple[re.Pattern, str, str], ...] = (
    (_ZENER_RE, "diode_zener_reference", "Zener named"),
    (_SCHOTTKY_RE, "diode_power_rectifier_schottky",
     "Schottky named in symbol / value / description"),
    (_SWITCHING_RE, "diode_switching", "switching diode named"),
    (_RECTIFIER_RE, "diode_power_rectifier_schottky",
     "rectifier named in value / description"),
)


def _classify_diode(comp: dict, text: str, pin_count: int) -> dict:
    sym = _symbol(comp)
    if re.search(r"\bLED\b|^LED", f"{sym} {_library(comp)}", re.IGNORECASE):
        return _rated("led", "led", "LED symbol")
    prot = _protection(comp, pin_count)
    if prot and prot[0] in ("tvs", "esd_array", "varistor"):
        return _rated("diode_tvs_varistor", "diode",
                      f"protection part ({prot[0]}, recognised by {prot[1]})")
    for pattern, category, basis in _DIODE_ROWS:
        if pattern.search(text):
            return _rated(category, "diode", basis)
    return _rated("diode_general_purpose", "diode",
                  "diode of no named type: the handbook's 'general purpose "
                  "analog' row", assumed=True)


def _classify_connector(comp: dict, text: str) -> dict:
    if _COAX_RE.search(text):
        return _rated("connector_rf_coaxial", "connector", "coaxial named")
    if _TELEPHONE_RE.search(text):
        return _rated("connector_telephone", "connector",
                      "modular (RJ) jack named")
    if re.search(r"card.?edge|edge.?conn|\bPCIe?\b|\bM\.2\b", text,
                 re.IGNORECASE):
        return _rated("connector_card_edge", "connector", "card edge named")
    return _rated("connector_rectangular", "connector",
                  "board connector of no listed special shape: the "
                  "handbook's 'rectangular' row at its default mating "
                  "cycles", assumed=True)


def _classify_switch(text: str) -> dict:
    if re.search(r"SW_Push|push.?button|tact", text, re.IGNORECASE):
        return _rated("switch_pushbutton", "switch", "push-button named")
    if re.search(r"SW_DIP|DIP.?switch", text, re.IGNORECASE):
        return _rated("switch_dip", "switch", "DIP switch named")
    return _unrated("switch", "switch type (toggle / rocker / rotary / "
                    "slide) not named — declare part_categories")


def _classify_relay(text: str) -> dict:
    if re.search(r"solid.?state|Relay_SolidState", text, re.IGNORECASE):
        return _rated("relay_solid_state", "relay", "solid-state relay")
    return _rated("relay_general_purpose", "relay",
                  "electromechanical relay: the 'general purpose' row",
                  assumed=True)


def _excluded(comp: dict, pre: str) -> dict | None:
    """A part that is drawn but is not a populated component."""
    sym, lib = _symbol(comp), _library(comp)
    reason = None
    if _is_dnp(comp):
        reason = "DNP — not populated"
    elif (pre in _NOT_A_PART or sym.lower().startswith(
            ("testpoint", "mountinghole", "fiducial", "nettie", "solderjumper"))
            or lib.lower() in ("mechanical", "graphic")):
        reason = f"not a component ({_NOT_A_PART.get(pre) or sym})"
    if reason is None:
        return None
    return {"category": None, "part_class": "excluded", "basis": None,
            "assumed": False, "reason": reason}


def _classify_passive(comp: dict, pre: str, text: str) -> dict | None:
    passive = _passive_kind(comp)
    if passive == "R" or (passive is None and pre in ("R", "RN", "RV", "TH")):
        return _classify_resistor(comp, text)
    if passive == "C":
        return _classify_capacitor(comp, text)
    if passive == "L":
        return _rated("inductor_fixed", "inductor", "fixed inductor / choke")
    if passive == "FB":
        return _rated("inductor_fixed", "inductor",
                      "ferrite bead: taken as the 'fixed inductor or choke' "
                      "row (the handbook has no bead row)", assumed=True)
    if passive == "F":
        return _rated("fuse", "fuse", "fuse symbol / refdes")
    return None


def _classify_semiconductor(comp: dict, pre: str, text: str,
                            pin_count: int) -> dict | None:
    if pre in ("D", "LED", "CR", "Z", "ZD", "TVS") or \
            _library(comp) in ("Diode", "LED"):
        return _classify_diode(comp, text, pin_count)
    if pre not in ("Q", "T", "M"):
        return None
    if _FET_RE.search(text):
        return _rated("transistor_fet", "transistor",
                      "FET named in library / symbol")
    if _BJT_RE.search(text):
        return _rated("transistor_bjt", "transistor",
                      "bipolar transistor named: the low-power row (a power "
                      "device needs part_categories)", assumed=True)
    if pre == "Q":
        return _unrated("transistor", "transistor technology (BJT / FET) not "
                        "named — declare part_categories")
    return None


def _classify_electromechanical(comp: dict, pre: str,
                                text: str) -> dict | None:
    sym, lib = _symbol(comp), _library(comp)
    if pre in ("Y", "XTAL") or re.match(r"Crystal(_|$)", sym):
        return _rated("crystal", "crystal", "quartz crystal symbol / refdes")
    if pre in ("SW", "S", "BTN") or lib == "Switch":
        return _classify_switch(text)
    if pre in ("K", "RL", "RLY") or lib.startswith("Relay"):
        return _classify_relay(text)
    if pre in ("J", "P", "CN", "CON", "X") or \
            lib.lower().startswith("connector"):
        return _classify_connector(comp, text)
    return None


def _classify_undeclarable(comp: dict, pre: str) -> dict:
    """What is left: parts whose row the netlist cannot choose."""
    if pre in ("T", "TR"):
        return _unrated("transformer", "transformer type (switching / flyback "
                        "/ power / RF) not named — declare part_categories")
    if pre in ("U", "IC"):
        return _unrated("ic", "an IC's generic row is chosen by gate / "
                        "transistor count, which the netlist does not carry "
                        "— declare part_categories or a manufacturer FIT in "
                        "lambda_overrides")
    return _unrated("other", f"no generic row is mapped for refdes prefix "
                    f"{pre!r} / symbol {comp.get('lib_id')!r}")


def classify_part(comp: dict, pin_count: int = 0) -> dict:
    """Which Appendix A generic row a component belongs to, and why.

    Returns ``{category, part_class, basis, assumed, reason}``. ``category``
    is a key of :data:`.reliability_tables.GENERIC` or ``None`` (unrated —
    ``reason`` says what is missing). ``assumed`` marks a row chosen by a
    stated default rather than by something the netlist names. A part that is
    not a component at all (test point, fiducial) or is not populated has
    ``part_class`` ``"excluded"``.
    """
    pre = _prefix(str(comp.get("ref") or ""))
    text = _text(comp)
    return (_excluded(comp, pre)
            or _classify_passive(comp, pre, text)
            or _classify_semiconductor(comp, pre, text, pin_count)
            or _classify_electromechanical(comp, pre, text)
            or _classify_undeclarable(comp, pre))


_CLASS_OF_FAMILY = {
    "microcircuit": "ic", "resistor": "resistor", "capacitor": "capacitor",
    "inductive": "inductor", "relay_mechanical": "relay",
    "relay_solid_state": "relay", "switch": "switch", "connector": "connector",
    "socket": "connector", "crystal": "crystal", "filter": "other",
    "fuse": "fuse",
}


def _class_of_category(category: str, fallback: str) -> str:
    row = GENERIC[category]
    if row["family"] == "discrete":
        if category == "led":
            return "led"
        return "transistor" if category.startswith(
            ("transistor", "thyristor")) else (
            "ic" if category == "opto_isolator" else "diode")
    if category.startswith("transformer"):
        return "transformer"
    return _CLASS_OF_FAMILY.get(row["family"], fallback)


def _pin_counts(graph) -> dict[str, int]:
    out: dict[str, int] = {}
    for (ref, _pin) in graph.pin_to_net:
        out[ref] = out.get(ref, 0) + 1
    return out


def _natural(ref: str):
    m = re.match(r"([A-Za-z_]*)(\d*)(.*)", ref)
    return (m.group(1), int(m.group(2) or 0), m.group(3))


class ReliabilityInputError(ValueError):
    """An input the estimate cannot honour. A wrong input must not come back
    as a number, so these are raised, never defaulted."""


def _override_fpmh(ref: str, ov) -> tuple[float, str]:
    """``(lambda in FPMH, source)`` from one ``lambda_overrides`` entry."""
    msg = None
    given = [k for k in ("fit", "fpmh") if isinstance(ov, dict)
             and ov.get(k) is not None]
    if not isinstance(ov, dict):
        msg = (f"lambda_overrides[{ref!r}] must be an object "
               f"{{fit | fpmh, source}}")
    elif not str(ov.get("source") or "").strip():
        msg = (f"lambda_overrides[{ref!r}] has no 'source' — say where the "
               f"number comes from (manufacturer reliability report, test, …)")
    elif len(given) != 1:
        msg = (f"lambda_overrides[{ref!r}] needs exactly one of 'fit' or "
               f"'fpmh'")
    elif float(ov[given[0]]) < 0:
        msg = f"lambda_overrides[{ref!r}] is negative"
    if msg:
        raise ReliabilityInputError(msg)
    value = float(ov[given[0]])
    return ((value / 1000.0 if given[0] == "fit" else value),
            str(ov["source"]).strip())


def _resolve_quality(quality: str, by_family: dict | None) -> dict[str, str]:
    if quality not in QUALITY_PRESETS:
        msg = (f"unknown quality {quality!r}; expected one of "
               f"{sorted(QUALITY_PRESETS)}")
        raise ReliabilityInputError(msg)
    levels = dict(QUALITY_PRESETS[quality])
    for family, level in (by_family or {}).items():
        msg = None
        if family not in QUALITY:
            msg = (f"quality_by_family: unknown family {family!r}; expected "
                   f"one of {sorted(QUALITY)}")
        elif level not in QUALITY[family]:
            msg = (f"quality_by_family[{family!r}]: unknown level {level!r}; "
                   f"expected one of {sorted(QUALITY[family])}")
        if msg:
            raise ReliabilityInputError(msg)
        levels[family] = level
    return levels


def _resolve_environment(environment: str) -> str:
    env = str(environment).upper()
    if env not in ENVIRONMENTS:
        extra = (" — tabulated in Appendix A but not vendored here"
                 if env in ENVIRONMENTS_NOT_VENDORED else "")
        msg = (f"environment {environment!r} is not available{extra}; "
               f"available: {sorted(ENVIRONMENTS)}")
        raise ReliabilityInputError(msg)
    return env


def check_declarations(graph, part_categories: dict,
                       lambda_overrides: dict | None = None) -> None:
    """Refuse a declaration that names an unknown category or a part that is
    not in the design — a typo must not silently rate nothing."""
    msg = None
    stray = sorted((set(part_categories) | set(lambda_overrides or {}))
                   - set(graph.components))
    bad = {r: c for r, c in part_categories.items() if c not in GENERIC}
    if bad:
        ref, cat = next(iter(sorted(bad.items())))
        msg = (f"part_categories[{ref!r}]: unknown category {cat!r}; see the "
               f"result's 'categories' list")
    elif stray:
        msg = (f"part_categories / lambda_overrides name parts that are not "
               f"in the design: {stray}")
    if msg:
        raise ReliabilityInputError(msg)


def declared_category(comp: dict, part_categories: dict) -> tuple[str | None, str]:
    """``(category, declared_by)`` for a part whose row the caller named."""
    ref = comp.get("ref")
    if ref in part_categories:
        return part_categories[ref], "part_categories"
    prop = _prop(comp, "Reliability_Category")
    if prop and prop not in GENERIC:
        msg = f"{ref}: Reliability_Category {prop!r} is not a known category"
        raise ReliabilityInputError(msg)
    return prop, "Reliability_Category property"


def _sig(x: float, digits: int = 9) -> float:
    return float(f"{x:.{digits}g}")


def _rate_part(comp: dict, pin_count: int, env: str, levels: dict,
               part_categories: dict, lambda_overrides: dict) -> tuple[str, dict]:
    """``(bucket, row)`` for one component: ``rated`` | ``unrated`` |
    ``excluded``."""
    ref = comp["ref"]
    cls = classify_part(comp, pin_count)
    declared, declared_by = declared_category(comp, part_categories)
    base = {"ref": ref, "value": comp.get("value"), "lib_id": comp.get("lib_id")}
    if ref in lambda_overrides:
        lam, source = _override_fpmh(ref, lambda_overrides[ref])
        return "rated", {
            **base, "category": declared or cls["category"],
            "part_class": cls["part_class"], "source_kind": "override",
            "source": source, "lambda_g_fpmh": None, "pi_q": None,
            "quality_level": None, "lambda_fpmh": _sig(lam),
            "basis": "per-part override (no quality factor applied)",
            "assumed": False}
    if cls["part_class"] == "excluded" and not declared:
        return "excluded", {**base, "reason": cls["reason"]}
    category = declared or cls["category"]
    if category is None:
        return "unrated", {**base, "part_class": cls["part_class"],
                           "reason": cls["reason"]}
    row = GENERIC[category]
    level = levels[row["family"]]
    pi_q = QUALITY[row["family"]][level]
    return "rated", {
        **base, "category": category,
        "part_class": _class_of_category(category, cls["part_class"]),
        "source_kind": "handbook",
        "source": (f"{STANDARD['name']} Appendix A page {row['page']}, "
                   f"section {row['section']}: {row['label']}"),
        "lambda_g_fpmh": row["lambda_g"][env], "pi_q": pi_q,
        "quality_level": level,
        "lambda_fpmh": _sig(row["lambda_g"][env] * pi_q),
        "basis": f"declared ({declared_by})" if declared else cls["basis"],
        "assumed": False if declared else cls["assumed"]}


def _by_category(parts: list[dict], total: float) -> list[dict]:
    groups: dict[tuple, dict] = {}
    for p in parts:
        g = groups.setdefault((p["source_kind"], p["category"], p["pi_q"]), {
            "category": p["category"], "source_kind": p["source_kind"],
            "quantity": 0, "lambda_g_fpmh": p["lambda_g_fpmh"],
            "pi_q": p["pi_q"], "lambda_fpmh": 0.0, "refs": []})
        g["quantity"] += 1
        g["lambda_fpmh"] += p["lambda_fpmh"]
        g["refs"].append(p["ref"])
    out = sorted(groups.values(), key=lambda g: -g["lambda_fpmh"])
    for g in out:
        g["lambda_fpmh"] = _sig(g["lambda_fpmh"])
        g["share"] = round(g["lambda_fpmh"] / total, 4) if total else None
    return out


def _verdict_and_summary(parts: list[dict], unrated: list[dict], total: float,
                         env: str, quality: str) -> tuple[str, str]:
    rated = len(parts)
    if rated == 0:
        return "no_rated_parts", ("No part could be rated; no failure rate is "
                                  "reported.")
    lam_txt = f"{_sig(total, 4):g} FPMH ({_sig(total * 1000, 4):g} FIT)"
    mtbf_txt = f"{1e6 / total:,.0f} h" if total > 0 else "undefined"
    if not unrated:
        return "complete", (
            f"{rated} parts rated, lambda = {lam_txt}, MTBF = {mtbf_txt} "
            f"({env}, {quality}); parts count only — no stress, no board, no "
            f"solder joints.")
    names = ", ".join(u["ref"] for u in unrated[:12]) + (
        ", …" if len(unrated) > 12 else "")
    return "incomplete", (
        f"INCOMPLETE: {len(unrated)} of {rated + len(unrated)} parts are "
        f"unrated ({names}). lambda >= {lam_txt} and MTBF <= {mtbf_txt} for "
        f"the {rated} rated parts only ({env}, {quality}).")


def estimate_reliability(
    graph,
    *,
    environment: str = "GB",
    quality: str = "commercial",
    quality_by_family: dict | None = None,
    part_categories: dict | None = None,
    lambda_overrides: dict | None = None,
    top_n: int = 10,
) -> dict:
    """Parts-count failure rate of the components in ``graph``.

    ``graph`` is a :class:`~kicad_mcp.analysis.graph.NetGraph`. Raises
    :class:`ReliabilityInputError` (a ``ValueError``) on an input it cannot
    honour: an environment that is not vendored, an unknown category, an
    override without a source.
    """
    env = _resolve_environment(environment)
    levels = _resolve_quality(quality, quality_by_family)
    part_categories = dict(part_categories or {})
    lambda_overrides = dict(lambda_overrides or {})
    check_declarations(graph, part_categories, lambda_overrides)

    pins = _pin_counts(graph)
    buckets: dict[str, list[dict]] = {"rated": [], "unrated": [], "excluded": []}
    for ref in sorted(graph.components, key=_natural):
        comp = {**graph.components[ref], "ref": ref}
        bucket, row = _rate_part(comp, pins.get(ref, 0), env, levels,
                                 part_categories, lambda_overrides)
        buckets[bucket].append(row)
    parts, unrated, excluded = (buckets["rated"], buckets["unrated"],
                                buckets["excluded"])
    total = sum(p["lambda_fpmh"] for p in parts)
    rated = len(parts)
    mtbf = (1e6 / total) if total > 0 else None
    verdict, summary = _verdict_and_summary(parts, unrated, total, env, quality)
    top = sorted(parts, key=lambda p: (-p["lambda_fpmh"], _natural(p["ref"])))
    return {
        "ok": True,
        "verdict": verdict,
        "summary": summary,
        "complete": not unrated,
        "optional": True,
        "standard": dict(STANDARD),
        "environment": {"code": env, "description": ENVIRONMENTS[env]},
        "quality": {"preset": quality, "levels": levels,
                    "sources": dict(QUALITY_SOURCE)},
        "lambda_fpmh": _sig(total) if rated else None,
        "lambda_fit": _sig(total * 1000) if rated else None,
        "mtbf_hours": round(mtbf, 1) if mtbf else None,
        "mtbf_years": round(mtbf / 8760.0, 2) if mtbf else None,
        "lambda_is_lower_bound": bool(unrated),
        "mtbf_is_upper_bound": bool(unrated),
        "counts": {"rated": rated, "unrated": len(unrated),
                   "excluded": len(excluded),
                   "overridden": sum(p["source_kind"] == "override"
                                     for p in parts),
                   "assumed": sum(bool(p["assumed"]) for p in parts)},
        "top_contributors": [{
            "ref": p["ref"], "value": p["value"], "category": p["category"],
            "lambda_fpmh": p["lambda_fpmh"], "source_kind": p["source_kind"],
            "share": round(p["lambda_fpmh"] / total, 4) if total else None,
        } for p in top[:max(0, int(top_n))]],
        "by_category": _by_category(parts, total),
        "parts": parts,
        "unrated": unrated,
        "excluded": excluded,
        "not_modelled": list(NOT_MODELLED),
        "categories": sorted(GENERIC),
    }


# --- evidence artifacts ------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_artifacts(out_dir: str | Path, stem: str, payload: dict,
                    rows: list[dict], columns: list[str]) -> dict:
    """Write ``<stem>.json`` (the whole result) and ``<stem>.csv`` (``rows``)
    under ``out_dir`` and return ``{json, csv}``, each ``{path, sha256,
    bytes}`` — the shape a traceability record (SR-2591) can cite as evidence.
    Deterministic: the same result writes the same bytes."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / f"{stem}.json"
    csv_path = out / f"{stem}.csv"
    json_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8")
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore",
                            lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: _cell(row.get(k)) for k in columns})
    csv_path.write_text(buf.getvalue(), encoding="utf-8")
    return {kind: {"path": str(p), "sha256": sha256_file(p),
                   "bytes": p.stat().st_size}
            for kind, p in (("json", json_path), ("csv", csv_path))}


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "; ".join(str(v) for v in value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


RELIABILITY_CSV_COLUMNS = [
    "ref", "value", "category", "part_class", "source_kind", "lambda_g_fpmh",
    "pi_q", "quality_level", "lambda_fpmh", "assumed", "basis", "source",
    "status", "reason"]


def reliability_csv_rows(result: dict) -> list[dict]:
    """One row per part — rated, unrated and excluded — so the CSV cannot be
    read as a complete BOM when it is not."""
    rows = [{**p, "status": "rated"} for p in result["parts"]]
    rows += [{**u, "status": "unrated"} for u in result["unrated"]]
    rows += [{**e, "status": "excluded"} for e in result["excluded"]]
    return rows


__all__ = [
    "NOT_MODELLED",
    "RELIABILITY_CSV_COLUMNS",
    "ReliabilityInputError",
    "check_declarations",
    "classify_part",
    "declared_category",
    "estimate_reliability",
    "reliability_csv_rows",
    "sha256_file",
    "write_artifacts",
]
