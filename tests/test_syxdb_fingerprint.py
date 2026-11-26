# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""Fingerprints for the sysex library's duplicate checker.

A sound fingerprint clears the name field, so two records that differ only
in their name compare as the same sound; the full fingerprint still sees
the name and tells them apart. These tests pin that contract: which bytes
are masked, how many bits that is, and that nothing else is touched.
"""

from __future__ import annotations

import hashlib

import pytest

from sq import messages as m
from sq import syxdb
from sq.messages import SOUND_BYTES
from sq.syxdb import (
    MASKED_BITS,
    NAME_BITS,
    NAME_MASK_BYTES,
    NAME_MASK_START,
    full_digest,
    masked_sound,
    sound_digest,
)


def _record(name: str = "Invented Pad", seed: int = 0) -> bytes:
    """One synthetic 204-byte sound carrying a real, encoded name."""
    record = bytearray((index * 7 + 3 + seed) & 0xFF for index in range(SOUND_BYTES))
    m.encode_name(record, name)
    return bytes(record)


class TestMaskDerivation:
    def test_the_mask_start_and_size_come_from_messages(self):
        assert NAME_MASK_START == m.NAME_OFFSET
        assert NAME_MASK_BYTES == m.NAME_BYTES

    def test_the_name_field_fits_inside_a_sound(self):
        assert NAME_MASK_START >= 0
        assert NAME_MASK_BYTES > 0
        assert NAME_MASK_START + NAME_MASK_BYTES <= SOUND_BYTES

    def test_sixteen_seven_bit_characters_fill_the_field(self):
        # The cross-check that the packed layout really is 16 chars x 7 bits.
        assert m.NAME_CHARS * 7 == m.NAME_BYTES * 8
        assert m.NAME_CHARS == 16

    def test_name_bits_are_the_bits_of_the_name_bytes(self):
        assert (
            tuple(range(NAME_MASK_START * 8, (NAME_MASK_START + NAME_MASK_BYTES) * 8))
            == NAME_BITS
        )
        assert MASKED_BITS == NAME_BITS
        assert len(NAME_BITS) == NAME_MASK_BYTES * 8


class TestMaskedSound:
    def test_masked_sound_is_the_same_length_as_the_record(self):
        record = _record("Night Pad")
        assert len(masked_sound(record)) == SOUND_BYTES

    def test_masked_sound_clears_exactly_the_name_bytes(self):
        record = _record("Night Pad")
        masked = masked_sound(record)
        for index in range(SOUND_BYTES):
            if NAME_MASK_START <= index < NAME_MASK_START + NAME_MASK_BYTES:
                assert masked[index] == 0
            else:
                assert masked[index] == record[index]

    def test_masked_sound_does_not_mutate_its_input(self):
        record = _record("Night Pad")
        original = bytes(record)
        masked_sound(record)
        assert record == original


class TestDigestSemantics:
    def test_flipping_the_name_leaves_sound_digest_unchanged(self):
        base = _record("Alpha Pad")
        base_digest = sound_digest(base)
        for name in ("Beta Pad", "Gamma Bell", "Zeta Wave"):
            variant = bytearray(base)
            m.encode_name(variant, name)
            assert sound_digest(variant) == base_digest

    def test_flipping_the_name_changes_full_digest(self):
        base = _record("Alpha Pad")
        variant = bytearray(base)
        m.encode_name(variant, "Beta Pad")
        assert full_digest(variant) != full_digest(base)

    def test_flipping_a_sound_byte_before_the_name_changes_sound_digest(self):
        base = _record("Night Pad")
        variant = bytearray(base)
        variant[0] ^= 0xFF
        assert sound_digest(variant) != sound_digest(base)

    def test_flipping_a_sound_byte_after_the_name_changes_sound_digest(self):
        base = _record("Night Pad")
        variant = bytearray(base)
        variant[NAME_MASK_START + NAME_MASK_BYTES] ^= 0xFF
        assert sound_digest(variant) != sound_digest(base)

    def test_digests_are_full_sha256_hexdigests(self):
        record = _record("Night Pad")
        masked = masked_sound(record)
        assert sound_digest(record) == hashlib.sha256(masked).hexdigest()
        assert full_digest(record) == hashlib.sha256(record).hexdigest()
        assert len(sound_digest(record)) == 64
        assert len(full_digest(record)) == 64


class TestExhaustiveBitWalk:
    def test_every_bit_in_the_name_region_is_masked(self):
        base = _record("Night Pad")
        base_digest = sound_digest(base)
        for byte_index in range(SOUND_BYTES):
            for bit in range(8):
                variant = bytearray(base)
                variant[byte_index] ^= 1 << bit
                if NAME_MASK_START <= byte_index < NAME_MASK_START + NAME_MASK_BYTES:
                    assert sound_digest(variant) == base_digest, (
                        byte_index,
                        bit,
                    )
                else:
                    assert sound_digest(variant) != base_digest, (
                        byte_index,
                        bit,
                    )


class TestRoundTripEveryCharacterPosition:
    def test_each_name_character_is_covered_by_the_mask(self):
        base_name = "A" * m.NAME_CHARS
        base = _record(base_name)
        base_digest = sound_digest(base)
        for position in range(m.NAME_CHARS):
            chars = list(base_name)
            chars[position] = "B"
            name = "".join(chars)
            variant = bytearray(base)
            m.encode_name(variant, name)
            # The name really was written and reads back.
            assert m.sound_name(variant) == name
            # And the fingerprint ignores it.
            assert sound_digest(variant) == base_digest
            assert full_digest(variant) != full_digest(base)


class TestShortRecordRefusal:
    @pytest.mark.parametrize("length", [0, 1, 100, 203, 205])
    def test_wrong_length_records_are_refused(self, length):
        data = bytes((index * 3 + 1) & 0xFF for index in range(length))
        for function in (masked_sound, sound_digest, full_digest):
            with pytest.raises(ValueError, match="204 bytes"):
                function(data)
