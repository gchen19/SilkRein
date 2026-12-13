"""What a SPICE deck may run / write (always, SR-2736/SR-2744) and read (SR-2654).

SR-2605 confines every path-shaped MCP argument to ``KICAD_MCP_WORKSPACE_ROOT``,
but a SPICE deck names files in its TEXT: ``directives=['.include /etc/hosts']``,
a ``.cir`` source that ``.include``\\ s a sibling of the root, a schematic whose
``Sim.Library`` field kicad-cli turns into ``.include "/abs/x.lib"``, an XSPICE
``.model … filesource (file="…")``. And a ``.control`` block is a script:
``shell …`` runs a program, ``wrdata`` / ``print … >`` write files, ``source``
and ``codemodel`` / ``osdi`` load more. None of those is an argument, so the
argument table never saw them.

:func:`check_deck` is called by :meth:`simulation.SpiceBackend.run` on the
finished deck, immediately before ngspice is spawned — the one place every
SPICE caller (``spice_*`` tools, vendor-model compat probes, the IBIS and
reflection decks) passes through, and the only place the deck is complete:
directives, the materialised netlist and the server's own control block are
all in it. It has two layers.

**Always — root or not (SR-2736).** Nothing in a deck may run a program or load
code. The live server sets no root, and before SR-2736 the whole guard was a
no-op there, so ``directives=['.control', 'shell touch x', '.endc']`` ran.
Refused in every ``.control`` block (and ``*ng_script`` file) of the deck and
of every file it ``.include``\\ s:

* ``shell`` (runs a program); ``edit``, ``gnuplot``, ``hardcopy``, ``aspice``,
  ``rspice``, ``bug``, ``xgraph`` (each spawns one: an editor, a plotter, a
  printer, a background or remote simulator, a mailer);
* ``cd`` (moves where every later relative path resolves), ``load`` /
  ``snload`` (read a raw / snapshot file into the session) — owner decision;
* ``alias`` (renames a command, so the verb seen here is not the one run);
* ``source`` / ``mc_source`` and ``circbyline`` — the first two read a script or
  re-read the deck *at run time*, after the same block may have rewritten it,
  and the third builds netlist lines that are never in a file, so no scan of
  the deck can vouch for what they execute;
* backquote command substitution, and a command word that is not a plain name
  (``$var``, ``^old^new``, ``!!`` history, braces, quotes, backslashes), since
  nutmeg substitutes those before it looks the command up;
* ``set`` / ``setcs`` / ``let`` of ``sourcepath`` or ``inputdir``;
* **code loading** — the ``.osdi`` card and the ``codemodel`` / ``osdi`` control
  commands (and ``pre_`` forms) dlopen a shared object, which is the same as
  running a program, so the file must lie in a CODE root: KiCad's stock
  symbol directories or the vendor-model cache. Not the workspace root: a
  client can write a file there.

**Writes — always (SR-2744).** A file a ``.control`` block writes — the
``wrdata`` / ``write`` / ``wrs2p`` / ``snsave`` operand (a bare ``write`` /
``wrs2p`` writes ngspice's default name in the process cwd), any ``>`` / ``>>``
redirection on any command (nutmeg's lexer splits ``all>f``, so a glued one
counts; ``>`` is never a comparison there — that is ``gt``), and a ``set``
of a path-valued variable (``rawfile``, anything ending in ``file`` / ``path``
/ ``dir``) — is resolved the way ngspice opens it: ``~`` expanded, a relative
path against the PROCESS cwd (ngspice inherits the server's; it is not the
deck's directory), symlinks followed. It must lie in a WRITE root: the top
deck's own directory (the per-run scratch directory every caller writes its
deck and results into), plus the workspace root when one is set — and never
in a code root, so nothing can plant a file the ``.osdi`` / ``codemodel``
allowance above would then load. A ``$variable`` or a glob character in the
target is refused, since it cannot be resolved here. ``.save`` / ``save``
name vectors, not files, and are not checked.

**Only under a workspace root** (SR-2654):

* **include-class cards** — ``.include`` / ``.inc`` / ``.lib`` /
  ``.libinclude`` outside ``.control``; XSPICE ``file=`` /
  ``input_file=`` / ``state_file=`` model parameters — have their path operand
  resolved the way ngspice does (``~`` expanded; a relative path against the
  directory of the file that names it, and against the process cwd, which
  ngspice falls back to). Every candidate must lie in a READ root: the
  workspace root, KiCad's stock symbol directories (``Simulation_SPICE.sp``
  lives there) or the vendor-model cache (:data:`spice_models.DEFAULT_MODEL_CACHE`).
  Files that pass are scanned in turn, so an in-root library cannot launder an
  out-of-root one.
* **control blocks** run only an allow-listed set of analysis / output
  commands (:data:`_CONTROL_ALLOWED`); anything unlisted is refused on top of
  the always-refused set above.
* a file whose first line is ``*ng_script`` is a control script throughout and
  is checked as one.

Without a root, includes are followed (to find control blocks in them) but
what they READ is not confined.

A refusal raises :class:`SpiceDeckRefused` (a ``ValueError``, so the MCP
boundary returns ``error_type: "input"``) naming the card, the file and line
it came from, and where its path resolved.
"""
from __future__ import annotations

