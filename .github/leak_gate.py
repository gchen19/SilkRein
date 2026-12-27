"""Leak gate: keep machine-specific and private identifiers out of this repo.

    python3 -I .github/leak_gate.py                        # every file at HEAD
    python3 -I .github/leak_gate.py --diff origin/main     # + what HEAD adds over a base
    python3 -I .github/leak_gate.py --dir <path>           # a directory, not a git tree

CI runs it on every pull request and push (``leak-gate`` in ci.yml); the
pre-push hook in ``.githooks/`` runs the same check before a push. Exit 0 when
clean, 1 with one line per hit, 2 on a usage or configuration error.

Two layers:

* **Generic rules** (:data:`RULES`), defined here and safe to publish: home
  directories of a real user, ``user@host`` shell prompts and ``ssh``
  targets, personal-mail addresses, default laptop/desktop host names, a
  ``self-hosted`` runner in a workflow, API keys and private keys. These need
  no secret, so they are the whole gate for a pull request from a fork, which
  gets no Actions secrets. Each rule has a ``scope``:

  - ``tree`` rules must hold for every file, every time;
  - ``diff`` rules apply only to lines a change *adds* (and to its commit
    messages), because the tree still carries older text they would flag:
    references to the archived private repositories, a named runner
    directory, and ``#N`` above the newest issue or PR on this tracker (a
    number from another tracker would autolink to the wrong issue here).
    A line that a KiCadRoutingTools patch quotes is exempt from that last
    rule alone (:func:`quoted_from_krt`).

* **Exact rules**, one regex per line from the ``LEAK_GATE_DENY`` environment
  variable (an Actions secret) or the file named by ``LEAK_GATE_DENY_FILE``:
  the maintainers' own identifiers, which cannot be published because the
  list would itself be the leak. Format: ``name<TAB>regex``, ``#`` comments,
  inline flags such as ``(?i)`` allowed. They apply tree-wide, and a hit
  prints the rule name and location but never the pattern or the text.

Only commit-message attribution trailers (``Claude-Session: <url>``) are
exempt from every rule. There is no inline escape hatch: a false positive is
fixed in this file, reviewed like any other change.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import re
import subprocess
import sys
import urllib.request
import zipfile
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

#: Home-directory names that are placeholders, not people. Compared lowercase;
#: any single letter is a placeholder too.
PLACEHOLDER_USERS = frozenset({
    "user", "username", "you", "me", "somebody", "nobody", "example",
    "dev", "ci", "runner", "runneradmin", "shared", "public", "default",
    "alice", "bob", "foo", "name",
})
#: ``ssh`` / prompt hosts that are placeholders.
PLACEHOLDER_HOSTS = frozenset({
    "host", "hostname", "server", "remote", "machine", "box", "localhost",
    "example", "example.com", "example.org", "example.net",
})
#: Users that are service accounts in a URL, not a person at a machine.
SERVICE_USERS = frozenset({"git", "hg", "svn"})
PERSONAL_MAIL = (
    r"gmail\.com|googlemail\.com|hotmail\.com|outlook\.com|live\.com|msn\.com|"
    r"yahoo\.com|yahoo\.co\.[a-z]{2}|icloud\.com|me\.com|mac\.com|aol\.com|"
    r"proton\.me|protonmail\.com|pm\.me|qq\.com|163\.com|126\.com"
)
#: Archived private repositories: a link to one is a 404 for every reader here.
#: Split so this line does not match its own rule.
PRIVATE_REPOS = ("gchen19/" + "SilkRoute", "gchen19/" + "KiCadRoutingTools")
#: Files where ``SR-123`` is usually a colour, not an issue.
NON_PROSE_SUFFIXES = (".css", ".scss", ".svg", ".html", ".htm", ".kicad_sch", ".kicad_pcb",
                      ".kicad_sym", ".kicad_mod", ".kicad_pro", ".kicad_prl")
#: Our patches to KiCadRoutingTools, which quote its source.
KRT_PATCH = re.compile(r"/krt_patches/[^/]+/[^/]+\.patch$")
#: The one text every rule ignores: a commit attribution trailer.
TRAILER = re.compile(r"^Claude-Session: https://claude\.ai/code/session_[A-Za-z0-9]+[ \t]*$",
                     re.MULTILINE)
ZIP_SUFFIXES = (".zip", ".xlsx", ".docx", ".pptx")


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    scope: str = "tree"                     # "tree" | "diff"
    #: ``keep(match, path) -> bool``: False drops a regex match that is not a leak.
    keep: Callable[[re.Match[str], str], bool] | None = None
    #: Only files whose path matches this regex are checked.
    paths: re.Pattern[str] | None = None
    #: Hide the matched text and the pattern in the report (exact rules).
    redact: bool = False
    #: Skip a text containing none of these: a cheap pre-filter, because a
    #: regex without a literal prefix is tried at every offset of ~200 MB.
    needles: tuple[str, ...] = ()


def _real_name(m: re.Match[str]) -> bool:
    name = m.group("user").lower()
    return len(name) > 1 and name not in PLACEHOLDER_USERS


def _named_user(m: re.Match[str], _path: str) -> bool:
    """A real-looking user name at the start of a path (not ``/x/home/user``)."""
    before = m.string[m.start() - 1:m.start()]
    return not (before and (before.isalnum() or before in "._~-")) and _real_name(m)


def _windows_user(m: re.Match[str], _path: str) -> bool:
    """``C:\\Users\\<name>``: the match starts at the colon after a lone drive letter."""
    i = m.start()
    drive, before = m.string[i - 1:i], m.string[max(i - 2, 0):max(i - 1, 0)]
    return drive.isalpha() and not before.isalnum() and _real_name(m)


def _user_at_host(m: re.Match[str], _path: str) -> bool:
    user, host = m.group("user").lower(), m.group("host").lower()
    return user not in SERVICE_USERS and host not in PLACEHOLDER_HOSTS


def _issue_rule(max_issue: int) -> Rule:
    def above_max(m: re.Match[str], path: str) -> bool:
        return not path.lower().endswith(NON_PROSE_SUFFIXES) and int(m.group("n")) > max_issue

    return Rule("foreign_issue_ref",
                re.compile(r"(?:^|(?<=[\s(\[,;]))#(?P<n>\d{1,6})(?![\w])", re.MULTILINE),
                "diff", above_max)


_USER = r"(?P<user>[A-Za-z_][\w.-]*)"
_HOST = r"(?P<host>[A-Za-z][\w-]*(?:\.[\w-]+)*)"

RULES: tuple[Rule, ...] = (
    Rule("home_dir", re.compile(rf"/home/{_USER}"), keep=_named_user),
    Rule("home_dir_mac", re.compile(rf"/Users/{_USER}"), keep=_named_user),
    Rule("home_dir_windows", re.compile(rf":(?:\\{{1,2}}|/)Users(?:\\{{1,2}}|/){_USER}"),
         keep=_windows_user),
    Rule("home_dir_wsl", re.compile(rf"/mnt/[a-z]/Users/{_USER}"), keep=_named_user),
    Rule("shell_prompt", re.compile(rf"\b{_USER}@{_HOST}:(?=~|/)"), keep=_user_at_host,
         needles=("@",)),
    Rule("ssh_target",
         re.compile(rf"\b(?:ssh|scp|rsync|sftp)\b(?:[ \t]+-[\w-]+(?:[ \t]+[^\s@-][^\s@]*)?)*"
                    rf"[ \t]+{_USER}@{_HOST}"),
         keep=_user_at_host, needles=("ssh", "scp", "rsync", "sftp")),
    Rule("personal_email", re.compile(rf"(?i)\b[\w.+-]+@(?:{PERSONAL_MAIL})\b"),
         needles=("@",)),
    Rule("machine_name",
         re.compile(r"\b[\w-]+-(?:MacBook(?:-Pro|-Air)?|iMac|Mac-mini|Mac-Studio)\b"
                    r"|\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{7}\b"),
         needles=("Mac", "DESKTOP-", "LAPTOP-")),
    Rule("self_hosted_runner",
         re.compile(r"^[ \t]*(?:(?:runs-on|labels):[^#\n]*\bself-hosted\b"
                    r"|-[ \t]*[\"']?self-hosted\b)", re.MULTILINE),
         paths=re.compile(r"^\.github/(?:workflows|actions)/.*\.ya?ml$")),
    Rule("anthropic_key", re.compile(r"sk-ant-(?:api|admin)\d\d-[A-Za-z0-9_-]{20,}")),
    Rule("github_token",
         re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
         needles=("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_")),
    # Supplier keys have no prefix of their own, so the name beside one is the
    # tell: shell, JSON, YAML or Python assignment, or the Mouser URL parameter.
    # The digit keeps placeholders (``your-secret-here``) out.
    Rule("supplier_key",
         re.compile(r"(?:\b(?:DIGIKEY_CLIENT_ID|DIGIKEY_CLIENT_SECRET|MOUSER_API_KEY"
                    r"|PCBWAY_API_KEY|SNAPEDA_API_KEY)[\"']?\]?[ \t]*[=:,][ \t]*[\"']?"
                    r"|[?&]apiKey=)(?=[A-Za-z_-]*\d)[A-Za-z0-9_-]{20,}"),
         needles=("_CLIENT_ID", "_CLIENT_SECRET", "_API_KEY", "apiKey="), redact=True),
    Rule("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), needles=("AKIA",)),
    Rule("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY")),
    Rule("claude_session", re.compile(r"claude\.ai/code/session_[A-Za-z0-9]{10,}")),
    Rule("private_repo",
         re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, PRIVATE_REPOS)) + r")(?![\w-])"),
         "diff", needles=tuple(PRIVATE_REPOS)),
    Rule("runner_dir", re.compile(r"\bactions-runner-[\w-]+"), "diff",
         needles=("actions-runner-",)),
)


# --------------------------------------------------------------------------- exact layer

class ExactRuleError(ValueError):
    """A bad exact rule, named by its line only: the message must not echo it."""

    def __init__(self, lineno: int) -> None:
        super().__init__(f"exact rule on line {lineno} is not a valid regex")


def parse_exact(text: str) -> list[Rule]:
    """``name<TAB>regex`` lines -> redacted tree rules."""
    rules = []
    for i, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, sep, rx = line.partition("\t")
        if not sep:
            name, rx = f"rule{i}", line
        try:
            rules.append(Rule(f"exact:{name.strip()}", re.compile(rx), redact=True))
        except re.error:
            raise ExactRuleError(i) from None
    return rules


def load_exact(env: dict[str, str]) -> list[Rule]:
    text = env.get("LEAK_GATE_DENY", "")
    if not text.strip() and env.get("LEAK_GATE_DENY_FILE"):
        path = Path(env["LEAK_GATE_DENY_FILE"]).expanduser()
        if path.is_file():
            text = path.read_text(encoding="utf-8")
    return parse_exact(text)


# --------------------------------------------------------------------------- matching

@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    rule: Rule
    text: str

    def __str__(self) -> str:
        shown = f"<{len(self.text)} chars hidden>" if self.rule.redact else repr(self.text)
        return f"{self.path}:{self.line}: {self.rule.name}: {shown}"


def find(text: str, path: str, rules: Iterable[Rule],
         lines: dict[int, int] | None = None) -> list[Hit]:
    """Hits of ``rules`` in ``text``. ``lines`` maps a line of ``text`` (1-based)
    to the line number to report, for a text stitched from a diff's added lines."""
    allowed = [m.span() for m in TRAILER.finditer(text)]
    hits = []
    for rule in rules:
        if rule.paths is not None and not rule.paths.search(path):
            continue
        if rule.needles and not any(n in text for n in rule.needles):
            continue
        for m in rule.pattern.finditer(text):
            if any(lo <= m.start() and m.end() <= hi for lo, hi in allowed):
                continue
            if rule.keep is not None and not rule.keep(m, path):
                continue
            line = text.count("\n", 0, m.start()) + 1
            hits.append(Hit(path, lines.get(line, line) if lines else line, rule, m.group(0)))
    return hits


