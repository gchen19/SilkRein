"""Public mode of ``.github/claim.py``: nothing that names the box reaches GitHub.

On a public repository the claim comment and every ``refs/silkroute-claims/*``
blob are world-readable. Private-mode records carry the hostname (``machine``)
and the absolute working directory (``worktree``, which spells the user name).
Public mode replaces the hostname with an opaque per-clone box id, never sends
the path, and refuses to write a claim without a session identity, while the
lock ref, the reaper, ``--adopt`` and exit codes 3/4 work as before.

Every GitHub call goes to an in-process fake backed by a real bare repo, so the
lock ref's create-or-fail is git's own, and every byte claim.py sends is
recorded. The leak assertions read that recording: if a hostname, user name or
path is in any argument of any call, the test fails, whichever field carried it.
"""
from __future__ import annotations

import base64
import getpass
import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_CLAIM_PY = _REPO / ".github" / "claim.py"
_OVERLAY_CONFIG = _REPO / ".github" / "public_release" / "overlay" / ".github" / "claim_public.json"
_SHIPPED_CONFIG = _REPO / ".github" / "claim_public.json"

NWO = "octo/public-repo"
HOST = "secret-host-q7x"
USER = "secretuser"
_GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
    "PATH": "/usr/bin:/bin",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
}
_IDENTITY_ENV = ("SILKROUTE_AGENT_ID", "SILKROUTE_AGENT", "SILKROUTE_SESSION_ID",
                 "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID",
                 "SILKROUTE_AGENT_PID", "CLAUDE_PID",
                 "SILKROUTE_CLAIM_PUBLIC", "SILKROUTE_CLAIM_NO_AUTO_HEARTBEAT")


def _git(*args: str, cwd: Path, stdin: str | None = None) -> str:
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                          check=False, input=stdin, env=_GIT_ENV | {"HOME": str(cwd)})
    assert proc.returncode == 0, f"git {args}: {proc.stderr}"
    return proc.stdout.strip()


