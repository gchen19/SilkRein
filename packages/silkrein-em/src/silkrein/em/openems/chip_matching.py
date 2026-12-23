"""Issue SR-2251 — the vendor's matching network on the chip-antenna surrogate's
port (the SR-2226 ground-plane sweep's prerequisite, lane B3 of SR-584).

**Why lumped elements AT THE PORT and not in the field solution.** The SR-2223
surrogate reflects ~95 % of the power offered to it (in-band |S11| −0.2…−0.4 dB
on every plane the sweep tried), because the real part's tee network is not
on it: the vendor's published −16 dB at 2.45 GHz is measured *through* a
1.0 pF / 2.7 nH / 3.9 nH tee. Putting those parts into the FDTD as openEMS
lumped elements was tried in SR-2223 and measured: a 3.1 nH element reproduces
its value to 1 % on the engine's 0.5 mm reference loop, reads as a wire
(+3.6 Ω for the asked +48) on the chip rig's 0.30 mm cells, and goes
non-passive (energy flat for 4.8 M steps) on a 0.04 mm cell. An ideal lumped
element at a one-port's reference plane, on the other hand, is exactly a
circuit operation on the measured impedance: ``Z_in(f)`` is the ABCD cascade
of the network onto ``Z_port(f)``, no mesh involved, no passivity regime. So
the field solve stays what SR-2223 calibrated — the surrogate on the board,
one-port 50 Ω ``FEED_IN_PLANE_MM`` inside the plane — and the network is a
post-processing step on the retained swept impedance
(``simulate_chip_antenna(...)["port_sweep"]``). The price, said out loud in
every result's ``matching.caveat``: the elements are ideal (no ESR, no SRF,
no pad parasitics) and they sit at the port, ``FEED_IN_PLANE_MM`` + the
unreferenced pad-to-plane run from where the EVB's 0402s sit.

**Topology honoured.** The catalog's ``matching.evb_values`` string lists the
elements in the datasheet drawing's order, feed line → antenna (Johanson
36S0021A Rev 4.0 p.3: GCPW → 1.0 pF series → 2.7 nH shunt → 3.9 nH series →
chip); ``matching.evb_values_order`` says so per entry and ``"antenna_to_source"``
reverses it. The cascade walks antenna → source, so a shunt element is placed
on the correct side of each series one — reversing a tee is a different
network and the test suite asserts the vendor order transforms the EVB's
back-solved chip impedance to 50 Ω.

**Grading.** The matched ``Z_in(f)`` goes through the SAME two graders the raw
port does — :func:`~.antenna_gate.antenna_verdict` (in-band bar, candidates)
and :func:`~.farfield._port_resonance` (the dip / crossing / fallback ladder,
``bw_10db_hz``, ``r_at_res_ohm``) — the latter via :class:`MatchedPort`, a
duck-typed port whose ``CalcPort`` serves the matched sweep. One ladder, two
reference planes; not a second model.

**The diagnostic.** When the vendor's values do not reach the bar on the
surrogate, the question is *why*: wrong values for this element (the vendor
says the client's board wants different ones), or an element whose Q is too
high for any network to cover the band. :func:`tune_l_section` answers it
without a solve — the exact L-section for ``Z_port(f0)`` from the SR-95
synthesizer, cascaded over the real swept impedance — and reports the −10 dB
bandwidth the surrogate achieves once it IS matched, which is the measured
twin of the Bode–Fano ``bw_potential_10db_hz`` estimate.
"""
from __future__ import annotations

import re
from typing import Any

import numpy as np

__all__ = [
    "MatchedPort",
    "apply_matching",
    "cascade_input_impedance",
    "matched_view",
    "network_from_catalog",
    "parse_evb_values",
    "resolve_network",
    "tune_l_section",
]

#: Catalog convention for ``matching.evb_values``: listed as the datasheet
#: draws them, feed line (source) → antenna. ``evb_values_order`` overrides.
ORDER_DEFAULT = "source_to_antenna"
ORDERS = ("source_to_antenna", "antenna_to_source")
_UNITS = {"pf": 1e-12, "nf": 1e-9, "ph": 1e-12, "nh": 1e-9, "uh": 1e-6}
_ELEMENT = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>pF|nF|pH|nH|uH)\s+(?P<role>series|shunt)\b"
    r"\s*(?:\((?P<mpn>[^)]*)\))?", re.IGNORECASE)
#: What may stand between two elements of a caller's network string.
_SEPARATOR = re.compile(r"[,;+\n]|->|→|\b(?:and|then)\b", re.IGNORECASE)
_SWEEP_N_RESONANCE = 301
_TUNE_E_SERIES = "E24"