def _png_text(data: bytes) -> bytes:
    out, i = [], 8
    while i + 8 <= len(data):
        n = int.from_bytes(data[i:i + 4], "big")
        kind, body = data[i + 4:i + 8], data[i + 8:i + 8 + n]
        if kind in (b"tEXt", b"iTXt"):
            out.append(body)
        elif kind == b"zTXt":
            key, _, rest = body.partition(b"\0")
            try:
                out.append(key + b" " + zlib.decompress(rest[1:]))
            except zlib.error:
                out.append(body)
        elif kind == b"IEND":
            break
        i += 12 + n
    return b"\n".join(out)


def streams(name: str, data: bytes) -> Iterator[tuple[str, str]]:
    """``(label, text)`` for every readable stream in one file: plain text, the
    members of zip-family archives, gzip, and PNG text chunks. Other binaries
    yield nothing."""
    low = name.lower()
    if low.endswith(ZIP_SUFFIXES) or data[:4] == b"PK\x03\x04":
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            pass
        else:
            with z:
                for member in z.namelist():
                    yield from streams(f"{name}!{member}", z.read(member))
            return
    if low.endswith(".gz"):
        try:
            inner = gzip.decompress(data)
        except OSError:
            pass
        else:
            yield from streams(name[:-3], inner)
            return
    if low.endswith(".png"):
        yield f"{name}!<text-chunks>", _png_text(data).decode("utf-8", "replace")
        return
    if b"\0" not in data[:8192]:
        yield name, data.decode("utf-8", "replace")


