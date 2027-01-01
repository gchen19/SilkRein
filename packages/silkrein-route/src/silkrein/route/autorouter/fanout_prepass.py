"""K1 — fanout-first pre-pass: escape fine-pitch pads, then let Freerouting route.

The single highest-leverage KRT change (``design/krt_autorouter_strategy_2026-06-20.md``).
KRT's dogbone fanout is its proven structural edge (kit 121→184, ``597d424``): it
escapes every fine-pitch QFN/BGA pad to an inner-layer via on a short surface
stub. FR is *weak* at fine-pitch escape but *strong* at routing a coarse board —
so the play is: **KRT escapes the pads (removing the pad-pitch constraint), locks
that copper, and FR routes the now-coarsened board.**

How the escape copper survives into FR's solution
--------------------------------------------------
FR treats existing board copper exported into the DSN as ``(type route)`` — i.e.
**rippable**. So a naive "fanout then export" lets FR delete the escape stubs.
This module instead reuses the project's *proven* fixed-copper mechanism
(:class:`~.dsn_si.FixedWire` / :class:`~.dsn_si.FixedVia` → ``(type fix)`` in the
DSN ``(wiring …)`` scope, verified in Phase-17 D4 to be honoured by
``freerouting-2.2.4``): the fanout stubs+vias are injected as ``fix`` copper so FR
keeps them and routes the rest around/from them.

FR's SES does **not** echo fixed copper, so the escape geometry is also *stamped*
onto the final routed board — but with its **exact** size/drill/layers (the
generic ``stamp_fixed_wiring`` hardcodes 0.6/0.3 F.Cu/B.Cu vias, wrong for a
0.4/0.2 F.Cu→In1.Cu dogbone), which is why this module carries
:class:`FanoutCopper` and stamps it itself.

Default-off: with no fine-pitch parts (or KRT unavailable) the fanout is a no-op
and the route is byte-identical to FR-only.

**The fanout script is SilkRein's own (#908).** ``krt_tools/qfp_dogbone_fanout.py``
runs with KRT's Python and reads the board with KRT's parser. Without a KRT
checkout it can use, :func:`fanout_prepass` returns ``ok=False`` with a reason and
the route proceeds FR-only. The ``(type fix)`` survival claim above was verified
on ``freerouting-2.2.4`` and re-checked on the pinned 2.5.0 (SR-2117: bq25622, 8
dogbones, ``ok`` on both jars).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkrein.core import sexpr
from silkrein.core.drc import stage_design_rules
from silkrein.core.keepout_zone_flags import reopen_areas, shut_areas, shut_copy

from . import krt_net_args
from . import krt_tools as _krt_tools
from .dsn_si import FixedVia, FixedWire
from .fanout_hole_room import keep_with_room, tool_hole_to_hole_mm
from .routability import _find_krt_dir, _find_krt_python, _resolve_script

# The fanout primitive's own defaults (qfp_dogbone_fanout.py).
_DEFAULT_EXCLUDE = ("GND", "+3.3V", "GNDA")

# Last-resort geometry when a board carries no netclass (KiCad's own defaults).
_FALLBACK_RULES = {"via_size": 0.6, "via_drill": 0.3, "track_width": 0.2,
                   "clearance": 0.15}


def board_design_rules(pcb: Path) -> dict:
    """The ``Default`` netclass geometry from the board's ``.kicad_pro``.

    Returns ``{via_size, via_drill, track_width, clearance}`` in mm. The fanout
    escape copper MUST match these, or its vias/tracks trip the board's own
    min-hole / min-via / min-track DRC rules (measured on bq25622: a hardcoded
    0.4/0.2 dogbone via violated the 0.6/0.3 netclass → 18 phantom DRC errors).
    Falls back to KiCad defaults when no project/netclass is present."""
    pro = Path(pcb).with_suffix(".kicad_pro")
    rules = dict(_FALLBACK_RULES)
    if not pro.exists():
        return rules
    try:
        data = json.loads(pro.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return rules
    classes = data.get("net_settings", {}).get("classes", [])
    default = next((c for c in classes if c.get("name") == "Default"),
                   classes[0] if classes else None)
    if default:
        rules["via_size"] = float(default.get("via_diameter", rules["via_size"]))
        rules["via_drill"] = float(default.get("via_drill", rules["via_drill"]))
        rules["track_width"] = float(default.get("track_width", rules["track_width"]))
        rules["clearance"] = float(default.get("clearance", rules["clearance"]))
    return rules


def keepout_disallowed_nets(pcb: Path) -> set[str]:
    """Net names a ``.kicad_dru`` rule bars from carrying track/via (``disallow``).

    A dogbone that escapes such a net into the keep-out area trips an
    ``items_not_allowed`` DRC (bq25622: ko_L1_SDA / ko_L1_SCL). Excluding those
    nets from the fanout keeps the escape DRC-clean; the router still routes them,
    just without a pre-placed inner-layer via inside the forbidden zone."""
    dru = Path(pcb).with_suffix(".kicad_dru")
    if not dru.exists():
        return set()
    text = dru.read_text()
    nets: set[str] = set()
    # Pair each (constraint disallow … track|via) rule with the NetName in its
    # condition. Rules are small, independent (rule …) blocks.
    for block in re.split(r"\(rule\b", text)[1:]:
        if "disallow" not in block:
            continue
        if not re.search(r"disallow[^)]*\b(?:track|via)\b", block):
            continue
        for m in re.finditer(r"NetName\s*==\s*'((?:[^'\\]|\\.)+)'", block):
            nets.add(sexpr.read_dru_literal(m.group(1)))
    return nets


@dataclass
class FanoutCopper:
    """Exact escape-copper geometry from a KRT fanout, for stamping the final
    board. Unlike the DSN-injection :class:`FixedWire`/:class:`FixedVia` (which
    only need a path + a point), these carry full track width and via
    size/drill/layers so the stamped copper matches the dogbone exactly."""
    segments: list = field(default_factory=list)  # {net,layer,width,start,end}
    vias: list = field(default_factory=list)       # {net,at,size,drill,layers}

    def __bool__(self) -> bool:
        return bool(self.segments or self.vias)


@dataclass
class FanoutResult:
    ok: bool
    reason: str = ""
    components: list = field(default_factory=list)
    fixed_wires: list = field(default_factory=list)   # FixedWire (DSN injection)
    fixed_vias: list = field(default_factory=list)     # FixedVia  (DSN injection)
    copper: FanoutCopper = field(default_factory=FanoutCopper)  # exact, to stamp
    n_dogbones: int = 0
    stderr: str = ""
    refused: list = field(default_factory=list)       # dogbones too near a hole (#904)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "components": list(self.components),
            "n_dogbones": self.n_dogbones,
            "n_fixed_wires": len(self.fixed_wires),
            "n_fixed_vias": len(self.fixed_vias),
            **({"refused_for_hole_room": list(self.refused)} if self.refused else {}),
        }


# ---------------------------------------------------------------------------
# board copper parsing (tolerant of single- and multi-line segment/via blocks)
# ---------------------------------------------------------------------------

def _net_id_to_name(text: str) -> dict[int, str]:
    out: dict[int, str] = {}
    for m in re.finditer(r'\(net\s+(\d+)\s+"([^"]*)"\)', text):
        out[int(m.group(1))] = m.group(2)
    return out


def _block_re(head: str) -> re.Pattern:
    # A copper block opens with "(segment"/"(via" and closes at its (uuid ..) ).
    # Lazy up to, but not crossing, the next segment/via block.
    return re.compile(
        r'\(' + head + r'\b'
        r'(?:(?!\(segment|\(via).)*?'
        r'\(uuid\s+"([0-9a-fA-F-]+)"\)\s*\)',
        re.DOTALL,
    )


def _f(block: str, key: str) -> Optional[tuple[float, float]]:
    m = re.search(r'\(' + key + r'\s+(-?[\d.]+)\s+(-?[\d.]+)\)', block)
    return (float(m.group(1)), float(m.group(2))) if m else None


def _scalar(block: str, key: str) -> Optional[float]:
    m = re.search(r'\(' + key + r'\s+(-?[\d.]+)\)', block)
    return float(m.group(1)) if m else None


def _net_of(block: str, id2name: dict[int, str]) -> Optional[str]:
    # copper net decl is (net N) [numeric, classic] or (net "NAME") [post-SES].
    m = re.search(r'\(net\s+(\d+)\)', block)
    if m:
        return id2name.get(int(m.group(1)))
    m = re.search(r'\(net\s+"([^"]*)"\)', block)
    return m.group(1) if m else None


def _parse_segments(text: str, id2name: dict[int, str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for mo in _block_re("segment").finditer(text):
        block, uid = mo.group(0), mo.group(1)
        start, end = _f(block, "start"), _f(block, "end")
        lm = re.search(r'\(layer\s+"([^"]+)"\)', block)
        if not (start and end and lm):
            continue
        out[uid] = {
            "net": _net_of(block, id2name),
            "layer": lm.group(1),
            "width": _scalar(block, "width") or 0.15,
            "start": start, "end": end,
        }
    return out


def _parse_vias(text: str, id2name: dict[int, str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for mo in _block_re("via").finditer(text):
        block, uid = mo.group(0), mo.group(1)
        at = _f(block, "at")
        lm = re.search(r'\(layers\s+"([^"]+)"\s+"([^"]+)"\)', block)
        if not (at and lm):
            continue
        out[uid] = {
            "net": _net_of(block, id2name),
            "at": at,
            "size": _scalar(block, "size") or 0.4,
            "drill": _scalar(block, "drill") or 0.2,
            "layers": (lm.group(1), lm.group(2)),
        }
    return out


# ---------------------------------------------------------------------------
# fanout generation
# ---------------------------------------------------------------------------

def _exit_reason(proc: subprocess.CompletedProcess) -> str:
    """Why the fanout script gave no board. Its last line on stderr says it, for
    example that this KRT checkout lacks something it needs."""
    said = (proc.stderr.strip().splitlines() or [""])[-1][:300]
    return f"fanout exited {proc.returncode}" + (f": {said}" if said else "")


def generate_fanout(
    pcb: Path | str,
    *,
    components: Optional[list[str]] = None,
    nets: Optional[list[str]] = None,
    exclude_nets: tuple[str, ...] = _DEFAULT_EXCLUDE,
    inner_layer: str = "In1.Cu",
    surface: str = "F.Cu",
    via_size: Optional[float] = None,
    via_drill: Optional[float] = None,
    stub_width: Optional[float] = None,
    clearance: Optional[float] = None,
    respect_keepouts: bool = True,
    retry: bool = True,
    min_pads: int = 8,
    timeout_s: float = 180.0,
    krt_dir: Optional[Path] = None,
    krt_python: Optional[str] = None,
) -> FanoutResult:
    """Run KRT dogbone fanout on ``pcb`` and return the escape copper as both
    DSN ``(type fix)`` injection objects and exact-geometry stamping records.

    Via/track geometry defaults to the board's ``Default`` netclass (so the
    escape copper is DRC-clean against the board's own min-hole/via/track rules);
    pass explicit values to override. Nets a ``.kicad_dru`` keep-out bars from
    track/via are auto-excluded when ``respect_keepouts`` (else the escape via
    trips ``items_not_allowed``). Resolves the KRT checkout + venv the same way
    :mod:`routability` does. With no fine-pitch parts the result is ``ok=True``
    but empty (a no-op pre-pass)."""
    pcb = Path(pcb).resolve()
    kdir = Path(krt_dir) if krt_dir else _find_krt_dir()
    if (script := _resolve_script(kdir, "qfp_dogbone_fanout.py")) is None:
        return FanoutResult(ok=False, reason=(
            "no KRT checkout found; the fanout script needs its board parser"))
    kpy = krt_python or _find_krt_python(kdir)
    if kpy is None:
        return FanoutResult(ok=False, reason="KRT venv python not found")

    rules = board_design_rules(pcb)
    via_size = rules["via_size"] if via_size is None else via_size
    via_drill = rules["via_drill"] if via_drill is None else via_drill
    stub_width = rules["track_width"] if stub_width is None else stub_width
    clearance = rules["clearance"] if clearance is None else clearance
    exclude = tuple(exclude_nets)
    if respect_keepouts:
        ko = keepout_disallowed_nets(pcb)
        exclude = tuple(dict.fromkeys((*exclude, *ko)))

    in_text = pcb.read_text()
    id2name = _net_id_to_name(in_text)
    seg_before = set(_parse_segments(in_text, id2name))
    via_before = set(_parse_vias(in_text, id2name))

    with (tempfile.TemporaryDirectory(prefix="kicad_mcp_fanout_") as td,
          shut_copy(pcb) as shut_pcb):
        out_pcb = Path(td) / f"{pcb.stem}.fanout.kicad_pcb"
        cmd = [
            kpy, str(script), str(shut_pcb), str(out_pcb),
            "--inner-layer", inner_layer, "--surface", surface,
            "--via-size", str(via_size), "--via-drill", str(via_drill),
            "--stub-width", str(stub_width), "--clearance", str(clearance),
            "--hole-to-hole-clearance", str(tool_hole_to_hole_mm(pcb)),
            "--exclude-nets", *krt_net_args.names(exclude),
        ]
        if components:
            cmd += ["--components", *components]
        if nets:
            cmd += ["--nets", *krt_net_args.names(nets)]
        if retry:
            cmd.append("--retry")
        try:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=timeout_s,
                                  env={**os.environ, **_krt_tools.tool_env(kdir)})
        except subprocess.TimeoutExpired as exc:
            return FanoutResult(ok=False, reason=f"fanout timed out after {timeout_s}s",
                                stderr=str(exc))
        if proc.returncode != 0 or not out_pcb.exists():
            return FanoutResult(ok=False, reason=_exit_reason(proc),
                                stderr=proc.stderr[-2000:])

        out_text = out_pcb.read_text()

    out_id2name = _net_id_to_name(out_text) or id2name
    segs = _parse_segments(out_text, out_id2name)
    vias = _parse_vias(out_text, out_id2name)
    new_segs = [segs[u] for u in segs if u not in seg_before]
    new_vias = [vias[u] for u in vias if u not in via_before]
    new_segs, new_vias, refused = keep_with_room(
        pcb, new_segs, new_vias, [vias[u] for u in vias if u in via_before], clearance=clearance)

    fixed_wires: list[FixedWire] = []
    copper = FanoutCopper()
    for s in new_segs:
        if not s["net"]:
            continue
        fixed_wires.append(FixedWire(
            net=s["net"], layer=s["layer"], width_mm=s["width"],
            points=[s["start"], s["end"]], wire_type="fix"))
        copper.segments.append(s)
    fixed_vias: list[FixedVia] = []
    for v in new_vias:
        if not v["net"]:
            continue
        fixed_vias.append(FixedVia(net=v["net"], at_mm=v["at"], wire_type="fix"))
        copper.vias.append(v)

    return FanoutResult(
        ok=True, components=_components_from_log(proc.stdout) or (components or []),
        fixed_wires=fixed_wires, fixed_vias=fixed_vias,
        copper=copper, n_dogbones=len(copper.vias), stderr=proc.stderr[-2000:],
        refused=refused,
    )


def _components_from_log(stdout: str) -> list[str]:
    m = re.search(r"Fine-pitch components:\s*\[([^\]]*)\]", stdout)
    if not m:
        return []
    return [t.strip().strip("'\"") for t in m.group(1).split(",") if t.strip()]


# ---------------------------------------------------------------------------
# stamping exact fanout copper onto the final routed board
# ---------------------------------------------------------------------------

import uuid as _uuid

_FANOUT_NS = _uuid.UUID("a1b2c3d4-e5f6-4708-9192-fa0017c0ffee")


def _det_uuid(seed: str) -> str:
    return str(_uuid.uuid5(_FANOUT_NS, seed))


def _net_token(name: str, name_to_id: dict[str, int], text: str) -> Optional[str]:
    """Numeric ``(net N)`` token when the board carries a net table; the name-form
    ``"NAME"`` (post-SES boards have no numeric table) when the board references
    that net by name; else ``None`` (don't stamp copper on an unknown net)."""
    if name in name_to_id:
        return str(name_to_id[name])
    if f'(net "{sexpr.escape(name)}")' in text:
        return f'"{name}"'
    return None


def stamp_fanout(pcb_text: str, copper: FanoutCopper) -> str:
    """Append the fanout escape copper to ``pcb_text`` as **locked** tracks/vias
    with their exact geometry. Net tokens are resolved to the board's convention
    (numeric vs name-form). Empty copper ⇒ unchanged (byte-identical)."""
    if not copper:
        return pcb_text
    name_to_id = {n: i for i, n in _net_id_to_name(pcb_text).items()}
    blocks: list[str] = []
    for s in copper.segments:
        tok = _net_token(s["net"], name_to_id, pcb_text)
        if tok is None:
            continue
        (x1, y1), (x2, y2) = s["start"], s["end"]
        u = _det_uuid(f"seg/{s['net']}/{x1:.4f}/{y1:.4f}/{x2:.4f}/{y2:.4f}/{s['layer']}")
        blocks.append(
            f"\t(segment\n\t\t(start {x1:.6f} {y1:.6f})\n\t\t(end {x2:.6f} {y2:.6f})\n"
            f"\t\t(width {s['width']:g})\n\t\t(layer \"{s['layer']}\")\n\t\t(locked yes)\n"
            f"\t\t(net {tok})\n\t\t(uuid \"{u}\")\n\t)"
        )
    for v in copper.vias:
        tok = _net_token(v["net"], name_to_id, pcb_text)
        if tok is None:
            continue
        x, y = v["at"]
        la, lb = v["layers"]
        u = _det_uuid(f"via/{v['net']}/{x:.4f}/{y:.4f}")
        blocks.append(
            f"\t(via\n\t\t(at {x:.6f} {y:.6f})\n\t\t(size {v['size']:g})\n"
            f"\t\t(drill {v['drill']:g})\n\t\t(layers \"{la}\" \"{lb}\")\n\t\t(locked yes)\n"
            f"\t\t(net {tok})\n\t\t(uuid \"{u}\")\n\t)"
        )
    if not blocks:
        return pcb_text
    idx = pcb_text.rstrip().rfind(")")
    return pcb_text[:idx] + "\n".join(blocks) + "\n" + pcb_text[idx:]


def stamp_fanout_file(pcb_path: Path | str, copper: FanoutCopper) -> bool:
    p = Path(pcb_path)
    original = p.read_text()
    out = stamp_fanout(original, copper)
    if out != original:
        p.write_text(out)
        return True
    return False


# ---------------------------------------------------------------------------
# fanout → KRT (the configuration that actually banks the dogbone win)
# ---------------------------------------------------------------------------

def fanout_then_krt(
    pcb: Path | str,
    out_pcb: Path | str,
    *,
    fanout_options: Optional[dict] = None,
    nets: Optional[list[str]] = None,
    options: Optional[dict] = None,
    timeout_s: float = 600.0,
    krt_dir: Optional[Path] = None,
    krt_python: Optional[str] = None,
) -> dict:
    """Escape fine-pitch pads with the dogbone fanout, then route with **KRT**.

    Measured 2026-06-20 (kit-dev): the fanout's completion win is *KRT-router-
    specific* — KRT's grid A\\* routes outward from the locked inner-layer escape
    vias (kit 96→145 nets routed), while Freerouting does **not** exploit
    pre-placed escape vias and gets worse. So the cooperative pairing that banks
    the dogbone win is *KRT fanout + KRT routes the escaped nets* — this function
    — not *fanout + FR* (:func:`orchestrator.autoroute(fanout_prepass=True)`,
    which is the as-specified-in-the-doc variant kept for the FR baseline).

    The escape copper is stamped **locked** onto the working board so KRT treats
    it as immovable existing copper and extends each net from its via landing.
    Returns ``{ok, pcb_out, fanout, backend_result}``."""
    import shutil

    from .routability import KiCadRoutingToolsBackend

    pcb = Path(pcb).resolve()
    out_pcb = Path(out_pcb).resolve()
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    fo = generate_fanout(pcb, krt_dir=krt_dir, krt_python=krt_python,
                         **(fanout_options or {}))
    # Stamp the (locked) escape copper onto a staging board, then let KRT route
    # from it into out_pcb (route_pcb copies its input → output, so input and
    # output must differ).
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_fankrt_") as td:
        staged = Path(td) / pcb.name
        shutil.copy(pcb, staged)
        # SR-1202: one implementation of "the rules travel with the board".
        # .kicad_pro only — KRT reads its netclasses; widening this to the
        # .kicad_dru would change what the routed board is graded against.
        stage_design_rules(staged, rules_from=pcb, exts=(".kicad_pro",))
        stage_design_rules(out_pcb, rules_from=pcb, exts=(".kicad_pro",))
        shut = shut_areas(staged, rules_from=pcb)      # no .kicad_dru beside KRT's board
        if fo.ok and fo.copper:
            stamp_fanout_file(staged, fo.copper)
        # route_pcb otherwise forces a 0.05 mm grid + 8 rip-ups, ~4x slower —
        # enough to time out a 1095-net board. Default to route.py's own
        # defaults (0.1 mm / 3), which route the escaped kit in <3 min.
        # No hole rule (#1018): the board's own .kicad_dru is not here, and a rule in it may
        # allow less than Board Setup, which KRT would then hold alone.
        opts = {"grid_step": 0.1, "max_ripup": 3, "hole_clearance_rule": False, **(options or {})}
        backend = KiCadRoutingToolsBackend(krt_dir=krt_dir, python=krt_python)
        br = backend.route_pcb(staged, out_pcb, nets=nets, options=opts,
                               timeout_s=timeout_s)
        reopen_areas(out_pcb, shut)
    return {"ok": br.ok, "pcb_out": str(out_pcb), "fanout": fo.to_dict(),
            "backend_result": br.to_dict()}