# ---------------------------------------------------------------------------
# the network
# ---------------------------------------------------------------------------

def parse_evb_values(text: str | None) -> list[dict]:
    """``"1.0 pF series (QSCF…), 2.7 nH shunt (LRC…), 3.9 nH series (LRC…)"`` →
    ``[{role, kind, value_si, label, mpn}, …]`` in the order written. Anything
    that is not ``<value> <pF|nF|pH|nH|uH> <series|shunt> [(mpn)]`` is skipped,
    so a prose note parses to nothing rather than to a wrong element."""
    out = []
    for m in _ELEMENT.finditer(text or ""):
        unit = m.group("unit")
        out.append({
            "role": m.group("role").lower(),
            "kind": "C" if unit.lower().endswith("f") else "L",
            "value_si": float(m.group("value")) * _UNITS[unit.lower()],
            "label": f"{m.group('value')} {unit}",
            "mpn": (m.group("mpn") or "").strip() or None,
        })
    return out


def _parse_strict(text: str) -> list[dict]:
    """:func:`parse_evb_values` for a network the CALLER wrote: whatever is
    left once the elements and their separators are taken out is refused by
    name, so ``"0 ohm series, 2.7 nH shunt"`` is not graded as the shunt alone."""
    els = parse_evb_values(text)
    if not els:
        msg = (f"matching {text!r} parses to no element — expected e.g. "
               f"'1.0 pF series, 2.7 nH shunt, 3.9 nH series' (source to antenna)")
        raise ValueError(msg)
    left = [t.strip() for t in _SEPARATOR.split(_ELEMENT.sub(";", text)) if t.strip()]
    if left:
        msg = (f"matching {text!r}: cannot read {', '.join(map(repr, left))}; each element is "
               "'<value> <pF|nF|pH|nH|uH> <series|shunt>' (leave out a 0 ohm or empty slot)")
        raise ValueError(msg)
    zero = [e["label"] for e in els if not e["value_si"] > 0]
    if zero:
        msg = f"matching {text!r}: {', '.join(zero)} is not a part value"
        raise ValueError(msg)
    return els


def _topology(elements: list) -> str:
    roles = tuple(e["role"] for e in elements)
    named = {("series", "shunt", "series"): "tee", ("shunt", "series", "shunt"): "pi",
             ("series",): "series", ("shunt",): "shunt"}
    if roles in named:
        return named[roles]
    return "l" if len(roles) == 2 else "ladder"


def _check_elements(elements: Any) -> list[dict]:
    if not isinstance(elements, (list, tuple)) or not elements:
        msg = "a matching network is a non-empty list of {role, kind, value_si}"
        raise ValueError(msg)
    out = []
    for i, raw in enumerate(elements):
        el = raw if isinstance(raw, dict) else {}     # a non-dict has no role: refused below
        role, kind = str(el.get("role", "")).lower(), str(el.get("kind", "")).upper()
        v = el.get("value_si")
        if role not in ("series", "shunt") or kind not in ("L", "C"):
            msg = (f"matching element {i}: role must be series|shunt and kind L|C, "
                   f"got {el.get('role')!r} / {el.get('kind')!r}")
            raise ValueError(msg)
        if not isinstance(v, (int, float)) or not v > 0:
            msg = f"matching element {i}: value_si must be a positive number, got {v!r}"
            raise ValueError(msg)
        out.append({"role": role, "kind": kind, "value_si": float(v),
                    "label": el.get("label") or _label(kind, float(v)),
                    "mpn": el.get("mpn")})
    return out


def _label(kind: str, v: float) -> str:
    if kind == "C":
        return f"{v * 1e12:g} pF"
    return f"{v * 1e9:g} nH"


def network_from_catalog(entry: Any) -> dict | None:
    """The catalog entry's EVB network as a cascade, or ``None`` when the
    entry records none / nothing parseable. Honours ``evb_values_order``."""
    m = getattr(entry, "matching", None)
    els = parse_evb_values(getattr(m, "evb_values", None) if m else None)
    if not els:
        return None
    order = getattr(m, "evb_values_order", None) or ORDER_DEFAULT
    if order not in ORDERS:
        msg = f"matching.evb_values_order must be one of {ORDERS}, got {order!r}"
        raise ValueError(msg)
    if order == "antenna_to_source":
        els = list(reversed(els))
    return {
        "source": "catalog matching.evb_values",
        "order": ORDER_DEFAULT,
        "topology": _topology(els),
        "catalog_topology": getattr(m, "topology", None),
        "catalog_note": getattr(m, "note", None),
        "elements": els,
        "ideal": True,
    }