def _load_claim():
    spec = importlib.util.spec_from_file_location("_claim_public_under_test", _CLAIM_PY)
    assert spec
    assert spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeHub:
    """The slice of the GitHub API claim.py uses. Refs live in a real bare repo."""

    def __init__(self, origin: Path) -> None:
        self.origin = origin
        self.now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.comments: dict[int, list[dict]] = {}
        self.labels: dict[int, set[str]] = {}
        self.open_prs: list[dict] = []
        self.calls: list[list[str]] = []
        self._next_id = 1000

    def sent(self) -> str:
        """Every argument of every call: all claim.py ever told GitHub."""
        return "\n".join(" ".join(c) for c in self.calls)

    def refs(self) -> dict[str, str]:
        out = {}
        for line in _git("show-ref", cwd=self.origin).splitlines():
            sha, _, ref = line.partition(" ")
            out[ref] = sha
        return out

    def lock(self, issue: int) -> str | None:
        sha = self.refs().get(f"refs/silkroute-claims/{issue}")
        return None if sha is None else _git("cat-file", "-p", sha, cwd=self.origin)

    def payload(self, issue: int) -> dict | None:
        for c in reversed(self.comments.get(issue, [])):
            m = re.search(r"```silkroute-claim\s*\n(.*?)\n```", c["body"], re.DOTALL)
            if m:
                return json.loads(m.group(1))
        return None

    def __call__(self, args: list[str], *, check: bool = True):
        self.calls.append(list(args))
        rc, out, err = self._dispatch(list(args))
        if check and rc != 0:
            pytest.fail(f"unhandled gh call: {args}\n{err}")
        return subprocess.CompletedProcess(args, rc, out, err)

    @staticmethod
    def _ok(payload) -> tuple[int, str, str]:
        return 0, json.dumps(payload), ""

    def _dispatch(self, a: list[str]) -> tuple[int, str, str]:
        if a[:2] == ["api", "-i"]:
            return 0, f"HTTP/2 200\ndate: {self.now:%a, %d %b %Y %H:%M:%S} GMT\n\n{{}}\n", ""
        verb = {"api": self._api, "pr": self._pr, "issue": self._issue}.get(a[0])
        return verb(a[1:]) if verb else (1, "", f"unhandled: {a}")

    def _pr(self, a: list[str]) -> tuple[int, str, str]:
        head = a[a.index("--head") + 1]
        return self._ok([p for p in self.open_prs if p["headRefName"] == head])

    def _issue(self, a: list[str]) -> tuple[int, str, str]:
        if a[0] == "view":
            num = int(a[1])
            return self._ok({"number": num, "title": f"issue {num}", "state": "OPEN",
                             "labels": [{"name": "enhancement"}],
                             "url": f"https://github.com/{NWO}/issues/{num}"})
        if a[0] == "list":
            want = a[a.index("--label") + 1]
            return self._ok([{"number": n, "title": ""}
                             for n in sorted(self.labels) if want in self.labels[n]])
        bag = self.labels.setdefault(int(a[1]), set())       # edit
        for i, tok in enumerate(a):
            if tok == "--add-label":
                bag.add(a[i + 1])
            elif tok == "--remove-label":
                bag.discard(a[i + 1])
        return 0, "", ""

    def _api(self, a: list[str]) -> tuple[int, str, str]:
        method = "GET"
        if a[0] == "-X":
            method, a = a[1], a[2:]
        fields = dict(a[i + 1].split("=", 1) for i, t in enumerate(a) if t == "-f")
        routes = (
            (r"issues/(\d+)/comments", self._comments),
            (r"issues/comments/(\d+)", self._comment),
            (r"git/blobs", self._blob_create),
            (r"git/blobs/(\w+)", self._blob_read),
            (r"git/refs", self._ref_create),
            (r"git/refs/(.+)", self._ref_delete),
            (r"git/ref/(.+)", self._ref_read),
            (r"compare/(.+)\.\.\.(.+)", self._compare),
        )
        for pattern, handler in routes:
            if m := re.fullmatch(rf"repos/{NWO}/{pattern}", a[0]):
                return handler(m, method, fields)
        return 1, "", f"unhandled api: {a[0]}"

    def _stamp(self) -> str:
        return self.now.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _comments(self, m, method, fields) -> tuple[int, str, str]:
        bag = self.comments.setdefault(int(m.group(1)), [])
        if "body" not in fields:
            return self._ok(bag)
        bag.append({"id": self._next_id, "body": fields["body"], "updated_at": self._stamp(),
                    "author_association": "OWNER"})
        self._next_id += 1
        return self._ok({"id": self._next_id - 1})

    def _comment(self, m, method, fields) -> tuple[int, str, str]:
        for bag in self.comments.values():
            for i, c in enumerate(bag):
                if c["id"] != int(m.group(1)):
                    continue
                if method == "DELETE":
                    bag.pop(i)
                else:
                    c.update(body=fields["body"], updated_at=self._stamp())
                return self._ok({})
        return 1, "", "no such comment"

    def _blob_create(self, m, method, fields) -> tuple[int, str, str]:
        return self._ok({"sha": _git("hash-object", "-w", "--stdin", cwd=self.origin,
                                     stdin=fields["content"])})

    def _blob_read(self, m, method, fields) -> tuple[int, str, str]:
        raw = _git("cat-file", "-p", m.group(1), cwd=self.origin)
        return self._ok({"content": base64.b64encode(raw.encode()).decode()})

    def _ref_create(self, m, method, fields) -> tuple[int, str, str]:
        # git's own create-or-fail: the test-and-set under test.
        proc = subprocess.run(["git", "update-ref", "--stdin"], cwd=str(self.origin),
                              input=f"create {fields['ref']} {fields['sha']}\n",
                              capture_output=True, text=True, check=False, env=_GIT_ENV)
        return (0, "{}", "") if proc.returncode == 0 else (1, "", "Reference already exists")

    def _ref_delete(self, m, method, fields) -> tuple[int, str, str]:
        if f"refs/{m.group(1)}" not in self.refs():
            return 1, "", "Reference does not exist"
        _git("update-ref", "-d", f"refs/{m.group(1)}", cwd=self.origin)
        return self._ok({})

    def _ref_read(self, m, method, fields) -> tuple[int, str, str]:
        sha = self.refs().get(f"refs/{m.group(1)}")
        if not sha:
            return 1, "", "Not Found"
        return self._ok({"sha": sha, "type": _git("cat-file", "-t", sha, cwd=self.origin)})

    def _compare(self, m, method, fields) -> tuple[int, str, str]:
        n = _git("rev-list", "--count", f"{m.group(1)}..{m.group(2)}", cwd=self.origin)
        return self._ok({"ahead_by": int(n)})