def scan_blob(name: str, data: bytes, rules: list[Rule]) -> list[Hit]:
    return [h for label, text in streams(name, data) for h in find(text, label, rules)]


# --------------------------------------------------------------------------- sources

def _git(repo: Path, *args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True,
                          check=True).stdout


def tree_blobs(repo: Path, rev: str) -> Iterator[tuple[str, bytes]]:
    """``(path, bytes)`` for every file at ``rev``; submodule pins are skipped."""
    entries = []
    for rec in _git(repo, "ls-tree", "-r", "-z", rev).split(b"\0"):
        if rec:
            meta, _, path = rec.partition(b"\t")
            _mode, kind, sha = meta.split()
            if kind == b"blob":
                entries.append((sha.decode(), path.decode("utf-8", "surrogateescape")))
    out = _git(repo, "cat-file", "--batch", data="".join(f"{s}\n" for s, _ in entries).encode())
    i = 0
    for _sha, path in entries:
        header_end = out.index(b"\n", i)
        size = int(out[i:header_end].split()[2])
        yield path, out[header_end + 1:header_end + 1 + size]
        i = header_end + 1 + size + 1


def dir_blobs(root: Path) -> Iterator[tuple[str, bytes]]:
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink() and ".git" not in p.relative_to(root).parts:
            yield p.relative_to(root).as_posix(), p.read_bytes()


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def added_lines(diff: str) -> dict[str, list[tuple[int, str]]]:
    """``{path: [(new_lineno, text), ...]}`` for every ``+`` line of a ``-U0`` diff."""
    out: dict[str, list[tuple[int, str]]] = {}
    path, n = None, 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            path = None if target == "/dev/null" else target.removeprefix("b/")
            continue
        m = _HUNK.match(line)
        if m:
            n = int(m.group(1))
            continue
        if path is None or line.startswith(("--- ", "diff ", "index ", "\\")):
            continue
        if line.startswith("+"):
            out.setdefault(path, []).append((n, line[1:]))
            n += 1
        elif not line.startswith("-"):
            n += 1
    return out


