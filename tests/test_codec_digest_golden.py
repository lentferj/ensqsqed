# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""The digests the legacy store produced, frozen before it was replaced.

The shared library computes a sound fingerprint by clearing the bits a codec
names and hashing the rest. The local store computed the same thing its own
way, so these records were run through ``sq.syxdb.sound_digest`` and
``sq.syxdb.full_digest`` while that module was still the live implementation
and the resulting hex was written down here. The literals outlive the code
that made them: the library must reproduce them exactly, or a store written
before the cutover would stop matching the sounds it holds.

The test never imports the legacy functions -- they are gone after cutover --
it only compares the library against the recorded answer. Every record is
invented, and the non-name bytes come from a fixed arithmetic pattern so the
records are reproducible without a fixture file.
"""

from __future__ import annotations

import pytest

from sq import messages as m
from sq.codec import EnsCodec
from vinsynlib.syxdb import full_digest, sound_digest

#: One row per fixture record: the invented name, the seed for the non-name
#: bytes, then the sound and full SHA-256 hex recorded from the legacy store
#: before cutover. The records differ in their non-name bytes as well as their
#: names, so no two rows share either digest.
GOLDEN_RECORDS = (
    (
        "Invented Pad",
        0,
        "7ab5f637e8ea1cf48c0d538482686af6ab5cd45139bf09334e13b896e607806d",
        "be6279be4b4148555b6437536ea637a4c10503c107f16c471ee6e29110d7a7df",
    ),
    (
        "  Lead Bell",
        5,
        "6430aeec220dd2d5cd8e0045e2ca417659e750d05923cd16bb641bcf0c8c2242",
        "0995f1d27e98127e1b12563de1af903172e9e37b60f53be0c22a71cbbbf7e092",
    ),
    (
        "Glass Harp",
        11,
        "22e2b7a003f83efa280b2a34ed2ff950c35a7b7584e26e7e1a13bbaf8d1aa517",
        "adbb10dd6040ad64e7df09b1bd8ab866d4b726a362203b07b62e90e61452032b",
    ),
    (
        "Sixteen Chars XY",
        17,
        "df1804b09168de0c7c749d109e83cca9c91e10f0d7c5d61fc43863502f35aadd",
        "24b2fcc0261ccb3066e935c2f56109d05db08a8e54c4c4b54d3c2f1b6cfd8e0d",
    ),
    (
        "Dusk Choir",
        29,
        "a4e794291ce020c78f0e1d02c9aafff25dcfa910c4b6bdba4a10c6b58b945fad",
        "843a4e4613ffc25954ceff0562fdda33e5432916f7f89279ee82a1a5f3cbb188",
    ),
)


def golden_record(name: str, seed: int) -> bytes:
    """The deterministic record one golden row describes.

    The whole record is filled from the seed first and the name is then
    encoded into its field, exactly as :func:`sq.messages.encode_name` writes
    it for the device path and the importer. A seed of zero is still varied
    because the pattern multiplies the byte index.
    """
    data = bytearray(
        (index * 7 + 3 + seed * 11) & 0xFF for index in range(m.SOUND_BYTES)
    )
    m.encode_name(data, name)
    return bytes(data)


@pytest.mark.parametrize("name, seed, sound_hex, _full_hex", GOLDEN_RECORDS)
def test_the_library_sound_digest_reproduces_the_frozen_literal(
    name: str, seed: int, sound_hex: str, _full_hex: str
) -> None:
    """The masked fingerprint is the legacy store's, byte for byte."""
    record = golden_record(name, seed)
    assert sound_digest(record, "sound", EnsCodec()) == sound_hex


@pytest.mark.parametrize("name, seed, _sound_hex, full_hex", GOLDEN_RECORDS)
def test_the_library_full_digest_reproduces_the_frozen_literal(
    name: str, seed: int, _sound_hex: str, full_hex: str
) -> None:
    """The raw fingerprint is the legacy store's, byte for byte."""
    record = golden_record(name, seed)
    assert full_digest(record) == full_hex


def test_the_golden_table_holds_a_handful_of_records() -> None:
    """Enough records to catch a mask that only fits one shape."""
    assert 4 <= len(GOLDEN_RECORDS) <= 6


def test_the_golden_records_and_their_digests_are_distinct() -> None:
    """Every row is a different record with a different pair of keys."""
    records = [golden_record(name, seed) for name, seed, _, _ in GOLDEN_RECORDS]
    sound_hexes = [row[2] for row in GOLDEN_RECORDS]
    full_hexes = [row[3] for row in GOLDEN_RECORDS]
    assert len(set(records)) == len(records)
    assert len(set(sound_hexes)) == len(sound_hexes)
    assert len(set(full_hexes)) == len(full_hexes)
