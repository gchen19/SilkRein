"""The leak gate (``.github/leak_gate.py``): every rule catches a case and passes
its near-misses, the diff/exact layers, and the pre-push hook end to end.

This file is itself scanned by the gate, so every string that must trip a rule
is assembled with :func:`J` from pieces that do not.
"""
from __future__ import annotations

import importlib.util
import io
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_GATE = _ROOT / ".github" / "leak_gate.py"
_HOOK = _ROOT / ".githooks" / "pre-push"


def _load():
    spec = importlib.util.spec_from_file_location("_leak_gate", _GATE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod          # dataclasses resolve annotations via sys.modules
    spec.loader.exec_module(mod)
    return mod


lg = _load()


def J(*parts: str) -> str:
    return "".join(parts)


WF = ".github/workflows/x.yml"
DOC = "docs/notes.md"
MAX_ISSUE = 8

#: (rule, path, text that must hit, [near-misses that must not hit any rule]).
CASES = [
    ("home_dir", DOC, J("cd /home", "/jdoe/src"),
     ["/home/user/x", "/home/runner/work/r", "/home/ci/actions-runner/_work", "/home/g/x",
      "/srv/www/home/jdoe", "$HOME/src", "/home/<you>/x", "~/src"]),
    ("home_dir_mac", DOC, J("open /Users", "/jdoe/Desktop"),
     ["/Users/runner/work", "/Users/Shared/x", "/Users/user/x", "/api/Users/list"]),
    ("home_dir_windows", DOC, J("C:", "\\Users\\jdoe\\AppData"),
     ["C:\\Users\\runneradmin\\x", "C:\\Users\\Public\\x", "C:\\Users\\<user>\\x",
      "ABC:\\Users\\jdoe", "C:\\Program Files\\x"]),
    ("home_dir_wsl", DOC, J("/mnt/c/Users", "/jdoe/x"), ["/mnt/c/Users/Public/x", "/mnt/data/x"]),
    ("shell_prompt", DOC, J("jdoe@", "buildbox:~/src$ make"),
     ["git@github.com:org/repo.git", "user@host:~$ make", "R2@U1.6", "pin@0: x"]),
    ("ssh_target", DOC, J("ssh -p 2222 jdoe@", "buildbox.lan"),
     ["ssh user@host", "ssh git@github.com", "ssh-keygen -t ed25519", "scp a b"]),
    ("personal_email", DOC, J("mail jdoe", "@gmail.com"),
     ["4622700+someone@users.noreply.github.com", "support@u-blox.com",
      "noreply@anthropic.com", "x@gmail.community"]),
    ("machine_name", DOC, J("on Jane-Does-", "MacBook-Pro.local"),
     ["a MacBook Pro", "DESKTOP-ABC", "macbook-pro"]),
    ("self_hosted_runner", WF, J("    runs-on: [self", "-hosted, linux]"),
     ["    # never a self-hosted runner here", "    runs-on: ubuntu-24.04",
      "    name: self-hosted smoke"]),
    ("anthropic_key", DOC, J("sk-ant-", "api03-", "A" * 24), ["sk-ant-api03-short"]),
    ("github_token", DOC, J("gh", "p_", "a" * 36), ["ghp_" + "a" * 10, "xghp_" + "a" * 36]),
    ("supplier_key", DOC, J("export MOUSER_API", "_KEY='", "a1b2c3d4-" * 4, "'"),
     ["export MOUSER_API_KEY='your-key-here-goes-right-here'", "MOUSER_API_KEY=$(cat key)",
      'setenv("MOUSER_API_KEY", "test-key-123")', "MOUSER_API_KEY_FILE=/run/secrets/mouser_key",
      "?apiKey=SECRETKEY123"]),
    ("aws_key", DOC, J("AKIA", "ABCDEFGHIJKLMNOP"), ["AKIA" + "A" * 15, "XAKIA" + "A" * 16]),
    ("private_key", DOC, J("-----BEGIN ", "OPENSSH PRIVATE KEY-----"),
     ["-----BEGIN PUBLIC KEY-----", "-----BEGIN CERTIFICATE-----"]),
    ("claude_session", DOC, J("see claude.ai/code/", "session_", "A" * 20),
     [J("Claude-Session: https://claude.ai/code/", "session_", "A" * 20), "session_abc"]),
    ("private_repo", DOC, J("gchen19/", "SilkRoute/issues"),
     ["gchen19/SilkRein", "gchen19/KiCadRoutingTools-silkroute", "SilkRein"]),
    ("runner_dir", DOC, J("cd ~/actions-", "runner-buildbox"),
     ["/home/ci/actions-runner/_work", "actions-runner"]),
    ("foreign_issue_ref", DOC, J("see #", "12"),
     ["see #8", "colour #123abc", 'fill="#333"', "SR-1234", "#!/bin/sh", "# heading",
      "x#12", "https://x.org/a#12"]),
]
ALL_RULES = [*lg.RULES, lg._issue_rule(MAX_ISSUE)]


def test_every_rule_has_a_case():
    assert {r.name for r in ALL_RULES} == {c[0] for c in CASES}


@pytest.mark.parametrize(("name", "path", "hit", "misses"), CASES, ids=[c[0] for c in CASES])
def test_rule_catches_its_case(name, path, hit, misses):
    assert [h.rule.name for h in lg.find(hit, path, ALL_RULES)] == [name]


@pytest.mark.parametrize(("name", "path", "hit", "misses"), CASES, ids=[c[0] for c in CASES])
def test_rule_passes_its_near_misses(name, path, hit, misses):
    for text in misses:
        assert lg.find(text, path, ALL_RULES) == [], text


@pytest.mark.parametrize("text", [
    J('"DIGIKEY_CLIENT', '_SECRET": "', "Ab1" * 8, '"'),
    J("DIGIKEY_CLIENT", "_ID: ", "Ab1" * 8),
    J("https://api.mouser.com/api/v1/search/keyword?api", "Key=", "a1b2c3d4-" * 4),
])
def test_supplier_key_forms_are_caught_and_not_echoed(text):
    hits = lg.find(text, DOC, ALL_RULES)
    assert [h.rule.name for h in hits] == ["supplier_key"]
    assert "Ab1" not in str(hits[0])
    assert "a1b2" not in str(hits[0])


def test_path_scoped_rules_ignore_other_files():
    text = J("    runs-on: [self", "-hosted]")
    assert lg.find(text, DOC, ALL_RULES) == []
    assert lg.find(J("see #", "12"), "web/style.css", ALL_RULES) == []


def test_report_line_numbers_follow_the_source():
    hits = lg.find(J("a\nb\ncd /home", "/jdoe\n"), DOC, lg.RULES)
    assert [(h.line, h.text) for h in hits] == [(3, J("/home", "/jdoe"))]


def test_archive_members_and_png_text_are_read():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("docProps/core.xml", J("<dc:creator>jdoe", "@gmail.com</dc:creator>"))
    hits = lg.scan_blob("book.xlsx", buf.getvalue(), list(lg.RULES))
    assert [(h.path, h.rule.name) for h in hits] == [("book.xlsx!docProps/core.xml",
                                                       "personal_email")]
    assert lg.scan_blob("x.bin", b"\0" + J("/home", "/jdoe").encode(), list(lg.RULES)) == []


# --------------------------------------------------------------------------- exact layer

def test_exact_rules_parse_and_redact(capsys):
    rules = lg.parse_exact(J("# comment\n\nhost\t(?i)build", "box-7\nnoname-rule\n"))
    assert [r.name for r in rules] == ["exact:host", "exact:rule4"]
    hits = lg.find("on BUILDBOX-7 today", DOC, rules)
    assert len(hits) == 1
    assert "BUILDBOX" not in str(hits[0]) and "buildbox" not in str(hits[0]).lower()


def test_exact_rule_error_does_not_echo_the_pattern():
    with pytest.raises(ValueError) as e:
        lg.parse_exact("host\tsecret-name(")
    assert "secret-name" not in str(e.value)


# --------------------------------------------------------------------------- diff mode

def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def _commit(repo: Path, files: dict[str, str], msg: str = "change") -> str:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(k, raising=False)
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "ci@example.com")
    _git(r, "config", "user.name", "ci")
    _git(r, "config", "commit.gpgsign", "false")
    return r


