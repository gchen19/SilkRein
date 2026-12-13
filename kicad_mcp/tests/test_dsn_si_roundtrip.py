"""Phase 16 Thread C — LIVE Freerouting class_class round-trip.

Proves the deferred end-to-end claim: that Freerouting's *router* (not just its
DSN parser) honours the crosstalk clearance ``dsn_si.augment_dsn_text`` injects.
This is the check that surfaced the load-bearing structure in ``dsn_si`` — a
naive ``(class si_X X)`` (net left in ``kicad_default``) is parsed but the router
ignores it; only a per-class clearance rule + strip-from-default binds.

Marked ``freerouting`` (skipped by default; run ``pytest -m freerouting``). Needs
the bundled Freerouting jar + Java 25 (``FREEROUTING_JAVA``); skips cleanly when
the backend isn't available, like the rest of the freerouting suite.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

from kicad_mcp.analysis.layout_rules import CrosstalkRule
from kicad_mcp.autorouter.dsn_si import augment_dsn_text, _UNIT_TO_UM
from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend

pytestmark = pytest.mark.freerouting

REAL_DSN = (
    Path(__file__).parent / "datasets" / "dsn_si_reference" / "real_kicad_export.dsn"
)


# --- compact SES geometry (coords scaled to micrometres) -------------------

def _ses_scale(ses: str) -> float:
    m = re.search(r"\(resolution\s+(\w+)\s+(\d+)", ses)
    if not m:
        return 1.0
    return _UNIT_TO_UM.get(m.group(1).lower(), 1.0) / float(m.group(2))


def _parse(ses: str) -> dict:
    scale = _ses_scale(ses)
    nets: dict = {}
    for nm in re.finditer(r'\(net\s+("([^"]+)"|([^\s()]+))', ses):
        name = nm.group(2) if nm.group(2) is not None else nm.group(3)
        i, depth, inq = nm.start(), 0, False
        while i < len(ses):
            c = ses[i]
            if c == '"':
                inq = not inq
            elif not inq:
                depth += 1 if c == "(" else (-1 if c == ")" else 0)
                if c == ")" and depth == 0:
                    break
            i += 1
        block = ses[nm.start():i + 1]
        for pm in re.finditer(r"\(path\s+(\S+)\s+([\d.]+)\s+([^()]+)\)", block):
            coords = [float(x) * scale for x in re.findall(r"-?\d+\.?\d*", pm.group(3))]
            pts = list(zip(coords[0::2], coords[1::2]))
            if len(pts) >= 2:
                nets.setdefault(name, []).append((pm.group(1), float(pm.group(2)) * scale, pts))
    return nets


def _seg_dist(a1, a2, b1, b2):
    def sub(p, q): return (p[0] - q[0], p[1] - q[1])
    def dot(p, q): return p[0] * q[0] + p[1] * q[1]
    def cl(t): return max(0.0, min(1.0, t))
    d1, d2, r = sub(a2, a1), sub(b2, b1), sub(a1, b1)
    a, e, f = dot(d1, d1), dot(d2, d2), dot(d2, r)
    if a <= 1e-9 and e <= 1e-9:
        return math.hypot(*r)
    if a <= 1e-9:
        s, t = 0.0, cl(f / e)
    else:
        c = dot(d1, r)
        if e <= 1e-9:
            t, s = 0.0, cl(-c / a)
        else:
            b = dot(d1, d2)
            den = a * e - b * b
            s = cl((b * f - c * e) / den) if den > 1e-9 else 0.0
            t = (b * s + f) / e
            if t < 0:
                t, s = 0.0, cl(-c / a)
            elif t > 1:
                t, s = 1.0, cl((b - c) / a)
    p1 = (a1[0] + d1[0] * s, a1[1] + d1[1] * s)
    p2 = (b1[0] + d2[0] * t, b1[1] + d2[1] * t)
    return math.hypot(p1[0] - p2[0], p1[1] - p2[1])


def _gap_um(sA, sB) -> float:
    best = math.inf
    for la, wa, pa in sA:
        for lb, wb, pb in sB:
            if la != lb:
                continue
            for i in range(len(pa) - 1):
                for j in range(len(pb) - 1):
                    best = min(best, _seg_dist(pa[i], pa[i + 1], pb[j], pb[j + 1])
                               - wa / 2 - wb / 2)
    return best


def _closest_pair(nets):
    best = (math.inf, None, None)
    names = sorted(nets)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            g = _gap_um(nets[names[i]], nets[names[j]])
            if g < best[0]:
                best = (g, names[i], names[j])
    return best


def _route(backend, dsn_path, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    return backend.route(dsn_path, out_dir, options={"passes": 10}, timeout_s=300)


def test_freerouting_honors_injected_class_class_clearance(tmp_path):
    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok:
        pytest.skip(f"Freerouting not available: {why}")

    plain = tmp_path / "plain.dsn"
    plain.write_text(REAL_DSN.read_text())
    r0 = _route(be, plain, tmp_path / "plain")
    assert r0.ok, f"plain route failed: {r0.reason}"
    nets0 = _parse(Path(r0.ses_path).read_text())
    g0, X, Y = _closest_pair(nets0)
    assert math.isfinite(g0), "no inter-net adjacency in the plain route"

    C_mm = 1.0  # binding (> the plain channel gap) and achievable on this board
    rule = CrosstalkRule(aggressor=X, victim=Y, min_spacing_mm=C_mm,
                         rationale="round-trip")
    aug = tmp_path / "aug.dsn"
    aug.write_text(augment_dsn_text(plain.read_text(), crosstalk_rules=[rule]))
    r1 = _route(be, aug, tmp_path / "aug")
    assert r1.ok, f"augmented route failed: {r1.reason}"
    # no "class not found" — the injected classes resolved into board NetClasses
    assert "class not found" not in r1.log
    nets1 = _parse(Path(r1.ses_path).read_text())
    g1 = _gap_um(nets1.get(X, []), nets1.get(Y, []))

    C_um = C_mm * 1000.0
    # Honoured ⇒ the pair is pushed to >= the clearance, OR fully separated onto
    # different layers (no same-layer adjacency ⇒ infinite lateral gap).
    honored = (not math.isfinite(g1)) or g1 >= C_um - 100
    assert honored, (
        f"class_class IGNORED: {X}<->{Y} stayed at {g1:.0f}um "
        f"(plain {g0:.0f}um, target {C_um:.0f}um)")
    # And it actually moved relative to the plain route (selective effect).
    assert (not math.isfinite(g1)) or g1 > g0 + 300, (
        f"{X}<->{Y} did not open: {g0:.0f} -> {g1:.0f}um")

    # Control: every pair NOT in the rule that sat below the target in the plain
    # route must still sit below it (the clearance is selective, not a global
    # widening). SR-2117: this used to take the closest pair among nets OTHER than
    # X and Y — on 2.5.0 X is GND, which is in every close pair, so that control
    # measured SW<->VBUS at 1070 um in BOTH routes (untouched) and failed. The
    # pairs touching X or Y are the ones a global widening would hit first.
    names = sorted(set(nets0) | set(nets1))
    controls = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if {a, b} == {X, Y}:
                continue
            p0 = _gap_um(nets0.get(a, []), nets0.get(b, []))
            if p0 < C_um:
                controls.append((a, b, p0, _gap_um(nets1.get(a, []), nets1.get(b, []))))
    assert controls, "no non-injected pair below the target in the plain route"
    widened = [c for c in controls if c[3] >= C_um]
    assert not widened, f"non-injected pairs widened past the target (not selective): {widened}"
