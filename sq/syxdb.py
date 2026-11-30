# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""The ensqsqed store: the shared library, bound to this instrument's codec.

The store itself is :mod:`vinsynlib.syxdb`'s -- the schema, the migration
fence, the duplicate policy engine and the digest arithmetic live there, one
copy for the family instead of three drifting ones. What ensqsqed keeps is
the instrument's half, :class:`sq.codec.EnsCodec`, and the facts the shared
class cannot know: the application name, the paths beside this application's
favourites database, the single ``sound`` kind, and the names the call sites
and tests still use. This module is the binding between the two -- the
application name and its paths, the pinned bit ranges the fingerprint tests
walk, the ``None``-on-miss reading of :meth:`SyxLibrary.get`, and the
legacy ``insert_sound`` / ``find_matches`` entry points. A legacy v1 file
migrates in place on first open, through the library's own open path --
nothing here migrates anything, and no legacy SQL remains.

The digests are the library's, asked with this project's codec and the
``sound`` kind: :func:`sound_digest` clears only the name region, so a
rename does not change it, while :func:`full_digest` sees every byte. The
mask is this project's -- the name field only -- and lives in
:mod:`sq.codec`, not here.
"""

from __future__ import annotations

import contextlib
import time as _time_mod

from sq import messages as m
from sq.codec import EnsCodec
from vinsynlib import syxdb as _syxdb

__all__ = [
    "APP_NAME",
    "DB_NAME",
    "MASKED_BITS",
    "NAME_BITS",
    "NAME_MASK_BYTES",
    "NAME_MASK_START",
    "SCHEMA_VERSION",
    "SOUND",
    "SOUND_BYTES",
    "SyxLibrary",
    "SyxMatch",
    "SyxRecord",
    "DuplicateGroup",
    "_ORDERS",
    "default_path",
    "full_digest",
    "masked_sound",
    "sound_digest",
]

APP_NAME = "ensqsqed"

DB_NAME = _syxdb.DB_NAME

SCHEMA_VERSION = _syxdb.SCHEMA_VERSION

SOUND = "sound"

SOUND_BYTES = m.SOUND_BYTES

_CODEC = EnsCodec()

Bound = _syxdb.bind(APP_NAME, _CODEC)


def default_path() -> str:
    """Where the library lives unless ``--db`` says otherwise."""
    return Bound.default_path()


# Pinned bit ranges, derived from sq.messages exactly as the legacy store
# derived them; the fingerprint tests walk these and the digest paths mask
# through EnsCodec, so one derivation answers both.
NAME_MASK_START = m.NAME_OFFSET

NAME_MASK_BYTES = m.NAME_BYTES

NAME_BITS: tuple[int, ...] = tuple(
    range(NAME_MASK_START * 8, (NAME_MASK_START + NAME_MASK_BYTES) * 8)
)

MASKED_BITS: tuple[int, ...] = NAME_BITS

# The shared module's order table, re-exported for any private caller.
_ORDERS = _syxdb._ORDERS

# ``time`` is the shared module's own time module, so monkeypatching
# ``sq.syxdb.time`` (as the tests do) reaches the code that stamps rows.
time = _syxdb.time if hasattr(_syxdb, "time") else _time_mod

# Re-exported row types: thin delegations, not copies.
SyxRecord = _syxdb.SyxRecord
SyxMatch = _syxdb.SyxMatch
DuplicateGroup = _syxdb.DuplicateGroup


class SyxLibrary:
    """The store, as ensqsqed's call sites know it.

    Delegating to the library's :class:`~vinsynlib.syxdb.SyxLibrary`, with
    the two facts the shared class cannot know supplied here: the default
    path beside this application's favourites, and the codec that answers
    its record questions. Reads default to the one kind this store holds, a
    missing id reads as ``None``, and :meth:`insert_sound` / :meth:`find_matches`
    carry the ``sound`` kind so callers that never name a kind still scope
    to sound rows.
    """

    def __init__(
        self, path: str | None = None, *, codec: _syxdb.RecordCodec | None = None
    ) -> None:
        self.codec = _CODEC if codec is None else codec
        self._store = _syxdb.SyxLibrary(
            default_path() if path is None else path, codec=self.codec
        )

    @property
    def path(self) -> str:
        """The file this store opened."""
        return self._store.path

    def close(self) -> None:
        self._store.close()

    def __enter__(self) -> "SyxLibrary":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @contextlib.contextmanager
    def transaction(self):
        """Run a multi-row operation under the lock, committed once."""
        with self._store.transaction():
            yield

    # --- writing ----------------------------------------------------------

    def insert_sound(self, record, **kw):
        """Store one sound record and return its new row id."""
        return self._store.insert_record(record, kind=SOUND, **kw)

    def insert_record(self, record, *, kind, **kw):
        """Store one record of ``kind`` and return its new row id."""
        return self._store.insert_record(record, kind=kind, **kw)

    def set_record(self, record_id, record, **kw):
        """Replace one row's record bytes and recompute everything derived."""
        return self._store.set_record(record_id, record, **kw)

    # --- reading ----------------------------------------------------------

    def get(self, record_id):
        """One row by id, or ``None`` when the id is missing."""
        try:
            return self._store.get(record_id)
        except KeyError:
            return None

    def find_matches(self, record):
        """Active rows that are the same sound as ``record``."""
        return self._store.find_matches(record, kind=SOUND)

    def list_records(
        self,
        *,
        kind: str = SOUND,
        search: str | None = None,
        favourites_only: bool = False,
        favourites: bool | None = None,
        rating_equal: int | None = None,
        rating_at_least: int | None = None,
        order: str = "id",
        inactive: bool = False,
    ):
        if favourites is None:
            favourites = True if favourites_only else None
        return self._store.list_records(
            kind=kind,
            search=search,
            favourites=favourites,
            rating_equal=rating_equal,
            rating_at_least=rating_at_least,
            order=order,
            inactive=inactive,
        )

    def search(self, needle=None, **kwargs):
        if needle is not None and "search" not in kwargs:
            kwargs["search"] = needle
        return self.list_records(**kwargs)

    def count(self, *, kind: str = SOUND, inactive: bool = False) -> int:
        """How many rows of ``kind`` exist, active ones by default."""
        return self._store.count(kind=kind, inactive=inactive)

    def duplicate_groups(self, *, kind: str = SOUND, inactive: bool = False):
        """Stored rows of ``kind`` whose sound digest is shared."""
        return self._store.duplicate_groups(kind=kind, inactive=inactive)

    # --- annotations ------------------------------------------------------

    def set_favourite(self, record_id, favourite=True):
        return self._store.set_favourite(record_id, favourite)

    def toggle_favourite(self, record_id):
        return self._store.toggle_favourite(record_id)

    def set_rating(self, record_id, stars):
        return self._store.set_rating(record_id, stars)

    def set_tags(self, record_id, tags):
        return self._store.set_tags(record_id, tags)

    def set_note(self, record_id, note):
        return self._store.set_note(record_id, note)

    def set_active(self, record_id, active=True):
        return self._store.set_active(record_id, active)

    def discard(self, record_id, *, merge_into=None):
        return self._store.discard(record_id, merge_into=merge_into)

    # --- rendering --------------------------------------------------------

    def display_names(self, rows):
        return self._store.display_names(rows)


# --- fingerprints -----------------------------------------------------------


def _sound_bytes(record):
    data = bytes(record)
    if len(data) != SOUND_BYTES:
        raise ValueError(f"a sound record is {SOUND_BYTES} bytes, not {len(data)}")
    return data


def masked_sound(record):
    """The record with the name bytes cleared to zero."""
    data = _sound_bytes(record)
    return _syxdb.masked_sound(data, SOUND, _CODEC)


def sound_digest(record):
    """SHA-256 hex over the record with the name bytes masked to zero."""
    data = _sound_bytes(record)
    return _syxdb.sound_digest(data, SOUND, _CODEC)


def full_digest(record):
    """SHA-256 hex over the raw record."""
    data = _sound_bytes(record)
    return _syxdb.full_digest(data)