def _run(repo: Path, *args: str, env: dict[str, str] | None = None) -> int:
    return lg.main(["--repo", str(repo), *args], env=env or {})


def test_a_pr_adding_a_home_path_fails(repo):
    base = _commit(repo, {"a.md": "clean\n"})
    _commit(repo, {"a.md": J("clean\nsee /home", "/someone/x\n")})
    assert _run(repo, "--diff", base) == 1
    assert _run(repo, "--rev", base) == 0


def test_diff_rules_see_only_added_lines(repo):
    base = _commit(repo, {"a.md": J("old ref #", "40\n")})
    _commit(repo, {"b.md": "new ref #5\n"})
    assert _run(repo, "--diff", base, "--max-issue", "8") == 0       # SR-40 is old text
    _commit(repo, {"c.md": J("new ref #", "41\n")})
    assert _run(repo, "--diff", base, "--max-issue", "8") == 1
    assert _run(repo, "--diff", base, "--max-issue", "8", "--diff-advisory") == 0
    assert _run(repo, "--max-issue", "8") == 0                       # tree: no #N rule


KRT_PATCH = "packages/x/autorouter/krt_patches/0.25.0/01-a.patch"
FOREIGN = J("(#", "1069)")


def _issue_lines(repo, base, capsys) -> list[int]:
    _run(repo, "--diff", base, "--max-issue", str(MAX_ISSUE))
    return [int(line.split(":")[1]) for line in capsys.readouterr().out.splitlines()
            if "foreign_issue_ref" in line]