def resolve_network(entry: Any, matching: Any) -> tuple:
    """``(network or None, reason)`` for a ``matching`` argument:
    ``None``/``False``/``"none"`` → not requested; ``"catalog"`` → the entry's
    EVB network; a string → parsed like ``evb_values`` (source → antenna), with
    anything that is not an element refused rather than skipped; a list of
    elements or ``{"elements": […]}`` → the caller's network."""
    if matching is None or matching is False or (
            isinstance(matching, str) and matching.strip().lower() in ("", "none", "off")):
        return None, "not requested (matching=None)"
    if isinstance(matching, str) and matching.strip().lower() == "catalog":
        net = network_from_catalog(entry)
        if net is None:
            return None, ("the catalog entry records no parseable matching.evb_values "
                          "— nothing to apply")
        return net, None
    if isinstance(matching, str):
        els = _parse_strict(matching)
        return {"source": "caller (parsed)", "order": ORDER_DEFAULT,
                "topology": _topology(els), "elements": els, "ideal": True}, None
    els = matching.get("elements") if isinstance(matching, dict) else matching
    els = _check_elements(els)
    order = (matching.get("order") if isinstance(matching, dict) else None) or ORDER_DEFAULT
    if order not in ORDERS:
        msg = f"matching.order must be one of {ORDERS}, got {order!r}"
        raise ValueError(msg)
    if order == "antenna_to_source":
        els = list(reversed(els))
    return {"source": "caller", "order": ORDER_DEFAULT, "topology": _topology(els),
            "elements": els, "ideal": True}, None


# ---------------------------------------------------------------------------
# the cascade
# ---------------------------------------------------------------------------

def _element_impedance(el: dict, f_hz: np.ndarray) -> np.ndarray:
    w = 2.0 * np.pi * np.asarray(f_hz, dtype=float)
    if el["kind"] == "L":
        return 1j * w * el["value_si"]
    return -1j / (w * el["value_si"])


def cascade_input_impedance(f_hz, z_load_ohm, elements: list) -> np.ndarray:
    """``Z_in(f)`` seen from the source through ``elements`` (listed source →
    antenna) terminated by ``z_load_ohm(f)``: walks antenna → source, a series
    element adds its impedance, a shunt one parallels it. Ideal elements."""
    f = np.asarray(f_hz, dtype=float)
    z = np.array(z_load_ohm, dtype=complex) * np.ones_like(f)
    for el in reversed(elements):
        ze = _element_impedance(el, f)
        z = 1.0 / (1.0 / z + 1.0 / ze) if el["role"] == "shunt" else z + ze
    return z


class MatchedPort:
    """A swept impedance wearing the openEMS port interface that
    :func:`~.farfield._port_resonance` reads (``CalcPort`` → ``uf_inc``,
    ``uf_ref``, ``uf_tot``, ``if_inc``, ``if_tot``), with unit incident
    voltage: ``uf_ref = Γ``, ``uf_tot = 1 + Γ``, ``if_tot = (1 − Γ)/Z0``, so
    ``uf_tot/if_tot`` is ``Z`` and ``uf_ref/uf_inc`` is ``S11`` exactly.
    Interpolates onto whatever band the ladder asks for."""

    def __init__(self, f_hz, z_ohm) -> None:
        self._f = np.asarray(f_hz, dtype=float)
        self._z = np.asarray(z_ohm, dtype=complex)
        if self._f.size != self._z.size or self._f.size < 3:
            msg = "MatchedPort needs >= 3 matching frequency / impedance samples"
            raise ValueError(msg)

    def CalcPort(self, path, freq, ref_impedance: float = 50.0, **_: Any) -> None:
        f = np.asarray(freq, dtype=float)
        z = (np.interp(f, self._f, self._z.real)
             + 1j * np.interp(f, self._f, self._z.imag))
        g = (z - ref_impedance) / (z + ref_impedance)
        self.freq = f
        self.uf_inc = np.ones_like(g)
        self.uf_ref = g
        self.uf_tot = 1.0 + g
        self.if_inc = self.uf_inc / ref_impedance
        self.if_ref = -g / ref_impedance
        self.if_tot = (1.0 - g) / ref_impedance


# ---------------------------------------------------------------------------
# grading the matched port
# ---------------------------------------------------------------------------