@pytest.fixture
def box(tmp_path, monkeypatch):
    """One clone in public mode, on a host and user with distinctive names."""
    origin, repo = tmp_path / "origin.git", tmp_path / "repo"
    origin.mkdir()
    repo.mkdir()
    _git("init", "--bare", "-b", "main", ".", cwd=origin)
    _git("init", "-b", "main", ".", cwd=repo)
    (repo / "README").write_text("seed\n")
    _git("add", "-A", cwd=repo)
    _git("commit", "-m", "seed", cwd=repo)
    _git("remote", "add", "origin", str(origin), cwd=repo)
    _git("push", "-u", "origin", "main", cwd=repo)

    for var in _IDENTITY_ENV:
        monkeypatch.delenv(var, raising=False)
    claim = _load_claim()
    config = tmp_path / "claim_public.json"
    config.write_text('{"public": true}\n')
    monkeypatch.setattr(claim, "PUBLIC_MODE_FILE", str(config))
    hub = FakeHub(origin)
    monkeypatch.setattr(claim, "_gh", hub)
    claim._REPO_ROOT_CACHE = str(repo)
    claim._NWO_CACHE = NWO
    monkeypatch.setattr(claim.socket, "gethostname", lambda: HOST)
    monkeypatch.setattr(claim.getpass, "getuser", lambda: USER)
    cwd = tmp_path / f"{USER}-home" / "worktrees" / "feature"
    cwd.mkdir(parents=True)
    monkeypatch.chdir(cwd)
    claim.hub = hub
    claim.config = config
    return claim


def run(claim, monkeypatch, agent: str | None, *argv: str) -> int:
    if agent is None:
        monkeypatch.delenv("SILKROUTE_AGENT_ID", raising=False)
    else:
        monkeypatch.setenv("SILKROUTE_AGENT_ID", agent)
    return claim.main(list(argv))


def _assert_no_box_identity(claim) -> None:
    sent = claim.hub.sent()
    for secret in (HOST, USER, os.getcwd(), str(Path.home()), getpass.getuser()):
        assert secret.lower() not in sent.lower(), f"{secret!r} reached GitHub"
    assert '"worktree"' not in sent
    assert "/home/" not in sent
    assert "/Users/" not in sent
    for issue in claim.hub.comments:
        for c in claim.hub.comments[issue]:
            assert "| worktree |" not in c["body"]
    scrub = _REPO / ".github" / "public_release" / "scrub_rules.py"
    if scrub.exists():  # the release leak gate, where this tree has it
        spec = importlib.util.spec_from_file_location("_scrub_rules_3539", scrub)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod            # dataclasses resolve through it
        spec.loader.exec_module(mod)
        assert mod.find_leaks(sent) == []


# --- the round trip -------------------------------------------------------------


def test_claim_heartbeat_release_round_trip_sends_no_box_identity(box, monkeypatch):
    assert run(box, monkeypatch, "agent-one", "claim", "41") == 0
    lock = json.loads(box.hub.lock(41))
    payload = box.hub.payload(41)
    for record in (lock, payload):
        assert "worktree" not in record
        assert re.fullmatch(r"box-[0-9a-f]{8}", record["machine"])
        assert record["agent"] == "agent-one"
    assert payload["branch"] in {r[len("refs/heads/"):] for r in box.hub.refs()}

    assert run(box, monkeypatch, "agent-one", "heartbeat", "41") == 0
    assert box.hub.payload(41)["beat"] == 2
    assert run(box, monkeypatch, "agent-one", "release", "41") == 0
    assert box.hub.lock(41) is None
    assert box.hub.payload(41) is None
    _assert_no_box_identity(box)


def test_box_id_is_stable_per_clone_and_not_the_hostname(box, monkeypatch):
    first = box._box_id()
    box._BOX_ID_CACHE = None
    assert box._box_id() == first
    assert HOST not in first


def test_box_id_outside_a_clone_is_still_opaque(box, monkeypatch):
    """`whoami` is offline and may run outside a clone; it must not crash."""
    def no_clone():
        raise subprocess.CalledProcessError(128, ["git", "rev-parse"])
    monkeypatch.setattr(box, "_breadcrumb_dir", no_clone)
    box._BOX_ID_CACHE = None
    assert re.fullmatch(r"box-[0-9a-f]{8}", box._box_id())


def test_a_held_issue_exits_3_and_the_holder_message_names_no_box(box, monkeypatch, capsys):
    assert run(box, monkeypatch, "agent-one", "claim", "42") == 0
    assert run(box, monkeypatch, "agent-two", "claim", "42") == 3
    assert HOST not in capsys.readouterr().err
    _assert_no_box_identity(box)