def quoted_from_krt(patch: str) -> set[int]:
    """The lines (1-based) that one of our KiCadRoutingTools patches only quotes, as context
    or as a line it takes out. That text is KRT's, issue numbers and all, and the patch does
    not apply unless it stands there word for word (#908). What a patch adds, and the message
    above its diff, are ours. ``patch`` is the whole file: a change of it shows only some."""
    quoted, in_diff = set(), False
    for n, line in enumerate(patch.split("\n"), 1):
        in_diff = in_diff or line.startswith("diff --git ")
        if in_diff and line.startswith((" ", "-")):
            quoted.add(n)
    return quoted


def scan_added(repo: Path, base: str, rev: str, rules: list[Rule]) -> list[Hit]:
    """``rules`` over the lines ``rev`` adds to ``base``."""
    diff = _git(repo, "diff", "--no-color", "--no-ext-diff", "--no-renames", "-U0", base, rev)
    hits = []
    for path, rows in added_lines(diff.decode("utf-8", "replace")).items():
        text = "\n".join(t for _, t in rows)
        found = find(text, path, rules, {i: n for i, (n, _) in enumerate(rows, 1)})
        if KRT_PATCH.search(path) and any(h.rule.name == "foreign_issue_ref" for h in found):
            quoted = quoted_from_krt(_git(repo, "show", f"{rev}:{path}").decode("utf-8", "replace"))
            found = [h for h in found
                     if h.rule.name != "foreign_issue_ref" or h.line not in quoted]
        hits += found
    return hits


def scan_messages(repo: Path, base: str, rev: str, rules: list[Rule]) -> list[Hit]:
    """``rules`` over the commit messages in ``base..rev``."""
    log = _git(repo, "log", "--format=%H%n%B%x00", f"{base}..{rev}").decode("utf-8", "replace")
    hits = []
    for entry in log.split("\0"):
        sha, _, body = entry.strip("\n").partition("\n")
        if sha:
            hits += find(body, f"<commit {sha[:10]}>", rules)
    return hits


def fetch_max_issue(repo_slug: str, token: str | None) -> int:
    """The newest issue or PR number on ``repo_slug`` (they share one sequence)."""
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo_slug}/issues?state=all&per_page=1"
        "&sort=created&direction=desc",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "leak-gate"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        items = json.load(r)
    return int(items[0]["number"]) if items else 0


