"""Supply-cassette record/replay layer (SR-463 P2).

The decorators are exercised two ways, following the repo's mocked-backend
convention: (1) on small fakes with a stubbed live body — record/replay
round-trip, replay-miss, env-unset pass-through, record-skips-errors; and
(2) on the *real* backend classes against the committed hand-authored fixture
under ``evals/cassettes/ne555/`` — which doubles as a drift guard that the
fixture's request normalization still matches what the backends actually key.
No network anywhere.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.footprints.backends import FootprintQuery
from kicad_mcp.footprints.digikey import DigiKeyBackend, PartListing
from kicad_mcp.footprints.lcsc import LCSCBackend
from kicad_mcp.footprints.mouser import MouserBackend
from kicad_mcp.footprints.supply_cassette import (
    ENV_VAR,
    CassetteError,
    CassetteMiss,
    supply_cassette,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
NE555_CASSETTE = REPO_ROOT / "evals" / "cassettes" / "ne555"


# --- fakes ----------------------------------------------------------------------


def _listing(mpn="NE555P", stock=100) -> PartListing:
    return PartListing(
        mpn=mpn, digikey_pn=f"{mpn}-ND", manufacturer="Texas Instruments",
        description="IC OSC SINGLE TIMER", unit_price=0.52,
        price_breaks=[(1, 0.52), (10, 0.42)], quantity_available=stock,
        product_status="Active",
        parameters={"Package / Case": "8-DIP", "Mounting Type": "Through Hole"},
    )


class FakeSearchBackend:
    """Decorated fake with a countable live body (the stubbed live function)."""

    def __init__(self, listings=None, meta=None):
        self.calls = 0
        self._listings = [_listing()] if listings is None else listings
        self._meta = {"total": 1, "returned": 1} if meta is None else meta

    @supply_cassette("digikey", listing_cls=PartListing)
    def search_parts(self, keywords, *, limit=10, manufacturer=None,
                     filter_request=None):
        self.calls += 1
        return list(self._listings), dict(self._meta)


class FakeResolveBackend:
    """Tuple-shaped (no listing_cls) fake — the ``resolve_lcsc_id`` shape."""

    def __init__(self):
        self.calls = 0

    @supply_cassette("lcsc")
    def resolve_lcsc_id(self, query):
        self.calls += 1
        return ("C123", {"source": "search", "hits": 1})


# --- decorator mechanics --------------------------------------------------------


def test_env_unset_passes_through(monkeypatch, tmp_path):
    monkeypatch.delenv(ENV_VAR, raising=False)
    be = FakeSearchBackend()
    listings, meta = be.search_parts("NE555P")
    assert be.calls == 1
    assert listings == [_listing()]
    assert meta == {"total": 1, "returned": 1}
    assert list(tmp_path.glob("*.json")) == []  # nothing written anywhere


def test_record_then_replay_round_trip(monkeypatch, tmp_path):
    be = FakeSearchBackend()

    monkeypatch.setenv(ENV_VAR, f"record:{tmp_path}")
    live = be.search_parts("NE555P", limit=5)
    assert be.calls == 1
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    entry = json.loads(files[0].read_text())
    assert entry["backend"] == "digikey"
    assert entry["method"] == "search_parts"
    # None-valued args (manufacturer, filter_request) are dropped from the key.
    assert entry["request"] == {"keywords": "NE555P", "limit": 5}

    monkeypatch.setenv(ENV_VAR, f"replay:{tmp_path}")
    replayed = be.search_parts("NE555P", limit=5)
    assert be.calls == 1  # live body NOT invoked on replay
    assert replayed[0] == live[0]  # dataclass equality incl. price-break tuples
    assert replayed[1] == live[1]
    assert isinstance(replayed[0][0], PartListing)
    assert replayed[0][0].price_breaks == [(1, 0.52), (10, 0.42)]


def test_record_then_replay_tuple_shape(monkeypatch, tmp_path):
    be = FakeResolveBackend()
    monkeypatch.setenv(ENV_VAR, f"record:{tmp_path}")
    live = be.resolve_lcsc_id(FootprintQuery(part_number="NE555P"))

    monkeypatch.setenv(ENV_VAR, f"replay:{tmp_path}")
    replayed = be.resolve_lcsc_id(FootprintQuery(part_number="NE555P"))
    assert be.calls == 1
    assert replayed == live == ("C123", {"source": "search", "hits": 1})
    assert isinstance(replayed, tuple)


def test_replay_miss_is_a_hard_error_not_live_fallback(monkeypatch, tmp_path):
    be = FakeSearchBackend()
    monkeypatch.setenv(ENV_VAR, f"replay:{tmp_path}")
    with pytest.raises(CassetteMiss) as exc:
        be.search_parts("LM7805")
    assert be.calls == 0  # never fell back to the live body
    msg = str(exc.value)
    assert "digikey.search_parts" in msg
    assert "LM7805" in msg
    assert str(tmp_path) in msg


def test_record_skips_error_responses(monkeypatch, tmp_path):
    be = FakeSearchBackend(listings=[], meta={"error": "boom", "returned": 0})
    monkeypatch.setenv(ENV_VAR, f"record:{tmp_path}")
    listings, meta = be.search_parts("NE555P")
    assert be.calls == 1 and listings == [] and meta["error"] == "boom"
    assert list(tmp_path.glob("*.json")) == []  # transient failure not poisoning


def test_malformed_env_raises(monkeypatch, tmp_path):
    be = FakeSearchBackend()
    for bad in ("replay", "cache:/x", str(tmp_path)):
        monkeypatch.setenv(ENV_VAR, bad)
        with pytest.raises(CassetteError):
            be.search_parts("NE555P")
    assert be.calls == 0


def test_duplicate_cassette_entries_error(monkeypatch, tmp_path):
    be = FakeSearchBackend()
    monkeypatch.setenv(ENV_VAR, f"record:{tmp_path}")
    be.search_parts("NE555P")
    recorded = next(tmp_path.glob("*.json"))
    (tmp_path / "copy.json").write_text(recorded.read_text())

    monkeypatch.setenv(ENV_VAR, f"replay:{tmp_path}")
    with pytest.raises(CassetteError, match="duplicate"):
        be.search_parts("NE555P")


def test_replay_against_missing_dir_errors(monkeypatch, tmp_path):
    be = FakeSearchBackend()
    monkeypatch.setenv(ENV_VAR, f"replay:{tmp_path / 'nope'}")
    with pytest.raises(CassetteError, match="does not exist"):
        be.search_parts("NE555P")


# --- real backends against the committed ne555 fixture --------------------------


@pytest.fixture
def no_creds(monkeypatch):
    """Prove hermeticity: no distributor credentials in the environment."""
    for var in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"):
        monkeypatch.delenv(var, raising=False)


def test_available_env_unset_is_unchanged(monkeypatch, no_creds):
    monkeypatch.delenv(ENV_VAR, raising=False)
    ok, why = DigiKeyBackend().available()
    assert not ok and "DIGIKEY_CLIENT_ID" in why


def test_available_replay_needs_no_creds(monkeypatch, no_creds):
    monkeypatch.setenv(ENV_VAR, f"replay:{NE555_CASSETTE}")
    for backend in (DigiKeyBackend(), MouserBackend(), LCSCBackend()):
        ok, why = backend.available()
        assert ok and "cassette replay" in why


def test_digikey_replays_committed_ne555_fixture(monkeypatch, no_creds):
    monkeypatch.setenv(ENV_VAR, f"replay:{NE555_CASSETTE}")
    backend = DigiKeyBackend()

    listings, meta = backend.search_parts("NE555P")
    assert meta == {"total": 1, "returned": 1, "exact_matches": 1}
    (hit,) = listings
    assert hit.mpn == "NE555P"
    assert hit.quantity_available > 0
    assert hit.parameters["Mounting Type"] == "Through Hole"
    assert hit.price_breaks[0] == (1, 0.52)

    # The canned alternate is out of stock and obsolete.
    (alt,), _ = backend.search_parts("LM555CN")
    assert alt.quantity_available == 0
    assert alt.product_status == "Obsolete"


def test_lcsc_replays_committed_ne555_fixture(monkeypatch, no_creds):
    monkeypatch.setenv(ENV_VAR, f"replay:{NE555_CASSETTE}")
    lcsc_id, meta = LCSCBackend().resolve_lcsc_id(
        FootprintQuery(part_number="NE555P")
    )
    assert lcsc_id == "C46749"
    assert meta["matched_package"] == "DIP-8"


def test_committed_fixture_is_marked_synthetic():
    entries = list(NE555_CASSETTE.glob("*.json"))
    assert len(entries) >= 2
    for path in entries:
        entry = json.loads(path.read_text())
        assert entry.get("_synthetic") is True, f"{path.name} lacks _synthetic"