def test_the_lock_ref_is_still_the_test_and_set(box, monkeypatch):
    """A lock with no branch (a dead acquisition) still refuses a new claim."""
    holder = json.dumps({"agent": "agent-other", "machine": "box-00000000",
                         "taken_at": "2026-12-01T11:59:00Z", "ttl_minutes": 240})
    sha = _git("hash-object", "-w", "--stdin", cwd=box.hub.origin, stdin=holder)
    _git("update-ref", "refs/silkroute-claims/43", sha, cwd=box.hub.origin)
    assert run(box, monkeypatch, "agent-one", "claim", "43") == 3
    assert box.hub.payload(43) is None


def test_adopt_takes_the_lock_and_records_no_path(box, monkeypatch):
    base = box.hub.refs()["refs/heads/main"]
    _git("update-ref", "refs/heads/feat/44-handed-off", base, cwd=box.hub.origin)
    assert run(box, monkeypatch, "agent-one", "claim", "44") == 3   # no record: inspect first
    assert run(box, monkeypatch, "agent-one", "claim", "44", "--adopt") == 0
    assert json.loads(box.hub.lock(44))["mode"] == "adopt"
    box.hub.comments[44] = []                       # record gone, lock still up
    assert run(box, monkeypatch, "agent-two", "claim", "44", "--adopt") == 3
    _assert_no_box_identity(box)


def test_a_lost_claim_exits_4(box, monkeypatch):
    assert run(box, monkeypatch, "agent-one", "claim", "45") == 0
    crumb = Path(box._breadcrumb_path(45))
    mine = crumb.read_text()
    _git("update-ref", "-d", "refs/silkroute-claims/45", cwd=box.hub.origin)
    box.hub.comments[45] = []
    assert run(box, monkeypatch, "agent-two", "claim", "45", "--adopt") == 0
    crumb.write_text(mine)          # agent-two adopted from another clone
    assert run(box, monkeypatch, "agent-one", "heartbeat", "45") == 4


def test_reaper_releases_an_empty_expired_claim_made_on_this_box(box, monkeypatch):
    assert run(box, monkeypatch, "agent-one", "claim", "46", "--ttl", "10") == 0
    branch = box.hub.payload(46)["branch"]
    box.hub.now += timedelta(minutes=30)
    assert run(box, monkeypatch, "agent-two", "reap") == 0
    assert f"refs/heads/{branch}" not in box.hub.refs()
    assert box.hub.lock(46) is None


def test_reaper_hands_off_a_claim_from_another_box_without_naming_this_one(
        box, monkeypatch):
    assert run(box, monkeypatch, "agent-one", "claim", "47", "--ttl", "10") == 0
    comment = box.hub.comments[47][-1]
    payload = box.hub.payload(47)
    payload["machine"] = "box-0badc0de"
    comment["body"] = box._claim_body(payload, "https://example.invalid")
    box.hub.now += timedelta(minutes=30)
    assert run(box, monkeypatch, "agent-two", "reap") == 0
    assert f"refs/heads/{payload['branch']}" in box.hub.refs()   # kept: unverifiable
    assert "stale-claim" in box.hub.labels[47]
    _assert_no_box_identity(box)


# --- a public issue takes comments from anyone (#958) -------------------------------


def _forge(claim, issue: int, association: str | None, **fields) -> dict:
    """A well-formed, long expired claim comment that somebody else wrote."""
    payload = {"agent": "x", "machine": claim._agent_id("agent-one")[0], "base": "main",
               "issue": issue, "ttl_minutes": 0, "beat": 1, "v": 2,
               "claimed_at": "2026-11-01T00:00:00Z", **fields}
    comment = {"id": 1, "body": claim._claim_body(payload, "https://example.invalid"),
               "updated_at": "2026-11-01T00:00:00Z", "author_association": association}
    claim.hub.comments.setdefault(issue, []).append(comment)
    return comment


@pytest.mark.parametrize("association", ["NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", None])
def test_a_strangers_claim_comment_deletes_nothing(box, monkeypatch, association):
    _git("update-ref", "refs/heads/feat/60-real", "refs/heads/main", cwd=box.hub.origin)
    forged = _forge(box, 61, association, branch="feat/60-real")
    assert run(box, monkeypatch, "agent-one", "reap", "--issue", "61") == 0
    assert "refs/heads/feat/60-real" in box.hub.refs()
    assert box.hub.comments[61] == [forged]


