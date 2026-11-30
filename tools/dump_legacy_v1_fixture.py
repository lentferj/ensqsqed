#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.
#
# ensqsqed is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
# details.

"""Write a small library through the legacy v1 store, byte for byte.

The fixture this writes is the input to the migration and digest tests on
the library side: a real file from ensqsqed's own ``sq.syxdb``, not one
hand-assembled in a test. Building it through the store is what pins the
digests to the recipe the project actually used -- the sound key with the
name field zeroed, the full key over the raw bytes -- instead of to a
test's idea of that recipe.

Everything is fixed: the records are invented, the names are written with
:func:`sq.messages.encode_name`, and every row's ``imported_at`` comes from
one patched clock. Running the tool twice therefore produces the same
bytes, which is what lets the file be committed and compared.

The rows cover the cases the digest test needs. Two records share every
byte but the name (one sound, two labels), and a third shares the first
record's name but flips one byte outside the name field (two sounds, one
label). Annotations vary across the rows: a favourite, several ratings,
tags, notes, and one soft-hidden row.

Usage::

    python tools/dump_legacy_v1_fixture.py
    python tools/dump_legacy_v1_fixture.py --force
    python tools/dump_legacy_v1_fixture.py /tmp/legacy.db

The store is closed normally, so SQLite checkpoints the WAL and removes
its sidecars; the tool refuses to leave a ``-wal`` or ``-shm`` file behind
and says so instead of writing a half-checkpointed fixture.
"""

from __future__ import annotations

import argparse
import hashlib
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sq import messages as m
from sq import syxdb

#: Where the committed fixture lives, relative to the repository root.
DEFAULT_PATH = (
    Path(__file__).resolve().parent.parent
    / "tests"
    / "fixtures"
    / "legacy_v1_library.db"
)

#: The one clock reading every row is written with. A fixed stamp keeps
#: the file reproducible and makes the "added" order in the tests stable.
IMPORTED_AT = 1731000000.0

#: A byte outside the name field, flipped for the record that must not
#: share its sound digest with the otherwise identical one. It sits well
#: before ``sq.messages.NAME_OFFSET`` so the mask cannot reach it.
NON_NAME_BYTE = 40

#: The flip applied at :data:`NON_NAME_BYTE`; any non-zero value changes
#: the byte, and a named constant keeps the intent visible.
NON_NAME_XOR = 0x5A


@dataclass(frozen=True)
class Row:
    """One legacy insert, with every value the store's signature takes."""

    name: str
    seed: int
    source_kind: str
    source_path: str
    source_slot: int | None
    source_label: str
    favourite: bool = False
    rating: int = 0
    tags: str = ""
    note: str = ""
    active: bool = True
    non_name_xor: int = 0
    explicit_name: str | None = None


#: The library's contents, in insertion order (which fixes the row ids).
#: Row 1 and row 2 differ only in the name; row 3 repeats row 1's name and
#: flips a non-name byte. Row 4 is soft-hidden and carries the favourite;
#: row 5 is a plain third sound so the annotations are not all alike.
ROWS: tuple[Row, ...] = (
    Row(
        name="Ardent Glint",
        seed=1,
        source_kind="syx",
        source_path="/banks/invented.syx",
        source_slot=None,
        source_label="invented bank",
        rating=3,
        tags="lead bright",
        note="first invented sound",
    ),
    Row(
        name="Lucent Spur",
        seed=1,
        source_kind="bin",
        source_path="/dumps/invented.bin",
        source_slot=7,
        source_label="invented dump",
        favourite=True,
        rating=5,
        tags="pad slow",
        note="the same sound under another name",
    ),
    Row(
        name="Ardent Glint",
        seed=1,
        source_kind="sqs",
        source_path="/banks/invented.sqs",
        source_slot=None,
        source_label="invented bank",
        rating=1,
        tags="bass",
        note="same label, one byte changed outside the name",
        non_name_xor=NON_NAME_XOR,
    ),
    Row(
        name="Quiet Lattice",
        seed=2,
        source_kind="device",
        source_path="",
        source_slot=12,
        source_label="device",
        favourite=True,
        rating=4,
        tags="pad hidden",
        note="a soft-hidden device capture",
        active=False,
    ),
    Row(
        name="Mellow Prism",
        seed=3,
        source_kind="lib",
        source_path="/libraries/invented.lib",
        source_slot=None,
        source_label="invented library",
        rating=2,
        tags="keys",
        note="a human-supplied label",
        explicit_name="Mellow Prism",
    ),
)


