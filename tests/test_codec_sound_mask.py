# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""The sound mask: the name field and nothing else.

A rename must fingerprint as the same sound, and every other byte must still
count. These tests pin that from both directions: the mask's bits are exactly
the name region derived from :mod:`sq.messages`, every one of those bits is
cleared in the masked record, and the bits immediately either side survive.
The golden records from ``test_codec_digest_golden`` are the same records the
legacy store's digests were frozen against, so a mask that drifts from the
old one fails here as well as there.
"""

from __future__ import annotations

import pytest
from test_codec_digest_golden import GOLDEN_RECORDS, golden_record

from sq import messages as m
from sq.codec import EnsCodec
from vinsynlib.syxdb import Mask, masked_sound, sound_digest

CODEC = EnsCodec()

#: The name region in absolute bit indices, built from sq.messages rather
#: than from the specification's printed byte offsets.
NAME_START_BIT = m.NAME_OFFSET * 8
NAME_END_BIT = (m.NAME_OFFSET + m.NAME_BYTES) * 8


def _bit(record: bytes, bit: int) -> int:
    """One absolute bit of a record, 0 or 1."""
    return (record[bit >> 3] >> (bit & 7)) & 1


def _all_name_bits_set() -> bytes:
    """A golden record whose name bytes are all ones, so every name bit is set."""
    data = bytearray(golden_record("Invented Pad", 0))
    for index in range(m.NAME_OFFSET, m.NAME_OFFSET + m.NAME_BYTES):
        data[index] = 0xFF
    return bytes(data)


@pytest.mark.parametrize("name, seed, sound_hex, _full_hex", GOLDEN_RECORDS)
def test_every_golden_record_reproduces_its_frozen_sound_digest(
    name: str, seed: int, sound_hex: str, _full_hex: str
) -> None:
    """The library's sound digest is the legacy store's for every fixture."""
    record = golden_record(name, seed)
    assert sound_digest(record, "sound", CODEC) == sound_hex


def test_the_mask_is_the_name_region_and_nothing_else() -> None:
    """The mask's bits are exactly NAME_OFFSET*8 through NAME_BYTES*8."""
    mask = CODEC.sound_mask("sound")
    assert isinstance(mask, Mask)
    assert list(mask.bits()) == list(range(NAME_START_BIT, NAME_END_BIT))
    assert len(mask) == m.NAME_BYTES * 8


def test_an_unknown_kind_is_refused_like_the_name_decode() -> None:
    """An undeclared kind is refused, naming the kinds that exist."""
    with pytest.raises(ValueError, match=r"sound"):
        CODEC.sound_mask("preset")


@pytest.mark.parametrize("bit", range(8))
def test_flipping_each_bit_of_a_name_byte_leaves_the_sound_digest(bit: int) -> None:
    """Every bit of a name byte is the mask's, so none changes the sound."""
    record = golden_record("Invented Pad", 0)
    variant = bytearray(record)
    variant[m.NAME_OFFSET] ^= 1 << bit
    assert sound_digest(bytes(variant), "sound", CODEC) == sound_digest(
        record, "sound", CODEC
    )


@pytest.mark.parametrize(
    "byte_index, bit",
    [(0, 0), (40, 3), (m.SOUND_BYTES - 1, 7)],
)
def test_flipping_a_non_name_bit_changes_the_sound_digest(
    byte_index: int, bit: int
) -> None:
    """The first byte, a middle byte and the last byte all still count."""
    record = golden_record("Invented Pad", 0)
    variant = bytearray(record)
    variant[byte_index] ^= 1 << bit
    assert sound_digest(bytes(variant), "sound", CODEC) != sound_digest(
        record, "sound", CODEC
    )


def test_every_name_bit_is_cleared_by_the_masked_sound() -> None:
    """The exhaustive walk: each name bit was set and is clear afterwards."""
    record = _all_name_bits_set()
    masked = masked_sound(record, "sound", CODEC)
    for bit in range(NAME_START_BIT, NAME_END_BIT):
        assert _bit(record, bit) == 1
        assert _bit(masked, bit) == 0


def test_the_bits_either_side_of_the_name_are_untouched() -> None:
    """The bit before the field and the bit after it survive the mask."""
    data = bytearray(_all_name_bits_set())
    # Set the two boundary bits so "untouched" is observable, not a zero
    # that the mask could have produced as well.
    data[(NAME_START_BIT - 1) >> 3] |= 1 << ((NAME_START_BIT - 1) & 7)
    data[NAME_END_BIT >> 3] |= 1 << (NAME_END_BIT & 7)
    record = bytes(data)
    masked = masked_sound(record, "sound", CODEC)
    for bit in (NAME_START_BIT - 1, NAME_END_BIT):
        assert _bit(record, bit) == 1
        assert _bit(masked, bit) == 1
    mask_bits = set(CODEC.sound_mask("sound").bits())
    assert NAME_START_BIT - 1 not in mask_bits
    assert NAME_END_BIT not in mask_bits
