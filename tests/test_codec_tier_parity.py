# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""Tier parity: the library's ``tier`` against ensqsqed's single legacy tier.

ensqsqed has exactly one tier, ``"full"``: a rename is the same sound and
everything else that shares a sound digest is a full duplicate. There is no
FX tier and no remap tier, so ``extra_mask`` and ``fx_bytes`` keep their
``None`` defaults and ``extra_digest`` is always empty. These tests pin
that single verdict against the library's comparison, condition by
condition, and the refusal that stands in for "not duplicates".

Every record is invented.
"""

from __future__ import annotations

import pytest

from sq import messages as m
from sq import syxdb as legacy_syxdb
from sq.codec import EnsCodec
from sq.syxdb import SyxLibrary as LegacySyxLibrary
from vinsynlib.syxdb import extra_digest, tier

SOUND_BYTES = m.SOUND_BYTES


def _record(name: str, seed: int = 0) -> bytes:
    """One synthetic sound carrying ``name``, with the rest from ``seed``."""
    data = bytearray((index * 7 + 3 + seed * 11) & 0xFF for index in range(SOUND_BYTES))
    m.encode_name(data, name)
    return bytes(data)


def test_a_rename_tiers_full_in_both() -> None:
    """A record and a rename of it: both verdicts are ``"full"``."""
    original = _record("Invented Pad", 0)
    renamed = _record("Renamed Pad", 0)

    codec = EnsCodec()
    assert tier(original, renamed, codec) == "full"
    assert tier(renamed, original, codec) == "full"
    # The legacy store's single tier, pinned as a literal rather than
    # re-derived: a sound tie is always "full" in v1.
    assert legacy_syxdb._tier(original, renamed) == "full"
    assert legacy_syxdb._tier(renamed, original) == "full"


def test_a_non_name_change_raises_in_both() -> None:
    """A non-name byte change: both refuse, and the library says why."""
    original = _record("Invented Pad", 0)
    changed = bytearray(original)
    # Byte 0 sits well outside the name field, so this is a real edit.
    changed[0] ^= 0xFF
    changed_bytes = bytes(changed)

    codec = EnsCodec()
    with pytest.raises(ValueError, match="sounds differ"):
        tier(original, changed_bytes, codec)
    with pytest.raises(ValueError, match="sounds differ"):
        tier(changed_bytes, original, codec)
    # The legacy tier refuses the same pair; it never invented a tier.
    with pytest.raises(ValueError):
        legacy_syxdb._tier(original, changed_bytes)
    with pytest.raises(ValueError):
        legacy_syxdb._tier(changed_bytes, original)


def test_the_none_tiers_and_empty_extra_digest() -> None:
    """No FX tier and no remap tier: both defaults stay ``None``."""
    codec = EnsCodec()
    record = _record("Invented Pad", 0)

    assert codec.extra_mask("sound") is None
    assert codec.fx_bytes(record, "sound") is None
    assert extra_digest(record, "sound", codec) == ""


def test_a_legacy_store_group_tiers_full_and_library_agrees() -> None:
    """Three rows, one group: legacy tiers ``"full"``, library agrees."""
    with LegacySyxLibrary(":memory:") as store:
        store.insert_sound(
            _record("Name One", 0),
            source_kind="syx",
            source_path="fixtures/night.syx",
            source_slot=1,
            source_label="bank 1",
        )
        store.insert_sound(
            _record("Other Name", 0),
            source_kind="syx",
            source_path="fixtures/night.syx",
            source_slot=2,
            source_label="bank 1",
        )
        store.insert_sound(
            _record("Different", 1),
            source_kind="syx",
            source_path="fixtures/night.syx",
            source_slot=3,
            source_label="bank 1",
        )
        groups = store.duplicate_groups()

    assert len(groups) == 1
    group = groups[0]
    # The legacy group's others each carry the single tier.
    assert len(group.others) == 1
    assert all(tier_text == "full" for _, tier_text in group.others)

    codec = EnsCodec()
    for row, legacy_verdict in group.others:
        assert legacy_verdict == "full"
        assert tier(group.best.record, row.record, codec) == legacy_verdict
        assert tier(row.record, group.best.record, codec) == legacy_verdict


def test_a_wrong_width_record_raises_from_tier() -> None:
    """A record that is not the codec's 204 bytes is refused."""
    codec = EnsCodec()
    wrong = bytes(m.SOUND_BYTES - 1)

    with pytest.raises(ValueError):
        tier(wrong, wrong, codec)