# --------------------------------------------------------------------------- CLI

def _report(hits: list[Hit], level: str) -> None:
    gha = os.environ.get("GITHUB_ACTIONS") == "true"
    for h in sorted(hits, key=lambda h: (h.path, h.line, h.rule.name)):
        if gha and not h.path.startswith("<"):
            print(f"::{level} file={h.path},line={h.line}::leak gate {h.rule.name}")
        print(f"{level.upper()} {h}")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--rev", default="HEAD", help="git revision whose tree is scanned")
    src.add_argument("--dir", type=Path, help="scan a directory instead of a git tree")
    ap.add_argument("--repo", type=Path, default=Path.cwd(), help="git checkout (default: cwd)")
    ap.add_argument("--diff", metavar="BASE",
                    help="also apply the diff-scope rules to what --rev adds over BASE")
    ap.add_argument("--diff-advisory", action="store_true",
                    help="report diff-scope hits as warnings, not failures")
    ap.add_argument("--max-issue", type=int, help="newest issue/PR number on this tracker")
    ap.add_argument("--max-issue-repo", metavar="OWNER/REPO",
                    help="read --max-issue from the GitHub API (uses $GITHUB_TOKEN if set)")
    ap.add_argument("--offline-ok", action="store_true",
                    help="skip the issue-number rule when the API cannot be reached")
    ap.add_argument("--require-exact", action="store_true",
                    help="fail when no exact rules are configured")
    return ap


class _ConfigError(Exception):
    """Exit 2: the gate could not run as asked (the reason is already printed)."""


def _fail(reason: str) -> NoReturn:
    print(f"leak gate: {reason}", file=sys.stderr)
    raise _ConfigError


def _exact_rules(env: dict[str, str], required: bool) -> list[Rule]:
    try:
        exact = load_exact(env)
    except ValueError as e:
        _fail(f"LEAK_GATE_DENY: {e}")
    if not exact and required:
        _fail("no exact rules (LEAK_GATE_DENY is empty) and --require-exact was given")
    if not exact:
        print("leak gate: exact layer off (no LEAK_GATE_DENY); generic rules only",
              file=sys.stderr)
    return exact


def _diff_rules(args: argparse.Namespace, env: dict[str, str]) -> list[Rule]:
    rules = [r for r in RULES if r.scope == "diff"]
    max_issue = args.max_issue
    if max_issue is None and args.max_issue_repo:
        try:
            max_issue = fetch_max_issue(args.max_issue_repo, env.get("GITHUB_TOKEN"))
        except (OSError, ValueError, KeyError, IndexError) as e:
            if not args.offline_ok:
                _fail(f"cannot read the newest issue number: {e}")
            print("leak gate: issue-number rule skipped (offline)", file=sys.stderr)
    if max_issue is not None:
        rules.append(_issue_rule(max_issue))
    return rules


def _scan_change(args: argparse.Namespace, env: dict[str, str],
                 tree_rules: list[Rule]) -> list[Hit]:
    """Failing hits in what ``--rev`` adds over ``--diff``: the diff rules on
    the added lines and commit messages, and the tree rules on the messages
    (they saw every file already)."""
    diff_rules = _diff_rules(args, env)
    diff_hits = (scan_added(args.repo, args.diff, args.rev, diff_rules)
                 + scan_messages(args.repo, args.diff, args.rev, diff_rules))
    _report(diff_hits, "warning" if args.diff_advisory else "error")
    message_hits = scan_messages(args.repo, args.diff, args.rev, tree_rules)
    _report(message_hits, "error")
    return message_hits + ([] if args.diff_advisory else diff_hits)


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    args = _parser().parse_args(argv)
    try:
        tree_rules = [r for r in RULES if r.scope == "tree"]
        exact = _exact_rules(env, args.require_exact)
        tree_rules += exact
        if args.dir is not None:
            blobs, where = dir_blobs(args.dir), str(args.dir)
        else:
            blobs, where = tree_blobs(args.repo, args.rev), args.rev
        failed = [h for name, data in blobs for h in scan_blob(name, data, tree_rules)]
        _report(failed, "error")
        if args.diff and args.dir is None:
            failed += _scan_change(args, env, tree_rules)
            where += f" (+ diff over {args.diff})"
    except _ConfigError:
        return 2
    print(f"leak gate: {len(failed)} problem(s) in {where}; {len(exact)} exact rule(s)",
          file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