def test_an_issue_number_in_a_line_quoted_from_krt_is_passed(repo, capsys, monkeypatch):
    """#908: a patch has to carry KRT's own lines word for word; what it adds is ours."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    patch = (f"A title\n\n- a bullet {FOREIGN}\n\n---\ndiff --git a/r.py b/r.py\n"
             f"@@ -1,3 +1,3 @@ def f(): {FOREIGN}\n # kept {FOREIGN}\n-# out {FOREIGN}\n"
             f"+# in {FOREIGN}\n")
    base = _commit(repo, {"a.md": "x\n"})
    new = _commit(repo, {KRT_PATCH: patch})
    assert _issue_lines(repo, base, capsys) == [3, 7, 10]
    # a later change shows only the lines it touches: the message is still ours, the rest KRT's
    _commit(repo, {KRT_PATCH: patch.replace("a bullet", "a new bullet").replace("kept", "left")})
    assert _issue_lines(repo, new, capsys) == [3]
    last = _commit(repo, {"b.md": "x\n"})
    _commit(repo, {"design/a.patch": patch, KRT_PATCH.replace(".patch", ".md"): patch})
    assert sorted(_issue_lines(repo, last, capsys)) == sorted([3, 7, 8, 9, 10] * 2)


def test_every_other_rule_still_reads_the_quoted_lines(repo):
    base = _commit(repo, {"a.md": "x\n"})
    _commit(repo, {KRT_PATCH: "A title\n\n---\ndiff --git a/r.py b/r.py\n"
                              + J(" # see /home", "/someone/x\n")})
    assert _run(repo, "--diff", base, "--max-issue", "8") == 1


def test_commit_messages_are_scanned(repo):
    base = _commit(repo, {"a.md": "x\n"})
    _commit(repo, {"a.md": "y\n"}, J("fix: from jdoe", "@gmail.com"))
    assert _run(repo, "--diff", base) == 1
    assert _run(repo, "--diff", base, "--diff-advisory") == 1        # a tree rule stays an error


def test_commit_trailer_is_allowed(repo):
    base = _commit(repo, {"a.md": "x\n"})
    _commit(repo, {"a.md": "y\n"},
            J("fix\n\nClaude-Session: https://claude.ai/code/", "session_", "A" * 20))
    assert _run(repo, "--diff", base) == 0


def test_require_exact(repo):
    _commit(repo, {"a.md": "on build-7\n"})
    assert _run(repo, "--require-exact") == 2
    assert _run(repo, "--require-exact", env={"LEAK_GATE_DENY": "host\tbuild-7"}) == 1
    assert _run(repo, env={"LEAK_GATE_DENY": "host\tbuild-7("}) == 2


def test_exact_rules_from_a_file(repo, tmp_path):
    _commit(repo, {"a.md": "on build-7\n"})
    deny = tmp_path / "deny.txt"
    deny.write_text("host\tbuild-7\n")
    assert _run(repo, env={"LEAK_GATE_DENY_FILE": str(deny)}) == 1


def test_dir_mode(tmp_path):
    (tmp_path / "a.md").write_text(J("cd /home", "/jdoe\n"))
    assert lg.main(["--dir", str(tmp_path)], env={}) == 1
    (tmp_path / "a.md").write_text("cd /home/user\n")
    assert lg.main(["--dir", str(tmp_path)], env={}) == 0


def test_added_lines_parser():
    diff = ("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,0 +2,2 @@\n+one\n+two\n"
            "@@ -9 +10,0 @@\n-gone\n--- a/y\n+++ /dev/null\n@@ -1 +0,0 @@\n-y\n")
    assert lg.added_lines(diff) == {"x": [(2, "one"), (3, "two")]}


# --------------------------------------------------------------------------- the hook

@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")
def test_pre_push_hook_blocks_a_leak(repo, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    (repo / ".github").mkdir()
    shutil.copy(_GATE, repo / ".github" / "leak_gate.py")
    (repo / ".githooks").mkdir()
    shutil.copy(_HOOK, repo / ".githooks" / "pre-push")
    os.chmod(repo / ".githooks" / "pre-push", 0o755)
    _git(repo, "config", "core.hooksPath", ".githooks")
    _git(repo, "remote", "add", "origin", str(remote))
    _commit(repo, {"a.md": "clean\n"})

    def push() -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", "HEAD:main"],
                              capture_output=True, text=True, check=False,
                              env={k: v for k, v in os.environ.items()
                                   if not k.startswith("LEAK_GATE")})

    assert push().returncode == 0
    _commit(repo, {"b.md": J("see /home", "/someone/x\n")})
    res = push()
    assert res.returncode != 0
    assert "home_dir" in res.stdout + res.stderr