import re
import shlex
from collections.abc import Iterable
from pathlib import Path

from silkroute.core.workspace import ENV_VAR, workspace_root

__all__ = ["SpiceDeckRefused", "check_deck"]


class SpiceDeckRefused(ValueError):
    """A SPICE deck runs a program or loads code (refused always), or names a
    file outside the workspace root / a control command refused under one.
    Callers that turn per-run exceptions into soft failures re-raise this:
    it is a refusal of the request."""


# netlist cards (outside .control) whose first operand is a file ngspice reads
_INCLUDE_CARDS = frozenset({".include", ".inc", ".lib", ".libinclude", ".osdi"})
# control commands that dlopen their operand (``pre_`` stripped first)
_CONTROL_LOADS_CODE = frozenset({"codemodel", "osdi"})
# refused always, root or not (SR-2736) — see the module docstring for each
_CONTROL_REFUSED = {
    "shell": "runs a program",
    "edit": "runs an editor", "gnuplot": "runs gnuplot",
    "hardcopy": "can run a print command", "xgraph": "runs xgraph",
    "aspice": "runs a background ngspice", "rspice": "runs a remote ngspice",
    "bug": "runs a mailer",
    "cd": "moves where every later relative path resolves",
    "load": "loads a file into the session",
    "snload": "loads a snapshot into the session",
    "alias": "renames a command, so the command run is not the one checked",
    "source": "runs a script read at run time, after the deck may have "
              "rewritten it",
    "mc_source": "re-reads the deck at run time, after it may have been "
                 "rewritten",
    "circbyline": "adds netlist lines no scan of the deck can see",
}
_PLAIN_VERB = re.compile(r"[A-Za-z0-9_.]+")
# control commands whose first operand is a file written
_CONTROL_WRITES = frozenset({"wrdata", "write", "wrs2p", "snsave"})
# what a bare ``write`` / ``wrs2p`` writes, in the process cwd
_DEFAULT_OUTPUT = {"write": "rawspice.raw", "wrs2p": "s-param.s2p"}
# ``set`` variables whose value is a file ngspice later writes (or reads)
_PATH_SET_VAR = re.compile(r"rawfile|.*(?:file|path|dir)", re.IGNORECASE)
_UNRESOLVABLE = re.compile(r"[$*?\[\]{}]")
# control commands allowed under a root: analyses, output, bookkeeping.
_CONTROL_ALLOWED = frozenset({
    "op", "ac", "dc", "tran", "noise", "pz", "tf", "sens", "disto", "sp",
    "fourier", "meas", "measure", "linearize",
    "print", "wrdata", "write", "wrs2p", "echo", "display", "show", "showmod",
    "set", "unset", "let", "unlet", "setplot", "destroy", "save", "option",
    "options", "alter", "altermod", "reset", "run", "status", "rusage",
    "version", "listing", "quit", "exit",
    *_CONTROL_LOADS_CODE,
})
# ``set`` variables that move where later reads resolve
_REFUSED_SET_VARS = frozenset({"sourcepath", "inputdir"})
# XSPICE code-model parameters naming a file the model reads
_FILE_PARAM = re.compile(
    r"""(?<![\w.])(file|input_file|state_file)\s*=\s*("[^"]*"|'[^']*'|[^\s()]+)""",
    re.IGNORECASE)
_MAX_DEPTH = 32


def _code_roots() -> list[Path]:
    """KiCad's stock symbol dirs + the vendor-model cache: where a deck may
    load a shared object from (never the workspace root — clients write it)."""
    roots: list[Path] = []
    try:
        from silkroute.core.kicad_install import stock_symbol_roots
        roots += [p.expanduser() for p in stock_symbol_roots()]
    except Exception:  # a missing helper only narrows the set
        pass
    try:
        from silkroute.analysis.spice_models import DEFAULT_MODEL_CACHE
        roots.append(Path(DEFAULT_MODEL_CACHE))
    except Exception:  # the cache is optional
        pass
    return [_resolved(r) for r in roots]


def _read_roots(root: Path) -> list[Path]:
    return [_resolved(root), *_code_roots()]


def _resolved(p: Path) -> Path:
    try:
        return p.resolve()
    except OSError:                 # an unresolvable root is kept as written
        return p