def apply_matching(f_hz, z_port_ohm, elements: list, *, f0_hz: float, band_hz: list,
                   bar_db: float, resonance_tol_pct: float, span: float,
                   z0_ohm: float = 50.0, track_hz: float | None = None) -> dict:
    """Cascade ``elements`` onto the swept port impedance and grade the result
    with the gate's two graders. Returns ``{z_in_ohm, verdict, resonance,
    s11_at_f0_lin, z_port_at_f0_ohm, z_in_at_f0_ohm}``.

    ``track_hz`` — pass the RAW port's resonance. MEASURED (SR-2251, EVB, three
    solves): the vendor tee on a near-open element (2 − j75 Ω at 1.6 GHz,
    εr-independent) has a resonance of its own, a −8 dB dip at 1634 MHz that
    sat at the same bin for εr 33.8, 11.3 and 7.0, and the cold ladder picks
    the deepest dip — so the matched "f_res" was the network's, not the
    element's, while the block mode (−3 dB at 2435 MHz through the tee) was
    in ``candidates`` all along. Tracking picks the candidate nearest the
    element's own resonance (SR-1056's mechanism); the network's dip stays
    listed in ``candidates``."""
    from .antenna_gate import antenna_verdict
    from .farfield import _port_resonance
    f = np.asarray(f_hz, dtype=float)
    zp = np.asarray(z_port_ohm, dtype=complex)
    zm = cascade_input_impedance(f, zp, elements)
    verdict = antenna_verdict(f, zm.real, zm.imag, f0_hz=f0_hz, band_hz=band_hz,
                              z_ref_ohm=z0_ohm, s11_max_db=bar_db,
                              resonance_tol_pct=resonance_tol_pct)
    resonance, s11_f0, _p = _port_resonance(MatchedPort(f, zm), "", f0_hz, span=span,
                                             n_freq=_SWEEP_N_RESONANCE, track_hz=track_hz)
    k0 = int(np.argmin(np.abs(f - f0_hz)))
    return {
        "z_in_ohm": zm, "verdict": verdict, "resonance": resonance,
        "s11_at_f0_lin": float(s11_f0),
        "z_port_at_f0_ohm": [round(float(zp[k0].real), 2), round(float(zp[k0].imag), 2)],
        "z_in_at_f0_ohm": [round(float(zm[k0].real), 2), round(float(zm[k0].imag), 2)],
    }


def meets_bar(verdict: dict, bar_db: float) -> bool:
    """Is the whole band at the bar? Not when the sweep holds only part of it (#636)."""
    ib = verdict["s11"]["in_band_max_db"]
    clipped = (verdict.get("coverage") or {}).get("band_clipped_by_sweep")
    return ib is not None and ib <= bar_db and not clipped


def tune_l_section(f_hz, z_port_ohm, *, f0_hz: float, band_hz: list, bar_db: float,
                   resonance_tol_pct: float, span: float, z0_ohm: float = 50.0,
                   track_hz: float | None = None) -> dict:
    """The exact L-section that matches ``Z_port(f0)`` to ``z0_ohm`` (the SR-95
    synthesizer, E24-snapped), cascaded over the REAL swept impedance and
    graded like any other network. ``{ok, elements, in_band_max_db,
    meets_bar, bw_10db_hz, f_res_hz, …}`` — or ``{ok: False, error}`` when no
    L-section exists for that point."""
    from silkrein.analysis.authoring.matching_network import synthesize_matching_network
    f = np.asarray(f_hz, dtype=float)
    zp = np.asarray(z_port_ohm, dtype=complex)
    k0 = int(np.argmin(np.abs(f - f0_hz)))
    r, x = float(zp[k0].real), float(zp[k0].imag)
    if not r > 0:
        return {"ok": False, "error": f"Re Z_port(f0) = {r:.3g} ohm is not positive"}
    try:
        syn = synthesize_matching_network({
            "frequency_hz": f0_hz, "source": z0_ohm, "load": {"r": r, "x": x},
            "topology": "l", "e_series": _TUNE_E_SERIES})
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "z_port_at_f0_ohm": [round(r, 2), round(x, 2)]}
    best = syn.get("best")
    if not best:
        return {"ok": False, "error": "already matched at f0 (no section needed)",
                "z_port_at_f0_ohm": [round(r, 2), round(x, 2)]}
    els = [{"role": s["position"], "kind": s["kind"], "value_si": float(s["value_si"]),
            "label": s["value"], "mpn": None} for s in best["sections"]]
    g = apply_matching(f, zp, els, f0_hz=f0_hz, band_hz=band_hz, bar_db=bar_db,
                       resonance_tol_pct=resonance_tol_pct, span=span, z0_ohm=z0_ohm,
                       track_hz=track_hz)
    ib = g["verdict"]["s11"]["in_band_max_db"]
    return {
        "ok": True,
        "source": f"L-section synthesized for Z_port(f0) ({_TUNE_E_SERIES})",
        "order": ORDER_DEFAULT, "topology": _topology(els), "elements": els,
        "z_port_at_f0_ohm": [round(r, 2), round(x, 2)],
        "z_in_at_f0_ohm": g["z_in_at_f0_ohm"],
        "in_band_max_db": ib,
        "meets_bar": meets_bar(g["verdict"], bar_db),
        "bandwidth_at_bar_hz": g["verdict"]["s11"]["bandwidth_at_bar_hz"],
        "bandwidth_clipped_by_sweep": g["verdict"]["s11"]["bandwidth_clipped_by_sweep"],
        "f_res_hz": g["resonance"]["f_res_hz"],
        "f_res_from": g["resonance"]["f_res_from"],
        "detuning_pct": g["resonance"]["detuning_pct"],
        "bw_10db_hz": g["resonance"]["bw_10db_hz"],
        "r_at_res_ohm": g["resonance"]["r_at_res_ohm"],
        "synth_return_loss_db_at_f0": best["verification"]["return_loss_db_at_f0"],
    }


