"""The sandbox every reviewer session and every fixture check runs in (#643).

bubblewrap gives each run a private root: system libraries, KiCad, openEMS, a
Python toolbox and the one tool under test, all read-only, plus one writable
home. The repository, the sealed fixtures, the answer key, other sessions and
the operator's home are not mounted, so they cannot be read at all. The network
is shared: web access is part of the task, and what it was used for is read
from the transcript afterwards (``leak_check.py``).

``REVIEW_EVAL_HOME`` names the directory outside the repository that holds the
pinned tools, the sealed fixtures and the runs.
"""
from __future__ import annotations

import os
from pathlib import Path

HOME = Path(os.environ.get("REVIEW_EVAL_HOME", Path.home() / "silkrein-eval-643"))
KICAD = Path(os.environ.get("REVIEW_EVAL_KICAD", Path.home() / ".local/opt/kicad-10.0.9/AppDir"))
OPENEMS = Path(os.environ.get("REVIEW_EVAL_OPENEMS", Path.home() / "opt/openEMS"))
ARMS = ("bare", "silkrein", "happy")

#: What each arm mounts on top of the common base.
ARM_MOUNTS = {
    "bare": {},
    "silkrein": {"opt/silkrein": "/opt/silkrein"},
    "happy": {"opt/kicad-happy": "/opt/kicad-happy"},
}


def bwrap(user_home: Path, arm: str = "bare", *, env: dict | None = None,
          extra_ro: dict | None = None, cwd: str = "/home/user/board") -> list[str]:
    """The ``bwrap`` prefix for one run whose home directory is ``user_home``."""
    cmd = ["bwrap", "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
           "--hostname", "review",
           "--ro-bind", "/usr", "/usr",
           "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
           "--symlink", "usr/lib64", "/lib64", "--symlink", "usr/sbin", "/sbin",
           "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    # /etc by the file, so no account name or host configuration shows.
    for p in ("ssl", "ca-certificates", "fonts", "ld.so.cache", "ld.so.conf", "ld.so.conf.d",
              "resolv.conf", "nsswitch.conf", "alternatives", "localtime", "mime.types"):
        if Path("/etc", p).exists():
            cmd += ["--ro-bind", str(Path("/etc", p).resolve()), f"/etc/{p}"]
    cmd += ["--ro-bind", str(HOME / "opt/etc/passwd"), "/etc/passwd",
            "--ro-bind", str(HOME / "opt/etc/group"), "/etc/group",
            "--ro-bind", str(HOME / "opt/etc/hosts"), "/etc/hosts",
            "--bind", str(user_home), "/home/user",
            "--ro-bind", str(HOME / "opt/tools"), "/opt/tools",
            "--ro-bind", str(KICAD), "/opt/kicad",
            "--ro-bind", str(OPENEMS), "/opt/openEMS"]
    for src, dst in {**ARM_MOUNTS[arm], **(extra_ro or {})}.items():
        cmd += ["--ro-bind", str(HOME / src) if not str(src).startswith("/") else str(src), dst]
    base_env = {"HOME": "/home/user", "USER": "user", "LANG": "C.UTF-8", "TERM": "dumb",
                "PATH": "/opt/tools/bin:/opt/kicad/bin:/opt/openEMS/bin:/usr/bin:/bin",
                "LD_LIBRARY_PATH": "/opt/openEMS/lib", "OMP_NUM_THREADS": "4"}
    cmd += ["--clearenv"]
    for k, v in {**base_env, **(env or {})}.items():
        cmd += ["--setenv", k, v]
    return [*cmd, "--chdir", cwd]