def sound_record(row: Row) -> bytes:
    """The invented 204-byte record for one row.

    The body is a deterministic function of the seed, the name goes
    through the project's own encoder, and the optional flip lands outside
    the name field. Nothing here is read back as a real program: the store
    treats the record as an opaque blob.
    """
    data = bytearray((index * row.seed + 11) % 256 for index in range(m.SOUND_BYTES))
    m.encode_name(data, row.name)
    if row.non_name_xor:
        data[NON_NAME_BYTE] ^= row.non_name_xor
    return bytes(data)


def _sidecars(path: Path) -> list[Path]:
    """The WAL and shared-memory files SQLite may leave beside ``path``."""
    return [Path(f"{path}-wal"), Path(f"{path}-shm")]


def _remove_existing(path: Path) -> None:
    """Delete an old fixture and any WAL sidecars before rebuilding."""
    for candidate in (path, *_sidecars(path)):
        candidate.unlink(missing_ok=True)


def build(path: Path) -> None:
    """Build the library at ``path`` through the legacy insert path.

    The clock is patched for the whole run so every ``imported_at`` is
    :data:`IMPORTED_AT`, and the store is closed normally so SQLite
    checkpoints its WAL. A sidecar left behind is an error, not a file to
    commit: the fixture has to be one ``.db``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    _remove_existing(path)
    library = syxdb.SyxLibrary(str(path))
    try:
        with patch("sq.syxdb.time.time", return_value=IMPORTED_AT):
            for row in ROWS:
                record_id = library.insert_sound(
                    sound_record(row),
                    source_kind=row.source_kind,
                    source_path=row.source_path,
                    source_slot=row.source_slot,
                    source_label=row.source_label,
                    name=row.explicit_name,
                    favourite=row.favourite,
                    rating=row.rating,
                    tags=row.tags,
                    note=row.note,
                )
                # The legacy insert has no active parameter; hiding is a
                # separate annotation write, exactly as the browser does it.
                if not row.active:
                    library.set_active(record_id, False)
    finally:
        library.close()
    leftovers = [sidecar for sidecar in _sidecars(path) if sidecar.exists()]
    if leftovers:
        raise SystemExit(
            "the store did not checkpoint its WAL; refusing to leave "
            + ", ".join(str(sidecar) for sidecar in leftovers)
        )


def _checkpoint(path: Path) -> None:
    """Ask SQLite to fold any WAL frames into the main file and truncate it.

    A normal close already does this, so the call is a verification as
    much as an action: a file that still needs a checkpoint here is one
    that would have been committed with a sidecar.
    """
    con = sqlite3.connect(str(path))
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.commit()
    finally:
        con.close()


def _summary(path: Path) -> str:
    """The file's size and SHA-256, so two runs can be compared by eye."""
    data = path.read_bytes()
    return (
        f"{path}: {len(data)} bytes, sha256 "
        f"{hashlib.sha256(data).hexdigest()}, {len(ROWS)} rows"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Write the fixture, refusing to overwrite without ``--force``."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=DEFAULT_PATH,
        help="where to write the library (default: tests/fixtures/"
        "legacy_v1_library.db)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing file (and its WAL sidecars)",
    )
    args = parser.parse_args(argv)
    path = Path(args.path)
    if path.exists() and not args.force:
        print(
            f"{path} exists; pass --force to replace it",
            file=sys.stderr,
        )
        return 2
    build(path)
    _checkpoint(path)
    print(_summary(path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
