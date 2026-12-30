"""Freerouting backend — invokes freerouting-X.Y.Z.jar as a subprocess.

Jar resolution (SR-2117), first hit wins:

1. ``FREEROUTING_JAR`` — an explicit jar (an A/B, a co-development build);
2. the **pinned** release, :data:`PINNED_FREEROUTING_VERSION`, provisioned at
   :func:`provisioned_jar_path` by ``.github/provision_freerouting.py``
   (download + SHA-256 check) — the jar every box and the CI runner route with;
3. the jar the Freerouting KiCad plugin ships (KiCad's PCM, 2.2.4 as of KiCad
   10.0), under ``~/Documents/KiCad/<ver>/3rdparty/plugins/...`` or
   ``~/.local/share/kicad/<ver>/3rdparty/plugins/...`` — the fallback for a box
   that has not run the provisioner.

Java requirement: JRE 25 for 2.2+ (the pinned 2.5.0 is class-file major 69),
21 for 2.0/2.1. The plugin auto-provisions one under
``/tmp/freerouting/jre`` on first GUI invocation — we look there first, then
fall back to whatever ``java`` is on PATH. If neither is usable, ``available()``
returns a clear diagnostic.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from .. import router_settings as _settings
from .base import AutorouterResult

if TYPE_CHECKING:
    # SR-601: named in the capabilities() return annotation below.
    from .base import BackendCapabilities


# Freerouting 2.x reads freerouting.json from its --user_data_path dir on
# startup. This config disables the GUI + telemetry dialogs — particularly
# the "User Settings / Enter your email address" modal that flashes over the
# user's KiCad session when Freerouting runs headfully. Keys were extracted
# from the jar's settings classes (GuiSettings, UserProfileSettings,
# UsageAndDiagnosticDataSettings — all annotated with Gson @SerializedName).
# Freerouting renamed every settings key between the 2.0/2.1 and 2.2.x schemas
# (e.g. ``userProfileSettings`` → ``profile``, ``userId`` → ``profile.id``,
# ``guiSettings`` → ``gui``). Gson ignores unknown keys, so we write BOTH
# schemas in one file — each jar version reads its own keys and skips the
# other. This keeps the backend working across versions without sniffing.
#
# The load-bearing 2.2.x addition is ``profile.id``: 2.2.4 dereferences
# ``profile.id.length()`` in ``main()`` and throws NullPointerException when
# it's null (the field is absent in the 2.0/2.1 schema). A fixed zero-UUID
# keeps it non-null, anonymous, and stable across runs.
_HEADLESS_FREEROUTING_CONFIG: dict = {
    # --- 2.0 / 2.1 schema (camelCase) ---
    "guiSettings": {
        "enabled": False,
        "running": False,
        "exitWhenFinished": True,
        "dialog_confirmation_timeout": 0,
    },
    "userProfileSettings": {
        "allow_telemetry": False,
        "allow_contact": False,
        "email": "",
    },
    "usageAndDiagnosticData": {
        "disable_analytics": True,
    },
    # --- 2.2.x schema (short / snake_case keys) ---
    "gui": {
        "enabled": False,
        "dialog_confirmation_timeout": 0,
    },
    "profile": {
        "id": "00000000-0000-0000-0000-000000000000",
        "email": "",
        "allow_telemetry": False,
        "allow_contact": False,
    },
    "usage_and_diagnostic_data": {
        "disable_analytics": True,
    },
}


def _write_headless_config(cfg_dir: Path, version: Optional[str] = None,
                           fanout: bool | None = None,
                           copper_to_edge_um: float | None = None,
                           hole_clearance_um: float | None = None) -> None:
    """Drop a headless freerouting.json into ``cfg_dir`` before launch.

    ``version`` stamps the config schema version. Without it, Freerouting 2.2.x
    treats the file as "very old", warns, and RESETS unknown settings to their
    defaults — which re-enables the GUI we're trying to suppress. Pass the
    detected jar version so the config is accepted as current.

    ``fanout`` toggles Freerouting 2.3+'s SMD fanout pre-pass (`BatchFanout`).
    It has **no CLI flag**; the only switch is `router.fanout.enabled` here.

    ⚠ SR-1454, CORRECTED: `enabled` is a nullable `java.lang.Boolean` left ``null``
    by the constructor, and **null behaves as ON**. Measured on 2.4.1, same DSN:

        key absent (null) -> "Fanout stage" x2, out.ses 6432   <- pre-pass RUNS
        enabled: false    -> "Fanout stage" x0, out.ses 6298
        enabled: true     -> "Fanout stage" x2, out.ses 6432

    So `None` (the default, and what 2.2.x needs — it has no such setting) leaves
    2.3+ running the pre-pass. The nullable field made it look opt-in; it is
    opt-OUT. `False` is the only way to get a control arm, and an A/B of
    None-vs-True measures nothing.

    ``copper_to_edge_um`` sets 2.3+'s copper-to-board-edge clearance override
    (`router.copper_to_edge_clearance_um`, micrometres). ⚠ SR-1454: same shape as
    fanout — `RouterSettings.copperToEdgeClearanceUm` is a nullable
    `java.lang.Double` and the constructor never assigns it (`javap` shows it
    only instantiating optimizer/scoring/fanout), so the override is UNREACHABLE
    unless this writes it. That is the setting SR-1051's DSN keep-out ring exists
    to work around, so anyone comparing the two must set this rather than assume
    the jar honours the board's edge rule.

    ``hole_clearance_um`` is the same field family — `RouterSettings.holeClearanceUm`,
    a nullable `java.lang.Double` the constructor never assigns — so until SR-1508
    Freerouting was never told a hole-to-hole minimum on any board we route. The
    62 DRC reports from SR-1454's benches carry **123 `holes_co_located` warnings**,
    every one a pair of same-net vias drilled at the same point. They are
    warnings, so `drc_errors` never showed them.

    ⚠ For all three of these keys: `None` leaves the key out, which is the JAR'S
    default — and SR-1454 measured that the jar's default is not necessarily "off"
    (`fanout`'s null behaves as ON). Never infer the default from the explicit
    zero/false arm; bench absent / 0 / a real value as three arms.
    """
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg = dict(_HEADLESS_FREEROUTING_CONFIG)
    if any(v is not None for v in (fanout, copper_to_edge_um,
                                   hole_clearance_um)):
        router = dict(cfg.get("router") or {})
        if fanout is not None:
            router["fanout"] = {**(router.get("fanout") or {}),
                                "enabled": bool(fanout)}
        if copper_to_edge_um is not None:
            router["copper_to_edge_clearance_um"] = float(copper_to_edge_um)
        if hole_clearance_um is not None:
            router["hole_clearance_um"] = float(hole_clearance_um)
        cfg["router"] = router
    if version and version != "unknown":
        cfg = {"version": version, **cfg}
    (cfg_dir / "freerouting.json").write_text(
        json.dumps(cfg, indent=2) + "\n"
    )


# Plugin install locations differ by platform: macOS ships the jar under
# ~/Documents/KiCad, Linux's PCM puts it under ~/.local/share/kicad. Glob both.
_PLUGIN_JAR_GLOBS = (
    "Documents/KiCad/*/3rdparty/plugins/app_freerouting_kicad-plugin/jar/freerouting-*.jar",
    ".local/share/kicad/*/3rdparty/plugins/app_freerouting_kicad-plugin/jar/freerouting-*.jar",
)
#: SR-2117 — the Freerouting release kicad_mcp routes with. Measured against the
#: PCM's 2.2.4 on the router bench + the SR-2071/SR-2089 repro board before the
#: switch (``design/router_bench/2026-10-30-2117-fr250.md``). #510: 2.6.0, whose
#: fanout stage no longer necks tracks below the class width when automatic
#: neck-down is off (2.5.0 left 0.15 mm ``track_width`` errors under a 0.2 mm
#: minimum; upstream b51633f0), re-measured against 2.5.0 in
#: ``design/router_bench/2026-12-21-510-freerouting-2.6.0.md``.
#: ``.github/provision_freerouting.py`` downloads it from the URL below and
#: refuses a file whose SHA-256 differs (GitHub's asset digest; the release's
#: ``-checksums.txt`` covers only the CLI archives, not the jar).
PINNED_FREEROUTING_VERSION = "2.6.0"
PINNED_FREEROUTING_SHA256 = (
    "a2929fe37767a71d119f52ac99a1615a9aa2b0538742fa514ddafd72a7785729")
PINNED_FREEROUTING_URL = (
    "https://github.com/freerouting/freerouting/releases/download/"
    f"v{PINNED_FREEROUTING_VERSION}/freerouting-{PINNED_FREEROUTING_VERSION}.jar")

# The plugin auto-provisions a JRE under /tmp/freerouting/jre on first GUI run.
# Match any JDK major (2.0/2.1 fetched 21; 2.2.x fetches 25) on both layouts.
_PLUGIN_JRE_GLOBS = (
    "/tmp/freerouting/jre/jdk-*/Contents/Home/bin/java",  # macOS layout
    "/tmp/freerouting/jre/jdk-*/bin/java",                # Linux layout
)

#: SR-1454 — the ONE definition of "is a Freerouting job already running here".
#:
#: Freerouting is a shared, single-slot resource on this box, so every bench
#: refuses to start while another run holds it. The naive predicate for that is
#: `pgrep -f "java.*freerouting"`, and it is WRONG in a way that is very easy to
#: miss: `pgrep -f` matches the whole command line of EVERY process, so it also
#: matches the shell that is launching the bench. The documented way to bench a
#: specific jar is
#:
#:     FREEROUTING_JAVA=.../bin/java router_bench.py ... --fr-jar .../freerouting-2.4.1.jar
#:
#: whose command line contains `java` ... `freerouting` — so the guard reports
#: the caller as the conflict and the bench refuses **itself**. SR-1064 already hit
#: this from the other side (a pytest `-m "not freerouting"` from another
#: session) and hardened `pcb_bench._fr_busy`; keeping that hardening in one
#: script is what let `router_bench` ship the naive version. It now lives here so
#: there is exactly one predicate.
#:
#: A real job is a JVM actually running the jar. We therefore require
#: `java ... freerouting<something>.jar`, and drop this process and its
#: ancestors so a bench can never see itself.
#: ⚠ `-jar` must be a FLAG (whitespace before it). The caller passes
#: `--fr-jar <path>`, whose "-jar" is preceded by "r" — so a sibling shell
#: that merely typed the bench command is not mistaken for a running job.
_FR_JOB_RE = re.compile(r"java\S*\s(?:.*\s)?-jar\s+\S*freerouting[^\s]*\.jar")

#: SR-1993 — the second kind of job: the KiCadRoutingTools bench's Freerouting leg.
#:
#: `fr_bench` is not a script. It is the prefix of the temp dir
#: `references/KiCadRoutingTools/bench/run_fr.py` routes in
#: (`tempfile.TemporaryDirectory(prefix="fr_bench_")`), and that run is exactly
#: two processes:
#:
#:     <venv>/bin/python <krt>/bench/run_fr.py IN.kicad_pcb OUT.kicad_pcb --clearance …
#:     <jdk>/bin/java -jar <jar> -de /tmp/fr_bench_<x>/<board>.dsn -do …
#:         --user_data_path=/tmp/fr_bench_<x>/freerouting_cfg …
#:
#: The rule used to be `"fr_bench" in cmd` over whatever `pgrep -f freerouting`
#: listed. That is a substring over a whole command line again — the SR-1454 trap
#: one clause over. Measured against a childless sleeper spawned with the argv
#: `tail-like-watcher freerouting.log /tmp/fr_bench_abc/notes`: reported as a
#: running router. A log tail, an editor or a session's watcher loop naming both
#: words made every bench refuse and made `route_serial.py` wait, holding the
#: box-wide route lock. And it could not see the python leg at all, whose argv
#: names neither word — the one process the clause was written for.
#:
#: So a runner is identified by WHAT IS EXECUTING, argv[0], not by what the line
#: mentions: a `java` whose arguments reach into an `fr_bench_*` directory (this
#: also covers a jar that `FREEROUTING_JAR` points at under another file name,
#: which `_FR_JOB_RE` cannot see), or a `python` whose SCRIPT is `run_fr.py`.
_FR_PGREP = r"freerouting|fr_bench_|run_fr\.py"
_FR_BENCH_DIR_RE = re.compile(r"(?:^|[\s=:/])fr_bench_[^\s/]*/")
_FR_BENCH_SCRIPT = "run_fr.py"
_PYTHON_EXE_RE = re.compile(r"python(?:\d+(?:\.\d+)*)?$")
#: interpreter options that consume the NEXT token as their value
_PY_OPTS_WITH_VALUE = {"-W", "-X", "--check-hash-based-pycs"}


def _is_fr_bench_runner(cmd: str) -> bool:
    """Is this command line a KiCadRoutingTools `bench/run_fr.py` run (SR-1993)?

    ``cmd`` is a `pgrep -a` command line with the pid already removed. Either
    leg of the run counts — see `_FR_BENCH_DIR_RE` for what they look like and
    why nothing else does.
    """
    toks = cmd.split()
    if not toks:
        return False
    exe = toks[0].rsplit("/", 1)[-1]
    if exe == "java":
        return bool(_FR_BENCH_DIR_RE.search(cmd))
    if not _PYTHON_EXE_RE.fullmatch(exe):
        return False               # tail, vim, bash -c '…', a watcher: not a runner
    skip = False
    for tok in toks[1:]:
        if skip:
            skip = False
        elif tok in ("-c", "-m", "-"):
            return False           # code/module from the command line: no script
        elif tok in _PY_OPTS_WITH_VALUE:
            skip = True
        elif not tok.startswith("-"):
            # the first positional IS the script; everything after is its argv
            return tok.rsplit("/", 1)[-1] == _FR_BENCH_SCRIPT
    return False


def _self_and_ancestors() -> set[str]:
    """PIDs of this process and its parents — a bench must not match itself.

    Self and the immediate parent come from ``os``, which cannot fail; the rest
    of the chain is a best-effort ``/proc`` walk.

    ⚠ SR-1454: the walk alone is NOT enough. On a hardened ``/proc`` (measured on
    the CI runner: `assert '13800' in {'13802'}` — the very first `/proc/<pid>/stat`
    read raised, so the set held only self) the launching shell would stop being
    excluded and the guard could once again report the caller as the conflict.
    The parent is exactly the process that carries the `--fr-jar …freerouting…`
    command line, so it must not depend on `/proc` being readable.
    """
    pids = {str(os.getpid()), str(os.getppid())}
    pid = os.getppid()
    for _ in range(24):            # bounded: never walk a cycle
        if pid <= 1:
            break
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            pid = int(stat.rsplit(")", 1)[1].split()[1])
        except Exception:
            break                  # /proc unreadable — self+parent still hold
        pids.add(str(pid))
    return pids


def freerouting_busy() -> str:
    """Command lines of real Freerouting jobs on this box (empty when free).

    Callers refuse to start (or wait) while this is non-empty. A job is a JVM
    running the Freerouting jar (`_FR_JOB_RE`) or a KiCadRoutingTools
    `bench/run_fr.py` run (`_is_fr_bench_runner`, SR-1993) — in both cases a
    process that IS a router, never one whose command line mentions one.
    """
    try:
        out = subprocess.run(["pgrep", "-a", "-f", _FR_PGREP],
                             stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, check=False).stdout
    except Exception:
        return ""
    mine = _self_and_ancestors()
    hits = []
    for ln in out.splitlines():
        pid, _, cmd = ln.partition(" ")
        if pid in mine or "pgrep" in cmd:
            continue
        if _FR_JOB_RE.search(cmd) or _is_fr_bench_runner(cmd):
            hits.append(ln)
    return "\n".join(hits)


# Common JVM install locations to scan when the system `java` is too old for the
# jar (Freerouting 2.2.x needs Java 25, but the distro default is often an older
# LTS). We probe each and pick the newest, so a side-installed JDK (e.g.
# ~/.local/opt/jdk25) is found without anyone having to set FREEROUTING_JAVA.
_EXTRA_JAVA_GLOBS = (
    "~/.local/opt/*/bin/java",
    "~/.local/opt/*/*/bin/java",
    "/usr/lib/jvm/*/bin/java",
    "/opt/*/bin/java",
    "~/.sdkman/candidates/java/*/bin/java",
)

# Freerouting 2.2.x is compiled for Java 25; 2.0/2.1 ran on Java 21. Map a
# detected jar version to the minimum JRE major it can launch under, so
# available() can reject an incompatible runtime instead of failing cryptically
# deep inside the route with an UnsupportedClassVersionError.
def _min_java_major(jar_version: str) -> int:
    try:
        major, minor = (int(x) for x in jar_version.split(".")[:2])
    except (ValueError, AttributeError):
        return 21
    return 25 if (major, minor) >= (2, 2) else 21


def _java_major(java_path: str) -> Optional[int]:
    """Best-effort major version of a java binary; None if it can't be probed."""
    try:
        r = subprocess.run([java_path, "-version"], stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=5)
    except Exception:
        return None
    blob = (r.stderr or "") + (r.stdout or "")
    m = re.search(r'version "(\d+)', blob)
    return int(m.group(1)) if m else None


def provisioned_jar_dir() -> Path:
    """Where ``.github/provision_freerouting.py`` puts the pinned jar:
    ``$FREEROUTING_HOME`` or ``~/.local/opt/freerouting``."""
    env = os.environ.get("FREEROUTING_HOME")
    return Path(env).expanduser() if env else Path.home() / ".local/opt/freerouting"


def provisioned_jar_path() -> Path:
    """The pinned release's path under :func:`provisioned_jar_dir`."""
    return provisioned_jar_dir() / f"freerouting-{PINNED_FREEROUTING_VERSION}.jar"


def _find_jar() -> Optional[Path]:
    """``FREEROUTING_JAR`` → the provisioned pinned jar → the KiCad PCM jar (SR-2117).

    Only the PINNED version is taken from the provisioned dir: other jars that
    sit beside it (an old 2.1.0 that dies at ``export_dsn``, a 2.4.1 kept for
    A/Bs) are never picked up by accident."""
    env = os.environ.get("FREEROUTING_JAR")
    if env and Path(env).exists():
        return Path(env)
    pinned = provisioned_jar_path()
    if pinned.is_file():
        return pinned
    matches: list[Path] = []
    for pattern in _PLUGIN_JAR_GLOBS:
        matches += sorted(Path.home().glob(pattern))
    return matches[-1] if matches else None


def _find_java() -> Optional[str]:
    from glob import glob
    env = os.environ.get("FREEROUTING_JAVA")
    if env and Path(env).exists():
        return env
    # Prefer the plugin's auto-provisioned JRE if present.
    for pattern in _PLUGIN_JRE_GLOBS:
        hits = sorted(glob(pattern))
        if hits:
            return hits[-1]
    # Otherwise gather every discoverable java -- the one on PATH plus common JVM
    # install dirs -- and pick the HIGHEST major version. Freerouting 2.2.x needs
    # Java 25 while the distro default is often an older LTS, so choosing the
    # newest available auto-satisfies the jar without requiring FREEROUTING_JAVA.
    candidates: list[str] = []
    on_path = shutil.which("java")
    if on_path:
        candidates.append(on_path)
    for pattern in _EXTRA_JAVA_GLOBS:
        candidates += glob(str(Path(pattern).expanduser()))
    best, best_major, seen = None, -1, set()
    for c in candidates:
        real = os.path.realpath(c)
        if real in seen:
            continue
        seen.add(real)
        major = _java_major(c)  # None if it isn't a real runtime (e.g. macOS stub)
        if major is not None and major > best_major:
            best, best_major = c, major
    return best


def board_min_track_um(pcb: Path | str) -> float | None:
    """The board's minimum track width in um, from its ``.kicad_pro``
    (``board.design_settings.rules.min_track_width``, mm); None if unreadable.
    SR-2117: the width a 2.5+ Freerouting may neck a failed connection down to."""
    pro = Path(pcb).with_suffix(".kicad_pro")
    try:
        doc = json.loads(pro.read_text(encoding="utf-8-sig"))
        mm = doc["board"]["design_settings"]["rules"]["min_track_width"]
        return round(float(mm) * 1000.0, 3) if float(mm) > 0 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


#: Freerouting halves a width in DSN units (0.1 um, ``(resolution um 10)``) and
#: truncates, so only even multiples come back as asked.
_DSN_WIDTH_STEP_UM = 0.2


def neck_width_arg_um(min_um: float) -> float:
    """The narrowest width at or above ``min_um`` that Freerouting reproduces (#456).

    A 3.5 mil board minimum (88.9 um, ``jlcpcb_hdi_6layer``) is 889 DSN units; asked for
    88.9, the jar lays 2 x 444 = 88.8 um and KiCad's DRC calls every segment of the
    retried net a ``track_width`` error. 89.0 um comes back as 89.0."""
    return round(math.ceil(round(float(min_um) / _DSN_WIDTH_STEP_UM, 6)) * _DSN_WIDTH_STEP_UM, 3)


def _jar_version_tuple(version: str) -> tuple[int, ...]:
    """``"2.5.0"`` → ``(2, 5, 0)``; ``()`` for ``"unknown"`` / unparsable."""
    return tuple(int(x) for x in re.findall(r"\d+", version or "")[:3])


def fanout_via_args(options: dict) -> list[str]:
    """Keep 2.5's fanout stage on each net class's own via (#292).

    Freerouting's SMD fanout pre-pass has a setting the autorouter proper does
    not: ``router.fanout.fallback_to_board_vias``, ``true`` in the jar's
    defaults. With it on, ``RoutingBoard.fanout`` appends every via of the
    board's FIRST via rule (the structure-level ``(via ...)`` list, built with
    the default clearance class) to the via rule of the pin's net class. So a
    class that says ``(use_via "Via[0-1]_800:400_um")`` can still be fanned
    out through ``Via[0-1]_600:300_um``, spaced by the default class's
    clearance instead of its own.

    ``pcbnew.ImportSpecctraSES`` then sizes that via from the padstack's
    circle and drills it from the NET CLASS, so the board gets a via neither
    side described. Measured on rs485_node: a ``+5V`` (HighCurrent_Power,
    0.8 / 0.4 mm, 0.2 mm clearance) fanout via came back as 0.645 mm copper on
    a 0.4 mm drill, a 0.1225 mm annulus under the 0.13 mm minimum, and on the
    poured build 0.1821 mm from a foreign track. With the fallback off the
    same DSN routes every ``+5V`` via as ``800:400`` and still closes.

    A class with no via of its own is unaffected: a DSN class without
    ``use_via`` inherits the default via rule, which is not empty.
    ``options={"fanout_fallback_to_board_vias": True}`` restores the jar's
    default for a control arm.
    """
    if options.get("fanout_fallback_to_board_vias"):
        return []
    return ["--router.fanout.fallback_to_board_vias=false"]


def freerouting_cli_args(version: str, dsn_path: Path, ses_path: Path,
                         cfg_dir: Path, options: dict) -> list[str]:
    """The jar's argv after ``java -jar <jar>`` — version-aware since SR-2117.

    Load-bearing for every version: ``--user_data_path`` (the headless
    ``freerouting.json``), ``-host`` (a known integration, no profile prompt)
    and single-threaded optimisation — Freerouting's own log warns that the
    multi-threaded optimiser generates clearance violations.

    ⚠ SR-2117, measured on 2.5.0 (and present in 2.4.1's ``CliSettings``): ``-mt``
    now maps to ``router.max_threads`` — the AUTOROUTER's pool, which is
    single-threaded anyway — while the optimiser reads
    ``router.optimizer.max_threads``, defaulting to cores − 1. With ``-mt 1``
    alone 2.5.0 logs ``optimizer.max_threads=23`` on this 24-core box; adding
    ``--router.optimizer.max_threads=1`` makes it log ``=1``. So 2.4+ gets both.
    2.5.0 also deprecates ``-mp`` (it still works, with a WARN) for
    ``--router.autorouter.max_passes``, which 2.4.1 rejects as an unknown
    property — so the new spelling is 2.5+ only.

    2.5+ also gets ``--router.fanout.fallback_to_board_vias=false``
    (:func:`fanout_via_args`, #292): the fanout stage otherwise places the
    board's default via on a net whose class names a different one.
    """
    v = _jar_version_tuple(version)
    threads = str(options.get("threads", 1))
    args = ["-de", str(dsn_path), "-do", str(ses_path),
            f"--user_data_path={cfg_dir}",
            "-host", str(options.get("host", "kicad-mcp")),
            # Override via options={"threads": N} if needed.
            "-mt", threads]
    if v >= (2, 4):
        args.append(f"--router.optimizer.max_threads={threads}")
    if v >= (2, 5):
        # SR-2117: 2.5.0's automatic neck-down takes its width from the PIN, not
        # the board (pwm555: CAP_NODE at 0.15 mm under the 0.2 mm minimum, a
        # `track_width` DRC error); the key was dead in 2.2.4. Off — and a
        # connection that fails at class width is retried at `neck_width_um`,
        # which the orchestrator sets to the board's own minimum track width
        # (bq25622/adp5052/tps65263/tps546c23: 9 open, vs 14 with the jar's
        # neck-down and 24 with none; 0 DRC errors in all three).
        args.append("--router.automatic_neckdown=false")
        if (neck := options.get("neck_width_um")):
            args.append(f"--router.neck_width_um={neck_width_arg_um(neck):g}")
        args += fanout_via_args(options)
    if (passes := options.get("passes")) is not None:
        args += ([f"--router.autorouter.max_passes={passes}"] if v >= (2, 5)
                 else ["-mp", str(passes)])
    from .fr_budget import SELF_STOP_MIN_VERSION, job_timeout_arg, optimizer_cap_args
    if (stop := options.get("job_timeout_s")) and v >= SELF_STOP_MIN_VERSION:
        args.append(job_timeout_arg(stop))     # SR-2569: stop + write the SES
    args += optimizer_cap_args(v, options)     # #510: 2.6+ optimises incomplete boards
    args += [str(extra) for extra in options.get("extra", [])]
    return args


class FreeroutingJarBackend:
    name = "freerouting-jar"

    def __init__(self, jar_path: Optional[Path] = None, java_path: Optional[str] = None):
        self._jar = Path(jar_path) if jar_path else _find_jar()
        self._java = java_path or _find_java()
        self.version = self._detect_version()

    def _detect_version(self) -> str:
        if self._jar is None:
            return "unknown"
        m = re.search(r"freerouting-(\d+\.\d+\.\d+)\.jar", self._jar.name)
        return m.group(1) if m else "unknown"

    def available(self) -> tuple[bool, str]:
        if self._jar is None or not self._jar.exists():
            return (False, (
                "Freerouting JAR not found. Run `.github/provision_freerouting.py` "
                f"(installs the pinned {PINNED_FREEROUTING_VERSION} at "
                f"{provisioned_jar_path()}), install the Freerouting plugin via "
                "KiCad's Plugin and Content Manager, or set FREEROUTING_JAR."
            ))
        if self._java is None:
            return (False, (
                "Java runtime not found. Either run the Freerouting plugin "
                "once from KiCad's GUI (auto-downloads a JRE to /tmp/freerouting/jre), "
                "install one yourself (e.g. `brew install openjdk@21`), or set "
                "FREEROUTING_JAVA to an explicit java binary."
            ))
        # Verify the runtime can actually launch this jar. Freerouting 2.2.x is
        # built for Java 25; an older java would die mid-route with an opaque
        # UnsupportedClassVersionError. Reject it up front with an actionable
        # message. If the version can't be probed, stay lenient and let the
        # route surface any real error.
        required = _min_java_major(self.version)
        major = _java_major(self._java)
        if major is not None and major < required:
            return (False, (
                f"Freerouting {self.version} needs Java {required}+ but "
                f"{self._java} is Java {major}. Set FREEROUTING_JAVA to a "
                f"Java {required} binary (the KiCad plugin auto-downloads one "
                f"to /tmp/freerouting/jre on its first GUI run)."
            ))
        return (True, "")

    def capabilities(self) -> "BackendCapabilities":
        # Freerouting is the dense-board full-board router (measured best on the
        # BQ capstone); it has no per-net/finish-pass surface and works in DSN.
        from .base import BackendCapabilities
        return BackendCapabilities(native_format="dsn", full_board=True)

    def route_pcb(
        self,
        pcb_in: Path,
        pcb_out: Path,
        *,
        nets: Optional[list] = None,
        locked_nets: Optional[list] = None,
        options: Optional[dict] = None,
        timeout_s: float = 600.0,
    ) -> AutorouterResult:
        """Standardized pcb-in/pcb-out entry: drives the tested
        ``orchestrator.autoroute`` round-trip (pcb → DSN → jar → SES → pcb).

        ``nets``/``locked_nets`` are not part of Freerouting's whole-board model
        (see ``capabilities()``); they're recorded in ``stats`` and otherwise
        ignored. Routing-only (``verify=False``) — the caller runs DRC.
        """
        from .orchestrator import autoroute  # lazy: avoid import-order coupling
        res = autoroute(pcb_in, self, options=options or {},
                        out_pcb=pcb_out, timeout_s=timeout_s, verify=False,
                        allow_plane_layer_routing=bool(      # SR-1824
                            (options or {}).get("allow_plane_layer_routing")))
        br = res.get("backend_result") or {}
        stats = dict(br.get("stats") or {})
        if res.get("plane_layers") is not None:
            stats["plane_layers"] = res["plane_layers"]
        if nets:
            stats["nets_arg_ignored"] = list(nets)        # FR routes whole board
        if locked_nets:
            stats["locked_nets_arg_ignored"] = list(locked_nets)
        return AutorouterResult(
            ok=bool(res.get("ok")), backend=self.name,
            pcb_out=Path(res["pcb_out"]) if res.get("pcb_out") else None,
            ses_path=Path(br["ses_path"]) if br.get("ses_path") else None,
            log=br.get("log", ""), stats=stats, reason=res.get("reason"))

    def route(
        self,
        dsn_path: Path,
        out_dir: Path,
        options: Optional[dict] = None,
        timeout_s: float = 600.0,
    ) -> AutorouterResult:
        ok, reason = self.available()
        if not ok:
            return AutorouterResult(ok=False, backend=self.name, reason=reason)
        # SR-2700: a job whose earlier run cycled on a repeated score is launched
        # with max_passes at the pass that reached its best (:mod:`fr_pass_cap`).
        from .fr_pass_cap import PassCap
        # #292: the fanout via flag changes the route, so it is part of the memo
        # key -- a cap learned before the flag must not cap a run that has it.
        options = {**(options or {}), "fanout_fallback_to_board_vias":
                   bool((options or {}).get("fanout_fallback_to_board_vias"))}
        options = _settings.freerouting_options(options, _jar_version_tuple(self.version))
        cap = PassCap(Path(dsn_path), self.version, _jar_version_tuple(self.version), options)
        res = self._route_jar(dsn_path, out_dir, cap.options(options), timeout_s)
        if (record := cap.settle(res.log or "")) is not None:
            res.stats = {**(res.stats or {}), "pass_cap": record}
        return res

    def _route_jar(self, dsn_path: Path, out_dir: Path, options: dict,
                   timeout_s: float) -> AutorouterResult:
        ses_path = Path(out_dir) / (Path(dsn_path).stem + ".ses")
        Path(out_dir).mkdir(parents=True, exist_ok=True)

        # Headless config dir holds a freerouting.json suppressing the GUI.
        # Kept inside out_dir so the caller can see it for debugging, and
        # gets torn down with the rest of the temp workspace.
        cfg_dir = Path(out_dir) / "freerouting_cfg"
        # SR-1454: `options={"fanout": ...}` toggles 2.3+'s SMD fanout pre-pass.
        # Default None = leave the key out = the jar's default, which is ON
        # (null == on). SR-2117 measured the alternative on 2.5.0 and kept ON:
        # with the pre-pass OFF the router bench went from 15 to 37 open
        # connections over 10 boards (2.2.4: 18) and four more @freerouting
        # tests went red. 2.2.x has no such key and gets none.
        _write_headless_config(cfg_dir, self.version,
                               fanout=options.get("fanout"),
                               copper_to_edge_um=options.get("copper_to_edge_um"),
                               hole_clearance_um=options.get("hole_clearance_um"))

        # SR-2569: Freerouting writes its SES only when its job ends, so a kill
        # at timeout_s threw every pass away. Hand it a job_timeout inside the
        # budget: it stops, writes the board it has, and we get it (partial).
        from .fr_budget import self_stop_s
        stop_s = (None if options.get("self_stop") is False
                  else self_stop_s(timeout_s, _jar_version_tuple(self.version)))
        # Identify the caller so Freerouting's telemetry + host tracking
        # treats us as a known integration and skips the profile prompt.
        cmd = [str(self._java), "-jar", str(self._jar),
               *freerouting_cli_args(self.version, dsn_path, ses_path, cfg_dir,
                                     {**options, "job_timeout_s": stop_s}),
               *_settings.freerouting_snapshot_args(out_dir, _jar_version_tuple(self.version))]

        proc = self._run_jar(cmd, dsn_path, ses_path, cfg_dir, options, timeout_s, stop_s)
        _settings.freerouting_read_back(out_dir)
        log = (proc.stdout or "") + (proc.stderr or "")
        timed = _timed_out_result(self.name, proc, log, ses_path, timeout_s, stop_s)
        if timed is not None:
            return timed
        if proc.fatal is not None:
            # SR-2089: the 2.2.4 normalize_traces NPE survived every DSN
            # rewrite tried (fix->route, fix->protect, overlap merge); 2.4.1
            # routed the identical DSN. Point at the jar, not the input.
            hint = (f"; Freerouting {self.version}'s PolylineTrace.combine "
                    "family is fixed in 2.3.0+ — set FREEROUTING_JAR to a newer jar"
                    if "PolylineTrace" in log
                    and tuple(int(x) for x in re.findall(r"\d+", self.version)[:2]) < (2, 3)
                    and self.version != "unknown" else "")
            return AutorouterResult(
                ok=False, backend=self.name,
                reason=(f"Freerouting crashed: {proc.fatal} — no progress for "
                        f"{proc.grace_s:.0f}s after the exception, so its JVM "
                        f"was killed at {proc.elapsed_s:.0f}s (no SES){hint}"),
                log=log, stats={**_parse_freerouting_log(log),
                                "fatal_exception": proc.fatal,
                                "killed_after_s": proc.elapsed_s},
            )
        stats = _parse_freerouting_log(log)
        stats.update(proc.stats)

        produced = ses_path.exists() and ses_path.stat().st_size > 0
        if proc.returncode != 0 or not produced:
            return AutorouterResult(
                ok=False, backend=self.name,
                reason=(f"Freerouting exited {proc.returncode}, SES produced={produced}"
                        + _api_why(stats)),
                log=log, stats=stats,
            )
        return AutorouterResult(
            ok=True, backend=self.name, ses_path=ses_path, log=log, stats=stats,
        )


    def _run_jar(self, cmd: list[str], dsn_path: Path, ses_path: Path, cfg_dir: Path,
                 options: dict, timeout_s: float, stop_s: int | None):
        """SR-2746: through the API server (cycle stop) when asked for on a 2.5+
        jar — falling back to the CLI if the server does not come up — else the
        CLI under the SR-2089 watchdog, which kills OUR child once a routing
        exception is followed by no progress instead of waiting out timeout_s."""
        from .fr_api import run_api, wants_api
        from .fr_watchdog import DEFAULT_FATAL_GRACE_S, run_watched
        fallback = None
        if wants_api(options, _jar_version_tuple(self.version)):
            cli = freerouting_cli_args(self.version, dsn_path, ses_path, cfg_dir,
                                       {**options, "job_timeout_s": None})
            api = run_api([str(self._java), "-jar", str(self._jar)], cli, dsn_path,
                          ses_path, timeout_s, stop_s,
                          host=str(options.get("host", "kicad-mcp")))
            if api is not None:
                return api
            fallback = {"cycle_stop": {
                "engine": "cli",
                "fallback": "the API server did not come up or refused the job"}}
        proc = run_watched(cmd, timeout_s, fatal_grace_s=float(
            options.get("fatal_grace_s", DEFAULT_FATAL_GRACE_S)))
        if fallback:
            proc.stats.update(fallback)
        return proc


def _api_why(stats: dict) -> str:
    """SR-2746: why the API path shipped no board, for the failure reason."""
    rec = stats.get("cycle_stop") or {}
    why = rec.get("error") or (None if rec.get("shipped") else rec.get("shipped_how"))
    return f" ({why})" if why else ""


def _timed_out_result(name: str, proc, log: str, ses_path: Path, timeout_s: float,
                      stop_s: int | None) -> AutorouterResult | None:
    """SR-2569: the result of a run that hit its budget — Freerouting's own
    ``job_timeout`` or our kill — else ``None``. A board it wrote comes back
    ``ok`` with ``stats.partial``; a kill before any write is the old failure,
    now with the passes it had completed."""
    from .fr_budget import self_stopped, timeout_stats
    if not (proc.timed_out or proc.stats.get("budget_cancel")    # SR-2746 API stop
            or self_stopped(log, stop_s)):
        return None
    produced = ses_path.exists() and ses_path.stat().st_size > 0
    if proc.timed_out:                       # a kill can land mid-write
        produced = produced and "Successfully saved output file" in log
    stats = {**_parse_freerouting_log(log), **proc.stats,
             **timeout_stats(log, timeout_s=timeout_s, elapsed_s=proc.elapsed_s,
                             stop_s=stop_s, killed=proc.timed_out, produced=produced)}
    if produced:
        return AutorouterResult(ok=True, backend=name, ses_path=ses_path, log=log,
                                stats=stats)
    return AutorouterResult(ok=False, backend=name, log=log, stats=stats,
                            reason=f"Freerouting timed out after {timeout_s}s")


def _parse_freerouting_log(log: str) -> dict:
    """Best-effort: pull headline stats out of Freerouting's stdout."""
    stats: dict[str, object] = {}
    patterns = {
        "routed_nets": r"(\d+)\s+nets?\s+routed",
        "failures": r"(\d+)\s+failed",
        "passes": r"pass\s+(\d+)",
        "duration_s": r"total\s+time\s*[:=]\s*(\d+(?:\.\d+)?)",
    }
    for key, pat in patterns.items():
        m = re.search(pat, log, re.IGNORECASE)
        if m:
            try:
                stats[key] = float(m.group(1)) if "." in m.group(1) else int(m.group(1))
            except ValueError:
                stats[key] = m.group(1)
    return stats
