"""DSN export + SES import by subprocess into KiCad's bundled Python.

This is the "path A" implementation: call ``pcbnew.ExportSpecctraDSN`` /
``pcbnew.ImportSpecctraSES`` in KiCad's own Python install.

Why subprocess: the ``pcbnew`` module is a SWIG binding that only loads in
KiCad's bundled Python 3.9, not in our venv. Rather than force users into
that interpreter, we spawn a short-lived subprocess and talk JSON.

Limitations (see /LIMITATIONS.md for full findings):
  - Depends on ``pcbnew.ExportSpecctraDSN`` / ``ImportSpecctraSES`` SWIG
    functions. Deprecated but present through KiCad 10.0.x.
  - Bundled Python path is hard-coded for macOS bundle at
    ``/Applications/KiCad/KiCad.app/...``. Override via ``KICAD_BUNDLED_PYTHON``.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Iterable, Optional

from silkrein.core.keepout_zone_flags import shut_copy

from . import pcbnew_probe as _pcbnew_probe
from .dsn_si import augment_dsn_text

_WORKER = Path(__file__).parent / "_pcbnew_worker.py"

_DEFAULT_MAC_PYTHON = (
    "/Applications/KiCad/KiCad.app/Contents/Frameworks/"
    "Python.framework/Versions/Current/bin/python3"
)

# Linux distributions ship KiCad's bundled Python under a few different
# paths depending on packaging (system-wide deb, AppImage extract, snap).
# These get checked after the macOS bundle; the env var trumps both.
_DEFAULT_LINUX_PYTHONS = (
    "/usr/bin/python3",        # system-wide installs put pcbnew into the system interp
    "/usr/local/bin/python3",
    "/opt/kicad/bin/python3",
    str(Path.home() / ".local/opt/kicad-10.0/usr/bin/python3"),
    # AppImage extracts ship a versioned interpreter only (no python3
    # symlink) — KiCad 10's bundles use 3.11.
    str(Path.home() / ".local/opt/kicad-10.0/usr/bin/python3.11"),
    "/snap/kicad/current/usr/bin/python3",
)


def find_kicad_python() -> str:
    """Find a Python interpreter with the ``pcbnew`` SWIG module.

    Resolution order: ``$KICAD_BUNDLED_PYTHON`` → macOS app bundle →
    conventional Linux paths → ``python3`` on PATH (probed for pcbnew
    importability before being accepted). Raises FileNotFoundError with
    install hints when none qualify — or ``PcbnewProbeTimeout`` (a
    FileNotFoundError AND a TimeoutError) when a candidate only timed out,
    so a loaded box is not reported as a missing KiCad (SR-2780).
    """
    env = os.environ.get("KICAD_BUNDLED_PYTHON")
    if env and Path(env).exists():
        return env
    if Path(_DEFAULT_MAC_PYTHON).exists():
        return _DEFAULT_MAC_PYTHON
    # Check Linux-conventional paths; each must EXIST AND have pcbnew —
    # the path existing alone isn't sufficient because a generic
    # /usr/bin/python3 won't have the SWIG module.
    candidates = [c for c in _DEFAULT_LINUX_PYTHONS if Path(c).exists()]
    # Last-ditch: maybe a `pcbnew`-capable python3 is on PATH.
    on_path = shutil.which("python3")
    if on_path:
        candidates.append(on_path)
    timed_out: list[str] = []
    for cand in dict.fromkeys(candidates):
        verdict = _pcbnew_probe.probe_pcbnew(cand)
        if verdict == "ok":
            return cand
        if verdict == "timeout":
            timed_out.append(cand)
    if timed_out:
        # SR-2780: a slow box is not a missing install — say which it was.
        raise _pcbnew_probe.timeout_error(timed_out)
    raise FileNotFoundError(
        "Could not locate a Python with the pcbnew SWIG module. "
        "Set KICAD_BUNDLED_PYTHON to a working python, install KiCad, "
        "or `pip install kicad` into your venv."
    )


def _probe_has_pcbnew(py: str) -> bool:
    return _pcbnew_probe.probe_pcbnew(py) == "ok"


def _run_worker(args: list[str]) -> dict:
    """Run the pcbnew worker in a subprocess with an isolated config dir.

    Isolating ``KICAD_CONFIG_HOME`` (and ``XDG_CONFIG_HOME`` as a fallback)
    points the subprocess's settings at a throwaway directory. Prevents the
    "User Settings" dialog flashing in the main KiCad app whenever our
    subprocess's bundled-pcbnew module touches the shared settings DB. The
    main KiCad instance continues to use the real config unchanged.
    """
    py = find_kicad_python()
    cmd = [py, str(_WORKER), *args]
    # Isolate config state per invocation. The directory holds nothing but
    # KiCad's synthesized settings DB — no artifact worth keeping — and its
    # lifetime is exactly the subprocess's, so this function owns it (SR-867:
    # the old comment claimed "tmp gc handles cleanup"; on this box tmp gc
    # never ran, and every DSN export left one behind).
    import tempfile
    cfg_dir = tempfile.mkdtemp(prefix="kicad_mcp_cfg_")
    env = dict(os.environ)
    env["KICAD_CONFIG_HOME"] = cfg_dir
    env["XDG_CONFIG_HOME"] = cfg_dir
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, env=env)
    finally:
        shutil.rmtree(cfg_dir, ignore_errors=True)
    # Worker's last line is JSON; wx/assertion warnings may precede it on stderr.
    try:
        last = proc.stdout.strip().splitlines()[-1]
        parsed = json.loads(last)
    except (IndexError, json.JSONDecodeError):
        parsed = {"ok": False, "error": "worker produced no parseable JSON"}
    parsed["_returncode"] = proc.returncode
    parsed["_stderr"] = proc.stderr
    return parsed


def export_dsn(pcb: Path | str, dsn_out: Path | str) -> dict:
    """Export a Specctra DSN from a .kicad_pcb file."""
    pcb = Path(pcb).resolve()
    dsn_out = Path(dsn_out).resolve()
    dsn_out.parent.mkdir(parents=True, exist_ok=True)
    # a DSN keep-out names no net: an area only some nets may enter is exported shut
    with shut_copy(pcb) as shut:
        result = _run_worker(["export_dsn", str(shut), str(dsn_out)])
    if result.get("ok") and dsn_out.exists():
        result["size_bytes"] = dsn_out.stat().st_size
    return result


def pad_dsn_clearances(dsn_path: Path | str, *, epsilon_um: float = 5.0) -> dict:
    """Bump every plain ``(clearance N)`` rule in a DSN by ``epsilon_um``.

    Freerouting honours the DSN clearance exactly, but its internal rounding
    can land copper a couple of µm *inside* KiCad's netclass clearance — e.g.
    the TPS25810 route shipped tracks at 0.1476-0.1482 mm against a 0.15 mm
    rule, 4 post-route DRC errors (found 2026-06-09). A small safety margin on
    the routing side makes "routed ⇒ DRC-clean" hold.

    Only the bare netclass/default clearances are padded; typed clearances
    (e.g. ``(clearance 37.5 (type smd_smd))``) stay untouched — those govern
    pin escapes on fine-pitch packages, where a pad could make escape
    impossible. DSN files are in µm (``(unit um)``). ``epsilon_um=0`` is a
    byte-identical no-op.
    """
    dsn_path = Path(dsn_path).resolve()
    if not epsilon_um:
        return {"ok": True, "path": str(dsn_path), "changed": False, "padded": 0}
    original = dsn_path.read_text()
    n = 0

    def _bump(m: "re.Match[str]") -> str:
        nonlocal n
        n += 1
        val = float(m.group(1)) + epsilon_um
        return f"(clearance {val:g})"

    padded = re.sub(r"\(clearance\s+([\d.]+)\s*\)", _bump, original)
    if padded != original:
        dsn_path.write_text(padded)
    return {"ok": True, "path": str(dsn_path), "changed": padded != original,
            "padded": n, "epsilon_um": epsilon_um}


def guard_dsn_via_hole_clearances(
    dsn_path: Path | str, *, hole_clearance_um: float = 250.0,
) -> dict:
    """Inflate thin-annulus via padstack shapes so Freerouting's copper-only
    clearance model also satisfies KiCad's **hole clearance** rule (SR-614).

    Freerouting keeps foreign copper ``(clearance N)`` away from a via's COPPER
    shape; it has no concept of the via's *hole*. KiCad's ``hole_clearance``
    constraint (0.25 mm board default) demands foreign copper stay clear of the
    hole EDGE, so a via padstack whose annular ring is thinner than
    ``hole_clearance − clearance`` lets FR legally park copper inside the hole
    clearance: the tps65263 wide-vip microvia (``Via[0-1]_300:150`` — 75 µm
    annulus, 150 µm class clearance) leaves foreign copper only
    ``150 + 75 = 225 µm`` from its hole — the measured 4 × ``hole_clearance``
    "actual 0.2250 mm" errors were FR's own GND vias at exactly class clearance
    from the locked microvias (0.6 mm centres: ``600 − 300 − 150 = 150`` copper
    gap, legal for FR; ``600 − 75 − 300 = 225`` hole-to-copper, illegal for
    KiCad). The build-time stamp filters can't see this — the offender is
    created BY the router.

    Fix on the routing side, like :func:`pad_dsn_clearances`: for every via
    padstack named ``Via[a-b]_<od>:<drill>_um`` whose annulus + the smallest
    plain class clearance falls short of ``hole_clearance_um``, bump its
    ``(shape (circle <layer> <od>))`` diameters to
    ``drill + 2·(hole_clearance − min_clearance)`` so FR's clearance-from-copper
    implies clearance-from-hole. Standard 600:300 padstacks (annulus 150) are
    untouched — boards without thin-annulus vias stay byte-identical. New vias
    FR places from an inflated padstack are simply spaced (and, via the SES
    echo, sized) a shade more generously — conservative in the same direction
    as the clearance margin. ``hole_clearance_um=0`` is a byte-identical no-op.

    Run AFTER :func:`pad_dsn_clearances` — the inflation is computed from the
    (possibly padded) clearances actually in the file, so the two compose to
    the exact same total standoff either way.
    """
    dsn_path = Path(dsn_path).resolve()
    if not hole_clearance_um:
        return {"ok": True, "path": str(dsn_path), "changed": False,
                "inflated": {}}
    original = dsn_path.read_text()
    # The binding standoff FR enforces is the smallest untyped class clearance
    # (typed ones like ``(type smd_smd)`` govern pad-pad escapes, not vias).
    plain = [float(v) for v in re.findall(r"\(clearance\s+([\d.]+)\s*\)", original)]
    if not plain:
        return {"ok": True, "path": str(dsn_path), "changed": False,
                "inflated": {}}
    min_clear = min(plain)
    inflated: dict[str, float] = {}

    def _fix_padstack(m: re.Match[str]) -> str:
        name, od, drill, body = m.group(1), float(m.group(2)), float(m.group(3)), m.group(4)
        annulus = (od - drill) / 2.0
        need = hole_clearance_um - min_clear
        if annulus >= need or need <= 0:
            return m.group(0)
        new_od = drill + 2.0 * need
        inflated[name] = new_od

        def _circle(c: re.Match[str]) -> str:
            # Only rewrite circles that carry the padstack's copper diameter
            # (numeric compare — the name says 300, the shape may say 300.0).
            if abs(float(c.group(2)) - od) > 0.01:
                return c.group(0)
            return f"(circle {c.group(1)} {new_od:g}"

        fixed = re.sub(r"\(circle\s+(" + _DSN_TOKEN + r")\s+([\d.]+)", _circle, body)
        return m.group(0).replace(body, fixed)

    guarded = re.sub(
        r'\(padstack\s+"(Via\[[^"]*\]_([\d.]+):([\d.]+)_um)"((?:\s*\(shape[^\n]*\))+)',
        _fix_padstack, original)
    if guarded != original:
        dsn_path.write_text(guarded)
    return {"ok": True, "path": str(dsn_path), "changed": guarded != original,
            "inflated": inflated, "min_clearance_um": min_clear,
            "hole_clearance_um": hole_clearance_um}


def hole_to_hole_floor_um(pcb: Path | str) -> float | None:
    """The board's own ``min_hole_to_hole`` floor, in µm, or ``None``.

    SR-1255 writes the fab floors into the ``.kicad_pro`` as DRC rules, so the
    board already carries the number the router has to respect. Reading it here
    is what makes :func:`guard_dsn_hole_to_hole` a no-op on boards that declare
    nothing and effective on the ones that do — rather than a global default
    somebody has to remember to pass.
    """
    pro = Path(pcb).with_suffix(".kicad_pro")
    if not pro.exists():
        return None
    try:
        doc = json.loads(pro.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    rules = (((doc.get("board") or {}).get("design_settings") or {})
             .get("rules") or {})
    val = rules.get("min_hole_to_hole")
    return float(val) * 1000.0 if isinstance(val, (int, float)) else None


def guard_dsn_hole_to_hole(
    dsn_path: Path | str, *, hole_to_hole_um: float = 0.0,
) -> dict:
    """Inflate via padstacks so FR's copper rule also satisfies KiCad's
    **hole-to-hole** floor (SR-1386) — the sibling of SR-614's hole-CLEARANCE guard.

    Freerouting has no concept of a drill. It keeps foreign copper ``C`` from a
    via's COPPER, so for two vias of outer diameter ``od`` and drill ``d`` it
    guarantees centres ``>= od + C`` and therefore a HOLE gap of only
    ``od + C - d`` (``= 2·annulus + C``). Nothing in the DSN expresses
    ``hole_to_hole`` at all, so where that quantity falls under the board's
    floor the router can legally drill a fab reject.

    MEASURED on tps61235_2layer (SR-1386, an 8th undeclared red in the
    freerouting lane for three nights): its only via padstack is
    ``Via[0-1]_600:300_um`` and the binding clearance is 150 µm, so FR may place
    holes ``600 + 150 - 300 = 450`` µm apart against a **499.5 µm** JLCPCB
    floor. The nightly's failing pair measured **480 µm** — inside exactly that
    ``[450, 499.5)`` window. The pre-route board is DRC-clean (0 hole_to_hole),
    so the offending hole is one the ROUTER adds, not one a generator misplaced.

    The fix is the SR-614 lever one rule over: require
    ``od >= d + (hole_to_hole - C)`` so FR's copper spacing implies the drill
    spacing. On the board above that is ``300 + (499.5 - 150) = 649.5`` µm
    against the stock 600.

    ``hole_to_hole_um=0`` (the default) is a byte-identical no-op, and so is any
    board whose padstacks already clear the floor — a standard 600:300 via at
    KiCad's 250 µm board default needs only 400 µm and is untouched. Run AFTER
    :func:`pad_dsn_clearances`, like the SR-614 guard, so the two compose off the
    clearances actually in the file.
    """
    dsn_path = Path(dsn_path).resolve()
    if not hole_to_hole_um:
        return {"ok": True, "path": str(dsn_path), "changed": False,
                "inflated": {}}
    original = dsn_path.read_text()
    plain = [float(v) for v in re.findall(r"\(clearance\s+([\d.]+)\s*\)", original)]
    if not plain:
        return {"ok": True, "path": str(dsn_path), "changed": False,
                "inflated": {}}
    min_clear = min(plain)
    inflated: dict[str, float] = {}

    def _fix_padstack(m: re.Match[str]) -> str:
        name, od, drill = m.group(1), float(m.group(2)), float(m.group(3))
        body = m.group(4)
        # what FR's copper rule currently guarantees between two of these holes
        reach = od + min_clear - drill
        if reach >= hole_to_hole_um:
            return m.group(0)
        new_od = drill + (hole_to_hole_um - min_clear)
        if new_od <= od:                      # already generous enough
            return m.group(0)
        inflated[name] = new_od

        def _circle(c: re.Match[str]) -> str:
            if abs(float(c.group(2)) - od) > 0.01:
                return c.group(0)
            return f"(circle {c.group(1)} {new_od:g}"

        fixed = re.sub(r"\(circle\s+(" + _DSN_TOKEN + r")\s+([\d.]+)", _circle, body)
        return m.group(0).replace(body, fixed)

    guarded = re.sub(
        r'\(padstack\s+"(Via\[[^"]*\]_([\d.]+):([\d.]+)_um)"((?:\s*\(shape[^\n]*\))+)',
        _fix_padstack, original)
    if guarded != original:
        dsn_path.write_text(guarded)
    return {"ok": True, "path": str(dsn_path), "changed": guarded != original,
            "inflated": inflated, "min_clearance_um": min_clear,
            "hole_to_hole_um": hole_to_hole_um}


def augment_dsn_file(
    dsn_path: Path | str,
    *,
    crosstalk_rules: Optional[Iterable] = None,
    keepout_areas: Optional[Iterable] = None,
    fixed_wires: Optional[Iterable] = None,
    fixed_vias: Optional[Iterable] = None,
    impedance_widths: Optional[Iterable] = None,
    board_keepouts: Iterable | None = None,
    isolation_rules: Iterable | None = None,
    layer_names: dict[str, str] | None = None,
) -> dict:
    """Rewrite an exported ``.dsn`` in place with Phase-16/17 routing constraints.

    Reads ``dsn_path``, injects crosstalk ``class_class`` clearances + switcher
    ``(keepout …)`` polygons + (Phase 17 D4) pre-routed ``(wire … (type fix))`` /
    ``(via …)`` fixed wiring + (SR-544) per-net impedance track widths
    (see :func:`dsn_si.augment_dsn_text`) + (SR-547) rewrites a declared
    ``board.keepouts`` region as the region minus the corridors its
    ``allow_nets`` need, and writes the
    result back. With nothing to inject the file is left **untouched** (the
    bytes-on-disk are not even rewritten), preserving the default-off
    byte-identical contract.

    ``isolation_rules`` (SR-751, :class:`dsn_si.IsolationClassRule`) adds one
    Specctra class per isolation DOMAIN and one ``class_class`` clearance per
    declared domain PAIR. Because a dropped safety distance is not something
    to discover from a log line, the written file is **read back and verified**
    (:func:`isolation_dsn.verify_isolation_dsn`) before this returns: a missing
    per-pair rule, or a set of rules that collapsed into one global widest
    clearance (SR-702), raises rather than routing.

    ``layer_names`` is the board's :func:`.plane_layers.board_layer_names`: a
    fixed wire's canonical layer is written as the DSN names it (#616).

    Returns ``{ok, path, changed, size_bytes}`` plus ``isolation`` when SR-751
    rules were injected.
    """
    dsn_path = Path(dsn_path)
    rules = list(crosstalk_rules or [])
    areas = list(keepout_areas or [])
    wires = list(fixed_wires or [])
    vias = list(fixed_vias or [])
    imped = list(impedance_widths or [])
    bkos = list(board_keepouts or [])
    iso = list(isolation_rules or [])
    if not rules and not areas and not wires and not vias and not imped \
            and not bkos and not iso:
        return {
            "ok": True, "path": str(dsn_path), "changed": False,
            "size_bytes": dsn_path.stat().st_size if dsn_path.exists() else 0,
        }
    original = dsn_path.read_text()
    augmented = augment_dsn_text(
        original, crosstalk_rules=rules, keepout_areas=areas,
        fixed_wires=wires, fixed_vias=vias, impedance_widths=imped,
        board_keepouts=bkos, isolation_rules=iso, layer_names=layer_names,
    )
    changed = augmented != original
    if changed:
        dsn_path.write_text(augmented)
    out = {
        "ok": True, "path": str(dsn_path), "changed": changed,
        "size_bytes": dsn_path.stat().st_size,
    }
    if iso:
        # Verify against the BYTES ON DISK, not the string we just built. The
        # whole point of this check is to catch a stage that dropped the
        # intent; trusting the in-memory value would only test the code path
        # that produced it.
        from .isolation_dsn import verify_isolation_dsn
        out["isolation"] = verify_isolation_dsn(dsn_path.read_text(), iso)
    return out


def import_ses(pcb_in: Path | str, ses: Path | str, pcb_out: Optional[Path | str] = None) -> dict:
    """Apply a SES file onto a board, saving to ``pcb_out`` (or overwriting ``pcb_in``)."""
    pcb_in = Path(pcb_in).resolve()
    ses = Path(ses).resolve()
    pcb_out = Path(pcb_out).resolve() if pcb_out else pcb_in
    pcb_out.parent.mkdir(parents=True, exist_ok=True)
    return _run_worker(["import_ses", str(pcb_in), str(ses), str(pcb_out)])


_DSN_TOKEN = r'"[^"]*"|[^\s()"]+'
_STRUCT_VIA_RE = re.compile(r'(\(via)((?:\s+(?:' + _DSN_TOKEN + r'))+)(\s*\))')


def _dsn_unquote(tok: str) -> str:
    return tok[1:-1] if tok.startswith('"') else tok


def restrict_dsn_routing_vias_text(text: str) -> tuple[str, dict]:
    """Keep only THROUGH padstacks in the structure's routing ``(via ...)`` list (SR-2117).

    pcbnew's DSN export lists every via padstack the board already carries as a
    via Freerouting may place. A recipe that stamps a blind microvia
    (tps65263's ``Via[0-1]_300:150_um``, F.Cu-In1.Cu, 0.15 mm drill) therefore
    offers it to the router. Freerouting 2.2.4 never chose it; 2.4.1 and 2.5.0
    do, and the SES brings it back as a blind via under the board's 0.3 mm
    minimum hole -- measured on the router bench, tps65263: 2.4.1 two and 2.5.0
    six ``drill_out_of_range`` errors, 2.2.4 none.

    A padstack is kept when its shapes reach the first AND last copper layer of
    the structure. The padstack definitions stay, so fixed wiring that uses a
    blind via still resolves; only the router's menu shrinks. When every listed
    via is through (the common case) -- or none is, so there is nothing safe to
    keep -- the text is returned unchanged (byte-identical).
    """
    head_end = min((i for i in (text.find("(placement"), text.find("(library"))
                    if i >= 0), default=len(text))
    head = text[:head_end]
    layers = [_dsn_unquote(m.group(1)) for m in re.finditer(
        r'\(layer\s+(' + _DSN_TOKEN + r')\s*\(type', head)]
    info: dict = {"copper_layers": len(layers), "kept": [], "removed": []}
    m = _STRUCT_VIA_RE.search(head)
    if m is None or len(layers) < 2:
        return text, info
    toks = re.findall(_DSN_TOKEN, m.group(2))
    spans: dict[str, set[str]] = {}
    for pm in re.finditer(r'\(padstack\s+(' + _DSN_TOKEN + r')(.*?)\(attach', text, re.DOTALL):
        spans[_dsn_unquote(pm.group(1))] = {_dsn_unquote(x) for x in re.findall(
            r'\(shape\s+\(\w+\s+(' + _DSN_TOKEN + r')', pm.group(2))}
    want = {layers[0], layers[-1]}
    keep = [t for t in toks if want <= spans.get(_dsn_unquote(t), set())]
    info["kept"] = [_dsn_unquote(t) for t in keep]
    info["removed"] = [_dsn_unquote(t) for t in toks if t not in keep]
    if not info["removed"] or not keep:
        return text, info
    new = m.group(1) + "".join(" " + t for t in keep) + m.group(3)
    return text[:m.start()] + new + text[m.end():], info


def restrict_dsn_routing_vias(dsn_path: Path | str) -> dict:
    """File form of :func:`restrict_dsn_routing_vias_text`; rewrites only on a change."""
    path = Path(dsn_path)
    text = path.read_text()
    new, info = restrict_dsn_routing_vias_text(text)
    if new != text:
        path.write_text(new)
    return info


class UnbalancedDsnFormError(ValueError):
    """A DSN form opened at ``offset`` never closes (SR-2684's image fold)."""

    def __init__(self, offset: int):
        super().__init__(f"unbalanced DSN form at offset {offset}")
        self.offset = offset


def _sexpr_end(text: str, start: int) -> int:
    """Index one past the ``)`` that closes the form opening at ``text[start]``."""
    depth, quoted = 0, False
    for i in range(start, len(text)):
        c = text[i]
        if c == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
    raise UnbalancedDsnFormError(start)


def _dsn_blocks(text: str, keyword: str) -> list[tuple[int, int, str]]:
    """``(start, end, name)`` of every balanced ``(keyword NAME ...)`` block."""
    return [(m.start(), _sexpr_end(text, m.start()), m.group(1))
            for m in re.finditer(r'\(' + keyword + r'\s+(' + _DSN_TOKEN + r')', text)]


def _without_outlines(body: str) -> str:
    """``body`` with every ``(outline ...)`` form (and the blank run before it)
    removed, however many lines it spans."""
    out, pos = [], 0
    for m in re.finditer(r'\s*\(outline\s', body):
        if m.start() < pos:
            continue
        out.append(body[pos:m.start()])
        pos = _sexpr_end(body, body.index("(", m.start()))
    out.append(body[pos:])
    return "".join(out)


_SPLIT_SUFFIX_RE = re.compile(r'::\d+$')
_PLACE_ROW_RE = re.compile(r'\(place\s')


def fold_split_dsn_images_text(text: str) -> tuple[str, dict]:
    """Fold pcbnew's ``<image>::N`` copies back into ``<image>`` (SR-2684).

    pcbnew's Specctra export gives two instances of one footprint separate
    images whenever their exported shapes differ, and an ``(outline ...)``
    taken from a courtyard (or fab) rectangle starts at a different vertex on a
    rotated instance than on an unrotated one. Since SR-2116 every catalog
    footprint carries a courtyard, so identical 0805s at 0 deg and 90 deg land
    in ``C_0805`` and ``C_0805::1``. The outline is no routing constraint, but
    the split reorders the components Freerouting reads: rail_ladder_2 went
    from 0 to 4 vias with placement identical.

    Only a ``<base>::N`` image folds, and only into an image of the same base
    name whose body, outlines removed, is byte-identical: the same pins at the
    same footprint-local offsets, the same padstacks, the same keepouts. The
    unsuffixed ``<base>`` is preferred, then the earliest match. A split whose
    pins differ is a real variant and is kept. The folded image and its
    component are removed; the component's ``place`` rows move, in order, to
    the end of the target's component. A split image with no component (or a
    target without one) is left alone. Returns ``(text, {"folded": {split:
    target}})``; the text is unchanged when nothing folds.
    """
    info: dict = {"folded": {}}
    images = _dsn_blocks(text, "image")
    comps = {_dsn_unquote(tok): (s, e) for s, e, tok in _dsn_blocks(text, "component")}
    groups: dict[str, list[tuple[str, str]]] = {}   # base -> [(name, body sans outlines)]
    for s, e, tok in images:
        name = _dsn_unquote(tok)
        blk = text[s:e]
        body = _without_outlines(blk[blk.index(tok) + len(tok):])
        groups.setdefault(_SPLIT_SUFFIX_RE.sub("", name), []).append((name, body))
    target: dict[str, str] = {}
    for base, members in groups.items():
        bodies = dict(members)
        order = sorted((n for n, _ in members), key=lambda n: n != base)
        for name, body in members:
            if name == base or name not in comps:
                continue
            into = next((c for c in order if c != name and c not in target
                         and c in comps and bodies[c] == body), None)
            if into is not None:
                target[name] = into
    if not target:
        return text, info
    info["folded"] = dict(target)
    edits: list[tuple[int, int, str]] = []          # (start, end, replacement)
    moved: dict[str, list[str]] = {}
    for name, into in target.items():
        s, e = comps[name]
        blk = text[s:e]
        rows = [blk[m.start():_sexpr_end(blk, m.start())] for m in _PLACE_ROW_RE.finditer(blk)]
        moved.setdefault(into, []).extend(rows)
        edits.append((text.rindex("\n", 0, s), e, ""))   # its leading newline + indent too
    for s, e, tok in images:
        if _dsn_unquote(tok) in target:
            edits.append((text.rindex("\n", 0, s), e, ""))
    for into, rows in moved.items():
        s, e = comps[into]
        blk = text[s:e]
        indent = re.search(r'\n([ \t]*)\(place', blk)
        pad = indent.group(1) if indent else "      "
        at = s + blk.rindex(")")
        last = s + blk.rindex(")", 0, blk.rindex(")")) + 1      # end of its last row
        at = last if text[last:at].strip() == "" else at
        edits.append((at, at, "".join(f"\n{pad}{r}" for r in rows)))
    out = text
    for s, e, rep in sorted(edits, key=lambda t: (t[0], t[1]), reverse=True):
        out = out[:s] + rep + out[e:]
    return out, info


def fold_split_dsn_images(dsn_path: Path | str) -> dict:
    """File form of :func:`fold_split_dsn_images_text`; rewrites only on a change."""
    path = Path(dsn_path)
    text = path.read_text()
    new, info = fold_split_dsn_images_text(text)
    if new != text:
        path.write_text(new)
    return info