def _caveat(feed_in_plane_mm: float | None, unreferenced_mm: float | None) -> str:
    where = (f"{feed_in_plane_mm:g} mm inside the plane edge" if feed_in_plane_mm
             else "inside the plane edge")
    run = (f" plus the {unreferenced_mm:g} mm unreferenced pad-to-plane run"
           if unreferenced_mm else "")
    return (f"ideal lumped elements (no ESR, no SRF, no pad parasitics) at the "
            f"one-port reference plane, {where}{run} from where the EVB's 0402s "
            f"sit; f_res, bw_10db_hz, r_at_res_ohm and in_band are the MATCHED "
            f"port's, eta_rad is the solve's (radiated / accepted — match-"
            f"independent), and `unmatched` keeps the raw port's numbers")


def matched_view(entry: Any, matching: Any, f_hz, z_port_ohm, *, f0_hz: float,
                 band_hz: list, bar_db: float, resonance_tol_pct: float, span: float,
                 feed_in_plane_mm: float | None = None,
                 unreferenced_mm: float | None = None, tune: bool = True,
                 track_hz: float | None = None) -> dict:
    """Resolve ``matching`` for ``entry`` and, when a network results, grade
    the matched port. Returns ``{applied, block, verdict, resonance}`` where
    ``block`` is the result's ``matching`` entry (always present, ``applied``
    False with a ``reason`` when nothing was applied) and ``verdict`` /
    ``resonance`` are ``None`` unless applied. ``tune`` adds the L-section
    diagnostic to the block (cheap; no solve). ``track_hz`` is the raw port's
    resonance — see :func:`apply_matching` for why it is not optional in
    practice."""
    net, reason = resolve_network(entry, matching)
    if net is None:
        return {"applied": False, "verdict": None, "resonance": None,
                "block": {"applied": False, "reason": reason, "requested": matching}}
    g = apply_matching(f_hz, z_port_ohm, net["elements"], f0_hz=f0_hz, band_hz=band_hz,
                       bar_db=bar_db, resonance_tol_pct=resonance_tol_pct, span=span,
                       track_hz=track_hz)
    block = {
        "applied": True, "requested": matching, **net,
        "reference_plane": "port",
        "tracked_hz": track_hz,
        "z_port_at_f0_ohm": g["z_port_at_f0_ohm"],
        "z_in_at_f0_ohm": g["z_in_at_f0_ohm"],
        "s11_at_f0_db": g["verdict"]["s11"]["at_f0_db"],
        "caveat": _caveat(feed_in_plane_mm, unreferenced_mm),
    }
    if tune:
        block["tuned"] = tune_l_section(f_hz, z_port_ohm, f0_hz=f0_hz, band_hz=band_hz,
                                        bar_db=bar_db, resonance_tol_pct=resonance_tol_pct,
                                        span=span, track_hz=track_hz)
    return {"applied": True, "block": block, "verdict": g["verdict"],
            "resonance": g["resonance"]}


def network_summary(block: dict | None) -> dict | None:
    """The part of a ``matching`` block that identifies the network (for a
    calibration's rig signature): applied, source, the element labels in
    source → antenna order."""
    if not block:
        return None
    if not block.get("applied"):
        return {"applied": False}
    return {"applied": True, "source": block.get("source"),
            "topology": block.get("topology"),
            "elements": [f"{e['label']} {e['role']}" for e in block.get("elements", [])]}
