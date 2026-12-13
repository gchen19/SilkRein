"""SR-407 step 3 — the shared "who owns this net?" helpers.

`dominant_consumer` and `net_ics` replace five open-coded variants across the
motif library. These tests pin the details that make the extraction *behaviour-
preserving*, because each one is a silent behaviour change if a later cleanup
"simplifies" it.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd._util import dominant_consumer, net_ics


# ---------------------------------------------------------------------------
# dominant_consumer
# ---------------------------------------------------------------------------

def test_picks_the_highest_pin_count_member():
    nodes = [("R1", "2"), ("U1", "3"), ("C1", "1")]
    pc = {"R1": 2, "U1": 8, "C1": 2}
    assert dominant_consumer(nodes, pc) == ("U1", "3")


def test_exclude_skips_the_motifs_own_members():
    nodes = [("R1", "2"), ("U1", "3")]
    pc = {"R1": 2, "U1": 8}
    # Excluding the IC does NOT yield None: R1 has 2 memberships, which clears
    # the best_pc = 1 seed. Callers that want passives out pass `is_passive`
    # too — excluding by ref alone is not the same filter.
    assert dominant_consumer(nodes, pc, exclude=("U1",)) == ("R1", "2")
    assert dominant_consumer(nodes, pc, exclude=("U1", "R1")) is None


def test_is_passive_callback_skips_classified_passives():
    nodes = [("R9", "1"), ("U1", "3")]
    pc = {"R9": 5, "U1": 4}          # R9 has the higher count...
    got = dominant_consumer(nodes, pc, is_passive=lambda r: r.startswith("R"))
    assert got == ("U1", "3"), "a classified passive must never win"


def test_seed_is_one_so_a_two_pin_nonpassive_still_counts():
    """LOAD-BEARING: the seed is best_pc = 1 with a strict `>`, so an
    UNCLASSIFIED 2-pin member counts as a consumer. On the symbol-less
    (board-dialect) specs that is the common case, and raising the seed to 2
    would silently drop those matches."""
    nodes = [("X1", "1")]
    assert dominant_consumer(nodes, {"X1": 2}) == ("X1", "1")
    # ...but a genuine 1-pin member does not clear the seed.
    assert dominant_consumer([("TP1", "1")], {"TP1": 1}) is None


def test_ties_keep_the_first_in_node_order():
    """LOAD-BEARING: strict `>` means the FIRST maximum wins, so the result
    depends on net-node ordering exactly as the three original closures did.
    `spec_canon` makes that order deterministic — do not 'improve' this to a
    sorted scan."""
    pc = {"U1": 8, "U2": 8}
    assert dominant_consumer([("U1", "3"), ("U2", "7")], pc) == ("U1", "3")
    assert dominant_consumer([("U2", "7"), ("U1", "3")], pc) == ("U2", "7")


def test_empty_and_all_excluded():
    assert dominant_consumer([], {}) is None
    assert dominant_consumer([("R1", "1")], {"R1": 2}, exclude=("R1",)) is None


# ---------------------------------------------------------------------------
# net_ics
# ---------------------------------------------------------------------------

_PARTS = {"U1": object(), "U2": object(), "R1": object()}


def test_unique_dedupes_and_sorts():
    nodes = [("U2", "1"), ("U1", "5"), ("U1", "6"), ("R1", "1")]
    pc = {"U1": 8, "U2": 4, "R1": 2}
    assert net_ics(nodes, pc, _PARTS) == ["U1", "U2"]


def test_unique_false_counts_memberships_in_node_order():
    """LOAD-BEARING for bias_string: it counts MEMBERSHIPS, so an IC with two
    pins on the same net contributes two entries. Collapsing to a set would make
    its `len(jics) != 1` tap check start accepting ladders it used to reject."""
    nodes = [("U1", "5"), ("U1", "6"), ("R1", "1")]
    pc = {"U1": 8, "R1": 2}
    assert net_ics(nodes, pc, _PARTS, unique=False) == ["U1", "U1"]
    assert net_ics(nodes, pc, _PARTS, unique=True) == ["U1"]


def test_min_pins_is_explicit_and_both_values_are_in_use():
    """The corpus really does contain 3-pin regulators (ams1117, the
    dual_ldo_power_tree LDOs), so >=3 and >=4 give different answers on real
    parts. The threshold stays a per-caller argument until that is measured over
    the full floor set — see the note in _util.py."""
    nodes = [("U1", "1")]
    pc = {"U1": 3}
    assert net_ics(nodes, pc, _PARTS, min_pins=3) == ["U1"]
    assert net_ics(nodes, pc, _PARTS, min_pins=4) == []


def test_parts_membership_is_required():
    """A ref present on a net but absent from parts_by_ref (a stale node) is not
    an IC — every original copy tested `r in parts_by_ref` and so does this."""
    nodes = [("GHOST", "1")]
    assert net_ics(nodes, {"GHOST": 8}, _PARTS) == []
