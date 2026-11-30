# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""The sysex library store: sounds, provenance and annotations.

The tests here pin the first layer of the library: the planned schema, the
schema-version fence, one round trip through insert and get, the listing
filters and orders, the annotation setters, soft hide versus hard delete,
and the render-time ``#n`` suffix that keeps two honest duplicates apart.

Every database path is injected from ``tmp_path``, so no test touches the
user's real data directory. Names are invented on purpose; none is Ensoniq's.
"""

from __future__ import annotations

import sqlite3
import threading

import pytest

from sq import messages as m
from sq import syxdb
from sq.messages import SOUND_BYTES
from sq.syxdb import SyxLibrary

PLANNED_COLUMNS = [
    "id",
    "kind",
    "record",
    "name",
    "name_key",
    "sound_digest",
    "extra_digest",
    "full_digest",
    "source_kind",
    "source_path",
    "source_slot",
    "source_label",
    "imported_at",
    "favourite",
    "rating",
    "tags",
    "note",
    "active",
]

PLANNED_INDEXES = {
    "records_kind_sound",
    "records_kind_extra",
    "records_name_key",
    "records_rating",
    "records_active",
}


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


@pytest.fixture
def filled(library):
    """Four sounds: one duplicate pair, two distinctive names."""
    ids = {
        "night": _insert(library, _record("Night Pad", 1), slot=0),
        "night_again": _insert(library, _record("Night Pad", 2), slot=1),
        "funk": _insert(library, _record("Funk Bass", 3), slot=2),
        "glass": _insert(library, _record("Glass Bell", 4), slot=3),
    }
    library.set_favourite(ids["night"], True)
    library.set_rating(ids["night"], 5)
    library.set_rating(ids["night_again"], 3)
    library.set_rating(ids["glass"], 3)
    return ids


class TestSchema:
    def test_the_default_path_is_beside_the_favourites_database(self):
        path = syxdb.default_path()

        assert path.endswith("sysex-library.db")
        assert path != "sysex-library.db"

    def test_the_planned_table_and_indexes_exist(self, tmp_path):
        path = str(tmp_path / "library.db")
        with SyxLibrary(path):
            pass

        connection = sqlite3.connect(path)
        try:
            columns = [
                row[1] for row in connection.execute("PRAGMA table_info(records)")
            ]
            indexes = {
                row[1] for row in connection.execute("PRAGMA index_list(records)")
            }
        finally:
            connection.close()

        assert columns == PLANNED_COLUMNS
        assert indexes == PLANNED_INDEXES

    def test_a_fresh_database_carries_the_current_version(self, library):
        connection = sqlite3.connect(library.path)
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
        finally:
            connection.close()

        assert version == syxdb.SCHEMA_VERSION

    def test_the_database_uses_write_ahead_logging(self, library):
        connection = sqlite3.connect(library.path)
        try:
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            connection.close()

        assert mode.lower() == "wal"

    def test_a_newer_schema_is_refused_by_name(self, tmp_path):
        path = str(tmp_path / "library.db")
        connection = sqlite3.connect(path)
        connection.execute(f"PRAGMA user_version = {syxdb.SCHEMA_VERSION + 1}")
        connection.commit()
        connection.close()

        with pytest.raises(RuntimeError) as refusal:
            SyxLibrary(path)

        message = str(refusal.value)
        assert "newer sysex library" in message
        assert path in message
        assert f"schema {syxdb.SCHEMA_VERSION + 1}" in message
        assert f"understands {syxdb.SCHEMA_VERSION}" in message


class TestInsertAndGet:
    def test_a_sound_round_trips_with_its_provenance(self, library):
        record = _record("Night Pad", 7)
        row_id = _insert(library, record, slot=42, label="bank 1")

        stored = library.get(row_id)

        assert stored is not None
        assert stored.id == row_id
        assert stored.kind == "sound"
        assert stored.record == record
        assert stored.name == "Night Pad"
        assert stored.name_key == "night pad"
        assert stored.sound_digest
        assert stored.full_digest
        assert stored.source_kind == "syx"
        assert stored.source_path == "fixtures/night.syx"
        assert stored.source_slot == 42
        assert stored.source_label == "bank 1"
        assert stored.imported_at > 0
        assert stored.favourite is False
        assert stored.rating == 0
        assert stored.tags == ""
        assert stored.note == ""
        assert stored.active is True

    def test_a_missing_id_reads_as_none(self, library):
        assert library.get(9999) is None

    @pytest.mark.parametrize("length", [SOUND_BYTES - 1, SOUND_BYTES + 1])
    def test_a_record_that_is_not_204_bytes_is_refused(self, library, length):
        record = bytes(index & 0xFF for index in range(length))

        with pytest.raises(ValueError, match="204 bytes"):
            _insert(library, record)

        assert library.count() == 0

    def test_the_name_is_derived_from_the_record(self, library):
        row_id = _insert(library, _record("Chime Wash"))

        stored = library.get(row_id)

        assert stored is not None
        assert stored.name == "Chime Wash"
        assert stored.name_key == "chime wash"

    def test_a_supplied_name_wins_and_is_stored_stripped(self, library):
        row_id = _insert(library, _record("Chime Wash"), name="  Renamed  ")

        stored = library.get(row_id)

        assert stored is not None
        assert stored.name == "Renamed"
        assert stored.name_key == "renamed"

    def test_a_derived_name_keeps_its_leading_centring(self, library):
        # The instrument centres its names; the rest of the program only
        # strips the trailing padding, and the library matches that.
        row_id = _insert(library, _record("  Chime Wash"))

        stored = library.get(row_id)

        assert stored is not None
        assert stored.name == "  Chime Wash"
        assert stored.name_key == "  chime wash"

    def test_annotations_can_be_stored_with_a_new_row(self, library):
        row_id = library.insert_record(
            _record("Chime Wash"),
            source_kind="device",
            source_path="",
            source_slot=4,
            source_label="device",
            favourite=True,
            rating=4,
            tags="pad, warm",
            note="from the slot",
        )

        stored = library.get(row_id)

        assert stored is not None
        assert stored.favourite is True
        assert stored.rating == 4
        assert stored.tags == "pad, warm"
        assert stored.note == "from the slot"

    def test_a_new_row_is_unannotated_by_default(self, library):
        stored = library.get(_insert(library, _record("Chime Wash")))

        assert stored is not None
        assert stored.favourite is False
        assert stored.rating == 0
        assert stored.tags == ""
        assert stored.note == ""

    @pytest.mark.parametrize("stars", [-1, 6])
    def test_an_initial_rating_outside_zero_to_five_is_refused(self, library, stars):
        with pytest.raises(ValueError, match="outside 0-5"):
            library.insert_record(
                _record("Chime Wash"),
                source_kind="syx",
                source_path="fixtures/night.syx",
                source_slot=0,
                source_label="bank 1",
                rating=stars,
            )
        assert library.count() == 0

    def test_rows_persist_across_close_and_reopen(self, tmp_path):
        path = str(tmp_path / "library.db")
        record = _record("Glass Bell", 9)
        with SyxLibrary(path) as store:
            row_id = _insert(store, record)

        with SyxLibrary(path) as store:
            stored = store.get(row_id)

        assert stored is not None
        assert stored.record == record
        assert stored.name == "Glass Bell"

    def test_an_in_memory_database_needs_no_directory(self):
        with SyxLibrary(":memory:") as store:
            row_id = _insert(store, _record())

            assert store.get(row_id) is not None
            assert store.count() == 1


class TestListing:
    def test_the_id_order_is_insertion_order(self, library, filled):
        assert [row.id for row in library.list_records()] == [
            filled["night"],
            filled["night_again"],
            filled["funk"],
            filled["glass"],
        ]

    def test_the_name_order_is_case_insensitive_with_id_as_tiebreak(
        self, library, filled
    ):
        rows = library.list_records(order="name")

        assert [row.name for row in rows] == [
            "Funk Bass",
            "Glass Bell",
            "Night Pad",
            "Night Pad",
        ]
        assert [row.id for row in rows] == [
            filled["funk"],
            filled["glass"],
            filled["night"],
            filled["night_again"],
        ]

    def test_the_rating_order_is_highest_first(self, library, filled):
        rows = library.list_records(order="rating")

        assert [row.id for row in rows] == [
            filled["night"],
            filled["glass"],
            filled["night_again"],
            filled["funk"],
        ]

    def test_the_added_order_is_newest_first(self, library, filled):
        rows = library.list_records(order="added")

        assert [row.id for row in rows] == [
            filled["glass"],
            filled["funk"],
            filled["night_again"],
            filled["night"],
        ]

    def test_an_unknown_order_is_refused(self, library):
        with pytest.raises(ValueError, match="is not an order"):
            library.list_records(order="slot")

    def test_the_search_is_a_regular_expression_on_the_real_name(self, library, filled):
        rows = library.list_records(search="^Night")

        assert [row.id for row in rows] == [filled["night"], filled["night_again"]]
        assert [row.name for row in rows] == ["Night Pad", "Night Pad"]

    def test_an_invalid_search_is_refused(self, library):
        with pytest.raises(ValueError, match="not a valid regular expression"):
            library.list_records(search="(")

    def test_the_filters_combine(self, library, filled):
        favourites = library.list_records(favourites=True)
        at_least = library.list_records(rating_at_least=3)
        exactly = library.list_records(rating_equal=3)
        both = library.list_records(favourites=True, rating_at_least=4)
        narrowed = library.list_records(search="Pad", rating_equal=3)

        assert [row.id for row in favourites] == [filled["night"]]
        assert {row.id for row in at_least} == set(filled.values()) - {filled["funk"]}
        assert {row.id for row in exactly} == {
            filled["night_again"],
            filled["glass"],
        }
        assert [row.id for row in both] == [filled["night"]]
        assert [row.id for row in narrowed] == [filled["night_again"]]

    def test_a_different_kind_reads_as_empty(self, library, filled):
        assert library.list_records(kind="effects") == []
        assert library.count(kind="effects") == 0

    def test_soft_hidden_rows_are_excluded_unless_asked_for(self, library, filled):
        library.set_active(filled["funk"], False)

        assert filled["funk"] not in {row.id for row in library.list_records()}
        hidden = library.list_records(inactive=True)
        assert filled["funk"] in {row.id for row in hidden}
        assert library.count() == 3
        assert library.count(inactive=True) == 4


class TestAnnotations:
    def test_favourite_and_toggle(self, library, filled):
        row_id = filled["funk"]

        library.set_favourite(row_id, True)
        assert library.get(row_id).favourite is True
        assert library.toggle_favourite(row_id) is False
        assert library.get(row_id).favourite is False
        assert library.toggle_favourite(row_id) is True
        assert library.get(row_id).favourite is True

    def test_a_rating_is_set_even_when_the_row_is_not_favourite(self, library):
        row_id = _insert(library, _record("Funk Bass"))

        library.set_rating(row_id, 4)

        stored = library.get(row_id)
        assert stored is not None
        assert stored.rating == 4
        assert stored.favourite is False

    @pytest.mark.parametrize("stars", [-1, 6, 99])
    def test_a_rating_outside_zero_to_five_is_refused(self, library, stars):
        row_id = _insert(library, _record())

        with pytest.raises(ValueError, match="outside 0-5"):
            library.set_rating(row_id, stars)

    def test_tags_and_note_are_replaced(self, library):
        row_id = _insert(library, _record())

        library.set_tags(row_id, "pad, warm")
        library.set_note(row_id, "keep for the slow set")

        stored = library.get(row_id)
        assert stored is not None
        assert stored.tags == "pad, warm"
        assert stored.note == "keep for the slow set"

    @pytest.mark.parametrize(
        ("method", "argument"),
        [
            ("set_favourite", True),
            ("toggle_favourite", None),
            ("set_rating", 3),
            ("set_tags", "x"),
            ("set_note", "x"),
            ("set_active", False),
        ],
    )
    def test_annotating_a_missing_row_names_the_id(self, library, method, argument):
        with pytest.raises(KeyError, match="id 4242"):
            if argument is None:
                getattr(library, method)(4242)
            else:
                getattr(library, method)(4242, argument)

    def test_discard_deletes_the_row_outright(self, library):
        row_id = _insert(library, _record())

        library.discard(row_id)

        assert library.get(row_id) is None
        assert library.count() == 0
        with pytest.raises(KeyError, match=f"id {row_id}"):
            library.discard(row_id)

    def test_soft_hide_keeps_the_row_readable(self, library):
        row_id = _insert(library, _record())

        library.set_active(row_id, False)

        stored = library.get(row_id)
        assert stored is not None
        assert stored.active is False
        assert library.count() == 0
        assert library.count(inactive=True) == 1

    def test_the_transaction_context_manager_commits(self, library):
        row_id = _insert(library, _record())

        with library.transaction():
            library.set_favourite(row_id, True)
            library.set_rating(row_id, 2)

        stored = library.get(row_id)
        assert stored is not None
        assert stored.favourite is True
        assert stored.rating == 2

    def test_discard_merge_combines_annotations(self, library):
        doomed = _insert(library, _record("Doomed"))
        survivor = _insert(library, _record("Survivor"))
        library.set_rating(doomed, 4)
        library.set_rating(survivor, 2)
        library.set_favourite(doomed, True)
        library.set_tags(doomed, "doomed-tag")
        library.set_tags(survivor, "survivor-tag")
        library.set_note(doomed, "doomed note")
        library.set_note(survivor, "")

        library.discard(doomed, merge_into=survivor)

        assert library.get(doomed) is None
        stored = library.get(survivor)
        assert stored is not None
        assert stored.rating == 4
        assert stored.favourite is True
        assert stored.tags == "survivor-tag"
        assert stored.note == "doomed note"

    def test_discard_merge_same_id_refused(self, library):
        row_id = _insert(library, _record())
        with pytest.raises(ValueError, match="cannot merge"):
            library.discard(row_id, merge_into=row_id)

    def test_discard_merge_missing_id_refused(self, library):
        row_id = _insert(library, _record())
        with pytest.raises(ValueError, match="no library record"):
            library.discard(row_id, merge_into=9999)


class TestDisplayNames:
    def test_only_a_repeated_name_gets_a_ranked_suffix(self, library, filled):
        names = library.display_names(library.list_records())

        assert names[filled["night"]] == "Night Pad #1"
        assert names[filled["night_again"]] == "Night Pad #2"
        assert names[filled["funk"]] == "Funk Bass"
        assert names[filled["glass"]] == "Glass Bell"

    def test_the_suffix_is_not_persisted(self, library, filled):
        library.display_names(library.list_records())

        stored = library.get(filled["night_again"])
        assert stored is not None
        assert stored.name == "Night Pad"

    def test_a_lone_row_of_a_repeated_name_shows_plainly(self, library, filled):
        stored = library.get(filled["night_again"])

        assert library.display_names([stored]) == {filled["night_again"]: "Night Pad"}

    def test_hidden_rows_do_not_force_a_suffix(self, library, filled):
        library.set_active(filled["night"], False)
        visible = library.list_records()

        names = library.display_names(visible)

        assert names[filled["night_again"]] == "Night Pad"


class TestThreads:
    def test_a_writer_thread_and_the_main_thread_share_the_store(self, tmp_path):
        store = SyxLibrary(str(tmp_path / "library.db"))
        failures: list[Exception] = []

        def write() -> None:
            try:
                for index in range(40):
                    _insert(store, _record(f"Pad {index:02d}", index), slot=index)
            except Exception as exc:  # pragma: no cover
                failures.append(exc)

        writer = threading.Thread(target=write)
        writer.start()
        try:
            reads = 0
            while writer.is_alive():
                store.list_records()
                store.count()
                reads += 1
        finally:
            writer.join()
            store.close()

        assert failures == []
        assert reads > 0
        with SyxLibrary(str(tmp_path / "library.db")) as reopened:
            assert reopened.count() == 40


class TestFindMatches:
    def test_find_matches_returns_full_tier(self, library):
        record = _record("Night Pad")
        row_id = _insert(library, record)
        matches = library.find_matches(record, kind="sound")
        assert len(matches) == 1
        assert matches[0].row.id == row_id
        assert matches[0].tier == "full"
        assert matches[0].names_differ is False

    def test_find_matches_names_differ(self, library):
        _insert(library, _record("Night Pad"))
        matches = library.find_matches(_record("Other Name"), kind="sound")
        # Both records share the same sound digest because the name is masked.
        assert len(matches) == 1
        assert matches[0].names_differ is True

    def test_find_matches_compares_centred_names_as_stored(self, library):
        # A centred name compares against the stored centring as-is: an
        # incoming record with the unit's leading spaces is not "different".
        record = _record("  Night Pad")
        row_id = _insert(library, record)
        matches = library.find_matches(record, kind="sound")
        assert len(matches) == 1
        assert matches[0].row.id == row_id
        assert matches[0].names_differ is False


class TestDuplicateGroups:
    def test_duplicate_groups_groups_by_sound_digest(self, library):
        _insert(library, _record("Night Pad"))
        _insert(library, _record("Night Pad"))
        groups = library.duplicate_groups()
        assert len(groups) == 1
        assert len(groups[0].others) == 1
