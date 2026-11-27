# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""A persistent library of imported sound records.

The browser reads sounds from files and from the unit and then forgets them;
this store keeps them. Each row is one 204-byte Ensoniq sound record plus the
provenance that says where it came from, and the same annotations the family
favourites store carries -- a favourite flag, a rating, tags and a note.

The schema is versioned from the first release and keyed by ``kind``. Only
``sound`` rows exist today; presets (MULTI) are a different record and can be
added later as a new ``kind`` value without a schema migration, leaving the
name and digest columns empty where a kind has no name.

Names are never rewritten. Two imported sounds may honestly share a name, so
:meth:`SyxLibrary.display_names` adds a ``#n`` suffix at render time only, and
the real name is what reaches the unit.

The sound fingerprint clears the name bytes from the record, so a rename does
not change it. :func:`full_digest` is the content identity and still sees
them. The mask is built once, below, from :mod:`sq.messages`' own constants.

The file lives beside ``favorites.db`` in the per-platform data directory and
is safe to use from the app's main thread and its import worker: one
connection, one lock, and every result fetched inside it.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import sqlite3
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from sq import favorites as fav_mod
from sq import messages as m

__all__ = [
    "APP_NAME",
    "DB_NAME",
    "SCHEMA_VERSION",
    "SOUND",
    "SyxLibrary",
    "SyxMatch",
    "SyxRecord",
    "DuplicateGroup",
    "default_path",
    "full_digest",
    "masked_sound",
    "sound_digest",
]

APP_NAME = "ensqsqed"

DB_NAME = "sysex-library.db"

SCHEMA_VERSION = 1

SOUND = "sound"

SOUND_BYTES = m.SOUND_BYTES