def test_the_same_comment_from_a_maintainer_is_a_claim(box, monkeypatch):
    # The control: without it the test above would pass on a malformed forgery.
    _git("update-ref", "refs/heads/feat/60-real", "refs/heads/main", cwd=box.hub.origin)
    _forge(box, 61, "OWNER", branch="feat/60-real")
    assert run(box, monkeypatch, "agent-one", "reap", "--issue", "61") == 0
    assert "refs/heads/feat/60-real" not in box.hub.refs()


def test_a_strangers_comment_cannot_displace_a_live_claim(box, monkeypatch):
    assert run(box, monkeypatch, "agent-one", "claim", "62") == 0
    branch = box.hub.payload(62)["branch"]
    _forge(box, 62, "NONE", branch=branch)          # newer than the real one
    assert run(box, monkeypatch, "agent-two", "claim", "62") == 3
    assert box.hub.lock(62) is not None
    assert run(box, monkeypatch, "agent-one", "heartbeat", "62") == 0


@pytest.mark.parametrize(("fork", "kept"), [(True, False), (False, True)])
def test_only_this_repositorys_pr_keeps_an_expired_claim(box, monkeypatch, fork, kept):
    assert run(box, monkeypatch, "agent-one", "claim", "63", "--ttl", "10") == 0
    branch = box.hub.payload(63)["branch"]
    box.hub.open_prs = [{"number": 900, "headRefName": branch, "isCrossRepository": fork}]
    box.hub.now += timedelta(minutes=30)
    assert run(box, monkeypatch, "agent-two", "reap") == 0
    assert (f"refs/heads/{branch}" in box.hub.refs()) is kept


# --- identity ---------------------------------------------------------------------


def test_public_mode_refuses_a_claim_with_no_session_identity(box, monkeypatch, capsys):
    assert run(box, monkeypatch, None, "claim", "48") == 2
    assert "SILKROUTE_AGENT_ID" in capsys.readouterr().err
    assert box.hub.lock(48) is None


def test_a_session_anchor_is_enough(box, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "11111111-2222-3333-4444-555555555555")
    assert run(box, monkeypatch, None, "claim", "49") == 0
    assert box.hub.payload(49)["agent"].startswith("agent-")
    _assert_no_box_identity(box)


@pytest.mark.parametrize("name", [f"{HOST}-worker", f"{USER}s-agent"])
def test_public_mode_refuses_a_name_that_spells_the_box(box, monkeypatch, name):
    assert run(box, monkeypatch, name, "claim", "50") == 2
    assert box.hub.lock(50) is None
    assert HOST not in box.hub.sent()


# --- mode selection ---------------------------------------------------------------


def test_private_mode_still_records_host_and_worktree(box, monkeypatch):
    monkeypatch.setattr(box, "PUBLIC_MODE_FILE", str(box.config) + ".absent")
    assert run(box, monkeypatch, "agent-one", "claim", "51") == 0
    payload = box.hub.payload(51)
    assert payload["machine"] == HOST
    assert payload["worktree"] == os.getcwd()
    assert json.loads(box.hub.lock(51))["worktree"] == os.getcwd()


def test_the_env_can_turn_public_mode_on_but_not_off(box, monkeypatch):
    monkeypatch.setenv("SILKROUTE_CLAIM_PUBLIC", "0")
    assert box._public_mode()                       # the config file wins
    monkeypatch.setattr(box, "PUBLIC_MODE_FILE", str(box.config) + ".absent")
    assert not box._public_mode()
    monkeypatch.setenv("SILKROUTE_CLAIM_PUBLIC", "1")
    assert box._public_mode()


def test_an_unreadable_config_fails_closed(box):
    box.config.write_text("{not json")
    assert box._public_mode()
    box.config.write_text('{"public": false}')
    assert not box._public_mode()


def test_the_public_tree_ships_the_public_config():
    """Private tree: the overlay carries it and the tree itself does not.
    Public tree (no release tooling): the file is in place and says public."""
    if (_REPO / ".github" / "public_release").exists():
        assert json.loads(_OVERLAY_CONFIG.read_text())["public"] is True
        assert not _SHIPPED_CONFIG.exists()
    else:
        assert json.loads(_SHIPPED_CONFIG.read_text())["public"] is True
