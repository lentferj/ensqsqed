# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""Duplicate detection and cleanup for the sysex library store.

These tests pin the third layer of the library: ``find_matches`` (the tier
shape, including the case where the name differs but the sound is identical),
``discard`` (the annotation merge that keeps the best of a duplicate group),
and ``duplicate_groups`` (the report-shaped scan that never deletes anything).

Every database path is injected from ``tmp_path``. Names are invented; none is
Ensoniq's.
"""

from __future__ import annotations

import pytest

from sq import messages as m
from sq import syxdb
from sq.messages import SOUND_BYTES
from sq.syxdb import SyxLibrary


def _record(name: str = "Night Pad", seed: int = 0) -> bytes:
    """One synthetic 204-byte sound carrying a real encoded name."""
    record = bytearray((index * 7 + 3 + seed) & 0xFF for index in range(SOUND_BYTES))
    m.encode_name(record, name)
    return bytes(record)


def _insert(
    library: SyxLibrary,
    record: bytes,
    *,
    slot: int | None = None,
    label: str = "bank 1",
    name: str | None = None,
) -> int:
    """Insert one record with the provenance every caller must supply."""
    return library.insert_record(
        record,
        source_kind="syx",
        source_path="fixtures/night.syx",
        source_slot=slot,
        source_label=label,
        name=name,
    )


@pytest.fixture
def library(tmp_path):
    """An empty library in a temporary directory, closed afterwards."""
    store = SyxLibrary(str(tmp_path / "library.db"))
    try:
        yield store
    finally:
        store.close()


# ---------------------------------------------------------------------------
# find_matches
# ---------------------------------------------------------------------------


class TestFindMatches:
    """find_matches hits active rows that share a sound digest."""

    def test_a_hit_carries_the_full_tier(self, library):
        row_id = _insert(library, _record("Night Pad"))

        matches = library.find_matches(_record("Night Pad"), kind="sound")

        assert len(matches) == 1
        assert matches[0].row.id == row_id
        assert matches[0].tier == "full"

    def test_names_differ_is_false_when_names_agree(self, library):
        _insert(library, _record("Night Pad"))

        matches = library.find_matches(_record("Night Pad"), kind="sound")

        assert matches[0].names_differ is False

    def test_names_differ_is_true_when_only_the_name_changed(self, library):
        # The name is masked out of the digest, so a rename still matches --
        # but the tier stays "full" in v1 and names_differ flags the rename.
        _insert(library, _record("Night Pad"))

        matches = library.find_matches(_record("Other Name"), kind="sound")

        assert len(matches) == 1
        assert matches[0].tier == "full"
        assert matches[0].names_differ is True

    def test_inactive_rows_are_not_hits(self, library):
        row_id = _insert(library, _record("Night Pad"))
        library.set_active(row_id, False)

        matches = library.find_matches(_record("Night Pad"), kind="sound")

        assert matches == []

    def test_a_distinct_sound_does_not_match(self, library):
        _insert(library, _record("Night Pad"))
        different = bytearray(_record("Night Pad"))
        different[0] ^= 0xFF
        m.encode_name(different, "Night Pad")

        matches = library.find_matches(bytes(different), kind="sound")

        assert matches == []

    def test_an_empty_library_returns_no_matches(self, library):
        assert library.find_matches(_record("Night Pad"), kind="sound") == []

    def test_derived_name_is_what_gets_compared(self, library):
        # A row stored under an explicit name still compares against the
        # incoming record's derived name, not the stored digest's name.
        _insert(library, _record("Night Pad"), name="Renamed On Import")

        matches = library.find_matches(_record("Night Pad"), kind="sound")

        assert len(matches) == 1
        assert matches[0].names_differ is True


# ---------------------------------------------------------------------------
# discard
# ---------------------------------------------------------------------------


class TestDiscardMerge:
    """discard merges annotations into a survivor, then hard-deletes the row."""

    def test_same_id_is_refused(self, library):
        row_id = _insert(library, _record())

        with pytest.raises(ValueError, match=r"cannot merge record .* into itself"):
            library.discard(row_id, merge_into=row_id)

    def test_missing_doomed_id_is_refused(self, library):
        survivor = _insert(library, _record())

        with pytest.raises(ValueError, match="no library record"):
            library.discard(9999, merge_into=survivor)

    def test_missing_survivor_id_is_refused(self, library):
        doomed = _insert(library, _record())

        with pytest.raises(ValueError, match="no library record"):
            library.discard(doomed, merge_into=9999)

    def test_plain_discard_of_a_missing_id_is_refused(self, library):
        row_id = _insert(library, _record())
        library.discard(row_id)

        with pytest.raises(KeyError, match=f"id {row_id}"):
            library.discard(row_id)

    def test_rating_becomes_the_maximum(self, library):
        doomed = _insert(library, _record("Doomed"))
        survivor = _insert(library, _record("Survivor"))
        library.set_rating(doomed, 4)
        library.set_rating(survivor, 2)

        library.discard(doomed, merge_into=survivor)

        assert library.get(survivor).rating == 4

    def test_favourite_is_true_if_either_side_had_it(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())
        library.set_favourite(doomed, True)

        library.discard(doomed, merge_into=survivor)

        assert library.get(survivor).favourite is True

    def test_favourite_stays_true_when_only_survivor_had_it(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())
        library.set_favourite(survivor, True)

        library.discard(doomed, merge_into=survivor)

        assert library.get(survivor).favourite is True

    def test_favourite_stays_false_when_neither_had_it(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())

        library.discard(doomed, merge_into=survivor)

        assert library.get(survivor).favourite is False

    def test_tags_are_filled_when_the_survivor_has_none(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())
        library.set_tags(doomed, "doomed-tag")

        library.discard(doomed, merge_into=survivor)

        assert library.get(survivor).tags == "doomed-tag"

    def test_tags_are_kept_when_the_survivor_has_them(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())
        library.set_tags(doomed, "doomed-tag")
        library.set_tags(survivor, "survivor-tag")

        library.discard(doomed, merge_into=survivor)

        assert library.get(survivor).tags == "survivor-tag"

    def test_tags_are_never_concatenated(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())
        library.set_tags(doomed, "doomed-tag")
        library.set_tags(survivor, "survivor-tag")

        library.discard(doomed, merge_into=survivor)

        stored = library.get(survivor)
        assert stored is not None
        assert stored.tags == "survivor-tag"
        assert "doomed-tag" not in stored.tags

    def test_note_is_filled_when_the_survivor_has_none(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())
        library.set_note(doomed, "doomed note")

        library.discard(doomed, merge_into=survivor)

        assert library.get(survivor).note == "doomed note"

    def test_note_is_kept_when_the_survivor_has_it(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())
        library.set_note(doomed, "doomed note")
        library.set_note(survivor, "survivor note")

        library.discard(doomed, merge_into=survivor)

        assert library.get(survivor).note == "survivor note"

    def test_imported_at_becomes_the_earliest(self, library, monkeypatch):
        counter = iter([100.0, 200.0])
        monkeypatch.setattr(syxdb.time, "time", lambda: next(counter))
        doomed = _insert(library, _record())  # imported_at 100
        survivor = _insert(library, _record())  # imported_at 200

        library.discard(doomed, merge_into=survivor)

        assert library.get(survivor).imported_at == 100.0

    def test_the_doomed_row_is_hard_deleted(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())

        library.discard(doomed, merge_into=survivor)

        assert library.get(doomed) is None
        assert library.count() == 1

    def test_plain_discard_deletes_without_merging(self, library):
        row_id = _insert(library, _record())

        library.discard(row_id)

        assert library.get(row_id) is None
        assert library.count() == 0

    def test_merge_is_atomic_on_a_missing_id(self, library):
        doomed = _insert(library, _record())
        survivor = _insert(library, _record())
        library.set_rating(survivor, 2)

        with pytest.raises(ValueError, match="no library record"):
            library.discard(doomed, merge_into=9999)

        # Nothing was touched.
        assert library.get(doomed) is not None
        assert library.get(survivor).rating == 2


# ---------------------------------------------------------------------------
# duplicate_groups
# ---------------------------------------------------------------------------


class TestDuplicateGroups:
    """duplicate_groups reports groups without deleting anything."""

    def test_singletons_are_skipped(self, library):
        _insert(library, _record("Unique One", 1))
        _insert(library, _record("Unique Two", 2))

        assert library.duplicate_groups() == []

    def test_groups_are_formed_by_sound_digest(self, library):
        for _ in range(3):
            _insert(library, _record("Same", 0))

        groups = library.duplicate_groups()

        assert len(groups) == 1
        assert 1 + len(groups[0].others) == 3

    def test_counts_add_up_across_groups(self, library):
        for _ in range(3):
            _insert(library, _record("Same A", 0))
        for _ in range(2):
            _insert(library, _record("Same B", 1))

        groups = library.duplicate_groups()

        assert len(groups) == 2
        total = sum(1 + len(group.others) for group in groups)
        assert total == 5

    def test_a_scan_deletes_nothing(self, library):
        for _ in range(3):
            _insert(library, _record("Same", 0))
        before = library.count()

        library.duplicate_groups()

        assert library.count() == before

    def test_the_scan_is_deterministic(self, library):
        for _ in range(3):
            _insert(library, _record("Same", 0))

        first = library.duplicate_groups()
        second = library.duplicate_groups()

        def shape(groups):
            return [(g.digest, g.best.id, [r.id for r in g.others]) for g in groups]

        assert shape(first) == shape(second)

    def test_each_other_carries_the_full_tier(self, library):
        for _ in range(2):
            _insert(library, _record("Same", 0))

        groups = library.duplicate_groups()

        pairs = groups[0].with_tiers(library.codec)
        assert all(tier == "full" for _, tier in pairs[1:])

    def test_inactive_rows_are_excluded_by_default(self, library):
        ids = [_insert(library, _record("Same", 0)) for _ in range(2)]
        library.set_active(ids[0], False)

        assert library.duplicate_groups() == []

    def test_inactive_rows_are_included_when_requested(self, library):
        ids = [_insert(library, _record("Same", 0)) for _ in range(2)]
        library.set_active(ids[0], False)

        groups = library.duplicate_groups(inactive=True)

        assert len(groups) == 1
        assert 1 + len(groups[0].others) == 2


class TestSurvivorSelection:
    """The best row follows: rating, favourite, imported_at, then id."""

    def test_highest_rating_wins(self, library):
        first = _insert(library, _record("Same", 0))
        second = _insert(library, _record("Same", 0))
        library.set_rating(first, 2)
        library.set_rating(second, 5)

        groups = library.duplicate_groups()

        assert groups[0].best.id == second

    def test_favourite_breaks_a_rating_tie(self, library):
        first = _insert(library, _record("Same", 0))
        second = _insert(library, _record("Same", 0))
        library.set_rating(first, 3)
        library.set_rating(second, 3)
        library.set_favourite(second, True)

        groups = library.duplicate_groups()

        assert groups[0].best.id == second

    def test_earliest_imported_at_breaks_the_remaining_tie(self, library, monkeypatch):
        counter = iter([200.0, 100.0])
        monkeypatch.setattr(syxdb.time, "time", lambda: next(counter))
        _insert(library, _record("Same", 0))  # imported_at 200
        second = _insert(library, _record("Same", 0))  # imported_at 100

        groups = library.duplicate_groups()

        assert groups[0].best.id == second

    def test_lowest_id_breaks_a_full_tie(self, library, monkeypatch):
        monkeypatch.setattr(syxdb.time, "time", lambda: 100.0)
        first = _insert(library, _record("Same", 0))
        _insert(library, _record("Same", 0))

        groups = library.duplicate_groups()

        assert groups[0].best.id == first