def _within(p: Path, roots: Iterable[Path]) -> bool:
    return any(p == r or r in p.parents for r in roots)


def _unquote(tok: str) -> str:
    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'":
        return tok[1:-1]
    return tok


def _split(line: str) -> list[str]:
    try:
        toks = shlex.split(line, comments=False, posix=False)
    except ValueError:              # unbalanced quote: fall back to whitespace
        toks = line.split()
    # posix=False keeps a Windows path's backslashes; strip the quotes here
    return [_unquote(t) for t in toks]


def _candidates(operand: str, base_dir: Path) -> list[Path]:
    p = Path(operand).expanduser()
    if p.is_absolute():
        return [p.resolve()]
    return [(base_dir / p).resolve(), (Path.cwd() / p).resolve()]


_TARGET = re.compile(r"""\s*("[^"]*"|'[^']*'|[^\s;<>"']+)""")


def _redirect_targets(cmd: str) -> list[str]:
    """Every ``>`` / ``>>`` / ``>&`` target in ``cmd`` outside quotes; nutmeg's
    lexer breaks words at ``<`` / ``>``, so ``all>f`` redirects too."""
    out: list[str] = []
    quote = ""
    i = 0
    while i < len(cmd):
        ch = cmd[i]
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch == ">":
            j = i + 1
            while j < len(cmd) and cmd[j] in ">&":
                j += 1
            m = _TARGET.match(cmd, j)
            if m:
                out.append(_unquote(m.group(1)))
                i = m.end()
                continue
            i = j
            continue
        i += 1
    return out


def _set_assignments(rest: str) -> list[tuple[str, str]]:
    """``name = value`` / ``name=value`` pairs of a ``set`` command."""
    return [(m.group(1), _unquote(m.group(2))) for m in re.finditer(
        r"""([A-Za-z_][\w]*)\s*=\s*("[^"]*"|'[^']*'|[^\s"'()]+)""", rest)]


