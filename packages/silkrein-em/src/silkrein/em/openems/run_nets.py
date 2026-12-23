"""A whole net: open ends, pad / auto ports, and ``simulate_net``.

Split out of :mod:`run` (SR-1832); re-exported there.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.analysis.analysis.pdn import _parse_pcb
from silkrein.core.analysis.pdn_parse import pad_rect_of

from .run_board import (
    _require_backend,
    _resolve_net_id,
)
from .run_ports import (
    simulate_ports,
)
from .tht_pads import port_beside_pad

# ---------------------------------------------------------------------------
# Port auto-placement: name a net → derive its ports → run.
# ---------------------------------------------------------------------------


def find_open_ends(pcb_path: Path | str, signal_net: str) -> list[dict]:
    """The open (degree-1) endpoints of a net's trace graph — its natural port
    sites. An endpoint shared by two segments is interior; one that belongs to a
    single segment is a physical line end or a component-pad connection — exactly
    where you'd put a port.

    Returns ``[{at: [x, y], width_mm, axis, signal_layer}]`` (sorted by x, y),
    where ``axis`` is the in-plane direction transverse to the segment at that
    end (the lumped-port width direction). Raises ``ValueError`` for an unknown
    or unrouted net. Note diagonal segments snap ``axis`` to the nearer of x / y
    — fine for the common Manhattan-ish case, approximate for 45° launches.
    """
    from collections import defaultdict

    pcb = _parse_pcb(pcb_path)
    sig_id = _resolve_net_id(pcb["net_names"], signal_net)
    if sig_id is None:
        raise ValueError(f"net {signal_net!r} not found in board")
    segs = [t for t in pcb["tracks"] if t.net_id == sig_id and t.width_mm > 0]
    if not segs:
        raise ValueError(f"no routed trace on net {signal_net!r}")

    def key(p):
        return (round(p[0], 4), round(p[1], 4))

    incidence: dict = defaultdict(list)
    for s in segs:
        incidence[key(s.start)].append((s, s.start))
        incidence[key(s.end)].append((s, s.end))

    ends: list[dict] = []
    for _k, lst in incidence.items():
        if len(lst) != 1:
            continue
        s, pt = lst[0]
        dx, dy = s.end[0] - s.start[0], s.end[1] - s.start[1]
        axis = "y" if abs(dx) >= abs(dy) else "x"   # transverse to the trace
        ends.append({
            "at": [round(pt[0], 4), round(pt[1], 4)],
            "width_mm": s.width_mm,
            "axis": axis,
            "signal_layer": s.layer,
        })
    ends.sort(key=lambda e: (e["at"][0], e["at"][1]))
    return ends


def pad_ports(
    pcb_path: Path | str,
    signal_net: str,
    *,
    refs: Optional[list[str]] = None,
    default_width_mm: float = 0.5,
) -> list[dict]:
    """Port sites anchored at the net's **component pads** (issue SR-91 B1).

    On a real routed board the natural launch is a component pad, not a bare
    trace end: an SMD pad centre becomes a vertical lumped port down to the
    reference plane. For every SMD pad on ``signal_net`` (optionally filtered
    to footprint ``refs``) this returns
    ``[{at, width_mm, axis, signal_layer, anchor: "pad", ref: "U1.3"}]``,
    sorted by (x, y) like :func:`find_open_ends`.

    Port geometry comes from the copper that actually launches there: when a
    routed segment of the net *ends at the pad centre* (the KiCad routing
    convention), the port takes that segment's width and transverse axis —
    the same convention the open-end ports use, so the two anchors produce
    identical specs where they coincide. A pad with no coincident trace end
    falls back to the pad's own short dimension (its ``(size w h)``, across
    the long side as the pad's angle lays it on the board), and to
    ``default_width_mm`` when the file omits sizes.

    Scope honesty: THT / ``*.Cu`` pads are skipped (no single signal layer to
    port from — a barrel port is future work), and component pads are **not
    drawn as copper** by :func:`export_to_csxcad` — the port lands on the
    trace end at the pad site, which is the same electrical launch the
    open-end ports were validated with. Raises ``ValueError`` for an unknown
    net or when no SMD pad on the net remains after filtering.
    """
    pcb = _parse_pcb(pcb_path)
    sig_id = _resolve_net_id(pcb["net_names"], signal_net)
    if sig_id is None:
        raise ValueError(f"net {signal_net!r} not found in board")
    segs = [t for t in pcb["tracks"] if t.net_id == sig_id and t.width_mm > 0]

    def _end_at(pt) -> Optional[object]:
        for s in segs:
            for end in (s.start, s.end):
                if abs(end[0] - pt[0]) < 0.05 and abs(end[1] - pt[1]) < 0.05:
                    return s
        return None

    ports: list[dict] = []
    skipped_tht = 0
    for pad in pcb["pads"].values():
        if pad.net_id != sig_id:
            continue
        if refs is not None and pad.ref not in refs:
            continue
        cu = [ly for ly in pad.layers if ly.endswith(".Cu")]
        if "*.Cu" in pad.layers or len(cu) != 1:
            skipped_tht += 1
            continue
        seg = _end_at(pad.world_at)
        if seg is not None:
            dx = seg.end[0] - seg.start[0]
            dy = seg.end[1] - seg.start[1]
            axis = "y" if abs(dx) >= abs(dy) else "x"
            width = seg.width_mm
        else:
            w, h = pad.size_mm
            # transverse to the long side AS THE PAD LIES ON THE BOARD: a pad
            # at 90° is long along the other axis (SR-3460). Off the quarter
            # turns the longer side of its bounding box; a tie (45°) goes
            # where an equal-sided pad goes.
            hx, hy = pad_rect_of(pad).aabb_half()
            axis = "y" if hx >= hy - 1e-9 else "x"
            width = min(w, h) if w > 0 and h > 0 else default_width_mm
        ports.append({
            "at": [round(pad.world_at[0], 4), round(pad.world_at[1], 4)],
            "width_mm": width,
            "axis": axis,
            "signal_layer": cu[0],
            "anchor": "pad",
            "ref": f"{pad.ref}.{pad.number}",
        })
    if not ports:
        raise ValueError(
            f"net {signal_net!r} has no SMD pad to anchor a port on"
            + (f" ({skipped_tht} THT/multi-layer pad(s) skipped)"
               if skipped_tht else ""))
    ports.sort(key=lambda p: (p["at"][0], p["at"][1]))
    return ports


def auto_ports(
    pcb_path: Path | str,
    signal_net: str,
    *,
    ref_layer: str = "B.Cu",
    z0: float = 50.0,
    anchor: str = "open_ends",
) -> list[dict]:
    """Build :func:`simulate_ports` port specs for a net — each gets the named
    ``ref_layer`` as its reference plane and ``z0`` impedance.

    ``anchor`` picks the site derivation: ``"open_ends"`` (degree-1 trace
    endpoints — the fixture-board convention), ``"pads"`` (component SMD pad
    centres — the real-board convention, :func:`pad_ports`), or ``"both"``
    (union, with a pad port dropped when an open end already sits within
    0.1 mm of it — a routed trace usually terminates exactly at the pad
    centre, and double-porting one launch would short two ports together). With
    ``"both"``, an open end in a through-hole pad is moved out along its track
    (``moved_from`` on the port, #659): the pad's barrel would short a port there.
    """
    if anchor not in ("open_ends", "pads", "both"):
        raise ValueError("anchor must be 'open_ends', 'pads', or 'both'")
    ports: list[dict] = []
    errors: list[str] = []
    if anchor in ("open_ends", "both"):
        try:
            ports = find_open_ends(pcb_path, signal_net)
        except ValueError as exc:
            if anchor == "open_ends":
                raise
            errors.append(str(exc))
    if anchor in ("pads", "both"):
        try:
            pads = pad_ports(pcb_path, signal_net)
        except ValueError as exc:
            if anchor == "pads" or not ports:
                raise ValueError("; ".join([*errors, str(exc)])) from exc
            pads = []
        for p in pads:
            if any(abs(q["at"][0] - p["at"][0]) < 0.1
                   and abs(q["at"][1] - p["at"][1]) < 0.1 for q in ports):
                continue
            ports.append(p)
        ports.sort(key=lambda e: (e["at"][0], e["at"][1]))
    if anchor == "both":           # pads are drawn then, a through-hole one with its barrel
        pcb = _parse_pcb(pcb_path)
        sig_id = _resolve_net_id(pcb["net_names"], signal_net)
        ports = [port_beside_pad(pcb, sig_id, p) for p in ports]
    for p in ports:
        p["ref_layer"] = ref_layer
        p["z0"] = z0
    return ports


def simulate_net(
    pcb_path: Path | str,
    signal_net: str,
    *,
    ref_layer: str = "B.Cu",
    z0: float = 50.0,
    full_matrix: bool = False,
    max_ports: Optional[int] = None,
    f_max_hz: float = 10e9,
    f_min_hz: Optional[float] = None,
    lambda_frac: int = 50,
    resolution_mm: Optional[float] = None,
    air_margin_mm: float = 5.0,
    boundary: str = "MUR",
    end_criteria: float = 1e-4,
    n_freq: int = 401,
    nr_timesteps: int = 60000,
    mesh_override: Optional[dict] = None,
    mesh_keep: Optional[dict] = None,
    min_gap_mm: Optional[float] = None,
    max_cells: int = 12_000_000,
    region_mm: Optional[tuple] = None,
    anchor: str = "open_ends",
    stitch_crop_nets: Optional[list] = None,
    stitch_pitch_mm: float = 2.5,
    copper_conductivity_s_per_m: float | None = None,
    loss_tangent: float | str | None = None,
    dielectric_model: str = "constant_kappa",
    df_f0_hz: float | None = None,
    df_band_hz: tuple | None = None,
    n_poles: int = 8,
    preflight=False,
    sim_dir: Optional[str] = None,
    keep_sim_dir: bool = False,
    verbose: int = 0,
) -> dict:
    """Full-wave S-parameters of a *named net* — ports placed automatically.

    The agent-friendly front door to :func:`simulate_ports`: derives the net's
    ports from its open trace ends (:func:`auto_ports`) so the caller names a net
    instead of hand-computing port coordinates, then runs the engine. With
    ``full_matrix=False`` (default) it excites port 0 and returns that column of
    the S-matrix; with ``full_matrix=True`` it excites each port in turn (one
    FDTD run per port — N× the cost) and returns the **full N×N** matrix, which a
    reciprocal passive structure makes symmetric (S\\ :sub:`ij` ≈ S\\ :sub:`ji`).

    ``max_ports`` caps how many open ends become ports (deterministic x,y order)
    — handy on a net with many stubs. ``anchor`` selects the port-site
    derivation (``"open_ends"`` | ``"pads"`` | ``"both"`` — see
    :func:`auto_ports`; pads are the real-board convention). ``region_mm``
    crops the exported geometry to a rectangle (issue SR-91 — the whole board
    usually blows the cell budget); ports must lie inside it. All the FDTD
    knobs forward to :func:`simulate_ports`. Returns its shape plus
    ``signal_net`` + ``auto_ports`` (the derived specs), or ``{ok: False,
    error}`` (openEMS missing, unknown / unrouted net, or no port site).

    **Workdir retention (SR-867).** ``sim_dir`` names a directory the engine
    artifacts are written to; it is *yours* and is never removed. Without one
    the solve runs in a temporary directory that is **removed when the call
    returns** — pass ``keep_sim_dir=True`` to keep that one instead. The
    result's ``sim_dir_kept`` says which happened, and ``sim_path`` is ``None``
    exactly when the directory was removed.
    """
    _err = _require_backend()
    if _err is not None:
        return _err
    try:
        ports = auto_ports(pcb_path, signal_net, ref_layer=ref_layer, z0=z0,
                           anchor=anchor)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if max_ports is not None:
        ports = ports[:max_ports]
    if not ports:
        return {"ok": False, "error":
                f"net {signal_net!r} has no open trace ends to place a port on"}

    sim_kw = dict(
        ref_layer=ref_layer, f_max_hz=f_max_hz, f_min_hz=f_min_hz,
        lambda_frac=lambda_frac, resolution_mm=resolution_mm,
        air_margin_mm=air_margin_mm, boundary=boundary,
        end_criteria=end_criteria, n_freq=n_freq, nr_timesteps=nr_timesteps,
        mesh_override=mesh_override, mesh_keep=mesh_keep,
        min_gap_mm=min_gap_mm, max_cells=max_cells, region_mm=region_mm,
        stitch_crop_nets=stitch_crop_nets, stitch_pitch_mm=stitch_pitch_mm,
        copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        loss_tangent=loss_tangent, dielectric_model=dielectric_model,
        df_f0_hz=df_f0_hz, df_band_hz=df_band_hz, n_poles=n_poles,
        verbose=verbose,
    )
    if preflight:
        # bool → gate this net against GND; dict → override ref_nets etc.
        pf = dict(preflight) if isinstance(preflight, dict) else {}
        pf.setdefault("signal_net", signal_net)
        pf.setdefault("ref_nets", ("GND",))
        sim_kw["preflight"] = pf

    # Pad-anchored launches need the pad copper drawn — a trace reaching the
    # pad centre through a 45° jog contacts a pad-centred port sheet only at
    # a staircased corner (measured: total reflection at the driven port).
    sim_kw["draw_pads"] = anchor in ("pads", "both")

    if not full_matrix:
        r = simulate_ports(pcb_path, ports, driven_port=0, sim_dir=sim_dir,
                           keep_sim_dir=keep_sim_dir, **sim_kw)
        if r["ok"]:
            r["signal_net"] = signal_net
            r["auto_ports"] = ports
        return r

    # Full N×N: one excitation per port; merge the driven columns.
    from .health import worst_engine_health

    s_db: dict[str, list] = {}
    s_deg: dict[str, list] = {}
    healths: list[dict] = []
    last = None
    for d in range(len(ports)):
        # SR-867: one workdir per excitation. An explicit sim_dir used to be
        # dropped here (every drive fell back to an unowned mkdtemp, so an
        # N-port full matrix leaked N directories); each drive now gets its
        # own suffixed sibling of the caller's directory, and the fallback is
        # owned by simulate_ports' decorator.
        rr = simulate_ports(
            pcb_path, ports, driven_port=d, keep_sim_dir=keep_sim_dir,
            sim_dir=(None if sim_dir is None else f"{sim_dir}_drive{d}"),
            **sim_kw)
        if not rr["ok"]:
            return rr
        s_db.update(rr["s_db"])
        s_deg.update(rr["s_deg"])
        healths.append(rr["engine_health"])
        last = rr
    return {
        "ok": True,
        "signal_net": signal_net,
        "n_ports": len(ports),
        "full_matrix": True,
        "auto_ports": ports,
        "freq_hz": last["freq_hz"],
        "s_db": s_db,
        "s_deg": s_deg,
        "mesh": last["mesh"],
        "geometry": last["geometry"],
        # The merged matrix is only as trustworthy as its worst excitation:
        # surface that run's health as the headline verdict (one bad column
        # poisons the matrix), keep every per-drive trace for diagnosis.
        "engine_health": worst_engine_health(healths),
        "engine_health_per_drive": healths,
        "warnings": last["warnings"],
    }