_COLUMS = (
    "id, kind, record, name, name_key, sound_digest, full_digest, "
    "source_kind, source_path, source_slot, source_label, imported_at, "
    "favourite, rating, tags, note, active, tier"
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id           INTEGER PRIMARY KEY,
    kind         TEXT    NOT NULL DEFAULT 'sound',
    record       BLOB    NOT NULL,
    name         TEXT    NOT NULL DEFAULT '',
    name_key     TEXT    NOT NULL DEFAULT '',   -- lower(name)
    sound_digest TEXT    NOT NULL DEFAULT '',
    full_digest  TEXT    NOT NULL DEFAULT '',
    source_kind  TEXT    NOT NULL DEFAULT '',   -- syx | mid | bin | sqs | lib | device
    source_path  TEXT    NOT NULL DEFAULT '',
    source_slot  INTEGER,                       -- slot in the source
    source_label TEXT    NOT NULL DEFAULT '',   -- group label / 'device'
    imported_at  REAL    NOT NULL DEFAULT 0,
    favourite    INTEGER NOT NULL DEFAULT 0,
    rating       INTEGER NOT NULL DEFAULT 0,    -- 0..5
    tags         TEXT    NOT NULL DEFAULT '',
    note         TEXT    NOT NULL DEFAULT '',
    active       INTEGER NOT NULL DEFAULT 1,
    tier         TEXT    NOT NULL DEFAULT ''    -- reserved; v1 always ''
);
CREATE INDEX IF NOT EXISTS records_kind_sound ON records (kind, sound_digest);
CREATE INDEX IF NOT EXISTS records_name_key   ON records (kind, name_key);
CREATE INDEX IF NOT EXISTS records_rating     ON records (rating DESC);
CREATE INDEX IF NOT EXISTS records_active     ON records (active);
"""

_ORDERS = {
    "id": "id",
    "name": "name_key, id",
    "rating": "rating DESC, name_key, id",
    "added": "imported_at DESC, id DESC",
}


# --- fingerprints -----------------------------------------------------------
#
# The sound name is sixteen 7-bit characters packed into fourteen bytes
# starting at NAME_OFFSET (sq.messages.sound_name / encode_name; the .lib
# importer rebuilds a record around that same offset). Clearing those
# fourteen bytes makes the fingerprint ignore a rename. Everything below
# is derived from sq.messages, so the protocol constants stay the single
# source of truth; nothing repeats an offset or a size as a literal.

#: First byte of the name field. Derived from sq.messages.NAME_OFFSET
#: (specification section 4.2 / Note 3).
NAME_MASK_START = m.NAME_OFFSET

#: Number of bytes the name occupies. Derived from sq.messages.NAME_BYTES;
#: sixteen characters at seven bits each is 112 bits, exactly these bytes
#: (sq.messages.NAME_CHARS * 7 == sq.messages.NAME_BYTES * 8).
NAME_MASK_BYTES = m.NAME_BYTES

#: Bit-level view of the masked bytes (NAME_MASK_BYTES * 8 bits), for the
#: exhaustive-walk tests. The region starts at the first bit of the first
#: name byte and covers the whole field.
NAME_BITS: tuple[int, ...] = tuple(
    range(NAME_MASK_START * 8, (NAME_MASK_START + NAME_MASK_BYTES) * 8)
)

#: Alias for callers that name the masked region in bits. In v1 this is the
#: same region as NAME_BITS: the sound name has no sub-byte fields, so the
#: whole name bytes are cleared. (A preset name, in sq.presets, is sixteen
#: separate bytes with a bit-7 decoration instead -- a different layout.)
MASKED_BITS: tuple[int, ...] = NAME_BITS


def masked_sound(record: bytes | Sequence[int]) -> bytes:
    """The record with exactly the name bytes cleared to zero.

    The record must be exactly SOUND_BYTES long, like the import path
    requires: a short (or over-long) record is refused before any byte is
    touched, and nothing is truncated.
    """
    data = bytearray(_sound_bytes(record))
    for index in range(NAME_MASK_START, NAME_MASK_START + NAME_MASK_BYTES):
        data[index] = 0
    return bytes(data)


def sound_digest(record: bytes | Sequence[int]) -> str:
    """SHA-256 hex over the record with the name bytes masked to zero.

    Truncates nothing and refuses short (or over-long) records.
    """
    return hashlib.sha256(masked_sound(record)).hexdigest()


def full_digest(record: bytes | Sequence[int]) -> str:
    """SHA-256 hex over the raw record.

    Truncates nothing and refuses short (or over-long) records.
    """
    return hashlib.sha256(_sound_bytes(record)).hexdigest()


# --- dataclasses -----------------------------------------------------------


@dataclass(frozen=True)
class SyxRecord:
    """One stored record and everything known about it."""

    id: int
    kind: str
    record: bytes
    name: str
    name_key: str
    sound_digest: str
    full_digest: str
    source_kind: str
    source_path: str
    source_slot: int | None
    source_label: str
    imported_at: float
    favourite: bool
    rating: int
    tags: str
    note: str
    active: bool
    tier: str = ""


@dataclass(frozen=True)
class SyxMatch:
    """One stored row that duplicates a record, and how closely."""

    row: SyxRecord
    tier: str = "full"
    names_differ: bool = False


@dataclass(frozen=True)
class DuplicateGroup:
    """Rows sharing one sound digest, and which of them should survive."""

    digest: str
    best: SyxRecord
    others: tuple[tuple[SyxRecord, str], ...] = ()


# --- locked connection ------------------------------------------------------


class _Result:
    """Rows of one statement, already fetched."""

    __slots__ = ("rowcount", "rows")

    def __init__(self, rows: list[Any], rowcount: int) -> None:
        self.rows = rows
        self.rowcount = rowcount

    def fetchone(self) -> Any | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[Any]:
        return list(self.rows)

    def __iter__(self) -> Iterator[Any]:
        return iter(self.rows)


class _LockedConnection:
    """A SQLite connection usable from more than one thread."""

    def __init__(self, path: str) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> _Result:
        with self._lock:
            cursor = self._db.execute(sql, parameters)
            rows = cursor.fetchall()
            return _Result(rows, cursor.rowcount)

    def executescript(self, sql: str) -> None:
        with self._lock:
            self._db.executescript(sql)

    def commit(self) -> None:
        with self._lock:
            self._db.commit()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            try:
                yield
            except BaseException:
                self._db.rollback()
                raise
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()


# --- store ------------------------------------------------------------------


def default_path() -> str:
    """Where the library lives unless ``--db`` says otherwise."""
    return os.path.join(fav_mod.data_dir(), DB_NAME)


class SyxLibrary:
    """A SQLite library of sound records, in its own file."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path or default_path()
        if self.path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self._db = _LockedConnection(self.path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._migrate()

    def _migrate(self) -> None:
        row = self._db.execute("PRAGMA user_version").fetchone()
        current = int(row[0]) if row is not None else 0
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"{self.path} was written by a newer sysex library "
                f"(schema {current}, this build understands "
                f"{SCHEMA_VERSION}). Refusing to touch it rather than risk "
                f"dropping data."
            )
        if current < 1:
            self._db.executescript(_SCHEMA)
        self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._db.commit()

    def close(self) -> None:
        try:
            self._db.commit()
        finally:
            self._db.close()

    def __enter__(self) -> SyxLibrary:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        with self._db.transaction():
            yield

    # --- writing ----------------------------------------------------------

    def insert_sound(
        self,
        record: bytes | Sequence[int],
        *,
        source_kind: str,
        source_path: str,
        source_slot: int | None,
        source_label: str,
        name: str | None = None,
        favourite: bool = False,
        rating: int = 0,
        tags: str = "",
        note: str = "",
    ) -> int:
        if not 0 <= rating <= 5:
            raise ValueError(f"rating {rating} for a new record is outside 0-5")
        data = _sound_bytes(record)
        # An instrument name keeps its leading centring spaces -- the rest
        # of the program strips only the trailing padding -- while a
        # human-supplied name is stripped on both ends.
        label = m.sound_name(data).rstrip() if name is None else name.strip()
        with self._db.transaction():
            self._db.execute(
                "INSERT INTO records "
                "(kind, record, name, name_key, sound_digest, full_digest, "
                " source_kind, source_path, source_slot, source_label, "
                " imported_at, favourite, rating, tags, note, tier) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    SOUND,
                    data,
                    label,
                    label.lower(),
                    sound_digest(data),
                    full_digest(data),
                    source_kind,
                    source_path,
                    source_slot,
                    source_label,
                    time.time(),
                    1 if favourite else 0,
                    rating,
                    tags,
                    note,
                    "",
                ),
            )
            row = self._db.execute("SELECT last_insert_rowid() AS id").fetchone()
        if row is None:  # pragma: no cover
            raise RuntimeError("sysex library lost the row it just wrote")
        return int(row["id"])

    # --- reading ----------------------------------------------------------

    def get(self, record_id: int) -> SyxRecord | None:
        row = self._db.execute(
            f"SELECT {_COLUMS} FROM records WHERE id = ?",  # noqa: S608
            (record_id,),
        ).fetchone()
        return None if row is None else _record(row)

    def find_matches(self, record: bytes | Sequence[int]) -> list[SyxMatch]:
        data = _sound_bytes(record)
        name = m.sound_name(data).rstrip()
        digest = sound_digest(data)
        rows = self._db.execute(
            f"SELECT {_COLUMS} FROM records "  # noqa: S608
            "WHERE kind = ? AND sound_digest = ? AND active = 1 ORDER BY id",
            (SOUND, digest),
        ).fetchall()
        matches: list[SyxMatch] = []
        for row in rows:
            stored = _record(row)
            matches.append(
                SyxMatch(
                    row=stored,
                    tier="full",
                    names_differ=name != stored.name,
                )
            )
        return matches

    def list_records(
        self,
        *,
        kind: str = SOUND,
        search: str | None = None,
        favourites_only: bool = False,
        rating_equal: int | None = None,
        rating_at_least: int | None = None,
        order: str = "id",
        inactive: bool = False,
    ) -> list[SyxRecord]:
        if order not in _ORDERS:
            raise ValueError(
                f"{order!r} is not an order; use one of {', '.join(sorted(_ORDERS))}"
            )
        pattern = None
        if search is not None:
            try:
                pattern = re.compile(search)
            except re.error as exc:
                raise ValueError(
                    f"{search!r} is not a valid regular expression: {exc}"
                ) from exc

        where = ["kind = ?"]
        parameters: list[Any] = [kind]
        if not inactive:
            where.append("active = 1")
        if favourites_only:
            where.append("favourite = 1")
        if rating_equal is not None:
            where.append("rating = ?")
            parameters.append(rating_equal)
        if rating_at_least is not None:
            where.append("rating >= ?")
            parameters.append(rating_at_least)
        where_sql = " AND ".join(where)
        order_sql = _ORDERS[order]
        sql = (
            f"SELECT {_COLUMS} FROM records WHERE {where_sql} "  # noqa: S608
            f"ORDER BY {order_sql}"
        )
        rows = [
            _record(row) for row in self._db.execute(sql, tuple(parameters)).fetchall()
        ]
        if pattern is not None:
            rows = [row for row in rows if pattern.search(row.name)]
        return rows

    def search(self, needle: Any = None, **kwargs: Any) -> list[SyxRecord]:
        if needle is not None and "search" not in kwargs:
            kwargs["search"] = needle
        return self.list_records(**kwargs)

    def count(self, *, kind: str = SOUND, inactive: bool = False) -> int:
        where = "kind = ?"
        if not inactive:
            where += " AND active = 1"
        row = self._db.execute(
            f"SELECT COUNT(*) AS total FROM records WHERE {where}",  # noqa: S608
            (kind,),
        ).fetchone()
        return 0 if row is None else int(row["total"])

    def duplicate_groups(
        self, *, inactive: bool = False, kind: str = SOUND
    ) -> list[DuplicateGroup]:
        where = "kind = ?"
        if not inactive:
            where += " AND active = 1"
        sql = f"SELECT {_COLUMS} FROM records WHERE {where} ORDER BY id"  # noqa: S608
        rows = [_record(row) for row in self._db.execute(sql, (kind,)).fetchall()]
        members: dict[str, list[SyxRecord]] = {}
        for row in rows:
            members.setdefault(row.sound_digest, []).append(row)
        groups: list[DuplicateGroup] = []
        for digest, group in members.items():
            if len(group) < 2:
                continue
            best = min(group, key=_survivor_key)
            others = tuple(
                (row, _tier(best.record, row.record))
                for row in group
                if row.id != best.id
            )
            groups.append(DuplicateGroup(digest=digest, best=best, others=others))
        return groups

    # --- annotations ------------------------------------------------------

    def set_favourite(self, record_id: int, favourite: bool) -> None:
        self._require(record_id)
        self._db.execute(
            "UPDATE records SET favourite = ? WHERE id = ?",
            (1 if favourite else 0, record_id),
        )
        self._db.commit()

    def toggle_favourite(self, record_id: int) -> bool:
        with self._db.transaction():
            row = self._require(record_id)
            favourite = not bool(row["favourite"])
            self._db.execute(
                "UPDATE records SET favourite = ? WHERE id = ?",
                (1 if favourite else 0, record_id),
            )
        return favourite

    def set_rating(self, record_id: int, stars: int) -> None:
        if not 0 <= stars <= 5:
            raise ValueError(f"rating {stars} for record {record_id} is outside 0-5")
        self._require(record_id)
        self._db.execute(
            "UPDATE records SET rating = ? WHERE id = ?", (stars, record_id)
        )
        self._db.commit()

    def set_tags(self, record_id: int, tags: str) -> None:
        self._require(record_id)
        self._db.execute("UPDATE records SET tags = ? WHERE id = ?", (tags, record_id))
        self._db.commit()

    def set_note(self, record_id: int, note: str) -> None:
        self._require(record_id)
        self._db.execute("UPDATE records SET note = ? WHERE id = ?", (note, record_id))
        self._db.commit()

    def set_active(self, record_id: int, active: bool) -> None:
        self._require(record_id)
        self._db.execute(
            "UPDATE records SET active = ? WHERE id = ?",
            (1 if active else 0, record_id),
        )
        self._db.commit()

    def discard(self, record_id: int, *, merge_into: int | None = None) -> None:
        if merge_into is not None and merge_into == record_id:
            raise ValueError(f"cannot merge record {record_id} into itself")
        with self._db.transaction():
            if merge_into is None:
                self._require(record_id)
                self._db.execute("DELETE FROM records WHERE id = ?", (record_id,))
                return
            doomed = self._row_or_refuse(record_id)
            survivor = self._row_or_refuse(merge_into)
            self._db.execute(
                "UPDATE records SET rating = ?, favourite = ?, tags = ?, "
                "note = ?, imported_at = ? WHERE id = ?",
                (
                    max(survivor.rating, doomed.rating),
                    1 if survivor.favourite or doomed.favourite else 0,
                    survivor.tags or doomed.tags,
                    survivor.note or doomed.note,
                    min(survivor.imported_at, doomed.imported_at),
                    survivor.id,
                ),
            )
            self._db.execute("DELETE FROM records WHERE id = ?", (record_id,))

    def _row_or_refuse(self, record_id: int) -> SyxRecord:
        stored = self.get(record_id)
        if stored is None:
            raise ValueError(f"no library record with id {record_id}")
        return stored

    def _require(self, record_id: int) -> Any:
        row = self._db.execute(
            "SELECT id, favourite FROM records WHERE id = ?", (record_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"no library record with id {record_id}")
        return row

    # --- rendering --------------------------------------------------------

    def display_names(self, rows: Sequence[SyxRecord]) -> dict[int, str]:
        groups: dict[str, list[SyxRecord]] = {}
        for row in rows:
            groups.setdefault(row.name_key, []).append(row)
        names: dict[int, str] = {}
        for group in groups.values():
            ordered = sorted(group, key=lambda row: row.id)
            for rank, row in enumerate(ordered, start=1):
                if len(ordered) == 1:
                    names[row.id] = row.name
                else:
                    names[row.id] = f"{row.name} #{rank}"
        return names


def _sound_bytes(record: bytes | Sequence[int]) -> bytes:
    data = bytes(record)
    if len(data) != SOUND_BYTES:
        raise ValueError(f"a sound record is {SOUND_BYTES} bytes, not {len(data)}")
    return data


def _record(row: sqlite3.Row) -> SyxRecord:
    return SyxRecord(
        id=int(row["id"]),
        kind=str(row["kind"]),
        record=bytes(row["record"]),
        name=str(row["name"]),
        name_key=str(row["name_key"]),
        sound_digest=str(row["sound_digest"]),
        full_digest=str(row["full_digest"]),
        source_kind=str(row["source_kind"]),
        source_path=str(row["source_path"]),
        source_slot=None if row["source_slot"] is None else int(row["source_slot"]),
        source_label=str(row["source_label"]),
        imported_at=float(row["imported_at"]),
        favourite=bool(row["favourite"]),
        rating=int(row["rating"]),
        tags=str(row["tags"]),
        note=str(row["note"]),
        active=bool(row["active"]),
        tier=str(row["tier"]),
    )


def _tier(record_a: bytes, record_b: bytes) -> str:
    """The tier of ``record_b`` against ``record_a``.

    v1 has exactly one tier: ``duplicate_groups`` only pairs rows whose
    ``sound_digest`` already agrees, so any pair handed here is the
    same sound by construction. Checking that assumption here keeps the
    constant honest instead of trusting every caller; a later kind of
    masked comparison (the plan's decision 4) adds its own tier.
    """
    if sound_digest(record_a) != sound_digest(record_b):
        raise ValueError("_tier was handed two different sounds")
    return "full"


def _survivor_key(row: SyxRecord) -> tuple[int, bool, float, int]:
    return (-row.rating, not row.favourite, row.imported_at, row.id)