class _Scan:
    def __init__(self, top: Path, root: Path | None):
        self.root = root
        self.code_roots = _code_roots()
        self.write_roots = [_resolved(top.parent.absolute())]
        if root is not None:
            self.read_roots = _read_roots(root)
            self.write_roots.append(_resolved(root))
        self.seen: set[Path] = set()
        self.rawfile_set = False

    # -- refusals ---------------------------------------------------------
    def _refuse(self, what: str, where: str, detail: str,
                always: bool = False, why: str | None = None) -> None:
        why = why or (
            "refused always: a deck may not run a program or "
            "load code" if always else
            f"refused because {ENV_VAR}={self.root} is set")
        msg = f"SPICE {what} ({where}) {detail} — {why}"
        raise SpiceDeckRefused(msg)

    def _check_read(self, card: str, operand: str, where: str,
                    base_dir: Path, depth: int, code: bool = False) -> None:
        """``code``: the operand is dlopened — confined to the code roots
        always. Otherwise it is confined to the read roots under a root only.
        Either way the file is scanned in turn."""
        if not operand:
            return
        cands = _candidates(operand, base_dir)
        first = cands[0]
        roots = self.code_roots if code else (
            self.read_roots if self.root is not None else None)
        # ngspice reads the first candidate that exists; the deck-relative one
        # is what it reads when none does, so that one must always be inside.
        for c in cands:
            if roots is None or not (c is first or c.exists()):
                continue
            if _within(c, roots):
                continue
            if code:
                self._refuse(
                    f"card {card!r}", where,
                    f"loads code from {str(c)!r}, which is outside KiCad's "
                    f"stock libraries and the vendor-model cache",
                    always=True)
            self._refuse(
                f"card {card!r}", where,
                f"reads {str(c)!r}, which escapes the configured "
                f"workspace root")
        if code:
            return                  # a shared object, not text to scan
        for c in cands:
            if c.is_file():
                self.scan_file(c, depth + 1)
                break

    def _check_write(self, card: str, operand: str, where: str) -> None:
        """Always (SR-2744): the target, resolved as ngspice opens it (against
        the process cwd, symlinks followed), lies in a write root and in no
        code root."""
        what = f"control command {card!r}"
        roots = " or ".join(repr(str(r)) for r in self.write_roots)
        why = (f"refused always: a deck may write only inside its "
               f"run directory{'' if self.root is None else ' or the root'} "
               f"({roots})")
        if _UNRESOLVABLE.search(operand):
            self._refuse(what, where,
                         f"writes to {operand!r}, a path with a variable or "
                         f"glob that cannot be checked", why=why)
        c = _resolved(Path.cwd() / Path(operand).expanduser())
        if _within(c, self.code_roots):
            self._refuse(what, where,
                         f"writes {str(c)!r}, inside a directory SPICE code "
                         f"is loaded from", why=why)
        if not _within(c, self.write_roots):
            self._refuse(what, where,
                         f"writes {str(c)!r}, outside the run directory",
                         why=why)

    # -- walking ----------------------------------------------------------
    def scan_file(self, path: Path, depth: int) -> None:
        path = path.resolve()
        if path in self.seen or depth > _MAX_DEPTH:
            return
        self.seen.add(path)
        try:
            text = path.read_text(errors="replace")
        except OSError:
            return                  # ngspice will fail to read it too
        self.scan_text(text, path, depth)

    def scan_text(self, text: str, path: Path, depth: int) -> None:
        base_dir = path.parent
        lines = text.splitlines()
        script = bool(lines) and lines[0].strip().lower().startswith("*ng_script")
        in_control = script
        for n, raw in enumerate(lines, 1):
            line = raw.strip()
            if not line or line.startswith(("*", "#")):
                continue
            where = f"{path.name}:{n}"
            low = line.lower()
            if low.startswith(".control"):
                in_control = True
                continue
            if low.startswith(".endc"):
                in_control = script
                continue
            if in_control:
                for cmd in line.split(";"):
                    self._control(cmd.strip(), where, base_dir, depth)
            else:
                self._card(line, where, base_dir, depth)

    def _card(self, line: str, where: str, base_dir: Path, depth: int) -> None:
        toks = _split(line)
        if toks and toks[0].lower() in _INCLUDE_CARDS:
            card = toks[0].lower()
            # ``.lib <section>`` alone (inside a library file) opens a section
            if card == ".lib" and len(toks) == 2 and depth > 0:
                return
            if len(toks) > 1:
                self._check_read(line, toks[1], where, base_dir, depth,
                                 code=card == ".osdi")
        if self.root is None:
            return                  # XSPICE data files: confined under a root
        for m in _FILE_PARAM.finditer(line):
            self._check_read(m.group(0), _unquote(m.group(2)), where,
                             base_dir, depth)

    def _control(self, cmd: str, where: str, base_dir: Path,
                 depth: int) -> None:
        if not cmd or cmd.startswith(("*", "#")):
            return
        refuse = lambda detail: self._refuse(  # noqa: E731
            f"control command {cmd!r}", where, detail, always=True)
        if "`" in cmd:
            refuse("uses backquote command substitution")
        toks = _split(cmd)
        if not toks:
            return
        if not _PLAIN_VERB.fullmatch(toks[0]):
            refuse(f"starts with {toks[0]!r}, which is not a plain command "
                   f"name (nutmeg substitutes it before the lookup)")
        verb = toks[0].lower()
        verb = verb.removeprefix("pre_")
        if verb in _CONTROL_REFUSED:
            refuse(f"is refused ({verb!r} {_CONTROL_REFUSED[verb]})")
        if verb in ("set", "setcs", "let") and any(
                re.split(r"[\s=]", t, maxsplit=1)[0].lower() in _REFUSED_SET_VARS
                for t in toks[1:]):
            refuse("moves the include search path")
        if verb in _CONTROL_LOADS_CODE:
            for operand in toks[1:2]:
                self._check_read(cmd, operand, where, base_dir, depth,
                                 code=True)
        if self.root is not None and verb not in _CONTROL_ALLOWED:
            self._refuse(f"control command {cmd!r}", where,
                         f"is not an allowed command ({verb!r} can run "
                         f"programs or read/write files outside the root)")
        # -- writes: always (SR-2744) -----------------------------------------
        for target in _redirect_targets(cmd):
            self._check_write(cmd, target, where)
        args = [t for t in toks[1:] if not t.startswith((">", "<"))]
        if verb in _CONTROL_WRITES:
            target = args[0] if args else _DEFAULT_OUTPUT.get(verb)
            if verb == "write" and not args and self.rawfile_set:
                target = None       # the ``set rawfile`` was checked
            if target:
                self._check_write(cmd, target, where)
        if verb in ("set", "setcs"):
            for name, value in _set_assignments(" ".join(toks[1:])):
                if _PATH_SET_VAR.fullmatch(name):
                    self.rawfile_set |= name.lower() == "rawfile"
                    self._check_write(cmd, value, where)
        # -- reads: under a root only (SR-2654) -------------------------------
        if self.root is None:
            return
        for i, t in enumerate(toks):
            if t == "<" and i + 1 < len(toks):
                self._check_read(cmd, toks[i + 1], where, base_dir, depth)


def check_deck(cir_path: Path | str) -> None:
    """Refuse a deck that runs a program, loads code or writes outside its
    run directory (always, SR-2736/SR-2744), or — under a workspace root — reads
    outside it (see the module docstring)."""
    top = Path(cir_path)
    _Scan(top, workspace_root()).scan_file(top, 0)
